"""Agent-first P1 控制面回归：暂停/取消/恢复/审批绑定/幂等硬化。

策略（二选一写清）：主集用本文件内内存 fake store/events/coordinator
（按任务固定签名实现，含真实状态机校验），不依赖底座文件完成度；
另有 test_real_store_* 集成子集在底座真实实现上跑同一套控制面
逻辑（仅协调器派发用替身，避免测试期真投 Arq）。
"""
import copy
from datetime import datetime, timedelta, timezone

import pytest

from app import agent_approvals, agent_checkpoint, agent_controls
from app.agent_dto import RunStatus, can_transition, content_hash_of


# ------------------------------------------------------------------ fakes
class VersionConflict(Exception):
    pass


class InvalidTransition(Exception):
    pass


class FencingError(Exception):
    pass


class NotFound(Exception):
    pass


def _now_iso():
    return datetime.now(timezone.utc).isoformat()


PLAN = {
    "goal": "巡检异常", "plan_version": 1,
    "steps": [
        {"step_id": "scan", "agent_role": "Reporter", "side_effect": "read"},
        {"step_id": "commit_tickets", "agent_role": "Support",
         "side_effect": "commit"},
        {"step_id": "draft", "agent_role": "Support", "side_effect": "draft"},
    ],
}


class FakeEvents:
    def __init__(self):
        self.rows = []
        self.seq = {}

    def emit(self, run_id, type, payload=None, *, step_id=None,
             agent_role=None, attempt_id=""):
        self.seq[run_id] = self.seq.get(run_id, 0) + 1
        row = {"run_id": run_id, "seq": self.seq[run_id], "type": type,
               "payload": payload or {}, "step_id": step_id,
               "agent_role": agent_role, "attempt_id": attempt_id,
               "event_id": f"evt_{run_id}_{self.seq[run_id]}"}
        self.rows.append(row)
        return row

    def list_events(self, run_id, after_seq=0, limit=200):
        return [r for r in self.rows
                if r["run_id"] == run_id and r["seq"] > after_seq][:limit]

    def types(self, run_id):
        return [r["type"] for r in self.rows if r["run_id"] == run_id]


