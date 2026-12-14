"""事件总线/配置中心/推送规则/重试队列/路由端点测试（deep2-notify）。"""
import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.connectors import approvals, notify_dispatch as nd, notify_store
from app.connectors.connector_base import OutboundMessage
from tests.test_notify_platforms import NOTIFY_ENVS


@pytest.fixture(autouse=True)
def _clean(monkeypatch, tmp_path):
    monkeypatch.setenv("COMMERCEPILOT_DB_PATH", str(tmp_path / "test.db"))
    from app import db
    db.init_db()
    notify_store.reset_store_schema_flag()
    for k in NOTIFY_ENVS:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    nd.reset_adapters()
    nd.set_http_client(None)
    nd.set_smtp_factory(None)
    approvals.reset_approvals()
    yield
    nd.set_http_client(None)
    nd.set_smtp_factory(None)
    nd.reset_adapters()
    approvals.reset_approvals()


def _mock_client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler),
                        base_url="http://mock.local")


def _telegram_ok(request):
    return httpx.Response(200, json={"ok": True, "result": {"message_id": 1}})


def _configure_telegram():
    notify_store.save_platform_config("telegram", {
        "TELEGRAM_BOT_TOKEN": "123:abc", "TELEGRAM_CHAT_ID": "-1001",
        "TELEGRAM_WEBHOOK_SECRET": "tg-secret"})


# ---------- 配置中心：加密/脱敏/优先级 ----------

def test_config_enc_and_masked(tmp_path):
    notify_store.save_platform_config("slack", {
        "SLACK_WEBHOOK_URL": "https://hooks.slack.com/services/T/B/SECRET9999",
        "SLACK_SIGNING_SECRET": "signing-secret-value"})
    status = nd.platform_status("slack")
    assert status["configured"] is True
    shown = status["config"]["SLACK_WEBHOOK_URL"]["value"]
    assert "SECRET9999" not in shown and shown.endswith("9999")
    assert status["config"]["SLACK_SIGNING_SECRET"]["value"] == "••••alue"
    # 落库不落明文密钥（SQLite 查文件字节；PG 查存储行）
    from app.config import db_path, is_postgres
    if is_postgres():
        from app import db as _db
        c = _db.conn()
        rows = c.execute(
            "SELECT config_enc FROM notify_platform_config "
            "WHERE platform='slack'").fetchall()
        c.close()
        blob = " ".join(str(r[0]) for r in rows)
        assert "SECRET9999" not in blob and "signing-secret-value" not in blob
    else:
        raw = open(db_path(), "rb").read()
        assert b"SECRET9999" not in raw and b"signing-secret-value" not in raw
    # 脱敏占位回传不覆盖真实值
    notify_store.save_platform_config("slack", {
        "SLACK_WEBHOOK_URL": shown, "SLACK_SIGNING_SECRET": "••••alue"})
    cfg, _en, _src = notify_store.resolve_config(
        "slack", nd.get_adapter("slack").config_fields())
    assert cfg["SLACK_WEBHOOK_URL"].endswith("SECRET9999")
    assert cfg["SLACK_SIGNING_SECRET"] == "signing-secret-value"


def test_config_store_overrides_env(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "env-token")
    notify_store.save_platform_config("telegram", {
        "TELEGRAM_BOT_TOKEN": "store-token", "TELEGRAM_CHAT_ID": "1"})
    cfg, _en, sources = notify_store.resolve_config(
        "telegram", nd.get_adapter("telegram").config_fields())
    assert cfg["TELEGRAM_BOT_TOKEN"] == "store-token"
    assert sources["TELEGRAM_BOT_TOKEN"] == "store"


def test_disabled_platform_skipped_honestly():
    _configure_telegram()
    notify_store.save_platform_config("telegram", {}, enabled=False)
    nd.set_http_client(_mock_client(_telegram_ok))
    out = nd.publish_event("alert", OutboundMessage(title="告警", body="x"),
                           platforms=["telegram"])
    r = out["results"]["telegram"]
    assert r["ok"] is False and r["status"] == "disabled"
    deliveries = notify_store.list_deliveries(platform="telegram")
    assert deliveries[0]["status"] == "skipped"
    assert "停用" in deliveries[0]["last_error_zh"]


