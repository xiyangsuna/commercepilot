"""客服深化（模块 C）测试：政策库/版本、相似复用、批量审批、SLA 升级、回填统计。

support_deep_router 尚未由协调者注册进 main.py 时，本文件把路由
挂到 app 上（幂等），与合并后口径一致。
"""
from datetime import datetime, timedelta, timezone

T0 = datetime(2026, 1, 1, 9, 0, tzinfo=timezone.utc)


def _ensure_router():
    from app.main import app
    paths = {getattr(r, "path", "") for r in app.routes}
    if "/api/support/policies" not in paths:
        from app.services.support_deep_router import router
        app.include_router(router)


def _make_sent(text, now=T0):
    from app.services.support import approve_ticket, confirm_sent, make_ticket
    t = make_ticket(text, now=now)
    approve_ticket(t["id"], "admin", now=now + timedelta(minutes=5))
    confirm_sent(t["id"], "admin", now=now + timedelta(minutes=10))
    from app import db
    return db.get_ticket(t["id"])


# ---------------------------------------------------------------- 政策库

def test_policy_seed_v1_and_ticket_version(client):
    _ensure_router()
    r = client.get("/api/support/policies")
    assert r.status_code == 200
    items = {p["id"]: p for p in r.json()["items"]}
    assert items["POL-RETURN-01"]["version"] == 1
    assert items["POL-RETURN-01"]["category"] == "return"

    from app.services.support import DRAFTS, make_ticket
    t = make_ticket("收到货想退货退款", now=T0)
    assert t["policy_version"] == 1
    assert t["policy_refs"][0]["id"] == "POL-RETURN-01"
    assert t["policy_refs"][0]["version"] == 1
    # v1 渲染与历史模板逐字一致（既有口径不破）
    assert t["draft"] == DRAFTS["return"]


def test_policy_update_bumps_version_and_new_ticket_uses_it(client):
    _ensure_router()
    r = client.put("/api/support/policies/POL-RETURN-01", json={
        "text": "签收后 15 天内可申请无理由退货，退款原路返回",
        "change_note": "退货期延长至 15 天"})
    assert r.status_code == 200, r.text
    assert r.json()["version"] == 2
    assert r.json()["updated_by"] == "admin"

    v = client.get("/api/support/policies/POL-RETURN-01/versions")
    assert v.status_code == 200
    versions = v.json()["items"]
    assert [x["version"] for x in versions] == [2, 1]
    assert "15 天" in versions[0]["text"]
    assert versions[1]["changed_by"] == "system_seed"

    from app.services.support import make_ticket
    t = make_ticket("想退货退款", now=T0)
    assert t["policy_version"] == 2
    assert "15 天" in t["draft"] and "七天无理由退货" in t["draft"]

    # 无变化更新被拒，不生成新版本
    again = client.put("/api/support/policies/POL-RETURN-01", json={
        "text": "签收后 15 天内可申请无理由退货，退款原路返回"})
    assert again.status_code == 422

    # 经 triage 入口（main 传历史模板 draft_override）建单也引用新政策文本
    tri = client.post("/api/support/triage", json={"text": "刚收到货想退货退款"})
    assert tri.status_code == 200
    # 注：triage 响应草稿由 main 生成（协调者合并时应改返回工单草稿）；
    # 工单落库草稿必须引用新政策文本。
    detail = client.get(
        f"/api/support/deep/tickets/{tri.json()['ticket_id']}").json()
    assert detail["policy_version"] == 2
    assert "15 天" in detail["draft"] and "七天无理由退货" in detail["draft"]


def test_policy_crud_create_delete(client):
    _ensure_router()
    r = client.post("/api/support/policies", json={
        "id": "POL-RETURN-02", "category": "return", "title": "大件退货",
        "text": "大件商品退货需预约上门取件"})
    assert r.status_code == 200, r.text
    assert r.json()["version"] == 1

    dup = client.post("/api/support/policies", json={
        "id": "POL-RETURN-02", "category": "return", "title": "x", "text": "y"})
    assert dup.status_code == 409

    bad = client.post("/api/support/policies", json={
        "category": "nope", "title": "x", "text": "y"})
    assert bad.status_code == 422

    d = client.delete("/api/support/policies/POL-RETURN-02")
    assert d.status_code == 200 and d.json()["deleted"] is True
    listed = client.get("/api/support/policies").json()["items"]
    assert all(p["id"] != "POL-RETURN-02" for p in listed)
    # 版本历史保留可追溯
    v = client.get("/api/support/policies/POL-RETURN-02/versions")
    assert v.status_code == 200 and v.json()["total"] == 1
    assert client.delete("/api/support/policies/POL-RETURN-02").status_code == 404


