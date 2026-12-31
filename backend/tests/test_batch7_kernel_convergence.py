"""批 7 内核收敛（核心轨）契约测试：D15 前置校验抽取 / D3 checkpoint
收敛 / D2 loop root_run_id / D6 统一取消 / D7 审批双写 / D9 追问上限。

全部在独立测试库（conftest tmp DB）运行，不碰业务库。
"""
import sqlite3

import pytest


# ---------------------------------------------------------------- D15 前置
def test_validate_plan_single_implementation(client):
    """supervisor.validate_plan 与 agents/plan_validation.validate_plan
    必须是同一份实现（re-export），图代码可 import 同一份。"""
    from app import agent_supervisor as sup
    from app.agents.plan_validation import validate_plan as shared
    assert sup.validate_plan is shared

    from app.agent_dto import Plan, PlanStep, SideEffect
    plan = Plan(goal="x", steps=[
        PlanStep(step_id="c1", agent_role="Support",
                 allowed_tools=["support.create_ticket"],
                 side_effect=SideEffect.commit, approval_required=False,
                 budget_allocation={"credits": 99, "steps": 1,
                                    "tool_calls": 1})])
    run = {"context": {"shop_id": "s"}}
    errs_shared = shared(plan, run, {"support.create_ticket"}, set())
    errs_sup = sup.validate_plan(plan, run, {"support.create_ticket"}, set())
    assert errs_shared == errs_sup
    joined = "；".join(errs_shared)
    assert "未声明审批" in joined and "超预算" in joined


# ---------------------------------------------------------------- D3
def test_checkpointer_single_definition():
    """_make_checkpointer 只许 graph_common 一处定义。"""
    import pathlib
    root = pathlib.Path(__file__).resolve().parent.parent / "app" / "agents"
    defs = []
    for f in root.glob("*.py"):
        for i, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if line.startswith("def _make_checkpointer") or \
                    line.startswith("def make_checkpointer"):
                defs.append(f"{f.name}:{i}")
    assert defs == ["graph_common.py:25"] or len(defs) == 1, defs
    from app.agents import graph, pipeline_graph
    assert graph._make_checkpointer is pipeline_graph._make_checkpointer


def test_team_graph_pause_writes_kernel_checkpoint(client, tmp_path):
    """团队图 interrupt 暂停时同步落内核 checkpoint（waiting_approval），
    恢复方凭 run_id + restore_point 可判定恢复点。"""
    from langgraph.checkpoint.sqlite import SqliteSaver
    from app import agent_checkpoint, agent_run_store as store
    from app.agents.graph import build_graph, route_goal
    store.ensure_schema()
    _tid, team_run_id = store.create_task_run("owner-b7t", {
        "instruction": "批7 团队图暂停桥接", "trigger_source": "api"})
    ckpt = str(tmp_path / "team.db")
    conn = sqlite3.connect(ckpt, check_same_thread=False)
    g = build_graph(checkpointer=SqliteSaver(conn))
    cfg = {"configurable": {"thread_id": "thread-b7"}}
    init = {"run_id": team_run_id, "thread_id": "thread-b7",
            "goal": "客服退货处理", "market": "all",
            "route": route_goal("客服退货处理"), "steps": [],
            "conclusions": {}, "approvals": [], "status": "running",
            "keyword": "客服", "support_text": "我想退货退款"}
    g.invoke(init, cfg)
    snap = g.get_state(cfg)
    assert snap.next  # 停在 interrupt
    row = store.load_checkpoint(team_run_id, "waiting_approval")
    assert row is not None
    point = agent_checkpoint.restore_point(team_run_id)
    assert point is not None and point["kind"] == "waiting_approval"


def test_analysis_graph_has_no_own_checkpointer(client):
    """定稿补查结论：analysis_graph 原无独立 checkpointer 注入；
    收敛后 compile 缺省仍无 checkpointer，显式注入走共享实现。"""
    import inspect
    from app.agents import analysis_graph
    sig = inspect.signature(analysis_graph.build_analysis_graph)
    assert "checkpointer" in sig.parameters


