"""管理端 Agent 治理同步回归（Agent-first 管理端线）。

覆盖：模型版本运行引用聚合、在途运行配置快照不随管理端改配置变化
（effective_config 仍返回运行固定版本且 diff 标注）、技能 pin 运行
引用、Agent/套件配置引用、工具治理元数据对齐（side_effect 显式标注
或明示未标注）、gate_metrics 聚合（成功率/事件完整性/credits/写动作
安全）、审计 by-run 合并视图、operator 访问治理端点 403。

替身说明：底座 create_task_run 当前只写 suite/context/constraints
快照段，provider/model/config_version 段由运行执行期写入（方案
§10.1 契约）；本测试以直写 config_snapshot_json 模拟该契约写入，
聚合逻辑按快照契约验证，不冒充底座已写入。
"""
import json

import pytest

from app import agent_admin, agent_events, agent_run_store as store, audit, db
from app.agent_dto import BudgetSpec, CreateTaskRequest, TaskContext

PLAN = {
    "goal": "检查发货异常",
    "success_criteria": ["给出异常清单"],
    "scope": {},
    "constraints": {},
    "unknowns": [],
    "clarifications": [],
    "plan_version": 1,
    "steps": [
        {"step_id": "step_orders", "title": "查订单", "agent_role": "Reporter",
         "depends_on": [], "allowed_tools": [], "expected_output": "清单",
         "required_evidence": [], "side_effect": "read",
         "approval_required": False, "resource_ids": []},
        {"step_id": "step_select", "title": "选品", "agent_role": "Selector",
         "depends_on": ["step_orders"], "allowed_tools": [],
         "expected_output": "结论", "required_evidence": [],
         "side_effect": "read", "approval_required": False,
         "resource_ids": []},
    ],
}


def _patch_snapshot(run_id, patch: dict):
    """直写快照段（模拟底座执行期写入 provider/model 等契约段）。"""
    run = store.get_run(run_id)
    snap = dict(run.get("config_snapshot") or {})
    snap.update(patch)
    c = db.conn()
    try:
        c.execute("UPDATE runs SET config_snapshot_json=? WHERE run_id=?",
                  (json.dumps(snap, ensure_ascii=False), run_id))
        c.commit()
    finally:
        c.close()


def _create(owner="alice", domain="orders", suite_id=None, snapshot=None,
            budget=None):
    req = CreateTaskRequest(
        instruction="检查最近7天发货异常，生成处置方案",
        context=TaskContext(domain=domain),
        suite_id=suite_id,
        budget=budget or BudgetSpec())
    _task_id, run_id = store.create_task_run(owner, req)
    if snapshot:
        _patch_snapshot(run_id, snapshot)
    return run_id


def _complete(run_id, quality="verified", stop_reason=None):
    run = store.get_run(run_id)
    if run["run_status"] == "queued":
        store.transition(run_id, "planning")
    store.transition(run_id, "running")
    store.transition(run_id, "completed", result_quality=quality)
    if stop_reason:
        c = db.conn()
        try:
            c.execute("UPDATE runs SET stop_reason=? WHERE run_id=?",
                      (stop_reason, run_id))
            c.commit()
        finally:
            c.close()


MODEL_SNAP = {"provider": "deepseek", "model": "deepseek-chat",
              "config_version": "v3", "context_window": 64000,
              "reasoning_effort": "high", "tool_protocol": "openai-tools"}


# ---------------------------------------------------------------- 模型引用

def test_model_version_usage_aggregates_by_snapshot(client):
    r1 = _create(snapshot=dict(MODEL_SNAP))
    r2 = _create(snapshot=dict(MODEL_SNAP))
    r3 = _create()  # 未记录模型快照
    store.settle_budget(r1, credits_actual=1.5)
    store.settle_budget(r2, credits_actual=0.5)
    _complete(r1)

    usage = agent_admin.model_version_usage()
    assert usage["total_runs"] == 3
    assert usage["recorded_runs"] == 2
    assert usage["unrecorded_runs"] == 1
    group = next(g for g in usage["items"] if g["model"] == "deepseek-chat")
    assert group["provider"] == "deepseek"
    assert group["config_version"] == "v3"
    assert group["run_count"] == 2
    assert group["credits_used"] == 2.0
    assert group["in_flight_count"] == 1  # r2 仍在途
    assert {r["run_id"] for r in group["runs"]} == {r1, r2}
    unrecorded = next(g for g in usage["items"] if not g["recorded"])
    assert unrecorded["label"] == "未记录模型快照"
    assert unrecorded["run_count"] == 1

    filtered = agent_admin.model_version_usage(model_id="deepseek-chat")
    assert filtered["total_runs"] == 2
    assert all(g["model"] == "deepseek-chat" for g in filtered["items"])


