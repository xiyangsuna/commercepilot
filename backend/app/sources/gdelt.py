"""GDELT 全球新闻源：DOC 2.0 公开 API 真实接通（免费无 key）。

借用对象：GDELT Project（api.gdeltproject.org DOC 2.0 API，
全球新闻监测公开数据，免费免密钥）。集成方式：公开 API HTTP
薄客户端，不并入代码。限速口径：1 次/5s/IP，超限返回 429；
本模块以 5s 全局节流 + 30min 落库缓存 + 429 退避重试一次防
限流，失败诚实降级（有新鲜缓存用缓存、无缓存标 failed），
绝不伪造条目。证据等级 api_direct（公开 API 直连，与既有
热点源同口径），每条带 source/data_time/content_hash。

实测记录：2026-12-17 本机共享出口 IP 先多次 429/超时（节流
间隔内亦 429，响应延迟 11–21s，疑出口 IP 被共享流量打满，
期间状态如实 failed），节流窗口恢复后真请求 200 成功：25
条真实新闻，延迟 26450.8ms，刷新落库 25 条证据，注册表
connected。代码路径以节流+缓存保证单 IP 口径合规，200 成功
后才记 connected。
电商场景：跨境舆情/品牌事件/消费趋势佐证（热点/舆情取证
路径，经 public_sources.refresh_all 落证据池）。
"""
import hashlib
import json
import os
import threading
import time as _time
from datetime import datetime, timezone

import httpx

SOURCE_ID = "gdelt-news"
DOC_URL = "https://api.gdeltproject.org/api/v2/doc/doc"
CACHE_TTL_SECONDS = 1800
DEFAULT_QUERY = "(ecommerce OR retail OR shopping) sourcelang:english"
DEFAULT_MAXRECORDS = 25
DEFAULT_TIMESPAN = "3d"
REQUEST_TIMEOUT_S = 45.0  # GDELT 响应实测 12–21s，共享出口下更慢

_throttle_lock = threading.Lock()
_last_request_at = 0.0  # monotonic 时间戳（进程内全局节流）


class GdeltUpstreamError(Exception):
    pass


def min_interval_s() -> float:
    try:
        return max(0.0, float(os.environ.get("GDELT_MIN_INTERVAL_S", "5")))
    except ValueError:
        return 5.0


def default_query() -> str:
    return (os.environ.get("GDELT_QUERY", "").strip() or DEFAULT_QUERY)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _record_probe(ok, latency_ms, error=None, count=None):
    try:
        from .. import db
        from .cache_layer import record_probe
        now = _now_iso()
        if ok:
            db.set_source_status(SOURCE_ID, "connected", now,
                                 f"真请求成功，延迟 {latency_ms}ms",
                                 last_ok_at=now, last_count=count)
            record_probe(SOURCE_ID, ok=True, latency_ms=latency_ms,
                         count=count, status="connected")
        else:
            db.set_source_status(SOURCE_ID, "failed", now, str(error)[:200])
            record_probe(SOURCE_ID, ok=False, latency_ms=latency_ms,
                         count=0, error=str(error), status="failed")
    except Exception:
        pass


def _parse_seendate(raw) -> str:
    """GDELT seendate（YYYYMMDDTHHMMSSZ）→ ISO8601；解析失败回退当前时间。"""
    s = str(raw or "").strip()
    try:
        dt = datetime.strptime(s, "%Y%m%dT%H%M%SZ").replace(
            tzinfo=timezone.utc)
        return dt.isoformat()
    except (ValueError, TypeError):
        return _now_iso()


def parse_articles(payload: dict, fetched_at: str = None) -> list:
    """DOC 2.0 ArtList 响应 → 热点证据条目（带三字段）。

    每条：source=gdelt-news、data_time=文章 seendate、
    content_hash=sha256(源|URL|标题|seendate)。无标题/无 URL
    的行跳过；解析 0 条抛错（结构校验，防假 200 入账）。
    """
    fetched_at = fetched_at or _now_iso()
    items = []
    for art in (payload or {}).get("articles") or []:
        if not isinstance(art, dict):
            continue
        title = str(art.get("title") or "").strip()
        url = str(art.get("url") or "").strip()
        if not title or not url:
            continue
        seendate = str(art.get("seendate") or "")
        data_time = _parse_seendate(seendate)
        domain = str(art.get("domain") or "").strip()
        country = str(art.get("sourcecountry") or "").strip()
        language = str(art.get("language") or "").strip()
        digest = hashlib.sha256(
            f"{SOURCE_ID}|{url}|{title}|{seendate}".encode("utf-8")
        ).hexdigest()
        items.append({
            "platform": "gdelt", "title": title, "url": url,
            "likes": 0,
            "excerpt": (f"{domain} · {country} · GDELT 全球新闻"
                        f"（{language}）").strip(" ·"),
            "ts": data_time, "market": "cross_border",
            "category": "全球新闻",
            "source": SOURCE_ID, "data_time": data_time,
            "fetched_at": fetched_at, "content_hash": digest,
            "truth_tier": "api_direct", "is_demo": False,
        })
    if not items:
        raise GdeltUpstreamError(
            "GDELT 返回 0 条有效文章（可能为限流页/结构变更），不编造条目")
    return items


