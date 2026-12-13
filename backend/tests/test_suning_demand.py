import pytest
from app.sources.suning import SuningProvider, parse_search_html, PRICE_MISSING_NOTE
from app.sources.bilibili_demand import BilibiliDemandProvider, parse_search_payload
from app.sources.domestic_price import ProviderUnavailable
from tests.fakes import FakeProvider, install_fake

HTML_NO_PRICE = """
<html><body>
<a href="//product.suning.com/0070977076/12428260154.html" title="小米 米家智能宠物喂食器2 精准称重">小米 米家智能宠物喂食器2 精准称重 LED大屏</a>
<a href="//product.suning.com/0070112233/9988776655.html">松下 宠物喂食器二代 自动定时定量</a>
</body></html>
"""

HTML_WITH_PRICE = """
<html><body>
<script>window.__INITIAL_STATE__={"items":[{"partNumber":"12428260154","price":"399.00"}]};</script>
<a href="//product.suning.com/0070977076/12428260154.html">小米 米家智能宠物喂食器2 精准称重 LED大屏</a>
</body></html>
"""

def test_parse_titles_without_price():
    items = parse_search_html(HTML_NO_PRICE, "宠物喂食器")
    assert len(items) == 2
    assert items[0]["title"].startswith("小米")
    assert items[0]["url"] == "https://product.suning.com/0070977076/12428260154.html"
    assert items[0]["price_cny"] is None
    assert items[0]["price_note"] == PRICE_MISSING_NOTE
    assert items[0]["is_demo"] is False

HTML_LI_BLOCK = """
<ul><li class="item-wrap 0070977076-12428260154 basic" id="0070977076-12428260154" hasPrice="false">
<div><a title="5L智能大粮仓" href="//product.suning.com/0070977076/12428260154.html">5L智能大粮仓 科学喂养每一餐</a></div>
<div><a href="//product.suning.com/0070977076/12428260154.html">小米 米家智能宠物喂食器2 精准称重 LED高清大屏防潮锁鲜猫咪狗狗可用</a></div>
<div><a>12 评价</a><a>小米旗舰店</a><a>加入购物车</a></div>
</li></ul>
"""

def test_parse_li_block_full_title_and_shop():
    items = parse_search_html(HTML_LI_BLOCK, "宠物喂食器")
    assert len(items) == 1
    assert items[0]["title"].startswith("小米 米家智能宠物喂食器2")
    assert items[0]["shop"] == "小米旗舰店"
    assert items[0]["review_count"] == 12
    assert items[0]["price_cny"] is None  # hasPrice=false，价格异步加载

def test_parse_embedded_price():
    items = parse_search_html(HTML_WITH_PRICE, "宠物喂食器")
    assert items[0]["price_cny"] == 399.0
    assert "苏宁零售价口径" in items[0]["price_note"]

def test_suning_search_and_cache(client, monkeypatch):
    monkeypatch.delenv("SHOPME_OFFLINE", raising=False)
    calls = {"n": 0}
    def fetcher(url):
        calls["n"] += 1
        return HTML_NO_PRICE
    p = SuningProvider(fetcher=fetcher, sleeper=lambda s: None)
    items = p.search("宠物喂食器", limit=10)
    assert len(items) == 2 and calls["n"] == 1
    p.search("宠物喂食器", limit=10)
    assert calls["n"] == 1  # 缓存命中

def test_suning_1688_unsupported(client, monkeypatch):
    monkeypatch.delenv("SHOPME_OFFLINE", raising=False)
    p = SuningProvider(fetcher=lambda url: HTML_NO_PRICE, sleeper=lambda s: None)
    with pytest.raises(ProviderUnavailable) as ei:
        p.search("宠物喂食器", platform="1688")
    assert ei.value.reason_code == "unsupported_platform"

PAYLOAD = {"code": 0, "data": {"numResults": 1000, "result": [
    {"result_type": "video", "data": [
        {"title": "宠物<em class=\"keyword\">喂食器</em>选购指南", "play": 342596,
         "favorites": 1426, "review": 201, "author": "顾得养宠研究社", "bvid": "BV1BCPCz2E5t"},
        {"title": "自动喂食器测评", "play": 2476578, "favorites": 500,
         "review": 88, "author": "金山嘟吧", "bvid": "BV1xx411c7mD"}]},
    {"result_type": "article", "data": []}]}}

