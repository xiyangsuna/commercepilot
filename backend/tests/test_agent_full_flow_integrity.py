"""完整流程完整性故障注入测试（「中间不能断，必须完整跑完全流程」）。

注入五类故障，断言每个任务到达终态（completed/failed 有界收尾），
且事件序列无 >20s 静默（按 occurred_at 间隔，心跳事件计入）：
①工具抛错 → tool.failed 恰好一次 + 路线/有界收尾到终态；
②LLM 挂死超时 → 重试一次后回退规则计划并完成；
③工具慢（5s）→ tool.progress 持续且最终完成；
④run 停滞（last_event 过旧）→ 看门狗重派发恢复；
⑤事件 emit 冲突 → 退避重试后成功且 seq 连续。
另：emit 重试耗尽 → run.degraded/run 直写 failed 不静默死亡；
SSE 断开不影响 run 执行且订阅不泄漏。
"""
import json
import threading
import time
from datetime import datetime, timedelta, timezone

import pytest

from app import agent_coordinator, agent_event_bus, agent_events
from app import agent_run_store as store
from app import agent_supervisor as sup
from app import agent_watchdog as watchdog

TERMINAL = ("completed", "failed", "cancelled")


@pytest.fixture()
def no_dispatch(monkeypatch):
    calls = []

    def fake_run_execution(run_id, attempt_id="", fencing_token=None):
        calls.append((run_id, attempt_id))

    monkeypatch.setattr(agent_coordinator, "run_execution",
                        fake_run_execution)
    return calls


def _create_run(client, instruction):
    r = client.post("/api/agent/tasks", json={"trigger_source": "page", "instruction": instruction})
    assert r.status_code == 202, r.text
    return r.json()["run_id"]


def _parse_ts(ts):
    dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


def _assert_no_silence(run_id, max_gap_s=20.0):
    evs = agent_events.list_events(run_id, limit=1000)
    assert evs, "事件流为空"
    times = [_parse_ts(e["occurred_at"]) for e in evs]
    gaps = [(b - a).total_seconds() for a, b in zip(times, times[1:])]
    worst = max(gaps) if gaps else 0.0
    assert worst <= max_gap_s, (
        f"事件静默 {worst:.1f}s 超过 {max_gap_s}s（run={run_id}）")
    return evs


def _assert_terminal(run_id):
    run = store.get_run(run_id)
    assert run["run_status"] in TERMINAL, (
        f"run 未到终态: {run['run_status']} stop={run.get('stop_reason')}")
    return run


# ---------------------------------------------------------------- ① 工具抛错

def test_tool_error_still_reaches_terminal(client, no_dispatch, monkeypatch):
    from app import tools_robust
    from app.tools_robust import ToolSpec

    def _boom(**kw):
        raise RuntimeError("injected tool explosion")

    tools_robust.register_tool(ToolSpec(
        name="smooth.boom_probe", fn=_boom, timeout_s=5, max_retries=1,
        backoff_base_s=0.01, side_effect="read"))
    # 选品主工具注入抛错：网关重试→tool.failed→路线补查→有界收尾
    spec = tools_robust.get_spec("selection.analyze")
    monkeypatch.setattr(spec, "fn", _boom)
    monkeypatch.setattr(spec, "max_retries", 1)
    monkeypatch.setattr(spec, "backoff_base_s", 0.01)

    run_id = _create_run(client, "宠物喂食器选品建议")
    sup.execute_run(run_id)
    run = _assert_terminal(run_id)
    evs = _assert_no_silence(run_id)
    types = [e["type"] for e in evs]
    assert "conclusion.emitted" in types
    # 工具终态恰好一次：同一 tool_call_id 不得出现两条终态事件
    terminal_by_call = {}
    for e in evs:
        if e["type"] in ("tool.completed", "tool.failed",
                         "tool.cancelled", "tool.outcome_unknown"):
            cid = e["payload"].get("tool_call_id")
            terminal_by_call.setdefault(cid, []).append(e["type"])
    dup = {k: v for k, v in terminal_by_call.items() if len(v) > 1}
    assert not dup, f"工具终态重复: {dup}"
    assert "tool.failed" in types  # 抛错可见为终态事件
    assert run["run_status"] == "completed"  # 证据不足有界收尾