class FakeStore:
    VersionConflict = VersionConflict
    InvalidTransition = InvalidTransition
    FencingError = FencingError
    NotFound = NotFound

    def __init__(self, events):
        self.events = events
        self.runs = {}
        self.checkpoints = []
        self.artifacts = {}
        self.approvals = {}
        self.tools = {}
        self.outbox = []
        self._n = 0

    def _id(self, prefix):
        self._n += 1
        return f"{prefix}_{self._n}"

    # runs
    def make_run(self, run_id="run_1", status="running", **kw):
        run = {"run_id": run_id, "task_id": "task_1", "owner_id": "alice",
               "attempt_id": "attempt_1", "run_status": status,
               "status": status, "result_quality": "not_applicable",
               "approval_status": "not_required",
               "execution_status": "not_requested", "stop_reason": None,
               "version": 1, "plan_version": 1, "plan": copy.deepcopy(PLAN),
               "budget": {}, "budget_used": {}, "fencing_token": 0,
               "lease_owner": None, "lease_expires_at": None,
               "cancel_requested": False, "pause_requested": False,
               "last_event_seq": 0}
        run.update(kw)
        self.runs[run_id] = run
        return run

    def get_run(self, run_id):
        run = self.runs.get(run_id)
        return copy.deepcopy(run) if run else None

    def transition(self, run_id, to_status, *, expected_version=None,
                   fencing_token=None, result_quality=None,
                   approval_status=None, execution_status=None,
                   stop_reason=None, event_type=None, event_payload=None):
        run = self.runs.get(run_id)
        if run is None:
            raise NotFound(run_id)
        if fencing_token is not None and int(fencing_token) != int(
                run["fencing_token"]):
            raise FencingError("fencing mismatch")
        if expected_version is not None and int(expected_version) != run["version"]:
            raise VersionConflict("version conflict")
        frm, to = RunStatus(run["run_status"]), RunStatus(to_status)
        if not can_transition(frm, to):
            raise InvalidTransition(f"{frm.value} -> {to.value}")
        run["run_status"] = run["status"] = to.value
        run["version"] += 1
        if result_quality is not None:
            run["result_quality"] = getattr(result_quality, "value", result_quality)
        if approval_status is not None:
            run["approval_status"] = getattr(approval_status, "value", approval_status)
        if execution_status is not None:
            run["execution_status"] = getattr(execution_status, "value", execution_status)
        if stop_reason is not None:
            run["stop_reason"] = stop_reason
        self.events.emit(run_id, event_type or f"run.{to.value}",
                         {"from_status": frm.value, "to_status": to.value,
                          **(event_payload or {})},
                         attempt_id=run["attempt_id"])
        return self.get_run(run_id)

    def update_run_meta(self, run_id, *, result_quality=None,
                        approval_status=None, execution_status=None,
                        stop_reason=None, event_type=None,
                        event_payload=None, fencing_token=None):
        run = self.runs[run_id]
        run["version"] += 1
        for k, v in (("result_quality", result_quality),
                     ("approval_status", approval_status),
                     ("execution_status", execution_status),
                     ("stop_reason", stop_reason)):
            if v is not None:
                run[k] = getattr(v, "value", v)
        if event_type:
            self.events.emit(run_id, event_type, event_payload or {})
        return self.get_run(run_id)

    def assert_run_owner(self, run, user):
        name = user.get("username") if isinstance(user, dict) else getattr(user, "username", "")
        if name != run.get("owner_id") and name != "admin":
            raise PermissionError("not owner")

    # flags / lease
    def is_pause_requested(self, run_id):
        return bool(self.runs.get(run_id, {}).get("pause_requested"))

    def is_cancel_requested(self, run_id):
        return bool(self.runs.get(run_id, {}).get("cancel_requested"))

    def set_pause_requested(self, run_id, value=True):
        self.runs[run_id]["pause_requested"] = bool(value)

    def set_cancel_requested(self, run_id, value=True):
        self.runs[run_id]["cancel_requested"] = bool(value)

    def acquire_lease(self, run_id, worker_id, ttl_s=120):
        run = self.runs[run_id]
        if run["lease_owner"] and run["lease_owner"] != worker_id and \
                run["lease_expires_at"] and run["lease_expires_at"] > _now_iso():
            return None
        run["fencing_token"] += 1
        run["lease_owner"] = worker_id
        run["lease_expires_at"] = (
            datetime.now(timezone.utc) + timedelta(seconds=ttl_s)).isoformat()
        return run["fencing_token"]

    def release_lease(self, run_id, fencing_token):
        run = self.runs.get(run_id)
        if run and int(run["fencing_token"]) == int(fencing_token or 0):
            run["lease_owner"] = None
            run["lease_expires_at"] = None

    # outbox / attempts
    def enqueue_outbox(self, run_id, attempt_id, kind="dispatch", payload=None):
        self.outbox.append({"run_id": run_id, "attempt_id": attempt_id,
                            "kind": kind, "payload": payload or {}})
        return self._id("outbox")

    def new_attempt(self, run_id):
        run = self.runs[run_id]
        n = int(str(run["attempt_id"]).split("_")[-1]) + 1
        run["attempt_id"] = f"attempt_{n}"
        run["cancel_requested"] = run["pause_requested"] = False
        run["version"] += 1
        self.enqueue_outbox(run_id, run["attempt_id"])
        return run["attempt_id"]

    def create_retry_run(self, old_run_id):
        old = self.runs[old_run_id]
        n = int(str(old["attempt_id"]).split("_")[-1]) + 1
        new_id = self._id("run")
        self.make_run(new_id, status="queued", task_id=old["task_id"],
                      owner_id=old["owner_id"], attempt_id=f"attempt_{n}",
                      plan_version=0, plan=None, parent_run_id=old_run_id)
        self.enqueue_outbox(new_id, f"attempt_{n}")
        return self.get_run(new_id)

    # checkpoints
    def save_checkpoint(self, run_id, kind, payload):
        cid = self._id("ckpt")
        self.checkpoints.append(
            {"id": cid, "run_id": run_id, "kind": kind,
             "payload": copy.deepcopy(payload), "created_at": _now_iso(),
             "_seq": self._n})
        return cid

    def load_checkpoint(self, run_id, kind=None):
        rows = [c for c in self.checkpoints if c["run_id"] == run_id
                and (kind is None or c["kind"] == kind)]
        if not rows:
            return None
        return copy.deepcopy(max(rows, key=lambda c: c["_seq"]))

    def list_checkpoints(self, run_id):
        rows = [c for c in self.checkpoints if c["run_id"] == run_id]
        rows.sort(key=lambda c: c["_seq"], reverse=True)
        return copy.deepcopy(rows)

    # artifacts
    def create_artifact(self, run_id, kind, content, evidence_ids=None,
                        business_ref=None):
        aid = self._id("artifact")
        art = {"artifact_id": aid, "id": aid, "run_id": run_id,
               "kind": kind, "content": content, "version": 1,
               "content_hash": content_hash_of(content),
               "evidence_ids": list(evidence_ids or []),
               "business_ref": business_ref,
               "approval_status": "not_required",
               "execution_status": "not_requested"}
        self.artifacts[aid] = art
        return copy.deepcopy(art)

    def get_artifact(self, artifact_id):
        art = self.artifacts.get(artifact_id)
        return copy.deepcopy(art) if art else None

    def revise_artifact(self, artifact_id, content):
        art = self.artifacts[artifact_id]
        art["content"] = content
        art["version"] += 1
        art["content_hash"] = content_hash_of(content)
        art["approval_status"] = "pending"
        return copy.deepcopy(art)

    def update_artifact_status(self, artifact_id, *, approval_status=None,
                               execution_status=None, status=None,
                               business_ref=None):
        art = self.artifacts[artifact_id]
        if approval_status is not None:
            art["approval_status"] = approval_status
        if execution_status is not None:
            art["execution_status"] = execution_status
        if business_ref is not None:
            art["business_ref"] = business_ref
        return copy.deepcopy(art)

    # approvals
    def create_approval(self, run_id, step_id, artifact_id, action,
                        risk_level="medium", resource_ref="",
                        resource_version=""):
        art = self.artifacts.get(artifact_id) if artifact_id else None
        aid = self._id("approval")
        appr = {"approval_id": aid, "id": aid, "run_id": run_id,
                "step_id": step_id, "artifact_id": artifact_id,
                "artifact_version": art["version"] if art else None,
                "artifact_hash": art["content_hash"] if art else "",
                "resource_ref": resource_ref or "",
                "resource_version": resource_version or "",
                "action": copy.deepcopy(action or {}),
                "risk_level": risk_level, "status": "pending",
                "decided_by": None, "decided_at": None,
                "expires_at": (datetime.now(timezone.utc)
                               + timedelta(hours=72)).isoformat(),
                "created_at": _now_iso()}
        self.approvals[aid] = appr
        if run_id in self.runs:
            self.runs[run_id]["approval_status"] = "pending"
        self.events.emit(run_id, "approval.required",
                         {"approval_id": aid}, step_id=step_id)
        return copy.deepcopy(appr)

    def get_approval(self, approval_id):
        appr = self.approvals.get(approval_id)
        return copy.deepcopy(appr) if appr else None

    def list_approvals(self, run_id):
        return [copy.deepcopy(a) for a in self.approvals.values()
                if a["run_id"] == run_id]

    def list_all_approvals(self):
        return [copy.deepcopy(a) for a in self.approvals.values()]

    def update_approval(self, approval_id, **fields):
        appr = self.approvals[approval_id]
        for k, v in fields.items():
            if k == "action":
                appr["action"] = v
            else:
                appr[k] = getattr(v, "value", v)
        return copy.deepcopy(appr)

    # tool executions
    def claim_tool_execution(self, idem_key, run_id, step_id, tool_name,
                             args_hash):
        if idem_key in self.tools:
            return copy.deepcopy(self.tools[idem_key]), False
        row = {"idem_key": idem_key, "run_id": run_id, "step_id": step_id,
               "tool_name": tool_name, "args_hash": args_hash,
               "status": "running", "result": None, "external_ref": None}
        self.tools[idem_key] = row
        return copy.deepcopy(row), True

    def finish_tool_execution(self, idem_key, status, result=None,
                              external_ref=None):
        row = self.tools[idem_key]
        row["status"] = status
        row["result"] = result
        row["external_ref"] = external_ref
        return copy.deepcopy(row)

    def get_tool_execution(self, idem_key):
        row = self.tools.get(idem_key)
        return copy.deepcopy(row) if row else None


