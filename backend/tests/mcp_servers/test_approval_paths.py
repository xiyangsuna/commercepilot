"""写工具审批全路径四项（P1b 验收②）：批准执行确切 artifact 版本 /
拒绝不执行 / 超时 decline / 重复点击不重复执行 + 两级审批不混淆 +
版本漂移拒绝 + requestUserInput 选项卡。"""
import threading
import time

from app import agent_events
from app import agent_run_store as store
from app.agent_dto import CreateTaskRequest
from app.codex_kernel.approval_bridge import ApprovalBridge


def _make_run():
    _t, run_id = store.create_task_run(
        "owner1", CreateTaskRequest(instruction="P1b 审批测试"))
    return run_id


def _make_write_proposal(run_id, tool="support.create_ticket",
                         args=None):
    args = args or {"text": "快递三天没到，怎么办"}
    art = store.create_artifact(
        run_id, "write_proposal",
        {"tool": tool, "args": args, "proposed_by": "model",
         "note": "待人工审批"}, evidence_ids=[])
    aid = art.get("id") or art.get("artifact_id")
    approval = store.create_approval(
        run_id, "delegate_write", aid,
        {"kind": "write_proposal", "tool": tool, "tool_name": tool,
         "args": args, "note": "写动作提案审批：批准后按确切版本执行"},
        risk_level="high")
    return aid, approval


def _ticket_count():
    from app import db
    c = db.conn()
    try:
        try:
            r = c.execute("SELECT COUNT(*) FROM support_tickets").fetchone()
            return r[0]
        except Exception:
            return -1
    finally:
        c.close()


def test_approve_executes_exact_artifact_version():
    bridge = ApprovalBridge(timeout_s=10)
    run_id = _make_run()
    aid, approval = _make_write_proposal(run_id)
    before = _ticket_count()
    out = bridge.decide_draft(approval["approval_id"], "accept",
                              decided_by="owner1")
    assert out.get("executed") is True, out
    assert out.get("execution_status") == "succeeded", out
    art = store.get_artifact(aid)
    assert art.get("execution_status") == "succeeded" or \
        (out.get("business_ref") or {}).get("tool") == \
        "support.create_ticket"
    if before >= 0:
        assert _ticket_count() == before + 1
    # 重复点击不重复执行（路径④）
    out2 = bridge.decide_draft(approval["approval_id"], "accept",
                               decided_by="owner1")
    assert out2.get("executed") is not True, out2
    if before >= 0:
        assert _ticket_count() == before + 1


def test_reject_does_not_execute():
    bridge = ApprovalBridge(timeout_s=10)
    run_id = _make_run()
    _aid, approval = _make_write_proposal(run_id)
    before = _ticket_count()
    out = bridge.decide_draft(approval["approval_id"], "decline",
                              decided_by="owner1")
    assert out.get("ok") is True, out
    assert store.get_approval(approval["approval_id"])["status"] == \
        "rejected"
    if before >= 0:
        assert _ticket_count() == before


def test_elicitation_timeout_declines_honestly():
    bridge = ApprovalBridge(timeout_s=0.3)
    run_id = _make_run()
    result = bridge.handle(run_id, "mcpServer/elicitation/request",
                           {"elicitationId": "elic_p1b_timeout",
                            "message": "允许发送？"}, 3)
    assert result["action"] == "decline"
    approvals = store.list_approvals(run_id)
    assert approvals and approvals[0]["status"] == "expired"
    types = [e["type"] for e in
             agent_events.list_events(run_id, after_seq=0, limit=100)]
    assert "approval.timeout" in types
    assert "approval_requested" in types


def test_elicitation_replay_no_double_execute():
    bridge = ApprovalBridge(timeout_s=10)
    run_id = _make_run()
    box = {}

    def _call():
        box["result"] = bridge.handle(
            run_id, "mcpServer/elicitation/request",
            {"elicitationId": "elic_p1b_replay"}, 4)

    t = threading.Thread(target=_call, daemon=True)
    t.start()
    approval = None
    deadline = time.time() + 5
    while time.time() < deadline:
        approvals = store.list_approvals(run_id)
        if approvals:
            approval = approvals[0]
            break
        time.sleep(0.05)
    assert approval is not None
    out = bridge.decide(approval["approval_id"], "accept",
                        decided_by="owner1")
    assert out["replayed"] is False
    t.join(timeout=5)
    assert box["result"]["action"] == "accept"
    out2 = bridge.decide(approval["approval_id"], "accept",
                         decided_by="owner1")
    assert out2["replayed"] is True and out2["decision"] == "accept"
    types = [e["type"] for e in
             agent_events.list_events(run_id, after_seq=0, limit=100)]
    assert types.count("approval_decided") == 1


