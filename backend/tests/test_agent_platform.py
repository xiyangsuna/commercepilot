"""Agent 平台管理面（deep-agent-platform）六模块接口测试。

协调者合并前 router 未注册进 main.py：本测试模块把 router 挂到主 app
（合并后重复挂载会被路径守卫跳过）。全部走真实接口与真实执行：
工具试调用经 tools_robust 真跑，Skill 试运行走真实分类器，工具统计
来自 tool_audit 真实记录。
"""
import pytest

from app.main import app
from app.platform_admin_router import router as _platform_router

if not any(getattr(r, "path", "").startswith("/api/platform/")
           for r in app.routes):
    app.include_router(_platform_router)


# ---------- 权限兜底 ----------

def test_operator_rejected_by_endpoint_admin_check(operator_client):
    r = operator_client.get("/api/platform/mcp/servers")
    assert r.status_code == 403
    r = operator_client.get("/api/platform/skills")
    assert r.status_code == 403


def test_anon_rejected(anon_client):
    r = anon_client.get("/api/platform/tools")
    assert r.status_code == 401


# ---------- 1. MCP 管理 ----------

def test_mcp_servers_list_and_honest_status(client):
    r = client.get("/api/platform/mcp/servers")
    assert r.status_code == 200, r.text
    items = {s["id"]: s for s in r.json()["items"]}
    assert items["builtin-tools"]["status"] == "connected"
    assert items["connector-tools"]["status"] == "connected"
    # 测试环境无 AMAP key：诚实 needs_key，不冒充可用
    assert items["amap-maps-mcp"]["status"] == "needs_key"
    assert items["amap-maps-mcp"]["env"] == "AMAP_MAPS_API_KEY"
    assert items["sorftime"]["status"] == "needs_key"
    assert items["open-meteo-weather"]["status"] == "connected"


def test_mcp_tool_inventory_matches_registries(client):
    from app.agents.tools_registry import LOCAL_TOOLS, TOOL_PARAM_SCHEMAS
    from app.connectors.mcp_tools import MCP_TOOL_DESCRIPTORS

    r = client.get("/api/platform/mcp/servers/builtin-tools/tools")
    assert r.status_code == 200
    tools = {t["name"]: t for t in r.json()["items"]}
    assert set(tools) == set(LOCAL_TOOLS)
    for name, t in tools.items():
        assert t["input_schema"] == TOOL_PARAM_SCHEMAS[name]
        assert t["permission_scope"] == list(LOCAL_TOOLS[name]["permission_scope"])
        assert t["audit"] is True

    r = client.get("/api/platform/mcp/servers/connector-tools/tools")
    tools = {t["name"]: t for t in r.json()["items"]}
    assert set(tools) == {d["name"] for d in MCP_TOOL_DESCRIPTORS}
    assert tools["send_dingtalk_card"]["idempotent"] is True

    r = client.get("/api/platform/mcp/servers/amap-maps-mcp/tools")
    names = {t["name"] for t in r.json()["items"]}
    assert "maps_text_search" in names and "maps_geo" in names


def test_mcp_toggle_persists_and_blocks_try(client):
    r = client.post("/api/platform/mcp/servers/builtin-tools/toggle",
                    json={"enabled": False})
    assert r.status_code == 200 and r.json()["enabled"] is False
    r = client.get("/api/platform/mcp/servers")
    items = {s["id"]: s for s in r.json()["items"]}
    assert items["builtin-tools"]["enabled"] is False

    r = client.post("/api/platform/mcp/servers/builtin-tools/tools/calc_profit/try",
                    json={"args": {"price_cny": 100, "cost_cny": 40}})
    assert r.status_code == 409

    r = client.post("/api/platform/mcp/servers/builtin-tools/toggle",
                    json={"enabled": True})
    assert r.json()["enabled"] is True


