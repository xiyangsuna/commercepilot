"""客户中心聚合（库存履约+客户中心域）。

只读聚合两个来源，不造假数据：
- 订单域 orders 表（并行建设中）：防御式探测表与列名别名，表不存在时
  orders_ready=False 并明示「订单模块未就绪」，不阻塞工单聚合。
- 客服工单 tickets（db.list_tickets）：客户标识取工单联系人字段
  （buyer_nick/buyer/customer/contact 等），无联系人时尝试经 order_id
  关联订单买家，仍无则归入「未标识联系人」分组并明示。

演示工单（is_demo）默认不计入客户聚合（与客服 SLA 口径一致），
响应中以 demo_tickets_excluded 明示排除数量；include_demo=True 可含入。

同时提供订单/发货的防御式读取（read_orders / read_shipments），供
库存域发货记录视图与发货扣减复用。
"""
import csv
import io
import json
import uuid
from datetime import datetime, timezone

from .. import db
from . import perf_cache

ORDERS_NOT_READY_NOTICE = "订单模块未就绪：尚未检测到订单表，当前仅按客服工单聚合；订单域上线后将自动并入购买数据。"
SHIPMENTS_NOT_READY_NOTICE = "订单模块未就绪：尚未检测到订单/发货记录表，待订单域上线后此处自动显示发货记录。"

_ORDER_TABLES = ("orders", "order_records", "trade_orders", "shop_orders")
_SHIPMENT_TABLES = ("shipments", "order_shipments", "shipment_records",
                    "order_shipment_records", "deliveries", "order_deliveries")

_ID_COLS = ("id", "order_id", "order_no", "trade_id", "tid")
_BUYER_COLS = ("buyer_nick", "buyer", "buyer_name", "customer", "customer_name",
               "nickname", "contact", "contact_name", "receiver_name", "user_name")
_AMOUNT_COLS = ("total_amount", "amount", "pay_amount", "paid_amount", "payment",
                "total_price", "actual_amount", "buyer_paid", "gmv")
_TIME_COLS = ("created_at", "order_time", "paid_at", "placed_at", "pay_time",
              "ordered_at", "create_time")
_STATUS_COLS = ("status", "order_status", "trade_status")
_PRODUCT_COLS = ("product_name", "product", "title", "item_title", "goods_name",
                 "product_title", "item_name")
_SKU_COLS = ("sku_code", "sku", "sku_id", "outer_sku_id", "merchant_code")
_QTY_COLS = ("quantity", "qty", "num", "count", "item_count", "buy_num")
_ITEMS_COLS = ("items_json", "items", "order_items_json", "order_items",
               "payload_json", "detail_json")
_CARRIER_COLS = ("carrier", "logistics_company", "express_company", "company",
                 "courier", "logistics", "shipping_company")
_TRACKING_COLS = ("tracking_no", "tracking_number", "waybill_no", "express_no",
                  "logistics_no", "tracking", "express_id")
_SHIPPED_COLS = ("shipped_at", "ship_time", "shipped_time", "delivery_time",
                 "delivered_at", "send_time")
_SHIP_ID_COLS = ("id", "shipment_id", "ship_id", "delivery_id")
_ORDER_REF_COLS = ("order_no", "order_id", "trade_id", "tid", "order_ref")

_TICKET_CONTACT_FIELDS = ("buyer_nick", "buyer", "buyer_name", "customer",
                          "customer_name", "contact", "contact_name",
                          "nickname", "user_name", "sender", "from_user")

UNIDENTIFIED_KEY = "unidentified"
UNIDENTIFIED_LABEL = "未标识联系人（工单）"


def _now():
    return datetime.now(timezone.utc).isoformat()


def _table_exists(c, name):
    row = c.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (name,)).fetchone()
    return row is not None


def _columns(c, table):
    try:
        return [r[1] for r in c.execute(f"PRAGMA table_info({table})").fetchall()]
    except Exception:
        return []


def _pick(row: dict, aliases):
    for a in aliases:
        if a in row and row[a] is not None and str(row[a]).strip() != "":
            return row[a]
    return None


def _num(value):
    if value is None:
        return None
    try:
        return float(str(value).replace(",", "").replace("¥", "").strip())
    except (TypeError, ValueError):
        return None


