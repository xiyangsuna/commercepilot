"""终态必达修复测试（P1d 联调观察①②）：threadId 路由不串话 /
interrupt 无活跃 turn 与孤儿 run 终态兜底 / turn 看门狗对账 /
审批拒绝 completed-with-rejection / 审批等待保活 10s 与终态自停。"""
import threading
import time

from app import agent_run_store as store
from app.agent_dto import CreateTaskRequest
from app.codex_kernel.heartbeat import (APPROVAL_KEEPALIVE_S,
                                        HeartbeatManager, should_emit)
from app.codex_kernel.supervisor import CodexSupervisor, _TurnCtx


def _make_run():
    _t, run_id = store.create_task_run(
        "owner1", CreateTaskRequest(instruction="终态测试"))
    return run_id


def _running_ctx(sup, run_id, owner="owner1", thread_id=""):
    ctx = _TurnCtx(run_id, owner)
    ctx.state.thread_id = thread_id
    sup._active[run_id] = ctx
    sup._active_by_owner[owner] = run_id
    return ctx


def test_notification_routed_by_thread_not_owner_slot():
    sup = CodexSupervisor()
    run_a, run_b = _make_run(), _make_run()
    ctx_a = _running_ctx(sup, run_a, thread_id="thread-A")
    ctx_b = _running_ctx(sup, run_b, thread_id="thread-B")
    # owner 单槽指向 B（后启动者），A 的 turn/completed 不得落到 B
    sup._on_notification("owner1", "turn/completed",
                         {"threadId": "thread-A",
                          "turn": {"id": "tA", "status": "completed"}})
    assert ctx_a.done.is_set()
    assert not ctx_b.done.is_set()
    assert ctx_a.state.turn_status == "completed"


def test_server_request_routed_by_thread():
    sup = CodexSupervisor()
    run_a, run_b = _make_run(), _make_run()
    _running_ctx(sup, run_a, thread_id="thread-A")
    _running_ctx(sup, run_b, thread_id="thread-B")
    result = sup._on_server_request(
        "owner1", "item/commandExecution/requestApproval",
        {"threadId": "thread-A", "command": "rm"}, 1)
    assert result["decision"] == "decline"
    from app import agent_events
    types_a = [e["type"] for e in
               agent_events.list_events(run_a, after_seq=0, limit=50)]
    types_b = [e["type"] for e in
               agent_events.list_events(run_b, after_seq=0, limit=50)]
    assert "approval.auto_declined" in types_a
    assert "approval.auto_declined" not in types_b


def test_interrupt_no_active_turn_recovers_terminal():
    sup = CodexSupervisor()
    run_id = _make_run()
    ctx = _running_ctx(sup, run_id, thread_id="thread-X")
    ctx.state.turn_id = "turn-X"

    class FakeClient:
        def turn_interrupt(self, thread_id, turn_id, timeout=30):
            raise RuntimeError("no active turn")

        def thread_read(self, thread_id, timeout=30):
            return {"thread": {"turns": [
                {"id": "turn-X", "status": "completed", "items": []}]}}

    sup.get_or_start = lambda owner: FakeClient()
    out = sup.interrupt(run_id)
    assert out["interrupted"] is True
    assert out.get("no_active_turn_recovered") is True
    assert ctx.done.is_set()
    assert ctx.state.turn_status == "completed"


def test_interrupt_orphan_run_forces_terminal():
    sup = CodexSupervisor()
    run_id = _make_run()
    store.transition(run_id, "planning")
    store.transition(run_id, "running")
    out = sup.interrupt(run_id)
    assert out["interrupted"] is True
    assert out.get("orphan_recovered") is True
    assert store.get_run(run_id)["run_status"] in (
        "interrupted", "cancelled")
    # 终态后重复 interrupt 幂等
    out2 = sup.interrupt(run_id)
    assert out2["interrupted"] is True


def test_wait_turn_watchdog_reconciles_without_notification():
    sup = CodexSupervisor()
    run_id = _make_run()
    ctx = _running_ctx(sup, run_id, thread_id="thread-W")
    ctx.state.turn_id = "turn-W"

    class FakeClient:
        def thread_read(self, thread_id, timeout=30):
            return {"thread": {"turns": [
                {"id": "turn-W", "status": "completed", "items": []}]}}

    assert sup._wait_turn(ctx, FakeClient(), "thread-W") is True
    assert ctx.state.turn_status == "completed"


def test_approval_decline_finalizes_completed_with_rejection():
    sup = CodexSupervisor()
    run_id = _make_run()
    store.transition(run_id, "planning")
    store.transition(run_id, "running")
    ctx = _running_ctx(sup, run_id, thread_id="thread-D")
    ctx.state.turn_status = "completed"
    ctx.approval_declined = True
    ctx.state.tool_calls = [{"tool": "delegate_qoder",
                             "status": "failed"}]
    sup._finalize(ctx, 12.0)
    run = store.get_run(run_id)
    assert run["run_status"] == "completed", run
    assert run.get("stop_reason") == "approval_declined"


def test_approval_keepalive_5s_and_phase():
    # P1e 真执行复盘：审批等待 10.2s 静默超 6s 预算，保活收紧至 5s
    assert APPROVAL_KEEPALIVE_S == 5.0
    assert should_emit(100.0, 94.0, "waiting_approval") is True
    assert should_emit(100.0, 96.0, "waiting_approval") is False
    assert should_emit(100.0, 96.0, "running") is True


def test_heartbeat_self_stops_on_terminal():
    emitted = []
    states = iter(["waiting_approval"] * 3 + ["terminal"] * 5)
    mgr = HeartbeatManager(
        emit_fn=lambda rid, et, p: emitted.append((et, p)),
        interval=0.05, approval_interval=0.05, tick_s=0.02)
    mgr.start("run_hb_test", lambda: next(states, "terminal"))
    deadline = time.time() + 3
    while time.time() < deadline and "run_hb_test" in mgr._runs:
        time.sleep(0.05)
    assert "run_hb_test" not in mgr._runs
    assert emitted
    assert emitted[0][1]["phase"] == "approval_waiting"
    assert emitted[0][1]["keepalive"] is True