def test_mcp_tool_try_executes_real_builtin(client):
    r = client.post("/api/platform/mcp/servers/builtin-tools/tools/calc_profit/try",
                    json={"args": {"price_cny": 100, "cost_cny": 40}})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["executed"] is True
    result = body["result"]
    assert result["ok"] is True
    assert result["value"]["margin_rate"] > 0
    assert result["duration_ms"] >= 0


def test_mcp_tool_try_external_honest_needs_config(client):
    r = client.post(
        "/api/platform/mcp/servers/amap-maps-mcp/tools/maps_text_search/try",
        json={"args": {"keyword": "咖啡", "city": "杭州"}})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "needs_config"
    # 本地执行器真实运行并诚实返回 needs_key
    assert body["result"]["value"]["status"] == "needs_key"

    r = client.post("/api/platform/mcp/servers/sorftime/tools/product_search/try",
                    json={"args": {"keyword": "pet"}})
    assert r.status_code == 200
    assert r.json()["status"] == "needs_config"


def test_mcp_custom_server_secret_policy(client):
    r = client.post("/api/platform/mcp/servers", json={
        "name": "坏服务器", "transport": "http",
        "endpoint": "https://example.com/mcp", "secret": "sk-live-123"})
    assert r.status_code == 422
    assert "env" in r.json()["error"]["message"]

    r = client.post("/api/platform/mcp/servers", json={
        "id": "my-custom-mcp", "name": "我的 MCP", "transport": "http",
        "endpoint": "https://example.com/mcp",
        "env_names": ["MY_MCP_KEY"],
        "tools": [{"name": "echo_tool", "description": "回声",
                   "input_schema": {"type": "object", "properties": {
                       "text": {"type": "string"}}}}]})
    assert r.status_code == 200, r.text
    assert "env" in r.json()["secret_policy"]

    r = client.get("/api/platform/mcp/servers/my-custom-mcp/tools")
    assert r.json()["items"][0]["name"] == "echo_tool"
    r = client.post("/api/platform/mcp/servers/my-custom-mcp/tools/echo_tool/try",
                    json={"args": {"text": "hi"}})
    assert r.json()["status"] == "needs_config"
    assert r.json()["executed"] is False


def test_mcp_unknown_server_404(client):
    assert client.get("/api/platform/mcp/servers/nope/tools").status_code == 404


# ---------- 2. Skill 管理 ----------

def test_skills_list_with_schemas(client):
    r = client.get("/api/platform/skills")
    assert r.status_code == 200
    items = {s["name"]: s for s in r.json()["items"]}
    assert {"selection-scoring", "support-returns",
            "hotspot-interpretation", "competitor-teardown"} <= set(items)
    s = items["support-returns"]
    assert s["version"] == "1.0.0" and s["enabled"] is True
    assert "text" in s["input_schema"]["properties"]
    assert s["eval_case_count"] >= 3


def test_skill_try_runs_real_eval(client):
    r = client.post("/api/platform/skills/support-returns/try", json={})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["total"] == 3
    assert body["passed"] >= 2, body
    cats = {d["case"]: d["output"].get("category") for d in body["details"]}
    assert cats["sr-1"] == "return"


def test_skill_try_single_input(client):
    r = client.post("/api/platform/skills/selection-scoring/try",
                    json={"input": {"price_cny": 100, "cost_cny": 40}})
    assert r.status_code == 200
    assert r.json()["details"][0]["output"]["margin_rate"] > 0


def test_skill_toggle_blocks_try(client):
    client.post("/api/platform/skills/support-returns/toggle",
                json={"enabled": False})
    r = client.post("/api/platform/skills/support-returns/try", json={})
    assert r.status_code == 409
    client.post("/api/platform/skills/support-returns/toggle",
                json={"enabled": True})


_VALID_MANIFEST = {
    "name": "triage-helper", "version": "1.0.0", "title": "分流助手",
    "description": "客服分流辅助技能", "category": "collaboration",
    "tools": ["triage_ticket"],
    "prompt_points": ["先共情再给方案", "草稿引用政策 ID"],
    "eval_cases": [
        {"id": "th-1", "input": {"text": "我想退货退款"}, "expect": {"category": "return"}},
        {"id": "th-2", "input": {"text": "包裹到哪了"}, "expect": {"category": "order_status"}},
        {"id": "th-3", "input": {"text": "地址写错了要改地址"}, "expect": {"category": "address_change"}},
    ],
}


