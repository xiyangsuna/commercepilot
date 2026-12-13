from tests.fakes import FakeProvider, install_fake

def _start(client):
    r = client.post("/api/pipeline/start", json={"category": "宠物喂食器", "market": "domestic", "budget_cny": 10000})
    assert r.status_code == 200
    return r.json()

def test_pipeline_three_gates_flow(client, monkeypatch):
    install_fake(monkeypatch, FakeProvider(mode="rich"))
    p = _start(client)
    assert p["status"] == "awaiting_approval" and p["current_gate"] == "selection_go"
    assert "selection" in p["artifacts"]
    p = client.post(f"/api/pipeline/{p['id']}/approve",
                    json={"gate": "selection_go", "decision": "approve"}).json()
    assert p["status"] == "awaiting_approval" and p["current_gate"] == "listing_final"
    assert {"sourcing", "profit", "listing"} <= set(p["artifacts"])
    assert p["artifacts"]["listing"]["status"] == "draft"
    p = client.post(f"/api/pipeline/{p['id']}/approve",
                    json={"gate": "listing_final", "decision": "approve"}).json()
    assert p["current_gate"] == "launch_plan"
    assert {"launch", "calendar"} <= set(p["artifacts"])
    p = client.post(f"/api/pipeline/{p['id']}/approve",
                    json={"gate": "launch_plan", "decision": "approve"}).json()
    assert p["status"] == "completed"
    assert p["artifacts"]["listing"]["status"] == "finalized"
    assert len(p["approvals"]) == 3
    # 导出开店包
    exp = client.get(f"/api/pipeline/{p['id']}/export").json()
    md = exp["markdown"]
    for section in ("选品分析", "货源确认", "利润复核", "Listing 策略", "开店可行性", "30 天运营日历", "审批记录"):
        assert section in md
    assert "定稿" in md

def test_pipeline_reject_reruns_stage(client, monkeypatch):
    install_fake(monkeypatch, FakeProvider(mode="rich"))
    p = _start(client)
    p = client.post(f"/api/pipeline/{p['id']}/approve",
                    json={"gate": "selection_go", "decision": "reject", "reason": "样本口径需复核"}).json()
    # 拒绝后回退重跑选品阶段并再次停在同一审批门，理由落库
    assert p["status"] == "awaiting_approval" and p["current_gate"] == "selection_go"
    assert p["approvals"][-1]["decision"] == "reject"
    assert p["approvals"][-1]["reason"] == "样本口径需复核"
    assert p["reruns"]["selection"] == 1
    # advance 在等待审批时返回当前状态
    adv = client.post(f"/api/pipeline/{p['id']}/advance").json()
    assert adv["status"] == "awaiting_approval"

def test_pipeline_gate_errors(client, monkeypatch):
    install_fake(monkeypatch, FakeProvider(mode="rich"))
    p = _start(client)
    r = client.post(f"/api/pipeline/{p['id']}/approve",
                    json={"gate": "listing_final", "decision": "approve"})
    assert r.status_code == 409  # 审批门不一致
    r2 = client.post(f"/api/pipeline/{p['id']}/approve",
                     json={"gate": "selection_go", "decision": "maybe"})
    assert r2.status_code == 422
    assert client.get("/api/pipeline/nope").status_code == 404
    assert client.get("/api/pipeline/nope/export").status_code == 404

def test_pipeline_export_marks_draft(client, monkeypatch):
    install_fake(monkeypatch, FakeProvider(mode="rich"))
    p = _start(client)
    client.post(f"/api/pipeline/{p['id']}/approve", json={"gate": "selection_go", "decision": "approve"})
    md = client.get(f"/api/pipeline/{p['id']}/export").json()["markdown"]
    assert "草稿（未定稿）" in md  # Listing 未审批时明示草稿

def test_pipeline_fallback_demo(client, monkeypatch):
    # 企业级语义：真实源不可用时选品不再回退演示，流水线如实记录数据不足
    install_fake(monkeypatch, FakeProvider(mode="needs_key"))
    p = _start(client)
    sel = p["artifacts"]["selection"]["payload"]
    assert sel["selection"]["fallback_demo"] is False
    assert sel["selection"]["data_status"] == "needs_key_fallback"
    assert sel["candidate"] is None
