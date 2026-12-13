"""连接器契约测试：签名向量、卡片 payload、回调解析、未配置状态（离线）。"""
import base64
import hashlib
import hmac
import json
import urllib.parse

import httpx
import pytest

from app.connectors import dingtalk, feishu, generic_webhook, wecom
from app.connectors.base import (ApprovalRequest, ConnectorError,
                                 NotifyMessage)
from app.connectors.registry import (get_connector, list_connector_status,
                                     reset_registry, set_http_client)
from app.connectors.tokens import (make_approval_token,
                                   verify_approval_token)


@pytest.fixture(autouse=True)
def _clean_registry(monkeypatch):
    for k in ("DINGTALK_WEBHOOK_URL", "DINGTALK_SECRET", "DINGTALK_OUTGOING_TOKEN",
              "FEISHU_WEBHOOK_URL", "FEISHU_SECRET", "FEISHU_VERIFICATION_TOKEN",
              "FEISHU_ENCRYPT_KEY", "WECOM_WEBHOOK_URL", "GENERIC_WEBHOOK_URL",
              "GENERIC_WEBHOOK_SECRET", "CONNECTOR_APPROVAL_SECRET"):
        monkeypatch.delenv(k, raising=False)
    reset_registry()
    yield
    set_http_client(None)
    reset_registry()


def _mock_client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler),
                        base_url="http://mock.local")


def _approval_req():
    return ApprovalRequest(id="APR-test0001", kind="support_ticket",
                           ref_id="TKT-1", title="客服草稿审批",
                           summary="客户问物流", detail="草稿：正在运输中")


# ---------- 签名向量（独立算法复算，非调被测函数自证） ----------

def test_dingtalk_sign_vector():
    secret, ts = "SECtest123", 1700000000000
    expected_raw = base64.b64encode(
        hmac.new(secret.encode(), f"{ts}\n{secret}".encode(),
                 hashlib.sha256).digest()).decode()
    assert dingtalk.dingtalk_sign(secret, ts) == urllib.parse.quote_plus(expected_raw)
    url = dingtalk.build_signed_url("https://oapi.dingtalk.com/robot/send?access_token=X",
                                    secret, ts)
    assert f"timestamp={ts}" in url and "sign=" in url


def test_feishu_sign_vector():
    secret, ts = "feishu-secret", 1700000000
    expected = base64.b64encode(
        hmac.new(f"{ts}\n{secret}".encode(), b"", hashlib.sha256).digest()).decode()
    assert feishu.feishu_sign(secret, ts) == expected


def test_feishu_encrypt_roundtrip():
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    key_str = "test-encrypt-key"
    plain = json.dumps({"header": {"event_type": "card.action.trigger",
                                   "token": "tok"},
                        "event": {"action": {"value": {"approval_id": "APR-1",
                                                       "action": "approve"}},
                                  "operator": {"open_id": "ou_1"}}}).encode()
    pad = 16 - len(plain) % 16
    plain += bytes([pad]) * pad
    iv = b"\x01" * 16
    key = hashlib.sha256(key_str.encode()).digest()
    enc = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
    ct = enc.update(plain) + enc.finalize()
    body = {"encrypt": base64.b64encode(iv + ct).decode()}
    decision = feishu.parse_card_callback(body, "tok", key_str)
    assert decision is not None
    assert decision.approval_id == "APR-1" and decision.decision == "approve"
    assert decision.approver == "ou_1"


# ---------- 未配置状态 ----------

def test_unconfigured_status_and_send():
    status = list_connector_status()
    assert status["configured_count"] == 0
    for item in status["connectors"]:
        assert item["status"] == "needs_config"
        assert item["missing_env"]
    r = get_connector("dingtalk").notify(NotifyMessage(title="hi"))
    assert r.ok is False and r.status == "needs_config"
    assert "DINGTALK_WEBHOOK_URL" in r.detail


# ---------- 钉钉 ----------

def test_dingtalk_action_card_and_send(monkeypatch):
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"errcode": 0, "errmsg": "ok"})

    monkeypatch.setenv("DINGTALK_WEBHOOK_URL",
                       "http://mock.local/robot/send?access_token=T")
    monkeypatch.setenv("DINGTALK_SECRET", "SECx")
    set_http_client(_mock_client(handler))
    conn = get_connector("dingtalk")
    r = conn.send_approval_card(_approval_req(),
                                "http://h/api/connectors/approve/tok-a",
                                "http://h/api/connectors/approve/tok-r")
    assert r.ok and r.target == "mock"
    assert "timestamp=" in seen["url"] and "sign=" in seen["url"]
    card = seen["body"]["actionCard"]
    assert seen["body"]["msgtype"] == "actionCard"
    assert [b["title"] for b in card["btns"]] == ["批准", "驳回"]
    assert card["btns"][0]["actionURL"].endswith("tok-a")


