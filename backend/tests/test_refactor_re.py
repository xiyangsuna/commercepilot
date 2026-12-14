"""refactor-re 测试：售后聚合/decide 流转、买家画像、会话时间线、政策名。

独立临时 DB（tmp_path），不依赖 main.py 路由注册：自建 FastAPI 应用
挂载 aftersale_router 与 support_deep_router 验证 HTTP 层。
"""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("COMMERCEPILOT_DB_PATH", str(tmp_path / "test.db"))
    monkeypatch.setenv("COMMERCEPILOT_CHECKPOINT_PATH", str(tmp_path / "ckpt.db"))
    monkeypatch.setenv("BACKUP_ENABLED", "0")
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "0")
    monkeypatch.setenv("SHOPME_OFFLINE", "1")
    from app import db
    db.init_db()
    from app.services import orders as orders_svc
    orders_svc.ensure_orders_schema()
    yield
    db.init_db()


@pytest.fixture()
def client(env):
    from app.services.aftersale_router import router as aftersale_router
    from app.services.support_deep_router import router as deep_router
    app = FastAPI()
    app.include_router(aftersale_router)
    app.include_router(deep_router)
    return TestClient(app)


def _make_order(order_no="NO-1001", buyer="买家小王", amount=99.0,
                status="refunding", product="座椅缝隙收纳盒"):
    from app.services import orders as orders_svc
    order = orders_svc.create_order({
        "order_no": order_no, "platform": "taobao",
        "product_name": product, "quantity": 1, "amount": amount,
        "buyer_nick": buyer, "status": "pending_ship",
        "ordered_at": "2026-12-10T10:00:00+00:00",
    })
    if status == "refunding":
        orders_svc.change_status(order["id"], "refunding", source="import",
                                 note="买家申请退款")
    elif status == "shipped":
        orders_svc.ship_order(order["id"], "顺丰", "SF123456")
    return orders_svc.get_order(order["id"])


def _make_ticket(text, order_hint=None, **kw):
    from app.services import support
    return support.make_ticket(text, order_hint=order_hint, **kw)


# ---------------------------------------------------------------- 售后聚合

def test_aftersale_aggregation_stages_and_views(client):
    _make_order("NO-1001", status="refunding")                      # 纯退款
    o2 = _make_order("NO-1002", status="refunding")
    _make_ticket("收到货不合适，想退货退款", order_hint="NO-1002")   # 协商中
    _make_order("NO-1003", status="shipped")
    _make_ticket("质量有问题，要退货", order_hint="NO-1003")         # 协商中（已发货退货）
    _make_ticket("想退款，还没收到货")                               # 未关联工单件
    _make_order("NO-1004", status="pending_ship")                    # 非售后，不出现

    r = client.get("/api/aftersale")
    assert r.status_code == 200, r.text
    body = r.json()
    by_no = {c["order_no"]: c for c in body["items"]}
    assert by_no["NO-1001"]["stage"] == "refund"
    assert by_no["NO-1002"]["stage"] == "negotiating"
    assert by_no["NO-1002"]["ticket_count"] == 1
    assert by_no["NO-1003"]["stage"] == "negotiating"
    assert "NO-1004" not in by_no
    ticket_cases = [c for c in body["items"] if c["kind"] == "ticket"]
    assert len(ticket_cases) == 1 and ticket_cases[0]["stage"] == "negotiating"
    assert body["views"]["all"] == 4
    assert body["views"]["refund"] == 1
    assert body["views"]["negotiating"] == 3
    # 无凭证明示
    assert by_no["NO-1001"]["has_evidence"] is False
    assert by_no["NO-1001"]["evidence_note"] == "买家未上传凭证"
    # 阶段筛选
    r2 = client.get("/api/aftersale", params={"stage": "refund"})
    assert [c["order_no"] for c in r2.json()["items"]] == ["NO-1001"]
    # 关键词筛选
    r3 = client.get("/api/aftersale", params={"keyword": "NO-1002"})
    assert r3.json()["total"] == 1


def test_aftersale_return_stage_by_reason(client):
    from app.services import orders as orders_svc
    order = _make_order("NO-2001", status="refunding")
    orders_svc.tag_order_reason(order["id"], "quality")
    body = client.get("/api/aftersale").json()
    case = body["items"][0]
    assert case["stage"] == "return"
    assert case["reason_label"] == "质量问题"
    assert body["views"]["return"] == 1


def test_aftersale_detail_timeline(client):
    order = _make_order("NO-3001", status="refunding")
    t = _make_ticket("想退货退款，尺码不合", order_hint="NO-3001")
    r = client.get(f"/api/aftersale/order:{order['id']}")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["order"]["order_no"] == "NO-3001"
    kinds = [e["kind"] for e in body["timeline"]]
    assert "order_status" in kinds and "buyer_request" in kinds
    assert "agree" in body["available_actions"]
    assert "reject" in body["available_actions"]
    assert "transfer" in body["available_actions"]
    assert client.get("/api/aftersale/order:99999").status_code == 404


# ---------------------------------------------------------------- decide 流转

def test_decide_agree_refund_flow(client):
    from app.services import orders as orders_svc
    order = _make_order("NO-4001", status="refunding")
    r = client.post(f"/api/aftersale/order:{order['id']}/decide",
                    json={"decision": "agree", "note": "同意退款"})
    assert r.status_code == 200, r.text
    assert r.json()["order_status"] == "refunded"
    detail = orders_svc.get_order(order["id"])
    assert detail["status"] == "refunded"
    notes = [log["note"] for log in detail["status_log"]]
    assert any("售后同意退款" in n for n in notes)
    # 重复同意 → 409
    r2 = client.post(f"/api/aftersale/order:{order['id']}/decide",
                     json={"decision": "agree"})
    assert r2.status_code == 409


