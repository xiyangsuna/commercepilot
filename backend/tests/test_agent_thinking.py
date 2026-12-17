"""思考能力层测试：规划质量 / 结构化反思 / 多跳证据链 / 假设管理。

覆盖 agent_thinking 纯层（复杂度/评估/改进/反思/冲突/假设/测量）
与 supervisor 集成（build_plan 自检、步末结构化反思事件、冲突
修正事件、假设推翻重规划边界、跨域组合补执行）。
"""
import pytest

from app import agent_supervisor as sup
from app import agent_thinking as th
from app.agent_dto import Plan, PlanStep, SideEffect
from tests.test_agent_loops import FakeEvents, FakeStore


@pytest.fixture()
def fake(client, monkeypatch):
    store = FakeStore()
    events = FakeEvents(store)
    monkeypatch.setattr(sup, "STORE", store)
    monkeypatch.setattr(sup, "EVENTS", events)
    return store, events


def _run(instruction, context=None):
    return {"id": "eval", "instruction": instruction,
            "context": context or {},
            "constraints": {"allow_external_send": False,
                            "allow_purchase": False,
                            "allow_listing": False},
            "budget": {"max_steps": 12, "max_wall_seconds": 300,
                       "max_credits": 3.0, "max_tool_calls": 40}}


# ---------------------------------------------------------------- 任务理解

def test_complexity_cross_domain_and_vague():
    cx = th.assess_complexity("帮我选一款宠物喂食器，并给它写客服话术和上架文案")
    assert cx["level"] == "cross_domain"
    assert {"selection", "support", "listing"} <= set(cx["domains"])
    vague = th.assess_complexity("最近生意不太好，帮我找找原因")
    assert vague["vague"] is True
    assert vague["domains"] == []
    simple = th.assess_complexity("宠物喂食器适合卖吗，帮我看看利润")
    assert simple["level"] in ("simple", "standard")
    assert simple["domains"] == ["selection"]


def test_sub_questions_split_and_synthetic_coverage():
    subs = th.split_sub_questions("看看最近订单异常，同时分析宠物饮水机能不能卖")
    doms = {d for s in subs for d in s["domains"]}
    assert {"orders", "selection"} <= doms
    assert len(subs) >= 2


# ---------------------------------------------------------------- 计划评估

def test_evaluate_plan_flags_uncovered_and_coarse():
    run = _run("帮我选一款宠物喂食器，并给它写客服话术和上架文案",
               {"domain": "selection"})
    plan = sup._rule_plan(run)
    rep = th.evaluate_plan(plan, run["instruction"], run["context"])
    kinds = {i["kind"] for i in rep["issues"]}
    assert "sub_question_uncovered" in kinds
    assert "too_coarse" in kinds
    assert rep["coverage_ratio"] < 1.0
    assert rep["passed"] is False


def test_evaluate_plan_dependency_semantics():
    plan = Plan(goal="x", steps=[
        PlanStep(step_id="gather", agent_role="Analyst",
                 allowed_tools=["search_hotspots"],
                 expected_output="证据"),
        PlanStep(step_id="conclude", agent_role="Critic",
                 expected_output="结论"),  # 未依赖取证步
        PlanStep(step_id="commit", agent_role="Support",
                 allowed_tools=["support.create_ticket"],
                 side_effect=SideEffect.commit, approval_required=True,
                 depends_on=["gather"]),  # 未依赖审查/草稿
        PlanStep(step_id="needy", agent_role="Selector",
                 required_evidence=["selection.analyze"],
                 expected_output="需要选品证据"),  # 无生产者
    ])
    rep = th.evaluate_plan(plan, "看看热点并处理客服工单")
    kinds = {i["kind"] for i in rep["issues"]}
    assert "conclusion_without_evidence_dep" in kinds
    assert "commit_without_review" in kinds
    assert "required_evidence_unproducible" in kinds


def test_parallel_groups_layering():
    plan = Plan(goal="x", steps=[
        PlanStep(step_id="a", agent_role="Orders",
                 allowed_tools=["orders.anomaly_scan"]),
        PlanStep(step_id="b", agent_role="Inventory",
                 allowed_tools=["inventory.low_stock"]),
        PlanStep(step_id="c", agent_role="Critic", depends_on=["a", "b"]),
    ])
    groups = th.parallel_groups(plan)
    assert groups[0] == ["a", "b"]
    assert groups[1] == ["c"]