def test_bilibili_parse():
    parsed = parse_search_payload(PAYLOAD)
    assert parsed["num_results_capped"] is True
    assert len(parsed["videos"]) == 2
    assert "<em" not in parsed["videos"][0]["title"]
    assert parsed["videos"][0]["play"] == 342596

def test_bilibili_412_backoff_then_success(client, monkeypatch):
    monkeypatch.delenv("SHOPME_OFFLINE", raising=False)
    calls = {"n": 0}
    def fetcher(url):
        calls["n"] += 1
        return (412, {}) if calls["n"] == 1 else (200, PAYLOAD)
    p = BilibiliDemandProvider(fetcher=fetcher, sleeper=lambda s: None)
    res = p.search_demand("宠物喂食器")
    assert res["num_results"] == 1000 and calls["n"] == 2
    res2 = p.search_demand("宠物喂食器")
    assert res2["cached"] is True and calls["n"] == 2

def test_bilibili_412_circuit_break(client, monkeypatch):
    monkeypatch.delenv("SHOPME_OFFLINE", raising=False)
    p = BilibiliDemandProvider(fetcher=lambda url: (412, {}), sleeper=lambda s: None)
    with pytest.raises(ProviderUnavailable):
        p.search_demand("车载收纳盒")

def test_selection_real_partial(client, monkeypatch):
    install_fake(monkeypatch, FakeProvider(mode="suning_like"))
    r = client.post("/api/selection/analyze", json={"keyword": "宠物用品", "market": "domestic", "budget_cny": 10000})
    d = r.json()
    assert d["data_status"] == "real_partial"
    # 企业级语义：无带价样本不再回退演示，明确拒绝结论
    assert d["fallback_demo"] is False
    assert d["selection_status"] == "insufficient_data"
    assert "带价商品样本" in d["missing_items"]
    assert all(c["verdict"] == "insufficient_data" for c in d["candidates"])
    assert d["price_band"] is None
    assert len(d["real_products"]) == 24  # 真实标题集保留
    assert any("无价格" in n for n in d["data_notes"])

def test_analysis_real_partial_critic_and_demand(client, monkeypatch):
    install_fake(monkeypatch, FakeProvider(mode="suning_like"))
    from app.sources import bilibili_demand
    def fake_demand(keyword, limit=5):
        return {"keyword": keyword, "videos": [{"title": "喂食器测评", "play": 100000,
                "favorites": 100, "review": 10, "author": "UP主", "bvid": "BV1",
                "url": "https://www.bilibili.com/video/BV1", "pubdate": None}],
                "num_results": 1000, "num_results_capped": True, "total_play_top": 100000,
                "fetched_at": "2026-12-13T10:00:00+00:00", "is_demo": False,
                "source": "bilibili-demand", "cached": False, "note": "内容热度非销量"}
    monkeypatch.setattr(bilibili_demand, "search_demand", fake_demand)
    d = client.post("/api/analysis/start", json={"question": "宠物喂食器值得做吗", "market": "domestic"}).json()
    assert d["data_status"] == "real_partial"
    assert d["fallback_demo"] is True
    assert any(c["issue_type"] == "data_quality" for c in d["critic"]["unresolved"])
    assert d["confidence"]["components"]["sample_adequacy"]["value"] == 0.0
    assert any(e["kind"] == "demand" for e in d["evidence"])
    assert any(c["kind"] == "demand" for c in d["claims"])
    # 卖点词频仍可从真实标题集计算
    assert d["breakdown"]["sample_count"] == 24 and d["breakdown"]["priced_count"] == 0
    assert d["breakdown"]["selling_points"]

def test_sources_registry_new_entries(client):
    items = {s["id"]: s for s in client.get("/api/sources").json()["items"]}
    assert items["suning"]["ttl_seconds"] == 21600
    assert items["jd-search"]["status"] == "failed"
    assert items["taobao-1688"]["status"] == "needs_login"
    assert items["smzdm"]["status"] == "failed"