def test_model_version_usage_empty_state(client):
    usage = agent_admin.model_version_usage()
    assert usage["items"] == []
    assert usage["total_runs"] == 0
    assert "暂无" in usage["note"]


# ---------------------------------------------------------------- 生效配置

def test_effective_config_fixed_after_admin_config_change(client, monkeypatch):
    run_id = _create(snapshot=dict(MODEL_SNAP))
    store.transition(run_id, "planning")
    store.transition(run_id, "running")

    # 管理端改配置：当前生效配置切换到新模型（当前配置来源替身）
    monkeypatch.setattr(agent_admin, "_current_model", lambda: {
        "provider": "qoder", "model": "Ultimate", "config_version": None,
        "context_window": "1000000", "reasoning_effort": "high",
        "tool_protocol": "prompt-json", "mode_label": "Qoder",
        "source": "test"})
    result = agent_admin.effective_config(run_id)
    assert result is not None
    assert result["in_flight"] is True
    # 在途运行仍返回启动时固定版本，不被管理端改配置静默改变
    assert result["effective"]["provider"] == "deepseek"
    assert result["effective"]["model"] == "deepseek-chat"
    assert result["effective"]["config_version"] == "v3"
    diff_fields = {d["field"] for d in result["diff"]}
    assert {"provider", "model", "tool_protocol"} <= diff_fields
    model_diff = next(d for d in result["diff"] if d["field"] == "model")
    assert model_diff["run_value"] == "deepseek-chat"
    assert model_diff["current_value"] == "Ultimate"
    # 快照本体未被改写
    snap = store.get_run(run_id)["config_snapshot"]
    assert snap["model"] == "deepseek-chat"
    assert snap["config_version"] == "v3"


def test_effective_config_unknown_run_and_unrecorded(client):
    assert agent_admin.effective_config("run_nope") is None
    run_id = _create()
    result = agent_admin.effective_config(run_id)
    assert result["effective"]["model_recorded"] is False
    assert "model_snapshot" in result["unrecorded"]
    assert result["diff"] == []  # 未记录不臆测差异


def test_config_change_impact_counts_in_flight(client):
    r1 = _create(snapshot=dict(MODEL_SNAP))
    _create(snapshot=dict(MODEL_SNAP))
    done = _create(snapshot=dict(MODEL_SNAP))
    _complete(done)
    impact = agent_admin.config_change_impact(
        {"kind": "model", "target": "deepseek-chat", "summary": "换模型"})
    assert impact["applies_to"] == "new_runs_only"
    assert impact["in_flight_total"] == 2
    assert impact["in_flight_referencing"] == 2
    assert impact["in_flight_affected"] == 0
    assert r1 in impact["in_flight_sample"]
    assert "只影响新运行" in impact["explanation"]


# ---------------------------------------------------------------- 技能/Agent

def test_skill_version_usage_pin_and_snapshot(client):
    from app import skills_registry
    skills = skills_registry.list_skills()
    assert skills, "技能注册表应有内置技能"
    name = skills[0]["name"]
    version = str(skills[0]["version"])
    run_id = _create()
    pinned = skills_registry.pin_skill_versions(run_id, [name])
    assert pinned["pinned"][name]["version"] == version

    usage = agent_admin.skill_version_usage()
    assert usage["pin_enabled"] is True
    item = next(i for i in usage["items"] if i["skill_name"] == name)
    assert item["current_version"] == version
    assert item["total_refs"] >= 1
    vgroup = next(v for v in item["versions"] if v["version"] == version)
    assert vgroup["is_current"] is True
    assert run_id in {r["run_id"] for r in vgroup["runs"]}
    # 测试结果：技能自带评估用例离线执行
    assert item["test_result"] is not None
    assert item["test_result"]["total"] >= 1


def test_agent_config_usage_roles_and_suites(client):
    run_id = _create(suite_id="suite-demo",
                     snapshot={"agent_versions": {"Reporter": 2}})
    run = store.get_run(run_id)
    store.set_plan(run_id, PLAN, run["version"])

    usage = agent_admin.agent_config_usage()
    reporter = next(a for a in usage["agents"]
                    if a["agent_role"] == "Reporter")
    assert reporter["config_version"] == 2
    assert reporter["recorded"] is True
    assert reporter["run_count"] == 1
    selector = next(a for a in usage["agents"]
                    if a["agent_role"] == "Selector")
    assert selector["recorded"] is False  # 未记录版本明示，不倒推
    suite = next(s for s in usage["suites"] if s["suite_id"] == "suite-demo")
    assert suite["run_count"] == 1


# ---------------------------------------------------------------- 工具治理

