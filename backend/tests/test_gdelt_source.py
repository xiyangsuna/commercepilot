"""GDELT 全球新闻源接入测试：解析/节流/429 降级/缓存/落库三字段。

真实请求验证（2026-12-17）：本机共享出口 IP 对 GDELT 持续
429（节流间隔内亦限流），故解析与节流逻辑以 GDELT DOC 2.0
真实响应形状的 fake transport 覆盖；200 成功路径的落库与
探活口径与 fx/holiday 一致（真请求成功才记 connected）。
"""
import pytest

from app.sources import gdelt
from app.sources.gdelt import (GdeltUpstreamError, fetch_gdelt,
                               parse_articles, query_gdelt_news)

SAMPLE_PAYLOAD = {"articles": [
    {"url": "https://example.com/news/1", "title": "E-commerce sales surge",
     "seendate": "20261217T103045Z", "domain": "example.com",
     "language": "English", "sourcecountry": "United States",
     "socialimage": "https://example.com/img.jpg"},
    {"url": "https://example.org/news/2", "title": "Retail trends 2026",
     "seendate": "20261217T091500Z", "domain": "example.org",
     "language": "English", "sourcecountry": "United Kingdom"},
    {"url": "", "title": "缺 URL 应跳过", "seendate": "20261217T080000Z"},
    {"url": "https://example.net/3", "title": "", "seendate": "20261217T070000Z"},
    "not-a-dict",
]}


class _Resp:
    def __init__(self, status_code=200, payload=None, text=""):
        self.status_code = status_code
        self._payload = payload
        self.text = text

    def raise_for_status(self):
        if self.status_code >= 400:
            import httpx
            raise httpx.HTTPStatusError("err", request=None, response=None)

    def json(self):
        return self._payload


class _FakeClient:
    """按序返回预置响应；记录请求参数。"""

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def get(self, url, params=None):
        self.calls.append((url, params))
        return self.responses.pop(0)

    def close(self):
        pass


class _FakeClock:
    def __init__(self):
        self.t = 1000.0
        self.sleeps = []

    def monotonic(self):
        return self.t

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.t += seconds


@pytest.fixture(autouse=True)
def _reset_throttle():
    gdelt._last_request_at = 0.0
    yield
    gdelt._last_request_at = 0.0


# ---------------------------------------------------------------- 解析层

def test_parse_articles_three_fields_and_shape():
    items = parse_articles(SAMPLE_PAYLOAD, fetched_at="2026-12-17T12:00:00+00:00")
    assert len(items) == 2  # 缺 URL/缺标题/非 dict 行跳过
    it = items[0]
    assert it["source"] == "gdelt-news"
    assert it["data_time"] == "2026-12-17T10:30:45+00:00"  # seendate 解析
    assert it["ts"] == it["data_time"]
    assert len(it["content_hash"]) == 64
    assert it["fetched_at"] == "2026-12-17T12:00:00+00:00"
    assert it["platform"] == "gdelt" and it["market"] == "cross_border"
    assert it["category"] == "全球新闻" and it["truth_tier"] == "api_direct"
    assert it["is_demo"] is False
    assert "example.com" in it["excerpt"] and "United States" in it["excerpt"]
    # 同输入哈希稳定（证据溯源口径）
    again = parse_articles(SAMPLE_PAYLOAD, fetched_at="2026-12-17T12:00:00+00:00")
    assert again[0]["content_hash"] == it["content_hash"]


def test_parse_articles_empty_raises():
    with pytest.raises(GdeltUpstreamError):
        parse_articles({"articles": []})
    with pytest.raises(GdeltUpstreamError):
        parse_articles({})


# ---------------------------------------------------------------- 节流与 429

def test_throttle_enforces_min_interval():
    clock = _FakeClock()
    client = _FakeClient([_Resp(200, SAMPLE_PAYLOAD), _Resp(200, SAMPLE_PAYLOAD)])
    query_gdelt_news(client=client, sleeper=clock.sleep, clock=clock.monotonic)
    # 首次请求：_last_request_at=0，clock=1000 → 无等待
    assert clock.sleeps == []
    clock.t += 1.0  # 1s 后再请求：须补足到 5s
    query_gdelt_news(client=client, sleeper=clock.sleep, clock=clock.monotonic)
    assert clock.sleeps == [pytest.approx(4.0)]


