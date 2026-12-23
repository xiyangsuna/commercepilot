"""Codex app-server stdio JSON-RPC 客户端（生产化 P0 host.py）。

线程模型：每进程一条 reader 线程分发响应/通知/ServerRequest；
request() 同步等待（调用方为宿主工作线程）；通知与 ServerRequest 经
回调交给 supervisor（事件映射器 / 审批桥）。进程死亡时 reader 退出并
触发 on_disconnect，宿主据此做断线补齐或诚实终态。
"""
from __future__ import annotations

import json
import os
import subprocess
import threading
import time
from typing import Callable, Optional


def codex_binary() -> str:
    env = os.environ.get("CODEX_BIN", "").strip()
    if env:
        return env
    # 以包位置推导 workspace（systemd 下 HOME 可能为 /root，不可用 ~）
    from pathlib import Path
    workspace = Path(__file__).resolve().parents[4]
    pinned = workspace / "tools" / "codex-0.179.0" / "node_modules" / ".bin" / "codex"
    if pinned.exists():
        return str(pinned)
    spike = workspace / "cp-codex-spike" / "node_modules" / ".bin" / "codex"
    return str(spike)


class RpcError(RuntimeError):
    pass


class CodexRpcClient:
    def __init__(self, codex_home: str, cwd: str, *,
                 on_notification: Callable[[str, dict], None],
                 on_server_request: Callable[[str, dict, object], dict],
                 on_disconnect: Optional[Callable[[], None]] = None):
        self.codex_home = codex_home
        self.on_notification = on_notification
        self.on_server_request = on_server_request
        self.on_disconnect = on_disconnect
        _home = os.environ.get("HOME", "")
        if not _home or _home == "/root":
            _home = "/home/hatch" if os.path.isdir("/home/hatch") else _home
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"),
               "HOME": _home or "/home/hatch",
               "CODEX_HOME": codex_home,
               "CP_ROUTER_API_KEY": "cp-router-local"}
        # 透传代理类 env（模型/MCP 出口经本机代理时需要），不透传密钥类
        for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy",
                  "NO_PROXY", "no_proxy"):
            if os.environ.get(k):
                env[k] = os.environ[k]
        env.setdefault("NO_PROXY", "127.0.0.1,localhost")
        env.setdefault("no_proxy", "127.0.0.1,localhost")
        self.proc = subprocess.Popen(
            [codex_binary(), "app-server", "--stdio"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, env=env, cwd=cwd,
            text=True, bufsize=1)
        self._id = 0
        self._pending: dict[int, list] = {}
        self._lock = threading.Lock()
        self._write_lock = threading.Lock()
        self.alive = True
        self.last_activity = time.monotonic()
        self.stderr_tail: list[str] = []
        self._reader = threading.Thread(target=self._read_loop, daemon=True,
                                        name="codex-rpc-reader")
        self._reader.start()
        self._err = threading.Thread(target=self._err_loop, daemon=True)
        self._err.start()

    # ------------------------------------------------------------ 传输
    def _trace(self, direction: str, msg: dict) -> None:
        """原始 JSON-RPC 往返日志（诊断证据，payload 截断防膨胀）。"""
        try:
            from pathlib import Path
            path = os.environ.get("CODEX_RPC_TRACE_PATH", "").strip()
            if not path:
                backend = Path(__file__).resolve().parents[2]
                path = str(backend / "evidence" / "codex-kernel-p1a"
                           / "rpc-trace.jsonl")
            os.makedirs(os.path.dirname(path), exist_ok=True)
            if os.path.exists(path) and os.path.getsize(path) > 20_000_000:
                os.replace(path, path + ".1")
            slim = {"ts": time.time(), "dir": direction,
                    "method": msg.get("method"), "id": msg.get("id"),
                    "home": self.codex_home}
            payload = msg.get("params") or msg.get("result") \
                or msg.get("error")
            slim["payload"] = json.dumps(
                payload, ensure_ascii=False, default=str)[:2000] \
                if payload is not None else None
            with open(path, "a", encoding="utf-8") as f:
                f.write(json.dumps(slim, ensure_ascii=False) + "\n")
        except Exception:
            pass

    def _send(self, msg: dict) -> None:
        self._trace("out", msg)
        line = json.dumps(msg, ensure_ascii=False) + "\n"
        with self._write_lock:
            if self.proc.stdin is None or self.proc.stdin.closed:
                raise RpcError("app-server stdin 已关闭")
            self.proc.stdin.write(line)
            self.proc.stdin.flush()

    def _err_loop(self) -> None:
        try:
            for line in self.proc.stderr:  # type: ignore[union-attr]
                self.stderr_tail.append(line.rstrip())
                del self.stderr_tail[:-200]
        except Exception:
            pass

    def _read_loop(self) -> None:
        try:
            for line in self.proc.stdout:  # type: ignore[union-attr]
                line = line.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except Exception:
                    continue
                self.last_activity = time.monotonic()
                self._trace("in", msg)
                mid = msg.get("id")
                method = msg.get("method")
                if mid is not None and method:
                    self._dispatch_server_request(msg)
                elif mid is not None:
                    with self._lock:
                        ev = self._pending.pop(mid, None)
                    if ev is not None:
                        ev[1] = msg
                        ev[0].set()
                elif method:
                    try:
                        self.on_notification(method, msg.get("params") or {})
                    except Exception:
                        pass
        except Exception:
            pass
        finally:
            self.alive = False
            with self._lock:
                pending = list(self._pending.values())
                self._pending.clear()
            for ev in pending:
                ev[1] = {"error": {"message": "app-server 进程已退出"}}
                ev[0].set()
            if self.on_disconnect:
                try:
                    self.on_disconnect()
                except Exception:
                    pass

    def _dispatch_server_request(self, msg: dict) -> None:
        # ServerRequest 可能阻塞等待人工审批：独立线程处理，避免堵 reader
        def _run():
            try:
                result = self.on_server_request(
                    msg.get("method") or "", msg.get("params") or {},
                    msg.get("id"))
            except Exception as e:
                result = {"decision": "decline", "action": "decline",
                          "_error": f"{type(e).__name__}: {e}"[:200]}
            try:
                self._send({"id": msg["id"], "result": result})
            except Exception:
                pass
        threading.Thread(target=_run, daemon=True,
                         name="codex-server-request").start()

    # ------------------------------------------------------------ API
    def request(self, method: str, params: dict, timeout: float = 120) -> dict:
        if not self.alive:
            raise RpcError(f"{method}: app-server 不存活")
        with self._lock:
            self._id += 1
            rid = self._id
        ev = [threading.Event(), None]
        with self._lock:
            self._pending[rid] = ev
        self._send({"id": rid, "method": method, "params": params})
        if not ev[0].wait(timeout):
            with self._lock:
                self._pending.pop(rid, None)
            raise RpcError(f"{method} 超时（{timeout}s）")
        msg = ev[1] or {}
        if "error" in msg:
            raise RpcError(f"{method} 错误: {msg['error']}")
        return msg.get("result") or {}

    def notify(self, method: str, params: Optional[dict] = None) -> None:
        self._send({"method": method, "params": params or {}})

    def initialize(self, timeout: float = 60) -> dict:
        result = self.request("initialize", {
            "clientInfo": {"name": "commercepilot-host",
                           "title": "CommercePilot Codex Kernel Host",
                           "version": "0.1.0"},
            "capabilities": {"experimentalApi": True}}, timeout=timeout)
        self.notify("initialized")
        return result

    def thread_start(self, cwd: str, developer_instructions: str,
                     timeout: float = 120) -> dict:
        return self.request("thread/start", {
            "cwd": cwd, "approvalPolicy": "on-request",
            "sandbox": "read-only",
            "developerInstructions": developer_instructions}, timeout=timeout)

    def thread_resume(self, thread_id: str, cwd: str,
                      developer_instructions: str,
                      timeout: float = 60) -> dict:
        """thread/resume（M1 thread 连续性）：复用上一轮 Codex thread；
        线程不存在/rollout 丢失时抛 RpcError，调用方回退 thread/start
        并诚实标注。参数形状对齐 schemas ThreadResumeParams。"""
        return self.request("thread/resume", {
            "threadId": thread_id, "cwd": cwd,
            "approvalPolicy": "on-request", "sandbox": "read-only",
            "developerInstructions": developer_instructions},
            timeout=timeout)

    def thread_read(self, thread_id: str, timeout: float = 30) -> dict:
        return self.request("thread/read",
                            {"threadId": thread_id, "includeTurns": True},
                            timeout=timeout)

    def turn_start(self, thread_id: str, prompt: str,
                   timeout: float = 120) -> dict:
        return self.request("turn/start", {
            "threadId": thread_id,
            "input": [{"type": "text", "text": prompt}],
            "summary": "auto"}, timeout=timeout)

    def turn_steer(self, thread_id: str, turn_id: str, text: str,
                   timeout: float = 60) -> dict:
        return self.request("turn/steer", {
            "threadId": thread_id, "expectedTurnId": turn_id,
            "input": [{"type": "text", "text": text}]}, timeout=timeout)

    def turn_interrupt(self, thread_id: str, turn_id: str,
                       timeout: float = 60) -> dict:
        return self.request("turn/interrupt", {
            "threadId": thread_id, "turnId": turn_id}, timeout=timeout)

    def health_probe(self, timeout: float = 5.0) -> bool:
        if not self.alive or self.proc.poll() is not None:
            return False
        try:
            self.request("thread/list", {"limit": 1}, timeout=timeout)
            return True
        except Exception:
            return False

    def close(self) -> None:
        self.alive = False
        try:
            if self.proc.stdin and not self.proc.stdin.closed:
                self.proc.stdin.close()
        except Exception:
            pass
        try:
            self.proc.wait(timeout=5)
        except Exception:
            try:
                self.proc.kill()
            except Exception:
                pass