def _parse_items(raw):
    """从 items_json/payload_json 解析订单行项；解析失败返回 []。"""
    if raw is None:
        return []
    data = raw
    if isinstance(raw, str):
        try:
            data = json.loads(raw)
        except (ValueError, TypeError):
            return []
    if isinstance(data, dict):
        for key in ("items", "order_items", "lines", "products"):
            if isinstance(data.get(key), list):
                data = data[key]
                break
        else:
            return []
    if not isinstance(data, list):
        return []
    items = []
    for it in data:
        if not isinstance(it, dict):
            continue
        items.append({
            "product_name": str(_pick(it, _PRODUCT_COLS) or "").strip(),
            "sku_code": str(_pick(it, _SKU_COLS) or "").strip(),
            "quantity": _num(_pick(it, _QTY_COLS)) or 1,
            "amount": _num(_pick(it, _AMOUNT_COLS)),
        })
    return items


def _order_plan(columns):
    """列计划：每字段实际存在的别名列（保序），逐行直取替代别名全扫描。"""
    cols = set(columns)

    def present(aliases):
        return [a for a in aliases if a in cols]

    return {
        "items": present(_ITEMS_COLS), "product": present(_PRODUCT_COLS),
        "sku": present(_SKU_COLS), "qty": present(_QTY_COLS),
        "amount": present(_AMOUNT_COLS), "id": present(_ID_COLS),
        "status": present(_STATUS_COLS), "buyer": present(_BUYER_COLS),
        "buyer_key": present(("buyer_key",)),
        "time": present(_TIME_COLS),
    }


def _pick_cols(row, cols):
    for c in cols:
        v = row.get(c)
        if v is not None and str(v).strip() != "":
            return v
    return None


def _normalize_order(row: dict, plan=None) -> dict:
    if plan is None:
        plan = _order_plan(row.keys())
    items = _parse_items(_pick_cols(row, plan["items"]))
    if not items:
        product = str(_pick_cols(row, plan["product"]) or "").strip()
        sku = str(_pick_cols(row, plan["sku"]) or "").strip()
        if product or sku:
            items = [{"product_name": product, "sku_code": sku,
                      "quantity": _num(_pick_cols(row, plan["qty"])) or 1,
                      "amount": _num(_pick_cols(row, plan["amount"]))}]
    order_no = str(row.get("order_no") or "").strip()
    internal_id = str(_pick_cols(row, plan["id"]) or "").strip()
    status_raw = _pick_cols(row, plan["status"])
    status = str(status_raw).strip() if status_raw is not None else None
    time_raw = _pick_cols(row, plan["time"])
    return {
        # 对外标识优先平台订单号（工单 order_id 多为订单号），内部 id 保留备查
        "id": order_no or internal_id,
        "internal_id": internal_id,
        "order_no": order_no,
        "platform": str(row.get("platform") or "").strip(),
        "buyer": str(_pick_cols(row, plan["buyer"]) or "").strip(),
        "buyer_key": str(_pick_cols(row, plan.get("buyer_key") or []) or "").strip(),
        "amount": _num(_pick_cols(row, plan["amount"])),
        "created_at": str(time_raw).strip() if time_raw is not None else None,
        "status": status,
        "is_refund": (status or "") in ("refunding", "refunded"),
        "items": items,
    }


def read_orders(limit=1000):
    """防御式读取订单。返回 (ready, orders, table_name)。表不存在 ready=False。"""
    try:
        tables = perf_cache.table_set()
        table = next((t for t in _ORDER_TABLES if t in tables), None)
        if not table:
            return False, [], None
        c = perf_cache.thread_conn()
        # deep2-perf：列计划 + 只取需要的列（原 SELECT * + 逐行别名扫描）
        plan, select_cols = _cached_order_plan(c, table)
        rows = c.execute(
            f"SELECT {select_cols} FROM {table} LIMIT ?", (limit,)).fetchall()
        orders = [_normalize_order(dict(r), plan) for r in rows]
        return True, orders, table
    except Exception:
        return False, [], None


_order_plans = {}


def _cached_order_plan(c, table):
    from ..config import db_path, db_identity
    from .. import db as _db
    key = (db_identity(), _db.schema_generation(), table)
    hit = _order_plans.get(key)
    if hit is not None:
        return hit
    columns = [r[1] for r in c.execute(f"PRAGMA table_info({table})").fetchall()]
    plan = _order_plan(columns)
    wanted = []
    for cols in plan.values():
        wanted.extend(cols)
    for extra in ("order_no", "platform"):
        if extra in columns:
            wanted.append(extra)
    select_cols = ", ".join(dict.fromkeys(wanted)) or "*"
    _order_plans[key] = (plan, select_cols)
    return plan, select_cols