# ---------------------------------------------------------------- 计划改进

def test_improve_plan_cross_domain_composition():
    run = _run("帮我选一款宠物喂食器，并给它写客服话术和上架文案",
               {"domain": "selection"})
    plan = sup._rule_plan(run)
    improved = th.improve_plan(plan, run["instruction"], run["context"],
                               authorized_tools=sup._user_task_tools(run))
    improved = sup._cap_allocations(improved, run)
    errors = sup.validate_plan(improved, run, sup._user_task_tools(run),
                               sup._authorized_resources(run))
    assert errors == []
    rep = th.evaluate_plan(improved, run["instruction"], run["context"])
    assert rep["coverage_ratio"] == 1.0
    assert rep["granularity_fit"] is True
    ids = {s.step_id for s in improved.steps}
    assert "support_draft" in ids
    support = next(s for s in improved.steps
                   if s.step_id == "support_draft")
    # 证据链拼接：话术步显式依赖结论步（多跳）
    assert "decision" in support.depends_on
    assert improved.scope["extra_steps"] == ["support_draft"]
    assert improved.scope["thinking"]["passed"] is True
    assert rep["parallel_opportunities"]


def test_improve_plan_vague_expands_diagnosis():
    run = _run("最近生意不太好，帮我找找原因")
    plan = sup._rule_plan(run)
    assert len(plan.steps) == 2
    improved = th.improve_plan(plan, run["instruction"], run["context"],
                               authorized_tools=sup._user_task_tools(run))
    ids = {s.step_id for s in improved.steps}
    assert {"scan_orders", "scan_inventory", "hotspot_scan",
            "conclude"} <= ids
    assert improved.clarifications  # 模糊目标留澄清问题卡
    rep = th.evaluate_plan(improved, run["instruction"], run["context"])
    assert rep["granularity_fit"] is True


def test_improve_plan_all_tasks_authorized_and_covered():
    for task in th.THINKING_TASKS:
        run = th._task_run(task)
        plan = sup._rule_plan(run)
        improved = sup._cap_allocations(
            th.improve_plan(plan, task["instruction"],
                            task.get("context"),
                            authorized_tools=sup._user_task_tools(run)),
            run)
        errors = sup.validate_plan(improved, run,
                                   sup._user_task_tools(run),
                                   sup._authorized_resources(run))
        assert errors == [], (task["id"], errors)
        rep = th.evaluate_plan(improved, task["instruction"],
                               task.get("context"))
        assert rep["coverage_ratio"] == 1.0, task["id"]
        assert rep["granularity_fit"] is True, task["id"]
        # commit 步审批语义不被思考层改动
        for s in improved.steps:
            if s.side_effect == SideEffect.commit:
                assert s.approval_required is True


def test_plan_evidence_chain_multihop():
    run = _run("帮我选一款宠物喂食器，并给它写客服话术和上架文案",
               {"domain": "selection"})
    improved = th.improve_plan(sup._rule_plan(run), run["instruction"],
                               run["context"],
                               authorized_tools=sup._user_task_tools(run))
    chain = th.plan_evidence_chain(improved)
    # 多跳链：research → profit → decision → support_draft 逐跳显式引用
    assert "decision" in chain["support_draft"]["consumes_from_steps"]
    assert "profit" in chain["decision"]["consumes_from_steps"]
    assert "research" in chain["profit"]["consumes_from_steps"]
    assert "profit_calc" in chain["decision"]["consumes_kinds"]
    assert "price_samples" in chain["research"]["produces_kinds"]
    assert "profit_calc" in chain["profit"]["produces_kinds"]


# ---------------------------------------------------------------- 结构化反思

def _step(step_id="research", required=None):
    return PlanStep(step_id=step_id, agent_role="Selector",
                    allowed_tools=["selection.analyze"],
                    required_evidence=required or ["selection.analyze"])


def test_reflect_step_structured_missing_and_confidence():
    refl = th.reflect_step(_step(), evidence=[],
                           independent_sources=[])
    assert refl["sufficient"] is False
    assert refl["decision"] == "requery"
    assert refl["missing_detail"]
    m = refl["missing_detail"][0]
    assert m["kind"] == "price_samples"
    from app.agent_routes import ROUTE_KINDS
    assert m["route_type"] in ROUTE_KINDS  # 线1 路线名
    assert m["repair_action"]
    assert 0.0 <= refl["confidence"] <= 1.0
    assert refl["confidence_basis"]


