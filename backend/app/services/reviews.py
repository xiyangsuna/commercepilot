"""评价管理（客户中心，domain-p1）。

评价实体：平台、商品名、可空关联在售商品 id、评分、评价内容、评价
时间、买家昵称（脱敏存储）、情感标签（好评/中评/差评：评分映射+
关键词规则）、归因标签（质量/物流/描述不符/价格/服务/包装/尺码/
其他：关键词规则打标，主归因+全部命中）、处理状态（未处理/已回复/
已改进）。

接口（p1_router 挂载）：
    POST /api/reviews/import                  CSV 导入（列名映射+哈希去重）
    GET  /api/reviews                         列表筛选+情感/归因分布
    PUT  /api/reviews/{id}                    改处理状态/归因/情感
    POST /api/reviews/{id}/improve-suggestion 差评物料修补建议（可生成待办）

待办落点：review_improvements 本地表必落；supervisor_todos 表存在时
防御式同步写入，不存在时返回待办草稿并明示（今日待办聚合由协调者
后续接线）。
"""
import csv
import hashlib
import io
import json
import re
from datetime import datetime, timezone

from .. import db
from . import perf_cache

PLATFORMS = {
    "taobao": "淘宝", "pinduoduo": "拼多多", "douyin": "抖音",
    "jd": "京东", "xiaohongshu": "小红书", "other": "其他",
}
PLATFORM_ALIASES = {
    "淘宝": "taobao", "天猫": "taobao", "taobao": "taobao", "tmall": "taobao",
    "拼多多": "pinduoduo", "pinduoduo": "pinduoduo", "pdd": "pinduoduo",
    "抖音": "douyin", "douyin": "douyin", "京东": "jd", "jd": "jd",
    "小红书": "xiaohongshu", "xiaohongshu": "xiaohongshu", "xhs": "xiaohongshu",
}

SENTIMENTS = {"positive": "好评", "neutral": "中评", "negative": "差评"}
STATUSES = {"unhandled": "未处理", "replied": "已回复", "improved": "已改进"}

# 归因规则：(code, 标签, 关键词)。顺序即并列命中时的优先级。
ATTRIBUTION_RULES = [
    ("quality", "质量", ["质量", "做工", "材质", "瑕疵", "破损", "坏了", "故障",
                         "不耐用", "粗糙", "开裂", "掉漆", "异味", "假货"]),
    ("description", "描述不符", ["描述不符", "与图片不符", "图片不符", "色差",
                               "实物", "图文不符", "虚假宣传", "货不对板", "不一样"]),
    ("size", "尺码", ["尺码", "偏大", "偏小", "尺寸", "不合身", "大小不合适",
                      "太大了", "太小了", "码数"]),
    ("logistics", "物流", ["物流", "快递", "发货慢", "发货太慢", "配送",
                           "迟迟", "运输", "送货慢", "等了好久"]),
    ("packaging", "包装", ["包装", "盒子压", "压坏", "破包", "包裹破", "简陋"]),
    ("price", "价格", ["价格", "太贵", "不值", "降价", "性价比低", "买贵", "贵了"]),
    ("service", "服务", ["服务", "客服", "态度", "售后", "回复慢", "不理人", "推诿"]),
]
ATTRIBUTIONS = {code: label for code, label, _ in ATTRIBUTION_RULES}
ATTRIBUTIONS["other"] = "其他"
ATTRIBUTION_BY_LABEL = {label: code for code, label in ATTRIBUTIONS.items()}

STRONG_NEGATIVE_WORDS = ["差评", "退货", "垃圾", "失望", "破损", "假货", "太差",
                         "后悔", "避雷", "千万别买", "投诉"]
NEGATIVE_WORDS = STRONG_NEGATIVE_WORDS + ["不好", "不行", "太慢", "太贵", "不值",
                                          "色差", "瑕疵", "压坏", "偏大", "偏小",
                                          "失望", "一般般", "凑合"]