def _normalize_shipment(row: dict, source: str) -> dict:
    items = _parse_items(_pick(row, _ITEMS_COLS))
    if not items:
        product = str(_pick(row, _PRODUCT_COLS) or "").strip()
        sku = str(_pick(row, _SKU_COLS) or "").strip()
        if product or sku:
            items = [{"product_name": product, "sku_code": sku,
                      "quantity": _num(_pick(row, _QTY_COLS)) or 1,
                      "amount": None}]
    shipped = _pick(row, _SHIPPED_COLS) or _pick(row, _TIME_COLS)
    return {
        "id": str(_pick(row, _SHIP_ID_COLS) or "").strip(),
        "order_id": str(_pick(row, _ORDER_REF_COLS) or "").strip(),
        "carrier": str(_pick(row, _CARRIER_COLS) or "").strip(),
        "tracking_no": str(_pick(row, _TRACKING_COLS) or "").strip(),
        "shipped_at": str(shipped).strip() if shipped is not None else None,
        "status": (str(_pick(row, _STATUS_COLS)).strip()
                   if _pick(row, _STATUS_COLS) is not None else None),
        "items": items,
        "source": source,
    }


def read_shipments(limit=500):
    """防御式读取发货记录。

    优先发货记录表；无发货表但订单表带物流字段时由订单行派生
    （source=orders）；两者皆无时 ready=False。
    返回 (ready, shipments, source)。
    """
    c = perf_cache.thread_conn()
    try:
        tables = perf_cache.table_set()
        table = next((t for t in _SHIPMENT_TABLES if t in tables), None)
        if table:
            rows = c.execute(f"SELECT * FROM {table} LIMIT ?", (limit,)).fetchall()
            return True, [_normalize_shipment(dict(r), table) for r in rows], table
        otable = next((t for t in _ORDER_TABLES if t in tables), None)
        if otable:
            cols = set(_columns(c, otable))
            if cols & (set(_TRACKING_COLS) | set(_SHIPPED_COLS) | set(_CARRIER_COLS)):
                rows = c.execute(f"SELECT * FROM {otable} LIMIT ?",
                                 (limit,)).fetchall()
                ships = []
                for r in rows:
                    s = _normalize_shipment(dict(r), "orders")
                    if s["tracking_no"] or s["shipped_at"] or s["carrier"]:
                        ships.append(s)
                return True, ships, "orders"
            return True, [], "orders"
        return False, [], None
    except Exception:
        return False, [], None


def shipments_view(limit=500) -> dict:
    ready, ships, source = read_shipments(limit)
    items = []
    for s in ships:
        first = s["items"][0] if s["items"] else {}
        items.append({
            "id": s["id"], "order_id": s["order_id"], "carrier": s["carrier"],
            "tracking_no": s["tracking_no"], "shipped_at": s["shipped_at"],
            "status": s["status"],
            "product_name": first.get("product_name", ""),
            "sku_code": first.get("sku_code", ""),
            "quantity": first.get("quantity"),
            "items": s["items"], "source": s["source"],
        })
    items.sort(key=lambda x: x.get("shipped_at") or "", reverse=True)
    if not ready:
        notice = SHIPMENTS_NOT_READY_NOTICE
    elif not items:
        notice = "暂无发货记录：订单发货后将在这里显示物流公司、单号与发货时间。"
    else:
        notice = None
    return {"ready": ready, "source": source, "notice": notice,
            "items": items, "total": len(items), "generated_at": _now()}


# ---------------------------------------------------------------- 客户聚合

def _ticket_contact(ticket: dict):
    for f in _TICKET_CONTACT_FIELDS:
        v = ticket.get(f)
        if v is not None and str(v).strip():
            return str(v).strip()
    return None


_REFUND_KEYWORDS = ("退款", "退货", "refund", "return")
_COMPLAINT_KEYWORDS = ("投诉", "complaint")


def _is_refund_ticket(t: dict) -> bool:
    if (t.get("category") or "") in ("return", "refund"):
        return True
    text = (t.get("text") or "").lower()
    return any(k in text for k in _REFUND_KEYWORDS)


