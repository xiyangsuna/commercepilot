
def test_import_mixed(client):
    r=client.post("/api/sources/import", json={"source_name":"MediaCrawler导出","records":[
        {"platform":"xiaohongshu","title":"宠物喂食器测评","url":"https://example.com/1","likes":120},
        {"platform":"xiaohongshu","url":"https://example.com/2"},
        {"platform":"douyin","title":"车载吸尘器","url":"https://example.com/3"}]})
    assert r.status_code==200
    d=r.json(); assert d["imported"]==2 and len(d["errors"])==1 and d["errors"][0]["index"]==1
    # 导入后热点可查且 is_demo=false
    hs=client.get("/api/hotspots", params={"page_size":50}).json()["items"]
    assert any(h["is_demo"] is False for h in hs)

def test_import_over_limit_422(client):
    recs=[{"platform":"x","title":f"t{i}","url":"https://example.com"} for i in range(501)]
    r=client.post("/api/sources/import", json={"source_name":"s","records":recs})
    assert r.status_code==422

def test_sources_matrix_tiers(client):
    r=client.get("/api/sources")
    tiers={s["tier"] for s in r.json()["items"]}
    assert {"A","B","MCP","C"} <= tiers

def test_mcp_not_configured(client):
    r=client.get("/api/sources")
    mcp=[s for s in r.json()["items"] if s["tier"]=="MCP"]
    assert mcp and all(s["status"]=="not_configured" for s in mcp)