# ---------- 推送规则 ----------

def test_push_rules_restrict_targets():
    _configure_telegram()
    notify_store.save_rules({"hotspot_daily": {"platforms": ["telegram"],
                                               "enabled": True}})
    nd.set_http_client(_mock_client(_telegram_ok))
    out = nd.publish_event("hotspot_daily",
                           OutboundMessage(title="日报", body="x"))
    assert list(out["results"].keys()) == ["telegram"]
    assert out["sent_to"] == ["telegram"]
    deliveries = notify_store.list_deliveries()
    assert {d["platform"] for d in deliveries} == {"telegram"}
    assert deliveries[0]["status"] == "sent"


def test_push_rules_disabled_event():
    notify_store.save_rules({"alert": {"platforms": None, "enabled": False}})
    out = nd.publish_event("alert", OutboundMessage(title="a"))
    assert out["results"] == {} and out["any_sent"] is False


# ---------- 重试队列 ----------

def test_retry_queue_backoff_then_success():
    _configure_telegram()
    calls = {"n": 0}

    def flaky(request):
        calls["n"] += 1
        if calls["n"] <= 2:   # 首轮尝试内 post_json 重试 2 次均 500
            return httpx.Response(500, json={"ok": False})
        return httpx.Response(200, json={"ok": True,
                                         "result": {"message_id": 3}})

    nd.set_http_client(_mock_client(flaky))
    out = nd.publish_event("alert", OutboundMessage(title="告警", body="x"),
                           platforms=["telegram"])
    did = out["deliveries"]["telegram"]
    d = notify_store.get_delivery(did)
    assert d["status"] == "retry_wait" and d["attempts"] == 1
    assert d["category_zh"] and d["last_error_zh"]
    assert d["next_retry_at"]
    # 未到期不重试
    assert nd.run_due_retries()["retried"] == 0
    # 到期重试成功
    future = datetime.now(timezone.utc) + timedelta(minutes=10)
    out2 = nd.run_due_retries(now=future)
    assert out2["retried"] == 1 and out2["items"][0]["ok"] is True
    d = notify_store.get_delivery(did)
    assert d["status"] == "sent" and d["attempts"] == 2


def test_retry_queue_dead_after_max_attempts():
    _configure_telegram()

    def always_500(request):
        return httpx.Response(500, json={"ok": False})

    nd.set_http_client(_mock_client(always_500))
    out = nd.publish_event("alert", OutboundMessage(title="告警"),
                           platforms=["telegram"])
    did = out["deliveries"]["telegram"]
    for i in range(6):
        future = datetime.now(timezone.utc) + timedelta(hours=i + 1)
        nd.run_due_retries(now=future)
    d = notify_store.get_delivery(did)
    assert d["status"] == "dead" and d["attempts"] == d["max_attempts"] == 5


def test_non_retryable_failure_goes_dead():
    _configure_telegram()

    def bad_request(request):
        return httpx.Response(400, json={"ok": False, "error_code": 400,
                                         "description": "chat not found"})

    nd.set_http_client(_mock_client(bad_request))
    out = nd.publish_event("alert", OutboundMessage(title="告警"),
                           platforms=["telegram"])
    d = notify_store.get_delivery(out["deliveries"]["telegram"])
    assert d["status"] == "dead" and d["attempts"] == 1
    assert "chat not found" in d["last_error_zh"]


# ---------- 审批全链路：发卡→回调→状态机 ----------

