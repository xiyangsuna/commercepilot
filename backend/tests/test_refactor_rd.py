"""refactor-rd：Agent 平台三段式详情/试运行 + 管理面四件接口测试。

全部走真实接口与真实执行：Agent 试运行经 tools_robust 真跑只读工具，
版本快照/工具级开关落库后回读验证，用量归集用真实写入的 llm_usage
台账行验证（写入走 llm_client.record_usage 真实落账路径）。
"""
import pytest

from app.main import app
from app.platform_admin_router import router as _platform_router

if not any(getattr(r, "path", "").startswith("/api/platform/")
           for r in app.routes):
    app.include_router(_platform_router)


# ---------- 详情端点 ----------

def test_mcp_server_detail_with_tool_stats(client):
    r = client.get("/api/platform/mcp/servers/builtin-tools")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["authorized"] is True
    assert body["metrics_basis"]
    tools = {t["name"]: t for t in body["tools"]}
    t = tools["search_hotspots"]
    assert t["input_schema"]["type"] == "object"
    assert t["audit"] is True and t["enabled"] is True
    assert t["authorized"] is True
    assert "call_count" in t and "error_rate" in t
    assert client.get("/api/platform/mcp/servers/nope").status_code == 404


def test_skill_detail_schemas_and_cases(client):
    r = client.get("/api/platform/skills")
    name = r.json()["items"][0]["name"]
    r = client.get(f"/api/platform/skills/{name}")
    assert r.status_code == 200, r.text
    skill = r.json()["skill"]
    assert skill["input_schema"]["type"] == "object"
    assert skill["output_schema"]["type"] == "object"
    assert skill["eval_case_count"] >= 1
    assert skill["version"]
    assert client.get("/api/platform/skills/nope-skill").status_code == 404


def test_tool_detail_and_try(client):
    r = client.get("/api/platform/tools/search_hotspots")
    assert r.status_code == 200, r.text
    assert r.json()["tool"]["name"] == "search_hotspots"
    assert r.json()["metrics_basis"]
    r = client.post("/api/platform/tools/search_hotspots/try",
                    json={"args": {"market": "all", "limit": 3}})
    assert r.status_code == 200, r.text
    assert r.json()["executed"] is True
    assert r.json()["result"]["ok"] is True
    # 试调用留痕后详情统计可见
    r = client.get("/api/platform/tools/search_hotspots")
    assert r.json()["tool"]["call_count"] >= 1
    assert len(r.json()["recent_calls"]) >= 1
    assert client.get("/api/platform/tools/nope_tool").status_code == 404


def test_prompt_detail_version_history(client):
    r = client.get("/api/platform/prompts/selection-analysis")
    assert r.status_code == 200, r.text
    before = r.json()["prompt"]["version"]
    r = client.put("/api/platform/prompts/selection-analysis", json={
        "scene": "selection", "name": "选品分析结论",
        "template": "针对「{{keyword}}」给出结论，预算 ¥{{budget_cny}}。"})
    assert r.status_code == 200, r.text
    r = client.get("/api/platform/prompts/selection-analysis")
    body = r.json()
    assert body["prompt"]["version"] == before + 1
    assert len(body["history"]) >= 1
    assert body["history"][0]["version"] == before
    assert {v["name"] for v in body["variable_details"]} == {"keyword", "budget_cny"}


def test_workflow_detail_chain_and_runs(client):
    r = client.post("/api/platform/workflows/support-loop/trigger", json={})
    assert r.status_code == 200, r.text
    r = client.get("/api/platform/workflows/support-loop")
    assert r.status_code == 200, r.text
    body = r.json()
    assert [c["step"] for c in body["chain"]][0] == "工单分流"
    assert len(body["runs"]) >= 1
    assert body["runs"][0]["task"] == "support_loop_sweep"
    assert client.get("/api/platform/workflows/nope").status_code == 404


# ---------- 列表筛选 ----------

def test_list_filters(client):
    r = client.get("/api/platform/mcp/servers", params={"status": "needs_key"})
    assert all(s["status"] == "needs_key" for s in r.json()["items"])
    r = client.get("/api/platform/tools", params={"q": "hotspot"})
    assert r.json()["items"] and all(
        "hotspot" in t["name"] for t in r.json()["items"])
    assert r.json()["metrics_basis"]
    r = client.get("/api/platform/agents", params={"q": "Scout"})
    assert [a["id"] for a in r.json()["items"]] == ["Scout"]
    r = client.get("/api/platform/workflows", params={"status": "pipeline"})
    assert [w["id"] for w in r.json()["items"]] == ["selection-pipeline"]
    r = client.get("/api/platform/skills", params={"status": "disabled"})
    assert all(not s["enabled"] for s in r.json()["items"])


# ---------- Agent 版本与试运行 ----------

def test_agent_config_versions(client):
    r = client.get("/api/platform/agents/Scout/versions")
    assert r.json()["current_version"] == 0
    r = client.put("/api/platform/agents/Scout/config", json={
        "tool_allowlist": ["search_hotspots", "list_data_sources"],
        "model_pref": ""})
    assert r.status_code == 200, r.text
    assert r.json()["version"] == 1
    r = client.put("/api/platform/agents/Scout/config", json={
        "tool_allowlist": ["search_hotspots"], "model_pref": "deepseek-chat"})
    assert r.json()["version"] == 2
    assert "list_data_sources" in r.json()["version_summary"]
    r = client.get("/api/platform/agents/Scout/versions")
    items = r.json()["items"]
    assert [v["version"] for v in items] == [2, 1]
    assert items[0]["model_pref"] == "deepseek-chat"
    r = client.get("/api/platform/agents/Scout")
    assert r.json()["agent"]["current_version"] == 2
    assert client.get("/api/platform/agents/Nope/versions").status_code == 404


