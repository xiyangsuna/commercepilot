"""宿主 3.5s 心跳（P1 方案 §1.6，必需件）。

Codex 0.179 不转发 MCP progress，delegate 长任务原始静默 = 委托时长
（P0 实锤 47–168s）。run running 且距上一条 PG 事件 ≥3.5s 时合成
host_heartbeat 落 PG+SSE；审批等待期 5s 保活（P1e 真执行复盘例实测 10.2s 静默超 6s 预算后收紧；P1d 联调原
15s 与 run.heartbeat 30s 叠加前端体感静默达 15–60s；payload 带
phase=approval_waiting 明确保活语义，前端不误判断连）；run 进入
终态时心跳循环自停（草稿审批等待期执行线程已退出，心跳靠自停
收尾）。文案只报真实等待状态，不编造进度百分比。
"""
from __future__ import annotations

import threading
import time
from typing import Callable, Optional

HEARTBEAT_INTERVAL_S = 3.5
APPROVAL_KEEPALIVE_S = 5.0


def should_emit(now: float, last_event_ts: float, state: str,
                interval: float = HEARTBEAT_INTERVAL_S,
                approval_interval: float = APPROVAL_KEEPALIVE_S) -> bool:
    """纯函数判定（单测对象）：running 用 3.5s，waiting_approval 用 5s。"""
    if state == "running":
        return (now - last_event_ts) >= interval
    if state == "waiting_approval":
        return (now - last_event_ts) >= approval_interval
    return False


class HeartbeatManager:
    def __init__(self, emit_fn: Optional[Callable] = None,
                 interval: float = HEARTBEAT_INTERVAL_S,
                 approval_interval: float = APPROVAL_KEEPALIVE_S,
                 tick_s: float = 0.5):
        self.interval = interval
        self.approval_interval = approval_interval
        self.tick_s = tick_s
        self._emit_fn = emit_fn
        self._runs: dict[str, dict] = {}
        self._lock = threading.Lock()

    def _emit(self, run_id: str, payload: dict) -> None:
        if self._emit_fn is not None:
            self._emit_fn(run_id, "host_heartbeat", payload)
            return
        from .. import agent_events
        agent_events.emit(run_id, "host_heartbeat", payload,
                          agent_role="codex_kernel")

    def touch(self, run_id: str, active_tool: Optional[str] = None) -> None:
        """真实事件到达时重置计时（任何 PG 事件都应 touch）。"""
        with self._lock:
            st = self._runs.get(run_id)
            if st is not None:
                st["last_event_ts"] = time.monotonic()
                if active_tool is not None:
                    st["active_tool"] = active_tool

    def start(self, run_id: str,
              state_fn: Callable[[], str]) -> None:
        with self._lock:
            if run_id in self._runs:
                return
            stop = threading.Event()
            self._runs[run_id] = {
                "last_event_ts": time.monotonic(),
                "started_ts": time.monotonic(),
                "active_tool": None, "stop": stop, "state_fn": state_fn,
                "count": 0,
            }
        t = threading.Thread(target=self._loop, args=(run_id,), daemon=True,
                             name=f"codex-heartbeat-{run_id[:12]}")
        t.start()

    def stop(self, run_id: str) -> None:
        with self._lock:
            st = self._runs.pop(run_id, None)
        if st is not None:
            st["stop"].set()

    def _loop(self, run_id: str) -> None:
        while True:
            with self._lock:
                st = self._runs.get(run_id)
            if st is None or st["stop"].is_set():
                return
            if st["stop"].wait(self.tick_s):
                return
            try:
                state = st["state_fn"]()
            except Exception:
                state = "running"
            if state == "terminal":
                # 终态自停：草稿审批等待期执行线程已退出，心跳在此收尾
                self.stop(run_id)
                return
            now = time.monotonic()
            if not should_emit(now, st["last_event_ts"], state,
                               self.interval, self.approval_interval):
                continue
            waited = round(now - st["started_ts"], 1)
            tool = st.get("active_tool")
            if state == "waiting_approval":
                label = f"等待审批中 · 已等待 {waited}s（审批卡已生成，批准后继续）"
                phase = "approval_waiting"
            elif tool:
                label = f"委托执行中 · {tool} · 已等待 {waited}s"
                phase = "running"
            else:
                label = f"引擎执行中 · 已等待 {waited}s"
                phase = "running"
            try:
                self._emit(run_id, {
                    "label": label, "waiting_s": waited,
                    "active_tool": tool, "run_state": state,
                    "phase": phase,
                    "keepalive": state == "waiting_approval",
                    "synthetic": True,
                    "note": "宿主心跳：Codex 未转发 MCP progress，以真实等待状态保活事件流",
                })
                with self._lock:
                    st["last_event_ts"] = time.monotonic()
                    st["count"] += 1
            except Exception:
                # 事件写失败不杀心跳线程；底座 emit 自带降级收尾
                pass