def test_policy_admin_only(operator_client):
    _ensure_router()
    assert operator_client.get("/api/support/policies").status_code == 403
    r = operator_client.post("/api/support/policies", json={
        "category": "return", "title": "x", "text": "y"})
    assert r.status_code == 403
    r = operator_client.put("/api/support/policies/POL-RETURN-01",
                            json={"text": "改"})
    assert r.status_code == 403
    # 运营端 deep 接口 operator 可用
    assert operator_client.get("/api/support/deep/overview").status_code == 200


# ---------------------------------------------------------------- 相似复用

def test_similar_recommendation_and_reuse(client):
    _ensure_router()
    src = _make_sent("我的包裹到哪了？下单三天了还没动静，物流一直不更新")
    from app.services.support import make_ticket
    t = make_ticket("包裹到哪了，下单三天了物流还没动静", now=T0)
    r = client.get(f"/api/support/deep/tickets/{t['id']}/similar")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["recommendations"], body
    top = body["recommendations"][0]
    assert top["ticket_id"] == src["id"]
    assert top["similarity"] >= body["threshold"]
    assert "物流时效" in top["reply_text"]

    u = client.post(f"/api/support/deep/tickets/{t['id']}/reuse",
                    json={"source_ticket_id": src["id"]})
    assert u.status_code == 200, u.text
    assert u.json()["draft_source"] == "reuse"
    assert u.json()["reuse_of"]["ticket_id"] == src["id"]
    assert u.json()["draft"] == top["reply_text"]


def test_similar_below_threshold_no_recommendation(client):
    _ensure_router()
    _make_sent("我的包裹到哪了？下单三天了还没动静，物流一直不更新")
    r = client.post("/api/support/deep/similar", json={
        "text": "这个多少钱？还有货吗，想咨询一下规格和优惠"})
    assert r.status_code == 200
    body = r.json()
    assert body["recommendations"] == []
    assert body["best_similarity"] < body["threshold"]
    assert body["candidate_count"] >= 1


def test_reuse_below_threshold_conflict(client):
    _ensure_router()
    src = _make_sent("我的包裹到哪了？下单三天了还没动静，物流一直不更新")
    from app.services.support import make_ticket
    t = make_ticket("这个多少钱？还有货吗，想咨询一下", now=T0)
    r = client.post(f"/api/support/deep/tickets/{t['id']}/reuse",
                    json={"source_ticket_id": src["id"]})
    assert r.status_code == 409


# ---------------------------------------------------------------- 批量审批

