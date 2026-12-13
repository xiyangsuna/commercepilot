
def test_sorted_desc(client):
    r=client.post("/api/selection/analyze", json={"keyword":"宠物用品","market":"both","budget_cny":10000})
    assert r.status_code==200
    cands=r.json()["candidates"]
    scores=[c["total_score"] for c in cands]
    assert scores==sorted(scores, reverse=True)
    for c in cands:
        assert all(0<=v<=100 for v in c["scores"].values())

def test_weights_change_order(client):
    r1=client.post("/api/selection/analyze", json={"keyword":"宠物用品","market":"both","budget_cny":10000})
    r2=client.post("/api/selection/analyze", json={"keyword":"宠物用品","market":"both","budget_cny":10000,"weights":{"demand":0.05,"competition":0.05,"margin":0.8,"trend":0.05,"risk":0.05}})
    ids1=[c["id"]+c["market"] for c in r1.json()["candidates"]]
    ids2=[c["id"]+c["market"] for c in r2.json()["candidates"]]
    # 毛利权重拉满后排序应变化（或至少权重归一化生效且高毛利候选相对上升）
    assert abs(sum(r2.json()["weights_used"].values())-1) < 0.01
    top2=r2.json()["candidates"][0]
    assert top2["scores"]["margin"] >= r1.json()["candidates"][0]["scores"]["margin"] - 5
    assert ids1 != ids2 or top2["scores"]["margin"]==max(c["scores"]["margin"] for c in r2.json()["candidates"])

def test_go_threshold_and_approval(client):
    r=client.post("/api/selection/analyze", json={"keyword":"宠物用品","market":"both","budget_cny":10000})
    for c in r.json()["candidates"]:
        if c["verdict"]=="go":
            assert c["total_score"]>=70 and c["profit"]["margin_rate"]>=0.25
            assert c["approval_status"]=="pending_approval"
        elif c["verdict"]=="watch":
            assert c["total_score"]>=55
        else:
            assert c["total_score"]<55

def test_verdict_reason_has_numbers(client):
    r=client.post("/api/selection/analyze", json={"keyword":"汽车用品","market":"domestic","budget_cny":5000})
    for c in r.json()["candidates"]:
        assert any(ch.isdigit() for ch in c["verdict_reason"])
        assert "%" in c["verdict_reason"]

def test_unmatched_keyword_generic(client):
    r=client.post("/api/selection/analyze", json={"keyword":"量子计算","market":"both","budget_cny":10000})
    assert len(r.json()["candidates"])>0
    assert "演示品类库" in r.json()["candidates"][0]["verdict_reason"]
