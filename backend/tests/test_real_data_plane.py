"""enterprise-pg-demock C 线测试：真实数据面（快拉缓存/探活真实化/开放 API）。

全离线：连接器走 mock 传输，开放 API 走 TestClient + 真令牌校验。
"""
import hashlib
import hmac
import time

import pytest

from app.sources import cache_layer
from app.sources.domestic_price import (
    DomesticPriceProvider, ProviderUnavailable, search_with_fallback)


def _item(source="fake", fetched="2026-12-14T00:00:00+00:00", price=10.0, pid="1"):
    return {"product_id": pid, "title": f"{source} 商品", "price_cny": price,
            "currency": "CNY", "platform": "taobao", "url": f"https://example.com/{pid}",
            "sales": 1, "shop": "店", "fetched_at": fetched, "is_demo": False,
            "price_note": "测试口径", "source": source}


# ---------------- 快拉缓存层 ----------------

def test_cache_layer_roundtrip_data_time(client):
    items = [_item(fetched="2026-12-14T01:00:00+00:00"),
             _item(fetched="2026-12-14T00:30:00+00:00", pid="2")]
    data_time = cache_layer.cache_store("k1", "词", "taobao", items, 600)
    assert data_time == "2026-12-14T00:30:00+00:00"  # 最旧条目时间
    hit = cache_layer.cache_lookup("k1")
    assert hit is not None
    payload, dt = hit
    assert dt == data_time and len(payload) == 2
    stamped = cache_layer.stamp_from_cache(payload, dt)
    assert all(i["from_cache"] is True for i in stamped)
    assert stamped[0]["fetched_at"] == "2026-12-14T01:00:00+00:00"  # 不改写


def test_cache_layer_ttl_expiry(client):
    cache_layer.cache_store("k2", "词", "taobao", [_item()], 1)
    assert cache_layer.cache_lookup("k2") is not None
    time.sleep(1.2)
    assert cache_layer.cache_lookup("k2") is None


def test_probe_metadata_roundtrip(client):
    cache_layer.record_probe("fake-src", ok=True, latency_ms=12.34, count=5,
                             status="connected", detail="ok")
    probe = cache_layer.get_probe("fake-src")
    assert probe["ok"] is True and probe["latency_ms"] == 12.3
    assert cache_layer.get_all_probes()["fake-src"]["count"] == 5
    assert cache_layer.probe_age_seconds(probe) < 5


# ---------------- 回退链 data_time / 缓存汇总 ----------------

class _CachedProvider(DomesticPriceProvider):
    name = "fake-cached"
    supported_platforms = ["taobao"]

    def search(self, keyword, platform=None, limit=20, force_refresh=False):
        if not force_refresh:
            hit = cache_layer.cache_lookup(f"fake-cached|{keyword}")
            if hit:
                payload, dt = hit
                return cache_layer.stamp_from_cache(payload, dt)
        items = [_item(source="fake-cached", fetched="2026-12-14T02:00:00+00:00")]
        cache_layer.cache_store(f"fake-cached|{keyword}", keyword, "taobao", items, 600)
        return items

    def detail(self, product_id=None, url=None, platform=None):
        raise ProviderUnavailable("unreachable", "n/a")

    def health(self):
        return {"status": "ok", "detail": "fake"}


class _LegacyProvider:
    """旧签名假源（无 force_refresh）：兼容透传不得报错。"""
    name = "fake-legacy"
    supported_platforms = ["jd"]

    def search(self, keyword, platform=None, limit=20):
        return [_item(source="fake-legacy", fetched="2026-12-14T01:00:00+00:00", pid="9")]


def test_search_with_fallback_data_time_and_cache(client, monkeypatch):
    from app.sources import domestic_price
    monkeypatch.setattr(domestic_price, "PROVIDERS",
                        [_CachedProvider(), _LegacyProvider()])
    r1 = search_with_fallback("宠物用品")
    assert r1["data_status"] == "real"
    assert r1["data_time"] == "2026-12-14T01:00:00+00:00"  # 最旧
    assert r1["cache"]["live_sources"] == ["fake-cached", "fake-legacy"]
    by_src = {s["source"]: s for s in r1["source_status"]}
    assert by_src["fake-cached"]["cached"] is False
    assert by_src["fake-cached"]["latency_ms"] is not None
    assert by_src["fake-cached"]["data_time"] == "2026-12-14T02:00:00+00:00"

    r2 = search_with_fallback("宠物用品")
    by_src2 = {s["source"]: s for s in r2["source_status"]}
    assert by_src2["fake-cached"]["cached"] is True
    assert r2["cache"]["hit_sources"] == ["fake-cached"]

    r3 = search_with_fallback("宠物用品", force_refresh=True)
    by_src3 = {s["source"]: s for s in r3["source_status"]}
    assert by_src3["fake-cached"]["cached"] is False  # 强制刷新绕缓存