POSITIVE_WORDS = ["好评", "满意", "不错", "很好", "推荐", "超值", "物超所值",
                  "喜欢", "质量好", "物流快", "回购", "五星", "惊喜", "舒服",
                  "好用", "精致", "划算"]

FIELD_ALIASES = {
    "platform": ["平台", "渠道", "platform", "店铺平台"],
    "product_name": ["商品名称", "商品名", "商品", "宝贝标题", "产品名称",
                     "product_name", "product", "标题"],
    "product_id": ["商品ID", "商品id", "在售商品id", "在售商品ID", "product_id", "宝贝ID"],
    "rating": ["评分", "星级", "分数", "满意度", "rating", "score", "评价星级", "好评度"],
    "content": ["评价内容", "评论内容", "评价", "评论", "内容", "content",
                "买家评价", "评价详情"],
    "reviewed_at": ["评价时间", "评论时间", "时间", "日期", "reviewed_at",
                    "评价日期", "发表时间"],
    "buyer_nick": ["买家昵称", "买家", "用户昵称", "昵称", "buyer_nick",
                   "买家会员名", "用户"],
}

# 修补动作规则：主归因 -> [(修补目标, 动作)]。目标枚举：标题/详情/规格说明/包装/服务。
IMPROVE_RULES = {
    "quality": [
        ("详情", "在详情页增加质检与材质说明（材质成分、质检标准、实拍细节图），回应质量质疑"),
        ("规格说明", "在规格说明中补充材质/工艺参数与耐用性说明，避免买家预期落差"),
    ],
    "description": [
        ("标题", "修补标题：删除与实物不符的夸大词，标题与实物功能/规格对齐"),
        ("详情", "详情页换用实拍图并增加色差/尺寸参照说明，标注「实物拍摄」"),
    ],
    "size": [
        ("规格说明", "规格说明新增尺码对照表（身高体重/实测尺寸）并标注偏大偏小提示"),
        ("详情", "详情页增加选码指引图（模特身高体重与所选尺码）"),
    ],
    "logistics": [
        ("详情", "详情页明示发货时效与预计送达时间，偏远地区时效单独标注"),
        ("服务", "客服话术补充物流延迟安抚与催单处理流程"),
    ],
    "packaging": [
        ("包装", "升级包装：加固外箱/填充缓冲，针对压坏反馈做跌落测试后更新包装方案"),
        ("详情", "详情页增加包装展示图，说明防破损措施"),
    ],
    "price": [
        ("详情", "详情页增加价值说明：与同类规格对比表（材质/配件/售后差异）"),
        ("标题", "标题突出核心卖点与规格价值，避免只比价格"),
    ],
    "service": [
        ("服务", "补充客服回复时效承诺与售后处理说明（退换流程、响应时间）"),
        ("详情", "详情页售后保障区明示退换政策与联系入口"),
    ],
    "other": [
        ("详情", "复核评价内容后在详情页补充对应说明（无法自动归因时人工确认修补点）"),
    ],
}


class ReviewError(ValueError):
    pass


class ReviewNotFound(ReviewError):
    pass


def _now():
    return datetime.now(timezone.utc).isoformat()


def ensure_reviews_schema():
    # deep2-perf：DDL 每库只跑一次
    perf_cache.schema_once("reviews", _create_reviews_schema)


def _create_reviews_schema():
    c = db.conn()
    c.executescript("""
    CREATE TABLE IF NOT EXISTS reviews(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        platform TEXT, product_name TEXT, product_id TEXT,
        rating REAL, content TEXT, reviewed_at TEXT, buyer_nick TEXT,
        sentiment TEXT, sentiment_basis TEXT,
        attribution TEXT, attribution_tags_json TEXT,
        status TEXT, dedupe_hash TEXT UNIQUE,
        source TEXT, raw_json TEXT, created_at TEXT, updated_at TEXT);
    CREATE TABLE IF NOT EXISTS review_improvements(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        review_id INTEGER, attribution TEXT, actions_json TEXT,
        todo_title TEXT, todo_detail TEXT, todo_ref TEXT,
        status TEXT, created_at TEXT);
    CREATE INDEX IF NOT EXISTS idx_reviews_sentiment ON reviews(sentiment);
    CREATE INDEX IF NOT EXISTS idx_reviews_attribution ON reviews(attribution);
    """)
    c.commit()
    c.close()
    perf_cache.invalidate_table_set()