class FakeCoordinator:
    def __init__(self):
        self.dispatched = []

    def _dispatch_run(self, run):
        self.dispatched.append(run["run_id"])

    def dispatch_pending(self):
        return 0


@pytest.fixture()
def env(monkeypatch):
    events = FakeEvents()
    store = FakeStore(events)
    coord = FakeCoordinator()
    for mod in (agent_checkpoint, agent_controls, agent_approvals):
        monkeypatch.setattr(mod, "store", store)
    monkeypatch.setattr(agent_controls, "events", events)
    monkeypatch.setattr(agent_approvals, "events", events)
    monkeypatch.setattr(agent_controls, "coordinator", coord)
    return store, events, coord


def _approval_env(env, *, status="waiting_approval", resource_version="rv1",
                  action=None, content="草稿v1", expires_hours=72):
    store, events, coord = env
    store.make_run("run_1", status=status)
    art = store.create_artifact("run_1", "support_draft", content)
    appr = store.create_approval(
        "run_1", "commit_tickets", art["artifact_id"],
        action or {"action": "create_support_ticket",
                   "text": "客户咨询发货"},
        resource_ref="order:101", resource_version=resource_version)
    if expires_hours != 72:
        store.update_approval(
            appr["approval_id"],
            expires_at=(datetime.now(timezone.utc)
                        + timedelta(hours=expires_hours)).isoformat())
        appr = store.get_approval(appr["approval_id"])
    return art, appr