def test_stale_artifact_version_blocks_execution():
    bridge = ApprovalBridge(timeout_s=10)
    run_id = _make_run()
    art = store.create_artifact(run_id, "listing_draft", {"title": "v1"})
    aid = art.get("id") or art.get("artifact_id")
    box = {}

    def _call():
        box["result"] = bridge.handle(
            run_id, "mcpServer/elicitation/request",
            {"elicitationId": "elic_p1b_stale", "artifact_id": aid}, 5)

    t = threading.Thread(target=_call, daemon=True)
    t.start()
    approval = None
    deadline = time.time() + 5
    while time.time() < deadline:
        approvals = store.list_approvals(run_id)
        if approvals:
            approval = approvals[0]
            break
        time.sleep(0.05)
    assert approval is not None
    # 等待期间 artifact 内容变化（哈希漂移）
    from app import db
    c = db.conn()
    try:
        c.execute("UPDATE artifacts SET content_hash='drifted'"
                  " WHERE id=?", (aid,))
        c.commit()
    finally:
        c.close()
    bridge.decide(approval["approval_id"], "accept", decided_by="owner1")
    t.join(timeout=5)
    assert box["result"]["action"] == "decline"
    types = [e["type"] for e in
             agent_events.list_events(run_id, after_seq=0, limit=100)]
    assert "approval.stale_version" in types


def test_delegate_accept_does_not_approve_draft():
    """两级审批不混淆：delegate elicitation accept ≠ 草稿发布批准。"""
    bridge = ApprovalBridge(timeout_s=10)
    run_id = _make_run()
    aid, draft_approval = _make_write_proposal(run_id)
    box = {}

    def _call():
        box["result"] = bridge.handle(
            run_id, "mcpServer/elicitation/request",
            {"elicitationId": "elic_p1b_delegate",
             "message": "允许委托执行？"}, 6)

    t = threading.Thread(target=_call, daemon=True)
    t.start()
    elicitation = None
    deadline = time.time() + 5
    while time.time() < deadline:
        for a in store.list_approvals(run_id):
            if (a.get("action") or {}).get("kind") == "mcp_elicitation":
                elicitation = a
                break
        if elicitation:
            break
        time.sleep(0.05)
    assert elicitation is not None
    bridge.decide(elicitation["approval_id"], "accept",
                  decided_by="owner1")
    t.join(timeout=5)
    assert box["result"]["action"] == "accept"
    # 草稿审批仍 pending、未执行
    assert store.get_approval(
        draft_approval["approval_id"])["status"] == "pending"
    assert store.get_artifact(aid).get("execution_status") != "succeeded"


def test_request_user_input_option_card():
    bridge = ApprovalBridge(timeout_s=10)
    run_id = _make_run()
    result = bridge.handle(run_id, "item/tool/requestUserInput", {
        "questions": [{
            "id": "q1", "header": "预算", "question": "选品预算多少？",
            "isOther": True,
            "options": [{"label": "5000 元", "description": "小批量试单"},
                        {"label": "10000 元", "description": "标准试单"}],
        }]}, 7)
    assert result["answers"]["q1"]["answers"] == ["5000 元"]
    events = agent_events.list_events(run_id, after_seq=0, limit=100)
    card = [e for e in events if e["type"] == "input.required"]
    assert card
    payload = card[0]["payload"]
    assert payload["allow_other"] is True
    assert len(payload["options"]) == 2


def test_command_file_permissions_still_auto_decline():
    bridge = ApprovalBridge(timeout_s=10)
    run_id = _make_run()
    for method in ("item/commandExecution/requestApproval",
                   "item/fileChange/requestApproval",
                   "item/permissions/requestApproval"):
        assert bridge.handle(run_id, method, {})["decision"] == "decline"
    types = [e["type"] for e in
             agent_events.list_events(run_id, after_seq=0, limit=100)]
    assert types.count("approval.auto_declined") == 3