def test_tool_thread_exception_converted_to_failed(client, no_dispatch,
                                                   monkeypatch):
    """工具执行线程内部异常（网关外）也转 tool.failed 不悬挂。"""
    run_id = _create_run(client, "检查发货异常生成方案")
    run = store.get_run(run_id)
    plan = sup._rule_plan(run)
    ctx = sup._Ctx(run, plan, {})

    def _explode(*a, **kw):
        raise ValueError("worker thread died")

    monkeypatch.setattr(ctx, "_execute_tool_cancellable", _explode)
    res = ctx.call_tool("gather", "search_hotspots", {}, agent="Supervisor")
    assert not res.ok and res.status == "failed"
    evs = agent_events.list_events(run_id, limit=200)
    failed = [e for e in evs if e["type"] == "tool.failed"]
    assert len(failed) == 1
    assert "tool_execution_error" in failed[0]["payload"]["detail"]


# ---------------------------------------------------------------- ② LLM 超时

def test_llm_hang_timeout_falls_back_and_completes(client, no_dispatch,
                                                   monkeypatch):
    # 生产钳制下限 5s 会使 1.5s 不生效、多角色串行超时叠加超阈值；
    # 测试直接钉住超时函数取 1.5s，保证时序断言确定性（生产钳制不变）。
    from app import config as app_config
    monkeypatch.setattr(app_config, "llm_call_timeout_s", lambda: 1.5)
    blocker = threading.Event()

    class _HangingClient:
        enabled = True
        usage = {}

        def chat_stream(self, messages, run_id=None, cancel_token=None):
            blocker.wait(30)  # 模拟 provider 永久阻塞
            yield {"type": "final", "content": "{}", "tool_calls": [],
                   "streaming": False}

        def _parse_json_text(self, text):
            return json.loads(text)

    monkeypatch.setattr(sup, "_role_client",
                        lambda role: _HangingClient())
    run_id = _create_run(client, "宠物喂食器选品建议")
    t0 = time.monotonic()
    sup.execute_run(run_id)
    elapsed = time.monotonic() - t0
    blocker.set()
    assert elapsed < 25, f"LLM 挂死未及时回退: {elapsed:.1f}s"
    run = _assert_terminal(run_id)
    evs = _assert_no_silence(run_id)
    timeouts = [e for e in evs if e["type"] == "message.status"
                and e["payload"].get("status") == "timeout"]
    assert len(timeouts) == 2, "应超时→重试一次→再超时回退"
    assert all("超时" in e["payload"]["note"] for e in timeouts)
    plan = run.get("plan") or {}
    scope = plan.get("scope") or {}
    assert scope.get("execution_mode") == "rule"
    assert "超时" in (scope.get("execution_mode_reason") or "") or \
        "Timeout" in (scope.get("execution_mode_reason") or "") or \
        "llm_unavailable" in (scope.get("execution_mode_reason") or "")


# ---------------------------------------------------------------- ③ 慢工具

def test_slow_tool_progress_and_completes(client, no_dispatch):
    from app import tools_robust
    from app.tools_robust import ToolSpec

    def _slow(**kw):
        time.sleep(5)
        return {"items": [1]}

    tools_robust.register_tool(ToolSpec(
        name="smooth.slow5_probe", fn=_slow, timeout_s=20, max_retries=0,
        side_effect="read"))
    run_id = _create_run(client, "检查发货异常生成方案")
    run = store.get_run(run_id)
    ctx = sup._Ctx(run, sup._rule_plan(run), {})
    ctx.authorized_tools = None
    res = ctx.call_tool("gather", "smooth.slow5_probe", {},
                        agent="Supervisor")
    assert res.ok
    evs = _assert_no_silence(run_id)
    progress = [e for e in evs if e["type"] == "tool.progress"]
    assert len(progress) >= 2, "5s 工具应有多次进度（2s 周期）"
    completed = [e for e in evs if e["type"] == "tool.completed"]
    assert completed and all(
        e["seq"] < completed[-1]["seq"] for e in progress)


