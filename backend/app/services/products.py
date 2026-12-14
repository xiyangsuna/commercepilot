"""商品中心「在售商品」档案（domain-products）。

商家真实在售商品台账：手工录入 / CSV 导入 / 选品 go 结论建档 /
上架物料建档四路入档；价格变动全程留痕（手工/导入）；平台 API
直连适配器只报 needs_config 与商家授权接入路径，不造假同步数据，
直连未配置前以 CSV 导入为真实同步路径。

存储：自有表 products / product_price_history，服务层幂等建表
（CREATE TABLE IF NOT EXISTS），不改既有 schema。
"""
import csv
import hashlib
import io
import re
import uuid
from datetime import datetime, timezone

from .. import db
from . import perf_cache

PLATFORMS = {
    "taobao": "淘宝",
    "pinduoduo": "拼多多",
    "douyin": "抖音",
    "jd": "京东",
    "other": "其他",
}
PLATFORM_ALIASES = {
    "淘宝": "taobao", "天猫": "taobao", "taobao": "taobao", "tmall": "taobao",
    "拼多多": "pinduoduo", "pinduoduo": "pinduoduo", "pdd": "pinduoduo",
    "抖音": "douyin", "抖音电商": "douyin", "douyin": "douyin",
    "京东": "jd", "jd": "jd",
    "其他": "other", "other": "other",
}
STATUSES = {"on_sale": "在售", "off_sale": "下架", "draft": "草稿"}
STATUS_ALIASES = {
    "在售": "on_sale", "上架": "on_sale", "出售中": "on_sale", "on_sale": "on_sale",
    "下架": "off_sale", "已下架": "off_sale", "off_sale": "off_sale",
    "草稿": "draft", "未上架": "draft", "draft": "draft",
}
LIFECYCLES = {"new": "新品", "growth": "成长期", "mature": "成熟期", "decline": "衰退期"}
LIFECYCLE_ALIASES = {
    "新品": "new", "new": "new",
    "成长期": "growth", "growth": "growth",
    "成熟期": "mature", "mature": "mature",
    "衰退期": "decline", "decline": "decline",
}
SOURCES = {
    "selection": "选品结论建档",
    "listing": "物料建档",
    "manual": "手工录入",
    "csv_import": "CSV 导入",
}
PRICE_SOURCES = {"create": "建档初始价", "manual": "手工改价", "import": "导入改价",
                 "price_watch": "PriceWatch 批准改价"}


class ProductError(ValueError):
    """业务校验错误（中文文案，可直接展示）。"""


class ProductNotFound(ProductError):
    pass


class ProductConflict(ProductError):
    """状态冲突（如提议已决策），路由层映射 409。"""
    pass


def _now():
    return datetime.now(timezone.utc).isoformat()


def _log_op(c, product_id, action, detail="", actor="商家"):
    c.execute(
        "INSERT INTO product_operation_log(product_id,action,detail,actor,created_at)"
        " VALUES(?,?,?,?,?)", (product_id, action, detail, actor, _now()))


def _parse_stock(value):
    if value is None or value == "":
        return None
    try:
        stock = int(float(value))
    except (TypeError, ValueError):
        raise ProductError("库存必须是整数")
    if stock < 0:
        raise ProductError("库存不能为负")
    return stock


def _sales_30d_map(c):
    """近 30 日销量（按商品名匹配订单）；订单表不存在时返回空。"""
    try:
        from datetime import timedelta
        since = (datetime.now(timezone.utc) - timedelta(days=30)).date().isoformat()
        rows = c.execute(
            "SELECT product_name, SUM(quantity) FROM orders"
            " WHERE substr(ordered_at,1,10)>=? AND status NOT IN ('cancelled')"
            " GROUP BY product_name", (since,)).fetchall()
        return {r[0]: float(r[1] or 0) for r in rows}
    except Exception:
        return {}


def _sellable(product, sales_map):
    stock = product.get("stock")
    sales = sales_map.get(product.get("name") or "", 0.0)
    daily = sales / 30 if sales else 0.0
    days = round(stock / daily, 1) if (stock is not None and daily > 0) else None
    return {"sales_30d": sales, "sellable_days": days,
            "sellable_basis": "库存÷近30日日均销量（按商品名匹配订单）"
                              if days is not None else
                              ("库存未维护" if stock is None else "近30日无销量数据")}


def _ensure_tables(c):
    c.executescript("""
    CREATE TABLE IF NOT EXISTS products(
        id TEXT PRIMARY KEY, name TEXT, category TEXT, platform TEXT,
        url TEXT, price_cny REAL, cost_cny REAL, status TEXT,
        lifecycle TEXT, source TEXT, selection_id TEXT, listing_id TEXT,
        dedupe_hash TEXT, created_at TEXT, updated_at TEXT);
    CREATE TABLE IF NOT EXISTS product_price_history(
        id INTEGER PRIMARY KEY AUTOINCREMENT, product_id TEXT,
        old_price REAL, new_price REAL, source TEXT, created_at TEXT);
    CREATE INDEX IF NOT EXISTS idx_products_platform_url ON products(platform, url);
    CREATE INDEX IF NOT EXISTS idx_price_history_product ON product_price_history(product_id);
    CREATE TABLE IF NOT EXISTS product_skus(
        id TEXT PRIMARY KEY, product_id TEXT, sku_code TEXT, spec TEXT,
        price_cny REAL, cost_cny REAL, created_at TEXT, updated_at TEXT);
    CREATE INDEX IF NOT EXISTS idx_skus_product ON product_skus(product_id);
    CREATE TABLE IF NOT EXISTS price_proposals(
        id TEXT PRIMARY KEY, product_id TEXT, sku_id TEXT, scan_id TEXT,
        current_price REAL, suggested_price REAL, basis TEXT,
        evidence_json TEXT, margin_impact_json TEXT, status TEXT,
        created_at TEXT, decided_at TEXT, decided_by TEXT, decision_note TEXT);
    CREATE INDEX IF NOT EXISTS idx_proposals_status ON price_proposals(status);
    CREATE TABLE IF NOT EXISTS product_operation_log(
        id INTEGER PRIMARY KEY AUTOINCREMENT, product_id TEXT,
        action TEXT, detail TEXT, actor TEXT, created_at TEXT);
    CREATE INDEX IF NOT EXISTS idx_product_ops ON product_operation_log(product_id);
    CREATE TABLE IF NOT EXISTS product_exports(
        id TEXT PRIMARY KEY, filename TEXT, row_count INTEGER,
        filters_json TEXT, csv_text TEXT, created_at TEXT);
    """)
    pcols = {r[1] for r in c.execute("PRAGMA table_info(products)").fetchall()}
    for _col, _typ in (("stock", "INTEGER"), ("image_url", "TEXT")):
        if _col not in pcols:
            c.execute(f"ALTER TABLE products ADD COLUMN {_col} {_typ}")
    scols = {r[1] for r in c.execute("PRAGMA table_info(product_skus)").fetchall()}
    if "stock" not in scols:
        c.execute("ALTER TABLE product_skus ADD COLUMN stock INTEGER")
    cols = {r[1] for r in c.execute("PRAGMA table_info(product_price_history)").fetchall()}
    if "sku_id" not in cols:
        c.execute("ALTER TABLE product_price_history ADD COLUMN sku_id TEXT")
    c.commit()


def _conn():
    # deep2-perf：建表/迁移每库只跑一次（原每连接执行）
    def _create():
        c = db.conn()
        try:
            _ensure_tables(c)
        finally:
            c.close()
        perf_cache.invalidate_table_set()
    perf_cache.schema_once("products", _create)
    return db.conn()


# ---------------------------------------------------------------- 归一化