def _mask_nick(nick: str) -> str:
    nick = str(nick or "").strip()
    if len(nick) <= 1:
        return nick
    return nick[0] + "***"


def normalize_platform(value, default="other") -> str:
    key = str(value or "").strip()
    if not key:
        return default
    return PLATFORM_ALIASES.get(key) or PLATFORM_ALIASES.get(key.lower()) or default


def parse_rating(value):
    """评分解析：数字/「5星」/好评中评差评文案。无法解析返回 None。"""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value) if 0 < float(value) <= 5 else None
    text = str(value).strip()
    if not text:
        return None
    if "差评" in text:
        return 1.0
    if "中评" in text:
        return 3.0
    if "好评" in text:
        return 5.0
    m = re.search(r"([0-9]+(?:\.[0-9]+)?)", text)
    if m:
        v = float(m.group(1))
        return v if 0 < v <= 5 else None
    return None


def classify_sentiment(rating, content: str) -> tuple:
    """返回 (sentiment, basis)。评分映射优先；无评分关键词投票；
    好评评分命中 ≥2 强负面词降为中评。"""
    content = str(content or "")
    strong_hits = [w for w in STRONG_NEGATIVE_WORDS if w in content]
    if rating is not None:
        if rating >= 4:
            if len(strong_hits) >= 2:
                return "neutral", (f"评分 {rating:g} 原映射好评，但命中强负面词"
                                   f"（{'、'.join(strong_hits[:3])}）降为中评")
            return "positive", f"评分 {rating:g} 映射好评（≥4）"
        if rating >= 3:
            return "neutral", f"评分 {rating:g} 映射中评（=3）"
        return "negative", f"评分 {rating:g} 映射差评（≤2）"
    neg = [w for w in NEGATIVE_WORDS if w in content]
    pos = [w for w in POSITIVE_WORDS if w in content]
    if len(neg) > len(pos) and neg:
        return "negative", f"无评分，关键词投票差评（负面词 {'、'.join(neg[:3])}）"
    if len(pos) > len(neg) and pos:
        return "positive", f"无评分，关键词投票好评（正面词 {'、'.join(pos[:3])}）"
    return "neutral", "无评分且关键词无明显倾向，判中评"


def classify_attribution(content: str) -> tuple:
    """返回 (主归因 code, 全部命中 [{code,label,hits}])。"""
    content = str(content or "")
    matched = []
    for code, label, keywords in ATTRIBUTION_RULES:
        hits = [k for k in keywords if k in content]
        if hits:
            matched.append({"code": code, "label": label, "hits": hits})
    if not matched:
        return "other", [{"code": "other", "label": "其他", "hits": []}]
    matched.sort(key=lambda m: -len(m["hits"]))
    return matched[0]["code"], matched


def _dedupe_hash(platform, product_name, buyer_nick_masked, reviewed_at, content):
    raw = "|".join([platform or "", (product_name or "").strip(),
                    buyer_nick_masked or "", (reviewed_at or "").strip(),
                    (content or "").strip()])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _public(row: dict) -> dict:
    d = dict(row)
    d["platform_label"] = PLATFORMS.get(d.get("platform"), d.get("platform"))
    d["sentiment_label"] = SENTIMENTS.get(d.get("sentiment"), d.get("sentiment"))
    d["attribution_label"] = ATTRIBUTIONS.get(d.get("attribution"), d.get("attribution"))
    d["status_label"] = STATUSES.get(d.get("status"), d.get("status"))
    try:
        d["attribution_tags"] = json.loads(d.pop("attribution_tags_json") or "[]")
    except (ValueError, TypeError):
        d["attribution_tags"] = []
    d.pop("raw_json", None)
    d.pop("dedupe_hash", None)
    return d


