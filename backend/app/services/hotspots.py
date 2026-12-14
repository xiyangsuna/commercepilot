
from ..seed import build_hotspots
from .. import db
from . import perf_cache

EPSILON = 1e-6
TIER_WEIGHTS = {"A": 1.0, "B": 0.8, "MCP": 0.8, "C": 0.6, "demo": 0.4}

def velocity(current: float, baseline_7d: float):
    """velocity = current / max(baseline, epsilon)；基线为 0 时 velocity=current 并标注 baseline_missing。"""
    if baseline_7d == 0:
        return float(current), True
    return round(current / max(baseline_7d, EPSILON), 4), False

def corroboration_score(evidence: list) -> float:
    """佐证分：独立来源数 × 层级权重求和归一化到 0-1。A 层真实源权重高于演示源。"""
    sources = {}
    for e in evidence:
        w = 0.4 if e.get("is_demo") else 1.0
        sources[e["source"]] = max(sources.get(e["source"], 0), w)
    raw = sum(sources.values())
    return round(min(1.0, raw / 3.0), 4)

def enrich(h: dict) -> dict:
    v, missing = velocity(h["heat"], h.get("baseline_7d", 0))
    return {"id": h["id"], "topic": h["topic"], "market": h["market"], "category": h["category"],
            "heat": h["heat"], "velocity": v, "baseline_missing": missing,
            "corroboration_score": corroboration_score(h["evidence"]),
            "source_count": len({e["source"] for e in h["evidence"]}),
            "brands": h["brands"], "evidence": h["evidence"], "is_demo": h.get("is_demo", True)}

def _numeric(value, default=10.0):
    """把外部源的热度值稳健解析为非负数。

    真实源可能返回 ``"144 万热度"``、``"1,234"``、``"3.2亿"`` 等字符串；
    解析失败时回退默认值，避免一条坏记录打挂整个热点列表。
    """
    import math
    import re

    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        number = float(value)
        return number if math.isfinite(number) and number >= 0 else default
    if not isinstance(value, str):
        return default
    text = value.strip().replace(",", "").replace("，", "")
    match = re.search(r"\d+(?:\.\d+)?", text)
    if not match:
        return default
    number = float(match.group(0))
    suffix = text[match.end():]
    if "亿" in suffix:
        number *= 100_000_000
    elif "万" in suffix:
        number *= 10_000
    elif "千" in suffix:
        number *= 1_000
    return number if math.isfinite(number) and number >= 0 else default


def _heat(rec):
    import math
    return round(math.log10(_numeric(rec.get('likes')) + 1) * 20, 1)

def _imports_and_evidence():
    """导入/证据池记录（deep2-perf：线程复用连接替代 db.list_* 双连接）。"""
    import json as _json
    c = perf_cache.thread_conn()
    out = []
    for table in ("imports", "evidence"):
        try:
            rows = c.execute(
                f"SELECT record_json FROM {table} ORDER BY id DESC").fetchall()
            out.extend(_json.loads(r[0]) for r in rows)
        except Exception:
            continue
    return out


# 热点全量聚合缓存（perf-2026-12-14）：证据池全表扫描+排序每请求重复做，
# 20 秒 TTL 内复用全量结果再分页；导入/刷新写入后可调 invalidate_hotspots_cache。
import time as _time
from datetime import datetime as _datetime, timezone as _timezone

_hotspots_cache = perf_cache.TTLCache(ttl=20.0)


def invalidate_hotspots_cache():
    _hotspots_cache.invalidate()


def _all_hotspot_items(market="all"):
    hit = _hotspots_cache.get(market)
    if hit is not None:
        return hit
    items = _compute_hotspot_items(market)
    payload = {"items": items,
               "data_time": _datetime.now(_timezone.utc).isoformat()}
    return _hotspots_cache.set(market, payload)


def list_hotspots(market="all", page=1, page_size=20):
    # 内部调用也做安全钳制；HTTP 层另以 Query 约束返回 422。
    try:
        page = max(1, int(page))
    except (TypeError, ValueError):
        page = 1
    try:
        page_size = min(100, max(1, int(page_size)))
    except (TypeError, ValueError):
        page_size = 20
    payload = _all_hotspot_items(market)
    items = payload["items"]
    total = len(items)
    start = (page - 1) * page_size
    return {"items": items[start:start + page_size], "total": total, "page": page,
            "page_size": page_size, "data_time": payload["data_time"]}


def _compute_hotspot_items(market="all"):
    items = []
    for h in build_hotspots():
        try:
            items.append(enrich(h))
        except Exception:
            continue
    # 合并导入/真实证据池为热点条目；单条坏记录只跳过自身，不打挂列表。
    extra = []
    for rec in _imports_and_evidence():
        if not isinstance(rec, dict):
            continue
        try:
            heat = _heat(rec)
            extra.append({"id": f"imp-{len(extra)+1}", "topic": rec.get("title",""), "market": rec.get("market","domestic"),
                "category": rec.get("category","导入"), "heat": heat, "velocity": heat,
                "baseline_missing": True, "corroboration_score": 0.33, "source_count": 1, "brands": [],
                "evidence": [{"source": rec.get("platform","import"), "title": rec.get("title",""), "url": rec.get("url",""), "excerpt": rec.get("excerpt","导入证据"), "ts": rec.get("ts") or "", "is_demo": False}],
                "is_demo": False})
        except Exception:
            continue
    items = extra + items
    if market in ("cross_border","domestic"):
        items = [i for i in items if i["market"]==market]
    items.sort(key=lambda x: _numeric(x.get("heat"), 0), reverse=True)
    return items

def top_hotspots(market="all", n=5):
    return list_hotspots(market, 1, n)["items"]
