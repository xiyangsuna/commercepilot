"""汇率查询：Frankfurter 免密钥真实接通（2026-12-17 实测）。

借用对象：lineofflight/frankfurter（开源，ECB 参考汇率聚合，
frankfurter.dev）。集成方式：公开 API HTTP 调用（免密钥、无配额，
仅滥用限流），不并入代码。实测 2026-12-17：USD→CNY 6.7118
（date 2026-12-16，ECB 工作日口径）。参考汇率非可成交价，
跨境选品换算时明示口径与日期。备用：ExchangeRate-API open
endpoint（open.er-api.com，免密钥，需署名）。
"""
import hashlib
import json
import time as _time
from datetime import datetime, timezone
from typing import Optional

import httpx

FRANKFURTER_URL = "https://api.frankfurter.dev/v1/latest"
FALLBACK_URL = "https://open.er-api.com/v6/latest"
CACHE_TTL_SECONDS = 6 * 3600
DEFAULT_SYMBOLS = ["CNY", "EUR", "GBP", "JPY", "HKD"]


class FxUpstreamError(Exception):
    pass


def _record_probe(ok, latency_ms, error=None, count=None):
    try:
        from .. import db
        from ..sources.cache_layer import record_probe
        now = datetime.now(timezone.utc).isoformat()
        if ok:
            db.set_source_status("frankfurter-fx", "connected", now,
                                 f"真请求成功，延迟 {latency_ms}ms",
                                 last_ok_at=now, last_count=count)
            record_probe("frankfurter-fx", ok=True, latency_ms=latency_ms,
                         count=count, status="connected")
        else:
            db.set_source_status("frankfurter-fx", "failed", now, str(error)[:200])
            record_probe("frankfurter-fx", ok=False, latency_ms=latency_ms,
                         count=0, error=str(error), status="failed")
    except Exception:
        pass


def parse_frankfurter(payload: dict) -> dict:
    rates = payload.get("rates") or {}
    if not rates:
        raise FxUpstreamError("Frankfurter 返回无汇率数据")
    return {"base": payload.get("base") or "USD", "date": payload.get("date"),
            "rates": {k: float(v) for k, v in rates.items()}}


def parse_fallback(payload: dict) -> dict:
    rates = payload.get("rates") or {}
    if payload.get("result") != "success" or not rates:
        raise FxUpstreamError("ExchangeRate-API 返回异常")
    date = (payload.get("time_last_update_utc") or "")[:16]
    return {"base": payload.get("base_code") or "USD", "date": date,
            "rates": {k: float(v) for k, v in rates.items()}}


def _fetch_live(base: str, symbols: list, client=None) -> dict:
    from .http_client import make_client
    own = client is None
    client = client or make_client(10.0)
    try:
        try:
            r = client.get(FRANKFURTER_URL, params={"base": base, "symbols": ",".join(symbols)})
            r.raise_for_status()
            out = parse_frankfurter(r.json())
            out["provider"] = "frankfurter(ECB)"
            return out
        except Exception:
            r = client.get(f"{FALLBACK_URL}/{base}")
            r.raise_for_status()
            out = parse_fallback(r.json())
            out["rates"] = {k: v for k, v in out["rates"].items() if k in symbols}
            out["provider"] = "exchangerate-api-open"
            return out
    except FxUpstreamError:
        raise
    except (httpx.HTTPError, ValueError) as e:
        raise FxUpstreamError(f"汇率服务暂时不可用：{type(e).__name__}") from None
    finally:
        if own:
            client.close()


def query_fx(base: str = "USD", symbols: Optional[list] = None, client=None,
             force_refresh: bool = False) -> dict:
    symbols = symbols or DEFAULT_SYMBOLS
    cache_key = f"fx|{base}|{','.join(symbols)}"
    if client is None and not force_refresh:
        from ..sources.cache_layer import cache_lookup
        hit = cache_lookup(cache_key)
        if hit is not None:
            payload, data_time = hit
            return {**payload, "cached": True, "data_time": data_time}
    t0 = _time.monotonic()
    try:
        live = _fetch_live(base, symbols, client=client)
    except FxUpstreamError as e:
        if client is None:
            _record_probe(False, round((_time.monotonic() - t0) * 1000, 1), error=e)
        raise
    latency = round((_time.monotonic() - t0) * 1000, 1)
    fetched_at = datetime.now(timezone.utc).isoformat()
    digest = hashlib.sha256(json.dumps(live, sort_keys=True).encode()).hexdigest()
    result = {"ok": True, "status": "connected", "source": "frankfurter-fx",
              **live, "fetched_at": fetched_at, "data_time": fetched_at,
              "content_hash": digest, "cached": False, "latency_ms": latency,
              "note": "ECB 参考汇率（非可成交价），跨境换算请注明日期口径"}
    if client is None:
        _record_probe(True, latency, count=len(live["rates"]))
        from ..sources.cache_layer import cache_store
        cache_store(cache_key, base, "frankfurter-fx",
                    {k: v for k, v in result.items() if k not in ("cached", "latency_ms")},
                    CACHE_TTL_SECONDS, fetched_at=fetched_at)
    return result
