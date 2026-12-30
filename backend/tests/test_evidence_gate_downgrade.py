"""证据不足清零三包专项测试（后端核心线）。

覆盖 OpenSpec：
- evidence-gate-downgrade：终态两档制（verified/partial）、置信度
  三级、回执四段、行动卡仅用户侧缺项、诚实性回归（无证据不产
  方向判断）；
- degraded-step-execution：步骤 degraded（非 skipped）、假设区间
  测算（盈亏平衡数学/假设逐项标注/方向性判定）、预算预留 60%、
  穷尽 9 项留痕、抽取 outcome 真实性；
- thinking-chain-coherence：reasoning.delta/completed、plan.updated
  状态序列、plan.revised human_summary、结构化引用校验、统一
  充分性口径（反思缺口与终局缺口一致）、事件契约完整性（含前端
  注册表登记）。
"""
import importlib.util
import json
from pathlib import Path

import pytest

from app import agent_events
from app import agent_supervisor as sup
from app.agent_evidence_repair import (
    EXHAUSTION_MEANS, build_exhaustion_trace, build_gap_items,
    summarize_touchpoints)
from app.agent_routes import repair_route_budget_cap
from app.agent_thinking import (
    assess_sufficiency, grade_claim, overall_confidence, reflection_note)

BACKEND = Path(__file__).resolve().parent.parent
FRONTEND_TYPES = BACKEND.parent / "frontend" / "src" / "types.ts"


# ---------------------------------------------------------------- 底座替身