# ---------------- 联盟补齐项 ----------------

def test_taobao_no_forced_coupon_and_health_states(client, monkeypatch):
    from app.sources.affiliate_taobao import TaobaoAffiliateProvider
    monkeypatch.setenv("TAOBAO_APP_KEY", "k1")
    monkeypatch.setenv("TAOBAO_APP_SECRET", "s1")
    monkeypatch.setenv("TAOBAO_ADZONE_ID", "999")
    monkeypatch.delenv("SHOPME_OFFLINE", raising=False)
    calls = []

    def transport(url, params):
        calls.append(dict(params))
        return 200, {"tbk_dg_material_optional_response":
                     {"result_list": {"map_data": []}}}

    p = TaobaoAffiliateProvider(transport=transport, sleeper=lambda s: None)
    # 已配置未探活 → configured（不造假 ok）
    assert p.health()["status"] == "configured"
    assert p.search("长尾货") == []
    assert "has_coupon" not in calls[0]  # 不强制有券过滤
    cache_layer.record_probe("taobao-affiliate", ok=True, latency_ms=99,
                             count=0, status="connected")
    h = p.health()
    assert h["status"] == "ok" and h["last_latency_ms"] == 99.0


def test_pdd_client_error_maps_needs_key(client, monkeypatch):
    from app.sources.affiliate_pdd import PddDdkProvider
    monkeypatch.setenv("PDD_CLIENT_ID", "cid")
    monkeypatch.setenv("PDD_CLIENT_SECRET", "cs")
    monkeypatch.delenv("SHOPME_OFFLINE", raising=False)
    payload = {"error_response": {"error_code": 10016,
                                  "error_msg": "client下线或者clientId不正确"}}
    p = PddDdkProvider(transport=lambda u, pr: (200, payload),
                       sleeper=lambda s: None)
    with pytest.raises(ProviderUnavailable) as ei:
        p.search("座椅收纳")
    assert ei.value.reason_code == "needs_key"


# ---------------- 1688 官方适配 ----------------

def test_1688_sign_vector():
    from app.sources.affiliate_1688 import aop_sign
    path = "param2/1/com.alibaba.product/alibaba.product.search/appkey1"
    params = {"keywords": "宠物用品", "pageNo": "1", "_aop_timestamp": "1700000000000"}
    expected = hmac.new(b"secret1",
                        (path + "_aop_timestamp1700000000000keywords宠物用品pageNo1").encode(),
                        hashlib.sha1).hexdigest()
    assert aop_sign(path, params, "secret1") == expected


def test_1688_search_when_licensed(client, monkeypatch):
    from app.sources.affiliate_1688 import Alibaba1688Provider
    monkeypatch.setenv("ALIBABA_1688_APP_KEY", "ak")
    monkeypatch.setenv("ALIBABA_1688_APP_SECRET", "as")
    monkeypatch.setenv("ALIBABA_1688_ENTERPRISE_CERTIFIED", "1")
    monkeypatch.delenv("SHOPME_OFFLINE", raising=False)
    payload = {"result": {"toReturn": [
        {"productID": 555, "subject": "宠物喂食器 工厂直供", "price": "45.50",
         "minOrderQuantity": 10, "companyName": "义乌宠物用品厂"}]}}
    calls = []

    def transport(url, params):
        calls.append((url, dict(params)))
        return 200, payload

    p = Alibaba1688Provider(transport=transport, sleeper=lambda s: None)
    items = p.search("宠物喂食器", platform="1688")
    assert len(items) == 1
    assert items[0]["price_cny"] == 45.5 and items[0]["platform"] == "1688"
    assert "起订量 10" in items[0]["price_note"]
    url, params = calls[0]
    assert url.endswith("/param2/1/com.alibaba.product/alibaba.product.search/ak")
    assert params["_aop_signature"]  # 已签名
    # 缓存命中带 from_cache
    items2 = p.search("宠物喂食器", platform="1688")
    assert items2[0]["from_cache"] is True and len(calls) == 1


