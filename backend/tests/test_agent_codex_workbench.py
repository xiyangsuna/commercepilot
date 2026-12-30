"""Codex 式工作台后端线回归：Thread/Turn、Steer、取消令牌树、
流式输出、两级安全会话授权 + 验收指标实测。

指标（steer 生效延迟、流式首 token 延迟）写入
evidence/agent-first/codex-workbench-metrics.json（与
acceptance-metrics.json 同口径：指标名/门槛/实测/通过/时间/环境）。
"""
import json
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app import (agent_cancel, agent_controls, agent_coordinator,
                 agent_events, agent_run_store as store, agent_supervisor)
from app.agent_dto import BudgetSpec, CreateTaskRequest, Plan

BACKEND = Path(__file__).resolve().parent.parent
EVIDENCE_DIR = BACKEND / "evidence" / "agent-first"
METRICS_PATH = EVIDENCE_DIR / "codex-workbench-metrics.json"

_METRICS: dict = {}


def _record_metric(name, threshold, measured, passed, unit="", note=""):
    _METRICS[name] = {
        "name": name, "threshold": threshold, "measured": measured,
        "unit": unit, "passed": bool(passed),
        "measured_at": datetime.now(timezone.utc).isoformat(),
        "environment": "pytest TestClient + 隔离测试库（SQLite tmp / PG 测试 schema），"
                       "流式为注入的 mock stream_transport（无真实 LLM Key）",
        "note": note,
    }


@pytest.fixture(scope="module", autouse=True)
def _write_metrics():
    yield
    if not _METRICS:
        return
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    existing = {}
    if METRICS_PATH.exists():
        try:
            existing = {m["name"]: m for m in
                        json.loads(METRICS_PATH.read_text(encoding="utf-8"))
                        .get("metrics", [])}
        except Exception:
            existing = {}
    existing.update(_METRICS)
    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source": "backend/tests/test_agent_codex_workbench.py",
        "metrics": [existing[k] for k in sorted(existing)],
    }
    tmp = METRICS_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    tmp.replace(METRICS_PATH)


@pytest.fixture()
def no_dispatch(monkeypatch):
    calls = []

    def fake_run_execution(run_id, attempt_id="", fencing_token=None):
        calls.append((run_id, attempt_id))

    monkeypatch.setattr(agent_coordinator, "run_execution",
                        fake_run_execution)
    return calls


def _create(owner="alice", instruction="检查最近7天发货异常", idem=None):
    req = CreateTaskRequest(instruction=instruction, idempotency_key=idem,
                            budget=BudgetSpec())
    return store.create_task_run(owner, req)


def _complete_run(run_id):
    run = store.get_run(run_id)
    if run["run_status"] == "queued":
        store.transition(run_id, "planning")
        run = store.get_run(run_id)
    if run["run_status"] == "planning":
        store.transition(run_id, "running")
    store.transition(run_id, "completed", result_quality="verified")


# ---------------------------------------------------------------- Thread/Turn
def test_thread_api_create_list_detail(client, no_dispatch):
    r = client.post("/api/agent/threads",
                    json={"trigger_source": "page", "instruction": "检查最近7天发货异常，生成处置方案"})
    assert r.status_code == 202, r.text
    body = r.json()
    thread_id, run_id = body["thread_id"], body["run_id"]
    assert body["task_id"] == thread_id and body["turn_index"] == 1

    lst = client.get("/api/agent/threads").json()
    mine = [t for t in lst["items"] if t["thread_id"] == thread_id]
    assert len(mine) == 1
    item = mine[0]
    assert set(item) >= {"thread_id", "title", "status", "updated_at",
                         "last_run_id", "turn_count"}
    assert item["last_run_id"] == run_id and item["turn_count"] == 1

    detail = client.get(f"/api/agent/threads/{thread_id}").json()
    assert detail["thread"]["thread_id"] == thread_id
    assert [t["run_id"] for t in detail["turns"]] == [run_id]
    assert detail["turns"][0]["turn_index"] == 1
    assert detail["last_event_seq"] >= 1
    assert "artifacts" in detail and "approvals" in detail


def test_legacy_task_entry_readable_as_thread(client, no_dispatch):
    r = client.post("/api/agent/tasks",
                    json={"trigger_source": "page", "instruction": "旧入口创建的任务"})
    assert r.status_code == 202
    task_id = r.json()["task_id"]
    detail = client.get(f"/api/agent/threads/{task_id}")
    assert detail.status_code == 200
    assert detail.json()["thread"]["turn_count"] == 1