def _is_complaint_ticket(t: dict) -> bool:
    if (t.get("category") or "") == "complaint":
        return True
    text = (t.get("text") or "").lower()
    return any(k in text for k in _COMPLAINT_KEYWORDS)


def _risk_flags(b: dict) -> list:
    """规则风险标注：每条标记带可核查依据（计数+工单/订单引用）。"""
    flags = []
    tickets = b["tickets"]
    orders = b["orders"]

    complaints = [t for t in tickets if _is_complaint_ticket(t)]
    if complaints:
        flags.append({
            "code": "complaint", "label": "投诉工单",
            "level": "高" if len(complaints) >= 2 else "中",
            "basis": (f"投诉相关工单 {len(complaints)} 张"
                      f"（{ '、'.join(str(t['id']) for t in complaints[:3]) }）"),
        })

    refund_tickets = [t for t in tickets if _is_refund_ticket(t)]
    refund_orders = [o for o in orders if o.get("is_refund")]
    refund_events = len(refund_tickets) + len(refund_orders)
    if refund_events >= 2:
        flags.append({
            "code": "frequent_refund", "label": "多次退款",
            "level": "高" if refund_events >= 3 else "中",
            "basis": (f"退款相关工单 {len(refund_tickets)} 张、退款中/已退款订单 "
                      f"{len(refund_orders)} 单，合计 {refund_events} 次"),
        })
    elif refund_events == 1:
        flags.append({
            "code": "refund_once", "label": "有退款记录", "level": "低",
            "basis": (f"退款相关工单 {len(refund_tickets)} 张、退款订单 "
                      f"{len(refund_orders)} 单"),
        })

    if b["consultation_count"] >= 3 and b["purchase_count"] == 0:
        flags.append({
            "code": "high_consult_no_order", "label": "高频咨询未下单",
            "level": "高" if b["consultation_count"] >= 5 else "中",
            "basis": (f"咨询 {b['consultation_count']} 次仍未下单"
                      f"（最近咨询 {b['last_consultation_at'] or '—'}）"),
        })
    return flags


def _ticket_summary(t: dict) -> dict:
    return {
        "id": t.get("id"), "category": t.get("category"),
        "status": t.get("status"), "text": (t.get("text") or "")[:200],
        "order_id": t.get("order_id"), "created_at": t.get("created_at"),
        "is_demo": bool(t.get("is_demo")),
    }


def _aggregate(include_demo=False):
    orders_ready, orders, _table = read_orders()
    tickets_all = db.list_tickets()
    demo_excluded = 0
    tickets = []
    for t in tickets_all:
        if t.get("is_demo") and not include_demo:
            demo_excluded += 1
            continue
        tickets.append(t)

    order_buyer = {}
    for o in orders:
        if not o["buyer"]:
            continue
        for ref in (o["id"], o.get("order_no"), o.get("internal_id")):
            if ref:
                order_buyer[str(ref)] = (o.get("buyer_key") or o["buyer"], o["buyer"])

    customers = {}

    def bucket(key, label, identified=True):
        if key not in customers:
            customers[key] = {
                "key": key, "label": label, "identified": identified,
                "purchase_count": 0, "purchase_amount": 0.0,
                "last_order_at": None, "consultation_count": 0,
                "last_consultation_at": None, "ticket_count": 0,
                "orders": [], "tickets": [],
            }
        return customers[key]

    for o in orders:
        buyer = o["buyer"]
        if buyer:
            # 脱敏昵称会撞名（b***），聚合键用 buyer_key 哈希，展示仍用昵称
            b = bucket(o.get("buyer_key") or buyer, buyer)
        else:
            b = bucket(UNIDENTIFIED_KEY, UNIDENTIFIED_LABEL, identified=False)
        b["purchase_count"] += 1
        if o["amount"] is not None:
            b["purchase_amount"] = round(b["purchase_amount"] + o["amount"], 2)
        if o["created_at"] and (b["last_order_at"] is None
                                 or o["created_at"] > b["last_order_at"]):
            b["last_order_at"] = o["created_at"]
        b["orders"].append(o)

    for t in tickets:
        contact = _ticket_contact(t)
        contact_key = contact
        if not contact and t.get("order_id"):
            hit = order_buyer.get(str(t["order_id"]).strip())
            if hit:
                contact_key, contact = hit
        if contact:
            b = bucket(contact_key or contact, contact)
        else:
            b = bucket(UNIDENTIFIED_KEY, UNIDENTIFIED_LABEL, identified=False)
        b["consultation_count"] += 1
        b["ticket_count"] += 1
        created = t.get("created_at")
        if created and (b["last_consultation_at"] is None
                        or str(created) > str(b["last_consultation_at"])):
            b["last_consultation_at"] = created
        b["tickets"].append(_ticket_summary(t))

    for b in customers.values():
        b["risk_flags"] = _risk_flags(b)
        levels = [f["level"] for f in b["risk_flags"]]
        b["risk_level"] = ("高" if "高" in levels else "中" if "中" in levels
                           else "低" if levels else "无")

    meta = {
        "orders_ready": orders_ready,
        "orders_notice": None if orders_ready else ORDERS_NOT_READY_NOTICE,
        "order_count": len(orders),
        "ticket_count": len(tickets),
        "demo_tickets_excluded": demo_excluded,
        "generated_at": _now(),
    }
    return customers, meta


