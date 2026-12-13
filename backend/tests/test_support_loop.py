"""企业级客服闭环测试（P0-5）：状态机/真实 SLA/批量导入/复制发送确认。

main.py 的 approve 端点改造由协调者合并，故本测试以 service 层
approve_ticket 驱动批准，并自建 app 挂载 support_loop 路由验证
导入/复制/确认/解决/SLA 端点契约；接线后同一组断言对主 app 成立。
"""
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

T0 = datetime(2026, 12, 13, 10, 0, tzinfo=timezone.utc)


@pytest.fixture()
def loop_client(tmp_path, monkeypatch):
    monkeypatch.setenv("COMMERCEPILOT_DB_PATH", str(tmp_path / "loop.db"))
    monkeypatch.setenv("COMMERCEPILOT_CHECKPOINT_PATH", str(tmp_path / "loop-ckpt.db"))
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("SUPPORT_EXECUTOR", raising=False)
    monkeypatch.delenv("OLLAMA_MODEL", raising=False)
    from app import db
    from app.integrations import support_loop

    db.init_db()
    app = FastAPI()
    app.include_router(support_loop.router)
    with TestClient(app) as c:
        yield c


def _mins(n):
    return T0 + timedelta(minutes=n)


# ---------------------------------------------------------------- 状态机

def test_full_state_chain_with_real_timestamps(loop_client):
    from app.services.support import (
        approve_ticket, confirm_sent, make_ticket, resolve_ticket)

    t = make_ticket("我的包裹到哪了", order_hint="SO-9001", now=T0)
    assert t["status"] == "pending_approval"
    assert t["first_response_minutes"] is None  # 不再写死假数
    assert t["order_id"] == "SO-9001"

    approved = approve_ticket(t["id"], "sang", now=_mins(5))
    assert approved["status"] == "pending_send"
    assert approved["approved_by"] == "sang"
    assert approved["final_reply"] == approved["draft"]

    sent = confirm_sent(t["id"], "sang", now=_mins(30))
    assert sent["status"] == "sent"
    assert sent["sent_by"] == "sang" and sent["send_channel"] == "manual_copy"
    assert sent["first_response_at"] == _mins(30).isoformat()
    assert sent["first_response_minutes"] == 30.0

    resolved = resolve_ticket(t["id"], "sang", now=_mins(45))
    assert resolved["status"] == "resolved"
    assert resolved["resolved_at"] == _mins(45).isoformat()
    statuses = [h["status"] for h in resolved["status_history"]]
    assert statuses == ["pending_approval", "pending_send", "sent", "resolved"]


def test_state_conflicts(loop_client):
    from app.services.support import (
        SupportConflict, approve_ticket, confirm_sent, make_ticket,
        reject_ticket, resolve_ticket)

    t = make_ticket("想退货退款", now=T0)
    with pytest.raises(SupportConflict):
        confirm_sent(t["id"], "sang", now=_mins(1))  # 未批准不可发送
    with pytest.raises(SupportConflict):
        resolve_ticket(t["id"], "sang", now=_mins(1))  # 未发送不可解决
    approve_ticket(t["id"], "sang", now=_mins(2))
    with pytest.raises(SupportConflict):
        approve_ticket(t["id"], "sang", now=_mins(3))  # 重复批准
    with pytest.raises(SupportConflict):
        reject_ticket(t["id"], "sang", now=_mins(3))  # 已批准不可驳回
    confirm_sent(t["id"], "sang", now=_mins(4))
    with pytest.raises(SupportConflict):
        confirm_sent(t["id"], "sang", now=_mins(5))  # 重复确认


def test_reject_flow(loop_client):
    from app.services.support import make_ticket, reject_ticket

    t = make_ticket("多少钱有货吗", now=T0)
    rejected = reject_ticket(t["id"], "sang", reason="草稿不准确", now=_mins(3))
    assert rejected["status"] == "rejected"
    assert rejected["rejected_by"] == "sang"
    assert rejected["rejected_at"] == _mins(3).isoformat()


def test_legacy_approved_status_is_pending_send(loop_client):
    from app import db
    from app.services.support import confirm_sent, get_copy_text, make_ticket

    t = make_ticket("地址写错了帮我改地址", now=T0)
    t["status"] = "approved"  # 旧版 approve 落的状态
    t["approved_by"] = "sang"
    db.save_ticket(t)
    payload = get_copy_text(t["id"])
    assert payload["status"] == "pending_send"
    sent = confirm_sent(t["id"], "sang", now=_mins(10))
    assert sent["status"] == "sent"


