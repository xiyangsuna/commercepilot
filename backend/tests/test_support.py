
def test_triage_five_categories(client):
    cases=[("我的包裹到哪了","order_status"),("想退货退款","return"),("地址写错了帮我改地址","address_change"),("我要投诉太差了","complaint"),("多少钱有货吗","pre_sale")]
    for text, cat in cases:
        r=client.post("/api/support/triage", json={"text":text})
        assert r.status_code==200, text
        assert r.json()["category"]==cat, text
        assert r.json()["status"]=="pending_approval"

def test_english_complaint_not_pre_sale(client):
    # gold-3 缺口回归：英文愤怒/诈骗投诉须分投诉（高优先），不得落默认售前；
    # 英文售前/物流/退货对照组防投诉词表扩充误伤
    for text in ("this is a scam, I am very angry",
                 "terrible quality, I am furious",
                 "I want to complain about this awful service"):
        r=client.post("/api/support/triage", json={"text":text})
        assert r.json()["category"]=="complaint", text
        assert r.json()["priority"]=="high", text
    for text, cat in (("what is the price? is it in stock?","pre_sale"),
                      ("where is my package tracking","order_status"),
                      ("I want a refund and return this item","return")):
        r=client.post("/api/support/triage", json={"text":text})
        assert r.json()["category"]==cat, text

def test_complaint_high_priority(client):
    r=client.post("/api/support/triage", json={"text":"我要投诉，太差了骗子"})
    assert r.json()["priority"]=="high"

def test_return_policy_cited(client):
    r=client.post("/api/support/triage", json={"text":"收到货想退货"})
    assert "POL-RETURN-01" in r.json()["policy_ids"]
    assert "七天无理由退货" in r.json()["draft"]
    assert r.json()["handoff_path"]==["triage","return_specialist"]

def test_approve_flow_and_conflict(client):
    r=client.post("/api/support/triage", json={"text":"包裹到哪了"})
    tid=r.json()["ticket_id"]
    a=client.post(f"/api/support/tickets/{tid}/approve", json={"approver":"sang"})
    # 企业级底座：approved_by 绑定登录态（会话 admin），不采信自报 approver
    assert a.status_code==200 and a.json()["status"]=="pending_send" and a.json()["approved_by"]=="admin"
    again=client.post(f"/api/support/tickets/{tid}/approve", json={"approver":"sang"})
    assert again.status_code==409 and "error" in again.json()

def test_approve_not_found(client):
    r=client.post("/api/support/tickets/TKT-nope/approve", json={"approver":"sang"})
    assert r.status_code==404

def test_sla_fields(client):
    r=client.get("/api/support/tickets")
    assert "sla" in r.json()
    assert "avg_first_response_minutes" in r.json()["sla"]
    assert len(r.json()["items"])>=8