# ---------------------------------------------------------------- ④ 看门狗恢复

def test_outbox_reenqueue_resets_attempts(client, no_dispatch):
    """回归（2026-12-17 审计 S1 批准后卡死）：outbox attempts 达上限
    后 claim_outbox 永不领取；显式重入队（审批续跑/看门狗重派）必须
    重置 attempts，否则运行在恢复循环里永久挂起。"""
    run_id = _create_run(client, "帮我看看宠物喂食器值不值得做")
    run = store.get_run(run_id)
    attempt_id = run["attempt_id"]
    # 耗尽领取次数：反复 claim + mark failed 直至 attempts 达上限
    for _ in range(6):
        items = [i for i in store.claim_outbox(limit=50)
                 if i["run_id"] == run_id]
        if not items:
            break
        store.mark_outbox(items[0]["id"], "failed")
    exhausted = [i for i in store.claim_outbox(limit=50)
                 if i["run_id"] == run_id]
    assert not exhausted, "attempts 达上限后应不可领取（复现卡死前置条件）"
    # 显式重入队后必须可再次领取
    store.enqueue_outbox(run_id, attempt_id, "dispatch",
                         {"run_id": run_id, "attempt_id": attempt_id})
    again = [i for i in store.claim_outbox(limit=50)
             if i["run_id"] == run_id]
    assert again, "重入队后 outbox 应可领取"


def test_watchdog_redispatches_stalled_run(client, no_dispatch):
    run_id = _create_run(client, "检查发货异常生成方案")
    store.transition(run_id, "planning")
    store.transition(run_id, "running")
    # 手工造停滞：最后事件与心跳回拨 10 分钟，租约过期（进程重启场景）
    past = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
    from app import db
    c = db.conn()
    try:
        c.execute("UPDATE agent_run_events SET occurred_at=? WHERE run_id=?",
                  (past, run_id))
        c.execute("UPDATE runs SET heartbeat_at=?, lease_owner='dead-worker',"
                  " lease_expires_at=?, updated_at=? WHERE run_id=?",
                  (past, past, past, run_id))
        c.commit()
    finally:
        c.close()
    dispatched = []
    report = watchdog.sweep(
        dispatch=lambda run: dispatched.append(run["run_id"]))
    assert report["stall_triggered"] >= 1
    assert report["recovered"] >= 1
    assert dispatched == [run_id]
    evs = agent_events.list_events(run_id, limit=200)
    types = [e["type"] for e in evs]
    assert "watchdog.triggered" in types
    assert "watchdog.recovered" in types
    trig = next(e for e in evs if e["type"] == "watchdog.triggered")
    assert trig["payload"]["diagnosis"] == "worker_lost"
    assert trig["payload"]["action"] == "redispatch"
    # 重派发后真实执行可续跑到终态（检查点恢复）
    sup.execute_run(run_id)
    _assert_terminal(run_id)


def test_watchdog_waiting_heartbeat_visible(client, no_dispatch):
    """等待审批期间看门狗发 run.heartbeat，等待不呈静默。"""
    run_id = _create_run(client, "检查发货异常生成方案")
    store.transition(run_id, "planning")
    store.transition(run_id, "running")
    art = store.create_artifact(run_id, "draft", {"text": "草稿"})
    store.create_approval(run_id, "step1", art["artifact_id"],
                          {"action": "write_station_draft"})
    store.transition(run_id, "waiting_approval")
    report = watchdog.sweep(dispatch=lambda run: None)
    assert report["examined"] >= 1
    evs = agent_events.list_events(run_id, limit=200)
    hb = [e for e in evs if e["type"] == "run.heartbeat"]
    assert hb, "等待审批期间应有心跳事件"
    assert hb[-1]["payload"]["waiting_status"] == "waiting_approval"
    # 未超时不误终结
    assert store.get_run(run_id)["run_status"] == "waiting_approval"


# ---------------------------------------------------------------- ⑤ emit 冲突

