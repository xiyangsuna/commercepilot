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


class BridgeSourceError(RuntimeError):
    """桥接源头服务返回错误（鉴权/服务异常等，不回退文件队列）。"""


class BridgeSourceUnreachable(BridgeSourceError):
    """桥接源头不可达且无文件队列兜底（远端源头）：调用方回退规则模式。

    与文件队列回退的区别：远端源头（隧道地址）时本地队列没有工作者，
    长等只会超时；直接判不可达，分析链路降级规则执行器并明示。
    """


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


# ---- HTTP 源头（scripts/muse_bridge_source.py，OpenAI 兼容） ----

_SOURCE_STATUS_CACHE: dict = {"ts": 0.0, "value": None}


def source_base_url() -> str:
    """桥接源头基址（OpenAI 兼容 /v1）。

    env 别名 MUSE_BRIDGE_BASE_URL（优先）/ MUSE_BRIDGE_SOURCE_URL，
    解析与 /v1 补齐统一走 config.bridge_base_url()。
    """
    from ..config import bridge_base_url
    return bridge_base_url()


def source_token() -> str:
    """桥接源头 Bearer token（env MUSE_BRIDGE_SOURCE_TOKEN，只读不落盘）。"""
    return os.environ.get("MUSE_BRIDGE_SOURCE_TOKEN", "").strip()


def _source_health_url() -> str:
    base = source_base_url()
    return (base[:-3] if base.endswith("/v1") else base) + "/health"


def source_status(force: bool = False, transport=None) -> dict:
    """源头健康状态（5 秒缓存）：供供应商页展示与调用前探活。

    返回 {configured, healthy, base_url, latency_ms, pending_requests,
    last_call_latency_ms, last_call_status, error}；不含 token 明文。
    """
    now = time.time()
    if not force and _SOURCE_STATUS_CACHE["value"] is not None \
            and now - _SOURCE_STATUS_CACHE["ts"] < 5.0:
        return dict(_SOURCE_STATUS_CACHE["value"])
    status = {"configured": bool(source_token()), "healthy": False,
              "base_url": source_base_url(), "latency_ms": None,
              "pending_requests": None, "last_call_latency_ms": None,
              "last_call_status": None, "error": ""}
    try:
        import httpx
        t0 = time.time()
        client = httpx.Client(timeout=2.0, transport=transport,
                              trust_env=False)
        try:
            resp = client.get(_source_health_url())
        finally:
            client.close()
        status["latency_ms"] = int((time.time() - t0) * 1000)
        if resp.status_code == 200:
            data = resp.json()
            status["healthy"] = data.get("status") == "ok"
            status["pending_requests"] = data.get("pending_requests")
            last = data.get("last_call") or {}
            status["last_call_latency_ms"] = last.get("latency_ms")
            status["last_call_status"] = last.get("status")
        else:
            status["error"] = f"HTTP {resp.status_code}"
    except Exception as e:  # 源头不可达：明示原因，调用侧按回退策略处理
        status["error"] = f"{type(e).__name__}: {e}"
    if status["healthy"]:
        status["fallback_notice"] = ""
    else:
        from ..config import bridge_queue_fallback_allowed
        status["fallback_notice"] = (
            "桥接源头不可达，调用自动回退本地文件队列"
            if bridge_queue_fallback_allowed()
            else "桥接源头不可达，已回退规则模式")
    _SOURCE_STATUS_CACHE.update({"ts": now, "value": dict(status)})
    return status


