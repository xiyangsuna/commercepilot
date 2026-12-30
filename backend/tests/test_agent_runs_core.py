"""Agent-first 统一运行底座核心回归（P0）。

覆盖：创建幂等、状态机非法迁移拒绝、版本冲突 409、事件 seq 串行
唯一（含并行 emit）、Outbox 去重派发、租约 fencing 拦截旧 token、
SSE after_seq 补发、审批版本失配 409/资源变化 412、所有者越权拒绝、
预算预留超限拒绝、暂停/恢复/取消/重试、工具幂等原子占位、脱敏。
"""
import sys
import threading
import types
from concurrent.futures import ThreadPoolExecutor

import pytest

from app import agent_coordinator, agent_events, agent_run_store as store
from app.agent_dto import (
    BudgetSpec, CommandRequest, CreateTaskRequest, RunCommand,
)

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
    ],
}


@pytest.fixture()
def no_dispatch(monkeypatch):
    """派发只登记不真正执行 supervisor（执行计数可观测）。"""
    calls = []

    def fake_run_execution(run_id, attempt_id="", fencing_token=None):
        calls.append((run_id, attempt_id))

    monkeypatch.setattr(agent_coordinator, "run_execution", fake_run_execution)
    return calls


@pytest.fixture()
def fake_supervisor(monkeypatch):
    """注入假 supervisor：planning→running→completed，并带 validate_plan。"""
    mod = types.ModuleType("app.agent_supervisor")

    def execute_run(run_id):
        run = store.get_run(run_id)
        if run["run_status"] == "planning":
            store.transition(run_id, "running")
        store.transition(run_id, "completed", result_quality="verified")

    def validate_plan(plan_dict, run=None):
        return []

    mod.execute_run = execute_run
    mod.validate_plan = validate_plan
    monkeypatch.setitem(sys.modules, "app.agent_supervisor", mod)
    # 同步包属性，避免 `from . import agent_supervisor` 命中先导入的真实模块
    # （CI xdist 分片顺序与本地不同，曾致真实 supervisor 执行进入 waiting_input）
    import app as _app_pkg
    monkeypatch.setattr(_app_pkg, "agent_supervisor", mod, raising=False)
    return mod


def _create(owner="alice", idem=None, budget=None):
    req = CreateTaskRequest(
        instruction="检查最近7天发货异常，生成处置方案",
        idempotency_key=idem,
        budget=budget or BudgetSpec())
    return store.create_task_run(owner, req)


# ---------------------------------------------------------------- 创建与幂等
def test_create_task_run_idempotent(client):
    t1, r1 = _create(idem="k-create-1")
    t2, r2 = _create(idem="k-create-1")
    assert (t1, r1) == (t2, r2)
    run = store.get_run(r1)
    assert run["run_status"] == "queued"
    assert run["task_id"] == t1
    assert run["version"] == 1
    task = store.get_task(t1)
    assert task["active_run_id"] == r1
    assert task["owner_id"] == "alice"
    # run.queued 事件已同事务落库
    events = agent_events.list_events(r1)
    assert [e["type"] for e in events] == ["run.queued"]
    assert events[0]["seq"] == 1


def test_create_via_api_returns_202_and_idempotent(client, no_dispatch):
    body = {"trigger_source": "page", "instruction": "检查最近7天发货异常", "idempotency_key": "api-k1"}
    r = client.post("/api/agent/tasks", json=body)
    assert r.status_code == 202, r.text
    data = r.json()
    assert data["status"] == "queued"
    assert data["next_action"] == "wait_for_plan"
    r2 = client.post("/api/agent/tasks", json=body)
    assert r2.status_code == 202
    assert r2.json()["run_id"] == data["run_id"]
    assert r2.json()["task_id"] == data["task_id"]


# ---------------------------------------------------------------- 状态机与版本
def test_invalid_transition_rejected(client):
    _t, run_id = _create()
    with pytest.raises(store.InvalidTransition):
        store.transition(run_id, "completed")
    with pytest.raises(store.InvalidTransition):
        store.transition(run_id, "paused")
    run = store.get_run(run_id)
    assert run["run_status"] == "queued"
    assert run["version"] == 1


def test_version_conflict_409(client, no_dispatch, fake_supervisor):
    r = client.post("/api/agent/tasks",
                    json={"trigger_source": "page", "instruction": "检查发货异常并生成方案"})
    run_id = r.json()["run_id"]
    store.transition(run_id, "planning")
    run = store.set_plan(run_id, dict(PLAN), expected_version=2)
    assert run["plan_version"] == 1
    # 过期 expected_version → 409
    resp = client.post(f"/api/agent/runs/{run_id}/plan/confirm",
                       json={"expected_version": 2})
    assert resp.status_code == 409, resp.text
    # 正确版本 → 确认成功进入 running
    resp = client.post(f"/api/agent/runs/{run_id}/plan/confirm",
                       json={"expected_version": run["version"]})
    assert resp.status_code == 200, resp.text
    assert resp.json()["run_status"] == "running"
    assert "pause" in resp.json()["allowed_actions"]