SEGMENT_RULES = ("系统人群规则：复购=购买次数≥2；高价值=累计购买金额≥¥1000；"
                 "风险=风险等级中/高（投诉/多次退款/高频咨询未下单）。自定义标签由商家手工维护。")
SEGMENTS = {"repeat": "复购客户", "high_value": "高价值客户",
            "risk": "风险客户", "tagged": "已打标签"}
HIGH_VALUE_THRESHOLD_CNY = 1000.0
CUSTOMER_SORTS = ("recent", "amount", "orders", "consults")


def ensure_customer_schema():
    # deep2-perf：DDL 每库只跑一次
    perf_cache.schema_once("customers", _create_customer_schema)


def _create_customer_schema():
    c = db.conn()
    c.executescript("""
    CREATE TABLE IF NOT EXISTS customer_tags(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        customer_key TEXT NOT NULL, tag TEXT NOT NULL,
        created_at TEXT, UNIQUE(customer_key, tag));
    CREATE TABLE IF NOT EXISTS customer_notes(
        id TEXT PRIMARY KEY, customer_key TEXT NOT NULL,
        text TEXT NOT NULL, author TEXT, created_at TEXT);
    CREATE TABLE IF NOT EXISTS export_history(
        id TEXT PRIMARY KEY, domain TEXT NOT NULL, filename TEXT,
        rows INTEGER, filter_desc TEXT, content TEXT, created_at TEXT);
    """)
    c.commit()
    c.close()
    perf_cache.invalidate_table_set()


def _segments_of(b: dict, tags: list) -> list:
    segs = []
    if b["purchase_count"] >= 2:
        segs.append("repeat")
    if b["purchase_amount"] >= HIGH_VALUE_THRESHOLD_CNY:
        segs.append("high_value")
    if b["risk_level"] in ("高", "中"):
        segs.append("risk")
    if tags:
        segs.append("tagged")
    return segs


def _tags_map() -> dict:
    ensure_customer_schema()
    rows = perf_cache.thread_conn().execute(
        "SELECT customer_key, tag FROM customer_tags ORDER BY id").fetchall()
    out = {}
    for r in rows:
        out.setdefault(r["customer_key"], []).append(r["tag"])
    return out


def _notes_of(key: str) -> list:
    ensure_customer_schema()
    c = db.conn()
    rows = c.execute(
        "SELECT * FROM customer_notes WHERE customer_key=? ORDER BY created_at DESC",
        (key,)).fetchall()
    c.close()
    return [dict(r) for r in rows]


def _paginate(items: list, page: int, page_size: int):
    page = max(1, int(page or 1))
    page_size = min(100, max(1, int(page_size or 20)))
    total = len(items)
    total_pages = (total + page_size - 1) // page_size if total else 0
    start = (page - 1) * page_size
    return items[start:start + page_size], {
        "total": total, "page": page, "page_size": page_size,
        "total_pages": total_pages}