def test_decide_reject_returns_to_pre_refund(client):
    from app.services import orders as orders_svc
    order = _make_order("NO-4002", status="shipped")
    orders_svc.change_status(order["id"], "refunding", source="import",
                             note="买家申请退款")
    r = client.post(f"/api/aftersale/order:{order['id']}/decide",
                    json={"decision": "reject", "note": "已超退货期"})
    assert r.status_code == 200, r.text
    assert r.json()["order_status"] == "shipped"
    detail = orders_svc.get_order(order["id"])
    assert any("售后拒绝退款" in log["note"] for log in detail["status_log"])
    # 已不在退款中 → 售后件消失，decide 404
    r2 = client.post(f"/api/aftersale/order:{order['id']}/decide",
                     json={"decision": "reject"})
    assert r2.status_code == 404


def test_decide_agree_shipped_return_two_step(client):
    from app.services import orders as orders_svc
    order = _make_order("NO-4003", status="shipped")
    _make_ticket("要退货，质量问题", order_hint="NO-4003")
    r = client.post(f"/api/aftersale/order:{order['id']}/decide",
                    json={"decision": "agree"})
    assert r.status_code == 200, r.text
    assert orders_svc.get_order(order["id"])["status"] == "refunded"


def test_decide_transfer_creates_ticket(client):
    from app import db
    order = _make_order("NO-4004", status="refunding")
    r = client.post(f"/api/aftersale/order:{order['id']}/decide",
                    json={"decision": "transfer"})
    assert r.status_code == 200, r.text
    tid = r.json()["ticket_id"]
    ticket = db.get_ticket(tid)
    assert ticket["order_id"] == "NO-4004"
    assert ticket["category"] == "return"
    # 已有关联工单时再次转客服不重复建单
    r2 = client.post(f"/api/aftersale/order:{order['id']}/decide",
                     json={"decision": "transfer"})
    assert r2.json()["ticket_id"] == tid


def test_decide_ticket_case(client):
    t = _make_ticket("想退款，买错了")
    r = client.post(f"/api/aftersale/ticket:{t['id']}/decide",
                    json={"decision": "agree"})
    assert r.status_code == 200, r.text
    assert r.json()["ticket_status"] == "pending_send"
    t2 = _make_ticket("要退货退款")
    r2 = client.post(f"/api/aftersale/ticket:{t2['id']}/decide",
                     json={"decision": "reject", "note": "不符合退货条件"})
    assert r2.json()["ticket_status"] == "rejected"
    r3 = client.post(f"/api/aftersale/ticket:{t2['id']}/decide",
                     json={"decision": "bad"})
    assert r3.status_code == 422


# ---------------------------------------------------------------- 政策名/画像/时间线

def test_draft_uses_policy_name_not_id(env):
    t = _make_ticket("收到货不合适，想退货退款")
    assert "POL-" not in t["draft"]
    assert "七天无理由退货" in t["draft"]
    from app.services.support import policy_names_for
    assert policy_names_for(t) == ["七天无理由退货"]


def test_buyer_profile_aggregation(client):
    _make_order("NO-5001", buyer="买家小王", amount=120.0, status="refunding")
    _make_order("NO-5002", buyer="买家小王", amount=80.0, status="shipped")
    _make_order("NO-5003", buyer="其他买家", amount=50.0, status="shipped")
    t = _make_ticket("我的包裹到哪了", order_hint="NO-5001")
    _make_ticket("我要投诉，太差了", order_hint="NO-5002")
    r = client.get(f"/api/support/deep/tickets/{t['id']}/buyer-profile")
    assert r.status_code == 200, r.text
    p = r.json()
    assert p["identified"] is True
    # 订单域默认脱敏买家昵称（买***），画像按脱敏标识聚合，不还原原文。
    assert p["buyer_label"] == "买***"
    assert p["order_count"] == 2
    assert p["total_amount"] == 200.0
    assert p["level_label"] == "复购客户"
    kinds = {f["kind"] for f in p["risk_flags"]}
    assert "refunding_orders" in kinds and "complaints" in kinds
    assert p["recent_consultations"]


def test_buyer_profile_unidentified(client):
    t = _make_ticket("有货吗，多少钱")
    p = client.get(f"/api/support/deep/tickets/{t['id']}/buyer-profile").json()
    assert p["identified"] is False
    assert p["order_count"] is None
    assert p["missing_reason"]


def test_timeline_send_receipt_and_buyer_reply(client):
    from app.services import support
    _make_order("NO-6001", status="shipped")
    t = _make_ticket("包裹到哪了", order_hint="NO-6001")
    support.approve_ticket(t["id"], "运营负责人")
    support.confirm_sent(t["id"], "运营负责人", channel="manual_copy")
    _make_ticket("还是没收到，帮我催一下", order_hint="NO-6001")
    r = client.get(f"/api/support/deep/tickets/{t['id']}/timeline")
    assert r.status_code == 200, r.text
    body = r.json()
    kinds = [e["kind"] for e in body["events"]]
    assert "approved" in kinds and "send_receipt" in kinds
    assert "buyer_reply" in kinds
    assert body["buyer_reply_count"] == 1


def test_overview_count_bar(client):
    from app.services import support
    support.seed_tickets()
    t = _make_ticket("包裹到哪了")
    support.approve_ticket(t["id"], "运营负责人")
    support.confirm_sent(t["id"], "运营负责人")
    body = client.get("/api/support/deep/overview").json()
    assert body["sent_count"] == 1
    assert body["pending_approval_count"] == 0
    assert body["demo_pending_count"] > 0  # 示例工单单独口径