def test_1688_unlicensed_stays_needs_license(client, monkeypatch):
    from app.sources.affiliate_1688 import Alibaba1688Provider
    monkeypatch.setenv("ALIBABA_1688_APP_KEY", "ak")
    monkeypatch.delenv("ALIBABA_1688_ENTERPRISE_CERTIFIED", raising=False)
    p = Alibaba1688Provider(transport=lambda u, pr: (200, {}))
    assert p.health()["status"] == "needs_license"
    with pytest.raises(ProviderUnavailable) as ei:
        p.search("宠物用品", platform="1688")
    assert ei.value.reason_code == "needs_license"


# ---------------- 探活真实化 ----------------

def test_probe_price_sources_writes_real_status(client, monkeypatch):
    from app import db
    from app.sources import domestic_price, probe

    class EmptyProvider(DomesticPriceProvider):
        name = "fake-empty"
        supported_platforms = ["taobao"]
        empty_note = "联盟库无结果（长尾货未参加推广）"

        def search(self, keyword, platform=None, limit=20, force_refresh=False):
            return []

        def detail(self, product_id=None, url=None, platform=None):
            raise ProviderUnavailable("unreachable", "n/a")

        def health(self):
            return {"status": "configured", "detail": "fake"}

    class KeyProvider(DomesticPriceProvider):
        name = "fake-key"
        supported_platforms = ["jd"]

        def search(self, keyword, platform=None, limit=20, force_refresh=False):
            raise ProviderUnavailable("needs_key", "未配置密钥")

        def detail(self, product_id=None, url=None, platform=None):
            raise ProviderUnavailable("needs_key", "未配置密钥")

        def health(self):
            return {"status": "needs_key", "detail": "fake"}

    monkeypatch.setattr(domestic_price, "PROVIDERS", [EmptyProvider(), KeyProvider()])
    out = probe.probe_price_sources(force=True)
    by = {r["source"]: r for r in out["results"]}
    assert by["fake-empty"]["status"] == "connected" and by["fake-empty"]["count"] == 0
    assert by["fake-key"]["status"] == "needs_key"
    st = db.get_source_status()
    assert st["fake-empty"]["status"] == "connected"
    assert "联盟库无结果" in st["fake-empty"]["detail"]
    assert st["fake-key"]["status"] == "needs_key"
    assert cache_layer.get_probe("fake-empty")["latency_ms"] is not None
    # TTL 内二次探活跳过真请求
    out2 = probe.probe_price_sources(force=False)
    assert all(r["skipped"] for r in out2["results"])


def test_registry_exposes_probe_fields(client, monkeypatch):
    from app.sources.registry import list_sources
    cache_layer.record_probe("suning", ok=True, latency_ms=321.0, count=7,
                             status="connected", detail="真探活成功")
    from app import db
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc).isoformat()
    db.set_source_status("suning", "connected", now, "真探活成功",
                         last_ok_at=now, last_count=7)
    items = {s["id"]: s for s in list_sources()["items"]}
    assert items["suning"]["last_latency_ms"] == 321.0
    assert items["suning"]["data_time"] == now
    assert items["suning"]["last_error"] is None
    assert "open-meteo-weather" in items
    # 已配置未探活的联盟源不得标 connected
    monkeypatch.setenv("JD_APP_KEY", "jk")
    monkeypatch.setenv("JD_APP_SECRET", "js")
    items2 = {s["id"]: s for s in list_sources()["items"]}
    assert items2["jd-union"]["status"] == "available"
    assert "尚未探活" in items2["jd-union"]["detail"]


def test_refresh_all_parallel_and_price_results(client, monkeypatch):
    from app.sources import public_sources

    def fake_fetch():
        return [{"platform": "fake", "title": "t", "url": "https://example.com",
                 "likes": 1, "excerpt": "", "ts": "2026-12-14T00:00:00+00:00",
                 "market": "domestic", "category": "公开源"}]

    monkeypatch.setattr(public_sources, "FETCHERS",
                        [("fake-src", fake_fetch, 600)])
    r = public_sources.refresh_all(force=True)
    assert r["results"][0]["ok"] is True
    assert r["results"][0]["latency_ms"] is not None
    assert r["results"][0]["data_time"]
    assert "price_results" in r and r["data_time"]


# ---------------- 天气缓存 ----------------