# ---------------------------------------------------------------- 复制发送

def test_copy_text_and_confirm_via_router(loop_client):
    from app.services.support import approve_ticket, make_ticket

    t = make_ticket("包裹到哪了", order_hint="SO-7001", now=T0)
    r = loop_client.get(f"/api/support/tickets/{t['id']}/copy-text")
    assert r.status_code == 409  # 未批准不可取发送文本

    approve_ticket(t["id"], "sang", final_text="您好，包裹已在派送中，请留意签收。",
                   now=_mins(2))
    r = loop_client.get(f"/api/support/tickets/{t['id']}/copy-text")
    assert r.status_code == 200
    body = r.json()
    assert body["copy_text"] == "您好，包裹已在派送中，请留意签收。"
    assert body["channel"] == "manual_copy" and body["requires_manual_send"] is True
    assert body["order_id"] == "SO-7001"

    r = loop_client.post(f"/api/support/tickets/{t['id']}/confirm-sent",
                         json={"sender": "sang"})
    assert r.status_code == 200 and r.json()["status"] == "sent"
    assert r.json()["sent_by"] == "sang" and r.json()["sent_at"]

    r = loop_client.post(f"/api/support/tickets/{t['id']}/resolve",
                         json={"resolver": "sang"})
    assert r.status_code == 200 and r.json()["status"] == "resolved"

    channels = loop_client.get("/api/support/channels").json()["channels"]
    assert channels[0]["name"] == "manual_copy" and channels[0]["default"] is True


def test_copy_text_not_found(loop_client):
    assert loop_client.get("/api/support/tickets/TKT-nope/copy-text").status_code == 404


# ---------------------------------------------------------------- 真实 SLA

def test_sla_real_calculation_excludes_demo(loop_client):
    from app.services.support import (
        approve_ticket, confirm_sent, make_ticket, resolve_ticket, sla)

    fast = make_ticket("包裹到哪了", now=T0)
    approve_ticket(fast["id"], "sang", now=_mins(5))
    confirm_sent(fast["id"], "sang", now=_mins(30))
    resolve_ticket(fast["id"], "sang", now=_mins(50))

    slow = make_ticket("想退货", now=T0)
    approve_ticket(slow["id"], "sang", now=_mins(10))
    confirm_sent(slow["id"], "sang", now=_mins(90))  # 首响 90 分钟 > 60 超时

    waiting = make_ticket("我要投诉太差了", now=T0)  # 未响应，统计时已等待 120 分钟

    from app import db
    stats = sla(db.list_tickets(), now=_mins(120))
    assert stats["real_total"] == 3 and stats["demo_total"] == 0
    assert stats["avg_first_response_minutes"] == 60.0  # (30+90)/2
    assert stats["timeout_count"] == 2  # slow 超时 + waiting 未响应超时
    assert stats["avg_resolution_minutes"] == 50.0
    assert stats["resolved_count"] == 1
    assert stats["pending_send_count"] == 0
    assert stats["sent_count"] == 2
    assert waiting["status"] == "pending_approval"


def test_sla_demo_tickets_separate_caliber(loop_client):
    from app import db
    from app.services.support import make_ticket, seed_tickets, sla

    seed_tickets()
    make_ticket("包裹到哪了", now=T0)
    stats = sla(db.list_tickets(), now=_mins(10))
    assert stats["demo_total"] >= 8
    assert stats["real_total"] == 1
    assert stats["total"] == 1  # 真实口径不含演示
    assert stats["demo"]["total"] == stats["demo_total"]


def test_sla_endpoint(loop_client):
    r = loop_client.get("/api/support/sla")
    assert r.status_code == 200
    body = r.json()
    for key in ("avg_first_response_minutes", "timeout_count", "real_total",
                "avg_resolution_minutes", "demo"):
        assert key in body


# ---------------------------------------------------------------- 批量导入

def test_import_plain_text_with_order_pipe(loop_client):
    text = "我的包裹到哪了 | SO-1001\n想退货退款 | SO-1002\n多少钱有货吗"
    r = loop_client.post("/api/support/import", json={"text": text})
    assert r.status_code == 200
    body = r.json()
    assert body["success_count"] == 3 and body["failure_count"] == 0
    cats = [c["category"] for c in body["created"]]
    assert cats == ["order_status", "return", "pre_sale"]
    assert body["created"][0]["order_id"] == "SO-1001"
    assert all(c["status"] == "pending_approval" for c in body["created"])