def _resolve_columns(headers, custom=None):
    custom = custom or {}
    header_set = {str(h).strip(): h for h in headers if h is not None}
    resolved = {}
    for field, aliases in FIELD_ALIASES.items():
        if field in custom and custom[field] in header_set:
            resolved[field] = header_set[custom[field]]
            continue
        for alias in aliases:
            if alias in header_set:
                resolved[field] = header_set[alias]
                break
    return resolved


def _decode(data) -> str:
    if isinstance(data, str):
        return data
    for enc in ("utf-8-sig", "utf-8", "gbk"):
        try:
            return data.decode(enc)
        except (UnicodeDecodeError, AttributeError):
            continue
    raise ReviewError("评价文件编码无法识别，请使用 UTF-8 或 GBK 编码的 CSV")


def _try_link_product(c, product_id, product_name):
    """关联在售商品：优先显式 id；无 id 时按商品名精确匹配 products（防御式）。"""
    if product_id:
        return str(product_id)
    exists = c.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='products'"
    ).fetchone()
    if not exists or not product_name:
        return None
    row = c.execute("SELECT id FROM products WHERE name=? LIMIT 1",
                    (product_name.strip(),)).fetchone()
    return row[0] if row else None


def import_reviews_csv(data, default_platform="other", mapping=None,
                       source="csv_import") -> dict:
    ensure_reviews_schema()
    text = _decode(data)
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise ReviewError("评价 CSV 为空或缺少表头行")
    resolved = _resolve_columns(reader.fieldnames, mapping)
    if "content" not in resolved and "rating" not in resolved:
        raise ReviewError("评价 CSV 至少需要「评价内容」或「评分」列，"
                          "请检查表头（支持列名：评价内容/评分/商品名称/评价时间/买家昵称等）")
    report = {"total_rows": 0, "created": 0, "deduped": 0, "failed": [],
              "fields_mapped": resolved, "source": source}
    c = db.conn()
    try:
        for lineno, raw in enumerate(reader, start=2):
            if raw is None or all(not str(v or "").strip() for v in raw.values()):
                continue
            report["total_rows"] += 1

            def _get(field):
                col = resolved.get(field)
                return str(raw.get(col) or "").strip() if col else ""

            content = _get("content")
            rating = parse_rating(_get("rating")) if "rating" in resolved else None
            if not content and rating is None:
                report["failed"].append({"line": lineno,
                                         "reason": "评价内容与评分均为空，无法打标"})
                continue
            platform = normalize_platform(_get("platform"), default_platform)
            product_name = _get("product_name")
            buyer_masked = _mask_nick(_get("buyer_nick"))
            reviewed_at = _get("reviewed_at")
            sentiment, basis = classify_sentiment(rating, content)
            attribution, tags = classify_attribution(content)
            dedupe = _dedupe_hash(platform, product_name, buyer_masked,
                                  reviewed_at, content)
            product_id = _try_link_product(c, _get("product_id") or None,
                                           product_name)
            cur = c.execute(
                "INSERT OR IGNORE INTO reviews(platform,product_name,product_id,"
                "rating,content,reviewed_at,buyer_nick,sentiment,sentiment_basis,"
                "attribution,attribution_tags_json,status,dedupe_hash,source,"
                "raw_json,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (platform, product_name, product_id, rating, content,
                 reviewed_at, buyer_masked, sentiment, basis, attribution,
                 json.dumps(tags, ensure_ascii=False), "unhandled", dedupe,
                 source, json.dumps({k: v for k, v in raw.items() if k},
                                    ensure_ascii=False), _now(), _now()))
            if cur.rowcount:
                report["created"] += 1
            else:
                report["deduped"] += 1
        c.commit()
    finally:
        c.close()
    return report