def test_reflect_step_sufficient_confidence_higher():
    ev = [{"id": "e1", "source": "selection.analyze", "is_demo": False,
           "fetched_at": "2026-12-16T10:00:00Z", "payload": {}},
          {"id": "e2", "source": "search_hotspots", "is_demo": False,
           "fetched_at": "2026-12-16T10:00:00Z", "payload": {}}]
    refl = th.reflect_step(_step(), evidence=ev,
                           independent_sources=["selection.analyze",
                                                "search_hotspots"])
    assert refl["sufficient"] is True
    assert refl["decision"] == "continue"
    weak = th.reflect_step(_step(), evidence=[], independent_sources=[])
    assert refl["confidence"] > weak["confidence"]


def test_route_types_align_with_line1():
    from app.agent_routes import ROUTE_KINDS
    assert set(th.ROUTE_TYPES) == set(ROUTE_KINDS)
    assert set(th.GAP_TO_ROUTE.values()) <= set(ROUTE_KINDS)


# ---------------------------------------------------------------- 冲突纠错

def test_detect_conflicts_sign_flip_and_threshold():
    claims = [{"claim_id": "claim:profit:unit_profit",
               "step_id": "profit", "metric": "unit_profit", "value": 42.0,
               "evidence_ids": ["e-old"], "status": "active"},
              {"claim_id": "claim:profit:margin_rate",
               "step_id": "profit", "metric": "margin_rate", "value": 0.21,
               "evidence_ids": ["e-old"], "status": "active"}]
    evidence = [{"id": "e-old", "source": "selection.calc_profit",
                 "payload": {"unit_profit": 42.0, "margin_rate": 0.21}},
                {"id": "e-new", "source": "selection.analyze",
                 "payload": {"candidates": [
                     {"unit_profit": -8.5, "margin_rate": -0.04}]}}]
    corrections = th.detect_conflicts(claims, evidence)
    assert {c["metric"] for c in corrections} == {"unit_profit",
                                                  "margin_rate"}
    assert all(c["severity"] == "high" for c in corrections)
    assert all(c["action"] == "revise_claim" for c in corrections)


def test_detect_conflicts_tolerance_demo_and_own_evidence():
    claims = [{"claim_id": "claim:research:price_median",
               "step_id": "research", "metric": "price_median",
               "value": 100.0, "evidence_ids": ["e1"],
               "status": "active"}]
    # 容差内（+10%）不冲突
    assert th.detect_conflicts(claims, [
        {"id": "e2", "source": "selection.analyze",
         "payload": {"price_median": 110.0}}]) == []
    # 演示证据不触发冲突
    assert th.detect_conflicts(claims, [
        {"id": "e3", "source": "selection.analyze", "is_demo": True,
         "payload": {"price_median": 300.0}}]) == []
    # 断言自身依据不构成冲突
    assert th.detect_conflicts(claims, [
        {"id": "e1", "source": "selection.analyze",
         "payload": {"price_median": 300.0}}]) == []
    # 超容差（+60%）冲突
    got = th.detect_conflicts(claims, [
        {"id": "e4", "source": "selection.analyze",
         "payload": {"price_median": 160.0}}])
    assert len(got) == 1 and got[0]["severity"] == "medium"


def test_apply_corrections_revises_claim_with_history():
    reg = th.ClaimRegistry()
    reg.register("profit", "unit_profit", 42.0, ["e-old"])
    corrections = th.detect_conflicts(reg.to_list(), [
        {"id": "e-new", "source": "selection.analyze",
         "payload": {"unit_profit": -1.0}}])
    applied = th.apply_corrections(reg, corrections)
    assert applied == ["claim:profit:unit_profit"]
    claim = reg.claims[0]
    assert claim["value"] == -1.0
    assert claim["status"] == "revised"
    assert claim["history"][0]["value"] == 42.0


def test_legacy_reflect_never_corrects():
    legacy = th.legacy_reflect(_step(), evidence=[],
                               independent_sources=[])
    assert legacy["corrections"] == []
    assert legacy["decision"] == "gap_noted"


# ---------------------------------------------------------------- 假设管理