def test_429_retry_once_after_throttle_then_success():
    clock = _FakeClock()
    client = _FakeClient([_Resp(429, text="Please limit requests"),
                          _Resp(200, SAMPLE_PAYLOAD)])
    out = query_gdelt_news(client=client, sleeper=clock.sleep,
                           clock=clock.monotonic)
    assert out["ok"] and out["count"] == 2 and out["cached"] is False
    assert len(client.calls) == 2
    assert clock.sleeps and clock.sleeps[0] == pytest.approx(5.0)


def test_429_twice_honest_failure_no_fabrication():
    clock = _FakeClock()
    client = _FakeClient([_Resp(429, text="limit"), _Resp(429, text="limit")])
    with pytest.raises(GdeltUpstreamError, match="429"):
        query_gdelt_news(client=client, sleeper=clock.sleep,
                         clock=clock.monotonic)
    assert len(client.calls) == 2  # 只退避重试一次，不无限打源站


def test_query_result_carries_evidence_fields():
    client = _FakeClient([_Resp(200, SAMPLE_PAYLOAD)])
    out = query_gdelt_news("ecommerce", client=client)
    assert out["source"] == "gdelt-news" and out["status"] == "connected"
    assert out["data_time"] and len(out["content_hash"]) == 64
    assert out["latency_ms"] is not None
    url, params = client.calls[0]
    assert url == gdelt.DOC_URL
    assert params["mode"] == "ArtList" and params["format"] == "json"
    assert params["query"] == "ecommerce"


# ---------------------------------------------------------------- 缓存

def test_cache_hit_skips_live_request(monkeypatch):
    from app.sources import cache_layer
    cached_payload = {"ok": True, "status": "connected", "source": "gdelt-news",
                      "items": [{"title": "缓存条目"}], "count": 1,
                      "content_hash": "x" * 64}
    monkeypatch.setattr(cache_layer, "cache_lookup",
                        lambda key: (cached_payload, "2026-12-17T10:00:00+00:00"))
    out = query_gdelt_news()
    assert out["cached"] is True and out["count"] == 1
    assert out["data_time"] == "2026-12-17T10:00:00+00:00"


# ---------------------------------------------------------------- 注册与落库

def test_registry_and_fetcher_registered():
    from app.sources.public_sources import FETCHERS, TTL_MAP
    from app.sources.registry import SOURCES
    entry = next(s for s in SOURCES if s["id"] == "gdelt-news")
    assert entry["tier"] == "A" and entry["ttl_seconds"] == 1800
    assert "429" in entry["detail"]  # 限流实测如实登记，不造假 connected
    assert "gdelt-news" in TTL_MAP
    assert any(sid == "gdelt-news" for sid, _, _ in FETCHERS)


def test_refresh_one_persists_evidence_with_three_fields(client, monkeypatch):
    """热点刷新落库：证据池每条带 source/data_time/content_hash，
    源状态 connected 只来自真请求成功。"""
    from app import db
    from app.sources.public_sources import _refresh_one

    fake_client = _FakeClient([_Resp(200, SAMPLE_PAYLOAD)])
    monkeypatch.setattr(gdelt, "_fetch_live",
                        lambda *a, **k: parse_articles(SAMPLE_PAYLOAD))
    result, wrote = _refresh_one(
        "gdelt-news", lambda: fetch_gdelt(client=fake_client), 1800,
        True, {})
    assert result["ok"] and result["count"] == 2 and wrote
    evidence = [e for e in db.list_evidence() if e.get("source") == "gdelt-news"]
    assert len(evidence) == 2
    for ev in evidence:
        assert ev["source"] == "gdelt-news"
        assert ev["data_time"] and ev["content_hash"]
        assert ev["truth_tier"] == "api_direct"
    status = db.get_source_status()["gdelt-news"]
    assert status["status"] == "connected" and status["last_count"] == 2


def test_refresh_one_429_marks_failed_honestly(client, monkeypatch):
    from app import db
    from app.sources.public_sources import _refresh_one

    def boom(*a, **k):
        raise GdeltUpstreamError("GDELT 限流 429")

    monkeypatch.setattr(gdelt, "_fetch_live", boom)
    result, wrote = _refresh_one(
        "gdelt-news", lambda: fetch_gdelt(client=_FakeClient([])), 1800,
        True, {})
    assert not result["ok"] and not wrote
    assert db.get_source_status()["gdelt-news"]["status"] == "failed"
    assert not [e for e in db.list_evidence() if e.get("source") == "gdelt-news"]