def list_reviews(platform="", sentiment="", attribution="", status="",
                 keyword="", limit=200) -> dict:
    ensure_reviews_schema()
    c = db.conn()
    clauses, params = [], []
    if platform:
        clauses.append("platform=?")
        params.append(normalize_platform(platform, platform))
    if sentiment:
        clauses.append("sentiment=?")
        params.append(sentiment)
    if attribution:
        clauses.append("attribution=?")
        params.append(ATTRIBUTION_BY_LABEL.get(attribution, attribution))
    if status:
        clauses.append("status=?")
        params.append(status)
    if keyword:
        clauses.append("(product_name LIKE ? OR content LIKE ?)")
        params += [f"%{keyword}%", f"%{keyword}%"]
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    rows = c.execute(f"SELECT * FROM reviews{where} ORDER BY id DESC",
                     params).fetchall()
    c.close()
    all_items = [_public(dict(r)) for r in rows]
    sentiment_dist = {code: 0 for code in SENTIMENTS}
    attribution_dist = {code: 0 for code in ATTRIBUTIONS}
    status_dist = {code: 0 for code in STATUSES}
    for it in all_items:
        if it["sentiment"] in sentiment_dist:
            sentiment_dist[it["sentiment"]] += 1
        if it["attribution"] in attribution_dist:
            attribution_dist[it["attribution"]] += 1
        if it["status"] in status_dist:
            status_dist[it["status"]] += 1
    total = len(all_items)
    rated = [it["rating"] for it in all_items if it["rating"] is not None]
    return {
        "items": all_items[:limit], "total": total,
        "sentiment_distribution": [
            {"code": k, "label": SENTIMENTS[k], "count": v,
             "share": round(v / total, 4) if total else 0.0}
            for k, v in sentiment_dist.items()],
        "attribution_distribution": [
            {"code": k, "label": ATTRIBUTIONS[k], "count": v,
             "share": round(v / total, 4) if total else 0.0}
            for k, v in attribution_dist.items() if v > 0],
        "status_distribution": [
            {"code": k, "label": STATUSES[k], "count": v}
            for k, v in status_dist.items()],
        "avg_rating": round(sum(rated) / len(rated), 2) if rated else None,
        "notice": ("暂无评价数据：请导入平台评价导出 CSV 后查看分布与修补建议。"
                   if total == 0 else None),
    }


def get_review(review_id: int) -> dict:
    ensure_reviews_schema()
    c = db.conn()
    row = c.execute("SELECT * FROM reviews WHERE id=?", (review_id,)).fetchone()
    c.close()
    if not row:
        raise ReviewNotFound("评价不存在或已被删除")
    return _public(dict(row))


def update_review(review_id: int, status=None, attribution=None,
                  sentiment=None) -> dict:
    ensure_reviews_schema()
    sets, params = [], []
    if status is not None:
        if status not in STATUSES:
            raise ReviewError("处理状态不支持，可选：未处理/已回复/已改进")
        sets.append("status=?")
        params.append(status)
    if attribution is not None:
        code = ATTRIBUTION_BY_LABEL.get(attribution, attribution)
        if code not in ATTRIBUTIONS:
            raise ReviewError("归因标签不支持，可选：质量/物流/描述不符/价格/服务/包装/尺码/其他")
        sets.append("attribution=?")
        params.append(code)
    if sentiment is not None:
        code = {v: k for k, v in SENTIMENTS.items()}.get(sentiment, sentiment)
        if code not in SENTIMENTS:
            raise ReviewError("情感标签不支持，可选：好评/中评/差评")
        sets.append("sentiment=?")
        params.append(code)
        sets.append("sentiment_basis=?")
        params.append("人工修正")
    if not sets:
        raise ReviewError("没有可更新的字段（处理状态/归因/情感）")
    sets.append("updated_at=?")
    params.append(_now())
    params.append(review_id)
    c = db.conn()
    cur = c.execute(f"UPDATE reviews SET {', '.join(sets)} WHERE id=?", params)
    c.commit()
    c.close()
    if not cur.rowcount:
        raise ReviewNotFound("评价不存在或已被删除")
    return get_review(review_id)


