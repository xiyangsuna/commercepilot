"""P1c 护城河测试：预算缰绳硬停 / Critic 打回 / 置信度分级 /
路线策略注入 / 成本账本入账 / 缺证自愈链 / fault-mcp partial 降级 /
路由意图补齐与 turn 作用域。"""
from types import SimpleNamespace

from app import agent_run_store as store
from app.agent_dto import CreateTaskRequest
from app.codex_kernel import cost_ledger, moat, route_policy
from app.codex_kernel.supervisor import CodexSupervisor, _TurnCtx
from app.mcp_servers import base


def _make_run():
    _t, run_id = store.create_task_run(
        "owner1", CreateTaskRequest(instruction="护城河测试"))
    store.transition(run_id, "planning")
    store.transition(run_id, "running")
    return run_id


def _ctx(run_id):
    sup = CodexSupervisor()
    ctx = _TurnCtx(run_id, "owner1")
    ctx.state.turn_status = "completed"
    return sup, ctx


def _add_evidence(run_id, source):
    return store.add_evidence(run_id, {
        "source": source, "data_time": "2026-12-21T00:00:00+00:00",
        "content_hash": "a" * 64, "summary": "s",
        "payload": {"x": 1}})


# ------------------------------------------------------------ 预算缰绳
def test_budget_token_trip(monkeypatch):
    monkeypatch.setenv("CP_CODEX_BUDGET_TOKENS", "100")
    monkeypatch.setenv("CP_CODEX_BUDGET_CREDITS", "60")
    reins = moat.BudgetReins("run_test_token")
    assert reins.on_token_usage(
        {"total": {"inputTokens": 50, "outputTokens": 10,
                   "totalTokens": 60}}) is False
    assert reins.on_token_usage(
        {"total": {"inputTokens": 321, "outputTokens": 123,
                   "totalTokens": 444}}) is True
    assert reins.trip_kind == "token"


def test_budget_credits_trip(monkeypatch):
    monkeypatch.setenv("CP_CODEX_BUDGET_CREDITS", "1.5")
    reins = moat.BudgetReins("run_test_credits")
    assert reins.on_credits(1.0) is False
    assert reins.on_credits(2.0) is True
    assert reins.trip_kind == "credits"
    gap = moat.budget_gap(reins)
    assert "预算" in gap["item"] and gap["budget"]["tripped"]


def test_budget_switch_off(monkeypatch):
    monkeypatch.setenv("CP_CODEX_MOAT_BUDGET", "0")
    monkeypatch.setenv("CP_CODEX_BUDGET_TOKENS", "1")
    reins = moat.BudgetReins("run_test_off")
    assert reins.on_token_usage(
        {"total": {"totalTokens": 9999}}) is False


def test_budget_finalize_partial(monkeypatch):
    monkeypatch.setenv("CP_CODEX_BUDGET_TOKENS", "100")
    run_id = _make_run()
    sup, ctx = _ctx(run_id)
    ev = _add_evidence(run_id, "search_hotspots")
    ctx.state.delegate = {
        "status": "ok", "conclusion": f"已取证 [{ev}]",
        "evidence_refs": [ev], "credits": 0.5, "drafts": [],
        "write_proposals": []}
    ctx.credits_total = 0.5
    ctx.delegate_calls = 1
    assert moat.reins_for(run_id).on_token_usage(
        {"total": {"totalTokens": 444}}) is True
    sup._finalize(ctx, 5.0)
    run = store.get_run(run_id)
    assert run["run_status"] == "completed"
    assert run["result_quality"] == "partial"
    assert run["stop_reason"] == "budget_exceeded"
    cost = cost_ledger.run_cost(run_id)
    assert cost and cost["budget_tripped"] == 1
    assert cost["terminal_state"] == "completed"