def _load_loops_test_module():
    spec = importlib.util.spec_from_file_location(
        "test_agent_loops_mod", BACKEND / "tests" / "test_agent_loops.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def sup_fake(client, monkeypatch):
    mod = _load_loops_test_module()
    store = mod.FakeStore()
    events = mod.FakeEvents(store)
    monkeypatch.setattr(sup, "STORE", store)
    monkeypatch.setattr(sup, "EVENTS", events)
    return mod, store


def _events_for(store, run_id, etype=None):
    evs = [e for e in store.events if e.get("run_id") == run_id]
    if etype:
        evs = [e for e in evs if e["type"] == etype]
    return evs


def _insufficient_selection(keyword, market="both", **kw):
    return {"keyword": keyword, "market": market, "candidates": [],
            "data_status": "insufficient_data",
            "notes": ["公开源未返回带价样本"], "source_status": []}


def _patch_selection_insufficient(monkeypatch):
    from app import tools_robust
    for name in ("selection.analyze", "analyze_selection"):
        spec = tools_robust.get_spec(name)
        if spec is not None:
            monkeypatch.setattr(spec, "fn", _insufficient_selection)
    hot = tools_robust.get_spec("search_hotspots")
    if hot is not None:
        monkeypatch.setattr(hot, "fn",
                            lambda market="all", limit=5: {"hotspots": []})


# ---------------------------------------------------------------- 置信度三级

def test_grade_claim_three_levels():
    # 缺项 → 低
    g = grade_claim(required_complete=False, independent_source_count=3)
    assert g["level"] == "low" and g["level_basis"]
    # 默认成本封顶中
    g = grade_claim(required_complete=True, independent_source_count=3,
                    cost_pending=True, cited_sample_count=5)
    assert g["level"] == "medium"
    assert any("默认成本" in b for b in g["level_basis"])
    # 网页抽取样本封顶中
    g = grade_claim(required_complete=True, independent_source_count=3,
                    extraction_only=True, cited_sample_count=5)
    assert g["level"] == "medium"
    assert any("抽取" in b for b in g["level_basis"])
    # 单源封顶中
    g = grade_claim(required_complete=True, independent_source_count=1,
                    cited_sample_count=5)
    assert g["level"] == "medium"
    # 齐备+多源+样本足 → 高
    g = grade_claim(required_complete=True, independent_source_count=3,
                    cited_sample_count=5)
    assert g["level"] == "high"


def test_pending_material_excludes_scope_defaults():
    """范围默认（受影响步不在计划内）不封顶等级；数值假设恒实质。"""
    from app.agent_thinking import AssumptionRegistry
    reg = AssumptionRegistry()
    reg.register("time_range", "时间范围默认近 7 天", affected_step_ids=[])
    reg.register("clarification", "按推荐继续")
    reg.register("cost_cny", "默认成本·待确认", value=45)
    reg.register("market", "市场默认双源",
                 affected_step_ids=["research"])
    material = {e["key"] for e in reg.pending_material()}
    assert material == {"cost_cny", "market"}
    assert len(reg.pending()) == 4


def test_overall_confidence_weighted():
    conf = overall_confidence(
        [{"level": "high", "weight": 2}, {"level": "low", "weight": 1}],
        independent_source_count=3, citation_coverage=1.0)
    assert conf["level"] == "medium"
    assert any("分布" in b for b in conf["basis"])
    conf = overall_confidence([], independent_source_count=0,
                              citation_coverage=0.0, missing_count=2)
    assert conf["level"] == "low"
    assert any("不产方向判断" in b for b in conf["basis"])


# ---------------------------------------------------------------- 统一充分性

def test_sufficiency_unified_and_reflection_note():
    ev = [{"id": "ev-1", "source": "selection.analyze",
           "payload": {"priced_count": 0}}]
    suf = assess_sufficiency(ev, ["selection.analyze"],
                             required_evidence=["selection.analyze"],
                             loop_kind="B", user_cost=80.0)
    assert suf["sufficient"] is False
    items = [m.get("item") or m.get("label") or ""
             for m in suf["missing_detail"]]
    assert items and any("带价" in i or "价格" in i or "样本" in i
                         for i in items), items
    note = reflection_note(suf, evidence_count=1, source_count=1)
    assert "缺" in note and "因为" in note and "所以" in note, note
    # 同一口径：终局缺口（build_gap_items）与反思缺口同源
    missing_items = [{"item": i, "hint": m.get("cause") or ""}
                     for i, m in zip(items, suf["missing_detail"])]
    gaps = build_gap_items(missing_items, [], [], None)
    assert [g["item"] for g in gaps] == items


# ---------------------------------------------------------------- 区间测算

class _CalcCtx:
    """最小 ctx：calc_profit 走真实工具函数。"""

    def __init__(self):
        self.calls = []

    def call_tool(self, step_id, tool, args, agent="Selector"):
        from app.tools_robust import get_spec
        self.calls.append((tool, dict(args)))
        spec = get_spec(tool)
        assert spec is not None, tool

        class _R:
            ok = True
            value = spec.fn(**args)
        return _R()


def test_interval_breakeven_math_and_assumptions():
    from app.agent_loops import estimate_profit_interval
    ctx = _CalcCtx()
    out = estimate_profit_interval(ctx, keyword="宠物喂食器",
                                   candidates=[], cost=72.0,
                                   cost_source_label="商家成本配置",
                                   user_price=None)
    # 盈亏平衡价 = 72 / (1 - 0.28) = 100
    assert out["breakeven_price_cny"] == 100.0
    labels = [s["label"] for s in out["scenarios"]]
    assert labels == ["盈亏平衡价", "目标毛利率15%价", "目标毛利率30%价"]
    margins = [s["margin_rate"] for s in out["scenarios"]]
    assert abs(margins[0]) < 0.01
    assert abs(margins[1] - 0.15) < 0.01
    assert abs(margins[2] - 0.30) < 0.01
    # 每场景经 calc_profit 工具计算（3 次调用）
    assert len(ctx.calls) == 3
    assert all(t == "selection.calc_profit" for t, _ in ctx.calls)
    # 假设逐项标注来源与待确认标记
    for a in out["assumptions"]:
        assert a.get("source") and "pending_confirmation" in a
    # 保守场景毛利率 0% <15%、乐观 30% >0 → undetermined + lean
    assert out["directional_verdict"] == "undetermined"
    assert out["lean"] == "go"


def test_interval_directional_go_and_no_go():
    from app.agent_loops import estimate_profit_interval
    # 价格带低位也赚钱（保守毛利率 ≥15%）→ go
    cands = [{"price_cny": 200.0}, {"price_cny": 220.0},
             {"price_cny": 240.0}]
    out = estimate_profit_interval(_CalcCtx(), keyword="x",
                                   candidates=cands, cost=72.0,
                                   cost_source_label="商家成本配置",
                                   user_price=None)
    assert out["directional_verdict"] == "go"
    # 价格带高位仍亏（乐观毛利率 <0）→ no_go
    cands = [{"price_cny": 50.0}, {"price_cny": 55.0},
             {"price_cny": 60.0}]
    out = estimate_profit_interval(_CalcCtx(), keyword="x",
                                   candidates=cands, cost=72.0,
                                   cost_source_label="商家成本配置",
                                   user_price=None)
    assert out["directional_verdict"] == "no_go"
    # 成本与价格均缺 → 如实 insufficient_basis，不编造数字
    out = estimate_profit_interval(_CalcCtx(), keyword="x",
                                   candidates=[], cost=None,
                                   cost_source_label="", user_price=None)
    assert out["outcome"] == "insufficient_basis"
    assert out["scenarios"] == []


# ---------------------------------------------------------------- 预算预留

def test_repair_route_budget_cap_math():
    assert repair_route_budget_cap(40, 0) == 24
    assert repair_route_budget_cap(40, 10) == 14
    assert repair_route_budget_cap(40, 30) == 0
    assert repair_route_budget_cap(0, 0) == 0


def test_route_executor_budget_reserve_stops():
    from app.agent_routes import Route, RouteContext, RouteExecutor

    def _route(rid):
        return Route(route_id=rid, kind="source_switch", title=rid,
                     action={"type": "tool", "tool": "selection.analyze",
                             "args": {"keyword": "x"}, "agent": "Selector"},
                     expected_gain=0.8, score=0.8)

    attempted = []

    class _Res:
        ok = False
        value = {"candidates": []}
        error = "no samples"

    def _call_tool(step_id, tool, args, agent="Selector"):
        attempted.append(tool)
        return _Res()

    ex = RouteExecutor(emit=lambda *a, **k: None,
                       call_tool=_call_tool,
                       add_evidence=lambda step_id, ev: "ev-x",
                       check_sufficient=lambda: (False, []),
                       tool_call_budget=1)
    ctx = RouteContext(domain="selection", loop_kind="B", keyword="x")
    out = ex.run([_route("r1"), _route("r2"), _route("r3")], ctx)
    # 子预算 1 次工具调用：只探 1 条路线即停，保结论步额度
    assert len(attempted) == 1
    assert out["budget_reserve_reached"] is True
    assert out["tool_calls_used"] == 1


# ---------------------------------------------------------------- 穷尽留痕

def test_exhaustion_trace_nine_means():
    assert len(EXHAUSTION_MEANS) == 9
    trace = build_exhaustion_trace(
        repair_attempts=[{"action": "expand_query", "outcome": "failed"},
                         {"action": "switch_source_retry",
                          "outcome": "failed"}],
        route_attempts=[{"route_id": "source.cache_refresh",
                         "kind": "source_switch", "outcome": "failed"}],
        budget_reserve_reached=True)
    by_key = {t["means"]: t for t in trace}
    assert set(by_key) == {k for k, _label in EXHAUSTION_MEANS}
    assert by_key["expand_query"]["attempted"] is True
    assert by_key["switch_source"]["attempted"] is True
    assert by_key["cache_refresh"]["attempted"] is True
    assert by_key["budget_reserve"]["attempted"] is True
    gaps = build_gap_items(
        [{"item": "带价样本", "hint": "公开源无带价样本"}],
        [{"item": "带价样本", "kind": "source_not_connected",
          "why": "联盟数据源未接通", "user_side": True}],
        trace, {"entry_path": "admin/sources"})
    assert gaps[0]["attempted_routes"], "缺口必须列已尝试路线"
    assert gaps[0]["entry"] == "admin/sources"
    assert gaps[0]["user_side"] is True


# ---------------------------------------------------------------- 引用校验

def test_rationale_citation_validation():
    from app.agent_events import validate_rationale_citations
    clean, val = validate_rationale_citations(
        "基于 [ev-1] 与 [ev-ghost] 判断", {"ev-1"})
    assert "[ev-1]" in clean
    assert "[ev-ghost]" not in clean
    assert "引用已校验移除" in clean
    assert val and val["invalid"] == ["ev-ghost"]
    clean, val = validate_rationale_citations("无引用文本", {"ev-1"})
    assert clean == "无引用文本" and val is None


# ---------------------------------------------------------------- 契约完整性

def test_event_contract_registration_and_frontend_registry():
    contract = agent_events.EVENT_CONTRACT_ALL
    for etype, fields in {
        "plan.updated": ("plan_version", "steps"),
        "plan.revised": ("plan_version", "added_steps", "rerun_steps",
                         "reason", "human_summary"),
        "reasoning.delta": ("item_id", "round", "text_delta"),
        "reasoning.completed": ("item_id", "round", "text"),
        "step.degraded": ("step_id", "reason"),
        "conclusion.emitted": ("status", "quality", "confidence",
                               "receipt"),
        "run.completed": ("receipt",),
    }.items():
        assert etype in contract, f"{etype} 未登记契约表"
        for f in fields:
            assert f in contract[etype], f"{etype} 缺字段 {f}"
    for etype in ("plan.round", "reflection.round"):
        assert "based_on_evidence_ids" in contract[etype]
        assert "tool_result_refs" in contract[etype]
    delta_fields = contract["conclusion.delta"]
    assert "claim" in delta_fields and "items" in delta_fields
    # 前端注册表同步登记（只登记，组件归前端线）
    # 批 3a 后 types.ts 为桶文件，注册表实体在 types/ 领域模块中，
    # 故合并桶文件与 types/ 全部模块文本一起查（断言口径不变）。
    types_ts = FRONTEND_TYPES.read_text(encoding="utf-8") + "\n" + "\n".join(
        p.read_text(encoding="utf-8")
        for p in sorted(FRONTEND_TYPES.parent.glob("types/*.ts")))
    for etype in ("plan.updated", "reasoning.delta",
                  "reasoning.completed", "step.degraded"):
        assert f"'{etype}'" in types_ts, f"前端注册表缺 {etype}"


# ---------------------------------------------------------------- 抽取 outcome

def test_extraction_outcome_truthfulness():
    from app.agent_routes import (
        _extraction_failure_reason, _priced_evidence_count)
    captcha = {"candidates": [], "source_status": [
        {"source": "crawl4ai-web", "status": "captcha_wall",
         "detail": "页面疑似验证码/人机验证墙"}]}
    assert _extraction_failure_reason(captcha)
    assert _priced_evidence_count(captcha) == 0
    priced = {"candidates": [{"price_cny": 99.0,
                              "provenance": {"priced_count": 1}}]}
    assert _extraction_failure_reason(priced) == ""
    assert _priced_evidence_count(priced) == 1


# ---------------------------------------------------------------- 推理流

def test_reasoning_delta_and_completed_stream(client, monkeypatch):
    from app import agent_coordinator, agent_run_store as store
    monkeypatch.setattr(agent_coordinator, "run_execution",
                        lambda *a, **k: None)
    r = client.post("/api/agent/tasks",
                    json={"trigger_source": "page", "instruction": "宠物喂食器选品建议"})
    run_id = r.json()["run_id"]

    class _StreamClient:
        enabled = True
        usage = {}

        def chat_stream(self, messages, run_id=None, cancel_token=None):
            yield {"type": "delta", "delta_index": 0, "text": "先看"}
            yield {"type": "delta", "delta_index": 1, "text": "价格带"}
            yield {"type": "final", "content": "先看价格带",
                   "tool_calls": [], "streaming": True,
                   "first_token_latency_ms": 5}

    out = sup.emit_llm_stream(run_id, _StreamClient(), [],
                              phase="planning")
    assert out["content"] == "先看价格带"
    evs = agent_events.list_events(run_id, limit=200)
    deltas = [e for e in evs if e["type"] == "reasoning.delta"]
    assert [d["payload"]["text_delta"] for d in deltas] == ["先看", "价格带"]
    assert all(d["payload"]["round"] == 1 for d in deltas)
    done = [e for e in evs if e["type"] == "reasoning.completed"]
    assert done and done[0]["payload"]["text"] == "先看价格带"
    assert done[0]["payload"]["item_id"] == deltas[0]["payload"]["item_id"]
    # 非流式阶段摘要：plan.phase 带确定性 stage_summary
    phases = [e for e in evs if e["type"] == "plan.phase"]
    assert all("stage_summary" in e["payload"] for e in phases) or not phases


# ---------------------------------------------------------------- 集成：诚实性回归

def test_no_evidence_partial_conclusion_honesty(sup_fake, monkeypatch):
    """无带价证据：partial 降级结论、无法判断、低等级、回执四段。"""
    mod, store = sup_fake
    _patch_selection_insufficient(monkeypatch)
    store.create_run("run-honest", "判断宠物喂食器是否适合进入",
                     context={"domain": "selection",
                              "selection": {"keyword": "宠物喂食器",
                                            "cost_cny": 80.0}})
    sup.execute_run("run-honest")
    run = store.get_run("run-honest")
    assert run["status"] in ("completed", "waiting_approval"), run
    concl = _events_for(store, "run-honest", "conclusion.emitted")
    assert concl
    p = concl[-1]["payload"]
    assert p["status"] in ("concluded", "awaiting_approval")
    assert p["quality"] == "partial"
    assert p["confidence"]["level"] == "low"
    # 无证据不产方向判断：主张要么带引用、要么明示无法判断
    for c in p["claims"]:
        assert c["evidence_ids"] or "无法判断" in c["text"], c
        assert c["level"] in ("high", "medium", "low")
        assert c["level_basis"]
    # 判定产物只能 undetermined（区间方向性），不得 go
    decisions = [a for a in store.artifacts
                 if a["kind"] == "selection_decision"]
    assert decisions
    assert decisions[-1]["content"]["verdict"] == "undetermined"
    # 回执四段 + 触点一致
    receipt = p["receipt"]
    assert receipt["conclusion"]["claims"] == p["claims"]
    assert receipt["conclusion"]["gaps"] == p["gaps"]
    assert receipt["conclusion"]["risks"] == p["risks"]
    assert receipt["confidence"] == p["confidence"]
    assert receipt["gaps"] == p["gaps"]
    # run.completed 回执触点以终局事件账为准（结论后发生的自动
    # 填充也计入）；结论时刻回执为当时快照，不得超终局计数
    completed = _events_for(store, "run-honest", "run.completed")
    assert completed, "降级结论后运行应完成并发出 run.completed"
    rc = completed[-1]["payload"]["receipt"]
    assert rc["conclusion"]["claims"] == p["claims"]
    tp = summarize_touchpoints(_events_for(store, "run-honest"))
    by_type = tp["required_by_type"]
    assert rc["touchpoints"]["input"] == sum(
        v for k, v in by_type.items() if k != "approval")
    assert rc["touchpoints"]["approval"] == by_type.get("approval", 0)
    assert rc["touchpoints"]["auto_filled"] == len(
        _events_for(store, "run-honest", "input.auto_filled"))
    assert receipt["touchpoints"]["auto_filled"] <= \
        rc["touchpoints"]["auto_filled"]
    # 缺口逐项含已尝试路线与穷尽留痕
    assert p["gaps"] and all("attempted_routes" in g for g in p["gaps"])
    assert p["exhaustion_trace"]
    assert len(p["exhaustion_trace"]) == 9
    # 结论分节 claim→gap→risk
    deltas = _events_for(store, "run-honest", "conclusion.delta")
    kinds = [d["payload"]["section_kind"] for d in deltas]
    assert kinds[-2:] == ["gap", "risk"]
    assert all(k == "claim" for k in kinds[:-2])


def test_degraded_steps_and_plan_updated_sequence(sup_fake, monkeypatch):
    """证据缺项步 degraded（非 skipped），plan.updated 状态序列完整。"""
    mod, store = sup_fake
    _patch_selection_insufficient(monkeypatch)
    store.create_run("run-deg", "判断宠物喂食器是否适合进入",
                     context={"domain": "selection",
                              "selection": {"keyword": "宠物喂食器",
                                            "cost_cny": 80.0}})
    sup.execute_run("run-deg")
    degraded = {e["step_id"] for e in
                _events_for(store, "run-deg", "step.degraded")}
    assert {"profit", "decision"} <= degraded
    skipped = {e["step_id"] for e in
               _events_for(store, "run-deg", "step.skipped")}
    assert not ({"profit", "decision", "research"} & skipped)
    # 区间测算产物 + 假设标注
    intervals = [a for a in store.artifacts
                 if a["kind"] == "profit_interval"]
    assert intervals
    content = intervals[0]["content"]
    assert content["breakeven_price_cny"] == 111.11
    assert content["assumptions"]
    # plan.updated：pending→running→degraded/completed 序列可见
    updates = _events_for(store, "run-deg", "plan.updated")
    assert updates
    seen_statuses = {}
    for u in updates:
        for s in u["payload"]["steps"]:
            seen_statuses.setdefault(s["step_id"], []).append(s["status"])
    assert seen_statuses["profit"][0] == "pending"
    assert "running" in seen_statuses["profit"]
    assert seen_statuses["profit"][-1] == "degraded"
    # reflection.round 结构化引用齐备
    refl = _events_for(store, "run-deg", "reflection.round")
    assert refl
    for e in refl:
        assert "based_on_evidence_ids" in e["payload"]
        assert "tool_result_refs" in e["payload"]


def test_plan_revised_human_summary(sup_fake, monkeypatch):
    """模糊目标自动填充修订：plan.revised 带人话 human_summary。"""
    mod, store = sup_fake
    _patch_selection_insufficient(monkeypatch)
    store.create_run("run-rev", "帮我看看有什么好卖的",
                     context={"domain": "general"})
    sup.execute_run("run-rev")
    revised = _events_for(store, "run-rev", "plan.revised")
    assert revised, "澄清自动填充应产生计划修订"
    p = revised[-1]["payload"]
    assert p.get("human_summary"), p
    assert "因为" in p["human_summary"]
    assert p.get("plan_version") is not None or p.get("reason")
    # 修订后 plan.updated 同步最新状态表（FakeStore 事件按序追加）
    all_evs = _events_for(store, "run-rev")
    last_rev_idx = max(i for i, e in enumerate(all_evs)
                       if e["type"] == "plan.revised")
    assert any(e["type"] == "plan.updated"
               for e in all_evs[last_rev_idx + 1:])


def test_action_card_only_user_side_gaps(sup_fake, monkeypatch):
    """非用户侧缺项（工具/源无样本）不发行动卡；结论仍 partial 产出。"""
    mod, store = sup_fake
    _patch_selection_insufficient(monkeypatch)
    store.create_run("run-card", "判断宠物喂食器是否适合进入",
                     context={"domain": "selection",
                              "selection": {"keyword": "宠物喂食器",
                                            "cost_cny": 80.0}})
    sup.execute_run("run-card")
    cards = _events_for(store, "run-card", "evidence.action_required")
    concl = _events_for(store, "run-card", "conclusion.emitted")
    assert concl and concl[-1]["payload"]["quality"] == "partial"
    gaps = concl[-1]["payload"]["gaps"]
    user_side = [g for g in gaps if g.get("user_side")]
    if not user_side:
        assert not cards, "无用户侧缺项不得发行动卡"
    else:
        assert cards
        card = cards[0]["payload"]
        assert card.get("attempted_routes") is not None
        assert card.get("why_auto_cannot")
        assert card.get("resume_entry") or card.get("entry_path")

