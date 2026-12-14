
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

def _heat(rec):
    import math
    return round(math.log10((rec.get('likes') or 10)+1)*20, 1)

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


def list_hotspots(market="all", page=1, page_size=20):
    items = [enrich(h) for h in build_hotspots()]
    # 合并导入/真实证据池为热点条目
    extra = []
    for rec in _imports_and_evidence():
        extra.append({"id": f"imp-{len(extra)+1}", "topic": rec.get("title",""), "market": rec.get("market","domestic"),
            "category": rec.get("category","导入"), "heat": _heat(rec), "velocity": _heat(rec),
            "baseline_missing": True, "corroboration_score": 0.33, "source_count": 1, "brands": [],
            "evidence": [{"source": rec.get("platform","import"), "title": rec.get("title",""), "url": rec.get("url",""), "excerpt": rec.get("excerpt","导入证据"), "ts": rec.get("ts") or "", "is_demo": False}],
            "is_demo": False})
    items = extra + items
    if market in ("cross_border","domestic"):
        items = [i for i in items if i["market"]==market]
    items.sort(key=lambda x: x["heat"], reverse=True)
    total=len(items)
    start=(page-1)*page_size
    return {"items": items[start:start+page_size], "total": total, "page": page, "page_size": page_size}

def top_hotspots(market="all", n=5):
    return list_hotspots(market, 1, n)["items"]