def test_agent_try_real_execution_and_version_pin(client):
    r = client.post("/api/platform/agents/Scout/try", json={})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["executed"] is True
    assert body["result"]["ok"] is True
    assert body["agent_version"] == 0
    assert "同策略" in body["policy_note"]
    run_id = body["run_id"]
    # 保存新版本后，历史运行仍固定旧版本
    client.put("/api/platform/agents/Scout/config", json={
        "tool_allowlist": ["search_hotspots"], "model_pref": ""})
    r = client.get("/api/platform/agents/Scout/runs")
    pinned = {i["run_id"]: i["agent_version"] for i in r.json()["items"]}
    assert pinned.get(run_id) == 0
    r = client.post("/api/platform/agents/Scout/try", json={})
    assert r.json()["agent_version"] == 1


def test_agent_try_out_of_scope_rejected(client):
    r = client.post("/api/platform/agents/Support/try",
                    json={"tool": "calc_profit"})
    assert r.status_code == 422
    r = client.post("/api/platform/agents/Nope/try", json={})
    assert r.status_code == 404


# ---------- MCP 工具级启停 ----------

def test_tool_level_toggle_default_off_for_custom(client):
    r = client.post("/api/platform/mcp/servers", json={
        "id": "rd-custom-mcp", "name": "RD 自定义", "transport": "http",
        "endpoint": "https://example.com/mcp", "env_names": ["RD_MCP_KEY"],
        "tools": [{"name": "echo_tool", "description": "回声"}]})
    assert r.status_code == 200, r.text
    r = client.get("/api/platform/mcp/servers/rd-custom-mcp")
    tool = r.json()["tools"][0]
    assert tool["enabled"] is False          # 新添加服务器工具默认关
    assert tool["authorized"] is False       # env 未配置：未授权（与启用分离）
    r = client.post("/api/platform/mcp/servers/rd-custom-mcp/tools/echo_tool/toggle",
                    json={"enabled": True})
    assert r.json()["enabled"] is True
    assert r.json()["authorized"] is False   # 启用不等于授权
    r = client.get("/api/platform/mcp/servers/rd-custom-mcp/tools")
    assert r.json()["items"][0]["enabled"] is True


def test_disabled_builtin_tool_try_refused(client):
    r = client.post(
        "/api/platform/mcp/servers/builtin-tools/tools/list_brands/toggle",
        json={"enabled": False})
    assert r.json()["enabled"] is False
    r = client.post("/api/platform/tools/list_brands/try", json={"args": {}})
    assert r.status_code == 409
    r = client.post(
        "/api/platform/mcp/servers/builtin-tools/tools/list_brands/toggle",
        json={"enabled": True})
    assert r.json()["enabled"] is True
    r = client.post("/api/platform/tools/list_brands/try", json={"args": {}})
    assert r.json()["executed"] is True


# ---------- 用量与配置状态 ----------

def test_usage_aggregation(client):
    from app.agents.llm_client import record_usage
    record_usage("usage-test-run", "Scout", {
        "model": "test-model", "prompt_tokens": 120, "completion_tokens": 30,
        "cost_usd": 0.001, "cost_cny": 0.007, "latency_ms": 42})
    record_usage("usage-test-run", "Scout", {
        "model": "test-model", "prompt_tokens": 80, "completion_tokens": 20,
        "cost_usd": 0.002, "cost_cny": 0.014, "latency_ms": 40})
    r = client.get("/api/platform/usage")
    assert r.status_code == 200, r.text
    body = r.json()
    scout = next(a for a in body["by_agent"] if a["agent"] == "Scout")
    assert scout["calls"] == 2
    assert scout["tokens_in"] == 200 and scout["tokens_out"] == 50
    assert scout["models"] == ["test-model"]
    assert scout["status"] == "active" and scout["last_used_at"]
    idle = next(a for a in body["by_agent"] if a["agent"] == "Launch")
    assert idle["status"] == "no_data" and idle["calls"] == 0
    assert body["totals"]["llm_calls"] == 2
    assert body["by_tool"] and body["metrics_basis"]


def test_config_status_center(client):
    r = client.get("/api/platform/config-status")
    assert r.status_code == 200, r.text
    items = {i["key"]: i for i in r.json()["items"]}
    assert items["sorftime"]["status"] == "needs_config"  # 测试环境无 key
    assert "带价样本" in items["sorftime"]["impact"]
    assert items["sorftime"]["entry"]["target"] == "sources"
    assert items["llm"]["entry"]["target"] == "llm"
    assert items["dingtalk-webhook"]["entry"]["target"] == "channels"
    assert all("sk-" not in str(i) for i in items.values())  # 不暴露密钥值
    r = client.get("/api/platform/config-status",
                   params={"status": "needs_config"})
    assert all(i["status"] == "needs_config" for i in r.json()["items"])


# ---------- 权限兜底 ----------

def test_new_endpoints_admin_only(operator_client, anon_client):
    assert operator_client.get("/api/platform/usage").status_code == 403
    assert operator_client.get("/api/platform/config-status").status_code == 403
    assert operator_client.post("/api/platform/agents/Scout/try",
                                json={}).status_code == 403
    assert anon_client.get("/api/platform/agents/Scout").status_code == 401
