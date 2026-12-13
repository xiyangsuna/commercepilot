import json
from app.sources.sorftime import SorftimeClient, static_status, _parse_sse

def _sse(payload):
    return f"event: message\ndata: {json.dumps(payload)}\n\n"

def _transport_factory(tools, call_result=None):
    def transport(payload, headers):
        method = payload.get("method")
        if method == "initialize":
            return 200, {}, _sse({"jsonrpc": "2.0", "id": payload["id"],
                                  "result": {"protocolVersion": "2025-03-26",
                                             "serverInfo": {"name": "Sorftime MCP", "version": "1.1.8"}}})
        if method == "notifications/initialized":
            return 202, {}, ""
        if method == "tools/list":
            return 200, {}, _sse({"jsonrpc": "2.0", "id": payload["id"],
                                  "result": {"tools": [{"name": t} for t in tools]}})
        if method == "tools/call":
            return 200, {}, _sse({"jsonrpc": "2.0", "id": payload["id"], "result": call_result})
        return 200, {}, _sse({"jsonrpc": "2.0", "id": payload.get("id"), "result": {}})
    return transport

def test_parse_sse():
    assert _parse_sse(_sse({"a": 1})) == {"a": 1}
    assert _parse_sse('{"b": 2}') == {"b": 2}
    assert _parse_sse("") is None

def test_health_needs_key(client, monkeypatch):
    monkeypatch.delenv("SHOPME_OFFLINE", raising=False)
    c = SorftimeClient(transport=_transport_factory(["NotAuthorization"]))
    h = c.health()
    assert h["status"] == "needs_key"
    assert h["tools"] == ["NotAuthorization"]

def test_health_ok(client, monkeypatch):
    monkeypatch.delenv("SHOPME_OFFLINE", raising=False)
    monkeypatch.setenv("SORFTIME_KEY", "sk-test")
    c = SorftimeClient(transport=_transport_factory(["product_search", "keyword_trend"]))
    h = c.health()
    assert h["status"] == "ok" and h["tool_count"] == 2

def test_health_unreachable(client, monkeypatch):
    monkeypatch.delenv("SHOPME_OFFLINE", raising=False)
    def boom(payload, headers):
        raise ConnectionError("dns fail")
    c = SorftimeClient(transport=boom)
    assert c.health()["status"] == "unreachable"

def test_call_tool_without_key(client):
    c = SorftimeClient(transport=_transport_factory(["NotAuthorization"]))
    res = c.call_tool("product_search", {"keyword": "pet feeder"})
    assert res["error"]["code"] == "needs_key"

def test_call_tool_auth_required(client, monkeypatch):
    monkeypatch.setenv("SORFTIME_KEY", "sk-invalid")
    call_result = {"content": [{"type": "text", "text": "Authentication required"}], "isError": True}
    c = SorftimeClient(transport=_transport_factory(["NotAuthorization"], call_result))
    res = c.call_tool("product_search", {"keyword": "x"})
    assert res["error"]["code"] == "needs_key"

def test_call_tool_success(client, monkeypatch):
    monkeypatch.setenv("SORFTIME_KEY", "sk-test")
    call_result = {"content": [{"type": "text", "text": json.dumps({"items": [1, 2]})}], "isError": False}
    c = SorftimeClient(transport=_transport_factory(["product_search"], call_result))
    res = c.call_tool("product_search", {"keyword": "x"})
    assert res["result"] == {"items": [1, 2]}

def test_static_status_and_sources(client):
    assert static_status()["status"] == "needs_key"
    r = client.get("/api/sources")
    items = {s["id"]: s for s in r.json()["items"]}
    assert items["sorftime"]["health_status"] == "needs_key"
    assert items["shopme"]["status"] == "needs_key"
    assert "api.shopmeagent.com" in items["shopme"]["data_egress"]
    assert items["weibo-hotsearch"]["ttl_seconds"] == 300
    assert items["zhihu-hot"]["status"] == "failed"