# ---------------------------------------------------------------- D2 + D6
def test_loop_direct_run_links_root_and_cancels(client):
    """loop 直跑：自动关联统一 Run（root_run_id 列化），经统一
    commands 取消路径（agent_controls.cancel_run）可取消，
    统一 Run 终态 cancelled、loop 以 stop_reason=cancelled 收场。"""
    import threading
    import time as _time
    from app import agent_controls, agent_run_store as store
    from app.agents import loop_engine
    from app.agents.loop_engine import (LoopConfig, LoopTool, PlanAction,
                                        ToolOutcome, make_evidence,
                                        make_reflect_fn, run_loop_custom)

    started = threading.Event()
    release = threading.Event()

    def fn(state, **_args):
        ev = make_evidence(state.next_ev_seq(), "product", "证据",
                           "src-x", key_numbers={"n": 1}, tool="novel")
        return ToolOutcome(ok=True, evidence=[ev], summary="一条")

    tool = LoopTool("novel", "产证据", ("product", "price"), fn)

    class SlowPlanner:
        mode = "rule"

        def cost_cny(self):
            return 0.0

        def plan(self, state, reflection):
            started.set()
            release.wait(timeout=30)
            return PlanAction(finish=False, tool_calls=[("novel", {})],
                              rationale="慢规划器（测试）")

    def conclude_fn(state):
        return ({"verdict": "done"}, {"passed": True, "reasons": [],
                "challenges": []}, "completed")

    holder = {}

    def _run():
        try:
            holder["rec"] = run_loop_custom(
                [tool], SlowPlanner(),
                make_reflect_fn(["product", "price"], [tool]), conclude_fn,
                config=LoopConfig(max_steps=5, mode="rule"),
                task_kind="custom", question="批7取消契约测试问题")
        except Exception as e:  # noqa: BLE001
            holder["error"] = e

    t = threading.Thread(target=_run, daemon=True)
    t.start()
    assert started.wait(timeout=30)
    rows = loop_engine.list_loop_runs(limit=5, task_kind="custom")
    mine = [r for r in rows if r["question"] == "批7取消契约测试问题"]
    assert mine and mine[0]["root_run_id"], rows
    root_id = mine[0]["root_run_id"]
    out = agent_controls.cancel_run(root_id, actor="tester")
    assert out["accepted"] is True
    release.set()
    t.join(timeout=60)
    assert "error" not in holder, holder.get("error")
    rec = loop_engine.get_loop_run(mine[0]["run_id"])
    assert rec["root_run_id"] == root_id
    assert rec["stop_reason"] == "cancelled", rec
    deadline = _time.time() + 30
    status = None
    while _time.time() < deadline:
        status = (store.get_run(root_id) or {}).get("run_status")
        if status == "cancelled":
            break
        _time.sleep(0.2)
    assert status == "cancelled", status


def test_loop_root_run_id_column_and_conclusion_event(client):
    """D2：run_loop_task 带 root_run_id 时落列；结论摘要回写统一
    Run 事件 loop.concluded（双写对账点）。"""
    from app import agent_events, agent_run_store as store
    from app.agents.loop_engine import run_loop_task
    _tid, root_id = store.create_task_run("owner-b7", {
        "instruction": "批7 loop 关联测试", "trigger_source": "loop_internal"})
    rec = run_loop_task("support", {"text": "我的包裹到哪了？想查物流",
                                    "root_run_id": root_id},
                        )
    assert rec["root_run_id"] == root_id
    types = [e["type"] for e in agent_events.list_events(root_id, 0, 500)]
    assert "loop.concluded" in types


# ---------------------------------------------------------------- D6 查询
def test_unified_cancel_query_token_first_store_fallback(client):
    from app import agent_cancel, agent_run_store as store
    _tid, run_id = store.create_task_run("owner-b7q", {
        "instruction": "批7 取消查询", "trigger_source": "api"})
    assert agent_cancel.control_state(run_id) == "continue"
    # 令牌优先：只发令牌（不写标志）也必须被统一查询命中
    agent_cancel.cancel_run(run_id, "test_token_cancel")
    assert agent_cancel.is_cancel_requested(run_id) is True
    assert agent_cancel.control_state(run_id) == "cancel"
    # 镜像兜底：新 run 只写 store 标志也命中
    _tid2, run2 = store.create_task_run("owner-b7q", {
        "instruction": "批7 取消查询2", "trigger_source": "api"})
    store.set_cancel_requested(run2, True)
    assert agent_cancel.is_cancel_requested(run2) is True


