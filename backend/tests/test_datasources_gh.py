"""S 线 GitHub 借用数据源测试：解析/降级 mock 路径（deep2-datasources）。"""
import pytest

from app.sources.domestic_price import ProviderUnavailable
from app.sources.gh_dailyhot import dailyhot_status, parse_dailyhot_payload
from app.sources.gh_newsnow import newsnow_status, parse_newsnow_payload
from app.sources.gh_openprices import GhOpenPricesProvider, latest_price
from app.sources.gh_smzdm import (GhSmzdmProvider, detect_mall,
                                  feed_items_to_samples, parse_title_price)
from app.sources.gh_suning_price import (GhSuningPriceProvider, build_ds_url,
                                         parse_datasku, parse_ds_jsonp)

# ---------- NewsNow ----------

def test_newsnow_parse_items():
    payload = {"status": "success", "items": [
        {"title": "头条新闻一", "url": "https://www.toutiao.com/a1", "extra": {"info": "123万"}},
        {"title": "", "url": "https://x"},
        {"title": "头条新闻二", "mobileUrl": "https://m.toutiao.com/a2"},
    ]}
    items = parse_newsnow_payload(payload, "toutiao", "今日头条·NewsNow")
    assert len(items) == 2
    assert items[0]["platform"] == "toutiao" and items[0]["likes"] == "123万"
    assert items[1]["url"] == "https://m.toutiao.com/a2"


def test_newsnow_parse_empty_raises():
    with pytest.raises(ValueError):
        parse_newsnow_payload({"items": []}, "baidu", "百度热搜·NewsNow")


def test_newsnow_status_public_default(monkeypatch):
    monkeypatch.delenv("NEWSNOW_BASE_URL", raising=False)
    st = newsnow_status()
    assert st["status"] == "available" and "newsnow.busiyi.world" in st["detail"]


# ---------- DailyHotApi ----------

def test_dailyhot_parse_items():
    payload = {"code": 200, "data": [
        {"title": "知乎热榜一", "url": "https://www.zhihu.com/q/1", "hot": 999},
        {"title": "知乎热榜二", "mobileUrl": "https://m.zhihu.com/q/2"},
    ]}
    items = parse_dailyhot_payload(payload, "zhihu", "知乎热榜·DailyHotApi")
    assert len(items) == 2 and items[0]["likes"] == 999


def test_dailyhot_needs_config_without_base(monkeypatch):
    monkeypatch.delenv("DAILYHOT_BASE_URL", raising=False)
    st = dailyhot_status()
    assert st["status"] == "needs_config"
    from app.sources.borrowed_hotspots import NeedsConfigError
    from app.sources.gh_dailyhot import fetch_dailyhot
    with pytest.raises(NeedsConfigError):
        fetch_dailyhot()


def test_dailyhot_status_available_with_base(monkeypatch):
    monkeypatch.setenv("DAILYHOT_BASE_URL", "http://localhost:6688")
    assert dailyhot_status()["status"] == "available"


# ---------- 苏宁 DS 带价 ----------

SEARCH_HTML = """
<ul>
<li class="item-wrap 0070977076-12428260154"><a href="#">小米 米家智能宠物喂食器2 精准称重</a><a>小米旗舰店</a><span class="def-price" datasku="12428260154|||||0070977076||"></span></li>
<li class="item-wrap 0010327809-12447027681"><a href="#">松下宠物喂食器二代自动猫喂食器</a><a>松下小家电苏宁旗舰店</a><span class="def-price" datasku="12447027681||ssl|||0010327809||"></span></li>
</ul>
"""

DS_JSONP = 'ds0000000001234({"status":200,"rs":[{"cmmdtyCode":"000000012428260154","price":"489.00"},{"cmmdtyCode":"000000012447027681","price":"799.00"}]});'


def test_parse_datasku_morevendor_mapping():
    dmap = parse_datasku(SEARCH_HTML)
    assert dmap["12428260154"] == {"type": "2", "supplier_code": "0070977076"}
    assert dmap["12447027681"]["supplier_code"] == "0010327809"


def test_build_ds_url_general_for_tile():
    dmap = parse_datasku(SEARCH_HTML)
    url = build_ds_url(dmap, ["12428260154"])
    assert url.startswith("https://ds.suning.com/ds/generalForTile/000000012428260154________-025-2-0070977076-1--")


def test_parse_ds_jsonp():
    prices = parse_ds_jsonp(DS_JSONP)
    assert prices == {"12428260154": 489.0, "12447027681": 799.0}
    with pytest.raises(ValueError):
        parse_ds_jsonp("<html>error</html>")


def test_suning_price_provider_priced_samples():
    def fetcher(url):
        return DS_JSONP if "ds.suning.com" in url else SEARCH_HTML
    provider = GhSuningPriceProvider(fetcher=fetcher, sleeper=lambda s: None)
    items = provider.search("宠物喂食器-隔离A")
    assert len(items) == 2
    assert all(i["price_cny"] is not None for i in items)
    assert items[0]["price_cny"] == 489.0 and items[0]["source"] == "gh-suning-price"
    assert "ds.suning.com" in items[0]["price_note"]