def test_weather_cache_and_force_refresh(client, monkeypatch):
    from app.connectors import weather
    calls = {"n": 0}

    def fake_live(city, client=None):
        calls["n"] += 1
        return {"ok": True, "status": "connected", "source": "open-meteo",
                "city": city, "current": {"temperature_c": 5.0}, "daily": []}

    monkeypatch.setattr(weather, "_query_weather_live", fake_live)
    r1 = weather.query_weather("杭州")
    assert r1["cached"] is False and r1["data_time"] and calls["n"] == 1
    r2 = weather.query_weather("杭州")
    assert r2["cached"] is True and r2["data_time"] == r1["data_time"]
    assert calls["n"] == 1  # TTL 内不真请求
    r3 = weather.query_weather("杭州", force_refresh=True)
    assert r3["cached"] is False and calls["n"] == 2
    probe = cache_layer.get_probe("open-meteo-weather")
    assert probe and probe["ok"] is True


def test_single_flight_concurrent_search(client, monkeypatch):
    """同词并发拉取只发一次真请求（慢源防竞争拖慢）。"""
    import threading

    from app.sources.gh_suning_price import GhSuningPriceProvider
    monkeypatch.delenv("SHOPME_OFFLINE", raising=False)
    html = ('<li class="item-wrap 0000000000-123456789"><a>宠物智能喂食器 自动定时大容量</a>'
            '<a>宠物旗舰店</a> 88评价</li>'
            '<div datasku="123456789|0|2|0000000000|0|0000000000"></div>')
    ds = 'ds0000000001234({"rs":[{"cmmdtyCode":"000000000123456789","price":"199.00"}]});'
    calls = {"n": 0}
    lock = threading.Lock()

    def fetcher(url):
        with lock:
            calls["n"] += 1
        time.sleep(0.3)
        return ds if "ds.suning.com" in url else html

    p = GhSuningPriceProvider(fetcher=fetcher, sleeper=lambda s: None)
    results = []
    threads = [threading.Thread(
        target=lambda: results.append(p.search("宠物喂食器", limit=5)))
        for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert len(results) == 4
    assert all(r and r[0]["price_cny"] == 199.0 for r in results)
    assert calls["n"] == 2  # 1 次搜索页 + 1 次 DS（单飞合并）


def test_probe_uses_fresh_cache(client, monkeypatch):
    """有新鲜缓存时探活走缓存路径并明示数据时间，不重复真请求。"""
    from app.sources import domestic_price, probe
    calls = {"n": 0}

    class CountingProvider(DomesticPriceProvider):
        name = "fake-counting"
        supported_platforms = ["taobao"]

        def search(self, keyword, platform=None, limit=20, force_refresh=False):
            if not force_refresh:
                hit = cache_layer.cache_lookup("fake-counting|k")
                if hit:
                    payload, dt = hit
                    return cache_layer.stamp_from_cache(payload, dt)
            calls["n"] += 1
            items = [_item(source="fake-counting",
                           fetched="2026-12-14T00:00:00+00:00")]
            cache_layer.cache_store("fake-counting|k", keyword, "taobao",
                                    items, 21600,
                                    fetched_at="2026-12-14T00:00:00+00:00")
            return items

        def detail(self, product_id=None, url=None, platform=None):
            raise ProviderUnavailable("unreachable", "n/a")

        def health(self):
            return {"status": "configured", "detail": "fake"}

    monkeypatch.setattr(domestic_price, "PROVIDERS", [CountingProvider()])
    # 预置新鲜缓存（当前时间）
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc).isoformat()
    cache_layer.cache_store("fake-counting|k", "宠物用品", "taobao",
                            [_item(source="fake-counting", fetched=now)],
                            21600, fetched_at=now)
    out = probe.probe_price_sources(force=True)
    r = out["results"][0]
    assert r["status"] == "connected" and r["cached"] is True
    assert calls["n"] == 0  # 未发真请求


def test_negative_cache_and_latency_accuracy(client, monkeypatch):
    """不可达源负缓存 5 分钟内短路；逐源延迟为线程内真实耗时。"""
    from app.sources import domestic_price
    calls = {"n": 0}

    class SlowFail(DomesticPriceProvider):
        name = "fake-slowfail"
        supported_platforms = ["taobao"]

        def search(self, keyword, platform=None, limit=20, force_refresh=False):
            if not force_refresh:
                cache_layer.negcache_check(self.name, keyword, platform)
            if keyword == "负缓存专用词":
                calls["n"] += 1
            time.sleep(0.2)
            raise ProviderUnavailable("unreachable", "模拟不可达")

        def detail(self, product_id=None, url=None, platform=None):
            raise ProviderUnavailable("unreachable", "n/a")

        def health(self):
            return {"status": "unreachable", "detail": "fake"}

    monkeypatch.setattr(domestic_price, "PROVIDERS",
                        [SlowFail(), _LegacyProvider()])
    kw = "负缓存专用词"  # 避开启动预热线程的同词并发计数干扰
    r1 = search_with_fallback(kw)
    by1 = {s["source"]: s for s in r1["source_status"]}
    assert by1["fake-slowfail"]["status"] == "unreachable"
    assert 150 <= by1["fake-slowfail"]["latency_ms"] < 1500
    # 快源延迟不被慢源污染（线程内计时）
    assert by1["fake-legacy"]["latency_ms"] < 150
    assert calls["n"] == 1
    r2 = search_with_fallback(kw)
    by2 = {s["source"]: s for s in r2["source_status"]}
    assert calls["n"] == 1  # 负缓存短路，未再真请求
    assert "负缓存" in by2["fake-slowfail"]["detail"]
    r3 = search_with_fallback(kw, force_refresh=True)
    assert calls["n"] == 2  # 强制刷新绕过负缓存