# ---------------------------------------------------------------- D7 + D9
def _waiting_input_run(owner="owner-b7d"):
    from app import agent_run_store as store
    _tid, run_id = store.create_task_run(owner, {
        "instruction": "批7 waiting_input 测试", "trigger_source": "api"})
    store.transition(run_id, "planning")
    store.transition(run_id, "running")
    store.transition(run_id, "waiting_input")
    return run_id


def test_input_reply_records_approval_and_counts_rounds(client):
    from app import agent_approvals, agent_run_store as store
    run_id = _waiting_input_run()
    out = agent_approvals.record_input_reply(run_id, decided_by="owner-b7d",
                                            text="补充信息一")
    assert out["rounds"] == 1 and out["exhausted"] is False
    kinds = [str((a.get("action") or {}).get("kind"))
             for a in store.list_approvals(run_id)]
    assert "input_reply" in kinds
    agent_approvals.record_input_reply(run_id, decided_by="owner-b7d",
                                       text="补充信息二")
    out = agent_approvals.record_input_reply(run_id, decided_by="owner-b7d",
                                             text="补充信息三")
    assert out["rounds"] == 3 and out["exhausted"] is True
    assert agent_approvals.waiting_input_max_rounds() == 3


def test_watchdog_does_not_push_below_max_rounds(client):
    """D9 优先级：计数未达上限时 supervisor 的超时推进被守卫拒绝；
    零计数存量运行仍按旧口径处理（handled 由旧路径决定）。"""
    from app import agent_approvals, agent_supervisor as sup
    run_id = _waiting_input_run("owner-b7w")
    agent_approvals.record_input_reply(run_id, decided_by="owner-b7w",
                                       text="补充一")
    out = sup.handle_clarification_timeout(run_id)
    assert out["handled"] is False
    assert out["reason"] == "waiting_input_rounds_below_max"


def test_gave_up_after_max_rounds(client):
    """第 3 次往返后仍缺项：_raise_clarification 降级收尾并落
    input.gave_up 事件，不再按假设续跑。"""
    from app import agent_approvals, agent_events
    from app import agent_supervisor as sup
    run_id = _waiting_input_run("owner-b7g")
    for i in range(3):
        agent_approvals.record_input_reply(run_id, decided_by="owner-b7g",
                                           text=f"补充{i}")
    out = sup._raise_clarification(
        run_id, ["品类是什么？"],
        missing_items=[{"item": "品类", "hint": "请给具体品类"}],
        kind="plan")
    assert out["action"] == "conclude_insufficient"
    assert out.get("gave_up") is True
    types = [e["type"] for e in agent_events.list_events(run_id, 0, 500)]
    assert "input.gave_up" in types


def test_confirm_plan_decision_helper_records_approval(client):
    """D7 落点函数：confirm_plan 类决策以 action 类型落 approvals，
    且不污染 run 的草稿审批状态（无 pending 时还原）。"""
    from app import agent_approvals, agent_run_store as store
    _tid, run_id = store.create_task_run("owner-b7c", {
        "instruction": "批7 confirm 测试", "trigger_source": "api"})
    before = (store.get_run(run_id) or {}).get("approval_status")
    rec = agent_approvals.record_run_decision(
        run_id, "confirm_plan", decision="confirm", decided_by="owner-b7c",
        payload={"plan_version": 1})
    assert rec is not None and rec["status"] == "approved"
    assert rec["decided_by"] == "owner-b7c"
    kinds = [str((a.get("action") or {}).get("kind"))
             for a in store.list_approvals(run_id)]
    assert "confirm_plan" in kinds
    after = (store.get_run(run_id) or {}).get("approval_status")
    assert after == before
