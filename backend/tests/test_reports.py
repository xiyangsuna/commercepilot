
def test_daily_report(client):
    r=client.get("/api/reports/daily")
    assert r.status_code==200
    md=r.json()["markdown"]
    assert "演示数据声明" in md
    assert "证据来源" in md
    assert "SOV" in md and "SLA" in md
