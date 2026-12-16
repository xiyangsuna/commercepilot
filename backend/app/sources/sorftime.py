"""Sorftime MCP 客户端骨架（Streamable HTTP，JSON-RPC）。

协议依据 docs/v02-sources-probe.md 实测（2026-12-13）：
- 端点 https://mcp.sorftime.com/（SORFTIME_MCP_URL 可覆盖）；响应为 SSE 帧，
  逐行解析 data: 载荷
- 服务端无状态：不返回 Mcp-Session-Id；若未来返回则回传（兼容逻辑）
- 无有效 key 时 tools/list 只返回伪工具 NotAuthorization，tools/call 返回
  isError + "Authentication required" → 状态 needs_key（不重试）
- Key 注入：Authorization: Bearer <key>（环境变量 SORFTIME_KEY，
  兼容 SORFTIME_ACCOUNT_SK）；key 不进 URL 日志
- 错误分类：needs_key / unreachable / ok（quota_exhausted 子态预留）
"""
import json, os, threading, time

from .public_sources import make_client

DEFAULT_URL = "https://mcp.sorftime.com/"
PROTOCOL_VERSION = "2025-03-26"
HEALTH_CACHE_TTL = 600

_lock = threading.Lock()
_health_cache = {"at": 0.0, "value": None}

def _api_key():
    return os.environ.get("SORFTIME_KEY") or os.environ.get("SORFTIME_ACCOUNT_SK")

def _parse_sse(text: str):
    """从 SSE 文本中取最后一个 JSON-RPC 载荷；纯 JSON 亦可。"""
    if not text:
        return None
    payloads = []
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("data:"):
            payloads.append(line[5:].strip())
    candidates = payloads or [text.strip()]
    for cand in reversed(candidates):
        try:
            return json.loads(cand)
        except (ValueError, TypeError):
            continue
    return None