def test_create_turn_inherits_context(client, no_dispatch):
    task_id, run1 = _create()
    art = store.create_artifact(run1, "anomaly_report",
                                {"summary": "3 个异常订单"}, [])
    _complete_run(run1)
    r = client.post(f"/api/agent/threads/{task_id}/turns",
                    json={"trigger_source": "page", "instruction": "基于上一轮结果继续细化处置方案"})
    assert r.status_code == 202, r.text
    body = r.json()
    assert body["turn_index"] == 2
    run2 = store.get_run(body["run_id"])
    assert run2["parent_run_id"] == run1
    assert run2["thread_id"] == task_id
    ctx = run2["config_snapshot"]["context"]
    history = ctx["thread_history"]
    assert history[0]["run_id"] == run1
    assert history[0]["result_quality"] == "verified"
    assert art["artifact_id"] in ctx["inherited_artifact_ids"]
    # 计划上下文注入上一轮成果引用
    plan = agent_supervisor.build_plan(run2)
    assert plan.scope["inherited_artifact_ids"] == [art["artifact_id"]]
    assert plan.scope["thread_history"][0]["run_id"] == run1
    # 事件可追溯
    types = [e["type"] for e in agent_events.list_events(body["run_id"])]
    assert "thread.turn_created" in types
    detail = store.get_thread(task_id)
    assert detail["thread"]["turn_count"] == 2
    assert [t["turn_index"] for t in detail["turns"]] == [1, 2]
    assert any(a["artifact_id"] == art["artifact_id"]
               for a in detail["artifacts"])


def test_create_turn_rejected_while_previous_active(client, no_dispatch):
    task_id, _run1 = _create()
    r = client.post(f"/api/agent/threads/{task_id}/turns",
                    json={"trigger_source": "page", "instruction": "上一轮还没跑完就开新轮"})
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "invalid_transition"


# ---------------------------------------------------------------- Steer
def test_steer_received_idempotent_and_applied_at_boundary(client,
                                                           no_dispatch):
    task_id, run_id = _create()
    r = client.post(f"/api/agent/runs/{run_id}/steer",
                    json={"message": "优先处理影响发货的异常",
                          "idempotency_key": "steer-1"})
    assert r.status_code == 202, r.text
    steer_id = r.json()["steer_id"]
    assert r.json()["status"] == "received" and not r.json()["deduped"]
    # 幂等去重：同 key 不重复落库/发事件
    r2 = client.post(f"/api/agent/runs/{run_id}/steer",
                     json={"message": "优先处理影响发货的异常",
                           "idempotency_key": "steer-1"})
    assert r2.json()["deduped"] is True
    assert r2.json()["steer_id"] == steer_id
    received = [e for e in agent_events.list_events(run_id)
                if e["type"] == "steer.received"]
    assert len(received) == 1

    # 下一步边界注入：supervisor _Ctx.begin_step 应用并注入计划上下文
    store.transition(run_id, "planning")
    store.transition(run_id, "running")
    plan = Plan(goal="检查异常", steps=[{
        "step_id": "s1", "title": "扫描", "agent_role": "Analyst",
        "allowed_tools": [], "expected_output": "清单"}])
    run = store.get_run(run_id)
    ctx = agent_supervisor._Ctx(run, plan, {})
    ctx.begin_step("s1")
    applied_events = [e for e in agent_events.list_events(run_id)
                      if e["type"] == "steer.applied"]
    assert len(applied_events) == 1
    payload = applied_events[0]["payload"]
    assert payload["steer_id"] == steer_id
    assert payload["boundary"] == "step_start"
    assert payload["step_id"] == "s1"
    assert payload["latency_ms"] >= 0
    assert ctx.plan.scope["steer_messages"][0]["message"] == \
        "优先处理影响发货的异常"
    assert store.list_steers(run_id)[0]["status"] == "applied"
    _record_metric("steer_apply_latency_ms", "p95 ≤ 1000",
                   payload["latency_ms"], payload["latency_ms"] <= 1000,
                   unit="ms",
                   note="steer.received→steer.applied 事件时间差（进程内边界应用）")


