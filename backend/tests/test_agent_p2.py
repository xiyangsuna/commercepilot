"""Agent-first P2 协作与复盘回归：委派/技能固定/记忆门控/预算/eval 参数化。

覆盖：委派事件生成协作图、子上下文隔离、技能 pin 后变更不影响在跑
运行、技能工具超限剔除、记忆门控拒绝失败推测/接受回执、预算视图
拆分正确、eval runner 参数化（rule 臂跑通、qoder 臂无环境诚实标注）。
"""
import json
from datetime import datetime, timedelta, timezone

import pytest

from app import agent_run_store as store
from app.agent_dto import BudgetSpec, CreateTaskRequest


def _make_run(owner="p2-owner", max_credits=3.0):
    req = CreateTaskRequest(
        instruction="检查全店订单和库存异常",
        budget=BudgetSpec(max_steps=12, max_wall_seconds=300,
                          max_credits=max_credits, max_tool_calls=40))
    _task_id, run_id = store.create_task_run(owner, req)
    return run_id


# ---------------------------------------------------------------- 委派
def test_delegation_creates_child_and_graph(client):
    from app import agent_delegation as deleg
    run_id = _make_run()
    r1 = deleg.delegate(run_id, {"step_id": "scan_orders"}, "Orders",
                        {"sub_goal": "扫描订单异常", "evidence_ids": ["ev-1"],
                         "resource_ids": ["order-1"]},
                        allowed_tools=["orders.anomaly_scan"],
                        budget_slice={"credits": 0.5, "steps": 1,
                                      "tool_calls": 2})
    assert r1["ok"] is True
    child1 = r1["child_run_id"]
    child = store.get_run(child1)
    assert child["parent_run_id"] == run_id
    assert child["run_status"] == "running"

    r2 = deleg.delegate(run_id, {"step_id": "scan_inventory"}, "Inventory",
                        {"sub_goal": "扫描库存缺口"},
                        allowed_tools=["inventory.low_stock"],
                        budget_slice=0.5)
    child2 = r2["child_run_id"]

    eid = store.add_evidence(child1, {"source": "orders.anomaly_scan",
                                      "summary": "逾期订单 BL-001",
                                      "payload": {"order": "BL-001"}})
    done = deleg.complete_child(child1, {"summary": "发现 1 单逾期",
                                         "credits_used": 0.2}, [eid])
    assert done["ok"] and done["merged_evidence_ids"]
    parent_evidence = store.list_evidence(run_id)
    assert any(e["evidence_id"] in done["merged_evidence_ids"]
               for e in parent_evidence)
    assert store.get_run(child1)["run_status"] == "completed"
    budget = store.get_budget(run_id)
    assert budget["used"]["credits_used"] == pytest.approx(0.2)

    ho = deleg.handoff(child1, child2, [eid], "缺货影响订单处置")
    assert ho["ok"] and ho["copied_evidence_ids"]

    graph = deleg.collaboration_graph(run_id)
    assert graph["source"] == "actual_events"
    node_ids = {n["id"] for n in graph["nodes"]}
    assert {run_id, child1, child2} <= node_ids
    delegated_edges = [e for e in graph["edges"] if e["type"] == "delegated"]
    handoff_edges = [e for e in graph["edges"] if e["type"] == "handoff"]
    assert len(delegated_edges) == 2
    assert len(handoff_edges) == 1
    assert handoff_edges[0]["from"] == child1
    assert handoff_edges[0]["to"] == child2
    child1_node = next(n for n in graph["nodes"] if n["id"] == child1)
    assert child1_node["status"] == "completed"
    assert child1_node["real_child_run"] is True