def test_assumption_verify_and_refute_with_replan():
    plan = Plan(goal="x", steps=[
        PlanStep(step_id="research", agent_role="Selector",
                 allowed_tools=["selection.analyze"]),
        PlanStep(step_id="profit", agent_role="Selector",
                 depends_on=["research"],
                 allowed_tools=["selection.calc_profit"]),
        PlanStep(step_id="decision", agent_role="Critic",
                 depends_on=["profit"]),
    ])
    reg = th.AssumptionRegistry()
    reg.register("cost_cny", "默认成本·待确认", value=30.0,
                 source="memory_fill",
                 affected_step_ids=["profit"])
    # 容差内 → verified
    out = reg.verify_all([{"id": "e1", "source": "merchant_cost_config",
                           "payload": {"cost_cny": 32.0}}], plan)
    assert out[0]["to_status"] == "verified"
    # 新登记表：超容差 → refuted + 重规划受影响步（含下游 decision）
    reg2 = th.AssumptionRegistry()
    reg2.register("cost_cny", "默认成本·待确认", value=30.0,
                  source="memory_fill", affected_step_ids=["profit"])
    out2 = reg2.verify_all([{"id": "e2", "source": "selection.analyze",
                             "payload": {"cost_cny": 55.0}}], plan)
    assert out2[0]["to_status"] == "refuted"
    assert out2[0]["corrected_value"] == 55.0
    assert out2[0]["requires_replan"] is True
    assert {"profit", "decision"} <= set(out2[0]["affected_step_ids"])
    # 已推翻假设不复活（防重规划循环）
    reg2.register("cost_cny", "默认成本·待确认", value=30.0)
    assert reg2.entries[0]["status"] == "refuted"


def test_assumption_kind_based_verify():
    reg = th.AssumptionRegistry()
    reg.register("time_range", "时间范围默认近 7 天")
    out = reg.verify_all([{"id": "e1", "source": "orders.anomaly_scan",
                           "payload": {}}])
    assert out and out[0]["to_status"] == "verified"


def test_build_assumption_registry_from_plan():
    run = _run("巡检全店订单异常", {"domain": "orders"})
    plan = sup._rule_plan(run)
    reg = th.build_assumption_registry(plan)
    keys = {e["key"] for e in reg.entries}
    assert "time_range" in keys
    entry = next(e for e in reg.entries if e["key"] == "time_range")
    assert "scan_orders" in entry["affected_step_ids"]


# ---------------------------------------------------------------- 测量

def test_thinking_metrics_improvement():
    m = th.evaluate_thinking()
    assert m["task_count"] >= 8
    base, imp = m["summary"]["baseline"], m["summary"]["improved"]
    assert imp["planning_success_rate"] > base["planning_success_rate"]
    assert imp["planning_success_rate"] == 1.0
    assert imp["auth_first_pass_rate"] == 1.0
    assert imp["coverage_rate"] == 1.0
    assert imp["reflection_correction_rate"] == 1.0
    assert base["reflection_correction_rate"] == 0.0
    assert imp["assumption_handling_rate"] == 1.0
    assert imp["avg_parallel_opportunities"] >= \
        base["avg_parallel_opportunities"]
    cross = [r for r in m["tasks"]
             if r["complexity"] == "cross_domain"]
    assert cross and all(r["improved"]["planning_success"]
                         for r in cross)


# ---------------------------------------------------------------- 集成

def _fake_selection_result():
    return {"keyword": "宠物喂食器", "data_status": "real",
            "selection_status": "ok",
            "candidates": [{"name": "宠物喂食器 Pro", "verdict": "go",
                            "score": 82,
                            "provenance": {"priced_samples": 25,
                                           "price_median": 199.0,
                                           "cost_basis": "demo_estimate"}}]}


def test_cross_domain_run_executes_support_draft(fake, monkeypatch):
    store, _ = fake
    from app import tools_robust
    spec = tools_robust.get_spec("selection.analyze")
    monkeypatch.setattr(spec, "fn",
                        lambda keyword, market="both":
                        _fake_selection_result())
    store.create_run(
        "run-cross", "帮我选一款宠物喂食器，并给它写客服话术和上架文案",
        context={"domain": "selection",
                 "selection": {"keyword": "宠物喂食器"}})
    sup.execute_run("run-cross")
    run = store.get_run("run-cross")
    assert run["status"] in ("waiting_approval", "completed"), run
    plan = run["plan"]
    step_ids = [s["step_id"] for s in plan["steps"]]
    assert "support_draft" in step_ids
    created = next(e for e in store.events
                   if e["type"] == "plan.created")
    assert created["payload"]["thinking"]["coverage_ratio"] == 1.0
    # 额外步补执行：话术草稿产物引用上游证据（多跳证据链）
    draft = next(a for a in store.artifacts
                 if a["kind"] == "support_draft")
    assert draft["evidence_ids"]
    ev_ids = {e["id"] for e in store.evidence}
    assert set(draft["evidence_ids"]) <= ev_ids
    assert draft["content"]["based_on_evidence_ids"] == \
        draft["evidence_ids"]
    # 步末结构化反思：置信度/路线/证据链字段完备
    refls = [e for e in store.events if e["type"] == "reflection.round"]
    assert refls
    assert all("confidence" in e["payload"] for e in refls)
    assert all("evidence_chain" in e["payload"] for e in refls)
    assert all(e["payload"]["decision"] for e in refls)
    support_refl = next(e for e in refls
                        if e["payload"].get("step_id") == "support_draft")
    assert support_refl["payload"]["evidence_chain"][
        "consumes_evidence_ids"]