def test_steer_terminal_run_rejected(client, no_dispatch):
    _task_id, run_id = _create()
    _complete_run(run_id)
    r = client.post(f"/api/agent/runs/{run_id}/steer",
                    json={"message": "终态还想转向"})
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "run_terminal"


def test_steer_waiting_input_dispatches_replan(client, no_dispatch):
    _task_id, run_id = _create()
    store.transition(run_id, "planning")
    store.transition(run_id, "waiting_input")
    r = client.post(f"/api/agent/runs/{run_id}/steer",
                    json={"message": "补充：只看华东仓"})
    assert r.status_code == 202
    assert store.get_run(run_id)["run_status"] == "planning"
    assert no_dispatch  # 已派发续跑（重规划点应用 steer）


# ---------------------------------------------------------------- 取消令牌树
def test_cancel_token_tree_propagation():
    root = agent_cancel.CancelToken("root")
    step = root.child("step:s1")
    tool = step.child("tool:t1")
    seen = []
    tool.on_cancel(lambda reason: seen.append(reason))
    assert not tool.is_cancelled()
    assert root.cancel("user_cancel") is True
    assert root.cancel("again") is False
    assert step.is_cancelled() and tool.is_cancelled()
    assert seen == ["user_cancel"]
    with pytest.raises(agent_cancel.CancelledError):
        tool.raise_if_cancelled()
    late_child = root.child("late")
    assert late_child.is_cancelled()


def _register_slow_tool(name, started, release, side_effect="read",
                        counter=None):
    from app import tools_robust
    def _fn(**kwargs):
        started.set()
        release.wait(timeout=10)
        if counter is not None:
            counter.append(1)
        return {"value": "late-result"}
    tools_robust.register_tool(tools_robust.ToolSpec(
        name=name, fn=_fn, description="测试慢工具", timeout_s=15.0,
        max_retries=0, category="perception",
        permission_scope=("Analyst", "Supervisor"),
        side_effect=side_effect, risk_level="low",
        idempotent=(side_effect == "commit"),
        idempotency_policy="atomic" if side_effect == "commit" else "none",
        result_provenance="tests.codex_workbench"))
    return name


def _run_with_slow_tool(client, tool_name):
    task_id, run_id = _create(instruction="慢工具取消测试")
    plan = {
        "goal": "慢工具取消测试", "success_criteria": ["完成"],
        "scope": {"loop": "generic"}, "constraints": {},
        "steps": [
            {"step_id": "gather", "title": "慢收集", "agent_role": "Analyst",
             "allowed_tools": [tool_name], "expected_output": "证据",
             "side_effect": "read"},
            {"step_id": "conclude", "title": "结论", "agent_role": "Critic",
             "depends_on": ["gather"], "expected_output": "报告"},
        ],
    }
    run = store.get_run(run_id)
    store.set_plan(run_id, plan, expected_version=run["version"])
    return task_id, run_id


def test_cancel_propagates_to_inflight_tool_late_result_discarded(client):
    started, release = threading.Event(), threading.Event()
    tool = _register_slow_tool("test.slow_read", started, release)
    _task_id, run_id = _run_with_slow_tool(client, tool)
    worker = threading.Thread(
        target=agent_coordinator.run_execution, args=(run_id,), daemon=True)
    worker.start()
    assert started.wait(timeout=15), "慢工具未启动"
    agent_controls.cancel_run(run_id, {"username": "alice"},
                              reason="test_cancel")
    release.set()  # 工具迟到返回
    worker.join(timeout=20)
    assert not worker.is_alive()
    run = store.get_run(run_id)
    assert run["run_status"] == "cancelled", run
    events = agent_events.list_events(run_id)
    types = [e["type"] for e in events]
    assert "tool.cancelled" in types
    # 迟到结果不触发写动作：无 research_report 产物、无该工具证据
    assert store.list_artifacts(run_id) == []
    assert all(e["source"] != tool for e in store.list_evidence(run_id))
    assert agent_controls.guard_late_result(run_id) is False