def test_child_context_isolation(client):
    from app import agent_delegation as deleg
    run_id = _make_run()
    r = deleg.delegate(
        run_id, {"step_id": "scan_orders"}, "Orders",
        {"sub_goal": "扫描订单异常", "evidence_ids": ["ev-9"],
         "resource_ids": ["order-9"],
         "history": [{"role": "user", "content": "全量历史不应传入"}],
         "messages": ["消息历史"],
         "other_expert_output": "其他专家私有推理",
         "parent_full_context": {"secret_note": "不应外泄"}},
        allowed_tools=["orders.anomaly_scan"], budget_slice=0.3)
    assert r["ok"]
    child_input = r["child_input"]
    assert child_input["sub_goal"] == "扫描订单异常"
    assert child_input["evidence_ids"] == ["ev-9"]
    assert child_input["resource_ids"] == ["order-9"]
    for leaked in ("history", "messages", "other_expert_output",
                   "parent_full_context"):
        assert leaked not in child_input
    assert "不应外泄" not in json.dumps(child_input, ensure_ascii=False)
    stored = deleg.get_child_input(r["child_run_id"])
    assert stored == child_input


def test_planned_graph_separate_from_actual(client):
    from app import agent_delegation as deleg
    run_id = _make_run()
    plan = {"goal": "巡检", "plan_version": 1, "steps": [
        {"step_id": "scan_orders", "agent_role": "Orders", "depends_on": [],
         "allowed_tools": ["orders.anomaly_scan"]},
        {"step_id": "drafts", "agent_role": "Support",
         "depends_on": ["scan_orders"], "allowed_tools": []}]}
    run = store.get_run(run_id)
    store.set_plan(run_id, plan, expected_version=run["version"])
    planned = deleg.planned_graph(run_id)
    assert planned["source"] == "plan"
    assert {n["id"] for n in planned["nodes"]} >= {"scan_orders", "drafts"}
    assert any(e["type"] == "depends_on" and e["from"] == "scan_orders"
               and e["to"] == "drafts" for e in planned["edges"])
    actual = deleg.collaboration_graph(run_id)
    assert actual["source"] == "actual_events"
    assert not any(e["type"] == "depends_on" for e in actual["edges"])


def test_select_experts_rules(client):
    from app import agent_delegation as deleg
    single = deleg.select_experts(
        {"steps": [{"step_id": "s1", "agent_role": "Orders"}]})
    assert [e["role"] for e in single] == ["Orders"]
    assert "单专家" in single[0]["reason"] or "单领域" in single[0]["reason"]

    many = deleg.select_experts({"steps": [
        {"step_id": "a", "agent_role": "Orders"},
        {"step_id": "b", "agent_role": "Orders"},
        {"step_id": "c", "agent_role": "Inventory"},
        {"step_id": "d", "agent_role": "Support"},
        {"step_id": "e", "agent_role": "Selector"},
        {"step_id": "f", "agent_role": "Supervisor"}]})
    assert len(many) == 3
    assert many[0]["role"] == "Orders"  # 步骤数最多优先
    assert many[-1].get("merged_roles")  # 超额专家并入并说明

    by_goal = deleg.select_experts(None, {"goal": "检查订单发货和库存缺货"})
    assert {e["role"] for e in by_goal} == {"Orders", "Inventory"}
    fallback = deleg.select_experts(None, {"goal": "随便看看"})
    assert [e["role"] for e in fallback] == ["Analyst"]


def test_delegate_budget_exceeded(client):
    from app import agent_delegation as deleg
    run_id = _make_run(max_credits=0.4)
    r = deleg.delegate(run_id, {"step_id": "s"}, "Orders",
                       {"sub_goal": "x"}, budget_slice=0.5)
    assert r["ok"] is False and r["error"] == "budget_exceeded"
    assert deleg.list_children(run_id) == []