class SorftimeClient:
    def __init__(self, transport=None, url=None):
        # transport(payload_dict, headers) -> (status, headers_dict, body_text)；测试注入
        self._transport = transport
        self.url = url or os.environ.get("SORFTIME_MCP_URL") or DEFAULT_URL
        self._session_id = None
        self._req_id = 0

    def _headers(self):
        h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        key = _api_key()
        if key:
            h["Authorization"] = f"Bearer {key}"
        if self._session_id:
            h["Mcp-Session-Id"] = self._session_id
        return h

    def _rpc(self, method, params=None, notification=False):
        payload = {"jsonrpc": "2.0", "method": method}
        if not notification:
            self._req_id += 1
            payload["id"] = self._req_id
        if params is not None:
            payload["params"] = params
        if self._transport is not None:
            status, headers, text = self._transport(payload, self._headers())
        else:
            with make_client(15) as c:
                r = c.post(self.url, headers=self._headers(), json=payload)
                status, headers, text = r.status_code, dict(r.headers), r.text
        sid = headers.get("mcp-session-id") or headers.get("Mcp-Session-Id")
        if sid:
            self._session_id = sid
        if status >= 500:
            raise ConnectionError(f"Sorftime HTTP {status}")
        if notification:
            return None
        parsed = _parse_sse(text)
        if parsed is None:
            raise ConnectionError(f"Sorftime 响应不可解析（HTTP {status}）: {text[:120]}")
        if "error" in parsed:
            raise ConnectionError(f"Sorftime JSON-RPC error: {parsed['error']}")
        return parsed.get("result") or {}

    def handshake(self):
        """initialize → notifications/initialized → tools/list。返回工具名列表。"""
        self._rpc("initialize", {
            "protocolVersion": PROTOCOL_VERSION, "capabilities": {},
            "clientInfo": {"name": "CommercePilot", "version": "0.2.0"}})
        self._rpc("notifications/initialized", notification=True)
        result = self._rpc("tools/list", {})
        return [t.get("name", "") for t in result.get("tools", [])]

    def health(self) -> dict:
        if os.environ.get("SHOPME_OFFLINE") == "1":
            return {"status": "unreachable", "detail": "离线模式（SHOPME_OFFLINE=1）", "tools": [], "tool_count": 0}
        try:
            tools = self.handshake()
        except Exception as e:
            return {"status": "unreachable", "detail": f"握手失败: {type(e).__name__}: {e}", "tools": [], "tool_count": 0}
        if not tools or tools == ["NotAuthorization"] or "NotAuthorization" in tools:
            return {"status": "needs_key",
                    "detail": "握手成功但工具目录被鉴权闸门隐藏（仅 NotAuthorization）；请在 open.sorftime.com 免费领取 Account-SK 并配置 SORFTIME_KEY",
                    "tools": tools, "tool_count": len(tools)}
        return {"status": "ok", "detail": f"握手成功，真工具目录 {len(tools)} 个",
                "tools": tools, "tool_count": len(tools)}

    def call_tool(self, name: str, arguments: dict = None) -> dict:
        if not _api_key():
            return {"error": {"code": "needs_key",
                    "message": "未配置 SORFTIME_KEY，Sorftime 数据工具不可用；跨境结论覆盖有限（公开源）"}}
        try:
            self.handshake()
            result = self._rpc("tools/call", {"name": name, "arguments": arguments or {}})
        except Exception as e:
            return {"error": {"code": "unreachable", "message": f"{type(e).__name__}: {e}"}}
        if result.get("isError"):
            text = " ".join(c.get("text", "") for c in result.get("content", []) if isinstance(c, dict))
            if "Authentication required" in text:
                return {"error": {"code": "needs_key", "message": "Sorftime 鉴权失败（Authentication required），请检查 SORFTIME_KEY"}}
            if any(k in text.lower() for k in ("credit", "quota", "insufficient")):
                return {"error": {"code": "quota_exhausted", "message": f"Sorftime 额度不足: {text[:200]}"}}
            return {"error": {"code": "tool_error", "message": text[:300]}}
        contents = result.get("content", [])
        texts = [c.get("text", "") for c in contents if isinstance(c, dict) and c.get("type") == "text"]
        parsed = None
        if texts:
            try: parsed = json.loads(texts[0])
            except (ValueError, TypeError): parsed = None
        return {"result": parsed if parsed is not None else texts, "is_error": False}

_client = None

def get_client() -> SorftimeClient:
    global _client
    if _client is None:
        _client = SorftimeClient()
    return _client

def health(cached: bool = True) -> dict:
    now = time.time()
    with _lock:
        if cached and _health_cache["value"] and now - _health_cache["at"] < HEALTH_CACHE_TTL:
            return _health_cache["value"]
    value = get_client().health()
    with _lock:
        _health_cache.update({"at": now, "value": value})
    return value

def static_status() -> dict:
    """不发网络请求的静态状态（供 /api/sources 列表快速返回）。

    MCP 健康唯一口径：mcp_adapters.mcp_health('sorftime') 转调此处，
    needs_key 语义全仓一致（无 key 即 needs_key，与端点 env 无关）。
    """
    if _api_key():
        return {"status": "available", "detail": "已配置 SORFTIME_KEY，健康状态以 /api/sources/refresh 探活为准"}
    return {"status": "needs_key",
            "detail": "未配置 SORFTIME_KEY：握手可达但工具目录被鉴权闸门隐藏（NotAuthorization）；open.sorftime.com 免费领取 Account-SK"}


def has_api_key() -> bool:
    return bool(_api_key())


def tool_gate_status() -> dict:
    """Agent 工具环闸门状态：Sorftime 工具注册可见性与可用性判定。

    无 key：工具仍注册进模型工具集，但标记不可用（描述明示 + 调用返回
    needs_key，不发网络请求）；有 key：可调用（真调用走 call_tool 的
    握手与错误分类）。"""
    st = static_status()
    return {"available": st["status"] == "available",
            "status": st["status"], "detail": st["detail"]}