def test_set_plan_version_conflict_store(client):
    _t, run_id = _create()
    with pytest.raises(store.VersionConflict):
        store.set_plan(run_id, dict(PLAN), expected_version=99)


# ---------------------------------------------------------------- 事件 seq
def test_event_seq_serial_unique_parallel(client):
    _t, run_id = _create()

    def emit_one(i):
        return agent_events.emit(run_id, "tool.completed",
                                 {"i": i, "tool": "demo"})

    with ThreadPoolExecutor(max_workers=8) as ex:
        events = list(ex.map(emit_one, range(24)))
    seqs = sorted(e["seq"] for e in events)
    assert seqs == list(range(2, 26))
    stored = agent_events.list_events(run_id, after_seq=0, limit=100)
    assert [e["seq"] for e in stored] == list(range(1, 26))
    assert len({e["event_id"] for e in stored}) == 25
    assert store.get_run(run_id)["last_event_seq"] == 25


def test_event_redaction(client):
    _t, run_id = _create()
    ev = agent_events.emit(run_id, "tool.completed", {
        "api_key": "sk-secret-value",
        "nested": {"Authorization": "Bearer abc", "ok": "visible"},
        "long": "x" * 3000,
        "items": [{"password": "p", "v": 1}],
    })
    payload = ev["payload"]
    assert "api_key" not in payload
    assert "Authorization" not in payload["nested"]
    assert payload["nested"]["ok"] == "visible"
    assert len(payload["long"]) == 2000
    assert "password" not in payload["items"][0]
    stored = agent_events.list_events(run_id, after_seq=1)
    assert "sk-secret-value" not in str(stored)


# ---------------------------------------------------------------- Outbox 去重
def test_outbox_dispatch_dedup(client, no_dispatch):
    _t, run_id = _create()
    assert agent_coordinator.dispatch_pending() == 1
    assert agent_coordinator.dispatch_pending() == 0
    # 执行线程异步：等待唯一一次执行登记
    for _ in range(100):
        if no_dispatch:
            break
        threading.Event().wait(0.02)
    assert len(no_dispatch) == 1
    assert no_dispatch[0][0] == run_id


def test_run_execution_with_fake_supervisor(client, fake_supervisor):
    _t, run_id = _create()
    agent_coordinator.run_execution(run_id)
    run = store.get_run(run_id)
    assert run["run_status"] == "completed"
    assert run["result_quality"] == "verified"
    types_seen = [e["type"] for e in agent_events.list_events(run_id)]
    assert "run.started" in types_seen
    assert "run.completed" in types_seen


# ---------------------------------------------------------------- 租约 fencing
def test_lease_fencing_blocks_stale_token(client):
    _t, run_id = _create()
    token1 = store.acquire_lease(run_id, "worker-a")
    assert token1 == 1
    # 租约有效期内他人拿不到
    assert store.acquire_lease(run_id, "worker-b") is None
    # 强制过期后他人接管，token 递增
    from app import db
    c = db.conn()
    c.execute("UPDATE runs SET lease_expires_at='2000-01-01T00:00:00+00:00'"
              " WHERE run_id=?", (run_id,))
    c.commit(); c.close()
    token2 = store.acquire_lease(run_id, "worker-b")
    assert token2 == 2
    # 旧 token 心跳与状态提交均被拦截
    assert store.heartbeat(run_id, token1) is False
    assert store.heartbeat(run_id, token2) is True
    with pytest.raises(store.FencingError):
        store.transition(run_id, "planning", fencing_token=token1)
    run = store.transition(run_id, "planning", fencing_token=token2)
    assert run["run_status"] == "planning"


# ---------------------------------------------------------------- SSE 补发
def test_sse_after_seq_replay(client, no_dispatch):
    r = client.post("/api/agent/tasks",
                    json={"trigger_source": "page", "instruction": "检查发货异常生成方案"})
    run_id = r.json()["run_id"]
    agent_events.emit(run_id, "plan.created", {"plan_version": 1})
    agent_events.emit(run_id, "tool.completed", {"tool": "orders.query"})
    resp = client.get(f"/api/agent/runs/{run_id}/events",
                      params={"after_seq": 1, "once": 1})
    assert resp.status_code == 200, resp.text
    body = resp.text
    assert "id: 2" in body and "id: 3" in body
    assert "id: 1\n" not in body
    # 无名帧（丝滑度 S1）：无 event: 行，type 在 JSON 载荷内
    assert "event:" not in body
    assert '"type": "plan.created"' in body
    # Last-Event-ID 头等效
    resp2 = client.get(f"/api/agent/runs/{run_id}/events",
                       params={"once": 1}, headers={"Last-Event-ID": "2"})
    assert "id: 3" in resp2.text
    assert "id: 2\n" not in resp2.text