# ---------------- 开放 API ----------------

def _make_token(name="测试对接"):
    from app.services.gap_settings import create_token
    return create_token(name, actor="admin", expires_days=30)


def test_open_api_requires_key(anon_client):
    r = anon_client.get("/api/open/health")
    assert r.status_code == 401
    r = anon_client.get("/api/open/sources")
    assert r.status_code == 401


def test_open_api_key_flow_and_scope(anon_client):
    created = _make_token()
    headers = {"X-API-Key": created["token"]}
    r = anon_client.get("/api/open/health", headers=headers)
    assert r.status_code == 200 and r.json()["status"] == "ok"
    r = anon_client.get("/api/open/sources", headers=headers)
    assert r.status_code == 200
    items = {s["id"]: s for s in r.json()["items"]}
    assert "taobao-affiliate" in items and "last_latency_ms" in items["taobao-affiliate"]
    # Bearer 形式同样可用
    r = anon_client.get("/api/open/health",
                        headers={"Authorization": f"Bearer {created['token']}"})
    assert r.status_code == 200
    # 令牌不能访问管理端点（非开放路径无会话 → 401）
    r = anon_client.get("/api/sources", headers=headers)
    assert r.status_code == 401
    # 吊销后失效
    from app.services.gap_settings import revoke_token
    revoke_token(created["id"], actor="admin", is_admin=True)
    r = anon_client.get("/api/open/health", headers=headers)
    assert r.status_code == 401


def test_open_api_audit_recorded(anon_client):
    created = _make_token("审计测试")
    r = anon_client.get("/api/open/sources",
                        headers={"X-API-Key": created["token"]})
    assert r.status_code == 200
    from app import db
    logs = db.list_audit(action="open.sources", limit=5)
    assert logs and logs[0]["actor"] == "api:审计测试"


def test_open_api_rate_limit(anon_client, monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "1")
    monkeypatch.setenv("OPEN_API_RATE_PER_MIN", "2")
    from app.platform_router import reset_rate_limits
    reset_rate_limits()
    created = _make_token("限流测试")
    headers = {"X-API-Key": created["token"]}
    assert anon_client.get("/api/open/health", headers=headers).status_code == 200
    assert anon_client.get("/api/open/health", headers=headers).status_code == 200
    r = anon_client.get("/api/open/health", headers=headers)
    assert r.status_code == 429
    assert r.headers.get("X-RateLimit-Tier") == "open"
    assert r.headers.get("Retry-After")


def test_open_api_prices_fast_pull(anon_client, monkeypatch):
    from app.sources import domestic_price
    monkeypatch.setattr(domestic_price, "PROVIDERS", [_CachedProvider()])
    created = _make_token("快拉测试")
    headers = {"X-API-Key": created["token"]}
    r = anon_client.get("/api/open/prices", params={"keyword": "宠物用品"},
                        headers=headers)
    assert r.status_code == 200
    d = r.json()
    assert d["data_status"] == "real" and d["data_time"]
    r2 = anon_client.get("/api/open/prices", params={"keyword": "宠物用品"},
                         headers=headers)
    assert r2.json()["cache"]["hit_sources"] == ["fake-cached"]


def test_openapi_docs_complete(anon_client):
    r = anon_client.get("/openapi.json")
    assert r.status_code == 200
    spec = r.json()
    for path in ("/api/open/health", "/api/open/sources", "/api/open/prices",
                 "/api/open/hotspots", "/api/open/weather", "/api/sources"):
        ops = spec["paths"].get(path) or {}
        assert ops, f"{path} 缺失"
        for method, op in ops.items():
            assert op.get("summary"), f"{path} {method} 缺 summary"
    r = anon_client.get("/docs")
    assert r.status_code == 200