def submit_via_source(messages: list, tools: list = None,
                      max_tokens: int = None,
                      model: str = "muse-spark-1.3-bridge",
                      timeout_s: float = None, actor: str = "system",
                      role: str = "", transport=None) -> dict:
    """经 HTTP 源头提交（调用方须已通过所有者守卫）。

    传输层失败（连接错误）抛 ConnectionError 供上层回退文件队列；
    源头明确拒绝/超时（401/403/504）抛 BridgeForbidden/BridgeTimeout/
    BridgeSourceError，不回退（避免重复入队或掩盖配置问题）。
    """
    import httpx
    if timeout_s is None:
        timeout_s = float(os.environ.get("MUSE_BRIDGE_TIMEOUT_S", "240"))
    payload = {"model": model, "messages": messages, "temperature": 0}
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"
    if max_tokens:
        payload["max_tokens"] = max_tokens
    headers = {"Content-Type": "application/json",
               "Authorization": f"Bearer {source_token()}",
               "X-Bridge-Actor": actor}
    if role:
        headers["X-Bridge-Role"] = role
    client = httpx.Client(timeout=timeout_s + 15.0, transport=transport,
                          trust_env=False)
    try:
        resp = client.post(f"{source_base_url()}/chat/completions",
                           headers=headers, json=payload)
    except httpx.ConnectError as e:
        raise ConnectionError(f"桥接源头不可达：{e}") from e
    except httpx.TimeoutException as e:
        raise BridgeTimeout(
            f"桥接源头等待超时（{timeout_s:.0f}s）：{e}") from e
    finally:
        client.close()
    if resp.status_code == 200:
        return resp.json()
    try:
        msg = (resp.json().get("error") or {}).get("message") or resp.text[:200]
    except Exception:
        msg = resp.text[:200]
    if resp.status_code == 403:
        raise BridgeForbidden(msg)
    if resp.status_code == 504:
        raise BridgeTimeout(msg)
    if resp.status_code == 401:
        raise BridgeSourceError(
            "桥接源头鉴权失败（MUSE_BRIDGE_SOURCE_TOKEN 与源头 .env 不一致）："
            + msg)
    raise BridgeSourceError(f"桥接源头 HTTP {resp.status_code}：{msg}")


def submit_preferred(messages: list, tools: list = None,
                     max_tokens: int = None,
                     model: str = "muse-spark-1.3-bridge",
                     timeout_s: float = None, poll_s: float = 2.0,
                     transport=None) -> tuple:
    """优先 HTTP 源头；不可达时按回退策略处理，返回 (OpenAI 形状, 传输方式)。

    所有者守卫先行（非 owner 直接拒绝且不入队、不发请求）。
    回退策略（config.bridge_queue_fallback_allowed）：
    - 源头在本机：健康检查失败/连接错误 → 回退文件队列 submit()；
    - 源头在远端（隧道地址，如 Mac 本地连源头）：本地队列没有工作者，
      直接抛 BridgeSourceUnreachable，调用方回退规则模式并明示降级，
      不长等超时、不伪装 LLM 在跑。
    未配置 token 时保持旧口径：文件队列（本机工作者作答）。
    """
    actor = _guard_owner_only()
    role = ""
    try:
        from ..config import bridge_queue_fallback_allowed, current_actor
        role = (current_actor.get() or {}).get("role", "")
    except Exception:
        bridge_queue_fallback_allowed = lambda: True  # noqa: E731
    if source_token():
        st = source_status(transport=transport)
        if st["healthy"]:
            try:
                raw = submit_via_source(
                    messages, tools=tools, max_tokens=max_tokens,
                    model=model, timeout_s=timeout_s, actor=actor,
                    role=role, transport=transport)
                return raw, "source"
            except ConnectionError as e:
                if not bridge_queue_fallback_allowed():
                    raise BridgeSourceUnreachable(
                        f"桥接源头不可达（{source_base_url()}），"
                        "已回退规则模式") from e
                # 源头中途不可达 → 回退文件队列
        elif not bridge_queue_fallback_allowed():
            raise BridgeSourceUnreachable(
                f"桥接源头不可达（{source_base_url()}："
                f"{st.get('error') or '无响应'}），已回退规则模式")
    raw = submit(messages, tools=tools, max_tokens=max_tokens, model=model,
                 timeout_s=timeout_s, poll_s=poll_s)
    return raw, "file-queue"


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
