"""通知平台适配器 mock 全链路测试：构造请求→签名校验→响应解析→审批回调。

传输层：httpx MockTransport（Telegram/Teams/QQ/WhatsApp/Discord 组件）、
本地真实 HTTP 捕获服务器（slack_sdk urllib / discord-webhook requests /
wechatpy requests）、假 SMTP（Email）。
"""
import hashlib
import hmac
import json
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest

from app.connectors import notify_dispatch as nd
from app.connectors.base import ConnectorError
from app.connectors.connector_base import OutboundMessage, TaskRequest

NOTIFY_ENVS = (
    "SLACK_WEBHOOK_URL", "SLACK_SIGNING_SECRET", "DISCORD_WEBHOOK_URL",
    "DISCORD_PUBLIC_KEY", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID",
    "TELEGRAM_WEBHOOK_SECRET", "TELEGRAM_API_BASE", "TEAMS_WEBHOOK_URL",
    "WHATSAPP_PHONE_NUMBER_ID", "WHATSAPP_ACCESS_TOKEN", "WHATSAPP_RECIPIENT",
    "WHATSAPP_TEMPLATE_NAME", "WHATSAPP_APP_SECRET", "WHATSAPP_VERIFY_TOKEN",
    "SMTP_HOST", "SMTP_PORT", "SMTP_TLS", "SMTP_USERNAME", "SMTP_PASSWORD",
    "SMTP_FROM", "SMTP_TO", "WECHAT_MP_APPID", "WECHAT_MP_SECRET",
    "WECHAT_MP_TEMPLATE_ID", "WECHAT_MP_OPENIDS", "WECHAT_MP_TEMPLATE_FIELDS",
    "WECHAT_API_BASE", "WECOM_APP_CORPID", "WECOM_APP_SECRET",
    "WECOM_APP_AGENTID", "WECOM_APP_TOUSER", "WECOM_APP_TOPARTY",
    "WECOM_APP_CALLBACK_TOKEN", "WECOM_APP_ENCODING_AES_KEY", "WECOM_API_BASE",
    "QQ_BOT_APPID", "QQ_BOT_SECRET", "QQ_TARGET_TYPE", "QQ_GROUP_OPENID",
    "QQ_CHANNEL_ID", "QQ_API_BASE", "QQ_TOKEN_URL", "CONNECTOR_APPROVAL_SECRET",
    "CONNECTOR_CALLBACK_BASE_URL",
)


@pytest.fixture(autouse=True)
def _clean(monkeypatch, tmp_path):
    monkeypatch.setenv("COMMERCEPILOT_DB_PATH", str(tmp_path / "test.db"))
    from app import db
    from app.connectors import notify_store
    db.init_db()
    notify_store.reset_store_schema_flag()
    for k in NOTIFY_ENVS:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    nd.reset_adapters()
    nd.set_http_client(None)
    nd.set_smtp_factory(None)
    yield
    nd.set_http_client(None)
    nd.set_smtp_factory(None)
    nd.reset_adapters()


def _task():
    return TaskRequest(task_id="APR-test0001", kind="approval",
                       title="客服草稿审批", summary="客户问物流",
                       detail="草稿：正在运输中",
                       approve_url="http://h/api/connectors/approve/tok-a",
                       reject_url="http://h/api/connectors/approve/tok-r",
                       ref_id="TKT-1")


def _msg():
    return OutboundMessage(title="热点日报", body="1. 新能源车补贴",
                           fields=[("热度", "98")], link_url="http://h/r",
                           kind="hotspot_daily")


def _mock_client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler),
                        base_url="http://mock.local")