def _throttle(sleeper=None, clock=None):
    """全局节流：两次真请求间隔 ≥ GDELT_MIN_INTERVAL_S（默认 5s）。"""
    global _last_request_at
    sleeper = sleeper or _time.sleep
    clock = clock or _time.monotonic
    interval = min_interval_s()
    with _throttle_lock:
        wait = interval - (clock() - _last_request_at)
        if wait > 0:
            sleeper(wait)
        _last_request_at = clock()


def _fetch_live(query: str, maxrecords: int, timespan: str, client=None,
                sleeper=None, clock=None) -> list:
    from .public_sources import make_client
    own = client is None
    client = client or make_client(REQUEST_TIMEOUT_S)
    params = {"query": query, "mode": "ArtList",
              "maxrecords": maxrecords, "format": "json",
              "sort": "DateDesc", "timespan": timespan}
    try:
        for attempt in range(2):
            _throttle(sleeper=sleeper, clock=clock)
            try:
                r = client.get(DOC_URL, params=params)
            except httpx.HTTPError as e:
                if attempt == 0:
                    continue  # 瞬时传输错误（连接中断等）节流后重试一次
                raise GdeltUpstreamError(
                    f"GDELT 请求失败：{type(e).__name__}") from None
            if r.status_code == 429:
                if attempt == 0:
                    continue  # 节流退避后重试一次（_throttle 保证间隔）
                raise GdeltUpstreamError(
                    "GDELT 限流 429（1 次/5s/IP）：节流退避重试后仍限流，"
                    "诚实降级（出口 IP 共享流量时需等窗口恢复）")
            try:
                r.raise_for_status()
                payload = r.json()
            except (httpx.HTTPError, ValueError) as e:
                raise GdeltUpstreamError(
                    f"GDELT 响应异常：{type(e).__name__}") from None
            return parse_articles(payload)
        raise GdeltUpstreamError("GDELT 请求未完成")
    finally:
        if own:
            client.close()


def query_gdelt_news(query: str = None, maxrecords: int = DEFAULT_MAXRECORDS,
                     timespan: str = DEFAULT_TIMESPAN, client=None,
                     force_refresh: bool = False, sleeper=None,
                     clock=None) -> dict:
    """GDELT 全球新闻查询（节流+缓存+探活落账，口径同 fx/holiday）。"""
    query = (query or "").strip() or default_query()
    maxrecords = max(1, min(250, int(maxrecords)))
    cache_key = f"gdelt|{query}|{maxrecords}|{timespan}"
    if client is None and not force_refresh:
        from .cache_layer import cache_lookup
        hit = cache_lookup(cache_key)
        if hit is not None:
            payload, data_time = hit
            return {**payload, "cached": True, "data_time": data_time}
    t0 = _time.monotonic()
    try:
        items = _fetch_live(query, maxrecords, timespan, client=client,
                            sleeper=sleeper, clock=clock)
    except GdeltUpstreamError as e:
        if client is None:
            _record_probe(False, round((_time.monotonic() - t0) * 1000, 1),
                          error=e)
        raise
    latency = round((_time.monotonic() - t0) * 1000, 1)
    fetched_at = _now_iso()
    for it in items:
        it["fetched_at"] = fetched_at
    digest = hashlib.sha256(
        json.dumps(items, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()
    result = {"ok": True, "status": "connected", "source": SOURCE_ID,
              "query": query, "items": items, "count": len(items),
              "fetched_at": fetched_at, "data_time": fetched_at,
              "content_hash": digest, "cached": False,
              "latency_ms": latency,
              "note": "GDELT DOC 2.0 公开 API（免密钥，1 次/5s/IP 节流）；"
                      "新闻条目为媒体报道信号，非销量数据"}
    if client is None:
        _record_probe(True, latency, count=len(items))
        from .cache_layer import cache_store
        cache_store(cache_key, query, "gdelt",
                    {k: v for k, v in result.items()
                     if k not in ("cached", "latency_ms")},
                    CACHE_TTL_SECONDS, fetched_at=fetched_at)
    return result


def fetch_gdelt(client=None, sleeper=None, clock=None) -> list:
    """热点刷新取证入口（public_sources.FETCHERS）：返回证据条目列表。"""
    return query_gdelt_news(client=client, sleeper=sleeper,
                            clock=clock)["items"]