def test_suning_price_provider_ds_failure_degrades():
    def fetcher(url):
        if "ds.suning.com" in url:
            raise ProviderUnavailable("unreachable", "苏宁 HTTP 404")
        return SEARCH_HTML
    provider = GhSuningPriceProvider(fetcher=fetcher, sleeper=lambda s: None)
    with pytest.raises(ProviderUnavailable) as exc:
        provider.search("宠物喂食器-DS失败")
    assert exc.value.reason_code == "unreachable"


def test_suning_price_provider_unsupported_1688():
    provider = GhSuningPriceProvider(fetcher=lambda u: "", sleeper=lambda s: None)
    with pytest.raises(ProviderUnavailable) as exc:
        provider.search("x", platform="1688")
    assert exc.value.reason_code == "unsupported_platform"


# ---------- SMZDM 好价 ----------

def test_parse_title_price():
    assert parse_title_price("iPhone 15 Pro 256GB 7351.01元（需用券）") == 7351.01
    assert parse_title_price("仓鼠饮水喂食器 - 10.5元") == 10.5
    assert parse_title_price("无价格标题") is None


def test_detect_mall():
    assert detect_mall("京东此款目前活动售价") == "jd"
    assert detect_mall("天猫精选好价") == "tmall"
    assert detect_mall("普通标题") == "smzdm"


SMZDM_RSS = """<?xml version="1.0"?><rss><channel>
<item><title>霍曼宠物智能喂食器 - 279.3元</title><link>https://www.smzdm.com/p/1</link><pubDate>Mon, 14 Dec 2026 00:00:00 GMT</pubDate></item>
<item><title>无价好文推荐</title><link>https://www.smzdm.com/p/2</link></item>
</channel></rss>"""


def test_smzdm_provider_priced_and_unpriced():
    provider = GhSmzdmProvider(fetcher=lambda url: SMZDM_RSS,
                               sleeper=lambda s: None, bases=["https://rsshub.example"])
    items = provider.search("宠物喂食器-SMZDM")
    assert len(items) == 2
    assert items[0]["price_cny"] == 279.3
    assert items[1]["price_cny"] is None and "未明示" in items[1]["price_note"]


def test_smzdm_provider_all_instances_fail():
    def fetcher(url):
        raise ProviderUnavailable("unreachable", "HTTP 503")
    provider = GhSmzdmProvider(fetcher=fetcher, sleeper=lambda s: None,
                               bases=["https://a.example", "https://b.example"])
    with pytest.raises(ProviderUnavailable) as exc:
        provider.search("宠物喂食器-全失败")
    assert exc.value.reason_code == "unreachable"
    assert "自托管 RSSHub" in exc.value.message


def test_smzdm_feed_items_to_samples():
    samples = feed_items_to_samples(
        [{"title": "京东好价 99元", "url": "https://www.smzdm.com/p/9", "excerpt": ""}], "x")
    assert samples[0]["platform"] == "jd" and samples[0]["price_cny"] == 99.0


# ---------- Open Prices ----------

def test_latest_price_picks_newest():
    rows = [{"price": 3.21, "date": "2024-01-11"}, {"price": 3.99, "date": "2025-12-24"},
            {"price": None, "date": "2026-01-01"}]
    assert latest_price(rows)["price"] == 3.99
    assert latest_price([]) is None


def test_openprices_provider_sample_fields():
    def fetcher(url):
        if "search.openfoodfacts.org" in url:
            return {"hits": [{"code": "3017620422003", "product_name": "Nutella", "brands": "Ferrero"}]}
        return {"items": [{"price": 3.99, "currency": "USD", "date": "2025-12-24",
                           "product_code": "3017620422003"}]}
    provider = GhOpenPricesProvider(fetcher=fetcher, sleeper=lambda s: None)
    items = provider.search("nutella")
    assert len(items) == 1
    assert items[0]["price_amount"] == 3.99 and items[0]["currency"] == "USD"
    assert items[0]["price_cny"] is None  # 不做汇率换算冒充人民币价
    assert "ODbL" in items[0]["price_note"] and "2025-12-24" in items[0]["price_note"]


def test_openprices_provider_no_price_record():
    def fetcher(url):
        if "search.openfoodfacts.org" in url:
            return {"hits": [{"code": "0001", "product_name": "X"}]}
        return {"items": []}
    provider = GhOpenPricesProvider(fetcher=fetcher, sleeper=lambda s: None)
    with pytest.raises(ProviderUnavailable):
        provider.search("x")


def test_openprices_provider_domestic_platform_unsupported():
    provider = GhOpenPricesProvider(fetcher=lambda u: {}, sleeper=lambda s: None)
    with pytest.raises(ProviderUnavailable) as exc:
        provider.search("x", platform="jd")
    assert exc.value.reason_code == "unsupported_platform"


# ---------- 注册与回退链 ----------

def test_registry_contains_gh_sources():
    from app.sources.registry import list_sources
    ids = {s["id"] for s in list_sources()["items"]}
    assert {"gh-newsnow", "gh-dailyhot", "gh-suning-price", "gh-smzdm", "gh-openprices"} <= ids


def test_fallback_chain_includes_gh_providers():
    from app.sources.domestic_price import get_providers
    names = [p.name for p in get_providers()]
    assert names.index("gh-suning-price") < names.index("suning")
    assert names.index("gh-smzdm") < names.index("suning")
    assert "gh-openprices" in names