# ------------------------------------------------------------------ 暂停/恢复
def test_pause_at_safe_boundary_then_resume(env):
    store, events, coord = env
    store.make_run("run_1", status="running")
    out = agent_controls.pause_run("run_1", "alice")
    assert out["run_status"] == "pausing"
    assert agent_controls.check_control("run_1") == "pause"
    assert agent_controls.apply_control_boundary("run_1") == "paused"
    assert store.get_run("run_1")["run_status"] == "paused"
    out = agent_controls.resume_run("run_1", "alice")
    assert out["run_status"] == "running"
    assert coord.dispatched == ["run_1"]
    assert agent_controls.check_control("run_1") == "continue"


def test_pause_queued_directly_paused(env):
    store, events, coord = env
    store.make_run("run_1", status="queued")
    out = agent_controls.pause_run("run_1", "alice")
    assert out["run_status"] == "paused"
    assert out["effective"] == "paused"


def test_resume_skips_completed_commit_steps(env):
    store, events, coord = env
    store.make_run("run_1", status="running")
    agent_checkpoint.save_run_checkpoint("run_1", "step_done", {
        "completed_step_ids": ["scan", "commit_tickets"]})
    agent_controls.pause_run("run_1", "alice")
    agent_controls.apply_control_boundary("run_1")
    out = agent_controls.resume_run("run_1", "alice")
    assert "commit_tickets" in out["skipped_steps"]
    assert out["restore_point"]["completed_step_ids"] == [
        "scan", "commit_tickets"]
    assert agent_checkpoint.should_skip_step(
        "run_1", {"step_id": "commit_tickets", "side_effect": "commit"})
    assert not agent_checkpoint.should_skip_step(
        "run_1", {"step_id": "scan", "side_effect": "read"})


