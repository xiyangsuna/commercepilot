import pytest
from app.sources.shopme import ShopmeProvider, normalize_product, price_note_for
from app.sources.domestic_price import ProviderUnavailable

RAW = {"product_id": "123", "platform": "taobao", "name": "Pet Feeder",
       "original_name": "宠物智能喂食器", "price": "259.00", "currency": "CNY",
       "url": "https://item.taobao.com/123", "shop_name": "宠乐派", "sales": "1.2万"}

def test_normalize_string_price_and_sales():
    p = normalize_product(RAW)
    assert p["title"] == "宠物智能喂食器"
    assert p["price_cny"] == 259.0
    assert p["sales"] == 12000
    assert p["shop"] == "宠乐派"
    assert p["is_demo"] is False
    assert p["price_note"] == "终端零售价口径"
    assert price_note_for("1688").startswith("工厂价口径")

def _provider(responses, monkeypatch=None):
    calls = {"n": 0}
    def transport(method, path, body, headers):
        calls["n"] += 1
        assert headers["x-mcp-caller"] == "cn-ecommerce-search-mcp"
        assert headers["User-Agent"] == "node"
        idx = min(calls["n"] - 1, len(responses) - 1)
        return responses[idx]
    return ShopmeProvider(transport=transport, sleeper=lambda s: None), calls

def test_search_parse_and_cache(client, monkeypatch):
    monkeypatch.delenv("SHOPME_OFFLINE", raising=False)
    payload = {"success": True, "products": [RAW], "total": 1}
    provider, calls = _provider([(200, payload)])
    items = provider.search("宠物喂食器", platform="taobao", limit=10)
    assert len(items) == 1 and items[0]["price_cny"] == 259.0
    assert calls["n"] == 1
    # 缓存命中：第二次不再发请求，条目带 from_cache 标记且数据时间不变
    items2 = provider.search("宠物喂食器", platform="taobao", limit=10)
    assert calls["n"] == 1
    assert items2[0]["from_cache"] is True
    assert items2[0]["fetched_at"] == items[0]["fetched_at"]
    assert {k: v for k, v in items2[0].items() if k != "from_cache"} == items[0]

def test_401_needs_key_no_retry(client, monkeypatch):
    monkeypatch.delenv("SHOPME_OFFLINE", raising=False)
    provider, calls = _provider([(401, {"detail": "需要 API key"})])
    with pytest.raises(ProviderUnavailable) as ei:
        provider.search("宠物喂食器", platform="taobao")
    assert ei.value.reason_code == "needs_key"
    assert calls["n"] == 1  # 401 熔断不重试

def test_429_retry_then_success(client, monkeypatch):
    monkeypatch.delenv("SHOPME_OFFLINE", raising=False)
    payload = {"success": True, "products": [RAW], "total": 1}
    provider, calls = _provider([(429, {}), (200, payload)])
    items = provider.search("车载收纳盒", platform="tmall")
    assert len(items) == 1 and calls["n"] == 2

def test_5xx_exhausts_retries(client, monkeypatch):
    monkeypatch.delenv("SHOPME_OFFLINE", raising=False)
    provider, calls = _provider([(500, {}), (502, {}), (503, {})])
    with pytest.raises(ProviderUnavailable) as ei:
        provider.search("露营灯", platform="taobao")
    assert ei.value.reason_code == "unreachable"
    assert calls["n"] == 3  # 首次 + 2 次重试

def test_unsupported_platform_1688(client, monkeypatch):
    monkeypatch.delenv("SHOPME_OFFLINE", raising=False)
    provider, calls = _provider([(200, {})])
    with pytest.raises(ProviderUnavailable) as ei:
        provider.search("宠物喂食器", platform="1688")
    assert ei.value.reason_code == "unsupported_platform"
    assert calls["n"] == 0  # 预检拦截，不发无效请求

def test_offline_env(client):
    provider, calls = _provider([(200, {})])
    with pytest.raises(ProviderUnavailable) as ei:
        provider.search("宠物喂食器", platform="taobao")
    assert ei.value.reason_code == "offline"

def test_health_needs_key(client, monkeypatch):
    monkeypatch.delenv("SHOPME_OFFLINE", raising=False)
    def transport(method, path, body, headers):
        return 200, {"status": "ok"}
    provider = ShopmeProvider(transport=transport, sleeper=lambda s: None)
    h = provider.health()
    assert h["status"] == "needs_key"  # /health 200 只证明存活
    monkeypatch.setenv("SHOPME_API_KEY", "test-key")
    assert provider.health()["status"] == "ok"