# ---------------------------------------------------------------- 审批
def _run_with_approval(client, no_dispatch):
    r = client.post("/api/agent/tasks",
                    json={"trigger_source": "page", "instruction": "生成客服回复草稿待审批"})
    run_id = r.json()["run_id"]
    store.transition(run_id, "planning")
    store.transition(run_id, "running")
    art = store.create_artifact(run_id, "support_draft", {"text": "您好，已为您处理"})
    approval = store.create_approval(
        run_id, "step_reply", art["artifact_id"],
        {"action": "write_station_draft", "old_value": None,
         "new_value": "您好，已为您处理"})
    store.transition(run_id, "waiting_approval")
    return run_id, art, approval


def test_approval_version_mismatch_409(client, no_dispatch):
    run_id, art, approval = _run_with_approval(client, no_dispatch)
    resp = client.post(
        f"/api/agent/approvals/{approval['approval_id']}/decision",
        json={"decision": "approve", "expected_artifact_version": 99})
    assert resp.status_code == 409, resp.text
    resp = client.post(
        f"/api/agent/approvals/{approval['approval_id']}/decision",
        json={"decision": "approve", "expected_artifact_hash": "deadbeef"})
    assert resp.status_code == 409, resp.text
    # 审批仍 pending、运行仍等待
    assert store.get_approval(approval["approval_id"])["status"] == "pending"
    assert store.get_run(run_id)["run_status"] == "waiting_approval"


def test_approval_resource_changed_412_and_edit_flow(client, no_dispatch):
    run_id, art, approval = _run_with_approval(client, no_dispatch)
    # 审批发出后产物被修订 → artifact 漂移 409「内容已变化，需要重新确认」
    store.revise_artifact(art["artifact_id"], {"text": "您好，改版回复"})
    resp = client.post(
        f"/api/agent/approvals/{approval['approval_id']}/decision",
        json={"decision": "approve"})
    assert resp.status_code == 409, resp.text
    assert "内容已变化" in resp.json()["error"]["message"]
    # edit 决策：新版本 + 原批准失效 + 新审批
    resp = client.post(
        f"/api/agent/approvals/{approval['approval_id']}/decision",
        json={"decision": "edit",
              "edited_content": {"text": "您好，最终版回复"}})
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["artifact"]["version"] == 3
    assert store.get_approval(approval["approval_id"])["status"] == "expired"
    new_approval = data["approval"]
    assert new_approval["status"] == "pending"
    assert new_approval["artifact_version"] == 3
    # 批准新版本 → 运行回 running、approval_status=approved
    resp = client.post(
        f"/api/agent/approvals/{new_approval['approval_id']}/decision",
        json={"decision": "approve",
              "expected_artifact_version": 3,
              "expected_artifact_hash": data["artifact"]["content_hash"]})
    assert resp.status_code == 200, resp.text
    # 审批引擎已执行站内写：回执 + execution_status=succeeded
    assert resp.json()["execution_status"] == "succeeded"
    assert resp.json()["executed"] is True
    assert resp.json()["receipts"]
    run = store.get_run(run_id)
    assert run["run_status"] == "running"
    assert run["approval_status"] == "approved"
    assert run["execution_status"] == "succeeded"
    assert store.get_artifact(art["artifact_id"])["approval_status"] == "approved"
    types_seen = [e["type"] for e in agent_events.list_events(run_id, limit=100)]
    assert "action.receipt" in types_seen


def test_approval_reject_returns_to_planning(client, no_dispatch):
    run_id, _art, approval = _run_with_approval(client, no_dispatch)
    resp = client.post(
        f"/api/agent/approvals/{approval['approval_id']}/decision",
        json={"decision": "reject", "reason": "语气需调整"})
    assert resp.status_code == 200, resp.text
    run = store.get_run(run_id)
    assert run["run_status"] == "planning"
    assert run["approval_status"] == "rejected"