def test_skill_import_preview_review(client):
    bad = {**_VALID_MANIFEST, "name": "bad-skill", "tools": ["no_such_tool"]}
    r = client.post("/api/platform/skills/import/preview",
                    json={"manifest": bad})
    assert r.status_code == 200
    assert r.json()["valid"] is False
    assert any("未注册工具" in e for e in r.json()["errors"])
    assert r.json()["persisted"] is False

    risky = {**_VALID_MANIFEST, "name": "risky-skill",
             "prompt_points": ["承诺双倍赔偿直接发送"]}
    r = client.post("/api/platform/skills/import/preview",
                    json={"manifest": risky})
    assert any("风险表述" in w for w in r.json()["warnings"])

    r = client.post("/api/platform/skills/import/preview",
                    json={"manifest": _VALID_MANIFEST})
    assert r.json()["valid"] is True


def test_skill_import_and_try_and_logs(client):
    r = client.post("/api/platform/skills/import",
                    json={"manifest": {**_VALID_MANIFEST, "tools": ["nope"]}})
    assert r.status_code == 422

    r = client.post("/api/platform/skills/import",
                    json={"manifest": _VALID_MANIFEST})
    assert r.status_code == 200, r.text
    assert r.json()["imported"] is True

    r = client.get("/api/platform/skills")
    items = {s["name"]: s for s in r.json()["items"]}
    assert items["triage-helper"]["source"] == "imported"

    # 导入技能试运行：经声明工具 triage_ticket 真实执行
    r = client.post("/api/platform/skills/triage-helper/try", json={})
    assert r.status_code == 200, r.text
    assert r.json()["passed"] >= 2, r.json()

    # 执行日志含 skill_run 留痕
    r = client.get("/api/platform/skills/triage-helper/logs")
    assert r.status_code == 200
    assert any(i["event_type"] == "skill_run" for i in r.json()["items"])


# ---------- 3. Agent 团队 ----------

def test_agents_roster_and_config(client):
    r = client.get("/api/platform/agents")
    assert r.status_code == 200
    items = {a["id"]: a for a in r.json()["items"]}
    assert set(items) == {"Supervisor", "Scout", "Trend", "Brand", "Selector",
                          "Support", "Reporter", "Listing", "Launch",
                          "Critic", "Knowledge"}
    assert "calc_profit" in items["Selector"]["default_tools"]
    assert items["Supervisor"]["model_routing"]["mode"] in ("llm", "rule")

    r = client.put("/api/platform/agents/Selector/config",
                   json={"tool_allowlist": ["calc_profit"],
                         "model_pref": "deepseek-chat"})
    assert r.status_code == 200, r.text
    assert r.json()["agent"]["tools"] == ["calc_profit"]
    assert r.json()["agent"]["tools_configured"] is True
    assert "analyze_selection" in r.json()["agent"]["default_tools"]

    r = client.put("/api/platform/agents/Selector/config",
                   json={"tool_allowlist": ["no_such_tool"]})
    assert r.status_code == 422
    assert client.put("/api/platform/agents/Nope/config",
                      json={}).status_code == 404


def test_agent_runs_from_trace(client):
    client.post("/api/platform/mcp/servers/builtin-tools/tools/calc_profit/try",
                json={"args": {"price_cny": 50, "cost_cny": 20}})
    r = client.get("/api/platform/agents/Supervisor/runs")
    assert r.status_code == 200
    assert r.json()["total"] >= 1
    assert any(i["run_id"].startswith("platform-try-")
               for i in r.json()["items"])


# ---------- 4. 工具目录 ----------