class _Capture:
    def __init__(self):
        self.requests = []
        self.routes = {}

    def handler(self):
        capture = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _handle(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length else b""
                capture.requests.append({
                    "method": self.command, "path": self.path,
                    "headers": dict(self.headers), "body": body})
                status, payload, ctype = capture.routes.get(
                    self.path.split("?")[0], (200, "{}", "application/json"))
                data = payload.encode() if isinstance(payload, str) else payload
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = _handle
            do_POST = _handle

        return H


@pytest.fixture()
def capture_server():
    capture = _Capture()
    server = ThreadingHTTPServer(("127.0.0.1", 0), capture.handler())
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    capture.base = f"http://127.0.0.1:{server.server_address[1]}"
    yield capture
    server.shutdown()


# ---------- Slack（slack_sdk 真实 HTTP） ----------

def test_slack_send_and_callback(capture_server):
    capture_server.routes["/slack"] = (200, "ok", "text/plain")
    cfg = {"SLACK_WEBHOOK_URL": f"{capture_server.base}/slack",
           "SLACK_SIGNING_SECRET": "slack-secret"}
    adapter = nd.get_adapter("slack")
    r = adapter.send_message(cfg, _msg())
    assert r["ok"] and r["target"] == "mock"
    body = json.loads(capture_server.requests[-1]["body"])
    assert body["blocks"][0]["type"] == "header"
    # 审批卡：回调模式按钮带 value
    r = adapter.create_task(cfg, _task())
    assert r["ok"] and r["approval_mode"] == "callback"
    body = json.loads(capture_server.requests[-1]["body"])
    actions = [b for b in body["blocks"] if b["type"] == "actions"][0]
    values = [e["value"] for e in actions["elements"]]
    assert "APR-test0001:approve" in values
    # 回调：正确签名可解析，篡改拒绝（独立复算签名）
    payload = {"type": "block_actions",
               "user": {"id": "U1", "username": "ops"},
               "actions": [{"value": "APR-test0001:approve"}]}
    raw = ("payload=" + urllib.parse.quote(json.dumps(payload))).encode()
    ts = str(int(time.time()))
    sig = "v0=" + hmac.new(b"slack-secret", f"v0:{ts}:".encode() + raw,
                           hashlib.sha256).hexdigest()
    headers = {"x-slack-signature": sig, "x-slack-request-timestamp": ts}
    event = adapter.handle_callback(cfg, headers, raw)
    assert event.event_type == "approval_decision"
    assert event.task_id == "APR-test0001" and event.decision == "approve"
    with pytest.raises(ConnectorError):
        adapter.handle_callback(cfg, headers, raw.replace(b"approve", b"reject"))


def test_slack_link_mode_without_secret(capture_server):
    capture_server.routes["/slack"] = (200, "ok", "text/plain")
    cfg = {"SLACK_WEBHOOK_URL": f"{capture_server.base}/slack"}
    r = nd.get_adapter("slack").create_task(cfg, _task())
    assert r["ok"] and r["approval_mode"] == "link"
    body = json.loads(capture_server.requests[-1]["body"])
    actions = [b for b in body["blocks"] if b["type"] == "actions"][0]
    assert actions["elements"][0]["url"].endswith("tok-a")


# ---------- Discord ----------

def test_discord_send_embed(capture_server):
    # discord-webhook 默认 wait=true，Discord 返回 200 + 消息 JSON
    capture_server.routes["/discord"] = (
        200, json.dumps({"id": "999888"}), "application/json")
    cfg = {"DISCORD_WEBHOOK_URL": f"{capture_server.base}/discord"}
    r = nd.get_adapter("discord").send_message(cfg, _msg())
    assert r["ok"] and r["platform_code"] == 200 and r["platform_ref"] == "999888"
    body = json.loads(capture_server.requests[-1]["body"])
    assert body["embeds"][0]["title"] == "热点日报"


def test_discord_components_and_ed25519_callback():
    from cryptography.hazmat.primitives.asymmetric.ed25519 import (
        Ed25519PrivateKey)
    priv = Ed25519PrivateKey.generate()
    pub_hex = priv.public_key().public_bytes_raw().hex()
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return httpx.Response(204)

    nd.set_http_client(_mock_client(handler))
    cfg = {"DISCORD_WEBHOOK_URL": "http://mock.local/discord",
           "DISCORD_PUBLIC_KEY": pub_hex}
    adapter = nd.get_adapter("discord")
    r = adapter.create_task(cfg, _task())
    assert r["ok"] and r["approval_mode"] == "callback"
    buttons = seen["body"]["components"][0]["components"]
    assert buttons[0]["custom_id"] == "cp:APR-test0001:approve"
    # PING 与组件回调验签
    ts = "1700000000"

    def signed(body: dict):
        raw = json.dumps(body).encode()
        sig = priv.sign(ts.encode() + raw).hex()
        return {"x-signature-ed25519": sig, "x-signature-timestamp": ts}, raw

    headers, raw = signed({"type": 1})
    event = adapter.handle_callback(cfg, headers, raw)
    assert event.event_type == "challenge" and event.response == {"type": 1}
    headers, raw = signed({"type": 3,
                           "data": {"custom_id": "cp:APR-test0001:reject"},
                           "member": {"user": {"username": "ops"}}})
    event = adapter.handle_callback(cfg, headers, raw)
    assert event.event_type == "approval_decision" and event.decision == "reject"
    with pytest.raises(ConnectorError):
        adapter.handle_callback(cfg, headers, raw.replace(b"reject", b"approve"))


# ---------- Telegram ----------

def test_telegram_send_and_callback():
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"ok": True,
                                         "result": {"message_id": 7}})

    nd.set_http_client(_mock_client(handler))
    cfg = {"TELEGRAM_BOT_TOKEN": "123:abc", "TELEGRAM_CHAT_ID": "-1001",
           "TELEGRAM_WEBHOOK_SECRET": "tg-secret"}
    adapter = nd.get_adapter("telegram")
    r = adapter.create_task(cfg, _task())
    assert r["ok"] and r["approval_mode"] == "callback"
    assert "/bot123:abc/sendMessage" in seen["url"]
    kb = seen["body"]["reply_markup"]["inline_keyboard"][0]
    assert kb[0]["callback_data"] == "cp:APR-test0001:approve"
    body = json.dumps({"callback_query": {
        "data": "cp:APR-test0001:approve", "from": {"username": "ops"}}}).encode()
    event = adapter.handle_callback(
        cfg, {"x-telegram-bot-api-secret-token": "tg-secret"}, body)
    assert event.decision == "approve" and event.actor == "ops"
    with pytest.raises(ConnectorError):
        adapter.handle_callback(
            cfg, {"x-telegram-bot-api-secret-token": "wrong"}, body)


