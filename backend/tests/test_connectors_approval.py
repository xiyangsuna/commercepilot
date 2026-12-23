"""审批全链路测试：报告→卡片→mock→回调→工单状态变更（离线）。"""
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import db
from app.connectors import approvals, service
from app.connectors.base import ConnectorError
from app.connectors.demo import run_full_chain_demo
from app.connectors.mock_receiver import create_mock_app, received, reset_received
from app.connectors.registry import reset_registry, set_http_client
from app.connectors.router import router as connectors_router
from app.services.support import make_ticket

MOCK_ENVS = {
    "DINGTALK_WEBHOOK_URL": "http://mock.local/mock/dingtalk?access_token=T",
    "DINGTALK_SECRET": "MOCK_DINGTALK_SECRET",
    "FEISHU_WEBHOOK_URL": "http://mock.local/mock/feishu",
    "FEISHU_SECRET": "MOCK_FEISHU_SECRET",
    "FEISHU_VERIFICATION_TOKEN": "MOCK_VERIFY_TOKEN",
    "WECOM_WEBHOOK_URL": "http://mock.local/mock/wecom?key=K",
    "GENERIC_WEBHOOK_URL": "http://mock.local/mock/webhook",
    "CONNECTOR_APPROVAL_SECRET": "MOCK_APPROVAL_SECRET",
    "CONNECTORS_NOTIFY_DIRECT": "1",
}


@pytest.fixture()
def mock_env(monkeypatch):
    for k, v in MOCK_ENVS.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("FEISHU_ENCRYPT_KEY", raising=False)
    reset_received()
    reset_registry()
    approvals.reset_approvals()
    client = TestClient(create_mock_app(), raise_server_exceptions=False)
    set_http_client(client)
    yield client
    set_http_client(None)
    reset_registry()
    approvals.reset_approvals()


def test_full_chain_demo(client):
    result = run_full_chain_demo()
    assert result["ok"], [s for s in result["steps"] if not s["ok"]]
    assert result["received_count"] >= 12
    ticket = db.get_ticket(result["ticket_id"])
    assert ticket["status"] == "pending_send"


def test_support_approval_via_feishu_callback(client, mock_env):
    ticket = make_ticket("我要退货退款")
    out = service.request_support_approval(ticket,
                                           callback_base_url="http://localhost:8000")
    apr = out["approval"]
    assert set(apr["sent_to"]) == {"dingtalk", "feishu", "wecom", "generic_webhook"}
    # mock 收到飞书审批卡，按钮 value 带 approval_id
    feishu_cards = [g for g in received() if g["platform"] == "feishu"]
    assert feishu_cards
    elements = feishu_cards[0]["body"]["card"]["elements"]
    actions = [e for e in elements if e["tag"] == "action"][0]["actions"]
    assert actions[0]["value"]["approval_id"] == apr["id"]
    # 回调批准 → 工单 approved
    cb = {"header": {"event_type": "card.action.trigger", "token": "MOCK_VERIFY_TOKEN"},
          "event": {"operator": {"open_id": "ou_approver"},
                    "action": {"value": {"approval_id": apr["id"], "action": "approve"}}}}
    res = service.handle_callback("feishu", {}, cb)
    assert res["handled"] and res["outcome"]["status"] == "pending_send"
    assert db.get_ticket(ticket["id"])["status"] == "pending_send"
    # 重复决策冲突
    with pytest.raises(ConnectorError):
        service.handle_callback("feishu", {}, cb)


def test_reject_via_signed_url(client, mock_env):
    ticket = make_ticket("投诉，太差了")
    out = service.request_support_approval(ticket,
                                           callback_base_url="http://localhost:8000")
    apr_id = out["approval"]["id"]
    # 从钉钉卡片里取驳回 URL 的 token 走 URL 审批
    dt = [g for g in received() if g["platform"] == "dingtalk"][0]
    reject_url = dt["body"]["actionCard"]["btns"][1]["actionURL"]
    token = reject_url.rsplit("/", 1)[-1]
    res = service.handle_url_approval(token, approver="ops-lead")
    assert res["approval"]["status"] == "rejected"
    assert db.get_ticket(ticket["id"])["status"] == "rejected"
    assert db.get_ticket(ticket["id"])["approved_by"] == "ops-lead"