def test_batch_decide_mixed_results(client):
    _ensure_router()
    from app.services.support import approve_ticket, make_ticket
    a = make_ticket("包裹到哪了", now=T0)
    b = make_ticket("想退货", now=T0)
    c = make_ticket("多少钱有货吗", now=T0)
    approve_ticket(c["id"], "admin", now=T0)  # 已批准，批量时应冲突

    r = client.post("/api/support/deep/batch-decide", json={
        "ticket_ids": [a["id"], b["id"], c["id"], "TKT-missing"],
        "decision": "approve"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["total"] == 4 and body["success_count"] == 2
    assert body["failure_count"] == 2
    by_id = {x["ticket_id"]: x for x in body["results"]}
    assert by_id[a["id"]]["ok"] and by_id[a["id"]]["status"] == "pending_send"
    assert by_id[c["id"]]["error_code"] == "conflict"
    assert by_id["TKT-missing"]["error_code"] == "not_found"

    r2 = client.post("/api/support/deep/batch-decide", json={
        "ticket_ids": [a["id"]], "decision": "reject"})
    assert r2.json()["failure_count"] == 1  # 已批准不可驳回

    d = make_ticket("地址写错了帮我改地址", now=T0)
    r3 = client.post("/api/support/deep/batch-decide", json={
        "ticket_ids": [d["id"]], "decision": "reject", "reason": "信息不足"})
    assert r3.json()["results"][0]["status"] == "rejected"


def test_batch_decide_validation(client):
    _ensure_router()
    assert client.post("/api/support/deep/batch-decide", json={
        "ticket_ids": [], "decision": "approve"}).status_code == 422
    assert client.post("/api/support/deep/batch-decide", json={
        "ticket_ids": ["x"], "decision": "maybe"}).status_code == 422


# ---------------------------------------------------------------- SLA 升级

def test_escalation_scan_and_dedupe(client):
    _ensure_router()
    from app.services.support import make_ticket, scan_escalations
    old = make_ticket("我的包裹到哪了", now=T0)
    now = T0 + timedelta(minutes=90)
    r = scan_escalations(now=now, timeout_minutes=60, actor="admin")
    mine = [e for e in r["events"] if e["ticket_id"] == old["id"]]
    assert len(mine) == 1, r
    assert mine[0]["level"] == 1 and mine[0]["age_minutes"] == 90
    # 测试环境未配置连接器：如实 needs_config，不假装已推送
    assert r["notify"]["any_sent"] is False
    assert r["notify"]["summary_status"] == "needs_config"

    from app import db
    t = db.get_ticket(old["id"])
    assert t["escalation_level"] == 1 and t["escalated_at"]

    again = scan_escalations(now=now, timeout_minutes=60, actor="admin")
    assert all(e["ticket_id"] != old["id"] for e in again["events"])
    assert again["skipped_existing"] >= 1

    # 等待更久升级到 L2（新级别事件）
    later = scan_escalations(now=T0 + timedelta(minutes=200),
                             timeout_minutes=60, actor="admin")
    mine2 = [e for e in later["events"] if e["ticket_id"] == old["id"]]
    assert len(mine2) == 1 and mine2[0]["level"] == 2


def test_escalation_api_and_list(client):
    _ensure_router()
    from app.services.support import make_ticket
    old = make_ticket("我要投诉太差了", now=T0)  # 相对真实 now 已超时很久
    r = client.post("/api/support/deep/escalations/scan",
                    json={"timeout_minutes": 60, "notify": True})
    assert r.status_code == 200, r.text
    assert any(e["ticket_id"] == old["id"] for e in r.json()["events"])
    lst = client.get("/api/support/deep/escalations")
    assert lst.status_code == 200 and lst.json()["total"] >= 1
    ov = client.get("/api/support/deep/overview")
    assert old["id"] in ov.json()["escalated_ticket_ids"]


def test_sent_ticket_not_escalated(client):
    _ensure_router()
    from app.services.support import scan_escalations
    sent = _make_sent("包裹到哪了", now=T0)
    r = scan_escalations(now=T0 + timedelta(days=2), timeout_minutes=60)
    assert all(e["ticket_id"] != sent["id"] for e in r["events"])


# ---------------------------------------------------------------- 回填统计

def test_recategorize_and_stats(client):
    _ensure_router()
    from app.services.support import make_ticket
    t = make_ticket("包裹到哪了", now=T0)
    assert t["category"] == "order_status"
    r = client.post(f"/api/support/deep/tickets/{t['id']}/recategorize",
                    json={"category": "complaint", "reason": "客户实际在投诉时效"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ticket"]["category"] == "complaint"
    assert body["ticket"]["policy_ids"] == ["POL-COMP-01"]
    assert body["ticket"]["priority"] == "high"
    assert "投诉 24h 回访" in body["ticket"]["draft"]
    assert body["correction"]["original_category"] == "order_status"
    assert body["correction"]["is_correction"] is True

    # 确认分类计入正确
    t2 = make_ticket("想退货退款", now=T0)
    r2 = client.post(f"/api/support/deep/tickets/{t2['id']}/recategorize",
                     json={"category": "return"})
    assert r2.status_code == 200
    assert r2.json()["correction"]["is_correction"] is False

    s = client.get("/api/support/deep/category-stats").json()
    assert s["total_reviewed"] == 2
    assert s["correction_count"] == 1 and s["correct_count"] == 1
    assert s["accuracy"] == 0.5
    assert s["confusion_pairs"] == [
        {"original": "order_status", "corrected": "complaint", "count": 1}]
    assert s["per_category"]["order_status"]["corrected_away"] == 1
    assert s["per_category"]["complaint"]["corrected_to"] == 1


def test_recategorize_guards(client):
    _ensure_router()
    from app.services.support import approve_ticket, make_ticket
    t = make_ticket("包裹到哪了", now=T0)
    approve_ticket(t["id"], "admin", now=T0)
    r = client.post(f"/api/support/deep/tickets/{t['id']}/recategorize",
                    json={"category": "return"})
    assert r.status_code == 409  # 已批准不可改类
    ok = client.post(f"/api/support/deep/tickets/{t['id']}/recategorize",
                     json={"category": "order_status"})
    assert ok.status_code == 200  # 确认分类可以
    bad = client.post(f"/api/support/deep/tickets/{t['id']}/recategorize",
                      json={"category": "nope"})
    assert bad.status_code == 422
    assert client.post("/api/support/deep/tickets/TKT-nope/recategorize",
                       json={"category": "return"}).status_code == 404


def test_deep_ticket_detail_fields(client):
    _ensure_router()
    from app.services.support import make_ticket
    t = make_ticket("想退货", now=T0)
    r = client.get(f"/api/support/deep/tickets/{t['id']}")
    assert r.status_code == 200
    body = r.json()
    assert body["policy_version"] == 1
    assert body["predicted_category"] == "return"
    assert body["escalation_level"] == 0
    assert client.get("/api/support/deep/tickets/TKT-nope").status_code == 404