def test_telegram_rate_limit_retryable():
    def handler(request):
        return httpx.Response(429, json={
            "ok": False, "error_code": 429, "description": "Too Many Requests",
            "parameters": {"retry_after": 5}})

    nd.set_http_client(_mock_client(handler))
    cfg = {"TELEGRAM_BOT_TOKEN": "1:a", "TELEGRAM_CHAT_ID": "1"}
    r = nd.get_adapter("telegram").send_message(cfg, _msg())
    assert not r["ok"] and r["retryable"] and r["category_zh"] == "平台限流"


# ---------- Teams ----------

def test_teams_adaptive_card_link_approval():
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return httpx.Response(202)

    nd.set_http_client(_mock_client(handler))
    cfg = {"TEAMS_WEBHOOK_URL": "http://mock.local/teams"}
    adapter = nd.get_adapter("teams")
    r = adapter.create_task(cfg, _task())
    assert r["ok"] and r["approval_mode"] == "link"
    att = seen["body"]["attachments"][0]
    assert att["contentType"] == "application/vnd.microsoft.card.adaptive"
    actions = att["content"]["actions"]
    assert actions[0]["type"] == "Action.OpenUrl"
    assert actions[0]["url"].endswith("tok-a")
    event = adapter.handle_callback(cfg, {}, b"{}")
    assert event.event_type == "ignored"


# ---------- WhatsApp（pywa + MockTransport） ----------