def test_ctx_reflection_correction_event(fake):
    store, _ = fake
    run = store.create_run("run-corr", "宠物喂食器适合卖吗",
                           context={"domain": "selection",
                                    "selection": {"keyword": "宠物喂食器",
                                                  "cost_cny": 80,
                                                  "price_cny": 199}})
    plan = sup.build_plan(run)
    ctx = sup._Ctx(run, plan, {})
    ctx.begin_step("research")
    ev1 = ctx.add_evidence("research", {
        "source": "selection.analyze", "domain": "selection",
        "fetched_at": "2026-12-16T10:00:00Z", "is_demo": False,
        "summary": "首轮", "payload": {"price_median": 100.0}})
    ctx.thinking_claims.register("research", "price_median", 100.0,
                                 [ev1])
    ctx.add_evidence("research", {
        "source": "selection.analyze", "domain": "selection",
        "fetched_at": "2026-12-16T11:00:00Z", "is_demo": False,
        "summary": "补查", "payload": {"price_median": 170.0}})
    ctx.end_step("research", "研究完成")
    corr_events = [e for e in store.events
                   if e["type"] == "reflection.correction"]
    assert corr_events
    assert corr_events[0]["payload"]["metric"] == "price_median"
    assert corr_events[0]["payload"]["new_value"] == 170.0
    claim = ctx.thinking_claims.claims[0]
    assert claim["status"] == "revised" and claim["value"] == 170.0
    refl = next(e for e in store.events
                if e["type"] == "reflection.round")
    assert refl["payload"]["corrections"]
    assert refl["payload"]["thinking_decision"] == "corrected_continue"


def test_ctx_assumption_refuted_triggers_replan_boundary(fake):
    store, _ = fake
    run = store.create_run("run-refute", "宠物喂食器适合卖吗",
                           context={"domain": "selection",
                                    "selection": {"keyword": "宠物喂食器"}})
    plan = sup.build_plan(run)
    ctx = sup._Ctx(run, plan, {})
    ctx.thinking_assumptions.register(
        "cost_cny", "默认成本·待确认", value=30.0, source="memory_fill",
        affected_step_ids=["profit"])
    ctx.begin_step("research")
    ctx.add_evidence("research", {
        "source": "selection.analyze", "domain": "selection",
        "fetched_at": "2026-12-16T10:00:00Z", "is_demo": False,
        "summary": "真实成本样本", "payload": {"cost_cny": 55.0}})
    ctx.end_step("research", "研究完成")
    refuted = [e for e in store.events if e["type"] == "assumption.refuted"]
    assert refuted
    assert refuted[0]["payload"]["corrected_value"] == 55.0
    assert ctx.pending_replan_steps
    # 步边界抛重规划信号（受影响步 profit 未执行）
    with pytest.raises(sup._ReplanRequested) as exc:
        ctx.begin_step("profit")
    assert "profit" in exc.value.affected_step_ids
    # 修正值已回写计划口径
    assert ctx.plan.scope["selection"]["cost_cny"] == 55.0
    assert ctx.plan.scope["selection"]["cost_cny_source"] == \
        "evidence_corrected"


def test_thinking_switch_off_keeps_baseline_plan(fake, monkeypatch):
    monkeypatch.setenv("CP_THINKING", "0")
    run = _run("帮我选一款宠物喂食器，并给它写客服话术和上架文案",
               {"domain": "selection"})
    plan = sup._apply_thinking(sup._rule_plan(run), run)
    assert "thinking" not in (plan.scope or {})
    assert "support_draft" not in {s.step_id for s in plan.steps}