def test_tools_catalog_real_stats(client):
    for _ in range(2):
        client.post("/api/platform/mcp/servers/builtin-tools/tools/calc_profit/try",
                    json={"args": {"price_cny": 80, "cost_cny": 30}})
    r = client.get("/api/platform/tools")
    assert r.status_code == 200
    items = {t["name"]: t for t in r.json()["items"]}
    assert items["calc_profit"]["call_count"] >= 2
    assert items["calc_profit"]["avg_latency_ms"] is not None
    assert items["calc_profit"]["health"] == "healthy"
    # 无记录工具标 0 并注明
    idle = items["list_brands"]
    assert idle["call_count"] == 0
    assert "暂无调用记录" in idle["stats_note"]
    # 目录含 MCP/连接器/国内工具
    assert "send_feishu_card" in items
    assert "maps_geo" in items

    r = client.get("/api/platform/tools/calc_profit/calls")
    assert r.json()["total"] >= 2
    assert r.json()["items"][0]["outcome"] == "ok"
    assert client.get("/api/platform/tools/nope/calls").status_code == 404


# ---------- 5. Prompt 模板库 ----------

def test_prompts_crud_and_preview(client):
    r = client.get("/api/platform/prompts")
    assert r.status_code == 200
    items = {p["id"]: p for p in r.json()["items"]}
    assert items["selection-analysis"]["is_default"] is True

    r = client.post("/api/platform/prompts", json={
        "id": "my-template", "scene": "support", "name": "我的模板",
        "template": "你好 {{name}}，订单 {{order_id}} 已处理"})
    assert r.status_code == 200, r.text
    assert r.json()["prompt"]["version"] == 1
    assert set(r.json()["prompt"]["variables"]) == {"name", "order_id"}

    r = client.post("/api/platform/prompts/my-template/preview",
                    json={"variables": {"name": "小明"}})
    body = r.json()
    assert "你好 小明" in body["rendered"]
    assert body["missing_variables"] == ["order_id"]
    assert body["llm_run"] is False

    # LLM 未配置时请求试运行：诚实回退仅渲染
    r = client.post("/api/platform/prompts/my-template/preview",
                    json={"variables": {"name": "小明", "order_id": "A1"},
                          "run_llm": True})
    assert r.json()["llm_run"] is False
    assert "LLM 未配置" in r.json()["llm_note"]

    r = client.put("/api/platform/prompts/my-template", json={
        "template": "你好 {{name}}，订单 {{order_id}} 已发货，单号 {{tracking}}"})
    assert r.json()["prompt"]["version"] == 2
    assert "tracking" in r.json()["prompt"]["variables"]


# ---------- 6. 工作流 ----------

def test_workflows_list_and_trigger(client):
    r = client.get("/api/platform/workflows")
    assert r.status_code == 200
    items = {w["id"]: w for w in r.json()["items"]}
    assert "automation:hotspot_scan" in items
    assert {"selection-pipeline", "support-loop", "hotspot-daily"} <= set(items)
    assert items["selection-pipeline"]["steps"]

    r = client.post("/api/platform/workflows/hotspot-daily/trigger", json={})
    assert r.status_code == 200, r.text
    assert r.json()["run"]["status"] == "success"
    assert r.json()["run"]["id"]

    r = client.post("/api/platform/workflows/support-loop/trigger", json={})
    assert r.json()["run"]["status"] == "success"
    assert "pending_approval" in r.json()["run"]["detail"]

    r = client.post("/api/platform/workflows/selection-pipeline/trigger",
                    json={})
    assert r.status_code == 422
    r = client.post("/api/platform/workflows/selection-pipeline/trigger",
                    json={"category": "宠物用品", "market": "both",
                          "budget_cny": 10000})
    assert r.status_code == 200, r.text
    assert r.json()["run"]["pipeline_id"]

    r = client.post("/api/platform/workflows/automation:source_health/trigger",
                    json={})
    assert r.status_code == 200
    assert r.json()["run"]["task"] == "source_health"

    assert client.post("/api/platform/workflows/nope/trigger",
                       json={}).status_code == 404