def _customer_item(b: dict, tags: list) -> dict:
    return {
        "key": b["key"], "label": b["label"], "identified": b["identified"],
        "purchase_count": b["purchase_count"],
        "purchase_amount": b["purchase_amount"],
        "avg_order_amount": (round(b["purchase_amount"] / b["purchase_count"], 2)
                             if b["purchase_count"] else None),
        "last_order_at": b["last_order_at"],
        "consultation_count": b["consultation_count"],
        "last_consultation_at": b["last_consultation_at"],
        "ticket_count": b["ticket_count"], "risk_level": b["risk_level"],
        "risk_flags": b["risk_flags"], "tags": tags,
        "segments": _segments_of(b, tags),
        "segment_labels": [SEGMENTS[s] for s in _segments_of(b, tags)],
    }


def list_customers(query="", include_demo=False, page=1, page_size=20,
                   sort="recent", risk="", segment="") -> dict:
    customers, meta = _aggregate(include_demo=include_demo)
    tags_map = _tags_map()
    identified = [b for b in customers.values() if b["identified"]]
    unlinked = customers.get(UNIDENTIFIED_KEY)
    unlinked_count = len(unlinked["tickets"]) if unlinked else 0

    items = [_customer_item(b, tags_map.get(b["key"], [])) for b in identified]
    if query:
        q = query.lower()
        items = [i for i in items if q in i["label"].lower()
                 or any(q in t.lower() for t in i["tags"])]
    segment_counts = {k: sum(1 for i in items if k in i["segments"])
                      for k in SEGMENTS}
    segment_counts["all"] = len(items)
    if risk:
        items = [i for i in items if i["risk_level"] == risk]
    if segment:
        items = [i for i in items if segment in i["segments"]]
    if sort == "amount":
        items.sort(key=lambda x: (-x["purchase_amount"], x["label"]))
    elif sort == "orders":
        items.sort(key=lambda x: (-x["purchase_count"], -x["purchase_amount"]))
    elif sort == "consults":
        items.sort(key=lambda x: (-x["consultation_count"], x["label"]))
    else:
        items.sort(key=lambda x: (x["last_order_at"] or x["last_consultation_at"] or ""),
                   reverse=True)
    page_items, paging = _paginate(items, page, page_size)
    notice = None
    if not identified:
        notice = ("暂无客户档案：尚无可识别的订单买家与工单联系人。导入订单或产生带联系人的"
                  "客服工单后，客户将按买家昵称/工单联系人自动聚合到这里。")
    elif not items:
        notice = "当前筛选下无客户，请清除筛选或调整关键词。"
    return {"items": page_items, **paging, "notice": notice,
            "segment_counts": segment_counts, "segment_rules": SEGMENT_RULES,
            "segments_meta": SEGMENTS, "unlinked_count": unlinked_count,
            "data_as_of": meta["generated_at"], **meta}


def unlinked_consultations(page=1, page_size=20, include_demo=False) -> dict:
    """未关联咨询队列：无联系人且无法经订单号关联买家的工单。"""
    customers, meta = _aggregate(include_demo=include_demo)
    b = customers.get(UNIDENTIFIED_KEY)
    tickets = sorted(b["tickets"], key=lambda t: str(t.get("created_at") or ""),
                     reverse=True) if b else []
    items = [{
        "ticket_id": t.get("id"), "category": t.get("category"),
        "status": t.get("status"), "text": t.get("text"),
        "order_id": t.get("order_id"), "created_at": t.get("created_at"),
        "is_demo": t.get("is_demo"),
        "unlinked_reason": ("工单无联系人字段，且关联订单号未匹配到订单买家"
                            if t.get("order_id") else "工单无联系人字段且未关联订单"),
    } for t in tickets]
    page_items, paging = _paginate(items, page, page_size)
    return {"items": page_items, **paging,
            "notice": ("暂无未关联咨询：所有工单均已关联到客户。" if not items else
                       "以下工单无法关联到已识别客户，未计入客户档案；补齐工单联系人或订单买家后将自动归入对应客户。"),
            "link_rule": "关联规则：优先工单联系人字段，其次经工单订单号匹配订单买家；两者皆无则进入未关联咨询队列。",
            "data_as_of": meta["generated_at"], **meta}


class CustomerNotFound(Exception):
    """客户不存在。"""