def normalize_platform(value, default="other"):
    key = str(value or "").strip().lower()
    if not key:
        return default
    return PLATFORM_ALIASES.get(key) or PLATFORM_ALIASES.get(str(value).strip()) or default


def normalize_status(value, default="on_sale"):
    key = str(value or "").strip()
    if not key:
        return default
    return STATUS_ALIASES.get(key) or STATUS_ALIASES.get(key.lower()) or default


def normalize_lifecycle(value, default="new"):
    key = str(value or "").strip()
    if not key:
        return default
    return LIFECYCLE_ALIASES.get(key) or LIFECYCLE_ALIASES.get(key.lower()) or default


def normalize_url(url):
    """链接归一：去首尾空白与尾部斜杠，淘宝链接去追踪参数保留 id。"""
    u = str(url or "").strip()
    if not u:
        return ""
    u = u.rstrip("/")
    # 淘宝/天猫详情链接只保留 id 参数（spm 等追踪参数不影响商品身份）
    if "taobao.com" in u or "tmall.com" in u:
        m = re.search(r"[?&]id=(\d+)", u)
        if m:
            return f"https://item.taobao.com/item.htm?id={m.group(1)}"
    return u


def _parse_price(value):
    """解析价格：支持 ¥129.00 / 1,299 / '129元' / 纯数字；不可解析返回 None。"""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value).strip().replace("¥", "").replace("￥", "").replace(",", "").replace("元", "").strip()
    if not s:
        return None
    m = re.search(r"\d+(?:\.\d+)?", s)
    if not m:
        return None
    try:
        return float(m.group())
    except ValueError:
        return None


def dedupe_hash(platform, url, price):
    raw = f"{platform}|{normalize_url(url)}|{price if price is not None else ''}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _identity_key(platform, url, name):
    """商品身份键：有链接用 平台+链接；无链接用 平台+商品名。"""
    u = normalize_url(url)
    if u:
        return f"{platform}|{u}"
    return f"{platform}|name:{(name or '').strip()}"


# ---------------------------------------------------------------- 读写

def _row_to_product(r):
    d = dict(r)
    d["platform_label"] = PLATFORMS.get(d["platform"], d["platform"])
    d["status_label"] = STATUSES.get(d["status"], d["status"])
    d["lifecycle_label"] = LIFECYCLES.get(d["lifecycle"], d["lifecycle"])
    d["source_label"] = SOURCES.get(d["source"], d["source"])
    d["stock"] = d.get("stock")
    d["image_url"] = d.get("image_url") or ""
    d.pop("dedupe_hash", None)
    return d


def _insert(c, fields):
    now = _now()
    pid = f"prod-{uuid.uuid4().hex[:10]}"
    c.execute(
        "INSERT INTO products(id,name,category,platform,url,price_cny,cost_cny,"
        "status,lifecycle,source,selection_id,listing_id,dedupe_hash,created_at,updated_at,"
        "stock,image_url) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (pid, fields["name"], fields.get("category", ""), fields["platform"],
         normalize_url(fields.get("url", "")), fields.get("price_cny"),
         fields.get("cost_cny"), fields["status"], fields["lifecycle"],
         fields["source"], fields.get("selection_id"), fields.get("listing_id"),
         dedupe_hash(fields["platform"], fields.get("url", ""), fields.get("price_cny")),
         now, now, fields.get("stock"), (fields.get("image_url") or "").strip()))
    _log_op(c, pid, "created", f"建档（{SOURCES.get(fields['source'], fields['source'])}）")
    if fields.get("price_cny") is not None:
        c.execute(
            "INSERT INTO product_price_history(product_id,old_price,new_price,source,created_at) "
            "VALUES(?,?,?,?,?)", (pid, None, fields["price_cny"], "create", now))
    return pid


def _find_by_identity(c, platform, url, name=""):
    u = normalize_url(url)
    if u:
        r = c.execute("SELECT * FROM products WHERE platform=? AND url=?",
                      (platform, u)).fetchone()
        return r
    r = c.execute("SELECT * FROM products WHERE platform=? AND url='' AND name=?",
                  (platform, (name or "").strip())).fetchone()
    return r


def _find_by_source(c, column, value):
    if not value:
        return None
    return c.execute(f"SELECT * FROM products WHERE {column}=?", (value,)).fetchone()


def _validate_fields(name, platform, price, cost, require_price=True):
    if not (name or "").strip():
        raise ProductError("商品名不能为空")
    if platform not in PLATFORMS:
        raise ProductError(f"平台必须是 {'/'.join(PLATFORMS.values())} 之一")
    if require_price:
        if price is None:
            raise ProductError("售价不能为空")
        if price <= 0:
            raise ProductError("售价必须大于 0")
    elif price is not None and price <= 0:
        raise ProductError("售价必须大于 0")
    if cost is not None and cost < 0:
        raise ProductError("拿货价不能为负")


def create_product(name, platform="other", url="", price_cny=None, cost_cny=None,
                   category="", status="on_sale", lifecycle="new", source="manual",
                   selection_id=None, listing_id=None, require_price=True,
                   stock=None, image_url=""):
    """建档（内部统一入口）：返回 (product, deduplicated, dedupe_reason)。

    去重顺序：同来源 id → 同平台+链接（或无链接时同平台+商品名）。
    """
    platform = normalize_platform(platform)
    status = normalize_status(status)
    lifecycle = normalize_lifecycle(lifecycle)
    price = _parse_price(price_cny)
    cost = _parse_price(cost_cny) if cost_cny is not None else None
    _validate_fields(name, platform, price, cost, require_price=require_price)
    if price is None:
        status = "draft"

    c = _conn()
    try:
        existing = None
        reason = None
        if selection_id:
            existing = _find_by_source(c, "selection_id", selection_id)
            reason = "同选品结论已建档"
        if existing is None and listing_id:
            existing = _find_by_source(c, "listing_id", listing_id)
            reason = "同上架物料已建档"
        if existing is None:
            existing = _find_by_identity(c, platform, url, name)
            reason = "同平台+链接已建档" if normalize_url(url) else "同平台+商品名已建档"
        if existing is not None:
            return _row_to_product(existing), True, reason
        pid = _insert(c, {
            "name": name.strip(), "category": (category or "").strip(),
            "platform": platform, "url": url, "price_cny": price, "cost_cny": cost,
            "status": status, "lifecycle": lifecycle, "source": source,
            "selection_id": selection_id, "listing_id": listing_id,
            "stock": _parse_stock(stock), "image_url": image_url})
        c.commit()
        r = c.execute("SELECT * FROM products WHERE id=?", (pid,)).fetchone()
        return _row_to_product(r), False, None
    finally:
        c.close()


def create_manual(payload):
    product, dedup, reason = create_product(
        name=payload.get("name") or payload.get("title") or "",
        platform=payload.get("platform", "other"),
        url=payload.get("url", ""),
        price_cny=payload.get("price_cny", payload.get("price")),
        cost_cny=payload.get("cost_cny", payload.get("cost")),
        category=payload.get("category", ""),
        status=payload.get("status", "on_sale"),
        lifecycle=payload.get("lifecycle", "new"),
        source="manual", require_price=True,
        stock=payload.get("stock"), image_url=payload.get("image_url", ""))
    skus_added = []
    if not dedup:
        for sku in payload.get("skus") or []:
            if isinstance(sku, dict):
                skus_added.append(add_sku(
                    product["id"], sku_code=sku.get("sku_code", ""),
                    spec=sku.get("spec", ""), price_cny=sku.get("price_cny"),
                    cost_cny=sku.get("cost_cny")))
        if skus_added:
            product = get_product(product["id"])
    return {"product": product, "deduplicated": dedup, "dedupe_reason": reason,
            "skus_added": len(skus_added)}


