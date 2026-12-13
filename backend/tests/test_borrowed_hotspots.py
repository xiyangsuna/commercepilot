"""P0-8 借用整服务：RSSHub / TrendRadar / 抖音可选源与聚合去重。"""
import pytest


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("COMMERCEPILOT_DB_PATH", str(tmp_path / "t.db"))
    monkeypatch.setenv("COMMERCEPILOT_CHECKPOINT_PATH", str(tmp_path / "c.db"))
    for k in ("RSSHUB_BASE_URL", "RSSHUB_USE_PUBLIC", "RSSHUB_ROUTES",
              "TRENDRADAR_FEED_URL", "DOUYIN_API_BASE_URL"):
        monkeypatch.delenv(k, raising=False)
    from app import db
    db.init_db()
    return monkeypatch


RSS_SAMPLE = """<?xml version="1.0"?><rss version="2.0"><channel>
<item><title><![CDATA[车载香氛成冬季爆款]]></title>
<link>https://s.weibo.com/weibo?q=1</link>
<pubDate>Sat, 13 Dec 2026 10:00:00 GMT</pubDate></item>
<item><title>宠物喂食器销量暴涨</title>
<link>https://s.weibo.com/weibo?q=2</link></item>
</channel></rss>"""


class _FakeResp:
    def __init__(self, text="", json_data=None, status=200):
        self.text = text
        self._json = json_data
        self.status_code = status
        self.headers = {"content-type": "application/json"
                        if json_data is not None else "application/rss+xml"}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return self._json


class _FakeClient:
    def __init__(self, routes):
        self.routes = routes
        self.requested = []

    def get(self, url):
        self.requested.append(url)
        for suffix, resp in self.routes.items():
            if url.endswith(suffix):
                return resp
        return _FakeResp(status=404)

    def close(self):
        pass


def test_rsshub_needs_config(env):
    from app.sources.borrowed_hotspots import (NeedsConfigError,
                                               fetch_rsshub, rsshub_status)
    assert rsshub_status()["status"] == "needs_config"
    with pytest.raises(NeedsConfigError):
        fetch_rsshub()


def test_rsshub_public_instance(env):
    env.setenv("RSSHUB_USE_PUBLIC", "1")
    from app.sources.borrowed_hotspots import rsshub_base_url, rsshub_status
    assert rsshub_base_url() == "https://rsshub.app"
    assert rsshub_status()["status"] == "available"


def test_rsshub_fetch_parses_and_tolerates_route_failure(env):
    env.setenv("RSSHUB_BASE_URL", "http://rsshub:1200")
    from app.sources.borrowed_hotspots import fetch_rsshub
    client = _FakeClient({
        "/weibo/search/hot": _FakeResp(text=RSS_SAMPLE),
        "/zhihu/hot": _FakeResp(status=503),
        "/36kr/hot-list": _FakeResp(text=RSS_SAMPLE),
        "/bilibili/popular/all": _FakeResp(status=404),
    })
    items = fetch_rsshub(client=client)
    assert len(items) == 4
    assert {i["platform"] for i in items} == {"weibo", "36kr"}
    assert items[0]["title"] == "车载香氛成冬季爆款"


def test_rsshub_custom_routes(env):
    env.setenv("RSSHUB_BASE_URL", "http://rsshub:1200")
    env.setenv("RSSHUB_ROUTES", "/sspai/matrix|sspai")
    from app.sources.borrowed_hotspots import fetch_rsshub, rsshub_routes
    assert rsshub_routes() == [("/sspai/matrix", "sspai", "sspai·RSSHub")]
    client = _FakeClient({"/sspai/matrix": _FakeResp(text=RSS_SAMPLE)})
    items = fetch_rsshub(client=client)
    assert items and items[0]["platform"] == "sspai"


def test_trendradar_needs_config_and_parse(env):
    from app.sources.borrowed_hotspots import (NeedsConfigError,
                                               fetch_trendradar,
                                               parse_trendradar_feed,
                                               trendradar_status)
    assert trendradar_status()["status"] == "needs_config"
    with pytest.raises(NeedsConfigError):
        fetch_trendradar()
    items = parse_trendradar_feed({"items": [
        {"title": "后备箱收纳热销", "platform": "douyin", "hot": 88,
         "url": "https://example.com/1"},
        {"name": "宠物饮水机上新", "source": "xiaohongshu"}]})
    assert len(items) == 2
    assert items[0]["likes"] == 88
    env.setenv("TRENDRADAR_FEED_URL", "http://trendradar:8080/feed.json")
    client = _FakeClient({"/feed.json": _FakeResp(json_data=[
        {"title": "座椅收纳走红", "platform": "weibo"}])})
    got = fetch_trendradar(client=client)
    assert got[0]["title"] == "座椅收纳走红"


def test_douyin_optional_gray_zone(env):
    from app.sources.borrowed_hotspots import (NeedsConfigError,
                                               douyin_status, fetch_douyin)
    st = douyin_status()
    assert st["status"] == "needs_config"
    assert "灰区" in st["detail"]
    with pytest.raises(NeedsConfigError):
        fetch_douyin()
    env.setenv("DOUYIN_API_BASE_URL", "http://douyin-api:80")
    client = _FakeClient({"/api/douyin/web/fetch_hot_search_result":
        _FakeResp(json_data={"data": {"data": {"word_list": [
            {"word": "车载香氛", "hot_value": 12345}]}}})})
    items = fetch_douyin(client=client)
    assert items[0]["platform"] == "douyin"
    assert items[0]["likes"] == 12345
    assert "灰区" in items[0]["excerpt"]


def test_registry_borrowed_entries_and_spider_risk(env):
    from app.sources.registry import list_sources
    items = {s["id"]: s for s in list_sources()["items"]}
    for sid in ("rsshub", "trendradar", "douyin-evil0ctal"):
        assert sid in items
        assert items[sid]["status"] == "needs_config"
        assert items[sid]["borrowed_service"] is True
    assert "无开源许可证" in items["spider-xhs"]["detail"]
    assert "license_risk" in items["spider-xhs"]


def test_refresh_marks_needs_config_not_failed(env):
    from app.sources.public_sources import refresh_all
    res = refresh_all(force=True)
    by_id = {r["source"]: r for r in res["results"]}
    for sid in ("rsshub", "trendradar", "douyin-evil0ctal"):
        assert by_id[sid]["status"] == "needs_config"
    from app import db
    status = db.get_source_status()
    assert status["rsshub"]["status"] == "needs_config"


def test_aggregate_dedupe_then_watchlist_filter():
    from app.services.watchlist import rank_hotspots
    items = [
        {"id": "a", "topic": "车载香氛成冬季爆款", "category": "汽车用品",
         "heat": 61, "velocity": 3.0, "market": "domestic", "brands": [],
         "platform": "weibo"},
        {"id": "b", "topic": "车载香氛成冬季爆款", "category": "汽车用品",
         "heat": 80, "velocity": 3.4, "market": "domestic", "brands": [],
         "platform": "rsshub"},
        {"id": "c", "topic": "美妆新品发布", "category": "美妆",
         "heat": 99, "velocity": 2.0, "market": "domestic", "brands": [],
         "platform": "weibo"},
    ]
    ranked = rank_hotspots(items, watchlist={"categories": ["汽车用品"]})
    assert len(ranked["items"]) == 2  # 同话题聚合去重
    first = ranked["items"][0]
    assert first["heat"] == 80  # 保留最高热度
    assert set(first["aggregated_sources"]) == {"weibo", "rsshub"}
    assert first["watchlist_match"]["matched"] is True
    assert ranked["matched_count"] == 1