def test_approval_full_chain_telegram(monkeypatch):
    _configure_telegram()
    monkeypatch.setenv("CONNECTOR_APPROVAL_SECRET", "approval-secret")
    nd.set_http_client(_mock_client(_telegram_ok))
    req = approvals.create_approval("custom", "REF-1", "测试审批", "摘要")
    approvals.send_approval_cards(req, platforms=["telegram"],
                                  callback_base_url="http://h")
    assert "telegram" in req.sent_to
    body = json.dumps({"callback_query": {
        "data": f"cp:{req.id}:approve", "from": {"username": "ops"}}}).encode()
    result = nd.handle_inbound(
        "telegram", {"x-telegram-bot-api-secret-token": "tg-secret"}, body)
    assert result["handled"] is True
    decided = approvals.get_approval(req.id)
    assert decided.status == "approved" and decided.decided_by == "ops"
    # 重复决策冲突
    from app.connectors.base import ConnectorError
    with pytest.raises(ConnectorError):
        nd.handle_inbound(
            "telegram", {"x-telegram-bot-api-secret-token": "tg-secret"}, body)
    inbound = notify_store.list_inbound()
    assert inbound and inbound[0]["decision"] == "approve"


def test_hotspot_daily_via_service_broadcast():
    _configure_telegram()
    nd.set_http_client(_mock_client(_telegram_ok))
    from app.connectors import service
    out = service.push_hotspot_daily(
        {"date": "2026-12-14",
         "hotspots": [{"title": "新能源车补贴", "heat": 98}]},
        platforms=["telegram"])
    assert "telegram" in out["sent_to"]
    assert out["results"]["telegram"]["ok"] is True


# ---------- 路由端点 ----------

@pytest.fixture()
def client(monkeypatch):
    import app.auth as auth
    monkeypatch.setattr(auth, "auth_enabled", lambda: False)
    from app.connectors.notify_router import router
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def test_router_platforms_config_test_flow(client):
    nd.set_http_client(_mock_client(_telegram_ok))
    r = client.get("/api/notify/platforms")
    assert r.status_code == 200
    platforms = {p["platform"]: p for p in r.json()["platforms"]}
    assert len(platforms) == 13
    assert platforms["telegram"]["status"] == "needs_config"
    assert platforms["slack"]["borrow"]["license"] == "MIT"
    r = client.put("/api/notify/platforms/telegram/config", json={
        "config": {"TELEGRAM_BOT_TOKEN": "123:abc", "TELEGRAM_CHAT_ID": "-1"},
        "enabled": True})
    assert r.status_code == 200
    assert r.json()["configured"] is True
    assert "123:abc" not in json.dumps(r.json())
    r = client.post("/api/notify/platforms/telegram/test")
    assert r.status_code == 200 and r.json()["ok"] is True
    r = client.get("/api/notify/deliveries")
    assert r.json()["items"][0]["status"] == "sent"
    r = client.put("/api/notify/rules", json={
        "rules": {"alert": {"platforms": ["telegram"], "enabled": True}}})
    assert r.json()["rules"]["alert"]["platforms"] == ["telegram"]
    r = client.post("/api/notify/events/alert", json={
        "title": "库存告警", "body": "SKU-1 库存不足"})
    assert r.json()["sent_to"] == ["telegram"]


def test_router_callback_forged_rejected(client):
    _configure_telegram()
    body = {"callback_query": {"data": "cp:APR-x:approve",
                               "from": {"username": "ops"}}}
    r = client.post("/api/notify/callback/telegram", json=body,
                    headers={"X-Telegram-Bot-Api-Secret-Token": "wrong"})
    assert r.status_code == 401


def test_router_whatsapp_verify(client):
    notify_store.save_platform_config("whatsapp", {
        "WHATSAPP_PHONE_NUMBER_ID": "1", "WHATSAPP_ACCESS_TOKEN": "t",
        "WHATSAPP_RECIPIENT": "8613800000000",
        "WHATSAPP_VERIFY_TOKEN": "verify-me"})
    r = client.get("/api/notify/callback/whatsapp", params={
        "hub.mode": "subscribe", "hub.verify_token": "verify-me",
        "hub.challenge": "99"})
    assert r.status_code == 200 and r.text == "99"
    r = client.get("/api/notify/callback/whatsapp", params={
        "hub.mode": "subscribe", "hub.verify_token": "bad",
        "hub.challenge": "99"})
    assert r.status_code == 401