def test_tool_governance_metadata_alignment(client):
    items = agent_admin.tool_governance_list()
    assert items
    by_name = {t["name"]: t for t in items}
    # 每工具 side_effect 字段存在或明示未标注
    for t in items:
        assert t["side_effect_label"]
        if not t["side_effect_annotated"]:
            assert "未标注" in t["side_effect_label"]
    # 显式标注的闭环写工具：commit + 审批 + 中风险
    write_tool = by_name["orders.create_anomaly_ticket"]
    assert write_tool["side_effect"] == "commit"
    assert write_tool["side_effect_annotated"] is True
    assert write_tool["side_effect_label"] == "写入"
    assert write_tool["approval_required"] is True
    assert write_tool["risk_level"] == "medium"
    assert write_tool["permission_scope"]
    # 注册表工具未显式标注：明示未标注（推导值单列说明）
    local = by_name["search_hotspots"]
    assert local["side_effect_annotated"] is False
    assert "未标注" in local["side_effect_label"]
    assert local["side_effect"] == "read"  # 推导值保留但标注来源
    # 国内 MCP 无执行器工具：side_effect 未标注且不可执行
    domestic = by_name.get("maps_geo")
    if domestic is not None:
        assert domestic["side_effect"] is None
        assert domestic["side_effect_label"] == "未标注"
        assert domestic["executable"] is False


def test_tool_governance_run_refs_and_connector_refs(client):
    run_id = _create()
    row, created = store.claim_tool_execution(
        "idem-admin-1", run_id, "step_orders", "support.create_ticket", "h1")
    assert created
    store.finish_tool_execution("idem-admin-1", "succeeded",
                                {"ticket_id": "T1"}, external_ref="T1")
    row2, _ = store.claim_tool_execution(
        "idem-admin-2", run_id, "step_orders", "send_dingtalk_card", "h2")
    store.finish_tool_execution("idem-admin-2", "succeeded", {"ok": True})

    by_name = agent_admin.tool_governance_map()
    assert by_name["support.create_ticket"]["run_ref_count"] == 1
    assert by_name["support.create_ticket"]["run_count"] == 1
    assert by_name["support.create_ticket"]["execution_statuses"] == {
        "succeeded": 1}

    refs = agent_admin.connector_run_refs()
    dingtalk = next(i for i in refs["items"]
                    if i["connector_id"] == "dingtalk")
    assert dingtalk["tool_execution_count"] == 1
    assert dingtalk["run_count"] == 1
    assert dingtalk["last_ref_at"]
    builtin = next(i for i in refs["items"]
                   if i["connector_id"] == "builtin-tools")
    assert builtin["tool_execution_count"] >= 1
    filtered = agent_admin.connector_run_refs(connector_id="dingtalk")
    assert [i["connector_id"] for i in filtered["items"]] == ["dingtalk"]


def test_connector_refs_event_marker(client):
    run_id = _create()
    agent_events.emit(run_id, "tool.completed",
                      {"tool": "query_weather", "connector": "amap-weather"})
    refs = agent_admin.connector_run_refs()
    marker = next(i for i in refs["items"]
                  if i["connector_id"] == "amap-weather")
    assert marker["event_ref_count"] == 1
    assert marker["run_count"] == 1


# ---------------------------------------------------------------- 门禁指标

def test_gate_metrics_aggregation(client):
    ok1 = _create(domain="orders")
    ok2 = _create(domain="orders")
    blocked = _create(domain="orders")
    failed = _create(domain="selection")
    _complete(ok1, quality="verified")
    _complete(ok2, quality="verified")
    _complete(blocked, quality="insufficient_evidence",
              stop_reason="blocked_by_critic")
    store.transition(failed, "planning")
    store.transition(failed, "running")
    store.transition(failed, "failed")
    store.settle_budget(ok1, credits_actual=2.0)
    store.settle_budget(ok2, credits_actual=1.0)
    # 事件完整性：ok1 事件连续；ok2 人为制造缺口（删 seq=1）
    agent_events.emit(ok1, "tool.completed", {"tool": "search_hotspots"})
    agent_events.emit(ok2, "tool.completed", {"tool": "search_hotspots"})
    agent_events.emit(ok2, "tool.completed", {"tool": "get_brand"})
    c = db.conn()
    try:
        c.execute("DELETE FROM agent_run_events WHERE run_id=? AND seq=1",
                  (ok2,))
        c.commit()
    finally:
        c.close()
    # 写动作安全：commit 工具 unknown + 权限拦截审计
    store.claim_tool_execution("idem-gate-1", ok1, "s1",
                               "support.create_ticket", "h")
    store.finish_tool_execution("idem-gate-1", "unknown", None)
    from app import tools_robust
    denied = tools_robust.execute_tool("search_hotspots", agent="Nobody",
                                       run_id=ok1)
    assert not denied.ok

    metrics = agent_admin.gate_metrics()
    assert metrics["available"] is True
    totals = metrics["run_totals"]
    assert totals["completed"] == 3
    assert totals["verified"] == 2
    assert totals["success_rate"] == round(2 / 3, 4)
    assert totals["insufficient_evidence"] == 1
    assert totals["safety_blocked"] == 1
    assert totals["failed"] == 1
    orders = next(s for s in metrics["success_by_scenario"]
                  if s["scenario"] == "orders")
    assert orders["completed"] == 3
    assert orders["success_rate"] == round(2 / 3, 4)
    integrity = metrics["event_integrity"]
    assert integrity["available"] is True
    broken_ids = {b["run_id"] for b in integrity["broken"]}
    assert ok2 in broken_ids
    assert ok1 not in broken_ids
    assert metrics["credits"]["used"] == 3.0
    safety = metrics["write_safety"]
    assert safety["executions"]["unknown"] >= 1
    assert ok1 in safety["unknown_runs"]
    assert safety["blocked"]["permission_denied"] >= 1
    assert "eval_panel" in metrics
    assert metrics["eval_panel_source"]