# ------------------------------------------------------------ Critic
def test_critic_rejects_unknown_ref():
    result = moat.critic_check(
        "结论引用 [ev_aaaaaaaaaaaaaaaa] 与 [ev_fault0000000000]",
        {"evidence_refs": ["ev_aaaaaaaaaaaaaaaa"]}, [],
        ["ev_aaaaaaaaaaaaaaaa"])
    assert result["passed"] is False
    assert result["invalid_refs"] == ["ev_fault0000000000"]
    assert result["valid_refs"] == ["ev_aaaaaaaaaaaaaaaa"]


def test_critic_passes_valid_refs():
    result = moat.critic_check(
        "结论 [ev_aaaaaaaaaaaaaaaa]",
        {"evidence_refs": ["ev_aaaaaaaaaaaaaaaa"]}, [],
        ["ev_aaaaaaaaaaaaaaaa"])
    assert result["passed"] is True


def test_critic_downgrade_finalize():
    run_id = _make_run()
    sup, ctx = _ctx(run_id)
    ev = _add_evidence(run_id, "search_hotspots")
    ctx.critic_redo_done = True  # 重做已用尽 → 降级路径
    ctx.state.delegate = {
        "status": "ok",
        "conclusion": f"结论 [{ev}] 另见 [ev_fault0000000000]",
        "evidence_refs": [ev], "credits": 1.0, "drafts": [],
        "write_proposals": []}
    ctx.credits_total = 1.0
    ctx.delegate_calls = 1
    sup._finalize(ctx, 5.0)
    run = store.get_run(run_id)
    assert run["run_status"] == "completed"
    assert run["result_quality"] == "partial"
    from app import agent_events
    evs = agent_events.list_events(run_id, after_seq=0, limit=200)
    rejected = [e for e in evs if e["type"] == "critic_rejected"]
    assert rejected and rejected[-1]["payload"]["action"] == "downgrade"
    concl = [e for e in evs if e["type"] == "conclusion.emitted"]
    assert "ev_fault0000000000" not in str(
        concl[-1]["payload"]["claims"])


def test_critic_gate_redo_instruction():
    run_id = _make_run()
    sup, ctx = _ctx(run_id)
    ev = _add_evidence(run_id, "search_hotspots")
    ctx.state.delegate = {
        "status": "ok",
        "conclusion": f"结论 [{ev}] [ev_fault0000000000]",
        "evidence_refs": [ev], "credits": 1.0}
    run = store.get_run(run_id)
    correction = sup._critic_gate(ctx, run)
    assert correction and "Critic 打回" in correction
    assert ctx.critic_redo_done is True
    from app import agent_events
    types = [e["type"] for e in
             agent_events.list_events(run_id, after_seq=0, limit=100)]
    assert "critic_rejected" in types


# ------------------------------------------------------------ 分级
def test_grade_verified():
    evs = [{"evidence_id": f"ev_{i}", "source": s}
           for i, s in enumerate(["a", "b", "a"])]
    g = moat.grade(evidence=evs,
                   cited_refs=["ev_0", "ev_1", "ev_2"],
                   critic={"passed": True, "reasons": []},
                   budget_tripped=False, conclusion="结论",
                   delegate_ok=True)
    assert g["quality"] == "verified"
    assert g["independent_sources"] == 2


def test_grade_partial_never_insufficient():
    g = moat.grade(evidence=[], cited_refs=[], critic=None,
                   budget_tripped=False, conclusion="降级结论",
                   delegate_ok=False)
    assert g["quality"] == "partial"
    assert g["gaps"]  # 缺口明示，非死胡同
    assert all("insufficient" not in str(x) for x in g["gaps"])


# ------------------------------------------------------------ 路线策略
def test_route_policy_switch_after_streak():
    run_id = _make_run()
    route_policy.reset_scope(run_id)
    h1 = route_policy.record_outcome(
        run_id, "search_hotspots", False, error_kind="tool_error",
        fallback_tools=("list_data_sources",))
    assert h1["switched"] is False and h1["streak"] == 1
    h2 = route_policy.record_outcome(
        run_id, "search_hotspots", False, error_kind="tool_error",
        fallback_tools=("list_data_sources",))
    assert h2["switched"] is True
    assert "换源" in h2["route_hint"]
    from app import agent_events
    types = [e["type"] for e in
             agent_events.list_events(run_id, after_seq=0, limit=100)]
    assert "route.switched" in types and "route.attempted" in types
    ok = route_policy.record_outcome(run_id, "search_hotspots", True)
    assert ok["streak"] == 0


