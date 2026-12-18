"""中国节假日/大促日历：holiday-cn 开源数据真实接通（2026-12-17 实测）。

借用对象：NateScarlet/holiday-cn（MIT，国务院放假安排结构化
JSON，jsDelivr CDN 分发）。集成方式：公开 JSON HTTP 调用，不
并入代码。实测 2026-12-17：2026.json 200（raw/jsDelivr 双源）。
电商场景：大促排期（618/双11 前后假期）、物流时效（假期揽收
延迟）、客服排班。
"""
import hashlib
import json
import time as _time
from datetime import datetime, timezone

import httpx

SOURCES = [
    "https://cdn.jsdelivr.net/gh/NateScarlet/holiday-cn@master/{year}.json",
    "https://raw.githubusercontent.com/NateScarlet/holiday-cn/master/{year}.json",
]
CACHE_TTL_SECONDS = 7 * 24 * 3600


class HolidayUpstreamError(Exception):
    pass


def _record_probe(ok, latency_ms, error=None, count=None):
    try:
        from .. import db
        from ..sources.cache_layer import record_probe
        now = datetime.now(timezone.utc).isoformat()
        if ok:
            db.set_source_status("holiday-cn", "connected", now,
                                 f"真请求成功，延迟 {latency_ms}ms",
                                 last_ok_at=now, last_count=count)
            record_probe("holiday-cn", ok=True, latency_ms=latency_ms,
                         count=count, status="connected")
        else:
            db.set_source_status("holiday-cn", "failed", now, str(error)[:200])
            record_probe("holiday-cn", ok=False, latency_ms=latency_ms,
                         count=0, error=str(error), status="failed")
    except Exception:
        pass


def parse_holidays(payload: dict) -> list:
    days = payload.get("days") or []
    out = []
    for d in days:
        if not isinstance(d, dict) or not d.get("date"):
            continue
        out.append({"date": d["date"], "name": d.get("name") or "",
                    "is_off_day": bool(d.get("isOffDay"))})
    if not out:
        raise HolidayUpstreamError("节假日数据为空")
    return out


def _fetch_live(year: int, client=None) -> list:
    from .http_client import make_client
    own = client is None
    client = client or make_client(10.0)
    last_err = None
    try:
        for tpl in SOURCES:
            try:
                r = client.get(tpl.format(year=year))
                r.raise_for_status()
                return parse_holidays(r.json())
            except Exception as e:
                last_err = e
        raise HolidayUpstreamError(f"节假日双源不可用：{type(last_err).__name__}")
    finally:
        if own:
            client.close()


def query_holidays(year: int = None, client=None, force_refresh: bool = False) -> dict:
    year = year or datetime.now(timezone.utc).year
    cache_key = f"holiday-cn|{year}"
    if client is None and not force_refresh:
        from ..sources.cache_layer import cache_lookup
        hit = cache_lookup(cache_key)
        if hit is not None:
            payload, data_time = hit
            return {**payload, "cached": True, "data_time": data_time}
    t0 = _time.monotonic()
    try:
        days = _fetch_live(year, client=client)
    except HolidayUpstreamError as e:
        if client is None:
            _record_probe(False, round((_time.monotonic() - t0) * 1000, 1), error=e)
        raise
    latency = round((_time.monotonic() - t0) * 1000, 1)
    fetched_at = datetime.now(timezone.utc).isoformat()
    digest = hashlib.sha256(json.dumps(days, sort_keys=True).encode()).hexdigest()
    result = {"ok": True, "status": "connected", "source": "holiday-cn",
              "year": year, "days": days, "count": len(days),
              "fetched_at": fetched_at, "data_time": fetched_at,
              "content_hash": digest, "cached": False, "latency_ms": latency,
              "note": "数据 © NateScarlet/holiday-cn（MIT），国务院放假安排口径"}
    if client is None:
        _record_probe(True, latency, count=len(days))
        from ..sources.cache_layer import cache_store
        cache_store(cache_key, str(year), "holiday-cn",
                    {k: v for k, v in result.items() if k not in ("cached", "latency_ms")},
                    CACHE_TTL_SECONDS, fetched_at=fetched_at)
    return result