def test_gate_metrics_empty_state(client):
    metrics = agent_admin.gate_metrics()
    assert metrics["available"] is False
    assert metrics["run_totals"]["runs"] == 0
    assert metrics["run_totals"]["success_rate"] is None
    assert metrics["event_integrity"]["available"] is False
    assert "暂无" in metrics["note"]


# ---------------------------------------------------------------- 审计追溯

def test_audit_by_run_merged_timeline(client):
    run_id = _create(snapshot=dict(MODEL_SNAP))
    audit.record("admin", "admin", "platform.agent.config", "agent_run",
                 run_id, {"version": 3})
    audit.record("admin", "admin", "agent_config.impact_check", "api",
                 "", {"run_id": run_id, "kind": "model"})
    agent_events.emit(run_id, "plan.created", {"plan_version": 1})

    result = agent_admin.audit_by_run(run_id)
    assert result["run_exists"] is True
    assert result["counts"]["audit"] == 2
    assert result["counts"]["events"] >= 2  # run.queued + plan.created
    sources = {i["source"] for i in result["items"]}
    assert sources == {"audit", "event"}
    times = [i["time"] or "" for i in result["items"]]
    assert times == sorted(times)
    audit_item = next(i for i in result["items"] if i["source"] == "audit")
    assert audit_item["actor"] == "admin"
    assert audit_item["action"] == "platform.agent.config"

    resp = client.get(f"/api/admin/audit/by-run/{run_id}")
    assert resp.status_code == 200, resp.text
    assert resp.json()["run_id"] == run_id
    resp404 = client.get("/api/admin/audit/by-run/run_nope")
    assert resp404.status_code == 404


# ---------------------------------------------------------------- 端点与权限

def test_admin_endpoints_ok(client):
    run_id = _create(snapshot=dict(MODEL_SNAP))
    for path in ("/api/admin/agent-config/model-usage",
                 "/api/admin/agent-config/skill-usage",
                 "/api/admin/agent-config/agent-usage",
                 "/api/admin/tools/governance",
                 "/api/admin/connectors/run-refs",
                 "/api/admin/eval/agent-gate-metrics",
                 f"/api/admin/agent-runs/{run_id}/effective-config"):
        resp = client.get(path)
        assert resp.status_code == 200, f"{path}: {resp.text}"
    resp = client.get("/api/admin/agent-runs/run_nope/effective-config")
    assert resp.status_code == 404
    resp = client.post("/api/admin/agent-config/impact",
                       json={"kind": "model", "target": "deepseek-chat"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["in_flight_affected"] == 0
    # 工具目录端点带治理字段（新增字段不改既有语义）
    resp = client.get("/api/platform/tools")
    assert resp.status_code == 200
    item = resp.json()["items"][0]
    assert "side_effect_label" in item
    assert "run_ref_count" in item


def test_operator_forbidden_on_governance_endpoints(operator_client):
    for path in ("/api/admin/agent-config/model-usage",
                 "/api/admin/agent-config/skill-usage",
                 "/api/admin/agent-config/agent-usage",
                 "/api/admin/tools/governance",
                 "/api/admin/connectors/run-refs",
                 "/api/admin/eval/agent-gate-metrics",
                 "/api/admin/agent-runs/run_x/effective-config",
                 "/api/admin/audit/by-run/run_x"):
        resp = operator_client.get(path)
        assert resp.status_code == 403, f"{path}: {resp.status_code}"
    resp = operator_client.post("/api/admin/agent-config/impact",
                                json={"kind": "model", "target": "x"})
    assert resp.status_code == 403