def test_restore_point_mismatch_returns_none_but_commit_still_skipped(env):
    store, events, coord = env
    store.make_run("run_1", status="running")
    agent_checkpoint.save_run_checkpoint("run_1", "step_done", {
        "completed_step_ids": ["commit_tickets"], "plan_version": 99})
    assert agent_checkpoint.restore_point("run_1") is None
    diag = agent_checkpoint.restore_diagnostics("run_1")
    assert diag["usable"] is False and "plan_version" in diag["reason"]
    assert agent_checkpoint.should_skip_step(
        "run_1", {"step_id": "commit_tickets", "side_effect": "commit"})


# ------------------------------------------------------------------ 取消/守卫
def test_cancel_with_lease_waits_then_finalize_records_unknown(env):
    store, events, coord = env
    store.make_run("run_1", status="running")
    token = store.acquire_lease("run_1", "worker-1")
    key = agent_controls.idempotency_key_for(
        "run_1", "commit_tickets", "orders.create_anomaly_ticket",
        {"order_id": 1})
    store.claim_tool_execution(key, "run_1", "commit_tickets",
                               "orders.create_anomaly_ticket", "h")
    out = agent_controls.cancel_run("run_1", "alice", reason="不要了")
    assert out["run_status"] == "cancelling" and out["pending_finalize"]
    assert agent_controls.guard_late_result("run_1", token) is False
    assert agent_controls.check_control("run_1") == "cancel"
    fin = agent_controls.finalize_cancel(
        "run_1", in_flight=[{"idem_key": key, "step_id": "commit_tickets",
                             "tool_name": "orders.create_anomaly_ticket"}],
        fencing_token=token)
    assert fin["run_status"] == "cancelled"
    assert fin["unknown_writes"] and fin["unknown_writes"][0]["idem_key"] == key
    assert store.get_tool_execution(key)["status"] == "unknown"
    assert store.get_run("run_1")["execution_status"] == "unknown"
    assert "run.cancelled" in events.types("run_1")
    assert store.get_run("run_1")["lease_owner"] is None


def test_cancel_without_lease_directly_cancelled(env):
    store, events, coord = env
    store.make_run("run_1", status="planning")
    out = agent_controls.cancel_run("run_1", "alice")
    assert out["run_status"] == "cancelled"


def test_guard_late_result_fencing(env):
    store, events, coord = env
    store.make_run("run_1", status="running")
    token = store.acquire_lease("run_1", "worker-1")
    assert agent_controls.guard_late_result("run_1", token) is True
    assert agent_controls.guard_late_result("run_1", token + 99) is False
    assert agent_controls.guard_late_result("missing", token) is False


# ------------------------------------------------------------------ 重试
def test_retry_failed_new_attempt_carries_commit_skip(env):
    store, events, coord = env
    store.make_run("run_1", status="running")
    agent_checkpoint.save_run_checkpoint("run_1", "step_done", {
        "completed_step_ids": ["scan", "commit_tickets"]})
    store.transition("run_1", "failed")
    out = agent_controls.retry_run("run_1", "alice")
    assert out["previous_run_id"] == "run_1"
    assert out["run_status"] == "queued" and out["attempt_id"] == "attempt_2"
    assert out["skipped_steps"] == ["commit_tickets"]
    assert agent_checkpoint.should_skip_step(
        out["run_id"], {"step_id": "commit_tickets",
                        "side_effect": "commit"})
    assert coord.dispatched == [out["run_id"]]