def test_dingtalk_errcode_failure(monkeypatch):
    def handler(request):
        return httpx.Response(200, json={"errcode": 310000, "errmsg": "sign not match"})

    monkeypatch.setenv("DINGTALK_WEBHOOK_URL", "http://mock.local/robot/send")
    set_http_client(_mock_client(handler))
    r = get_connector("dingtalk").notify(NotifyMessage(title="t"))
    assert r.ok is False and r.platform_code == 310000
    assert "sign not match" in r.detail


def test_dingtalk_outgoing_callback_parse():
    body = {"msgtype": "text", "text": {"content": "批准 APR-abc123"},
            "senderStaffId": "staff-9"}
    d = dingtalk.parse_outgoing_callback(body)
    assert d.decision == "approve" and d.approval_id == "APR-abc123"
    assert d.approver == "staff-9"
    assert dingtalk.parse_outgoing_callback(
        {"msgtype": "text", "text": {"content": "你好"}}) is None


# ---------- 飞书 ----------

def test_feishu_card_payload_and_signed_send(monkeypatch):
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"code": 0, "msg": "success"})

    monkeypatch.setenv("FEISHU_WEBHOOK_URL", "http://mock.local/hook")
    monkeypatch.setenv("FEISHU_SECRET", "fsecret")
    set_http_client(_mock_client(handler))
    r = get_connector("feishu").send_approval_card(_approval_req())
    assert r.ok
    assert seen["body"]["msg_type"] == "interactive"
    assert "timestamp" in seen["body"] and "sign" in seen["body"]
    actions = [e for e in seen["body"]["card"]["elements"]
               if e["tag"] == "action"][0]["actions"]
    values = [a["value"] for a in actions]
    assert {"approval_id": "APR-test0001", "action": "approve"} in values
    assert {"approval_id": "APR-test0001", "action": "reject"} in values


def test_feishu_callback_token_rejected():
    body = {"header": {"event_type": "card.action.trigger", "token": "wrong"},
            "event": {"action": {"value": {"approval_id": "APR-1",
                                           "action": "approve"}}}}
    with pytest.raises(ConnectorError):
        feishu.parse_card_callback(body, "right-token", "")


def test_feishu_challenge(monkeypatch):
    monkeypatch.setenv("FEISHU_VERIFICATION_TOKEN", "tok")
    conn = get_connector("feishu")
    assert conn.challenge_response(
        {"type": "url_verification", "token": "tok",
         "challenge": "abc"}) == {"challenge": "abc"}
    with pytest.raises(ConnectorError):
        conn.challenge_response({"type": "url_verification", "token": "bad",
                                 "challenge": "abc"})


# ---------- 企业微信 / 通用 ----------

def test_wecom_markdown_and_approval_links(monkeypatch):
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"errcode": 0, "errmsg": "ok"})

    monkeypatch.setenv("WECOM_WEBHOOK_URL", "http://mock.local/wecom")
    set_http_client(_mock_client(handler))
    conn = get_connector("wecom")
    r = conn.send_approval_card(_approval_req(), "http://h/a", "http://h/r")
    assert r.ok
    content = seen["body"]["markdown"]["content"]
    assert "[批准](http://h/a)" in content and "[驳回](http://h/r)" in content


def test_generic_webhook_signature_and_callback(monkeypatch):
    seen = {}

    def handler(request):
        seen["headers"] = dict(request.headers)
        return httpx.Response(200, json={"ok": True})

    monkeypatch.setenv("GENERIC_WEBHOOK_URL", "http://mock.local/hook")
    monkeypatch.setenv("GENERIC_WEBHOOK_SECRET", "gsecret")
    set_http_client(_mock_client(handler))
    r = get_connector("generic_webhook").notify(NotifyMessage(title="日报"))
    assert r.ok
    assert seen["headers"]["x-commercepilot-signature"].startswith("sha256=")
    # 回调验签：正确签名可解析，篡改拒绝
    body = {"approval_id": "APR-9", "decision": "reject", "approver": "ops"}
    raw = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
    ts = 1700000000
    headers = {"x-commercepilot-timestamp": str(ts),
               "x-commercepilot-signature":
                   generic_webhook.sign_payload("gsecret", raw, ts)}
    d = generic_webhook.parse_decision_callback(headers, raw, "gsecret")
    assert d.decision == "reject" and d.approver == "ops"
    with pytest.raises(ConnectorError):
        generic_webhook.parse_decision_callback(
            headers, raw.replace(b"reject", b"approve"), "gsecret")


# ---------- URL 审批 token ----------

def test_approval_token_roundtrip_and_tamper():
    token = make_approval_token("APR-1", "approve", secret="s3cret", now=1000)
    parsed = verify_approval_token(token, secret="s3cret", now=1001)
    assert parsed == {"approval_id": "APR-1", "action": "approve"}
    with pytest.raises(ConnectorError):
        verify_approval_token(token.replace("approve", "reject"),
                              secret="s3cret", now=1001)
    with pytest.raises(ConnectorError):
        verify_approval_token(token, secret="s3cret", now=1000 + 90000)
    with pytest.raises(ConnectorError):
        verify_approval_token(token, secret="other", now=1001)