def test_import_csv_with_bad_row(loop_client):
    text = ("message,order_id\n"
            "包裹到哪了,SO-2001\n"
            ",SO-2002\n"
            "地址写错了帮我改地址,SO-2003\n")
    r = loop_client.post("/api/support/import", json={"text": text})
    body = r.json()
    assert body["success_count"] == 2 and body["failure_count"] == 1
    assert body["failures"][0]["line"] == 3
    assert "为空" in body["failures"][0]["reason"]


def test_import_records_and_order_extraction(loop_client):
    r = loop_client.post("/api/support/import", json={"records": [
        {"text": "订单号：SO-3001 的包裹到哪了"},
        {"message": "我要投诉，太差了", "order_id": "SO-3002"},
        {"text": ""},
        "not-a-dict",
    ]})
    body = r.json()
    assert body["success_count"] == 2 and body["failure_count"] == 2
    assert body["created"][0]["order_id"] == "SO-3001"
    assert body["created"][1]["category"] == "complaint"


def test_import_requires_payload(loop_client):
    assert loop_client.post("/api/support/import", json={}).status_code == 422


# ---------------------------------------------------------------- 草稿质量

class _FakeLLM:
    name = "fake-llm"

    def __init__(self, draft):
        self._draft = draft

    def generate_draft(self, text, category=None, policy_ids=None):
        return {"draft": self._draft, "executor": "fake-llm"}


def test_draft_template_fallback_without_llm(loop_client):
    from app.services.support import make_ticket

    t = make_ticket("包裹到哪了", now=T0)
    assert t["draft_source"] == "template"
    assert "POL-SHIP-01" in t["draft"]


def test_draft_llm_used_when_available(loop_client):
    from app.services.support import make_ticket

    t = make_ticket("包裹到哪了", now=T0,
                    executor=_FakeLLM("您好，您的包裹正在运输中，预计明日送达。"))
    assert t["draft_source"] == "fake-llm"
    assert t["draft"] == "您好，您的包裹正在运输中，预计明日送达。"
    assert t["guardrail_tripped"] is False


def test_draft_llm_overpromise_downgraded_by_guardrail(loop_client):
    from app.services.support import DRAFTS, make_ticket

    t = make_ticket("想退货", now=T0,
                    executor=_FakeLLM("亲，我们保证退款并双倍赔偿，订单 ORD-FAKE99 立即处理。"))
    assert t["guardrail_tripped"] is True
    assert t["draft"] == DRAFTS["return"]
    assert t["draft_source"] == "template"
    assert t["guardrail_reasons"]


def test_draft_executor_error_falls_back(loop_client):
    from app.services.support import make_ticket

    class Boom:
        name = "boom"

        def generate_draft(self, text, category=None, policy_ids=None):
            raise RuntimeError("llm down")

    t = make_ticket("包裹到哪了", now=T0, executor=Boom())
    assert t["draft_source"] == "template"
    assert "executor_error" in t["executor_note"]


# ---------------------------------------------------------------- 证据样本

def test_evidence_full_loop_sample(loop_client):
    """证据：导入 3 条 → 草稿 → 批准 → 待发送 → 复制 → 确认发送 → SLA。"""
    from app import db
    from app.services.support import approve_ticket, sla

    text = "我的包裹到哪了 | SO-8001\n收到货想退货退款 | SO-8002\n多少钱有货吗 | SO-8003"
    report = loop_client.post("/api/support/import", json={"text": text}).json()
    assert report["success_count"] == 3

    first = report["created"][0]
    ticket = db.get_ticket(first["ticket_id"])
    assert ticket["draft"] and ticket["draft_source"] == "template"

    approved = approve_ticket(first["ticket_id"], "sang", now=_mins(6))
    assert approved["status"] == "pending_send"

    copy_payload = loop_client.get(
        f"/api/support/tickets/{first['ticket_id']}/copy-text").json()
    assert copy_payload["copy_text"] == approved["final_reply"]

    sent = loop_client.post(
        f"/api/support/tickets/{first['ticket_id']}/confirm-sent",
        json={"sender": "sang"}).json()
    assert sent["status"] == "sent" and sent["sent_at"]

    stats = sla(db.list_tickets(), now=_mins(40))
    assert stats["real_total"] == 3
    assert stats["responded_count"] == 1
    assert stats["pending_approval_count"] == 2