# ---------------------------------------------------------------- 所有者授权
def test_owner_forbidden(client, no_dispatch):
    r = client.post("/api/agent/tasks",
                    json={"trigger_source": "page", "instruction": "管理员的巡检任务"})
    run_id = r.json()["run_id"]
    # 建 operator 并切换登录
    resp = client.post("/api/auth/users", json={
        "username": "op-other", "password": "test-op-password",
        "role": "operator"})
    assert resp.status_code == 200, resp.text
    client.post("/api/auth/logout")
    resp = client.post("/api/auth/login", json={
        "username": "op-other", "password": "test-op-password"})
    assert resp.status_code == 200, resp.text
    assert client.get(f"/api/agent/runs/{run_id}").status_code == 404
    assert client.get(f"/api/agent/runs/{run_id}/events",
                      params={"once": 1}).status_code == 404
    assert client.post(f"/api/agent/runs/{run_id}/commands",
                       json={"command": "cancel"}).status_code == 404
    # 列表不含他人运行
    items = client.get("/api/agent/runs").json()["items"]
    assert all(i["run_id"] != run_id for i in items)


def test_assert_run_owner_store_level(client):
    _t, run_id = _create(owner="alice")
    run = store.get_run(run_id)
    assert store.assert_run_owner(run, {"username": "alice", "role": "operator"})
    assert store.assert_run_owner(run, {"username": "root", "role": "admin"})
    with pytest.raises(PermissionError):
        store.assert_run_owner(run, {"username": "bob", "role": "operator"})


# ---------------------------------------------------------------- 预算
def test_budget_reserve_over_limit_rejected(client):
    _t, run_id = _create(budget=BudgetSpec(max_credits=1.0, max_steps=5,
                                           max_tool_calls=10))
    assert store.reserve_budget(run_id, credits=0.6, steps=2) is True
    assert store.reserve_budget(run_id, credits=0.6) is False
    assert store.reserve_budget(run_id, steps=4) is False
    budget = store.get_budget(run_id)
    assert budget["remaining"]["credits"] == pytest.approx(0.4)
    store.settle_budget(run_id, credits_actual=0.5, usage={"steps": 2})
    budget = store.get_budget(run_id)
    assert budget["used"]["credits_used"] == pytest.approx(0.5)
    assert budget["used"]["steps_used"] == 2
    assert store.reserve_budget(run_id, credits=0.4) is True
    assert store.reserve_budget(run_id, credits=0.2) is False


# ---------------------------------------------------------------- 人工命令
def test_pause_resume_cancel_retry(client, no_dispatch):
    _t, run_id = _create()
    store.transition(run_id, "planning")
    store.transition(run_id, "running")
    out = agent_coordinator.handle_command(
        run_id, CommandRequest(command=RunCommand.pause), {"username": "alice"})
    assert out["run_status"] == "pausing"
    assert store.is_pause_requested(run_id) is True
    # 执行线到达安全边界落 paused
    store.transition(run_id, "paused")
    out = agent_coordinator.handle_command(
        run_id, CommandRequest(command=RunCommand.resume), {"username": "alice"})
    assert out["run_status"] == "running"
    assert store.is_pause_requested(run_id) is False
    out = agent_coordinator.handle_command(
        run_id, CommandRequest(command=RunCommand.cancel,
                               idempotency_key="cmd-cancel-1"),
        {"username": "alice"})
    assert out["run_status"] == "cancelled"
    assert store.is_cancel_requested(run_id) is True
    # 幂等键重复命令返回上次结果，不报错
    out2 = agent_coordinator.handle_command(
        run_id, CommandRequest(command=RunCommand.cancel,
                               idempotency_key="cmd-cancel-1"),
        {"username": "alice"})
    assert out2 == out
    # retry 终态 → 新子 Run 回 queued
    out3 = agent_coordinator.handle_command(
        run_id, CommandRequest(command=RunCommand.retry), {"username": "alice"})
    assert out3["run_status"] == "queued"
    assert out3["run_id"] != run_id
    assert out3["previous_run_id"] == run_id
    new_run = store.get_run(out3["run_id"])
    assert new_run["parent_run_id"] == run_id
    assert new_run["attempt_id"] == "attempt_2"
    assert store.get_task(_t)["active_run_id"] == out3["run_id"]


def test_command_invalid_state_409(client, no_dispatch):
    r = client.post("/api/agent/tasks", json={"trigger_source": "page", "instruction": "巡检任务一"})
    run_id = r.json()["run_id"]
    resp = client.post(f"/api/agent/runs/{run_id}/commands",
                       json={"command": "resume"})
    assert resp.status_code == 409, resp.text
    resp = client.post(f"/api/agent/runs/{run_id}/commands",
                       json={"command": "pause", "expected_version": 99})
    assert resp.status_code == 409, resp.text


def test_recover_interrupted_runs(client, no_dispatch):
    _t, run_id = _create()
    token = store.acquire_lease(run_id, "worker-dead")
    store.transition(run_id, "planning", fencing_token=token)
    store.transition(run_id, "running", fencing_token=token)
    from app import db
    c = db.conn()
    c.execute("UPDATE runs SET lease_expires_at='2000-01-01T00:00:00+00:00'"
              " WHERE run_id=?", (run_id,))
    c.commit(); c.close()
    report = agent_coordinator.recover_interrupted_runs()
    assert report["interrupted"] == 1
    assert report["requeued"] == 1
    run = store.get_run(run_id)
    assert run["run_status"] == "queued"
    assert run["attempt_id"] == "attempt_2"
    types_seen = [e["type"] for e in agent_events.list_events(run_id)]
    assert "run.interrupted" in types_seen