def create_from_selection(payload):
    """选品 go 结论一键建档：接收候选快照（candidate 或平铺字段）。"""
    candidate = payload.get("candidate") or {}
    name = (payload.get("name") or candidate.get("name")
            or candidate.get("title") or payload.get("keyword") or "")
    if not str(name).strip():
        raise ProductError("候选快照缺商品名，无法建档")
    platforms = candidate.get("platforms") or []
    platform = payload.get("platform") or (platforms[0] if platforms else "other")
    price = payload.get("price_cny")
    if price is None:
        price = candidate.get("price_cny")
    cost = payload.get("cost_cny")
    if cost is None:
        cost = candidate.get("cost_cny")
    selection_id = (payload.get("selection_id") or payload.get("case_id")
                    or candidate.get("id"))
    product, dedup, reason = create_product(
        name=name, platform=platform,
        url=payload.get("url") or candidate.get("url", ""),
        price_cny=price, cost_cny=cost,
        category=payload.get("category") or candidate.get("category", ""),
        status=payload.get("status", "on_sale"),
        lifecycle=payload.get("lifecycle", "new"),
        source="selection", selection_id=selection_id,
        require_price=False)
    return {"product": product, "deduplicated": dedup, "dedupe_reason": reason}


def create_from_listing(payload):
    """上架物料一键建档：读既有物料存储的产品参数。"""
    material_id = payload.get("material_id") or payload.get("listing_id") or ""
    if not material_id:
        raise ProductError("物料 id 不能为空")
    from ..agents.listing import get_listing_material
    material = get_listing_material(material_id)
    if material is None:
        raise ProductNotFound("物料不存在，无法建档")
    params = material.get("product_params") or {}
    name = (payload.get("name") or params.get("product_name")
            or material.get("title_cn") or material.get("keyword") or "")
    if not str(name).strip():
        raise ProductError("物料缺商品名，无法建档")
    platform = (payload.get("platform") or params.get("target_platform")
                or material.get("target_platform") or "other")
    price = payload.get("price_cny")
    if price is None:
        price = params.get("price_cny")
    context = material.get("selection_context") or {}
    candidate = context.get("candidate") or {}
    selection_id = candidate.get("id") or None
    product, dedup, reason = create_product(
        name=name, platform=platform,
        url=payload.get("url", ""),
        price_cny=price, cost_cny=payload.get("cost_cny"),
        category=payload.get("category") or params.get("category", ""),
        status=payload.get("status", "on_sale"),
        lifecycle=payload.get("lifecycle", "new"),
        source="listing", selection_id=selection_id, listing_id=material_id,
        require_price=False)
    return {"product": product, "deduplicated": dedup, "dedupe_reason": reason}


PRODUCT_VIEWS = [
    ("all", "全部"), ("on_sale", "在售"), ("off_sale", "下架"),
    ("draft", "草稿"), ("needs_price", "待补价"), ("low_stock", "库存预警"),
]
PRODUCT_SORTS = ("created_desc", "created_asc", "price_desc", "price_asc",
                 "updated_desc", "name_asc")


def _product_view_match(p, view):
    if view in ("", "all"):
        return True
    if view == "needs_price":
        return p.get("price_cny") is None
    if view == "low_stock":
        stock = p.get("stock")
        if stock is None:
            return False
        days = p.get("sellable_days")
        return stock <= 5 or (days is not None and days < 7)
    return p.get("status") == view