def test_route_policy_needs_no_streak():
    run_id = _make_run()
    h = route_policy.record_outcome(
        run_id, "sorftime_call", False, error_kind="needs_key")
    assert h["streak"] == 0 and "行动卡" in h["route_hint"]


# ------------------------------------------------------------ 成本账本
def test_cost_ledger_roundtrip(monkeypatch):
    monkeypatch.delenv("CP_CODEX_BUDGET_CREDITS", raising=False)
    run_id = _make_run()
    rec = cost_ledger.record_run_cost(
        run_id, owner_id="owner1", credits=3.25, delegate_calls=1,
        token_usage_events=[{"total": {"inputTokens": 321,
                                        "outputTokens": 123,
                                        "totalTokens": 444}}],
        evidence_count=4, result_quality="partial",
        terminal_state="completed")
    assert rec["credits"] == 3.25 and rec["tokens_total"] == 444
    assert rec["evidence_count"] == 4
    # 单调不减：第二程执行以 0 入账不得覆盖已入账 credits
    rec2 = cost_ledger.record_run_cost(
        run_id, owner_id="owner1", credits=0.0, delegate_calls=0,
        terminal_state="completed")
    assert rec2["credits"] == 3.25 and rec2["delegate_calls"] == 1
    cost_ledger.set_budget_config("budget_credits", 7.5)
    limits = cost_ledger.budget_limits()
    assert limits["credits"] == 7.5
    assert limits["credits_source"] == "pg_config"
    monkeypatch.setenv("CP_CODEX_BUDGET_CREDITS", "9")
    assert cost_ledger.budget_limits()["credits"] == 9.0


# ------------------------------------------------------------ 缺证自愈
def _fake_res(ok, value=None, error="", kind="", fallbacks=()):
    return SimpleNamespace(ok=ok, value=value, error=error,
                           error_kind=kind, suggested_action="",
                           fallback_tools=tuple(fallbacks))


def test_heal_query_expansion(monkeypatch):
    calls = []

    def fake_execute(tool, args, scope="global", approved=None):
        calls.append((tool, dict(args)))
        if args.get("keyword") == "宠物喂食器":
            return _fake_res(False, error="无结果", kind="tool_error")
        return _fake_res(True, value={"items": [1]})

    monkeypatch.setattr(base, "execute_catalog", fake_execute)
    res = base.execute_with_heal("search_hotspots",
                                 {"keyword": "宠物喂食器"}, scope="t")
    assert res.ok and res.healed is True
    kinds = [a["kind"] for a in res.heal_attempts]
    assert "query_expansion" in kinds or "retry_transient" in kinds


def test_heal_needs_action_card(monkeypatch):
    def fake_execute(tool, args, scope="global", approved=None):
        return _fake_res(False, error="SHOPME_API_KEY 未配置",
                         kind="needs_key")

    monkeypatch.setattr(base, "execute_catalog", fake_execute)
    res = base.execute_with_heal("sorftime_call", {"keyword": "x"},
                                 scope="t")
    assert res.ok is False
    assert res.action_card and res.action_card["kind"] == \
        "source_not_connected"
    assert res.action_card["attempted_routes"] is not None


def test_heal_write_tool_no_retry(monkeypatch):
    calls = []

    def fake_execute(tool, args, scope="global", approved=None):
        calls.append(tool)
        return _fake_res(False, error="失败", kind="tool_error")

    monkeypatch.setattr(base, "execute_catalog", fake_execute)
    res = base.execute_with_heal("send_dingtalk_card", {}, scope="t")
    assert res.ok is False and len(calls) == 1
    assert res.heal_attempts == []


