
def test_sov_sum(client):
    r=client.get("/api/brands")
    total=sum(b["sov"] for b in r.json()["items"])
    assert 0.99 <= total <= 1.01

def test_brand_detail_competitors(client):
    r=client.get("/api/brands")
    name=r.json()["items"][0]["name"]
    d=client.get(f"/api/brands/{name}")
    assert d.status_code==200
    body=d.json()
    assert "competitors" in body and len(body["competitors"])>=1
    assert body["sentiment_trend"]
    for rh in body["related_hotspots"]:
        assert "cooccurrence" in rh

def test_brand_not_found_404(client):
    r=client.get("/api/brands/不存在的品牌XYZ")
    assert r.status_code==404 and r.json()["error"]["code"]=="not_found"
