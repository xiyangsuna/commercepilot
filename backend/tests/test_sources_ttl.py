from datetime import datetime, timezone
from app import db
from app.sources import public_sources
from tests.fakes import FakeProvider, install_fake

def test_refresh_skips_within_ttl(client, monkeypatch):
    calls = {"n": 0}
    def fake_fetch():
        calls["n"] += 1
        return [{"platform": "fake", "title": "t", "url": "https://example.com", "likes": 1,
                 "excerpt": "", "ts": "2026-12-13T00:00:00+00:00", "market": "domestic", "category": "公开源"}]
    monkeypatch.setattr(public_sources, "FETCHERS", [("fake-src", fake_fetch, 600)])
    r1 = public_sources.refresh_all()
    assert r1["results"][0]["ok"] and calls["n"] == 1
    r2 = public_sources.refresh_all()
    assert r2["results"][0]["skipped"] is True and r2["results"][0]["cached"] is True
    assert r2["results"][0]["count"] == 1 and calls["n"] == 1  # TTL 内不真请求
    r3 = public_sources.refresh_all(force=True)
    assert r3["results"][0]["skipped"] is False and calls["n"] == 2

def test_refresh_failure_keeps_last_ok(client, monkeypatch):
    now = datetime.now(timezone.utc).isoformat()
    db.set_source_status("fake-src", "connected", now, "ok", last_ok_at="2020-01-01T00:00:00+00:00", last_count=7)
    def bad_fetch():
        raise ValueError("结构校验失败：解析 0 条")
    monkeypatch.setattr(public_sources, "FETCHERS", [("fake-src", bad_fetch, 600)])
    r = public_sources.refresh_all()
    assert r["results"][0]["ok"] is False
    st = db.get_source_status()["fake-src"]
    assert st["status"] == "failed" and st["last_count"] == 7  # 保留旧成功记录

def test_selection_fallback_demo_needs_key(client, monkeypatch):
    # 企业级语义：真实源不可用时不再回退演示候选，返回数据不足
    install_fake(monkeypatch, FakeProvider(mode="needs_key"))
    r = client.post("/api/selection/analyze", json={"keyword": "宠物用品", "market": "domestic", "budget_cny": 10000})
    d = r.json()
    assert d["fallback_demo"] is False
    assert d["data_status"] == "needs_key_fallback"
    assert d["candidates"] == []
    assert d["selection_status"] == "insufficient_data"
    assert "真实商品样本" in d["missing_items"]

def test_selection_real_path(client, monkeypatch):
    install_fake(monkeypatch, FakeProvider(mode="rich"))
    r = client.post("/api/selection/analyze", json={"keyword": "宠物用品", "market": "domestic", "budget_cny": 10000})
    d = r.json()
    assert d["data_status"] == "real" and d["fallback_demo"] is False
    assert d["price_band"]["count"] >= 20
    assert d["factory_price"]["available"] is False  # 1688 不可得如实标注
    real_cands = [c for c in d["candidates"] if not c["is_demo"]]
    assert real_cands and real_cands[0]["provenance"]["price_basis"] == "real_median"
    assert all(p["is_demo"] is False for p in d["real_products"])

def test_selection_use_real_false(client):
    r = client.post("/api/selection/analyze", json={"keyword": "宠物用品", "market": "both",
                                                     "budget_cny": 10000, "use_real": False})
    d = r.json()
    assert d["data_status"] == "demo_only" and d["fallback_demo"] is False