def list_products(platform="", status="", lifecycle="", keyword="", channel="",
                  q="", view="", page=None, page_size=None,
                  sort="created_desc"):
    """列表+筛选。channel 为渠道作用域（与 platform 等价，渠道优先）。

    channels 汇总按全部档案口径（供渠道切换徽标），summary 按筛选后口径，
    views 按全部档案口径计数（保存视图队列）。
    """
    c = _conn()
    try:
        rows = c.execute("SELECT * FROM products ORDER BY created_at DESC, id DESC").fetchall()
        sales_map = _sales_30d_map(c)
    finally:
        c.close()
    items = [_row_to_product(r) for r in rows]
    for p in items:
        p.update(_sellable(p, sales_map))
    total_all = len(items)
    channel_counts = {k: 0 for k in PLATFORMS}
    for p in items:
        channel_counts[p["platform"]] = channel_counts.get(p["platform"], 0) + 1
    channels = [{"value": k, "label": PLATFORMS[k], "count": channel_counts[k]}
                for k in PLATFORMS]
    views = [{"key": k, "label": label,
              "count": sum(1 for p in items if _product_view_match(p, k))}
             for k, label in PRODUCT_VIEWS]
    effective_platform = channel or platform
    if effective_platform:
        pf = normalize_platform(effective_platform)
        items = [p for p in items if p["platform"] == pf]
    if status:
        st = normalize_status(status, default="")
        items = [p for p in items if p["status"] == st]
    if lifecycle:
        lc = normalize_lifecycle(lifecycle, default="")
        items = [p for p in items if p["lifecycle"] == lc]
    kw = (q or keyword or "").strip()
    if kw:
        items = [p for p in items if kw in (p["name"] or "") or kw in (p["category"] or "")]
    if view:
        items = [p for p in items if _product_view_match(p, view)]
    if sort == "created_asc":
        items.sort(key=lambda p: (p["created_at"] or "", p["id"]))
    elif sort == "price_desc":
        items.sort(key=lambda p: (-(p["price_cny"] or 0), p["id"]))
    elif sort == "price_asc":
        items.sort(key=lambda p: ((p["price_cny"] if p["price_cny"] is not None else 1e18), p["id"]))
    elif sort == "updated_desc":
        items.sort(key=lambda p: (p["updated_at"] or "", p["id"]), reverse=True)
    elif sort == "name_asc":
        items.sort(key=lambda p: (p["name"] or "", p["id"]))

    def _counts(key, enum):
        out = {k: 0 for k in enum}
        for p in items:
            out[p[key]] = out.get(p[key], 0) + 1
        return out

    total = len(items)
    result = {
        "items": items,
        "total": total,
        "total_all": total_all,
        "channels": channels,
        "views": views,
        "summary": {
            "by_status": _counts("status", STATUSES),
            "by_platform": _counts("platform", PLATFORMS),
            "by_channel": channel_counts,
            "by_lifecycle": _counts("lifecycle", LIFECYCLES),
            "by_source": _counts("source", SOURCES),
            "basis": "筛选口径；来源：手工/CSV 导入/选品结论/上架物料建档",
        },
        "filters": {"platform": platform, "channel": channel, "status": status,
                    "lifecycle": lifecycle, "keyword": kw, "view": view},
    }
    if page is not None:
        ps = max(1, int(page_size or 20))
        pg = max(1, int(page))
        result["items"] = items[(pg - 1) * ps:(pg - 1) * ps + ps]
        result.update({"page": pg, "page_size": ps,
                       "total_pages": max(1, -(-total // ps))})
    else:
        result.update({"page": 1, "page_size": total or 0, "total_pages": 1})
    return result


def _readiness(product):
    checks = []
    name = (product.get("name") or "").strip()
    checks.append({"key": "title", "label": "标题",
                   "passed": bool(name),
                   "detail": "标题已填写" if name else "标题为空，请补齐商品标题"})
    has_image = bool((product.get("image_url") or "").strip())
    checks.append({"key": "image", "label": "图片",
                   "passed": has_image,
                   "detail": "已填写图片链接" if has_image else "未填写图片链接，上架前请补主图"})
    category = (product.get("category") or "").strip()
    checks.append({"key": "category", "label": "类目",
                   "passed": bool(category),
                   "detail": f"类目：{category}" if category else "类目为空，请选择类目"})
    price = product.get("price_cny")
    checks.append({"key": "price", "label": "价格",
                   "passed": price is not None and price > 0,
                   "detail": f"售价 ¥{price:g}" if price else "售价未填，补价后才能在售"})
    stock = product.get("stock")
    if stock is None:
        s_detail, s_pass = "库存未维护，请填写库存", False
    elif stock <= 0:
        s_detail, s_pass = "库存为 0，已售罄", False
    else:
        s_detail, s_pass = f"库存 {stock}", True
    checks.append({"key": "stock", "label": "库存", "passed": s_pass,
                   "detail": s_detail})
    passed = sum(1 for ch in checks if ch["passed"])
    return {"checks": checks, "passed": passed, "total": len(checks),
            "ready": passed == len(checks)}


def _operation_log(c, product, hist):
    events = [{"type": "created", "label": "建档",
               "actor": product.get("source_label") or "系统",
               "detail": f"来源：{product.get('source_label') or ''}",
               "created_at": product.get("created_at"), "internal": False}]
    for h in hist:
        events.append({"type": "price_change", "label": "价格变更",
                       "actor": PRICE_SOURCES.get(h["source"], h["source"]),
                       "detail": (f"{'¥' + format(h['old_price'], 'g') + ' → ' if h['old_price'] is not None else ''}"
                                  f"¥{h['new_price']:g}"),
                       "created_at": h["created_at"], "internal": False})
    try:
        rows = c.execute(
            "SELECT * FROM product_operation_log WHERE product_id=? ORDER BY id",
            (product["id"],)).fetchall()
    except Exception:
        rows = []
    labels = {"created": "建档", "edited": "档案编辑", "status_changed": "状态变更",
              "batch_status": "批量状态变更", "batch_price": "批量改价",
              "sku_added": "SKU 新增", "sku_updated": "SKU 修改",
              "note": "内部备注"}
    for r in rows:
        if r["action"] == "created":
            continue  # 建档事件已由档案创建时间呈现，避免重复
        events.append({"type": r["action"],
                       "label": labels.get(r["action"], r["action"]),
                       "actor": r["actor"] or "商家",
                       "detail": r["detail"] or "",
                       "created_at": r["created_at"],
                       "internal": r["action"] == "note"})
    events.sort(key=lambda e: (e["created_at"] or "",))
    return events


def _sku_row(r):
    d = dict(r)
    return {"id": d["id"], "product_id": d["product_id"], "sku_code": d["sku_code"],
            "spec": d["spec"], "price_cny": d["price_cny"], "cost_cny": d["cost_cny"],
            "stock": d.get("stock"),
            "created_at": d["created_at"], "updated_at": d["updated_at"]}


def _list_skus(c, product_id):
    rows = c.execute("SELECT * FROM product_skus WHERE product_id=? ORDER BY created_at, id",
                     (product_id,)).fetchall()
    return [_sku_row(r) for r in rows]


def get_product(product_id):
    c = _conn()
    try:
        r = c.execute("SELECT * FROM products WHERE id=?", (product_id,)).fetchone()
        if r is None:
            raise ProductNotFound("商品档案不存在")
        hist = c.execute(
            "SELECT old_price,new_price,source,sku_id,created_at FROM product_price_history "
            "WHERE product_id=? ORDER BY id", (product_id,)).fetchall()
        skus = _list_skus(c, product_id)
        sales_map = _sales_30d_map(c)
        product = _row_to_product(r)
        product.update(_sellable(product, sales_map))
        product["skus"] = skus
        product["price_history"] = [{
            "old_price": h["old_price"], "new_price": h["new_price"],
            "source": h["source"], "source_label": PRICE_SOURCES.get(h["source"], h["source"]),
            "sku_id": h["sku_id"],
            "created_at": h["created_at"]} for h in hist]
        product["operation_log"] = _operation_log(c, product, hist)
        product["readiness"] = _readiness(product)
        missing = []
        if product.get("cost_cny") is None:
            missing.append("拿货价未填")
        if product.get("stock") is None:
            missing.append("库存未维护")
        if not product.get("image_url"):
            missing.append("图片未填")
        if product.get("price_cny") is None:
            missing.append("售价未填")
        product["missing_fields"] = missing
    finally:
        c.close()
    return product


def add_sku(product_id, sku_code="", spec="", price_cny=None, cost_cny=None, stock=None):
    """给档案加 SKU（编码/规格/售价/拿货价）；SKU 初始价写价格历史（带 sku_id）。"""
    price = _parse_price(price_cny)
    if price is None or price <= 0:
        raise ProductError("SKU 售价必须大于 0")
    cost = _parse_price(cost_cny) if cost_cny is not None else None
    if cost is not None and cost < 0:
        raise ProductError("SKU 拿货价不能为负")
    c = _conn()
    try:
        r = c.execute("SELECT id FROM products WHERE id=?", (product_id,)).fetchone()
        if r is None:
            raise ProductNotFound("商品档案不存在")
        now = _now()
        sid = f"sku-{uuid.uuid4().hex[:10]}"
        c.execute("INSERT INTO product_skus(id,product_id,sku_code,spec,price_cny,cost_cny,"
                  "created_at,updated_at,stock) VALUES(?,?,?,?,?,?,?,?,?)",
                  (sid, product_id, (sku_code or "").strip(), (spec or "").strip(),
                   price, cost, now, now, _parse_stock(stock)))
        _log_op(c, product_id, "sku_added",
                f"SKU {(sku_code or '').strip() or sid} 规格 {(spec or '').strip()}")
        c.execute("INSERT INTO product_price_history(product_id,old_price,new_price,source,sku_id,created_at) "
                  "VALUES(?,?,?,?,?,?)", (product_id, None, price, "create", sid, now))
        c.execute("UPDATE products SET updated_at=? WHERE id=?", (now, product_id))
        c.commit()
        row = c.execute("SELECT * FROM product_skus WHERE id=?", (sid,)).fetchone()
        return _sku_row(row)
    finally:
        c.close()


def update_sku(product_id, sku_id, edits):
    """改 SKU：改售价写价格历史（带 sku_id，来源=手工）。"""
    c = _conn()
    try:
        r = c.execute("SELECT * FROM product_skus WHERE id=? AND product_id=?",
                      (sku_id, product_id)).fetchone()
        if r is None:
            raise ProductNotFound("SKU 不存在")
        current = dict(r)
        sets, vals = [], []
        now = _now()
        if edits.get("sku_code") is not None:
            sets.append("sku_code=?"); vals.append(str(edits["sku_code"]).strip())
        if edits.get("spec") is not None:
            sets.append("spec=?"); vals.append(str(edits["spec"]).strip())
        if "cost_cny" in edits:
            cost = _parse_price(edits["cost_cny"]) if edits["cost_cny"] is not None else None
            if cost is not None and cost < 0:
                raise ProductError("SKU 拿货价不能为负")
            sets.append("cost_cny=?"); vals.append(cost)
        if "stock" in edits:
            sets.append("stock=?"); vals.append(_parse_stock(edits["stock"]))
        new_price, price_changed = None, False
        if edits.get("price_cny") is not None:
            new_price = _parse_price(edits["price_cny"])
            if new_price is None or new_price <= 0:
                raise ProductError("SKU 售价必须大于 0")
            if abs(new_price - current["price_cny"]) > 1e-9:
                price_changed = True
                sets.append("price_cny=?"); vals.append(new_price)
        if sets:
            sets.append("updated_at=?"); vals.append(now)
            c.execute(f"UPDATE product_skus SET {','.join(sets)} WHERE id=?", (*vals, sku_id))
            if price_changed:
                c.execute("INSERT INTO product_price_history(product_id,old_price,new_price,source,sku_id,created_at) "
                          "VALUES(?,?,?,?,?,?)",
                          (product_id, current["price_cny"], new_price, "manual", sku_id, now))
            c.execute("UPDATE products SET updated_at=? WHERE id=?", (now, product_id))
            _log_op(c, product_id, "sku_updated",
                    f"SKU {current['sku_code'] or sku_id} 已修改")
            c.commit()
        row = c.execute("SELECT * FROM product_skus WHERE id=?", (sku_id,)).fetchone()
        return _sku_row(row)
    finally:
        c.close()


def update_product(product_id, edits, price_source="manual"):
    """改档案：改售价写 price_history（来源 manual/import）；其余字段直接更新。"""
    c = _conn()
    try:
        r = c.execute("SELECT * FROM products WHERE id=?", (product_id,)).fetchone()
        if r is None:
            raise ProductNotFound("商品档案不存在")
        current = dict(r)
        sets, vals = [], []
        now = _now()

        def _set(col, val):
            sets.append(f"{col}=?")
            vals.append(val)

        if edits.get("name") is not None:
            if not str(edits["name"]).strip():
                raise ProductError("商品名不能为空")
            _set("name", str(edits["name"]).strip())
        if edits.get("category") is not None:
            _set("category", str(edits["category"]).strip())
        if edits.get("platform") is not None:
            _set("platform", normalize_platform(edits["platform"]))
        if edits.get("url") is not None:
            _set("url", normalize_url(edits["url"]))
        if edits.get("status") is not None:
            _set("status", normalize_status(edits["status"]))
        if edits.get("lifecycle") is not None:
            _set("lifecycle", normalize_lifecycle(edits["lifecycle"]))
        if "stock" in edits:
            _set("stock", _parse_stock(edits["stock"]))
        if edits.get("image_url") is not None:
            _set("image_url", str(edits["image_url"]).strip())
        if "cost_cny" in edits:
            cost = _parse_price(edits["cost_cny"]) if edits["cost_cny"] is not None else None
            if cost is not None and cost < 0:
                raise ProductError("拿货价不能为负")
            _set("cost_cny", cost)
        new_price = None
        price_changed = False
        if edits.get("price_cny") is not None:
            new_price = _parse_price(edits["price_cny"])
            if new_price is None or new_price <= 0:
                raise ProductError("售价必须大于 0")
            if current["price_cny"] is None or abs(new_price - current["price_cny"]) > 1e-9:
                price_changed = True
                _set("price_cny", new_price)
        if not sets:
            return get_product(product_id)
        changed = [s.split("=")[0] for s in sets]
        if "status" in changed:
            _log_op(c, product_id, "status_changed",
                    f"{STATUSES.get(current['status'], current['status'])} → "
                    f"{STATUSES.get(normalize_status(edits['status']), edits['status'])}")
        else:
            _log_op(c, product_id, "edited", f"修改字段：{'、'.join(changed)}")
        _set("updated_at", now)
        c.execute(f"UPDATE products SET {','.join(sets)} WHERE id=?", (*vals, product_id))
        if price_changed:
            c.execute(
                "INSERT INTO product_price_history(product_id,old_price,new_price,source,created_at) "
                "VALUES(?,?,?,?,?)",
                (product_id, current["price_cny"], new_price, price_source, now))
            platform_now = normalize_platform(edits["platform"]) if edits.get("platform") is not None else current["platform"]
            url_now = normalize_url(edits["url"]) if edits.get("url") is not None else current["url"]
            c.execute("UPDATE products SET dedupe_hash=? WHERE id=?",
                      (dedupe_hash(platform_now, url_now, new_price), product_id))
        c.commit()
    finally:
        c.close()
    return get_product(product_id)


# ---------------------------------------------------------------- CSV 导入

COLUMN_ALIASES = {
    "name": ["商品名", "商品名称", "标题", "商品标题", "名称", "name", "title", "product_name"],
    "platform": ["平台", "platform", "店铺平台"],
    "url": ["链接", "URL", "url", "商品链接", "宝贝链接", "link"],
    "price_cny": ["售价", "价格", "一口价", "售价(元)", "售价（元）", "price", "price_cny"],
    "cost_cny": ["拿货价", "成本", "进价", "拿货成本", "cost", "cost_cny"],
    "status": ["状态", "status", "商品状态"],
    "category": ["类目", "分类", "商品类目", "category"],
    "sku_code": ["SKU编码", "SKU", "sku编码", "编码", "sku_code", "商家编码"],
    "spec": ["规格", "SKU规格", "spec", "规格名称"],
    "stock": ["库存", "stock", "库存数量"],
    "image_url": ["图片", "图片链接", "主图", "image_url"],
}


def _map_columns(fieldnames):
    mapping = {}
    normalized = {str(f).strip(): f for f in (fieldnames or []) if f is not None}
    for field, aliases in COLUMN_ALIASES.items():
        for alias in aliases:
            if alias in normalized:
                mapping[field] = normalized[alias]
                break
            lower = {k.lower(): v for k, v in normalized.items()}
            if alias.lower() in lower:
                mapping[field] = lower[alias.lower()]
                break
    return mapping


def import_csv(csv_text, default_platform="other"):
    """CSV 导入：哈希去重（平台+链接+售价），同链接改价更新并写历史。

    返回 {total_rows, created, skipped_duplicates, price_updated,
    failed, failures:[{row, reason}], column_mapping, created_ids}。
    """
    text = (csv_text or "").lstrip("\ufeff")
    if not text.strip():
        raise ProductError("CSV 内容为空")
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise ProductError("CSV 缺表头行")
    mapping = _map_columns(reader.fieldnames)
    if "name" not in mapping:
        raise ProductError("CSV 缺商品名列（商品名/标题），无法导入")
    if "price_cny" not in mapping:
        raise ProductError("CSV 缺售价列（售价/价格/一口价），无法导入")

    created_ids, failures = [], []
    skipped, price_updated, total_rows, skus_upserted = 0, 0, 0, 0
    seen_hashes = set()
    c = _conn()
    try:
        existing_hashes = {r[0] for r in c.execute("SELECT dedupe_hash FROM products").fetchall()}
        for idx, row in enumerate(reader, start=2):
            if row is None or not any(str(v or "").strip() for v in row.values()):
                continue
            total_rows += 1

            def _get(field):
                col = mapping.get(field)
                return str(row.get(col) or "").strip() if col else ""

            name = _get("name")
            price = _parse_price(_get("price_cny"))
            if not name:
                failures.append({"row": idx, "reason": "商品名为空"})
                continue
            if price is None or price <= 0:
                failures.append({"row": idx, "reason": f"售价不可解析或不大于 0：{_get('price_cny')!r}"})
                continue
            platform = normalize_platform(_get("platform"), default=normalize_platform(default_platform))
            url = _get("url")
            cost = _parse_price(_get("cost_cny")) if _get("cost_cny") else None
            if cost is not None and cost < 0:
                failures.append({"row": idx, "reason": "拿货价为负"})
                continue
            h = dedupe_hash(platform, url, price)
            if h in seen_hashes or h in existing_hashes:
                skipped += 1
                continue
            seen_hashes.add(h)
            sku_code, spec = _get("sku_code"), _get("spec")

            def _upsert_sku(pid):
                if not (sku_code or spec):
                    return 0
                now = _now()
                hit = c.execute(
                    "SELECT * FROM product_skus WHERE product_id=? AND sku_code=? AND spec=?",
                    (pid, sku_code, spec)).fetchone()
                if hit is None:
                    sid = f"sku-{uuid.uuid4().hex[:10]}"
                    c.execute("INSERT INTO product_skus(id,product_id,sku_code,spec,price_cny,cost_cny,"
                              "created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
                              (sid, pid, sku_code, spec, price, cost, now, now))
                    c.execute("INSERT INTO product_price_history(product_id,old_price,new_price,source,sku_id,created_at) "
                              "VALUES(?,?,?,?,?,?)", (pid, None, price, "import", sid, now))
                    return 1
                if abs((hit["price_cny"] or 0) - price) > 1e-9:
                    c.execute("UPDATE product_skus SET price_cny=?, cost_cny=COALESCE(?,cost_cny), updated_at=? WHERE id=?",
                              (price, cost, now, hit["id"]))
                    c.execute("INSERT INTO product_price_history(product_id,old_price,new_price,source,sku_id,created_at) "
                              "VALUES(?,?,?,?,?,?)", (pid, hit["price_cny"], price, "import", hit["id"], now))
                    return 1
                return 0

            existing = _find_by_identity(c, platform, url, name)
            if existing is not None:
                # 同平台+链接（或同名）但售价变化：改价 + 历史（来源=导入）
                pid = existing["id"]
                old_price = existing["price_cny"]
                now = _now()
                c.execute(
                    "UPDATE products SET price_cny=?, cost_cny=COALESCE(?,cost_cny), "
                    "status=?, dedupe_hash=?, updated_at=? WHERE id=?",
                    (price, cost, normalize_status(_get("status"), default=existing["status"]),
                     h, now, pid))
                c.execute(
                    "INSERT INTO product_price_history(product_id,old_price,new_price,source,created_at) "
                    "VALUES(?,?,?,?,?)", (pid, old_price, price, "import", now))
                existing_hashes.add(h)
                price_updated += 1
                skus_upserted += _upsert_sku(pid)
                continue
            try:
                stock_val = _parse_stock(_get("stock")) if _get("stock") else None
            except ProductError:
                failures.append({"row": idx, "reason": f"库存不可解析：{_get('stock')!r}"})
                continue
            pid = _insert(c, {
                "name": name, "category": _get("category"), "platform": platform,
                "url": url, "price_cny": price, "cost_cny": cost,
                "status": normalize_status(_get("status")), "lifecycle": "new",
                "source": "csv_import", "stock": stock_val,
                "image_url": _get("image_url")})
            existing_hashes.add(h)
            created_ids.append(pid)
            skus_upserted += _upsert_sku(pid)
        c.commit()
    finally:
        c.close()
    return {
        "total_rows": total_rows,
        "created": len(created_ids),
        "created_ids": created_ids,
        "skipped_duplicates": skipped,
        "price_updated": price_updated,
        "skus_upserted": skus_upserted,
        "failed": len(failures),
        "failures": failures,
        "column_mapping": mapping,
        "note": "去重口径：平台+链接+售价哈希重复跳过；同链接售价变化按导入改价更新并写价格历史。",
    }


# ---------------------------------------------------------------- PriceWatch

def _margin_impact(current, suggested, cost):
    if cost is None:
        return {"status": "insufficient_data", "missing_items": ["拿货价"],
                "note": "缺拿货价，毛利影响不可算；补齐拿货价后可评估调价对毛利的影响。"}
    def _m(price):
        return round((price - cost) / price, 4) if price else None
    return {
        "status": "ok", "cost_cny": cost,
        "unit_profit_now": round(current - cost, 2),
        "unit_profit_suggested": round(suggested - cost, 2),
        "margin_rate_now": _m(current), "margin_rate_suggested": _m(suggested),
        "note": "毛利影响按（售价-拿货价）/售价估算，未含平台费/运费/退货损耗；"
                "完整口径请在选品利润测算中复核。",
    }


def _proposal_row(r):
    import json as _json
    return {
        "id": r["id"], "product_id": r["product_id"], "sku_id": r["sku_id"],
        "scan_id": r["scan_id"], "current_price": r["current_price"],
        "suggested_price": r["suggested_price"], "basis": r["basis"],
        "evidence": _json.loads(r["evidence_json"] or "{}"),
        "margin_impact": _json.loads(r["margin_impact_json"] or "{}"),
        "status": r["status"], "created_at": r["created_at"],
        "decided_at": r["decided_at"], "decided_by": r["decided_by"],
        "decision_note": r["decision_note"],
    }


def _fetch_market_samples(product, provided_samples, use_real, tool_calls):
    """取竞品带价样本：优先调用方提供样本（口径标注 provided），否则走选品真实源。

    工具调用逐条记录（工具/入参/状态/样本量/耗时），失败如实记录不吞。
    """
    import time as _time
    if provided_samples is not None:
        samples = [s for s in provided_samples if isinstance(s, dict)]
        tool_calls.append({
            "tool": "provided_samples", "product_id": product["id"],
            "status": "ok", "sample_total": len(samples),
            "priced_count": sum(1 for s in samples if s.get("price_cny")),
            "note": "调用方提供样本（口径 provided，非实时抓取）"})
        return samples, "provided"
    keyword = (product.get("category") or product.get("name") or "").strip()
    t0 = _time.time()
    try:
        from .selection import analyze
        result = analyze(keyword, "both", 10000, use_real=use_real)
        samples = result.get("real_products") or []
        tool_calls.append({
            "tool": "selection.analyze", "product_id": product["id"],
            "keyword": keyword, "status": "ok",
            "selection_status": result.get("selection_status"),
            "sample_total": len(samples),
            "priced_count": sum(1 for s in samples if s.get("price_cny")),
            "duration_ms": round((_time.time() - t0) * 1000)})
        return samples, "selection_real_sources"
    except Exception as e:
        tool_calls.append({
            "tool": "selection.analyze", "product_id": product["id"],
            "keyword": keyword, "status": "failed",
            "error": f"{type(e).__name__}: {e}",
            "duration_ms": round((_time.time() - t0) * 1000)})
        return [], "selection_real_sources"


def scan_price_watch(product_ids=None, provided_samples=None, use_real=True):
    """PriceWatch 巡检：现价 vs 市场价格带（p25/中位/p75 + 空白带）。

    规则（确定性）：现价 > p75×1.10 → 建议回落至 p75（有内部空白带
    且切入价毛利达标时优先空白带中点）；现价 < p25×0.90 → 建议
    提升至 p25；带内不提议。带价样本 <3 明示证据不足、不提议。
    """
    import json as _json
    import time as _time
    from .selection import MIN_PRICED_SAMPLES, price_band
    from .selection_deep import price_distribution

    scan_id = f"scan-{uuid.uuid4().hex[:10]}"
    c = _conn()
    try:
        if product_ids:
            rows = []
            for pid in product_ids:
                r = c.execute("SELECT * FROM products WHERE id=?", (pid,)).fetchone()
                if r is not None:
                    rows.append(r)
        else:
            rows = c.execute(
                "SELECT * FROM products WHERE status='on_sale' ORDER BY created_at").fetchall()
        products = [_row_to_product(r) for r in rows]
    finally:
        c.close()

    proposals, skipped, tool_calls = [], [], []
    for product in products:
        pid = product["id"]
        current = product.get("price_cny")
        if current is None:
            skipped.append({"product_id": pid, "name": product["name"],
                            "reason": "档案无售价（草稿），无法巡检比对"})
            continue
        samples, sample_source = _fetch_market_samples(
            product, provided_samples, use_real, tool_calls)
        priced = [s for s in samples if s.get("price_cny")]
        t0 = _time.time()
        band = price_band(priced) if priced else None
        dist = price_distribution(priced) if priced else {"status": "insufficient_data"}
        tool_calls.append({
            "tool": "selection_deep.price_distribution", "product_id": pid,
            "status": "ok" if dist.get("status") == "ok" else "insufficient_data",
            "priced_count": len(priced), "min_priced_samples": MIN_PRICED_SAMPLES,
            "duration_ms": round((_time.time() - t0) * 1000)})
        if len(priced) < MIN_PRICED_SAMPLES or not band:
            skipped.append({
                "product_id": pid, "name": product["name"],
                "reason": f"证据不足：带价竞品样本 {len(priced)} 个（需 ≥{MIN_PRICED_SAMPLES}），不提议调价",
                "priced_count": len(priced), "sample_source": sample_source})
            continue

        p25, median, p75 = band["p25"], band["median"], band["p75"]
        suggested, basis = None, None
        interior_blanks = [b for b in dist.get("blank_bands", [])
                           if b.get("position") == "interior"]
        if current > p75 * 1.10:
            suggested = round(p75, 2)
            basis = (f"现价 ¥{current:g} 高于竞品 p75 ¥{p75:g} 逾 10%"
                     f"（带价样本 {len(priced)} 个，区间 ¥{band['min']:g}–¥{band['max']:g}，"
                     f"中位 ¥{median:g}），建议回落至 p75 进入主流价格带。")
            if interior_blanks:
                blank = interior_blanks[0]
                midpoint = round((blank["low"] + blank["high"]) / 2, 2)
                cost = product.get("cost_cny")
                margin_ok = cost is None or (midpoint - cost) / midpoint >= 0.25
                if midpoint < current and margin_ok:
                    suggested = midpoint
                    basis = (f"现价 ¥{current:g} 高于竞品 p75 ¥{p75:g}；样本内存在内部空白带 "
                             f"{blank['label']}（两侧均有竞品、该段未观察到竞品），"
                             f"建议切入空白带中点 ¥{midpoint:g}"
                             + ("（按拿货价估算毛利率达标）" if cost is not None else "（缺拿货价，毛利未验证）")
                             + f"。带价样本 {len(priced)} 个，中位 ¥{median:g}。")
        elif current < p25 * 0.90:
            suggested = round(p25, 2)
            basis = (f"现价 ¥{current:g} 低于竞品 p25 ¥{p25:g} 逾 10%"
                     f"（带价样本 {len(priced)} 个，中位 ¥{median:g}），"
                     f"定价偏低，建议提升至 p25 保留毛利空间。")
        if suggested is None:
            skipped.append({
                "product_id": pid, "name": product["name"],
                "reason": f"现价 ¥{current:g} 在竞品主流带内（p25 ¥{p25:g}–p75 ¥{p75:g}），无需调价",
                "priced_count": len(priced), "price_band": band})
            continue

        evidence = {
            "sample_source": sample_source, "sample_total": len(samples),
            "priced_count": len(priced), "price_band": band,
            "blank_bands": dist.get("blank_bands", []),
            "distribution_summary": dist.get("summary_lines", []),
            "tool_calls": [t for t in tool_calls if t.get("product_id") == pid],
        }
        margin_impact = _margin_impact(current, suggested, product.get("cost_cny"))
        now = _now()
        prop_id = f"prop-{uuid.uuid4().hex[:10]}"
        c = _conn()
        try:
            c.execute("UPDATE price_proposals SET status='superseded' "
                      "WHERE product_id=? AND status='pending'", (pid,))
            c.execute(
                "INSERT INTO price_proposals(id,product_id,sku_id,scan_id,current_price,"
                "suggested_price,basis,evidence_json,margin_impact_json,status,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (prop_id, pid, None, scan_id, current, suggested, basis,
                 _json.dumps(evidence, ensure_ascii=False),
                 _json.dumps(margin_impact, ensure_ascii=False), "pending", now))
            c.commit()
            row = c.execute("SELECT * FROM price_proposals WHERE id=?", (prop_id,)).fetchone()
        finally:
            c.close()
        proposal = _proposal_row(row)
        proposal["product_name"] = product["name"]
        proposal["channel"] = product["platform"]
        proposal["channel_label"] = product["platform_label"]
        proposals.append(proposal)

    return {
        "scan_id": scan_id, "scanned": len(products),
        "proposals": proposals, "proposal_count": len(proposals),
        "skipped": skipped, "tool_calls": tool_calls,
        "basis_note": "价格带与空白带由带价竞品样本确定性计算（selection.price_band + "
                      "selection_deep.price_distribution）；样本不足不提议，提议须人工批准后才改价。",
    }


def list_proposals(status=""):
    c = _conn()
    try:
        if status:
            rows = c.execute("SELECT * FROM price_proposals WHERE status=? ORDER BY created_at DESC",
                             (status,)).fetchall()
        else:
            rows = c.execute("SELECT * FROM price_proposals ORDER BY created_at DESC").fetchall()
        names = {r["id"]: (r["name"], r["platform"]) for r in
                 c.execute("SELECT id,name,platform FROM products").fetchall()}
    finally:
        c.close()
    items = []
    for r in rows:
        p = _proposal_row(r)
        name, platform = names.get(p["product_id"], ("", ""))
        p["product_name"] = name
        p["channel"] = platform
        p["channel_label"] = PLATFORMS.get(platform, platform)
        items.append(p)
    return {"items": items, "total": len(items),
            "pending_count": sum(1 for p in items if p["status"] == "pending")}


def decide_proposal(proposal_id, decision, approver="", note=""):
    """批准/驳回调价提议：批准即改价并写价格历史（来源 price_watch）。"""
    if decision not in ("approve", "reject"):
        raise ProductError("decision 必须是 approve 或 reject")
    c = _conn()
    try:
        r = c.execute("SELECT * FROM price_proposals WHERE id=?", (proposal_id,)).fetchone()
        if r is None:
            raise ProductNotFound("调价提议不存在")
        proposal = _proposal_row(r)
        if proposal["status"] != "pending":
            raise ProductConflict(f"提议已决策（{proposal['status']}），不能重复决策")
        now = _now()
        new_status = "approved" if decision == "approve" else "rejected"
        c.execute("UPDATE price_proposals SET status=?, decided_at=?, decided_by=?, "
                  "decision_note=? WHERE id=?",
                  (new_status, now, approver or "", note or "", proposal_id))
        c.commit()
    finally:
        c.close()
    applied = None
    if decision == "approve":
        applied = update_product(proposal["product_id"],
                                 {"price_cny": proposal["suggested_price"]},
                                 price_source="price_watch")
    result = list_proposals()
    decided = next(p for p in result["items"] if p["id"] == proposal_id)
    return {"proposal": decided, "applied_product": applied}


# ---------------------------------------------------------------- 适配器

ADAPTERS = [
    {
        "platform": "taobao", "platform_label": "淘宝",
        "status": "needs_config",
        "access_path": "淘宝开放平台（open.taobao.com）创建应用 → 商家店铺授权（OAuth）→ "
                       "调用 taobao.items.onsale.get 等商品接口同步在售商品；需商家本人完成应用审核与店铺授权。",
        "sync_note": "直连未配置前，请从千牛/生意参谋导出商品 CSV 后在本页导入同步。",
    },
    {
        "platform": "pinduoduo", "platform_label": "拼多多",
        "status": "needs_config",
        "access_path": "拼多多开放平台（open.pinduoduo.com）创建应用 → 商家授权 → "
                       "调用 pdd.goods.list.get 同步商品；需商家本人完成应用与店铺授权。",
        "sync_note": "直连未配置前，请从拼多多商家后台导出商品 CSV 后在本页导入同步。",
    },
    {
        "platform": "douyin", "platform_label": "抖音",
        "status": "needs_config",
        "access_path": "抖音电商开放平台（op.jinritemai.com）创建应用 → 店铺授权 → "
                       "调用商品列表接口同步；需商家本人完成应用审核与店铺授权。",
        "sync_note": "直连未配置前，请从抖音小店后台导出商品 CSV 后在本页导入同步。",
    },
    {
        "platform": "jd", "platform_label": "京东",
        "status": "needs_config",
        "access_path": "京东宙斯开放平台（jos.jd.com）创建应用 → 商家授权 → "
                       "调用 ware 域商品接口同步；需商家本人完成应用与店铺授权。",
        "sync_note": "直连未配置前，请从京东商家后台导出商品 CSV 后在本页导入同步。",
    },
]


def adapters_status():
    return {
        "items": ADAPTERS,
        "total": len(ADAPTERS),
        "note": "平台 API 直连均需商家本人授权，未配置前不展示任何同步数据；"
                "当前真实同步路径为各平台后台导出 CSV 后导入本页。",
    }


# ---------------------------------------------------------------- 批量与导出（refactor-ra）

def batch_status(product_ids, status):
    """批量上下架：逐条校验，成功写操作日志，返回逐条明细。"""
    target = normalize_status(status, default="")
    if target not in STATUSES:
        raise ProductError(f"目标状态必须是 {'/'.join(STATUSES.values())} 之一")
    ids = [str(x) for x in (product_ids or []) if str(x).strip()]
    if not ids:
        raise ProductError("请选择要批量操作的商品")
    results = []
    c = _conn()
    try:
        for pid in ids:
            r = c.execute("SELECT * FROM products WHERE id=?", (pid,)).fetchone()
            if r is None:
                results.append({"product_id": pid, "ok": False,
                                "error": "商品档案不存在"})
                continue
            cur = dict(r)
            if cur["status"] == target:
                results.append({"product_id": pid, "ok": True,
                                "name": cur["name"], "status": target,
                                "note": "状态未变化"})
                continue
            now = _now()
            c.execute("UPDATE products SET status=?, updated_at=? WHERE id=?",
                      (target, now, pid))
            _log_op(c, pid, "batch_status",
                    f"{STATUSES.get(cur['status'], cur['status'])} → {STATUSES[target]}（批量）")
            results.append({"product_id": pid, "ok": True,
                            "name": cur["name"], "status": target})
        c.commit()
    finally:
        c.close()
    ok = sum(1 for r in results if r["ok"])
    return {"total": len(results), "success_count": ok,
            "failed_count": len(results) - ok, "results": results,
            "status": target, "status_label": STATUSES[target]}


def batch_price(items):
    """批量改价（Bulk Editor 保存）：逐条校验，写价格历史与操作日志。"""
    rows = [i for i in (items or []) if isinstance(i, dict)]
    if not rows:
        raise ProductError("批量改价清单不能为空")
    results = []
    for item in rows:
        pid = str(item.get("product_id") or "")
        try:
            if not pid:
                raise ProductError("商品 id 为空")
            price = _parse_price(item.get("price_cny"))
            if price is None or price <= 0:
                raise ProductError("售价必须大于 0")
            if price > 100_000_000:
                raise ProductError("售价超出合理范围（上限 ¥1 亿）")
            edits = {"price_cny": price}
            if "cost_cny" in item:
                edits["cost_cny"] = item.get("cost_cny")
            updated = update_product(pid, edits, price_source="manual")
            c = _conn()
            try:
                _log_op(c, pid, "batch_price", f"批量改价至 ¥{price:g}")
                c.commit()
            finally:
                c.close()
            results.append({"product_id": pid, "ok": True,
                            "name": updated["name"], "price_cny": price})
        except ProductError as e:
            results.append({"product_id": pid, "ok": False, "error": str(e)})
    ok = sum(1 for r in results if r["ok"])
    return {"total": len(results), "success_count": ok,
            "failed_count": len(results) - ok, "results": results,
            "basis": "改价写入价格历史（来源：手工）；失败条目不影响其余条目"}


def add_product_note(product_id, text, author="商家"):
    """内部备注：写操作日志（仅商家可见）。"""
    text = str(text or "").strip()
    if not text:
        raise ProductError("备注内容不能为空")
    if len(text) > 500:
        raise ProductError("备注内容不能超过 500 字")
    c = _conn()
    try:
        r = c.execute("SELECT id FROM products WHERE id=?", (product_id,)).fetchone()
        if r is None:
            raise ProductNotFound("商品档案不存在")
        _log_op(c, product_id, "note", text,
                actor=str(author or "商家").strip() or "商家")
        c.commit()
    finally:
        c.close()
    return {"product_id": product_id, "text": text, "created_at": _now()}


def price_history_recent(limit=100, offset=0):
    """跨商品价格历史汇总（价格管理视图）。"""
    c = _conn()
    try:
        rows = c.execute(
            "SELECT h.product_id,h.old_price,h.new_price,h.source,h.sku_id,h.created_at,"
            " p.name,p.platform FROM product_price_history h"
            " JOIN products p ON p.id=h.product_id"
            " ORDER BY h.id DESC LIMIT ? OFFSET ?", (limit, offset)).fetchall()
        total = c.execute("SELECT COUNT(*) FROM product_price_history").fetchone()[0]
    finally:
        c.close()
    items = [{"product_id": r["product_id"], "product_name": r["name"],
              "platform": r["platform"],
              "platform_label": PLATFORMS.get(r["platform"], r["platform"]),
              "old_price": r["old_price"], "new_price": r["new_price"],
              "source": r["source"],
              "source_label": PRICE_SOURCES.get(r["source"], r["source"]),
              "sku_id": r["sku_id"], "created_at": r["created_at"]}
             for r in rows]
    return {"items": items, "total": total}


PRODUCT_EXPORT_COLUMNS = ["商品名", "类目", "渠道", "售价", "成本价", "库存",
                          "状态", "生命周期", "来源", "商品链接", "图片链接",
                          "近30日销量", "可售天数"]


def export_products(platform="", status="", q="", view="", channel=""):
    """同步生成商品 CSV 并落导出历史（口径明示：同步生成）。"""
    import json as _json
    data = list_products(platform=platform, status=status, q=q, view=view,
                         channel=channel)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(PRODUCT_EXPORT_COLUMNS)
    for p in data["items"]:
        writer.writerow([
            p["name"], p["category"], p["platform_label"],
            "" if p["price_cny"] is None else p["price_cny"],
            "" if p["cost_cny"] is None else p["cost_cny"],
            "" if p.get("stock") is None else p["stock"],
            p["status_label"], p["lifecycle_label"], p["source_label"],
            p["url"], p.get("image_url") or "", p.get("sales_30d", 0),
            "" if p.get("sellable_days") is None else p["sellable_days"]])
    csv_text = buf.getvalue()
    export_id = f"pexp-{uuid.uuid4().hex[:10]}"
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    filename = f"products-{stamp}.csv"
    filters = {"platform": platform, "status": status, "q": q, "view": view,
               "channel": channel}
    c = _conn()
    try:
        c.execute(
            "INSERT INTO product_exports(id,filename,row_count,filters_json,csv_text,created_at)"
            " VALUES(?,?,?,?,?,?)",
            (export_id, filename, len(data["items"]),
             _json.dumps(filters, ensure_ascii=False), csv_text, _now()))
        c.commit()
    finally:
        c.close()
    return {"id": export_id, "filename": filename,
            "row_count": len(data["items"]), "filters": filters,
            "created_at": _now(),
            "basis": "同步生成 CSV（当前筛选口径），生成后可下载；历史保留在本机"}


def list_product_exports(limit=50):
    import json as _json
    c = _conn()
    try:
        rows = c.execute(
            "SELECT id,filename,row_count,filters_json,created_at FROM product_exports"
            " ORDER BY created_at DESC, id DESC LIMIT ?", (limit,)).fetchall()
    finally:
        c.close()
    items = []
    for r in rows:
        d = dict(r)
        d["filters"] = _json.loads(d.pop("filters_json") or "{}")
        items.append(d)
    return {"items": items, "total": len(items)}


def get_product_export(export_id):
    c = _conn()
    try:
        row = c.execute("SELECT * FROM product_exports WHERE id=?",
                        (export_id,)).fetchone()
    finally:
        c.close()
    if row is None:
        raise ProductNotFound("导出记录不存在")
    return dict(row)