def test_retry_interrupted_same_run(env):
    store, events, coord = env
    store.make_run("run_1", status="running")
    store.transition("run_1", "interrupted")
    out = agent_controls.retry_run("run_1", "alice")
    assert out["run_id"] == "run_1" and out["run_status"] == "queued"
    assert out["attempt_id"] == "attempt_2"


# ------------------------------------------------------------------ 幂等
def test_idempotency_key_stable_and_bound_to_artifact(env):
    k1 = agent_controls.idempotency_key_for("r", "s", "t", {"a": 1}, "h1")
    k2 = agent_controls.idempotency_key_for("r", "s", "t", {"a": 1}, "h1")
    k3 = agent_controls.idempotency_key_for("r", "s", "t", {"a": 1}, "h2")
    assert k1 == k2 and k1 != k3


def test_guarded_write_executes_once(env):
    store, events, coord = env
    store.make_run("run_1", status="running")
    calls = []
    key = agent_controls.idempotency_key_for("run_1", "s1", "tool", {"a": 1})

    def fn():
        calls.append(1)
        return {"ticket_id": "TKT-1"}

    r1 = agent_controls.guarded_write(key, fn, "run_1", "s1", "tool", "h")
    r2 = agent_controls.guarded_write(key, fn, "run_1", "s1", "tool", "h")
    assert calls == [1]
    assert r1["status"] == "succeeded" and r2["deduped"] is True
    assert r2["result"] == {"ticket_id": "TKT-1"}


def test_guarded_write_running_and_unknown_not_reexecuted(env):
    store, events, coord = env
    store.make_run("run_1", status="running")
    calls = []
    key = "run_1:s1:tool:abc"
    store.claim_tool_execution(key, "run_1", "s1", "tool", "h")
    out = agent_controls.guarded_write(
        key, lambda: calls.append(1), "run_1", "s1", "tool", "h")
    assert out["status"] == "running" and out["executed"] is False
    store.finish_tool_execution(key, "unknown")
    out = agent_controls.guarded_write(
        key, lambda: calls.append(1), "run_1", "s1", "tool", "h")
    assert out["status"] == "unknown" and calls == []


# ------------------------------------------------------------------ 审批校验
def test_validate_version_mismatch_409(env):
    store, events, coord = env
    art, appr = _approval_env(env)
    ok, status, msg = agent_approvals.validate_decision(appr, {
        "decision": "approve", "expected_artifact_version": 99})
    assert (ok, status) == (False, 409) and "需要重新确认" in msg
    store.revise_artifact(art["artifact_id"], "草稿v2")
    ok, status, msg = agent_approvals.validate_decision(
        appr, {"decision": "approve"})
    assert (ok, status) == (False, 409)


def test_validate_resource_version_412(env):
    store, events, coord = env
    art, appr = _approval_env(env, resource_version="rv1")
    ok, status, msg = agent_approvals.validate_decision(
        appr, {"decision": "approve"}, current_resource_version_value="rv2")
    assert (ok, status) == (False, 412) and "需要重新确认" in msg
    ok, status, _ = agent_approvals.validate_decision(
        appr, {"decision": "approve"}, current_resource_version_value="rv1")
    assert ok is True and status == 200


def test_validate_expired_410_and_marks_expired(env):
    store, events, coord = env
    art, appr = _approval_env(env, expires_hours=-1)
    ok, status, msg = agent_approvals.validate_decision(
        appr, {"decision": "approve"})
    assert (ok, status) == (False, 410)
    assert store.get_approval(appr["approval_id"])["status"] == "expired"


