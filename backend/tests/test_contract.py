"""v0.3 契约测试：FastAPI 关键端点响应 schema + MCP 工具契约。

MCP 契约覆盖 Sorftime 握手结构（JSON-RPC initialize→initialized→tools/list，
SSE 解析、needs_key 闸门）与本地工具注册表 schema（名称/描述/可调用）。
"""
import json

import pytest


# ---------- FastAPI 契约 ----------

def test_health_contract(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    body = r.json()
    for key in ("status", "engine_mode", "executor", "version", "demo_data", "knowledge"):
        assert key in body
    assert body["status"] == "ok"
    assert set(body["knowledge"]) == {"seed_present", "playbook_count"}


def test_hotspots_contract(client):
    r = client.get("/api/hotspots", params={"market": "all", "page": 1, "page_size": 5})
    assert r.status_code == 200
    body = r.json()
    # data_time 为 perf-2026-12-14 新增契约字段（热点缓存数据时间，供前端明示）
    assert set(body) == {"items", "total", "page", "page_size", "data_time"}
    item = body["items"][0]
    for key in ("id", "topic", "market", "heat", "velocity", "baseline_missing",
                "corroboration_score", "source_count", "evidence", "is_demo"):
        assert key in item
    assert isinstance(item["velocity"], (int, float))
    assert 0 <= item["corroboration_score"] <= 1


def test_profit_contract(client):
    r = client.post("/api/selection/profit", json={
        "price_cny": 200, "cost_cny": 90, "shipping_cny": 12,
        "platform_fee_rate": 0.08, "ad_rate": 0.10, "return_rate": 0.08,
        "return_loss_rate": 0.5, "fixed_cost_cny": 10000})
    assert r.status_code == 200
    body = r.json()
    for key in ("unit_profit", "margin_rate", "breakeven_units", "loss_warning", "breakdown"):
        assert key in body
    assert set(body["breakdown"]) == {"price", "cost", "shipping", "platform_fee",
                                      "ad_cost", "return_loss"}
    # 校验错误契约
    r = client.post("/api/selection/profit", json={"price_cny": 0, "cost_cny": 1})
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "validation_error"


def test_selection_analyze_contract(client):
    r = client.post("/api/selection/analyze", json={
        "keyword": "宠物用品", "market": "both", "budget_cny": 10000, "use_real": False})
    assert r.status_code == 200
    body = r.json()
    for key in ("keyword", "market", "weights_used", "candidates", "data_status"):
        assert key in body
    cand = body["candidates"][0]
    for key in ("id", "name", "scores", "total_score", "profit", "verdict", "provenance"):
        assert key in cand
    assert set(cand["scores"]) == {"demand", "competition", "margin", "trend", "risk"}
    assert cand["verdict"] in ("go", "watch", "no_go")
    assert cand["provenance"]["is_demo"] is True  # use_real=False 必须标注演示


def test_support_triage_contract(client):
    r = client.post("/api/support/triage", json={"text": "我的包裹到哪了"})
    assert r.status_code == 200
    body = r.json()
    for key in ("ticket_id", "category", "priority", "matched_rules", "policy_ids",
                "draft", "status", "handoff_path", "guardrail_tripped"):
        assert key in body
    assert body["category"] == "order_status" and body["status"] == "pending_approval"
    # 审批门契约：重复批准 409
    tid = body["ticket_id"]
    assert client.post(f"/api/support/tickets/{tid}/approve",
                       json={"approver": "tester"}).status_code == 200
    r = client.post(f"/api/support/tickets/{tid}/approve", json={"approver": "tester"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "conflict"


def test_analysis_contract(client):
    r = client.post("/api/analysis/start", json={"question": "宠物智能喂食器现在入场晚不晚", "market": "both"})
    assert r.status_code == 200
    body = r.json()
    for key in ("id", "question", "status", "plan", "claims", "evidence",
                "confidence", "conclusion", "critic"):
        assert key in body
    assert body["status"] == "completed"
    assert set(body["confidence"]) >= {"score", "level", "components"}
    assert 0 <= body["confidence"]["score"] <= 1
    aid = body["id"]
    r = client.get(f"/api/analysis/{aid}/trace")
    assert r.status_code == 200
    trace = r.json()
    assert trace["total"] > 0
    ev = trace["events"][0]
    for key in ("seq", "event_type", "agent", "executor", "model", "cost_note"):
        assert key in ev
    # 404 契约
    r = client.get("/api/analysis/nonexistent-id")
    assert r.status_code == 404 and r.json()["error"]["code"] == "not_found"


def test_error_envelope_contract(client):
    r = client.post("/api/analysis/start", json={"question": "  ", "market": "both"})
    assert r.status_code == 422
    err = r.json()["error"]
    assert set(err) == {"code", "message"}


# ---------- MCP 工具契约 ----------

def _sse(payload):
    return f"event: message\ndata: {json.dumps(payload)}\n\n"


def test_sorftime_handshake_contract():
    from app.sources.sorftime import SorftimeClient, PROTOCOL_VERSION
    calls = []

    def transport(payload, headers):
        calls.append((payload, headers))
        method = payload.get("method")
        if method == "initialize":
            return 200, {}, _sse({"jsonrpc": "2.0", "id": payload["id"],
                                  "result": {"protocolVersion": PROTOCOL_VERSION,
                                             "capabilities": {}}})
        if method == "notifications/initialized":
            return 202, {}, ""
        if method == "tools/list":
            return 200, {}, _sse({"jsonrpc": "2.0", "id": payload["id"],
                                  "result": {"tools": [{"name": "product_search"},
                                                       {"name": "keyword_trend"}]}})
        raise AssertionError(f"unexpected method {method}")

    client = SorftimeClient(transport=transport)
    tools = client.handshake()
    assert tools == ["product_search", "keyword_trend"]
    methods = [c[0]["method"] for c in calls]
    assert methods == ["initialize", "notifications/initialized", "tools/list"]
    init = calls[0][0]
    assert init["jsonrpc"] == "2.0" and init["params"]["protocolVersion"] == PROTOCOL_VERSION
    assert init["params"]["clientInfo"]["name"] == "CommercePilot"
    # 通知无 id，请求 id 单调
    assert "id" not in calls[1][0]
    assert calls[0][0]["id"] < calls[2][0]["id"]


def test_sorftime_needs_key_gate_contract(monkeypatch):
    monkeypatch.delenv("SORFTIME_KEY", raising=False)
    monkeypatch.delenv("SORFTIME_ACCOUNT_SK", raising=False)
    monkeypatch.delenv("SHOPME_OFFLINE", raising=False)
    from app.sources.sorftime import SorftimeClient

    def transport(payload, headers):
        if payload.get("method") == "tools/list":
            return 200, {}, _sse({"jsonrpc": "2.0", "id": payload["id"],
                                  "result": {"tools": [{"name": "NotAuthorization"}]}})
        return 200, {}, _sse({"jsonrpc": "2.0", "id": payload.get("id"), "result": {}})

    client = SorftimeClient(transport=transport)
    health = client.health()
    assert health["status"] == "needs_key"
    assert health["tools"] == ["NotAuthorization"]
    res = client.call_tool("product_search", {"keyword": "x"})
    assert res["error"]["code"] == "needs_key"


def test_local_tool_registry_contract():
    from app.agents.tools_registry import LOCAL_TOOLS, MCP_TOOL_SOURCES, build_sdk_tools
    # deep2-office：5 个办公工具经 register_all 注册进 LOCAL_TOOLS（幂等），
    # 先显式注册消除导入顺序依赖；2026-12-15 新增 sorftime_call 转发工具，
    # 契约口径为全站 13 个本地工具
    from app.services.office_registry import register_all
    register_all()
    assert set(LOCAL_TOOLS) == {"search_hotspots", "get_brand", "calc_profit",
                                "triage_ticket", "analyze_selection",
                                "list_data_sources", "list_brands",
                                "office_generate_report", "office_qa",
                                "office_extract_minutes", "office_analyze_sheet",
                                "office_data_snapshot", "sorftime_call"}
    for name, spec in LOCAL_TOOLS.items():
        assert callable(spec["fn"]), name
        assert isinstance(spec["description"], str) and spec["description"]
    for sid, spec in MCP_TOOL_SOURCES.items():
        assert "env" in spec and "enabled_by_default" in spec
    sdk_tools = build_sdk_tools()
    assert len(sdk_tools) == len(LOCAL_TOOLS)
    assert {t.name for t in sdk_tools} == set(LOCAL_TOOLS)


def test_tool_call_contracts():
    from app.agents.tools_registry import calc_profit_tool, triage_ticket, search_hotspots
    profit = calc_profit_tool(200, 90)
    assert set(profit) >= {"unit_profit", "margin_rate", "breakeven_units"}
    triage = triage_ticket("想退货退款")
    assert triage["category"] == "return" and triage["policy_ids"] == ["POL-RETURN-01"]
    hotspots = search_hotspots("all", 3)
    assert len(hotspots) == 3 and "velocity" in hotspots[0]


def test_fresh_db_without_init_db(tmp_path, monkeypatch):
    """回归（CI 红灯）：全新临时 DB、未调用 init_db 时查询路径自建 schema。

    CI 全新环境曾因 imports 表不存在使 test_tool_call_contracts 失败
    （search_hotspots → db.list_imports）。conn() 现幂等确保 schema。
    """
    monkeypatch.setenv("COMMERCEPILOT_DB_PATH", str(tmp_path / "fresh.db"))
    from app import db
    assert db.list_imports() == []
    db.add_import("regression", {"topic": "新品类", "heat": 42}, "2026-12-13T00:00:00+00:00")
    assert db.list_imports()[0]["topic"] == "新品类"
    from app.agents.tools_registry import search_hotspots
    hotspots = search_hotspots("all", 3)
    assert len(hotspots) == 3 and "velocity" in hotspots[0]
