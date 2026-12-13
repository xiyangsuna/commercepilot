"""ERP webhook 集成契约测试（FDE 存量系统对接）。

路由尚未由协调者接线进 app.main，故本测试自建 FastAPI app 挂载 router
验证契约；接线后同一组断言对主 app 同样成立。
"""
import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient


@pytest.fixture()
def erp_client(tmp_path, monkeypatch):
    monkeypatch.setenv("COMMERCEPILOT_DB_PATH", str(tmp_path / "erp.db"))
    monkeypatch.setenv("COMMERCEPILOT_CHECKPOINT_PATH", str(tmp_path / "erp-ckpt.db"))
    monkeypatch.delenv("ERP_WEBHOOK_SECRET", raising=False)
    monkeypatch.delenv("ERP_CONCLUSION_WEBHOOK_URL", raising=False)
    from app import db
    from app.integrations import erp_webhook

    erp_webhook._seen_events.clear()
    db.init_db()
    app = FastAPI()
    app.include_router(erp_webhook.router)
    with TestClient(app) as c:
        yield c
    erp_webhook._seen_events.clear()


def test_erp_health(erp_client):
    r = erp_client.get("/api/integrations/erp/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert "order.created" in body["supported_events"]
    assert body["secret_configured"] is False


def test_order_shipped_event_creates_ticket(erp_client):
    r = erp_client.post("/api/integrations/erp/order-event", json={
        "event_id": "evt-001", "event_type": "order.shipped", "order_id": "SO-1001",
    })
    assert r.status_code == 200
    body = r.json()
    assert body["accepted"] is True and body["duplicate"] is False
    assert body["category"] == "order_status"
    assert body["status"] == "pending_approval"  # 人工批准后才发送
    from app import db
    ticket = db.get_ticket(body["ticket_id"])
    assert ticket is not None and ticket["category"] == "order_status"


def test_return_event_maps_to_return_category(erp_client):
    r = erp_client.post("/api/integrations/erp/order-event", json={
        "event_type": "order.return_requested", "order_id": "SO-1002",
        "customer_message": "东西不合适，想退货退款",
    })
    assert r.status_code == 200
    assert r.json()["category"] == "return"


def test_inventory_low_flags_selection_watch(erp_client):
    r = erp_client.post("/api/integrations/erp/order-event", json={
        "event_type": "inventory.low", "order_id": "SO-1003", "sku": "SKU-9", "quantity": 3,
    })
    assert r.status_code == 200
    assert "selection_watch" in r.json()["actions"]


def test_event_validation_rejects_bad_payloads(erp_client):
    # 未知事件类型
    r = erp_client.post("/api/integrations/erp/order-event", json={
        "event_type": "order.exploded", "order_id": "SO-1",
    })
    assert r.status_code == 422
    # 缺 order_id
    r = erp_client.post("/api/integrations/erp/order-event", json={"event_type": "order.created"})
    assert r.status_code == 422
    # 负库存
    r = erp_client.post("/api/integrations/erp/order-event", json={
        "event_type": "inventory.low", "order_id": "SO-2", "quantity": -1,
    })
    assert r.status_code == 422


def test_duplicate_event_id_is_idempotent(erp_client):
    payload = {"event_id": "evt-dup", "event_type": "order.created", "order_id": "SO-2001"}
    first = erp_client.post("/api/integrations/erp/order-event", json=payload).json()
    second = erp_client.post("/api/integrations/erp/order-event", json=payload).json()
    assert second["duplicate"] is True
    assert second["ticket_id"] == first["ticket_id"]
    from app import db
    assert db.ticket_count() == 1


def test_secret_header_enforced_when_configured(erp_client, monkeypatch):
    monkeypatch.setenv("ERP_WEBHOOK_SECRET", "s3cret")
    payload = {"event_type": "order.created", "order_id": "SO-3001"}
    assert erp_client.post("/api/integrations/erp/order-event", json=payload).status_code == 401
    r = erp_client.post("/api/integrations/erp/order-event", json=payload,
                        headers={"X-ERP-Secret": "s3cret"})
    assert r.status_code == 200


def _mock_client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler), base_url="http://erp.local")


def test_push_conclusion_success():
    from app.integrations.erp_webhook import push_conclusion
    seen = {}

    def handler(request):
        seen["json"] = request.read()
        return httpx.Response(200, json={"received": True})

    out = push_conclusion("http://erp.local/hook", {"conclusion": "go"},
                          client=_mock_client(handler), sleep=lambda s: None)
    assert out == {"ok": True, "status_code": 200, "attempts": 1, "error": None}
    assert b"go" in seen["json"]


def test_push_conclusion_retries_on_5xx():
    from app.integrations.erp_webhook import push_conclusion
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        return httpx.Response(500 if calls["n"] < 3 else 200)

    out = push_conclusion("http://erp.local/hook", {"a": 1},
                          client=_mock_client(handler), sleep=lambda s: None)
    assert out["ok"] is True and out["attempts"] == 3


def test_push_conclusion_no_retry_on_4xx():
    from app.integrations.erp_webhook import push_conclusion
    out = push_conclusion("http://erp.local/hook", {"a": 1},
                          client=_mock_client(lambda r: httpx.Response(400)),
                          sleep=lambda s: None)
    assert out["ok"] is False and out["attempts"] == 1 and out["status_code"] == 400


def test_push_conclusion_exhausts_on_transport_error():
    from app.integrations.erp_webhook import push_conclusion

    def handler(request):
        raise httpx.ConnectError("boom", request=request)

    out = push_conclusion("http://erp.local/hook", {"a": 1}, max_retries=3,
                          client=_mock_client(handler), sleep=lambda s: None)
    assert out["ok"] is False and out["attempts"] == 3 and "传输错误" in out["error"]


def test_push_conclusion_endpoint_requires_url(erp_client):
    r = erp_client.post("/api/integrations/erp/push-conclusion", json={"payload": {"a": 1}})
    assert r.status_code == 422