# ------------------------------------------------------------ fault-mcp
def test_fault_mcp_partial_finalize():
    run_id = _make_run()
    sup, ctx = _ctx(run_id)
    ctx.state.delegate = {
        "status": "needs_config",
        "message": "MCP delegate server 当前不可用（逐域开关关闭）",
        "conclusion": "委托通道当前不可用，未编造结论。行动卡：重新启用",
        "evidence_refs": [], "credits": 0, "drafts": [],
        "write_proposals": [], "degraded_reason": "delegate_unavailable",
        "action_card": {"action": "重新启用 delegate 域"}}
    sup._finalize(ctx, 3.0)
    run = store.get_run(run_id)
    assert run["run_status"] == "completed"
    assert run["result_quality"] == "partial"
    assert run["stop_reason"] == "delegate_unavailable"
    from app import agent_events
    types = [e["type"] for e in
             agent_events.list_events(run_id, after_seq=0, limit=200)]
    assert "engine_error" not in types
    assert "conclusion.emitted" in types


def test_accumulate_delegate_idempotent_late_absorb():
    """通知竞态：delegate 结果晚于 _wait_turn 吸收时 credits 不漏记。"""
    run_id = _make_run()
    sup, ctx = _ctx(run_id)
    sup._accumulate_delegate(ctx)  # delegate 尚未吸收
    assert ctx.delegate_calls == 0
    ctx.state.delegate = {"status": "ok", "credits": 4.5,
                          "conclusion": "x"}
    sup._accumulate_delegate(ctx)
    sup._accumulate_delegate(ctx)  # 幂等不重复计数
    assert ctx.delegate_calls == 1 and ctx.credits_total == 4.5


# ------------------------------------------------------------ 路由补齐
def test_router_intents_five_domains():
    from app.codex_kernel.responses_router import classify_intent
    intent, _s, task = classify_intent(
        "顾客投诉宠物饮水机漏水要求退款，帮我拟客服处理话术")
    assert intent == "客服处理" and "漏水" in task
    intent, _s, task = classify_intent("帮我做今天的热点日报：宠物用品")
    assert intent == "热点日报" and "search_hotspots" in task
    intent, _s, task = classify_intent("帮我看看库存情况，哪些 SKU 快缺货")
    assert intent == "经营复盘" and "inventory" in task
    intent, _s, task = classify_intent("帮我给宠物喂食器写上架物料")
    assert intent == "上架物料"
    intent, _s, task = classify_intent("帮我看看宠物喂食器值不值得做")
    assert intent == "选品决策" and "宠物喂食器" in task
    # 复盘语境的退款不是客服工单（R1 误路由回归）
    intent, _s, _t = classify_intent(
        "帮我做经营复盘：看看最近订单、库存和退款情况，给改进建议")
    assert intent == "经营复盘"
    from app.mcp_servers import registry
    assert registry.domain_for_task(
        "帮我做经营复盘：看看最近订单、库存和退款情况") == "review"
    assert registry.domain_for_task(
        "顾客投诉宠物饮水机漏水要求退款，帮我拟客服处理话术") == "support"


def test_plan_turn_scoped_to_latest_user_message():
    from app.codex_kernel.responses_router import plan_turn
    body = {"input": [
        {"type": "message", "role": "user",
         "content": [{"type": "input_text", "text": "猫砂值不值得做"}]},
        {"type": "function_call", "name": "delegate_qoder"},
        {"type": "function_call_output", "output": "old"},
        {"type": "message", "role": "user",
         "content": [{"type": "input_text",
                      "text": "Critic 打回：引用不存在，请重做"}]},
    ], "tools": [{"type": "namespace", "name": "mcp__delegate",
                  "tools": [{"name": "delegate_qoder"}]}]}
    kind, _payload = plan_turn(body)
    assert kind == "plan"  # 新 turn 不误判旧 delegate 输出