# ------------------------------------------------------------------ 审批执行
def test_approve_and_execute_success_with_receipt(env):
    store, events, coord = env
    art, appr = _approval_env(env)
    calls = []

    def executor(action, approval, artifact):
        calls.append(action)
        return {"ticket_id": "TKT-9",
                "business_ref": {"type": "ticket", "id": "TKT-9"}}

    out = agent_approvals.approve_and_execute(
        appr["approval_id"], "alice", executor=executor)
    assert out["ok"] is True and out["execution_status"] == "succeeded"
    art2 = store.get_artifact(art["artifact_id"])
    assert art2["execution_status"] == "succeeded"
    assert "TKT-9" in str(art2["business_ref"])
    assert "action.receipt" in events.types("run_1")
    assert agent_checkpoint.should_skip_step(
        "run_1", {"step_id": "commit_tickets", "side_effect": "commit"})
    out2 = agent_approvals.execute_approved_action(
        appr["approval_id"], "alice", executor=executor)
    assert out2["execution_status"] == "succeeded" and len(calls) == 1


def test_execute_unknown_not_resent(env):
    store, events, coord = env
    art, appr = _approval_env(env)
    calls = []

    def executor(action, approval, artifact):
        calls.append(1)
        raise TimeoutError("upstream timeout")

    out = agent_approvals.approve_and_execute(
        appr["approval_id"], "alice", executor=executor)
    assert out["execution_status"] == "unknown" and len(calls) == 1
    assert store.get_artifact(art["artifact_id"])["execution_status"] == "unknown"
    out2 = agent_approvals.execute_approved_action(
        appr["approval_id"], "alice", executor=executor)
    assert out2["execution_status"] == "unknown" and len(calls) == 1


def test_execute_failure_keeps_approval_pending_work(env):
    store, events, coord = env
    art, appr = _approval_env(env)

    def executor(action, approval, artifact):
        raise ValueError("bad payload")

    out = agent_approvals.approve_and_execute(
        appr["approval_id"], "alice", executor=executor)
    assert out["execution_status"] == "failed"
    assert store.get_approval(appr["approval_id"])["status"] == "approved"
    assert store.get_artifact(art["artifact_id"])["execution_status"] == "failed"


def test_execute_scope_expansion_refused(env):
    store, events, coord = env
    art, appr = _approval_env(env)
    store.update_approval(appr["approval_id"], status="approved")
    calls = []
    out = agent_approvals.execute_approved_action(
        appr["approval_id"], "alice",
        action_override={"action": "create_support_ticket",
                         "text": "扩大范围", "targets": [1, 2, 3]},
        executor=lambda a, ap, ar: calls.append(1))
    assert out["ok"] is False and out["http_status"] == 409 and calls == []


def test_execute_after_cancel_refused(env):
    store, events, coord = env
    art, appr = _approval_env(env, status="running")
    store.update_approval(appr["approval_id"], status="approved")
    agent_controls.cancel_run("run_1", "alice")
    calls = []
    out = agent_approvals.execute_approved_action(
        appr["approval_id"], "alice",
        executor=lambda a, ap, ar: calls.append(1))
    assert out["ok"] is False and calls == []


def test_execute_multi_target_anomaly_tickets(env, monkeypatch):
    store, events, coord = env
    art, appr = _approval_env(env, action={
        "action": "create_anomaly_tickets",
        "targets": [{"order_id": 11, "anomaly_type": "overdue_ship"},
                    {"order_id": 12, "anomaly_type": ""}]})
    created = []

    def fake_create(order_id, anomaly_type=""):
        created.append(order_id)
        return {"ticket_id": f"TKT-{order_id}", "order_id": order_id}

    monkeypatch.setattr("app.services.orders.create_anomaly_ticket",
                        fake_create)
    out = agent_approvals.approve_and_execute(appr["approval_id"], "alice")
    assert out["execution_status"] == "succeeded"
    assert created == [11, 12]
    assert [r["ticket_id"] for r in out["receipts"]] == ["TKT-11", "TKT-12"]
    out2 = agent_approvals.execute_approved_action(
        appr["approval_id"], "alice")
    assert out2["execution_status"] == "succeeded" and created == [11, 12]