def test_approved_ticket_cannot_be_rejected(client, mock_env):
    ticket = make_ticket("包裹到哪了")
    out = service.request_support_approval(ticket)
    apr_id = out["approval"]["id"]
    from app.connectors.base import ApprovalDecision
    approvals.decide(ApprovalDecision(approval_id=apr_id, decision="approve",
                                      approver="a", via="test"))
    # 新建一张审批单指向同一工单，驳回被状态机拒绝
    out2 = service.request_support_approval(ticket)
    with pytest.raises(ConnectorError):
        approvals.decide(ApprovalDecision(
            approval_id=out2["approval"]["id"], decision="reject",
            approver="b", via="test"))


def test_report_push_and_daily(client, mock_env):
    push = service.push_analysis_report({
        "conclusion": "结论：有条件入场", "confidence": 0.72,
        "question": "喂食器入场晚不晚", "evidence": ["e1", "e2"]})
    assert push["any_sent"] and len(push["sent_to"]) == 4
    daily = service.push_hotspot_daily({
        "date": "2026-12-13",
        "hotspots": [{"title": "宠物喂食器", "heat": 92}]})
    assert daily["any_sent"]
    bodies = json.dumps(received(), ensure_ascii=False)
    assert "有条件入场" in bodies and "宠物喂食器" in bodies


def test_notify_approval_mode(client, mock_env, monkeypatch):
    monkeypatch.setenv("CONNECTORS_NOTIFY_DIRECT", "0")
    push = service.push_analysis_report({"conclusion": "结论 X", "run_id": "r1"})
    assert push["mode"] == "approval"
    assert push["approval"]["status"] == "pending"


def test_router_endpoints(client, mock_env):
    app = FastAPI()
    app.include_router(connectors_router)
    with TestClient(app) as c:
        status = c.get("/api/connectors/status").json()
        assert status["configured_count"] == 4
        assert status["url_approval_enabled"] is True
        # 飞书挑战
        ch = c.post("/api/connectors/callback/feishu", json={
            "type": "url_verification", "token": "MOCK_VERIFY_TOKEN",
            "challenge": "ch-1"})
        assert ch.json() == {"challenge": "ch-1"}
        # 错误 token 401
        bad = c.post("/api/connectors/callback/feishu", json={
            "header": {"event_type": "card.action.trigger", "token": "bad"},
            "event": {"action": {"value": {"approval_id": "APR-x",
                                           "action": "approve"}}}})
        assert bad.status_code == 401
        # 创建审批 → URL 批准
        ticket = make_ticket("地址写错了要改地址")
        created = c.post("/api/connectors/approvals", json={
            "kind": "support_ticket", "ref_id": ticket["id"],
            "title": "客服草稿审批", "summary": "改地址",
            "callback_base_url": "http://testserver"}).json()
        apr_id = created["approval"]["id"]
        dt = [g for g in received() if g["platform"] == "dingtalk"][-1]
        token = dt["body"]["actionCard"]["btns"][0]["actionURL"].rsplit("/", 1)[-1]
        done = c.get(f"/api/connectors/approve/{token}")
        assert done.status_code == 200
        assert done.json()["approval"]["status"] == "approved"
        assert db.get_ticket(ticket["id"])["status"] == "pending_send"
        # 篡改 token 401（确定性翻转末位，避免原签名恰以 ff 结尾时篡改无效）
        tampered = token[:-1] + ("0" if token[-1] != "0" else "1")
        assert tampered != token
        assert c.get(f"/api/connectors/approve/{tampered}").status_code == 401
