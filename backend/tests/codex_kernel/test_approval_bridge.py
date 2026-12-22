"""审批骨架单测：默认 decline/elicitation 决定/超时 decline/防重放。"""
import threading
import time

from app import agent_run_store as store
from app.agent_dto import CreateTaskRequest
from app.codex_kernel.approval_bridge import ApprovalBridge


def _make_run():
    _t, run_id = store.create_task_run(
        "owner1", CreateTaskRequest(instruction="审批测试"))
    return run_id


def test_command_file_permissions_auto_decline():
    bridge = ApprovalBridge()
    run_id = _make_run()
    for method in ("item/commandExecution/requestApproval",
                   "item/fileChange/requestApproval",
                   "item/permissions/requestApproval"):
        result = bridge.handle(run_id, method, {"command": "rm -rf /"})
        assert result["decision"] == "decline"
    from app import agent_events
    types = [e["type"] for e in
             agent_events.list_events(run_id, after_seq=0, limit=100)]
    assert types.count("approval.auto_declined") == 3


def test_elicitation_accept_flow():
    bridge = ApprovalBridge(timeout_s=10)
    run_id = _make_run()
    box = {}

    def _call():
        box["result"] = bridge.handle(
            run_id, "mcpServer/elicitation/request",
            {"elicitationId": "elic_t1", "message": "允许委托执行？"}, 7)

    t = threading.Thread(target=_call, daemon=True)
    t.start()
    deadline = time.time() + 5
    approval = None
    while time.time() < deadline:
        approvals = store.list_approvals(run_id)
        if approvals:
            approval = approvals[0]
            break
        time.sleep(0.05)
    assert approval is not None
    assert approval["action"]["kind"] == "mcp_elicitation"
    out = bridge.decide(approval["approval_id"], "accept",
                        decided_by="owner1")
    assert out["replayed"] is False
    t.join(timeout=5)
    assert box["result"]["action"] == "accept"
    # 防重放：重复决定返回既有结果
    out2 = bridge.decide(approval["approval_id"], "decline",
                         decided_by="owner1")
    assert out2["replayed"] is True and out2["decision"] == "accept"


def test_elicitation_timeout_decline():
    bridge = ApprovalBridge(timeout_s=0.3)
    run_id = _make_run()
    result = bridge.handle(run_id, "mcpServer/elicitation/request",
                           {"elicitationId": "elic_t2"}, 9)
    assert result["action"] == "decline"
    approvals = store.list_approvals(run_id)
    assert approvals[0]["status"] == "expired"
    from app import agent_events
    types = [e["type"] for e in
             agent_events.list_events(run_id, after_seq=0, limit=100)]
    assert "approval.timeout" in types


def test_elicitation_artifact_hash_binding():
    bridge = ApprovalBridge(timeout_s=10)
    run_id = _make_run()
    art = store.create_artifact(run_id, "listing_draft", {"title": "x"})
    box = {}

    def _call():
        box["result"] = bridge.handle(
            run_id, "mcpServer/elicitation/request",
            {"elicitationId": "elic_t3", "artifact_id": art["id"]}, 11)

    t = threading.Thread(target=_call, daemon=True)
    t.start()
    deadline = time.time() + 5
    approval = None
    while time.time() < deadline:
        approvals = store.list_approvals(run_id)
        if approvals:
            approval = approvals[0]
            break
        time.sleep(0.05)
    assert approval["artifact_hash"] == art["content_hash"]
    assert approval["artifact_version"] == art["version"]
    bridge.decide(approval["approval_id"], "decline", decided_by="owner1")
    t.join(timeout=5)
    assert box["result"]["action"] == "decline"