def test_cancel_inflight_commit_tool_no_reexecute(client):
    started, release = threading.Event(), threading.Event()
    counter = []
    tool = _register_slow_tool("test.slow_commit", started, release,
                               side_effect="commit", counter=counter)
    _task_id, run_id = _run_with_slow_tool(client, tool)
    worker = threading.Thread(
        target=agent_coordinator.run_execution, args=(run_id,), daemon=True)
    worker.start()
    assert started.wait(timeout=15)
    agent_controls.cancel_run(run_id, {"username": "alice"})
    release.set()
    worker.join(timeout=20)
    assert not worker.is_alive()
    run = store.get_run(run_id)
    assert run["run_status"] == "cancelled"
    # 写动作只执行一次（在途那次），取消后不重发、不产生下游产物
    assert len(counter) == 1
    assert store.list_artifacts(run_id) == []
    types = [e["type"] for e in agent_events.list_events(run_id)]
    assert "tool.cancelled" in types


# ---------------------------------------------------------------- 流式输出
def _stream_client(chunks, delay=0.0):
    from app.agents.llm_client import LLMClient
    def _transport(messages, tools, max_tokens):
        for c in chunks:
            if delay:
                time.sleep(delay)
            yield c
    return LLMClient(stream_transport=_transport)


def test_streaming_deltas_ordered_and_ttft_measured(client):
    _task_id, run_id = _create()
    llm = _stream_client(["{\"goal\":", " \"x\",", " \"steps\": []}"],
                         delay=0.02)
    assert llm.supports_streaming() is True
    out = agent_supervisor.emit_llm_stream(
        run_id, llm, [{"role": "user", "content": "规划"}])
    assert out["content"] == '{"goal": "x", "steps": []}'
    assert out["streaming"] is True
    assert out["first_token_latency_ms"] is not None
    events = agent_events.list_events(run_id)
    deltas = [e for e in events if e["type"] == "message.delta"]
    assert [d["payload"]["text"] for d in deltas] == \
        ['{"goal":', ' "x",', ' "steps": []}']
    seqs = [d["seq"] for d in deltas]
    assert seqs == sorted(seqs) and len(set(seqs)) == len(seqs)
    # 重连补发：after_seq 只补发其后 delta
    replay = agent_events.list_events(run_id, after_seq=seqs[0])
    assert [e["seq"] for e in replay if e["type"] == "message.delta"] == \
        seqs[1:]
    started = next(e for e in events if e["type"] == "message.status"
                   and e["payload"].get("status") == "started")
    ttft_ms = int((datetime.fromisoformat(deltas[0]["occurred_at"])
                   - datetime.fromisoformat(started["occurred_at"]))
                  .total_seconds() * 1000)
    assert ttft_ms >= 0
    _record_metric("stream_first_token_latency_ms", "实测记录（mock 流）",
                   ttft_ms, True, unit="ms",
                   note="message.status(started)→首个 message.delta 事件时间差；"
                        f"client 侧 first_token_latency_ms="
                        f"{out['first_token_latency_ms']}")