def customer_detail(key: str, include_demo=False) -> dict:
    customers, meta = _aggregate(include_demo=include_demo)
    b = customers.get(key)
    if b is None or not b["identified"]:
        raise CustomerNotFound(f"客户不存在：{key}")
    orders = sorted(b["orders"], key=lambda o: o.get("created_at") or "",
                    reverse=True)
    tickets = sorted(b["tickets"], key=lambda t: str(t.get("created_at") or ""),
                     reverse=True)
    tags = _tags_map().get(key, [])
    notes = _notes_of(key)
    refund_orders = [o for o in orders if o.get("is_refund")]
    order_times = [o["created_at"] for o in orders if o.get("created_at")]
    activity_times = [t for t in ([b["last_order_at"], b["last_consultation_at"]]
                                  + order_times
                                  + [str(t.get("created_at")) for t in tickets
                                     if t.get("created_at")]) if t]
    sources = []
    if orders:
        sources.append("订单")
    if tickets:
        sources.append("客服工单")
    profile = {
        "key": b["key"], "label": b["label"], "identified": True,
        "sources": sources,
        "source_desc": "、".join(sources) + "聚合" if sources else "—",
        "first_activity_at": min(activity_times) if activity_times else None,
        "last_activity_at": max(activity_times) if activity_times else None,
        "platforms": sorted({o.get("platform") for o in orders if o.get("platform")}),
    }
    stats = {
        "purchase_count": b["purchase_count"],
        "purchase_amount": b["purchase_amount"],
        "avg_order_amount": (round(b["purchase_amount"] / b["purchase_count"], 2)
                             if b["purchase_count"] else None),
        "last_purchase_at": b["last_order_at"],
        "first_purchase_at": min(order_times) if order_times else None,
        "refund_order_count": len(refund_orders),
        "consultation_count": b["consultation_count"],
        "ticket_count": b["ticket_count"],
        "last_consultation_at": b["last_consultation_at"],
        "basis": "购买统计口径：订单表买家昵称聚合（金额为订单实收合计）；咨询为客服工单计数，演示工单默认排除。",
    }
    timeline = []
    for o in orders:
        timeline.append({
            "type": "order", "at": o.get("created_at"),
            "title": f"订单 {o.get('id') or '—'}",
            "detail": (f"金额 ¥{o['amount']:.2f}" if o.get("amount") is not None else "金额未知")
                      + (f" · 状态 {o['status']}" if o.get("status") else "")
                      + (f" · {o['platform']}" if o.get("platform") else ""),
            "ref_id": o.get("id")})
    for t in tickets:
        timeline.append({
            "type": "ticket", "at": t.get("created_at"),
            "title": f"咨询工单 {t.get('id')}",
            "detail": (t.get("text") or "")[:120],
            "ref_id": t.get("id")})
    for n in notes:
        timeline.append({
            "type": "note", "at": n.get("created_at"),
            "title": "内部备注", "detail": n.get("text"),
            "author": n.get("author"), "ref_id": n.get("id")})
    timeline.sort(key=lambda e: str(e.get("at") or ""), reverse=True)
    segments = _segments_of(b, tags)
    return {
        "key": b["key"], "label": b["label"], "identified": True,
        "profile": profile, "stats": stats,
        "purchase_count": b["purchase_count"],
        "purchase_amount": b["purchase_amount"],
        "last_order_at": b["last_order_at"],
        "consultation_count": b["consultation_count"],
        "last_consultation_at": b["last_consultation_at"],
        "ticket_count": b["ticket_count"],
        "risk_level": b["risk_level"], "risk_flags": b["risk_flags"],
        "risk_rules": ("规则标注：投诉工单≥1 张标记投诉（≥2 高）；退款相关工单+退款订单"
                       "≥2 次标记多次退款（≥3 高），1 次标记有退款记录；咨询≥3 次且"
                       "未下单标记高频咨询未下单（≥5 高）。"),
        "segments": segments,
        "segment_labels": [SEGMENTS[s] for s in segments],
        "segment_rules": SEGMENT_RULES, "tags": tags, "notes": notes,
        "timeline": timeline, "orders": orders, "tickets": tickets,
        "data_as_of": meta["generated_at"], **meta,
    }


def _require_customer(key: str, include_demo=False) -> dict:
    customers, _meta = _aggregate(include_demo=include_demo)
    b = customers.get(key)
    if b is None or not b["identified"]:
        raise CustomerNotFound(f"客户不存在：{key}")
    return b