def test_emit_conflict_retries_then_succeeds(client, no_dispatch,
                                             monkeypatch):
    run_id = _create_run(client, "检查发货异常生成方案")
    real_emit_in_txn = agent_events.emit_in_txn
    calls = {"n": 0}

    def flaky(c, rid, type_, payload=None, **kw):
        calls["n"] += 1
        if calls["n"] <= 2:
            raise RuntimeError("database is locked (injected)")
        return real_emit_in_txn(c, rid, type_, payload, **kw)

    monkeypatch.setattr(agent_events, "emit_in_txn", flaky)
    ev = agent_events.emit(run_id, "tool.completed",
                           {"tool": "orders.query", "tool_call_id": "tc-x"})
    assert calls["n"] == 3
    evs = agent_events.list_events(run_id, limit=100)
    seqs = [e["seq"] for e in evs]
    assert seqs == list(range(1, len(seqs) + 1)), "seq 连续无空洞"
    assert ev["seq"] == seqs[-1]


def test_emit_exhaustion_marks_run_failed_not_silent(client, no_dispatch,
                                                     monkeypatch):
    run_id = _create_run(client, "检查发货异常生成方案")

    def always_fail(c, rid, type_, payload=None, **kw):
        raise RuntimeError("permanent write conflict (injected)")

    monkeypatch.setattr(agent_events, "emit_in_txn", always_fail)
    with pytest.raises(RuntimeError):
        agent_events.emit(run_id, "tool.completed", {"tool": "x"})
    run = store.get_run(run_id)
    assert run["run_status"] == "failed", "emit 耗尽后 run 必须有界终结"
    assert "event_write_failed" in (run.get("stop_reason") or "")


# ---------------------------------------------------------------- SSE 断开

def test_sse_disconnect_does_not_affect_run(client, no_dispatch):
    run_id = _create_run(client, "检查发货异常生成方案")
    with client.stream("GET", f"/api/agent/runs/{run_id}/events") as resp:
        assert resp.status_code == 200
        it = resp.iter_lines()
        first = [next(it) for _ in range(3)]
        assert any(ln.startswith("data:") for ln in first)
    # 断开后订阅清理（给服务端 finally 一点时间）
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        if not agent_event_bus._subscribers.get(run_id):
            break
        time.sleep(0.1)
    assert not agent_event_bus._subscribers.get(run_id), "订阅泄漏"
    # run 执行不受断开影响：完整跑到终态，事件可重放补齐
    sup.execute_run(run_id)
    _assert_terminal(run_id)
    evs = _assert_no_silence(run_id)
    assert any(e["type"] == "conclusion.emitted" for e in evs)


def test_budget_exceeded_still_emits_conclusion(monkeypatch):
    """预算耗尽收尾必发结论节+conclusion.emitted（断点：任务结束无结论呈现）。"""
    from app import agent_supervisor as sup
    from app import agent_events as ev
    emitted = []
    monkeypatch.setattr(sup, "_emit", lambda rid, t, p=None, **kw: emitted.append((t, p or {})))
    monkeypatch.setattr(ev, "list_events", lambda rid, after_seq=0, limit=200: [
        {"type": "evidence.added", "payload": {"evidence_id": "ev_1"}}])
    sup._emit_budget_conclusion("run_x", {"completed_steps": ["s1", "s2"]})
    types = [t for t, _ in emitted]
    # 回执四段：预算耗尽也逐节发 claim/gap/risk 后发 conclusion.emitted
    assert types == ["conclusion.delta"] * 3 + ["conclusion.emitted"]
    assert [p["section_kind"] for _t, p in emitted[:3]] == [
        "claim", "gap", "risk"]
    assert emitted[-1][1]["stop_reason"] == "budget_exceeded"
    assert emitted[-1][1]["quality"] == "partial"
    assert emitted[-1][1]["receipt"]["touchpoints"]
    # 已有结论时不重复发
    emitted.clear()
    monkeypatch.setattr(ev, "list_events", lambda rid, after_seq=0, limit=200: [
        {"type": "conclusion.emitted", "payload": {}}])
    sup._emit_budget_conclusion("run_x", {})
    assert emitted == []