def test_non_streaming_provider_no_fake_delta(client):
    from app.agents.llm_client import LLMClient
    def _transport(messages, tools, max_tokens):
        return {"choices": [{"message": {"content": "整段回复"},
                             "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 3, "completion_tokens": 4}}
    llm = LLMClient(transport=_transport)
    assert llm.supports_streaming() is False
    items = list(llm.chat_stream([{"role": "user", "content": "hi"}]))
    assert [i["type"] for i in items] == ["status", "final"]
    assert items[0]["status"] == "waiting"
    assert items[0]["streaming"] is False
    assert items[1]["content"] == "整段回复"
    assert not any(i["type"] == "delta" for i in items)


def test_stream_cancel_midway(client):
    from app.agents.llm_client import LLMCancelled
    token = agent_cancel.CancelToken("run:test")
    llm = _stream_client(["a", "b", "c"])
    gen = llm.chat_stream([{"role": "user", "content": "hi"}],
                          cancel_token=token)
    assert next(gen)["type"] == "status"
    assert next(gen)["text"] == "a"
    token.cancel("user_cancel")
    with pytest.raises(LLMCancelled):
        next(gen)


# ---------------------------------------------------------------- 会话授权
def test_grant_crud_and_validation(client, no_dispatch):
    task_id, _run_id = _create()
    r = client.post(f"/api/agent/threads/{task_id}/grants",
                    json={"tool_name": "orders.create_anomaly_ticket"})
    assert r.status_code == 201, r.text
    grant_id = r.json()["grant_id"]
    assert r.json()["status"] == "active"
    # read 工具本就自动放行 → 明确拒绝授权
    r = client.post(f"/api/agent/threads/{task_id}/grants",
                    json={"tool_name": "orders.anomaly_scan"})
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "grant_not_applicable"
    r = client.post(f"/api/agent/threads/{task_id}/grants",
                    json={"tool_name": "nope.missing"})
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "unknown_tool"
    lst = client.get(f"/api/agent/threads/{task_id}/grants").json()
    assert [g["grant_id"] for g in lst["items"]] == [grant_id]
    # 审计事件落线程事件流
    types = [e["type"] for e in agent_events.list_events(_run_id)]
    assert "session_grant.created" in types
    r = client.delete(
        f"/api/agent/threads/{task_id}/grants/orders.create_anomaly_ticket")
    assert r.status_code == 200
    assert r.json()["status"] == "revoked"
    assert client.get(f"/api/agent/threads/{task_id}/grants").json()[
        "items"] == []
    assert store.find_active_grant(
        task_id, "orders.create_anomaly_ticket") is None
    r = client.delete(
        f"/api/agent/threads/{task_id}/grants/orders.create_anomaly_ticket")
    assert r.status_code == 404
    types = [e["type"] for e in agent_events.list_events(_run_id)]
    assert "session_grant.revoked" in types


def test_grant_cross_thread_and_expiry(client, no_dispatch):
    task_a, _ = _create(instruction="线程A")
    task_b, _ = _create(instruction="线程B")
    client.post(f"/api/agent/threads/{task_a}/grants",
                json={"tool_name": "orders.create_anomaly_ticket"})
    assert store.find_active_grant(
        task_a, "orders.create_anomaly_ticket") is not None
    assert store.find_active_grant(
        task_b, "orders.create_anomaly_ticket") is None  # 跨线程不生效
    past = (datetime.now(timezone.utc) - timedelta(seconds=5)).isoformat()
    client.post(f"/api/agent/threads/{task_b}/grants",
                json={"tool_name": "orders.create_anomaly_ticket",
                      "expires_at": past})
    assert store.find_active_grant(
        task_b, "orders.create_anomaly_ticket") is None  # 过期恢复审批
    assert client.get(f"/api/agent/threads/{task_b}/grants").json()[
        "items"] == []


LOOP_A_INSTRUCTION = (
    "检查最近 7 天订单和库存异常，优先处理影响发货的问题，"
    "给我可执行方案；先不要给客户发消息，也不要下采购单")


def _seed_demo():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "seed_agent_demo", BACKEND / "scripts" / "seed_agent_demo.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.seed_demo_data(write_manifest=True)


def _loop_a_task(owner="alice"):
    _seed_demo()
    from app.agent_dto import TaskConstraints, TaskContext
    req = CreateTaskRequest(
        instruction=LOOP_A_INSTRUCTION,
        context=TaskContext(domain="orders", shop_id="demo-shop-001",
                            time_range={"kind": "last_days", "days": 7}),
        constraints=TaskConstraints(allow_external_send=False,
                                    allow_purchase=False),
        budget=BudgetSpec())
    return store.create_task_run(owner, req)


def test_grant_auto_approves_commit_gate(client):
    task_id, run_id = _loop_a_task()
    grant, _ = store.create_grant(task_id, "orders.create_anomaly_ticket",
                                  "alice")
    agent_coordinator.run_execution(run_id)
    run = store.get_run(run_id)
    assert run["run_status"] == "completed", run["run_status"]
    events = agent_events.list_events(run_id)
    used = [e for e in events if e["type"] == "session_grant.used"]
    assert len(used) == 1
    assert used[0]["payload"]["grant_id"] == grant["grant_id"]
    approvals = store.list_approvals(run_id)
    assert approvals and approvals[0]["status"] == "approved"
    assert store.get_grant(grant["grant_id"])["use_count"] == 1


def test_without_grant_commit_gate_waits_approval(client):
    _task_id, run_id = _loop_a_task()
    agent_coordinator.run_execution(run_id)
    run = store.get_run(run_id)
    assert run["run_status"] == "waiting_approval", run["run_status"]
    approvals = store.list_approvals(run_id)
    assert approvals and approvals[0]["status"] == "pending"


def test_revoked_grant_restores_approval_gate(client):
    task_id, run_id = _loop_a_task()
    store.create_grant(task_id, "orders.create_anomaly_ticket", "alice")
    store.revoke_grant(task_id, "orders.create_anomaly_ticket")
    agent_coordinator.run_execution(run_id)
    run = store.get_run(run_id)
    assert run["run_status"] == "waiting_approval", run["run_status"]


# ---------------------------------------------------------------- 前端集成修复
def test_approval_payload_carries_registered_tool_name(client, no_dispatch):
    """approval.tool_name 为注册工具名，grants 可按名创建（前端授权入口）。"""
    task_id, run_id = _create()
    art = store.create_artifact(run_id, "anomaly_report", {"x": 1}, [])
    approval = store.create_approval(
        run_id, "commit_tickets", art["artifact_id"],
        {"action": "create_anomaly_tickets",
         "targets": [{"order_id": 1}]}, "medium", "1", "v1")
    assert approval["tool_name"] == "orders.create_anomaly_ticket"
    assert approval["action"]["action"] == "create_anomaly_tickets"  # 旧字段不动
    snap = client.get(f"/api/agent/runs/{run_id}").json()
    assert snap["approvals"][0]["tool_name"] == \
        "orders.create_anomaly_ticket"
    # approval.required 事件载荷同口径
    events = agent_events.list_events(run_id)
    req_ev = next(e for e in events if e["type"] == "approval.required")
    assert req_ev["payload"]["approval"]["tool_name"] == \
        "orders.create_anomaly_ticket"
    # 按 approval.tool_name 创建授权成功（此前动词名被 422 unknown_tool）
    r = client.post(f"/api/agent/threads/{task_id}/grants",
                    json={"tool_name": approval["tool_name"]})
    assert r.status_code == 201, r.text


def test_approval_tool_name_for_listing_delivery_grantable(client,
                                                           no_dispatch):
    task_id, run_id = _create()
    art = store.create_artifact(run_id, "listing_draft", {"t": "x"}, [])
    approval = store.create_approval(
        run_id, "deliver", art["artifact_id"],
        {"action": "deliver_listing_draft"}, "low", "", "")
    assert approval["tool_name"] == "listing.deliver_draft"
    r = client.post(f"/api/agent/threads/{task_id}/grants",
                    json={"tool_name": approval["tool_name"]})
    assert r.status_code == 201, r.text
    assert store.find_active_grant(task_id, "listing.deliver_draft")


def test_thread_status_from_active_run_not_completed_child(client,
                                                           no_dispatch):
    """委派子运行 completed 不得掩盖父运行 waiting_approval。"""
    from app import agent_delegation
    task_id, run_id = _create()
    store.transition(run_id, "planning")
    store.transition(run_id, "running")
    # 真实委派子运行并完成（子运行 completed、创建时间晚于父运行）
    parent = store.get_run(run_id)
    res = agent_delegation.delegate(
        run_id, {"step_id": "scan_orders", "expected_output": "清单"},
        "Orders", subtask_input={"sub_goal": "扫描订单"},
        allowed_tools=["orders.anomaly_scan"])
    assert res["ok"], res
    child_id = res["child_run_id"]
    agent_delegation.complete_child(child_id, output={"summary": "done"})
    assert store.get_run(child_id)["run_status"] == "completed"
    store.transition(run_id, "waiting_approval")
    lst = client.get("/api/agent/threads").json()
    item = next(t for t in lst["items"] if t["thread_id"] == task_id)
    assert item["status"] == "waiting_approval", item
    assert item["last_run_id"] == run_id
    detail = client.get(f"/api/agent/threads/{task_id}").json()
    assert detail["thread"]["status"] == "waiting_approval"
    # 轮次列表只含轮次运行，不含委派子运行
    assert [t["run_id"] for t in detail["turns"]] == [run_id]
    assert detail["thread"]["turn_count"] == 1


# ---------------------------------------------------------------- 前端契约对齐
def test_thread_frontend_contract_fields(client, no_dispatch):
    """threadApi.ts 期望字段：active_run_id/run_ids/domain/turn_id 等。"""
    r = client.post("/api/agent/threads", json={
        "trigger_source": "page",
        "instruction": "检查最近7天发货异常", "title": "发货巡检",
        "idempotency_key": "fe-thread-1"})
    assert r.status_code == 202, r.text
    body = r.json()
    thread = body["thread"]
    assert thread["thread_id"] == body["thread_id"]
    assert thread["active_run_id"] == body["run_id"]
    assert thread["run_ids"] == [body["run_id"]]
    assert thread["turn_count"] == 1 and thread["title"] == "发货巡检"
    assert body["turn_id"].endswith(body["run_id"])
    lst = client.get("/api/agent/threads?limit=100").json()
    item = next(t for t in lst["items"]
                if t["thread_id"] == body["thread_id"])
    for field in ("thread_id", "title", "status", "updated_at",
                  "last_run_id", "turn_count", "active_run_id", "run_ids",
                  "domain", "created_at"):
        assert field in item, field
    assert item["status"] in ("queued", "planning", "running")
    # postTurn 前端发送 message/text 别名 + model_preference
    _complete_run(body["run_id"])
    r2 = client.post(f"/api/agent/threads/{body['thread_id']}/turns", json={
        "message": "继续细化处置方案", "text": "继续细化处置方案",
        "idempotency_key": "fe-turn-1", "model_preference": "qoder"})
    assert r2.status_code == 202, r2.text
    run2 = store.get_run(r2.json()["run_id"])
    assert run2["goal"] == "继续细化处置方案"
    assert run2["config_snapshot"]["model_preference"] == "qoder"
    detail = client.get(f"/api/agent/threads/{body['thread_id']}").json()
    turn2 = detail["turns"][-1]
    assert turn2["turn_id"] and turn2["text"] == "继续细化处置方案"
    assert turn2["role"] == "user" and turn2["run_id"] == run2["run_id"]


def test_threads_pagination_and_q(client, no_dispatch):
    ids = []
    for i in range(3):
        r = client.post("/api/agent/threads",
                        json={"trigger_source": "page", "instruction": f"巡检任务编号{i}发货"})
        ids.append(r.json()["thread_id"])
    page1 = client.get("/api/agent/threads?limit=2&offset=0").json()
    page2 = client.get("/api/agent/threads?limit=2&offset=2").json()
    p1 = {t["thread_id"] for t in page1["items"]}
    p2 = {t["thread_id"] for t in page2["items"]}
    assert len(page1["items"]) == 2 and not (p1 & p2)
    assert set(ids) <= (p1 | p2)
    q = client.get("/api/agent/threads?q=编号1").json()
    assert [t["thread_id"] for t in q["items"]] == [ids[1]]


def test_thread_permission_isolation(client, no_dispatch):
    task_id, run_id = _create()
    r = client.post("/api/auth/users", json={
        "username": "bob2", "password": "test-bob2-password",
        "role": "operator"})
    assert r.status_code in (200, 201), r.text
    client.post("/api/auth/logout")
    r = client.post("/api/auth/login", json={
        "username": "bob2", "password": "test-bob2-password"})
    assert r.status_code == 200, r.text
    lst = client.get("/api/agent/threads").json()
    assert all(t["thread_id"] != task_id for t in lst["items"])
    assert client.get(f"/api/agent/threads/{task_id}").status_code == 404
    assert client.post(f"/api/agent/threads/{task_id}/turns",
                       json={"trigger_source": "page", "instruction": "越权续跑"}).status_code == 404
    assert client.post(f"/api/agent/runs/{run_id}/steer",
                       json={"message": "越权转向"}).status_code == 404
    assert client.get(
        f"/api/agent/threads/{task_id}/grants").status_code == 404
    assert client.post(f"/api/agent/threads/{task_id}/grants",
                       json={"tool_name": "orders.create_anomaly_ticket"}
                       ).status_code == 404


def test_tool_event_contract_fields(client, no_dispatch):
    """tool.started/tool.completed 契约字段（参数摘要/耗时/证据摘要）。"""
    _task_id, run_id = _create()
    store.transition(run_id, "planning")
    store.transition(run_id, "running")
    plan = Plan(goal="巡检", steps=[{
        "step_id": "s1", "title": "库存", "agent_role": "Inventory",
        "allowed_tools": ["inventory.overview"], "expected_output": "清单"}])
    ctx = agent_supervisor._Ctx(store.get_run(run_id), plan, {})
    ctx.begin_step("s1")
    res = ctx.call_tool("s1", "inventory.overview", {}, agent="Inventory")
    assert res.ok, res.error
    events = agent_events.list_events(run_id)
    started = next(e for e in events if e["type"] == "tool.started")
    for field in ("tool", "tool_call_id", "args_summary", "args_keys"):
        assert field in started["payload"], field
    completed = next(e for e in events if e["type"] == "tool.completed")
    for field in ("tool", "tool_call_id", "status", "duration_ms",
                  "evidence_summary", "summary"):
        assert field in completed["payload"], field
    assert isinstance(completed["payload"]["duration_ms"], int)
    assert "count" in completed["payload"]["evidence_summary"]


def test_browser_tools_registered_and_selectable(client):
    """浏览器工具已注册进网关且 Supervisor 计划校验可选（对接点）。"""
    from app import tools_robust
    specs = {s["name"]: s for s in tools_robust.list_specs()}
    for name in ("browser.open_page", "browser.snapshot", "browser.preview",
                 "browser.plan", "browser.click", "browser.fill"):
        assert name in specs, name
    assert specs["browser.click"]["side_effect"] == "commit"
    assert specs["browser.click"]["approval_required"] is True
    assert specs["browser.open_page"]["side_effect"] == "read"
    plan = Plan(goal="查看竞品页", steps=[{
        "step_id": "s1", "title": "打开页面", "agent_role": "Analyst",
        "allowed_tools": ["browser.open_page", "browser.snapshot"],
        "expected_output": "页面证据"}])
    errors = agent_supervisor.validate_plan(plan, {})
    assert errors == [], errors
    # Crawl4AI 源已注册进数据源注册表（needs_config 诚实状态）
    from app.sources.registry import SOURCES
    ids = {s["id"] for s in SOURCES}
    assert "crawl4ai-web" in ids


def _p95(values):
    import math
    s = sorted(values)
    return s[max(0, math.ceil(0.95 * len(s)) - 1)] if s else float("nan")


def test_perf_budgets_probe(client, no_dispatch):
    """性能预算探针：受理/线程列表/核心读/事件可见 p95 实测入指标。"""
    accepts, lists, reads, visibles = [], [], [], []
    run_ids = []
    for i in range(12):
        t0 = time.perf_counter()
        r = client.post("/api/agent/threads",
                        json={"trigger_source": "page", "instruction": f"性能探针巡检{i}"})
        accepts.append((time.perf_counter() - t0) * 1000)
        assert r.status_code == 202
        run_ids.append(r.json()["run_id"])
    for _ in range(12):
        t0 = time.perf_counter()
        r = client.get("/api/agent/threads?limit=50")
        lists.append((time.perf_counter() - t0) * 1000)
        assert r.status_code == 200
    for rid in run_ids:
        t0 = time.perf_counter()
        r = client.get(f"/api/agent/runs/{rid}")
        reads.append((time.perf_counter() - t0) * 1000)
        assert r.status_code == 200
    rid = run_ids[0]
    for i in range(8):
        prev = store.get_run(rid)["last_event_seq"]
        t0 = time.perf_counter()
        agent_events.emit(rid, "run.degraded", {"probe": i})
        r = client.get(f"/api/agent/runs/{rid}/events",
                       params={"after_seq": prev, "once": 1})
        visibles.append((time.perf_counter() - t0) * 1000)
        assert r.status_code == 200 and "run.degraded" in r.text
    for name, vals, budget in (
            ("task_accept_p95_ms", accepts, 1000),
            ("threads_list_p95_ms", lists, 1000),
            ("core_read_p95_ms", reads, 200),
            ("event_visible_p95_ms", visibles, 1000)):
        p95 = _p95(vals)
        _record_metric(name, f"p95 ≤ {budget}", round(p95, 1),
                       p95 <= budget, unit="ms",
                       note=f"TestClient 本地探针 n={len(vals)}，"
                            f"min={min(vals):.1f} max={max(vals):.1f}")
        assert p95 <= budget * 3, f"{name} p95={p95:.0f}ms 超硬上限"


def test_thread_status_waiting_input_priority(client, no_dispatch):
    task_id, run_id = _create()
    _complete_run(run_id)
    detail = store.get_thread(task_id)
    assert detail["thread"]["status"] == "completed"
    # 新轮次进入 waiting_input 后线程状态随活跃运行更新
    _tid, run2, _turn = store.create_turn(
        "alice", task_id, {"trigger_source": "page", "instruction": "继续细化"})
    store.transition(run2, "planning")
    store.transition(run2, "waiting_input")
    detail = store.get_thread(task_id)
    assert detail["thread"]["status"] == "waiting_input"
    assert detail["thread"]["last_run_id"] == run2
