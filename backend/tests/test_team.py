
def test_selection_goal_full_chain(client):
    r=client.post("/api/team/run", json={"goal":"帮我看看宠物用品选品，跨境和国内哪个更值得做","market":"all"})
    assert r.status_code==200
    d=r.json()
    agents=[s["agent"] for s in d["steps"]]
    for a in ("Scout","Trend","Selector","Reporter"):
        assert a in agents
    assert d["engine_mode"]=="rules"
    for s in d["steps"]:
        assert "duration_ms" in s and "conclusion" in s

def test_awaiting_and_resume_approve(client):
    r=client.post("/api/team/run", json={"goal":"宠物用品选品值得做吗"})
    d=r.json()
    assert d["status"]=="awaiting_approval"
    assert any(a["status"]=="pending" for a in d["approvals"])
    rr=client.post(f"/api/team/runs/{d['run_id']}/resume", json={"decision":"approve"})
    assert rr.status_code==200
    assert rr.json()["status"]=="completed"
    assert all(a["status"]=="approved" for a in rr.json()["approvals"] if a["type"] in ("selection_order","support_send"))

def test_resume_reject(client):
    r=client.post("/api/team/run", json={"goal":"宠物用品选品值得做吗"})
    d=r.json()
    rr=client.post(f"/api/team/runs/{d['run_id']}/resume", json={"decision":"reject"})
    assert rr.json()["status"]=="completed"
    assert any(a["status"]=="rejected" for a in rr.json()["approvals"])

def test_run_replay_consistent(client):
    r=client.post("/api/team/run", json={"goal":"看看热点趋势"})
    d=r.json()
    g=client.get(f"/api/team/runs/{d['run_id']}")
    assert g.status_code==200
    assert g.json()["steps"]==d["steps"]
    lst=client.get("/api/team/runs")
    assert lst.json()["total"]>=1
