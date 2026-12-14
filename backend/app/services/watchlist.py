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
    stats = velocity_stats(items)
    ranked = []
    for it in items:
        m = match_hotspot(it, flat) if configured else {
            "matched": False, "matched_terms": [], "relevance": 0.0}
        topic = it.get("topic") or it.get("title") or ""
        keyword = m["matched_terms"][0]["term"] if m["matched"] else topic
        ranked.append({**it,
                       "watchlist_match": m,
                       "explanation": explain_hotspot(it, flat, stats),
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


# ================= 深度优化（模块 D）：命中解释 / 选题 / 带入 / 卡片动作 =================
import json as _json
import math as _math


def velocity_stats(items: list) -> dict:
    """本批热点 velocity 的均值/标准差；样本<3 时 z 分不可算。"""
    vals = [float(it.get("velocity") or 0) for it in items]
    n = len(vals)
    if n < 3:
        return {"n": n, "mean": None, "std": None,
                "note": "样本少于 3 条，速度 z 分不可算"}
    mean = sum(vals) / n
    var = sum((v - mean) ** 2 for v in vals) / n
    std = _math.sqrt(var)
    return {"n": n, "mean": round(mean, 4), "std": round(std, 4),
            "note": "z=(velocity-均值)/标准差，z>=1 视为速度异常"}


def explain_hotspot(item: dict, flat_items: list, stats: dict = None) -> dict:
    """命中解释：为什么把这条热点推给商家。

    reasons 每项 {type, label, detail}：
    - watchlist_hit：命中 watchlist 词（词+类型）
    - category_related：关注类目词出现在热点类目/标题（类目相关）
    - velocity_anomaly：velocity z 分 >=1（附数值）
    无命中时 summary 明示全网热度入选，不编造原因。
    """
    m = match_hotspot(item, flat_items)
    reasons = []
    for h in m["matched_terms"]:
        reasons.append({"type": "watchlist_hit",
                        "label": f"命中{h['kind_label']}「{h['term']}」",
                        "detail": {"term": h["term"], "kind": h["kind"]}})
    cat_text = f"{item.get('category') or ''} {item.get('topic') or item.get('title') or ''}"
    for w in flat_items:
        if w.get("kind") == "category":
            term = (w.get("term") or "").strip()
            if term and term in cat_text and not any(
                    r["detail"].get("term") == term for r in reasons):
                reasons.append({"type": "category_related",
                                "label": f"与关注类目「{term}」相关",
                                "detail": {"term": term,
                                           "hotspot_category": item.get("category") or ""}})
    z = None
    if stats and stats.get("std"):
        z = round((float(item.get("velocity") or 0) - stats["mean"]) / stats["std"], 2)
        if z >= 1:
            reasons.append({"type": "velocity_anomaly",
                            "label": f"速度异常（z={z}，速度 {item.get('velocity')}）",
                            "detail": {"z_score": z, "velocity": item.get("velocity"),
                                       "batch_mean": stats["mean"], "batch_std": stats["std"]}})
    if reasons:
        summary = "；".join(r["label"] for r in reasons)
    else:
        summary = "全网热度入选（未命中 watchlist，速度未异常）"
    return {"reasons": reasons, "summary": summary,
            "velocity_z": z, "matched": m["matched"],
            "matched_terms": m["matched_terms"], "relevance": m["relevance"]}


_TOPIC_ANGLES = [
    ("痛点型", "先戳痛点再给解法：开场 3 秒说清「谁在烦什么」，中段演示解法，结尾给购买/收藏理由。"),
    ("测评型", "真实测评结构：交代入手原因与价格，逐项实测打分，优缺点都说，结尾给适合人群结论。"),
    ("场景型", "场景代入结构：把产品放进具体生活场景（通勤/居家/送礼），用前后对比呈现变化。"),
]


def _template_topics(item: dict) -> list:
    topic = (item.get("topic") or item.get("title") or "").strip()
    category = (item.get("category") or "好物").strip()
    brands = [str(b) for b in (item.get("brands") or []) if b]
    brand_hint = f"（可对比 {brands[0]}）" if brands else ""
    out = []
    for platform, hook_tpl, outline_tpl in (
        ("xiaohongshu",
         "开头一句反差/提问钩子，如「{topic}，我替你们试过了」",
         ["封面大字标题+实拍图", "痛点共鸣段（2-3 句）", "实测过程与细节图",
          "优缺点清单", "适合人群+入手建议", "评论区互动问题"]),
        ("douyin",
         "前 3 秒口播钩子，如「别再乱买{category}了，先看这个」",
         ["0-3s 钩子口播", "3-10s 痛点场景演示", "10-25s 产品实测/对比",
          "25-35s 价格与适合人群", "结尾引导评论/收藏"]),
    ):
        for angle, angle_desc in _TOPIC_ANGLES:
            title = {
                "痛点型": f"{topic}：{category}踩坑后才懂的选法{brand_hint}",
                "测评型": f"实测{topic}，值不值得买一篇说清{brand_hint}",
                "场景型": f"把{topic}放进日常场景，变化肉眼可见",
            }[angle]
            out.append({
                "platform": platform,
                "platform_label": "小红书" if platform == "xiaohongshu" else "抖音",
                "angle": angle, "angle_desc": angle_desc,
                "title_angle": title,
                "hook": hook_tpl.format(topic=topic, category=category),
                "outline": outline_tpl,
                "tags": [category, topic[:12], "好物分享", "实测"],
            })
    return out


def _llm_topics(item: dict):
    """LLM 选题（可选）：无可用 provider/解析失败返回 (None, 原因)。"""
    try:
        from ..agents.llm_client import LLMClient
        client = LLMClient()
        if not client.enabled():
            return None, "LLM 未配置（无可用 provider）"
        topic = item.get("topic") or item.get("title") or ""
        category = item.get("category") or ""
        resp = client.chat_json([
            {"role": "system", "content": "你是电商内容策划。只输出 JSON。"},
            {"role": "user", "content": (
                f"热点：{topic}（类目 {category}）。为小红书与抖音各生成 3 条选题"
                "（痛点型/测评型/场景型），JSON 格式："
                '{"topics":[{"platform":"xiaohongshu|douyin","angle":"痛点型",'
                '"title_angle":"标题","hook":"钩子","outline":["分段1"],"tags":["标签"]}]}')}])
        topics = resp.get("topics") if isinstance(resp, dict) else None
        if not topics:
            return None, "LLM 输出无 topics 字段"
        cleaned = []
        for t in topics:
            if t.get("platform") in ("xiaohongshu", "douyin") and t.get("title_angle"):
                cleaned.append({
                    "platform": t["platform"],
                    "platform_label": "小红书" if t["platform"] == "xiaohongshu" else "抖音",
                    "angle": t.get("angle") or "痛点型", "angle_desc": "",
                    "title_angle": t["title_angle"], "hook": t.get("hook") or "",
                    "outline": t.get("outline") or [], "tags": t.get("tags") or []})
        if not cleaned:
            return None, "LLM 选题字段不完整"
        return cleaned, ""
    except Exception as e:  # LLM 失败必须回退模板并明示，不吞错冒充
        return None, f"LLM 调用失败：{type(e).__name__}: {e}"


def content_topics(item: dict, use_llm: bool = True) -> dict:
    """热点 → 内容选题。LLM 可用走 LLM，否则模板并明示 mode 与原因。"""
    if use_llm:
        topics, reason = _llm_topics(item)
        if topics:
            return {"mode": "llm", "mode_note": "由 LLM 生成",
                    "topic": item.get("topic") or item.get("title") or "",
                    "topics": topics}
        fallback_reason = reason
    else:
        fallback_reason = "调用方要求模板模式"
    return {"mode": "template",
            "mode_note": f"规则模板生成（{fallback_reason}）",
            "topic": item.get("topic") or item.get("title") or "",
            "topics": _template_topics(item)}


def ensure_deep_event_schema():
    c = db.conn()
    c.execute("""
    CREATE TABLE IF NOT EXISTS hotspot_seed_events(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        topic TEXT, keyword TEXT, market TEXT, source TEXT,
        explanation TEXT, created_at TEXT)
    """)
    c.execute("""
    CREATE TABLE IF NOT EXISTS hotspot_action_events(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        action TEXT, topic TEXT, detail_json TEXT, created_at TEXT)
    """)
    c.commit()
    c.close()


def record_seed_event(topic: str, keyword: str = "", market: str = "domestic",
                      source: str = "web", explanation: str = "") -> dict:
    """记录热点一键带入选品事件，返回选品参数。"""
    topic = (topic or "").strip()
    if not topic:
        raise ValueError("热点话题不能为空")
    keyword = (keyword or topic).strip()
    ensure_deep_event_schema()
    c = db.conn()
    cur = c.execute(
        "INSERT INTO hotspot_seed_events(topic,keyword,market,source,"
        "explanation,created_at) VALUES(?,?,?,?,?,?)",
        (topic, keyword, market or "domestic", source, explanation, _now()))
    event_id = cur.lastrowid
    c.commit()
    c.close()
    return {"event_id": event_id, "topic": topic,
            "selection_params": {"keyword": keyword, "market": market or "domestic",
                                 "question": f"{keyword} 现在入场做选品晚不晚"},
            "source": source, "created_at": _now()}


def record_action_event(action: str, topic: str, detail: dict = None) -> dict:
    ensure_deep_event_schema()
    c = db.conn()
    cur = c.execute(
        "INSERT INTO hotspot_action_events(action,topic,detail_json,created_at) "
        "VALUES(?,?,?,?)",
        (action, topic or "", _json.dumps(detail or {}, ensure_ascii=False), _now()))
    event_id = cur.lastrowid
    c.commit()
    c.close()
    return {"event_id": event_id, "action": action, "topic": topic}


def list_seed_events(limit: int = 50) -> list:
    ensure_deep_event_schema()
    c = db.conn()
    rows = c.execute("SELECT * FROM hotspot_seed_events ORDER BY id DESC LIMIT ?",
                     (limit,)).fetchall()
    c.close()
    return [dict(r) for r in rows]


def list_action_events(limit: int = 50) -> list:
    ensure_deep_event_schema()
    c = db.conn()
    rows = c.execute("SELECT * FROM hotspot_action_events ORDER BY id DESC LIMIT ?",
                     (limit,)).fetchall()
    c.close()
    out = []
    for r in rows:
        d = dict(r)
        try:
            d["detail"] = _json.loads(d.pop("detail_json") or "{}")
        except ValueError:
            d["detail"] = {}
        out.append(d)
    return out


CARD_ACTIONS = ("to_selection", "ignore", "add_watchlist")


def dispatch_card_action(action: str, topic: str, keyword: str = "",
                         market: str = "domestic", kind: str = "keyword",
                         term: str = "", source: str = "card") -> dict:
    """卡片动作分发（mock 全链路与真实回调共用）。

    to_selection→记录带入事件并返回选品参数；ignore→记录忽略事件；
    add_watchlist→真实写入 watchlist 并记录事件。未知动作抛 ValueError。
    """
    action = (action or "").strip()
    if action not in CARD_ACTIONS:
        raise ValueError("未知卡片动作，请使用 to_selection、ignore 或 add_watchlist")
    topic = (topic or "").strip()
    if not topic:
        raise ValueError("热点话题不能为空")
    market = (market or "domestic").strip()
    if market not in ("domestic", "cross_border", "both"):
        raise ValueError("market 必须是 domestic、cross_border 或 both")
    kind = (kind or "keyword").strip()
    if kind not in KINDS:
        raise ValueError("kind 必须是 category、keyword 或 competitor")
    if action == "to_selection":
        seed = record_seed_event(topic, keyword or topic, market, source=source)
        ev = record_action_event(action, topic, {"keyword": seed["selection_params"]["keyword"]})
        return {"action": action, "ok": True, "seed": seed, "action_event": ev}
    if action == "ignore":
        ev = record_action_event(action, topic, {"note": "商家忽略该热点"})
        return {"action": action, "ok": True, "action_event": ev,
                "note": "已记录忽略，后续日报可据此降权"}
    added = add_item(kind, (term or keyword or topic).strip())
    ev = record_action_event(action, topic, {"watchlist": added})
    return {"action": action, "ok": True, "watchlist": added, "action_event": ev}