def test_whatsapp_send_buttons_and_callback():
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content)
        seen["auth"] = request.headers.get("authorization")
        return httpx.Response(200, json={
            "messaging_product": "whatsapp",
            "contacts": [{"input": "8613800000000", "wa_id": "8613800000000"}],
            "messages": [{"id": "wamid.1"}]})

    nd.set_http_client(_mock_client(handler))
    cfg = {"WHATSAPP_PHONE_NUMBER_ID": "123456",
           "WHATSAPP_ACCESS_TOKEN": "wa-token",
           "WHATSAPP_RECIPIENT": "8613800000000",
           "WHATSAPP_APP_SECRET": "wa-secret",
           "WHATSAPP_VERIFY_TOKEN": "verify-me"}
    adapter = nd.get_adapter("whatsapp")
    r = adapter.create_task(cfg, _task())
    assert r["ok"] and r["approval_mode"] == "callback"
    assert "/123456/messages" in seen["url"]
    assert seen["auth"] == "Bearer wa-token"
    buttons = seen["body"]["interactive"]["action"]["buttons"]
    assert buttons[0]["reply"]["id"] == "cp:APR-test0001:approve"
    # 回调验签
    body = json.dumps({"entry": [{"changes": [{"value": {"messages": [{
        "from": "8613800000000",
        "interactive": {"button_reply": {"id": "cp:APR-test0001:approve"}}}]}}]}]}).encode()
    sig = "sha256=" + hmac.new(b"wa-secret", body, hashlib.sha256).hexdigest()
    event = adapter.handle_callback(cfg, {"x-hub-signature-256": sig}, body)
    assert event.decision == "approve"
    with pytest.raises(ConnectorError):
        adapter.handle_callback(cfg, {"x-hub-signature-256": "sha256=bad"}, body)
    # GET 校验
    assert adapter.verify_challenge(cfg, {
        "hub.mode": "subscribe", "hub.verify_token": "verify-me",
        "hub.challenge": "42"}) == "42"
    assert adapter.verify_challenge(cfg, {
        "hub.mode": "subscribe", "hub.verify_token": "x",
        "hub.challenge": "42"}) is None


def test_whatsapp_template_send():
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={
            "messaging_product": "whatsapp",
            "contacts": [{"input": "8613800000000", "wa_id": "8613800000000"}],
            "messages": [{"id": "wamid.2"}]})

    nd.set_http_client(_mock_client(handler))
    cfg = {"WHATSAPP_PHONE_NUMBER_ID": "123456",
           "WHATSAPP_ACCESS_TOKEN": "wa-token",
           "WHATSAPP_RECIPIENT": "8613800000000",
           "WHATSAPP_TEMPLATE_NAME": "daily_report"}
    r = nd.get_adapter("whatsapp").send_message(cfg, _msg())
    assert r["ok"]
    assert seen["body"]["type"] == "template"
    assert seen["body"]["template"]["name"] == "daily_report"


# ---------- Email ----------

def test_email_send_and_link_approval():
    sent = {}

    class FakeSMTP:
        def __init__(self, host, port):
            sent["host"], sent["port"] = host, port

        def send_message(self, msg):
            sent["msg"] = msg

        def quit(self):
            pass

    nd.set_smtp_factory(lambda h, p: FakeSMTP(h, p))
    cfg = {"SMTP_HOST": "smtp.mock.local", "SMTP_PORT": "587",
           "SMTP_FROM": "noreply@x.com", "SMTP_TO": "ops@x.com"}
    adapter = nd.get_adapter("email")
    r = adapter.create_task(cfg, _task())
    assert r["ok"] and r["approval_mode"] == "link"
    html_part = sent["msg"].get_body(preferencelist=("html",)).get_content()
    assert "tok-a" in html_part and "批准" in html_part
    assert sent["msg"]["Subject"].startswith("[CommercePilot] 待审批")


# ---------- 微信服务号（wechatpy 真实 HTTP） ----------