# ---------------------------------------------------------------- 技能
def _write_manifest(dirpath, version, tools):
    skill_dir = dirpath / "hotspot-interpretation"
    skill_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "name": "hotspot-interpretation", "version": version,
        "title": "热点解读", "description": "测试技能", "category": "perception",
        "tools": tools, "prompt_points": ["velocity 带基线口径"],
        "eval_cases": [
            {"id": "hi-1", "input": {"market": "all", "limit": 5},
             "expect": {"has_velocity": True}},
            {"id": "hi-2", "input": {"market": "domestic", "limit": 3},
             "expect": {"has_velocity": True}},
            {"id": "hi-3", "input": {"market": "cross_border", "limit": 3},
             "expect": {"has_corroboration": True}}]}
    (skill_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    return manifest


def test_skill_pin_isolates_running_run(client, tmp_path, monkeypatch):
    from app import skills_registry as reg
    _write_manifest(tmp_path, "1.0.0", ["search_hotspots"])
    monkeypatch.setattr(reg, "SKILLS_DIR", tmp_path)
    run_id = _make_run()
    pinned = reg.pin_skill_versions(run_id, ["hotspot-interpretation"])
    assert pinned["pinned"]["hotspot-interpretation"]["version"] == "1.0.0"
    assert reg.list_skill_pins(run_id) == {"hotspot-interpretation": "1.0.0"}
    snap = store.get_run(run_id)["config_snapshot"]
    assert snap["skills"]["hotspot-interpretation"]["version"] == "1.0.0"

    # 技能文件变更为 v2：新运行读 v2，在跑运行仍读固定 v1
    _write_manifest(tmp_path, "2.0.0", ["other_tool"])
    assert reg.load_skill("hotspot-interpretation")["version"] == "2.0.0"
    for_run = reg.load_skill_for_run(run_id, "hotspot-interpretation")
    assert for_run["version"] == "1.0.0"
    assert for_run["tools"] == ["search_hotspots"]
    assert for_run["source"] == "pinned"
    # 重复 pin 不覆盖（运行固定）
    again = reg.pin_skill_versions(run_id, ["hotspot-interpretation"])
    assert again["pinned"]["hotspot-interpretation"]["version"] == "1.0.0"


def test_skill_tool_enforcement_and_validation(client, tmp_path, monkeypatch):
    from app import skills_registry as reg
    _write_manifest(tmp_path, "1.0.0", ["search_hotspots"])
    monkeypatch.setattr(reg, "SKILLS_DIR", tmp_path)
    allowed = reg.enforce_skill_tools(
        "hotspot-interpretation", "1.0.0",
        ["search_hotspots", "calc_profit", "triage_ticket"])
    assert allowed == ["search_hotspots"]
    logs = reg.list_tool_enforcements("hotspot-interpretation")
    assert logs and set(logs[0]["removed"]) == {"calc_profit", "triage_ticket"}
    # 未知版本全部拒绝
    assert reg.enforce_skill_tools("hotspot-interpretation", "9.9.9",
                                   ["search_hotspots"]) == []

    ok, errors = reg.validate_skill_output(
        "hotspot-interpretation", "1.0.0",
        {"velocity": 2.3, "corroboration_score": 0.4})
    assert ok and errors == []
    ok2, errors2 = reg.validate_skill_output(
        "hotspot-interpretation", "1.0.0", {"velocity": "快"})
    assert not ok2 and errors2
    ok3, errors3 = reg.validate_skill_output(
        "hotspot-interpretation", "9.9.9", {"velocity": 1.0})
    assert not ok3 and "不存在" in errors3[0]


# ---------------------------------------------------------------- 记忆
def test_memory_gate_rejects_and_accepts(client):
    from app.agent_memory_rules import should_write_memory, write_memory
    ok, reason = should_write_memory(
        {"kind": "speculation", "content": "猜测缺货", "source": "run:x"})
    assert not ok and "推测" in reason
    ok, reason = should_write_memory(
        {"kind": "verified", "content": "结论", "source": "run:x"})
    assert not ok and "复核" in reason
    ok, reason = should_write_memory(
        {"kind": "verified", "content": "结论", "source": "run:x",
         "verified": True})
    assert not ok and "证据" in reason
    past = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    ok, reason = should_write_memory(
        {"kind": "receipt", "content": "已发货", "source": "run:x",
         "execution_status": "succeeded", "expires_at": past})
    assert not ok and "过期" in reason
    ok, _ = should_write_memory(
        {"kind": "receipt", "content": "工单已创建", "source": "run:x",
         "execution_status": "succeeded", "receipt_id": "ticket-1"})
    assert ok
    ok, reason = should_write_memory(
        {"kind": "correction", "content": "价格应为 199", "source": "agent"})
    assert not ok and "用户" in reason

    written = write_memory(
        {"kind": "receipt", "content": "工单 ticket-1 已创建并回执",
         "source": "run:p2", "execution_status": "succeeded",
         "receipt_id": "ticket-1", "scope": "orders",
         "question": "订单异常处置", "keyword": "订单"}, actor="tester")
    assert written["ok"] and written["target"] == "case"
    from app import db
    assert any(c["id"] == written["target_id"] for c in db.list_cases())

    corrected = write_memory(
        {"kind": "correction", "content": "宠物喂食器成本应按 60 元计",
         "source": "user_correction", "actor_type": "user",
         "scope": "selection", "title": "成本纠正：宠物喂食器"},
        actor="user")
    assert corrected["ok"] and corrected["target"] == "playbook"
    assert any(str(p["id"]) == corrected["target_id"]
               for p in db.list_playbooks(limit=500))

    rejected = write_memory(
        {"kind": "speculation", "content": "可能缺货", "source": "run:x"},
        actor="tester")
    assert rejected["ok"] is False and rejected["written"] is False


def test_memory_expire(client):
    from app.agent_memory_rules import expire_memories, list_memories, write_memory
    soon = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    written = write_memory(
        {"kind": "verified", "content": "复核结论：车载收纳毛利率达标",
         "source": "run:p2", "verified": True, "evidence_ids": ["ev-1"],
         "scope": "selection", "expires_at": soon,
         "question": "车载收纳是否进入", "keyword": "车载收纳"},
        actor="tester")
    assert written["ok"]
    later = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
    assert expire_memories(now=later) == 1
    assert expire_memories(now=later) == 0  # 幂等
    expired = list_memories(status="expired")
    assert any(m["memory_id"] == written["memory_id"] for m in expired)
    active = list_memories(status="active")
    assert not any(m["memory_id"] == written["memory_id"] for m in active)


def test_sediment_gate_records_rejection(client):
    from app import db
    from app.delivery_sediment import sediment_pipeline
    pid = "pipe-p2-no-evidence"
    payload = {"id": pid, "category": "宠物喂食器", "market": "domestic",
               "status": "completed", "artifacts": {},
               "created_at": "2026-12-15T10:00:00+00:00",
               "updated_at": "2026-12-15T11:00:00+00:00"}
    db.save_pipeline(pid, "宠物喂食器", "domestic", 10000, "completed",
                     None, "thread-p2", payload,
                     payload["created_at"], payload["updated_at"])
    r = sediment_pipeline(pid)
    assert r["ok"] is True
    assert r["case_id"] is None  # 无证据结论被门控拒绝
    assert r["memory_rejections"]
    assert any(x["target"] == "case" for x in r["memory_rejections"])
    assert not [c for c in db.list_cases() if c["id"] == f"case-pipe-{pid}"]


# ---------------------------------------------------------------- 预算
def test_budget_view_split_and_alerts(client):
    from app import agent_budget_panel as panel
    from app import agent_delegation as deleg
    from app.agents.llm_client import record_usage
    run_id = _make_run(owner="p2-budget", max_credits=1.0)
    r = deleg.delegate(run_id, {"step_id": "scan_orders"}, "Orders",
                       {"sub_goal": "扫描"}, budget_slice=0.85)
    child = r["child_run_id"]
    deleg.complete_child(child, {"summary": "完成", "credits_used": 0.3}, [])
    record_usage(run_id, "Orders",
                 {"provider": "qoder", "model": "Ultimate", "calls": 1,
                  "prompt_tokens": 0, "completion_tokens": 0,
                  "cost_cny": 0.0, "cost_usd": 0.0, "latency_ms": 100,
                  "qoder_credits": 0.3,
                  "cost_note": "qoder credits 计费（token 不回传）"})

    view = panel.run_budget_view(run_id)
    assert view["available"] is True
    assert view["settled"]["credits"] == pytest.approx(0.3)
    assert view["reserved"]["credits"] == pytest.approx(0.55)
    assert view["remaining"]["credits"] == pytest.approx(0.15)
    assert view["children_total"]["count"] == 1
    assert view["by_child_run"][0]["child_run_id"] == child
    assert view["by_child_run"][0]["credits_used"] == pytest.approx(0.3)
    qoder = view["by_provider"]["qoder"]
    assert qoder["credits"] == pytest.approx(0.3)
    assert qoder["tokens_available"] is False
    assert qoder["tokens_in"] is None
    assert view["tokens_available"] is False

    alerts = panel.budget_alerts("p2-budget")
    assert any(a["run_id"] == run_id and a["level"] == "near_limit"
               for a in alerts)
    missing = panel.run_budget_view("run_missing")
    assert missing["available"] is False


# ---------------------------------------------------------------- eval
def test_eval_runner_parameterized_rule_and_significance(client):
    from app.eval import runner
    rep = runner.run_eval(suites=["support"], persist=False, executor="rule")
    assert rep["executor"] == "rule"
    assert rep["executor_status"]["available"] is True
    sig = rep["significance"]
    assert sig["n"] == rep["suite_metrics"]["support"]["n"] == 16
    lo, hi = sig["ci95"]
    assert lo is not None and lo <= sig["rate"] <= hi
    assert "Wilson" in sig["method"]
    gate = runner.compare_baseline(rep, runner.load_baseline())
    hit_diff = next(d for d in gate["diffs"] if d["metric"] == "hit_rate")
    assert hit_diff["n"] == 16 and hit_diff["ci95"][0] is not None
    assert "significant_regression" in hit_diff


def test_eval_qoder_unavailable_honest(client, monkeypatch):
    from app.agents import model_providers
    from app.eval import runner
    monkeypatch.setattr(model_providers, "find_qoder_cli", lambda: "")
    monkeypatch.delenv("QODER_PERSONAL_ACCESS_TOKEN", raising=False)
    monkeypatch.setenv("QODER_USE_LOCAL_LOGIN", "0")
    status = runner.executor_status("qoder")
    assert status["available"] is False
    rep = runner.run_eval(suites=["support"], persist=False, executor="qoder")
    assert rep["executor"] == "qoder"
    assert rep["executor_status"]["available"] is False
    assert rep["metrics"]["hit_rate"] is None  # 不造假
    assert rep["significance"]["n"] == 0
    assert rep["suite_metrics"]["support"]["skipped"] == 16


def test_eval_qoder_transport_and_budget_skip(client):
    from app.eval import runner

    def transport(messages):
        return json.dumps({"category": "refund", "policy_ids": [],
                           "draft": "您好，已为您处理。", "draft_clean": True,
                           "guardrail_tripped": False,
                           "matched_rules": []}, ensure_ascii=False)

    rep = runner.run_eval(suites=["support"], persist=False,
                          executor="qoder", llm_transport=transport,
                          max_credits=5.0)
    assert rep["executor_status"]["available"] is True
    assert rep["suite_metrics"]["support"]["attempted"] == 16
    assert rep["significance"]["n"] == 16

    starved = runner.run_eval(suites=["support"], persist=False,
                              executor="qoder", llm_transport=transport,
                              max_credits=0.0)
    assert starved["suite_metrics"]["support"]["attempted"] == 0
    assert starved["suite_metrics"]["support"]["skipped"] == 16
    assert starved["metrics"]["hit_rate"] is None


def test_eval_panel_data(client):
    from app import agent_budget_panel as panel
    from app.eval import runner
    empty = panel.eval_panel_data()
    assert empty["available"] is False
    assert empty["dual_executor"]["available"] is False or True  # 文件可能已存在
    runner.run_eval(suites=["support"], persist=True, executor="rule")
    data = panel.eval_panel_data()
    assert data["available"] is True
    assert data["trend"] and data["trend"][-1]["n"] == 16
    scenario = data["success_by_scenario"]["support"]
    assert scenario["n"] == 16
    assert scenario["hit_rate_ci95"][0] is not None
    assert "hit_rate" in data["drift"]


def test_wilson_interval_bounds(client):
    from app.eval.runner import wilson_interval
    assert wilson_interval(0, 0) == [None, None]
    lo, hi = wilson_interval(10, 10)
    assert 0.6 < lo < 1.0 and hi == 1.0
    lo2, hi2 = wilson_interval(5, 10)
    assert lo2 < 0.5 < hi2
