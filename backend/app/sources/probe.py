"""数据源真探活（enterprise-pg-demock C 线）：状态只来自真实请求。

- 热点源探活在 public_sources.refresh_all（真请求入库）。
- 价格源探活在此：对每个 DomesticPriceProvider 做一次真实搜索
  （force_refresh 绕缓存，测真实延迟），结果写入 source_status +
  探活元数据（cache_layer.record_probe）。状态映射诚实口径：
  - 有条目 → connected（真请求成功，含条数与延迟）
  - 空结果（联盟库无结果信号）→ connected，detail 明示「接口通、
    联盟库无结果（长尾货未参加推广）」，不冒充有数据
  - needs_key / needs_license / needs_config → 原样状态（非故障）
  - 其余失败 → failed（保留旧 last_ok_at/last_count）
- 探活带 TTL 节流（默认 1h，CP_SOURCE_PROBE_TTL_S 可配）：TTL 内
  未 force 时跳过真请求，避免自动化高频探活打源站。
"""
import os
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeout
from datetime import datetime, timezone

from .. import db
from .cache_layer import get_probe, probe_age_seconds, record_probe
from .domestic_price import ProviderUnavailable, _call_search, get_providers

PROBE_KEYWORD = "宠物用品"
PROBE_LIMIT = 3


def _now():
    return datetime.now(timezone.utc).isoformat()


def probe_ttl_seconds():
    try:
        return max(0.0, float(os.environ.get("CP_SOURCE_PROBE_TTL_S", "3600")))
    except ValueError:
        return 3600.0


def _probe_timeout_s():
    # 探活是后台健康检查（非用户路径）：苏宁 DS 分批取价含强制间隔、
    # SMZDM 多实例轮试、Open Prices 慢接口，45s 才够单源真探活完成。
    try:
        return max(5.0, min(120.0, float(os.environ.get("CP_SOURCE_PROBE_TIMEOUT_S", "45"))))
    except ValueError:
        return 45.0


def _probe_one(provider):
    """单源真探活：返回结果 dict 并落 source_status + 探活元数据。

    先走缓存路径：有新鲜缓存（探活 TTL 内拉取成功过）即以缓存数据
    时间判 connected（detail 明示「缓存探活」）；无新鲜缓存才
    force_refresh 真请求测真实延迟。
    """
    sid = provider.name
    keyword = getattr(provider, "probe_keyword", PROBE_KEYWORD)
    t0 = time.monotonic()
    try:
        items = _call_search(provider, keyword, None, PROBE_LIMIT, False)
        latency = round((time.monotonic() - t0) * 1000, 1)
        cached_items = bool(items) and all(
            isinstance(it, dict) and it.get("from_cache") for it in items)
        if cached_items:
            data_time = min(str(it.get("fetched_at")) for it in items if it.get("fetched_at"))
            from .cache_layer import _parse_iso
            parsed = _parse_iso(data_time)
            age = (datetime.now(timezone.utc) - parsed).total_seconds() if parsed else None
            if age is not None and age < probe_ttl_seconds():
                now = _now()
                detail = (f"缓存探活：数据时间 {data_time}（{int(age)}s 前真拉取成功），"
                          f"{len(items)} 条，缓存命中 {latency}ms")
                db.set_source_status(sid, "connected", now, detail,
                                     last_ok_at=data_time, last_count=len(items))
                record_probe(sid, ok=True, latency_ms=latency, count=len(items),
                             status="connected", detail=detail)
                return {"source": sid, "ok": True, "status": "connected",
                        "count": len(items), "latency_ms": latency,
                        "error": None, "skipped": False, "cached": True,
                        "last_ok_at": data_time}
            # 缓存数据已超探活 TTL：真请求复验
            t0 = time.monotonic()
            items = _call_search(provider, keyword, None, PROBE_LIMIT, True)
            latency = round((time.monotonic() - t0) * 1000, 1)
        # live 结果（缓存未命中真拉取，或复验真拉取）走下方统一落状态
        count = len(items or [])
        now = _now()
        if count:
            detail = f"真探活成功：关键词「{keyword}」返回 {count} 条，延迟 {latency}ms"
        else:
            note = getattr(provider, "empty_note", "") or "接口通但无结果"
            detail = f"真探活：接口连通，{note}（延迟 {latency}ms）"
        db.set_source_status(sid, "connected", now, detail,
                             last_ok_at=now, last_count=count)
        record_probe(sid, ok=True, latency_ms=latency, count=count,
                     status="connected", detail=detail)
        return {"source": sid, "ok": True, "status": "connected",
                "count": count, "latency_ms": latency, "error": None,
                "skipped": False, "last_ok_at": now}
    except ProviderUnavailable as e:
        latency = round((time.monotonic() - t0) * 1000, 1)
        now = _now()
        status = e.reason_code if e.reason_code in (
            "needs_key", "needs_license", "needs_config") else "failed"
        db.set_source_status(sid, status, now, e.message[:300])
        record_probe(sid, ok=False, latency_ms=latency, count=0,
                     error=e.message, status=status)
        return {"source": sid, "ok": False, "status": status, "count": 0,
                "latency_ms": latency, "error": e.message[:300],
                "skipped": False}
    except Exception as e:  # 源实现异常：如实 failed，不冒充
        latency = round((time.monotonic() - t0) * 1000, 1)
        now = _now()
        msg = f"{type(e).__name__}: {e}"
        db.set_source_status(sid, "failed", now, msg[:300])
        record_probe(sid, ok=False, latency_ms=latency, count=0,
                     error=msg, status="failed")
        return {"source": sid, "ok": False, "status": "failed", "count": 0,
                "latency_ms": latency, "error": msg[:300], "skipped": False}


def probe_price_sources(force=False):
    """并行探活全部价格源；TTL 内未 force 的源跳过真请求（回最近结果）。"""
    providers = get_providers()
    ttl = probe_ttl_seconds()
    results = []
    to_probe = []
    for p in providers:
        probe = get_probe(p.name)
        age = probe_age_seconds(probe)
        if not force and probe is not None and age is not None and age < ttl:
            results.append({"source": p.name, "ok": bool(probe.get("ok")),
                            "status": probe.get("status") or "connected",
                            "count": probe.get("count") or 0,
                            "latency_ms": probe.get("latency_ms"),
                            "error": probe.get("error"), "skipped": True,
                            "cached": True, "last_ok_at": probe.get("checked_at")})
        else:
            to_probe.append(p)
    if to_probe:
        timeout_s = _probe_timeout_s()
        pool = ThreadPoolExecutor(max_workers=min(8, len(to_probe)),
                                  thread_name_prefix="cp-src-probe")
        try:
            deadline = time.monotonic() + timeout_s
            futures = {pool.submit(_probe_one, p): p for p in to_probe}
            for fut, p in futures.items():
                try:
                    results.append(fut.result(
                        timeout=max(0.0, deadline - time.monotonic())))
                except FuturesTimeout:
                    now = _now()
                    msg = f"探活超时（>{timeout_s:.0f}s）"
                    db.set_source_status(p.name, "failed", now, msg)
                    record_probe(p.name, ok=False,
                                 latency_ms=round(timeout_s * 1000, 1),
                                 count=0, error=msg, status="failed")
                    results.append({"source": p.name, "ok": False,
                                    "status": "failed", "count": 0,
                                    "latency_ms": round(timeout_s * 1000, 1),
                                    "error": msg, "skipped": False})
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
    order = {p.name: i for i, p in enumerate(providers)}
    results.sort(key=lambda r: order.get(r["source"], 999))
    return {"results": results}