def test_wechat_mp_template_send(capture_server):
    capture_server.routes["/wechat/token"] = (
        200, json.dumps({"access_token": "tok1", "expires_in": 7200}),
        "application/json")
    capture_server.routes["/wechat/message/template/send"] = (
        200, json.dumps({"errcode": 0, "errmsg": "ok", "msgid": 9}),
        "application/json")
    cfg = {"WECHAT_MP_APPID": "wx123", "WECHAT_MP_SECRET": "s3cret",
           "WECHAT_MP_TEMPLATE_ID": "TM1",
           "WECHAT_MP_OPENIDS": "openid-1,openid-2",
           "WECHAT_API_BASE": f"{capture_server.base}/wechat"}
    r = nd.get_adapter("wechat_mp").send_message(cfg, _msg())
    assert r["ok"], r
    sends = [q for q in capture_server.requests
             if q["path"].startswith("/wechat/message/template/send")]
    assert len(sends) == 2
    body = json.loads(sends[0]["body"])
    assert body["template_id"] == "TM1"
    assert body["data"]["keyword1"]["value"] == "热点日报"


def test_wechat_mp_errcode_mapping(capture_server):
    capture_server.routes["/wechat/token"] = (
        200, json.dumps({"access_token": "tok1", "expires_in": 7200}),
        "application/json")
    capture_server.routes["/wechat/message/template/send"] = (
        200, json.dumps({"errcode": 48001, "errmsg": "api unauthorized"}),
        "application/json")
    cfg = {"WECHAT_MP_APPID": "wx123", "WECHAT_MP_SECRET": "s3cret",
           "WECHAT_MP_TEMPLATE_ID": "TM1", "WECHAT_MP_OPENIDS": "openid-1",
           "WECHAT_API_BASE": f"{capture_server.base}/wechat"}
    r = nd.get_adapter("wechat_mp").send_message(cfg, _msg())
    assert not r["ok"] and r["platform_code"] == 48001
    assert r["category_zh"] == "模板或权限未就绪"


# ---------- 企业微信应用消息（wechatpy 真实 HTTP + 回调加解密） ----------

AES_KEY = "abcdefghijklmnopqrstuvwxyz0123456789ABCDEFG"  # 43 位测试密钥


def test_wecom_app_taskcard_and_callback(capture_server):
    capture_server.routes["/wecom/gettoken"] = (
        200, json.dumps({"errcode": 0, "access_token": "tok2",
                         "expires_in": 7200}), "application/json")
    capture_server.routes["/wecom/message/send"] = (
        200, json.dumps({"errcode": 0, "errmsg": "ok"}), "application/json")
    cfg = {"WECOM_APP_CORPID": "ww123", "WECOM_APP_SECRET": "appsecret",
           "WECOM_APP_AGENTID": "1000002", "WECOM_APP_TOUSER": "zhangsan",
           "WECOM_APP_CALLBACK_TOKEN": "cbtoken",
           "WECOM_APP_ENCODING_AES_KEY": AES_KEY,
           "WECOM_API_BASE": f"{capture_server.base}/wecom"}
    adapter = nd.get_adapter("wecom_app")
    r = adapter.create_task(cfg, _task())
    assert r["ok"] and r["approval_mode"] == "callback", r
    sends = [q for q in capture_server.requests
             if q["path"].startswith("/wecom/message/send")]
    body = json.loads(sends[-1]["body"])
    assert body["msgtype"] == "taskcard"
    assert body["taskcard"]["task_id"] == "APR-test0001"
    assert [b["key"] for b in body["taskcard"]["btn"]] == ["approve", "reject"]
    # 回调：用 wechatpy 加密任务卡片点击事件，适配器应验签解密并解析
    from wechatpy.enterprise.crypto import WeChatCrypto
    crypto = WeChatCrypto("cbtoken", AES_KEY, "ww123")
    xml = ("<xml><ToUserName><![CDATA[ww123]]></ToUserName>"
           "<FromUserName><![CDATA[zhangsan]]></FromUserName>"
           "<MsgType><![CDATA[event]]></MsgType>"
           "<Event><![CDATA[taskcard_click]]></Event>"
           "<EventKey><![CDATA[approve]]></EventKey>"
           "<TaskId><![CDATA[APR-test0001]]></TaskId></xml>")
    encrypted = crypto.encrypt_message(xml, "nonce1", "1700000000")
    import xml.etree.ElementTree as ET
    root = ET.fromstring(encrypted)
    sig = root.find("MsgSignature").text
    headers = {"query_msg_signature": sig, "query_timestamp": "1700000000",
               "query_nonce": "nonce1"}
    event = adapter.handle_callback(cfg, headers, encrypted.encode())
    assert event.event_type == "approval_decision"
    assert event.task_id == "APR-test0001" and event.decision == "approve"
    assert event.actor == "zhangsan"
    with pytest.raises(ConnectorError):
        adapter.handle_callback(
            cfg, {**headers, "query_msg_signature": "bad"}, encrypted.encode())