def _write_supervisor_todo(c, title, detail, priority="medium"):
    """防御式写 supervisor_todos：表存在且列兼容时写入并返回 ref，否则 None。"""
    exists = c.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='supervisor_todos'"
    ).fetchone()
    if not exists:
        return None
    cols = {r[1] for r in c.execute("PRAGMA table_info(supervisor_todos)").fetchall()}
    if not {"title", "detail"} <= cols:
        return None
    fields = ["title", "detail"]
    values = [title, detail]
    for col, val in (("priority", priority), ("status", "pending"),
                     ("source", "reviews"), ("created_at", _now())):
        if col in cols:
            fields.append(col)
            values.append(val)
    cur = c.execute(
        f"INSERT INTO supervisor_todos({','.join(fields)})"
        f" VALUES({','.join('?' * len(fields))})", values)
    return f"supervisor_todos:{cur.lastrowid}"


def improve_suggestion(review_id: int, create_todo: bool = False) -> dict:
    ensure_reviews_schema()
    review = get_review(review_id)
    if review["sentiment"] == "positive":
        return {"review_id": review_id, "needs_improvement": False,
                "actions": [], "todo": None,
                "notice": "该评价为好评，无需物料修补；可沉淀为详情页好评卖点素材。"}
    attribution = review["attribution"]
    excerpt = (review["content"] or "")[:60]
    actions = [
        {"target": target, "action": action,
         "basis": f"归因「{ATTRIBUTIONS.get(attribution, attribution)}」，"
                  f"评价摘录：{excerpt}"}
        for target, action in IMPROVE_RULES.get(attribution, IMPROVE_RULES["other"])
    ]
    result = {"review_id": review_id, "needs_improvement": True,
              "attribution": attribution,
              "attribution_label": ATTRIBUTIONS.get(attribution, attribution),
              "sentiment_label": review["sentiment_label"],
              "product_name": review["product_name"],
              "product_id": review["product_id"],
              "actions": actions, "todo": None,
              "notice": "修补动作为规则生成（归因→物料修补映射），执行前请人工确认。"}
    if create_todo:
        todo_title = (f"评价修补：{review['product_name'] or '未命名商品'}"
                      f"（{ATTRIBUTIONS.get(attribution, attribution)}）")
        todo_detail = "；".join(f"[{a['target']}] {a['action']}" for a in actions)
        c = db.conn()
        try:
            todo_ref = _write_supervisor_todo(c, todo_title, todo_detail,
                                              priority="high")
            cur = c.execute(
                "INSERT INTO review_improvements(review_id,attribution,"
                "actions_json,todo_title,todo_detail,todo_ref,status,created_at)"
                " VALUES(?,?,?,?,?,?,?,?)",
                (review_id, attribution,
                 json.dumps(actions, ensure_ascii=False), todo_title,
                 todo_detail, todo_ref, "pending", _now()))
            c.commit()
            improvement_id = cur.lastrowid
        finally:
            c.close()
        result["todo"] = {
            "improvement_id": improvement_id, "title": todo_title,
            "detail": todo_detail, "priority": "高",
            "written_to": todo_ref or "review_improvements（本地待办记录）",
            "notice": (None if todo_ref else
                       "supervisor_todos 表不存在，待办已落本地 review_improvements，"
                       "今日待办聚合接线后自动汇入"),
        }
    return result


def list_improvements(limit=100) -> dict:
    ensure_reviews_schema()
    c = db.conn()
    rows = c.execute(
        "SELECT * FROM review_improvements ORDER BY id DESC LIMIT ?",
        (limit,)).fetchall()
    c.close()
    items = []
    for r in rows:
        d = dict(r)
        try:
            d["actions"] = json.loads(d.pop("actions_json") or "[]")
        except (ValueError, TypeError):
            d["actions"] = []
        items.append(d)
    return {"items": items, "total": len(items)}
