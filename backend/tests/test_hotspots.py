
from app.services.hotspots import velocity, corroboration_score

def test_velocity_formula():
    v, missing = velocity(80, 40)
    assert v==2.0 and missing is False

def test_velocity_baseline_zero():
    v, missing = velocity(50, 0)
    assert v==50 and missing is True

def test_corroboration_multi_source_higher():
    one=[{"source":"A","is_demo":False}]
    three=[{"source":"A","is_demo":False},{"source":"B","is_demo":False},{"source":"C","is_demo":False}]
    assert corroboration_score(three) > corroboration_score(one)

def test_market_filter_and_demo(client):
    r=client.get("/api/hotspots", params={"market":"domestic"})
    assert r.status_code==200
    for h in r.json()["items"]:
        assert h["market"]=="domestic"
        assert h["is_demo"] is True
        assert len(h["evidence"])>=1
        assert h["evidence"][0]["source"] and h["evidence"][0]["url"]

def test_baseline_missing_present(client):
    r=client.get("/api/hotspots", params={"page_size":50})
    assert any(h["baseline_missing"] for h in r.json()["items"])
