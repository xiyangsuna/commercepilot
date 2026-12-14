"""Muse 临时桥接：把用户的 Muse（个人 Agent）临时作为 LLM 后端。

机制：CommercePilot 的 LLM 调用写成请求文件放进队列目录，Muse 侧的
定时工作者（cron Agent）读取请求、扮演模型生成响应文件，桥接层轮询
取回并转成 OpenAI 形状。异步链路（通常 1-3 分钟），仅作无真实
API key 时的临时过渡；配上 DeepSeek 等真实 key 后自动让位
（provider 优先级低于真实 key）。

目录结构（MUSE_BRIDGE_DIR，默认 backend/data/muse_bridge）：
  req/<id>.json   待处理请求
  resp/<id>.json  工作者写回的响应
  done/           已完成归档（审计留痕）
"""
from __future__ import annotations

import json
import os
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path


class BridgeTimeout(RuntimeError):
    """桥接等待超时（工作者未在时限内响应）。"""


class BridgeForbidden(RuntimeError):
    """桥接被所有者守卫拒绝（非本人调用或共享部署）。"""


def _guard_owner_only() -> str:
    """所有者守卫：Muse 桥接仅限所有者本人单机使用。

    - 多租户/共享部署（COMMERCEPILOT_MULTI_TENANT=1）一律禁用；
    - 有明确操作者且非所有者本人 → 拒绝（他人请配置 DeepSeek/百炼等 key）；
    - 无操作者（所有者机器上的后台系统任务）→ 允许，记为 system。
    返回操作者标识（写入请求留痕）。
    """
    if os.environ.get("COMMERCEPILOT_MULTI_TENANT", "").lower() in ("1", "true", "yes"):
        raise BridgeForbidden(
            "Muse 桥接仅限所有者本人单机使用，共享/多租户部署已禁用；"
            "请配置 DeepSeek/百炼等 API key")
    from ..config import bridge_owner, current_actor
    actor = current_actor.get()
    if actor and actor.get("username"):
        # 所有者识别（2026-12-14 澄清）：role=owner 的特殊账号，或账号名
        # == MUSE_BRIDGE_OWNER/OWNER_USERNAME。普通注册用户与普通 admin
        # （非 owner）一律拒绝且不入队，须配置自己的模型密钥。
        designated = bridge_owner()
        is_owner = (
            actor.get("role") == "owner"
            or (bool(designated) and actor["username"] == designated))
        if not is_owner:
            raise BridgeForbidden(
                f"Muse 桥接仅限所有者账号使用（当前账号 {actor['username']} "
                "非所有者）；需配置自己的模型密钥（如 DeepSeek/百炼 API key）"
                "后重试")
        return actor["username"]
    return "system"


def bridge_dir() -> Path:
    env = os.environ.get("MUSE_BRIDGE_DIR")
    if env:
        return Path(env)
    return Path(__file__).resolve().parents[2] / "data" / "muse_bridge"


def _ensure_dirs(base: Path) -> None:
    for sub in ("req", "resp", "done"):
        (base / sub).mkdir(parents=True, exist_ok=True)


def _atomic_write(path: Path, payload: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


RESPONDER_INSTRUCTIONS = (
    "你是这个 API 背后的模型。严格按 messages 中的 system 指令作答。"
    "把响应写到 resp/<id>.json，格式："
    '{"content": "文本回复（需要 JSON 输出时这里放 JSON 字符串）", '
    '"tool_calls": [{"name": "工具名", "arguments": {}}], '
    '"finish_reason": "stop 或 tool_calls"}。'
    "若提供了 tools 且你需要证据，不要编造事实，改为输出 tool_calls 调用工具；"
    "工具结果会以 role=tool 的消息出现在下一轮请求里。"
    "数值结论只能来自工具结果或输入材料，不得虚构。"
)


def submit(messages: list, tools: list = None, max_tokens: int = None,
           model: str = "muse-spark-1.3-bridge",
           timeout_s: float = None, poll_s: float = 2.0) -> dict:
    """提交一次 chat 请求并等待响应，返回 OpenAI 形状原始 dict。"""
    actor = _guard_owner_only()
    base = bridge_dir()
    _ensure_dirs(base)
    if timeout_s is None:
        timeout_s = float(os.environ.get("MUSE_BRIDGE_TIMEOUT_S", "240"))
    rid = uuid.uuid4().hex[:16]
    req = {
        "id": rid,
        "actor": actor,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "model": model,
        "messages": messages,
        "tools": tools or None,
        "max_tokens": max_tokens,
        "responder_instructions": RESPONDER_INSTRUCTIONS,
    }
    req_path = base / "req" / f"{rid}.json"
    resp_path = base / "resp" / f"{rid}.json"
    _atomic_write(req_path, req)
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        if resp_path.exists():
            try:
                resp = json.loads(resp_path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                time.sleep(poll_s)
                continue
            # 归档留痕
            try:
                os.replace(resp_path, base / "done" / f"{rid}.resp.json")
            except OSError:
                pass
            return _to_openai_shape(resp, model)
        time.sleep(poll_s)
    raise BridgeTimeout(
        f"Muse 桥接等待超时（{timeout_s:.0f}s，请求 {rid} 已留在队列，"
        "工作者恢复后仍会处理；请确认桥接工作者在线后重试）")


def _to_openai_shape(resp: dict, model: str) -> dict:
    tool_calls = []
    for i, tc in enumerate(resp.get("tool_calls") or []):
        args = tc.get("arguments") or {}
        tool_calls.append({
            "id": tc.get("id") or f"call-{i}",
            "type": "function",
            "function": {
                "name": tc.get("name") or "",
                "arguments": args if isinstance(args, str)
                else json.dumps(args, ensure_ascii=False),
            },
        })
    usage = resp.get("usage") or {}
    return {
        "id": f"muse-bridge-{uuid.uuid4().hex[:8]}",
        "model": model,
        "choices": [{
            "message": {
                "role": "assistant",
                "content": resp.get("content") or "",
                "tool_calls": tool_calls or None,
            },
            "finish_reason": resp.get("finish_reason")
            or ("tool_calls" if tool_calls else "stop"),
        }],
        "usage": {
            "prompt_tokens": int(usage.get("prompt_tokens") or 0),
            "completion_tokens": int(usage.get("completion_tokens") or 0),
        },
    }


def pending_requests() -> list:
    """工作者侧：列出待处理请求（供定时工作者与测试使用）。"""
    base = bridge_dir()
    _ensure_dirs(base)
    out = []
    for p in sorted((base / "req").glob("*.json")):
        if (base / "resp" / p.name).exists():
            continue
        try:
            out.append(json.loads(p.read_text(encoding="utf-8")))
        except (json.JSONDecodeError, OSError):
            continue
    return out


def respond(request_id: str, content: str = "", tool_calls: list = None,
            finish_reason: str = None, usage: dict = None) -> Path:
    """工作者侧：写回响应并归档请求。"""
    base = bridge_dir()
    _ensure_dirs(base)
    resp = {"content": content, "tool_calls": tool_calls or [],
            "finish_reason": finish_reason
            or ("tool_calls" if tool_calls else "stop"),
            "usage": usage or {}}
    resp_path = base / "resp" / f"{request_id}.json"
    _atomic_write(resp_path, resp)
    req_path = base / "req" / f"{request_id}.json"
    if req_path.exists():
        try:
            os.replace(req_path, base / "done" / f"{request_id}.req.json")
        except OSError:
            pass
    return resp_path
