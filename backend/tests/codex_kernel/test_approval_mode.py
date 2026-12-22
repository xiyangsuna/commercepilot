"""审批模式三档：持久化 off、session 自动批准、逐项仍停卡。"""
import threading
import time

from app import agent_run_store as store
from app.agent_dto import CreateTaskRequest
from app.codex_kernel import approval_mode
from app.codex_kernel.approval_bridge import ApprovalBridge


def _make_run():
    _t, run_id = store.create_task_run(
        "owner1", CreateTaskRequest(instruction="审批模式测试"))
    return run_id


def test_persisted_mode_roundtrip():
    assert approval_mode.get_persisted_mode("owner1") == "per_item"
    assert approval_mode.set_persisted_mode("owner1", "off") == "off"
    assert approval_mode.get_persisted_mode("owner1") == "off"
    assert approval_mode.set_persisted_mode("owner1", "per_item") == "per_item"
    try:
        approval_mode.set_persisted_mode("owner1", "session")
        raise AssertionError("session 不应落库")
    except ValueError:
        pass


def test_session_mode_elicitation_auto_approve_with_audit():
    run_id = _make_run()
    assert approval_mode.register_run_mode(run_id, "owner1", "session") == "session"
    bridge = ApprovalBridge(timeout_s=5)
    result = bridge.handle(run_id, "mcpServer/elicitation/request",
                           {"elicitationId": "elic_auto1",
                            "message": "允许委托执行？"}, 1)
    assert result["action"] == "accept"
    approvals = store.list_approvals(run_id)
    assert approvals[0]["status"] == "approved"
    assert approvals[0]["decided_by"] == "auto_approval_mode"


def test_per_item_mode_still_waits():
    run_id = _make_run()
    assert approval_mode.register_run_mode(run_id, "owner1", None) == "per_item"
    bridge = ApprovalBridge(timeout_s=5)
    box = {}
    t = threading.Thread(
        target=lambda: box.update(result=bridge.handle(
            run_id, "mcpServer/elicitation/request",
            {"elicitationId": "elic_wait1"}, 2)), daemon=True)
    t.start()
    deadline = time.time() + 5
    approval = None
    while time.time() < deadline:
        approvals = store.list_approvals(run_id)
        if approvals:
            approval = approvals[0]
            break
        time.sleep(0.05)
    assert approval is not None and approval["status"] == "pending"
    bridge.decide(approval["approval_id"], "decline", decided_by="owner1")
    t.join(timeout=5)
    assert box["result"]["action"] == "decline"


def test_off_mode_draft_auto_execute():
    """完全免审批：客服草稿审批自动批准并执行（工单提案落执行记录）。"""
    run_id = _make_run()
    approval_mode.set_persisted_mode("owner1", "off")
    try:
        assert approval_mode.register_run_mode(run_id, "owner1", None) == "off"
        art = store.create_artifact(run_id, "write_proposal", {
            "tool": "support.create_ticket",
            "args": {"text": "划痕退款工单（免审批测试）"}})
        aid = art.get("artifact_id") or art.get("id")
        approval = store.create_approval(
            run_id, "delegate_write", aid,
            {"kind": "write_proposal", "tool": "support.create_ticket"},
            risk_level="high")
        bridge = ApprovalBridge(timeout_s=5)
        result = bridge.decide_draft(
            approval["approval_id"], "accept",
            decided_by="auto_approval_mode")
        assert result is not None
        approvals = store.list_approvals(run_id)
        assert approvals[0]["status"] in ("approved", "executed")
        assert approvals[0]["decided_by"] == "auto_approval_mode"
    finally:
        approval_mode.set_persisted_mode("owner1", "per_item")