# ---------------------------------------------------------------- 工具幂等占位
def test_tool_execution_atomic_claim(client):
    _t, run_id = _create()
    row, created = store.claim_tool_execution(
        "tool-key-1", run_id, "step_1", "orders.query", "hash-a")
    assert created is True
    assert row["status"] == "running"
    row2, created2 = store.claim_tool_execution(
        "tool-key-1", run_id, "step_1", "orders.query", "hash-a")
    assert created2 is False
    assert row2["idem_key"] == "tool-key-1"
    done = store.finish_tool_execution("tool-key-1", "succeeded",
                                       result={"count": 3},
                                       external_ref="ext-1")
    assert done["status"] == "succeeded"
    assert done["result"] == {"count": 3}
    row3, created3 = store.claim_tool_execution(
        "tool-key-1", run_id, "step_1", "orders.query", "hash-a")
    assert created3 is False
    assert row3["status"] == "succeeded"


# ---------------------------------------------------------------- 消息/证据/快照
def test_message_flow_waiting_input(client, no_dispatch):
    r = client.post("/api/agent/tasks", json={"trigger_source": "page", "instruction": "选品研究任务"})
    task_id, run_id = r.json()["task_id"], r.json()["run_id"]
    store.transition(run_id, "planning")
    store.transition(run_id, "waiting_input")
    resp = client.post(f"/api/taskcenter/tasks/{task_id}/messages",
                       json={"text": "补充：预算上限 5000 元"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["run_status"] == "planning"
    detail = client.get(f"/api/agent/tasks/{task_id}").json()
    assert detail["messages"][0]["text"] == "补充：预算上限 5000 元"
    assert detail["active_run"]["run_id"] == run_id
    types_seen = [e["type"] for e in agent_events.list_events(run_id)]
    assert "input.received" in types_seen


def test_evidence_and_workspace(client, no_dispatch):
    r = client.post("/api/agent/tasks", json={"trigger_source": "page", "instruction": "库存巡检任务"})
    run_id = r.json()["run_id"]
    eid = store.add_evidence(run_id, {
        "source": "orders_db", "domain": "orders", "resource_ref": "order_101",
        "summary": "订单 101 发货超时", "payload": {"delay_h": 30}})
    assert eid.startswith("ev_")
    resp = client.get(f"/api/agent/runs/{run_id}/evidence")
    assert resp.status_code == 200
    assert resp.json()["total"] == 1
    assert resp.json()["items"][0]["resource_ref"] == "order_101"
    snap = client.get(f"/api/agent/runs/{run_id}").json()
    assert snap["evidence_summary"]["total"] == 1
    assert snap["last_event_seq"] >= 2
    assert "cancel" in snap["allowed_actions"]
    ws = client.get("/api/agent/workspace").json()
    assert ws["total_runs"] >= 1
    assert ws["recent_tasks"][0]["run_id"] == run_id
    assert "waiting_human" in ws and "delivered" in ws


def test_checkpoint_roundtrip(client):
    _t, run_id = _create()
    cid = store.save_checkpoint(run_id, "execution_state",
                                {"current_step_id": "step_orders",
                                 "completed_step_ids": []})
    assert cid.startswith("ckpt_")
    ckpt = store.load_checkpoint(run_id, "execution_state")
    assert ckpt["payload"]["current_step_id"] == "step_orders"
    assert store.load_checkpoint(run_id, "missing_kind") is None

# ---------------------------------------------------------------- 前端契约确认点
def test_snapshot_approvals_and_event_payload(client, no_dispatch):
    run_id, art, approval = _run_with_approval(client, no_dispatch)
    snap = client.get(f"/api/agent/runs/{run_id}").json()
    # 快照字段与前端 brief 契约一致
    for field in ("run_status", "result_quality", "approval_status",
                  "execution_status", "version", "plan", "budget",
                  "budget_used", "allowed_actions", "current_step",
                  "last_event_seq", "stop_reason", "artifacts",
                  "evidence_count", "config_snapshot", "approvals"):
        assert field in snap, field
    assert len(snap["approvals"]) == 1
    ap = snap["approvals"][0]
    for field in ("approval_id", "step_id", "artifact_id",
                  "artifact_version", "artifact_hash", "resource_ref",
                  "resource_version", "action", "risk_level", "status",
                  "expires_at"):
        assert field in ap, field
    assert "old_value" in ap["action"] and "new_value" in ap["action"]
    assert "diff" in ap["action"]
    assert "decide_approval" in snap["allowed_actions"]
    # approval.required 事件 payload 带完整 approval 对象
    events = agent_events.list_events(run_id, limit=100)
    req_events = [e for e in events if e["type"] == "approval.required"]
    assert req_events
    payload_ap = req_events[-1]["payload"]["approval"]
    assert payload_ap["approval_id"] == approval["approval_id"]
    assert payload_ap["artifact_hash"] == art["content_hash"]


def test_snapshot_carries_conclusion_and_receipt(client, no_dispatch):
    """快照自带结论/四段回执：历史运行不依赖事件回放窗口重建回执。"""
    _t, run_id = _create()
    receipt = {"conclusion": {"claims": [{"text": "宠物喂食器可做",
                                           "evidence_ids": ["ev1"],
                                           "level": "supported"}],
                               "gaps": [], "risks": []},
               "confidence": {"level": "high", "basis": ["两源一致"]},
               "gaps": [],
               "touchpoints": {"input": 1, "approval": 0, "auto_filled": 1}}
    agent_events.emit(run_id, "conclusion.emitted",
                      {"status": "concluded", "quality": "verified",
                       "confidence": {"level": "high", "basis": ["两源一致"]},
                       "claims": receipt["conclusion"]["claims"],
                       "missing": [], "evidence_ids": ["ev1"],
                       "receipt": receipt}, agent_role="Critic")
    agent_events.emit(run_id, "run.completed",
                      {"receipt": receipt, "result_quality": "verified"})
    snap = client.get(f"/api/agent/runs/{run_id}").json()
    assert snap["receipt"] == receipt
    assert snap["conclusion"]["status"] == "concluded"
    assert snap["conclusion"]["quality"] == "verified"
    assert snap["conclusion"]["claims"][0]["text"] == "宠物喂食器可做"
    # 无结论事件的运行：两字段为 null 而非缺失
    _t2, run2 = _create()
    snap2 = client.get(f"/api/agent/runs/{run2}").json()
    assert snap2["receipt"] is None and snap2["conclusion"] is None


def test_approval_action_diff_normalized(client):
    _t, run_id = _create()
    art = store.create_artifact(run_id, "draft", {"text": "新文案"})
    approval = store.create_approval(
        run_id, "step_1", art["artifact_id"],
        {"action": "update_listing", "old_value": "旧标题",
         "new_value": "新标题"})
    assert approval["action"]["diff"] == {"old_value": "旧标题",
                                          "new_value": "新标题"}


def test_sse_stream_reset_cursor_ahead(client, no_dispatch):
    r = client.post("/api/agent/tasks", json={"trigger_source": "page", "instruction": "巡检任务重置"})
    run_id = r.json()["run_id"]
    resp = client.get(f"/api/agent/runs/{run_id}/events",
                      params={"after_seq": 999, "once": 1})
    assert resp.status_code == 200
    # 无名帧（丝滑度 S1）：stream.reset 同样只发 id+data
    assert "event:" not in resp.text
    assert '"type": "stream.reset"' in resp.text
    assert '"reason": "cursor_ahead"' in resp.text
    assert '"last_event_seq": 1' in resp.text


def test_plan_revised_diff_and_commit_gating(client):
    _t, run_id = _create()
    store.transition(run_id, "planning")
    plan_v1 = dict(PLAN)
    run = store.set_plan(run_id, plan_v1, expected_version=2)
    store.transition(run_id, "running")
    run = store.get_run(run_id)
    # 重规划：新增只读步骤 → 不门控，仍 running
    plan_v2 = dict(PLAN)
    plan_v2["steps"] = list(PLAN["steps"]) + [
        {"step_id": "step_inventory", "title": "查库存",
         "agent_role": "Reporter", "depends_on": ["step_orders"],
         "allowed_tools": [], "expected_output": "缺口",
         "required_evidence": [], "side_effect": "read",
         "approval_required": False, "resource_ids": [],
         "budget_allocation": {"credits": 0.5}}]
    run = store.set_plan(run_id, plan_v2, expected_version=run["version"])
    assert run["run_status"] == "running"
    ev = [e for e in agent_events.list_events(run_id, limit=100)
          if e["type"] == "plan.revised"][-1]
    assert ev["payload"]["added_steps"] == ["step_inventory"]
    assert ev["payload"]["skipped_steps"] == []
    assert ev["payload"]["budget_delta"] == 0.5
    assert ev["payload"]["requires_confirmation"] is False
    # 重规划新增 commit 步骤 → 门控回 planning 等待确认
    plan_v3 = dict(plan_v2)
    plan_v3["steps"] = list(plan_v2["steps"]) + [
        {"step_id": "step_write_draft", "title": "写工单草稿",
         "agent_role": "Support", "depends_on": ["step_inventory"],
         "allowed_tools": [], "expected_output": "草稿",
         "required_evidence": [], "side_effect": "commit",
         "approval_required": True, "resource_ids": []}]
    run = store.set_plan(run_id, plan_v3, expected_version=run["version"])
    assert run["run_status"] == "planning"
    ev = [e for e in agent_events.list_events(run_id, limit=100)
          if e["type"] == "plan.revised"][-1]
    assert ev["payload"]["added_steps"] == ["step_write_draft"]
    assert ev["payload"]["requires_confirmation"] is True
    assert ev["payload"]["gated_to_planning"] is True
    # 确认后回 running
    run = store.transition(run_id, "running", event_type="plan.confirmed")
    assert run["run_status"] == "running"


# ---------------------------------------------------------------- 事件发射收敛（底座唯一发射源）
def test_set_plan_event_payload_carries_supervisor_info(client):
    _t, run_id = _create()
    store.transition(run_id, "planning")
    run = store.set_plan(
        run_id, dict(PLAN), expected_version=2,
        event_payload={"validation_errors": ["step_orders 缺工具授权，已修复"],
                       "auto_confirmed": True,
                       "plan_version": 999})
    events = [e for e in agent_events.list_events(run_id, limit=100)
              if e["type"] == "plan.created"]
    assert len(events) == 1
    payload = events[0]["payload"]
    assert payload["validation_errors"] == ["step_orders 缺工具授权，已修复"]
    assert payload["auto_confirmed"] is True
    # 核心字段由底座覆盖调用方同名键
    assert payload["plan_version"] == 1
    assert run["plan_version"] == 1


def test_set_plan_auto_confirmed_forced_false_when_gated(client):
    _t, run_id = _create()
    store.transition(run_id, "planning")
    plan = dict(PLAN)
    plan["steps"] = list(PLAN["steps"]) + [
        {"step_id": "step_commit", "title": "写草稿", "agent_role": "Support",
         "depends_on": [], "allowed_tools": [], "expected_output": "草稿",
         "required_evidence": [], "side_effect": "commit",
         "approval_required": True, "resource_ids": []}]
    store.set_plan(run_id, plan, expected_version=2,
                   event_payload={"auto_confirmed": True})
    ev = [e for e in agent_events.list_events(run_id, limit=100)
          if e["type"] == "plan.created"][-1]
    assert ev["payload"]["requires_confirmation"] is True
    assert ev["payload"]["auto_confirmed"] is False


def test_transition_event_payload_passthrough(client):
    _t, run_id = _create()
    store.transition(run_id, "planning")
    store.transition(run_id, "running", event_type="plan.confirmed",
                     event_payload={"auto_confirmed": True,
                                    "validation_errors": []})
    ev = [e for e in agent_events.list_events(run_id, limit=100)
          if e["type"] == "plan.confirmed"]
    assert len(ev) == 1
    assert ev[0]["payload"]["auto_confirmed"] is True
    assert ev[0]["payload"]["from_status"] == "planning"
    assert ev[0]["payload"]["to_status"] == "running"


def test_single_emission_per_state_change(client):
    """一次状态变化只产生一条同类型事件（底座唯一发射源）。"""
    _t, run_id = _create()
    store.transition(run_id, "planning")
    store.set_plan(run_id, dict(PLAN), expected_version=2)
    store.transition(run_id, "running", event_type="plan.confirmed")
    art = store.create_artifact(run_id, "report", {"text": "报告"},
                                event_payload={"summary": "巡检报告"})
    types_seen = [e["type"] for e in agent_events.list_events(run_id, limit=100)]
    assert types_seen.count("plan.created") == 1
    assert types_seen.count("plan.confirmed") == 1
    assert types_seen.count("artifact.created") == 1
    ev = [e for e in agent_events.list_events(run_id, limit=100)
          if e["type"] == "artifact.created"][0]
    assert ev["payload"]["summary"] == "巡检报告"
    assert ev["payload"]["artifact_id"] == art["artifact_id"]


def test_snapshot_approval_action_old_new_passthrough(client, no_dispatch):
    r = client.post("/api/agent/tasks",
                    json={"trigger_source": "page", "instruction": "更新商品标题待审批"})
    run_id = r.json()["run_id"]
    store.transition(run_id, "planning")
    store.transition(run_id, "running")
    art = store.create_artifact(run_id, "listing_draft", {"title": "新标题"})
    action = {"action": "update_listing_title", "resource": "product_9",
              "old_value": "旧标题 A", "new_value": "新标题 B",
              "impact": "仅标题"}
    approval = store.create_approval(run_id, "step_title",
                                     art["artifact_id"], action,
                                     resource_ref="product_9",
                                     resource_version="v7")
    snap = client.get(f"/api/agent/runs/{run_id}").json()
    ap = snap["approvals"][0]
    # old_value/new_value 与附加键原样透传，diff 由底座补齐
    assert ap["action"]["old_value"] == "旧标题 A"
    assert ap["action"]["new_value"] == "新标题 B"
    assert ap["action"]["impact"] == "仅标题"
    assert ap["action"]["resource"] == "product_9"
    assert ap["action"]["diff"] == {"old_value": "旧标题 A",
                                    "new_value": "新标题 B"}
    assert ap["resource_ref"] == "product_9"
    assert ap["resource_version"] == "v7"
    # approval.required 事件内的 approval 对象同样透传
    ev = [e for e in agent_events.list_events(run_id, limit=100)
          if e["type"] == "approval.required"][-1]
    assert ev["payload"]["approval"]["action"]["old_value"] == "旧标题 A"
    assert approval["approval_id"] == ap["approval_id"]


# ---------------------------------------------------------------- P1 控制面接线
def test_approval_resource_version_changed_412(client, no_dispatch):
    from app import agent_approvals
    run_id, art, approval = _run_with_approval(client, no_dispatch)
    store.update_approval(approval["approval_id"],
                          resource_ref="orders:101", resource_version="v1")
    agent_approvals.register_resource_version_resolver(
        "orders:", lambda ref: "v2")
    try:
        resp = client.post(
            f"/api/agent/approvals/{approval['approval_id']}/decision",
            json={"decision": "approve"})
        assert resp.status_code == 412, resp.text
    finally:
        agent_approvals.RESOURCE_VERSION_RESOLVERS.pop("orders:", None)


def test_approval_expired_410(client, no_dispatch):
    run_id, _art, approval = _run_with_approval(client, no_dispatch)
    store.update_approval(approval["approval_id"],
                          expires_at="2000-01-01T00:00:00+00:00")
    resp = client.post(
        f"/api/agent/approvals/{approval['approval_id']}/decision",
        json={"decision": "approve"})
    assert resp.status_code == 410, resp.text
    assert store.get_approval(approval["approval_id"])["status"] == "expired"


def test_approval_double_execution_prevented(client, no_dispatch):
    run_id, art, approval = _run_with_approval(client, no_dispatch)
    resp = client.post(
        f"/api/agent/approvals/{approval['approval_id']}/decision",
        json={"decision": "approve"})
    assert resp.status_code == 200, resp.text
    drafts = [a for a in store.list_artifacts(run_id)
              if a["kind"] == "station_draft"]
    assert len(drafts) == 1
    # 重复决策（新幂等键）→ 409，不重复执行站内写
    resp2 = client.post(
        f"/api/agent/approvals/{approval['approval_id']}/decision",
        json={"decision": "approve", "idempotency_key": "again-1"})
    assert resp2.status_code == 409, resp2.text
    drafts2 = [a for a in store.list_artifacts(run_id)
               if a["kind"] == "station_draft"]
    assert len(drafts2) == 1
    # commit 完成点已落：执行线续跑应跳过该 commit 步骤
    from app import agent_checkpoint
    assert "step_reply" in agent_checkpoint.completed_steps(run_id)


def test_pause_queued_bridges_to_paused(client, no_dispatch):
    r = client.post("/api/agent/tasks", json={"trigger_source": "page", "instruction": "排队中暂停任务"})
    run_id = r.json()["run_id"]
    resp = client.post(f"/api/agent/runs/{run_id}/commands",
                       json={"command": "pause"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["run_status"] == "paused"
    resp = client.post(f"/api/agent/runs/{run_id}/commands",
                       json={"command": "resume"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["run_status"] == "running"


def test_team_runs_tolerates_unified_agent_runs(client):
    """统一 Agent 运行写入 runs 后，旧团队运行列表/bootstrap 不得 KeyError。"""
    from app import db as _db
    from app.main import team_runs
    _db.save_run("legacy-1", "th-1", "旧运行", "done",
                 {"run_id": "legacy-1", "goal": "旧运行", "status": "done",
                  "created_at": "2026-12-15T00:00:00", "engine_mode": "rule"},
                 "2026-12-15T00:00:00")
    c = _db.conn()
    c.execute("INSERT INTO runs(run_id, goal, status, payload_json, created_at) "
              "VALUES(?,?,?,?,?)",
              ("agent-run-x", "统一运行", "running", "{}", "2026-12-15T01:00:00"))
    c.commit(); c.close()
    out = team_runs()
    ids = {i["run_id"] for i in out["items"]}
    assert "legacy-1" in ids and "agent-run-x" in ids