def add_customer_tag(key: str, tag: str) -> dict:
    tag = (tag or "").strip()
    if not tag:
        raise ValueError("标签不能为空")
    if len(tag) > 20:
        raise ValueError("标签长度不能超过 20 个字符")
    _require_customer(key)
    ensure_customer_schema()
    c = db.conn()
    c.execute("INSERT OR IGNORE INTO customer_tags(customer_key, tag, created_at)"
              " VALUES(?,?,?)", (key, tag, _now()))
    c.commit()
    c.close()
    return {"key": key, "tags": _tags_map().get(key, [])}


def remove_customer_tag(key: str, tag: str) -> dict:
    _require_customer(key)
    ensure_customer_schema()
    c = db.conn()
    c.execute("DELETE FROM customer_tags WHERE customer_key=? AND tag=?",
              (key, (tag or "").strip()))
    c.commit()
    c.close()
    return {"key": key, "tags": _tags_map().get(key, [])}


def add_customer_note(key: str, text: str, author: str = "商家") -> dict:
    text = (text or "").strip()
    if not text:
        raise ValueError("备注内容不能为空")
    _require_customer(key)
    ensure_customer_schema()
    nid = f"note-{uuid.uuid4().hex[:10]}"
    c = db.conn()
    c.execute("INSERT INTO customer_notes VALUES(?,?,?,?,?)",
              (nid, key, text, (author or "商家").strip(), _now()))
    c.commit()
    c.close()
    return {"id": nid, "key": key, "notes": _notes_of(key),
            "visibility": "内部备注，仅商家可见，不发送给买家"}


# ---------------------------------------------------------------- 导出与历史

def record_export(domain: str, filename: str, content: str,
                  rows: int, filter_desc: str = "") -> dict:
    ensure_customer_schema()
    eid = f"exp-{uuid.uuid4().hex[:10]}"
    c = db.conn()
    c.execute("INSERT INTO export_history VALUES(?,?,?,?,?,?,?)",
              (eid, domain, filename, rows, filter_desc, content, _now()))
    c.commit()
    c.close()
    return {"id": eid, "domain": domain, "filename": filename, "rows": rows,
            "filter_desc": filter_desc, "created_at": _now(),
            "download_path": f"/api/exports/{eid}/download"}


def list_exports(domain: str = "", limit: int = 50) -> dict:
    ensure_customer_schema()
    c = db.conn()
    rows = c.execute(
        "SELECT id, domain, filename, rows, filter_desc, created_at"
        " FROM export_history WHERE (?='' OR domain=?)"
        " ORDER BY created_at DESC LIMIT ?", (domain, domain, limit)).fetchall()
    c.close()
    items = [{**dict(r), "download_path": f"/api/exports/{r['id']}/download"}
             for r in rows]
    return {"items": items, "total": len(items)}


def get_export(export_id: str):
    ensure_customer_schema()
    c = db.conn()
    r = c.execute("SELECT * FROM export_history WHERE id=?",
                  (export_id,)).fetchone()
    c.close()
    return dict(r) if r else None


def export_customers_csv(query="", segment="", risk="",
                         include_demo=False) -> dict:
    data = list_customers(query=query, include_demo=include_demo, page=1,
                          page_size=100, segment=segment, risk=risk)
    total = data["total"]
    items = list(data["items"])
    page = 2
    while len(items) < total:
        more = list_customers(query=query, include_demo=include_demo, page=page,
                              page_size=100, segment=segment, risk=risk)
        if not more["items"]:
            break
        items.extend(more["items"])
        page += 1
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["客户标识", "购买次数", "购买金额(元)", "客单价(元)", "最近购买",
                "咨询次数", "最近咨询", "风险等级", "系统人群", "自定义标签"])
    for i in items:
        w.writerow([i["label"], i["purchase_count"], i["purchase_amount"],
                    i["avg_order_amount"] if i["avg_order_amount"] is not None else "",
                    i["last_order_at"] or "", i["consultation_count"],
                    i["last_consultation_at"] or "", i["risk_level"],
                    "、".join(i["segment_labels"]), "、".join(i["tags"])])
    desc = "；".join(x for x in [
        f"关键词={query}" if query else "",
        f"人群={SEGMENTS.get(segment, segment)}" if segment else "",
        f"风险={risk}" if risk else ""] if x) or "全部客户"
    rec = record_export("customers", "客户档案导出.csv", buf.getvalue(),
                        len(items), desc)
    rec["notice"] = (f"已导出 {len(items)} 位客户" if items
                     else "当前筛选下无客户，已生成仅含表头的空文件（0 行）")
    return rec