# ------------------------------------------------------------------ 驳回/编辑/过期
def test_reject_returns_to_planning(env):
    store, events, coord = env
    art, appr = _approval_env(env)
    out = agent_approvals.reject_action(appr["approval_id"], "alice", "不对")
    assert out["run_status"] == "planning" and out["replanning"] is True
    assert store.get_approval(appr["approval_id"])["status"] == "rejected"
    assert coord.dispatched == ["run_1"]


def test_edit_invalidates_approval_and_creates_new(env):
    store, events, coord = env
    art, appr = _approval_env(env)
    store.update_approval(appr["approval_id"], status="approved")
    out = agent_approvals.edit_action(appr["approval_id"], "alice", "草稿v2")
    assert out["ok"] is True
    assert store.get_approval(appr["approval_id"])["status"] == "expired"
    assert out["artifact"]["version"] == 2
    new_appr = out["approval"]
    assert new_appr["status"] == "pending"
    assert new_appr["artifact_version"] == 2
    ok, status, _ = agent_approvals.validate_decision(
        store.get_approval(appr["approval_id"]), {"decision": "approve"})
    assert (ok, status) == (False, 409)
    calls = []
    out2 = agent_approvals.execute_approved_action(
        appr["approval_id"], "alice",
        executor=lambda a, ap, ar: calls.append(1))
    assert out2["ok"] is False and calls == []


def test_expire_stale_approvals(env):
    store, events, coord = env
    art, appr = _approval_env(env, expires_hours=-2)
    assert agent_approvals.expire_stale_approvals() == 1
    assert store.get_approval(appr["approval_id"])["status"] == "expired"
    assert store.get_run("run_1")["run_status"] == "planning"
    assert agent_approvals.expire_stale_approvals() == 0


# ------------------------------------------------------------------ 真实底座集成子集
def test_real_store_pause_resume_and_approval_execute(client, monkeypatch):
    """真实 agent_run_store/events 上的控制面集成（派发替身）。"""
    from app import agent_events as real_events
    from app import agent_run_store as real_store
    from app.agent_dto import CreateTaskRequest

    coord = FakeCoordinator()
    monkeypatch.setattr(agent_controls, "coordinator", coord)
    _task_id, run_id = real_store.create_task_run(
        "alice", CreateTaskRequest(instruction="检查发货异常"))
    out = agent_controls.pause_run(run_id, "alice")
    assert out["run_status"] == "paused"
    out = agent_controls.resume_run(run_id, "alice")
    assert out["run_status"] == "running"
    assert coord.dispatched == [run_id]

    agent_checkpoint.save_run_checkpoint(run_id, "step_done", {
        "completed_step_ids": ["commit_tickets"],
        "commit_step_ids": ["commit_tickets"]})
    assert agent_checkpoint.should_skip_step(
        run_id, {"step_id": "commit_tickets", "side_effect": "commit"})

    art = real_store.create_artifact(run_id, "support_draft", "草稿")
    appr = real_store.create_approval(
        run_id, "commit_tickets", art["artifact_id"],
        {"action": "create_support_ticket", "text": "咨询"})
    calls = []

    def executor(action, approval, artifact):
        calls.append(1)
        return {"ticket_id": "TKT-real",
                "business_ref": {"type": "ticket", "id": "TKT-real"}}

    out = agent_approvals.approve_and_execute(
        appr["approval_id"], "alice", executor=executor)
    assert out["execution_status"] == "succeeded" and len(calls) == 1
    assert real_store.get_artifact(
        art["artifact_id"])["execution_status"] == "succeeded"
    types = [e["type"] for e in real_events.list_events(run_id)]
    assert "action.receipt" in types
    out2 = agent_approvals.execute_approved_action(
        appr["approval_id"], "alice", executor=executor)
    assert out2["execution_status"] == "succeeded" and len(calls) == 1
