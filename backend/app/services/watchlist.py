"""商家 watchlist（企业级 P0-8）：关注类目/关键词/竞品词配置与热点相关性排序。

热点日报按 watchlist 过滤排序：命中条目优先并标注命中词，未命中
降权保留；每条附一键选品分析参数。watchlist 为空时退回全网热度
排序并明示未配置。
"""
from datetime import datetime, timezone

from .. import db

KINDS = ("category", "keyword", "competitor")
KIND_WEIGHTS = {"category": 1.0, "keyword": 0.8, "competitor": 0.6}
KIND_LABELS = {"category": "关注类目", "keyword": "关键词",
               "competitor": "竞品词"}


def _now():
    return datetime.now(timezone.utc).isoformat()


def ensure_watchlist_schema():
    c = db.conn()
    c.execute("""
    CREATE TABLE IF NOT EXISTS watchlist_items(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        kind TEXT, term TEXT, created_at TEXT,
        UNIQUE(kind, term))
    """)
    c.commit()
    c.close()


def add_item(kind: str, term: str) -> dict:
    if kind not in KINDS:
        raise ValueError(f"kind 必须是 {KINDS} 之一: {kind!r}")
    term = (term or "").strip()
    if not term:
        raise ValueError("关注词不能为空")
    ensure_watchlist_schema()
    c = db.conn()
    cur = c.execute(
        "INSERT OR IGNORE INTO watchlist_items(kind,term,created_at) "
        "VALUES(?,?,?)", (kind, term, _now()))
    created = bool(cur.rowcount)
    row = c.execute(
        "SELECT * FROM watchlist_items WHERE kind=? AND term=?",
        (kind, term)).fetchone()
    c.commit()
    c.close()
    return {"id": row["id"], "kind": kind, "term": term,
            "created": created, "created_at": row["created_at"]}


def remove_item(item_id: int = None, kind: str = "", term: str = "") -> bool:
    ensure_watchlist_schema()
    c = db.conn()
    if item_id is not None:
        cur = c.execute("DELETE FROM watchlist_items WHERE id=?", (item_id,))
    else:
        cur = c.execute(
            "DELETE FROM watchlist_items WHERE kind=? AND term=?",
            (kind, (term or "").strip()))
    c.commit()
    n = cur.rowcount
    c.close()
    return n > 0


def list_items() -> dict:
    ensure_watchlist_schema()
    c = db.conn()
    rows = c.execute(
        "SELECT * FROM watchlist_items ORDER BY kind, id").fetchall()
    c.close()
    items = [{"id": r["id"], "kind": r["kind"], "term": r["term"],
              "kind_label": KIND_LABELS.get(r["kind"], r["kind"]),
              "created_at": r["created_at"]} for r in rows]
    grouped = {"categories": [], "keywords": [], "competitors": []}
    key = {"category": "categories", "keyword": "keywords",
           "competitor": "competitors"}
    for it in items:
        grouped[key[it["kind"]]].append(it["term"])
    return {"items": items, **grouped, "total": len(items)}


def _flat_items(watchlist: dict = None) -> list:
    """归一化 watchlist 输入为 [{kind, term}]。None 时读库。"""
    if watchlist is None:
        return list_items()["items"]
    if isinstance(watchlist, dict) and "items" in watchlist:
        return watchlist["items"]
    flat = []
    if isinstance(watchlist, dict):
        for kind, field in (("category", "categories"),
                            ("keyword", "keywords"),
                            ("competitor", "competitors")):
            for term in watchlist.get(field, []) or []:
                flat.append({"kind": kind, "term": term})
        for kind in KINDS:
            for term in watchlist.get(kind, []) or []:
                flat.append({"kind": kind, "term": term})
    return flat


def match_hotspot(item: dict, flat_items: list) -> dict:
    """单条热点与 watchlist 的相关性：子串命中 topic/category/brands。"""
    text = " ".join([
        str(item.get("topic") or item.get("title") or ""),
        str(item.get("category") or ""),
        " ".join(str(b) for b in (item.get("brands") or [])),
    ])
    hits = []
    for w in flat_items:
        term = (w.get("term") or "").strip()
        if term and term in text:
            hits.append({"term": term, "kind": w["kind"],
                         "kind_label": KIND_LABELS.get(w["kind"], w["kind"])})
    if not hits:
        return {"matched": False, "matched_terms": [], "relevance": 0.0}
    relevance = max(KIND_WEIGHTS.get(h["kind"], 0.5) for h in hits) \
        + 0.1 * (len(hits) - 1)
    return {"matched": True, "matched_terms": hits,
            "relevance": round(min(relevance, 1.5), 4)}


def dedupe_aggregated(items: list) -> list:
    """聚合去重：同话题（归一化标题）合并为一条，保留最高热度，
    合并来源平台与证据计数。watchlist 过滤在聚合后统一做。"""
    by_topic = {}
    order = []
    for it in items:
        topic = (it.get("topic") or it.get("title") or "").strip()
        key = "".join(topic.split()).lower()
        if not key:
            continue
        if key not in by_topic:
            by_topic[key] = {**it, "aggregated_sources": []}
            order.append(key)
        cur = by_topic[key]
        src = it.get("platform") or (it.get("evidence") or [{}])[0].get("source")
        if src and src not in cur["aggregated_sources"]:
            cur["aggregated_sources"].append(src)
        if (it.get("heat") or 0) > (cur.get("heat") or 0):
            keep_sources = cur["aggregated_sources"]
            cur.update(it)
            cur["aggregated_sources"] = keep_sources
        cur["source_count"] = max(cur.get("source_count") or 0,
                                  len(cur["aggregated_sources"]))
    return [by_topic[k] for k in order]


def rank_hotspots(items: list, watchlist: dict = None,
                  limit: int = None) -> dict:
    """商家化排序：先聚合去重，再 watchlist 过滤（命中优先，
    未命中降权保留）。

    返回 {watchlist_configured, items: [{..., watchlist_match,
    analysis_params: {keyword, market}}]}。
    """
    items = dedupe_aggregated(items)
    flat = _flat_items(watchlist)
    configured = bool(flat)
    ranked = []
    for it in items:
        m = match_hotspot(it, flat) if configured else {
            "matched": False, "matched_terms": [], "relevance": 0.0}
        topic = it.get("topic") or it.get("title") or ""
        keyword = m["matched_terms"][0]["term"] if m["matched"] else topic
        ranked.append({**it,
                       "watchlist_match": m,
                       "analysis_params": {
                           "keyword": keyword,
                           "market": it.get("market") or "domestic",
                           "question": f"{keyword} 现在入场做选品晚不晚"}})
    ranked.sort(key=lambda x: (
        0 if x["watchlist_match"]["matched"] else 1,
        -x["watchlist_match"]["relevance"],
        -(x.get("heat") or 0),
        -(x.get("velocity") or 0)))
    if limit:
        ranked = ranked[:limit]
    return {"watchlist_configured": configured,
            "matched_count": sum(1 for r in ranked
                                 if r["watchlist_match"]["matched"]),
            "items": ranked}