# ---------- QQ ----------

def test_qq_send_keyboard_and_callback():
    seen = {}

    def handler(request):
        url = str(request.url)
        if "getAppAccessToken" in url:
            seen["token_body"] = json.loads(request.content)
            return httpx.Response(200, json={"access_token": "qqtok",
                                             "expires_in": 7200})
        seen["url"] = url
        seen["auth"] = request.headers.get("authorization")
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"id": "m1"})

    nd.set_http_client(_mock_client(handler))
    cfg = {"QQ_BOT_APPID": "102000000", "QQ_BOT_SECRET": "qqsecret",
           "QQ_TARGET_TYPE": "group", "QQ_GROUP_OPENID": "GROUPOPENID"}
    adapter = nd.get_adapter("qq")
    r = adapter.create_task(cfg, _task())
    assert r["ok"] and r["approval_mode"] == "callback", r
    assert seen["token_body"] == {"appId": "102000000",
                                  "clientSecret": "qqsecret"}
    assert seen["auth"] == "QQBot qqtok"
    assert "/v2/groups/GROUPOPENID/messages" in seen["url"]
    buttons = seen["body"]["keyboard"]["content"]["rows"][0]["buttons"]
    assert buttons[0]["action"]["data"] == "cp:APR-test0001:approve"
    # op=13 地址校验签名可被派生公钥验证（独立复算）
    event = adapter.handle_callback(cfg, {}, json.dumps(
        {"op": 13, "d": {"plain_token": "pt123", "event_ts": "1700000000"}}).encode())
    assert event.event_type == "challenge"
    from app.connectors.notify_qq import derive_ed25519_keypair
    pub = derive_ed25519_keypair("qqsecret").public_key()
    pub.verify(bytes.fromhex(event.response["signature"]),
               b"1700000000pt123")
    # INTERACTION_CREATE 验签
    body = json.dumps({"op": 0, "t": "INTERACTION_CREATE", "d": {
        "data": {"resolved": {"button_data": "cp:APR-test0001:reject"}},
        "group_member_openid": "MEMBER1"}}).encode()
    ts = "1700000001"
    sig = derive_ed25519_keypair("qqsecret").sign(ts.encode() + body).hex()
    event = adapter.handle_callback(
        cfg, {"x-signature-ed25519": sig, "x-signature-timestamp": ts}, body)
    assert event.decision == "reject" and event.actor == "MEMBER1"
    with pytest.raises(ConnectorError):
        adapter.handle_callback(
            cfg, {"x-signature-ed25519": sig, "x-signature-timestamp": ts},
            body.replace(b"reject", b"approve"))


# ---------- 通用 Webhook 模板（既有适配器平面） ----------

def test_generic_webhook_template_render():
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"ok": True})

    nd.set_http_client(_mock_client(handler))
    from app.connectors.registry import set_http_client as reg_set
    reg_set(_mock_client(handler))
    cfg = {"GENERIC_WEBHOOK_URL": "http://mock.local/hook",
           "GENERIC_WEBHOOK_TEMPLATE": '{"text": "{{title}}: {{body}}"}'}
    r = nd.get_adapter("generic_webhook").send_message(cfg, _msg())
    assert r["ok"]
    assert seen["body"]["text"].startswith("热点日报: ")
    reg_set(None)
    nd.set_http_client(None)


# ---------- 未配置诚实状态（全平台） ----------

def test_all_platforms_needs_config():
    for adapter in nd.all_adapters():
        r = adapter.send_message({}, _msg())
        assert r["ok"] is False and r["status"] == "needs_config", adapter.platform_id
        assert r["missing"], adapter.platform_id
