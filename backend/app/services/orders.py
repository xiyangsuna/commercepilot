"""交易中心订单管理（domain-orders）：订单实体/多平台导入/发货登记。

订单是交易域骨干：平台+订单号唯一，状态机显式校验流转，重复导入
更新状态、金额冲突标注不覆盖。导入成功后桥接写入既有 sales_records
口径（sales.upsert_sales_from_order），经营复盘继续可用。发货登记只
写 shipments 发货记录表，库存扣减由库存履约域读取该表后执行。
"""
import csv
import hashlib
import io
import json
import uuid
from datetime import datetime, timezone

from .. import db
from . import perf_cache, sales as sales_svc

PLATFORMS = {
    "taobao": "淘宝",
    "pinduoduo": "拼多多",
    "douyin": "抖音",
    "jd": "京东",
    "manual": "手工",
}
PLATFORM_BY_LABEL = {v: k for k, v in PLATFORMS.items()}

STATUSES = {
    "pending_pay": "待付款",
    "pending_ship": "待发货",
    "shipped": "已发货",
    "completed": "已完成",
    "refunding": "退款中",
    "refunded": "已退款",
    "cancelled": "已取消",
}
STATUS_BY_LABEL = {v: k for k, v in STATUSES.items()}

# 合法流转表：终态（已完成/已退款/已取消）无出边
TRANSITIONS = {
    "pending_pay": {"pending_ship", "cancelled"},
    "pending_ship": {"shipped", "cancelled", "refunding"},
    "shipped": {"completed", "refunding"},
    "refunding": {"refunded", "shipped", "completed"},
    "completed": set(),
    "refunded": set(),
    "cancelled": set(),
}

# 平台状态文案 -> 内部状态（商家后台导出常见文案）
STATUS_TEXT_MAP = {
    "待付款": "pending_pay", "等待买家付款": "pending_pay",
    "未付款": "pending_pay", "待支付": "pending_pay",
    "待发货": "pending_ship", "等待卖家发货": "pending_ship",
    "已付款待发货": "pending_ship", "待配货": "pending_ship",
    "待出库": "pending_ship", "买家已付款": "pending_ship",
    "已付款": "pending_ship", "待揽收": "pending_ship",
    "已发货": "shipped", "卖家已发货": "shipped", "运输中": "shipped",
    "已揽收": "shipped", "派送中": "shipped", "已出库": "shipped",
    "已完成": "completed", "交易成功": "completed", "已签收": "completed",
    "交易完成": "completed", "已收货": "completed",
    "退款中": "refunding", "退款申请中": "refunding",
    "售后处理中": "refunding", "退货中": "refunding",
    "已退款": "refunded", "退款成功": "refunded",
    "已退货退款": "refunded", "退款完成": "refunded",
    "已取消": "cancelled", "交易关闭": "cancelled",
    "订单取消": "cancelled", "已关闭": "cancelled",
}

# 平台列名集：字段 -> 该平台导出表列名（按优先序）
PLATFORM_COLUMNS = {
    "taobao": {
        "order_no": ["订单编号", "订单号"],
        "product": ["宝贝标题", "商品名称", "宝贝名称"],
        "amount": ["买家应付货款", "实付金额", "买家实付", "订单金额"],
        "status": ["订单状态"],
        "buyer": ["买家会员名", "买家昵称", "买家"],
        "ordered_at": ["订单创建时间", "付款时间", "下单时间"],
        "quantity": ["购买数量", "宝贝数量", "数量"],
        "sku": ["宝贝规格", "规格", "商家编码", "SKU"],
        "province": ["收货省份", "省份", "省"],
        "city": ["收货城市", "城市", "市"],
    },
    "pinduoduo": {
        "order_no": ["订单号", "订单编号"],
        "product": ["商品", "商品名称", "商品标题"],
        "amount": ["订单金额", "实付金额", "成交金额"],
        "status": ["订单状态"],
        "buyer": ["买家", "买家昵称"],
        "ordered_at": ["成交时间", "下单时间", "订单创建时间"],
        "quantity": ["商品数量", "购买数量", "数量"],
        "sku": ["规格", "商品规格", "SKU"],
        "province": ["收货省份", "省份", "省"],
        "city": ["收货城市", "城市", "市"],
    },
    "douyin": {
        "order_no": ["订单号", "订单编号"],
        "product": ["商品名称", "商品", "商品标题"],
        "amount": ["订单金额", "实付金额", "支付金额"],
        "status": ["订单状态"],
        "buyer": ["买家昵称", "买家"],
        "ordered_at": ["下单时间", "订单创建时间", "支付时间"],
        "quantity": ["购买数量", "商品数量", "数量"],
        "sku": ["规格", "商品规格", "SKU"],
        "province": ["收货省份", "省份", "省"],
        "city": ["收货城市", "城市", "市"],
    },
}

# 平台识别签名列（命中越多越像该平台）
PLATFORM_SIGNATURES = {
    "taobao": ["订单编号", "宝贝标题", "买家应付货款", "买家会员名"],
    "pinduoduo": ["成交时间", "商品", "买家"],
    "douyin": ["买家昵称", "商品名称", "下单时间"],
}

REASON_SEEDS = [
    ("quality", "质量问题"),
    ("size", "尺码不合"),
    ("mismatch", "与描述不符"),
    ("logistics_damage", "物流破损"),
    ("changed_mind", "买家改变主意"),
    ("price", "价格原因"),
    ("other", "其他"),
]

SETTLEMENT_STATUSES = {"unsettled": "未结算", "settled": "已结算",
                       "partial": "部分结算"}
SETTLEMENT_TEXT_MAP = {
    "已结算": "settled", "结算完成": "settled", "settled": "settled",
    "未结算": "unsettled", "待结算": "unsettled", "unsettled": "unsettled",
    "部分结算": "partial", "partial": "partial",
}
# 结算列别名（各平台导出表通用追加）
SETTLEMENT_COLUMNS = {
    "settlement_amount": ["结算金额", "实际结算金额", "实际结算", "结算款"],
    "settlement_status": ["结算状态"],
}
# 金额构成列别名（各平台导出表通用追加；缺列时构成字段为空并明示）
BREAKDOWN_COLUMNS = {
    "goods_amount": ["商品金额", "货款", "商品总价", "宝贝金额"],
    "freight_amount": ["运费", "邮费", "快递费", "运费金额"],
    "discount_amount": ["优惠金额", "优惠", "折扣金额", "优惠抵扣"],
}

ADAPTERS = [
    {"platform": "taobao", "platform_label": "淘宝", "status": "needs_config",
     "access_path": "淘宝开放平台（open.taobao.com）创建应用并完成商家授权（OAuth），"
                    "开通订单接口权限后配置 AppKey/AppSecret 与商家授权 token。",
     "current_source": "商家后台导出表导入 / 手工补录"},
    {"platform": "pinduoduo", "platform_label": "拼多多", "status": "needs_config",
     "access_path": "拼多多开放平台（open.pinduoduo.com）注册应用并通过审核，"
                    "商家授权后配置 client_id/client_secret 与 access_token。",
     "current_source": "商家后台导出表导入 / 手工补录"},
    {"platform": "douyin", "platform_label": "抖音", "status": "needs_config",
     "access_path": "抖音开放平台/抖店开放平台（op.jinritemai.com）创建应用，"
                    "商家授权后配置 app_key/app_secret 与 access_token。",
     "current_source": "抖店后台导出表导入 / 手工补录"},
    {"platform": "jd", "platform_label": "京东", "status": "needs_config",
     "access_path": "京东宙斯开放平台（jos.jd.com）创建应用并完成商家授权（OAuth），"
                    "配置 app_key/app_secret 与 access_token 后开通订单接口。",
     "current_source": "商家后台导出表导入 / 手工补录"},
]


class OrderNotFound(Exception):
    pass


class OrderConflict(Exception):
    pass


class InvalidTransition(ValueError):
    pass


def _now():
    return datetime.now(timezone.utc).isoformat()


def ensure_orders_schema():
    # deep2-perf：DDL/种子每库只跑一次
    perf_cache.schema_once("orders", _create_orders_schema)


def _create_orders_schema():
    c = db.conn()
    c.executescript("""
    CREATE TABLE IF NOT EXISTS orders(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        platform TEXT, order_no TEXT, product_name TEXT, sku TEXT,
        quantity REAL, amount REAL, buyer_nick TEXT, buyer_masked INTEGER,
        buyer_key TEXT,
        ordered_at TEXT, status TEXT, province TEXT, city TEXT,
        source TEXT, import_batch_id TEXT, raw_json TEXT,
        created_at TEXT, updated_at TEXT,
        UNIQUE(platform, order_no));
    CREATE TABLE IF NOT EXISTS order_status_log(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        order_id INTEGER, from_status TEXT, to_status TEXT,
        source TEXT, note TEXT, created_at TEXT);
    CREATE TABLE IF NOT EXISTS shipments(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        order_id INTEGER, platform TEXT, order_no TEXT,
        product_name TEXT, sku TEXT, quantity REAL,
        carrier TEXT, tracking_no TEXT, shipped_at TEXT, created_at TEXT);
    CREATE TABLE IF NOT EXISTS order_import_batches(
        id TEXT PRIMARY KEY, platform TEXT, filename TEXT,
        total_rows INTEGER, created_count INTEGER, updated_count INTEGER,
        conflict_count INTEGER, failed_count INTEGER, created_at TEXT);
    CREATE TABLE IF NOT EXISTS order_notes(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        order_id INTEGER, author TEXT, text TEXT, created_at TEXT);
    CREATE TABLE IF NOT EXISTS order_exports(
        id TEXT PRIMARY KEY, filename TEXT, row_count INTEGER,
        filters_json TEXT, csv_text TEXT, created_at TEXT);
    CREATE TABLE IF NOT EXISTS order_reason_dictionary(
        code TEXT PRIMARY KEY, label TEXT, active INTEGER,
        sort INTEGER, is_seed INTEGER, created_at TEXT, updated_at TEXT);
    """)
    # 增量迁移：结算字段与退款原因打标（旧库补列）
    cols = {r[1] for r in c.execute("PRAGMA table_info(orders)").fetchall()}
    for col, typ in (("settlement_amount", "REAL"),
                     ("settlement_status", "TEXT"),
                     ("reason_code", "TEXT"),
                     ("goods_amount", "REAL"),
                     ("freight_amount", "REAL"),
                     ("discount_amount", "REAL"),
                     ("archived", "INTEGER"),
                     ("buyer_key", "TEXT")):
        if col not in cols:
            c.execute(f"ALTER TABLE orders ADD COLUMN {col} {typ}")
    # 原因字典默认种子（仅首次播种，不覆盖用户改动）
    n = c.execute("SELECT COUNT(*) FROM order_reason_dictionary").fetchone()[0]
    if n == 0:
        for i, (code, label) in enumerate(REASON_SEEDS):
            c.execute(
                "INSERT INTO order_reason_dictionary(code,label,active,sort,is_seed,created_at,updated_at)"
                " VALUES(?,?,1,?,1,?,?)", (code, label, i, _now(), _now()))
    # deep2-perf：窗口/状态聚合索引（活动复盘、异常扫描、列表排序）
    c.execute("CREATE INDEX IF NOT EXISTS idx_orders_ordered_at ON orders(ordered_at)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_orders_status ON orders(status)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_orders_platform_ordered"
              " ON orders(platform, ordered_at)")
    c.commit()
    c.close()
    perf_cache.invalidate_table_set()


def normalize_platform(value) -> str:
    v = str(value or "").strip()
    if v in PLATFORMS:
        return v
    if v in PLATFORM_BY_LABEL:
        return PLATFORM_BY_LABEL[v]
    raise ValueError(f"平台不支持: {value!r}（支持 淘宝/拼多多/抖音/京东/手工）")


def normalize_status(value) -> str:
    v = str(value or "").strip()
    if v in STATUSES:
        return v
    if v in STATUS_BY_LABEL:
        return STATUS_BY_LABEL[v]
    if v in STATUS_TEXT_MAP:
        return STATUS_TEXT_MAP[v]
    raise ValueError(f"订单状态不支持: {value!r}")


def _mask_buyer_nick(nick: str) -> str:
    nick = str(nick or "").strip()
    if len(nick) <= 1:
        return nick
    return nick[0] + "***"


def _buyer_key(nick: str) -> str:
    """买家稳定标识（原始昵称哈希）：脱敏展示会撞名（buyer_zhang/buyer_li 同为 b***），
    客户聚合须以此键区分，展示仍用脱敏昵称。"""
    nick = str(nick or "").strip()
    if not nick:
        return ""
    return "bk-" + hashlib.sha256(nick.encode("utf-8")).hexdigest()[:16]


def allowed_targets(status: str) -> list:
    return sorted(TRANSITIONS.get(status, set()))


def _check_transition(from_status: str, to_status: str):
    if from_status == to_status:
        return
    if to_status not in TRANSITIONS.get(from_status, set()):
        allowed = "、".join(STATUSES[s] for s in allowed_targets(from_status)) or "无（终态）"
        raise InvalidTransition(
            f"非法状态流转：{STATUSES.get(from_status, from_status)}→"
            f"{STATUSES.get(to_status, to_status)}，当前状态允许流转到：{allowed}")


SHIP_DEADLINE_HOURS = 48

PAYMENT_AXIS = {
    "pending_pay": ("unpaid", "待付款"),
    "pending_ship": ("paid", "已付款"),
    "shipped": ("paid", "已付款"),
    "completed": ("paid", "已付款"),
    "refunding": ("refunding", "退款中"),
    "refunded": ("refunded", "已退款"),
    "cancelled": ("closed", "已关闭"),
}
FULFILLMENT_AXIS = {
    "pending_pay": ("not_started", "未开始"),
    "pending_ship": ("pending", "待发货"),
    "shipped": ("shipped", "已发货"),
    "completed": ("delivered", "已签收"),
    "refunding": ("after_sales", "售后中"),
    "refunded": ("after_sales", "已退款"),
    "cancelled": ("cancelled", "已取消"),
}
SOURCE_ACTORS = {"manual": "商家手工", "import": "导入", "ship": "商家发货",
                 "tag_reason": "商家打标", "batch_ship": "商家批量发货"}


def _ship_timing(d: dict) -> dict:
    """发货时限：下单后 48 小时（仅待发货有倒计时）。"""
    out = {"ship_deadline_hours": SHIP_DEADLINE_HOURS,
           "ship_due_at": None, "ship_hours_left": None, "ship_overdue": False}
    if d.get("status") != "pending_ship":
        return out
    ts = _parse_ordered_at(d.get("ordered_at") or "")
    if ts is None:
        return out
    from datetime import timedelta
    due = ts + timedelta(hours=SHIP_DEADLINE_HOURS)
    left = (due - datetime.now(timezone.utc)).total_seconds() / 3600
    out["ship_due_at"] = due.isoformat()
    out["ship_hours_left"] = round(left, 1)
    out["ship_overdue"] = left < 0
    return out


def _public(row: dict) -> dict:
    d = dict(row)
    d["platform_label"] = PLATFORMS.get(d["platform"], d["platform"])
    d["status_label"] = STATUSES.get(d["status"], d["status"])
    d["allowed_transitions"] = allowed_targets(d["status"])
    d["buyer_masked"] = bool(d.get("buyer_masked"))
    d["settlement_status"] = d.get("settlement_status") or "unsettled"
    d["settlement_status_label"] = SETTLEMENT_STATUSES.get(
        d["settlement_status"], d["settlement_status"])
    d["reason_code"] = d.get("reason_code") or ""
    pay = PAYMENT_AXIS.get(d["status"], ("paid", "已付款"))
    ful = FULFILLMENT_AXIS.get(d["status"], ("pending", "待发货"))
    d["payment_status"], d["payment_status_label"] = pay
    d["fulfillment_status"], d["fulfillment_status_label"] = ful
    d["archived"] = bool(d.get("archived"))
    for _f in ("goods_amount", "freight_amount", "discount_amount"):
        d[_f] = d.get(_f)
    d.update(_ship_timing(d))
    return d


def _get_row(c, order_id):
    return c.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()


def _log_status(c, order_id, from_status, to_status, source, note=""):
    c.execute(
        "INSERT INTO order_status_log(order_id,from_status,to_status,source,note,created_at)"
        " VALUES(?,?,?,?,?,?)",
        (order_id, from_status, to_status, source, note, _now()))


def _bridge_sales(order: dict):
    """订单 -> sales_records 桥接：已退款计退款金额=订单金额。"""
    sale_date = sales_svc._parse_date(order["ordered_at"]) \
        if order.get("ordered_at") else datetime.now(timezone.utc).date().isoformat()
    refund = order["amount"] if order["status"] == "refunded" else 0.0
    return sales_svc.upsert_sales_from_order(
        platform=order["platform"], order_no=order["order_no"],
        sale_date=sale_date, product=order["product_name"],
        quantity=order["quantity"], amount=order["amount"],
        refund_amount=refund)


def create_order(payload: dict) -> dict:
    """手工补录订单。payload: order_no/platform/product_name/quantity/amount 必填。"""
    ensure_orders_schema()
    order_no = str(payload.get("order_no") or "").strip()
    product = str(payload.get("product_name") or payload.get("product") or "").strip()
    if not order_no:
        raise ValueError("订单号不能为空")
    if not product:
        raise ValueError("商品名不能为空")
    platform = normalize_platform(payload.get("platform") or "manual")
    quantity = payload.get("quantity")
    amount = payload.get("amount")
    if quantity is None or float(quantity) <= 0:
        raise ValueError("数量必须大于 0")
    if amount is None or float(amount) < 0:
        raise ValueError("金额不能为负")
    status = normalize_status(payload.get("status") or "pending_ship")
    ordered_at = str(payload.get("ordered_at") or "").strip() or _now()
    mask = payload.get("mask_buyer", True)
    buyer = str(payload.get("buyer_nick") or "").strip()
    buyer_key = _buyer_key(buyer)
    if mask and buyer:
        buyer = _mask_buyer_nick(buyer)
    c = db.conn()
    try:
        exist = c.execute(
            "SELECT id FROM orders WHERE platform=? AND order_no=?",
            (platform, order_no)).fetchone()
        if exist:
            raise OrderConflict(f"{PLATFORMS[platform]}订单 {order_no} 已存在")
        breakdown = {}
        for _f in ("goods_amount", "freight_amount", "discount_amount"):
            _v = payload.get(_f)
            if _v is not None and float(_v) < 0:
                raise ValueError("金额构成不能为负")
            breakdown[_f] = float(_v) if _v is not None else None
        settle_amt = payload.get("settlement_amount")
        settle_status = SETTLEMENT_TEXT_MAP.get(
            str(payload.get("settlement_status") or "").strip(), "unsettled")
        cur = c.execute(
            "INSERT INTO orders(platform,order_no,product_name,sku,quantity,amount,"
            "buyer_nick,buyer_masked,ordered_at,status,province,city,source,"
            "import_batch_id,raw_json,created_at,updated_at,settlement_amount,"
            "settlement_status,reason_code,goods_amount,freight_amount,"
            "discount_amount,archived,buyer_key)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (platform, order_no, product, str(payload.get("sku") or "").strip(),
             float(quantity), float(amount), buyer, 1 if (mask and buyer) else 0,
             ordered_at, status, str(payload.get("province") or "").strip(),
             str(payload.get("city") or "").strip(), "manual", "",
             json.dumps(payload, ensure_ascii=False, default=str), _now(), _now(),
             float(settle_amt) if settle_amt is not None else None,
             settle_status, "", breakdown["goods_amount"],
             breakdown["freight_amount"], breakdown["discount_amount"], 0, buyer_key))
        oid = cur.lastrowid
        _log_status(c, oid, "", status, "manual", "手工补录")
        c.commit()
        order = _public(dict(_get_row(c, oid)))
    finally:
        c.close()
    order["sales_bridge"] = _bridge_sales(order)
    return order


def change_status(order_id: int, to_status, source: str = "manual", note: str = "") -> dict:
    ensure_orders_schema()
    target = normalize_status(to_status)
    c = db.conn()
    try:
        row = _get_row(c, order_id)
        if not row:
            raise OrderNotFound(f"订单不存在: {order_id}")
        cur = dict(row)
        _check_transition(cur["status"], target)
        if cur["status"] != target:
            c.execute("UPDATE orders SET status=?, updated_at=? WHERE id=?",
                      (target, _now(), order_id))
            _log_status(c, order_id, cur["status"], target, source, note)
            c.commit()
        order = _public(dict(_get_row(c, order_id)))
    finally:
        c.close()
    order["sales_bridge"] = _bridge_sales(order)
    return order


def ship_order(order_id: int, carrier: str, tracking_no: str,
               shipped_at: str = "", allow_missing_tracking: bool = False,
               log_source: str = "ship") -> dict:
    """发货登记：仅待发货可登记，写 shipments 供库存履约域读取。

    allow_missing_tracking 供批量发货使用：单号缺失时记录为空并明示
    「单号待补」，不编造单号。
    """
    ensure_orders_schema()
    carrier = str(carrier or "").strip()
    tracking_no = str(tracking_no or "").strip()
    if not carrier:
        raise ValueError("物流公司不能为空")
    if not tracking_no and not allow_missing_tracking:
        raise ValueError("物流单号不能为空")
    shipped_at = str(shipped_at or "").strip() or _now()
    c = db.conn()
    try:
        row = _get_row(c, order_id)
        if not row:
            raise OrderNotFound(f"订单不存在: {order_id}")
        cur = dict(row)
        if cur["status"] != "pending_ship":
            raise OrderConflict(
                f"订单当前状态为{STATUSES[cur['status']]}，仅待发货订单可登记发货")
        cur2 = c.execute(
            "INSERT INTO shipments(order_id,platform,order_no,product_name,sku,"
            "quantity,carrier,tracking_no,shipped_at,created_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,?)",
            (order_id, cur["platform"], cur["order_no"], cur["product_name"],
             cur["sku"], cur["quantity"], carrier, tracking_no, shipped_at, _now()))
        shipment_id = cur2.lastrowid
        c.execute("UPDATE orders SET status='shipped', updated_at=? WHERE id=?",
                  (_now(), order_id))
        _log_status(c, order_id, "pending_ship", "shipped", log_source,
                    f"{carrier} {tracking_no or '单号待补'}")
        c.commit()
        order = _public(dict(_get_row(c, order_id)))
    finally:
        c.close()
    order["shipment"] = {"id": shipment_id, "carrier": carrier,
                         "tracking_no": tracking_no, "shipped_at": shipped_at,
                         "tracking_pending": not tracking_no}
    order["sales_bridge"] = _bridge_sales(order)
    return order


ORDER_VIEWS = [
    ("all", "全部"), ("pending_pay", "待付款"), ("pending_ship", "待发货"),
    ("shipped", "已发货"), ("refunding", "退款中"),
    ("pending_review", "待评价"), ("anomaly", "异常"), ("archived", "已归档"),
]
ORDER_SORTS = ("ordered_desc", "ordered_asc", "amount_desc", "amount_asc")


def _anomaly_order_ids(rows=None) -> set:
    """异常订单 ID 集合（deep2-perf：轻量扫描，不构建异常详情文案）。

    判定口径与 anomaly_scan 完全一致：超时未发货 / 地址异常 / 退款激增。"""
    try:
        ensure_orders_schema()
        now = datetime.now(timezone.utc)
        if rows is None:
            rows = [dict(r) for r in perf_cache.thread_conn().execute(
                "SELECT * FROM orders").fetchall()]
        from datetime import timedelta
        recent_from = now - timedelta(days=7)
        prior_from = now - timedelta(days=14)
        ids = set()
        r_n = r_ref_n = p_n = p_ref_n = 0
        r_ref_ids = []
        for o in rows:
            ts = _parse_ordered_at(o["ordered_at"])
            if o["status"] == "pending_ship" and ts:
                if (now - ts).total_seconds() / 3600 > 48:
                    ids.add(o["id"])
            if o["status"] not in ("cancelled", "refunded"):
                prov = (o.get("province") or "").strip()
                city = (o.get("city") or "").strip()
                if not prov or not city or any(
                        m in prov or m in city for m in ADDRESS_ANOMALY_MARKS):
                    ids.add(o["id"])
            if ts:
                is_ref = o["status"] in ("refunding", "refunded")
                if recent_from <= ts < now + timedelta(seconds=1):
                    r_n += 1
                    if is_ref:
                        r_ref_n += 1
                        r_ref_ids.append(o["id"])
                elif prior_from <= ts < recent_from:
                    p_n += 1
                    if is_ref:
                        p_ref_n += 1
        r_rate = round(r_ref_n / r_n, 4) if r_n else 0.0
        p_rate = round(p_ref_n / p_n, 4) if p_n else 0.0
        spike = False
        if r_n >= 3 and r_ref_n:
            if p_n and p_rate > 0:
                spike = r_rate >= p_rate * 1.5 and (r_rate - p_rate) >= 0.05
            elif not p_n or p_rate == 0:
                spike = r_ref_n >= 2 and r_rate >= 0.2
        if spike:
            ids.update(r_ref_ids)
        return ids
    except Exception:
        return set()


def _view_match(order: dict, view: str, anomaly_ids: set) -> bool:
    if view in ("", "all"):
        return not order["archived"]
    if view == "archived":
        return order["archived"]
    if order["archived"]:
        return False
    if view == "pending_review":
        return order["status"] == "completed"
    if view == "anomaly":
        return order["id"] in anomaly_ids
    return order["status"] == view


def _view_counts(items: list, anomaly_ids: set) -> list:
    return [{"key": k, "label": label,
             "count": sum(1 for o in items if _view_match(o, k, anomaly_ids))}
            for k, label in ORDER_VIEWS]


def list_orders(platform: str = "", status: str = "", date_from: str = "",
                date_to: str = "", keyword: str = "",
                limit: int = 200, offset: int = 0,
                q: str = "", view: str = "", page=None, page_size=None,
                sort: str = "ordered_desc", _light: bool = False) -> dict:
    # _light=True（内部聚合用，如售后）：跳过异常扫描/视图计数/汇总，只返回 items
    ensure_orders_schema()
    plat = normalize_platform(platform) if platform else ""
    stat = normalize_status(status) if status else ""
    kw_text = (q or keyword or "").strip().lower()
    # deep2-perf：单次全量扫描（原筛选查询+全量查询+异常扫描三遍扫表、
    # _public 每行算两遍）；视图计数与筛选共用同一份公开视图。
    raw_rows = [dict(r) for r in perf_cache.thread_conn().execute(
        "SELECT * FROM orders ORDER BY ordered_at DESC, id DESC").fetchall()]
    all_items = [_public(r) for r in raw_rows]

    def _matches(o):
        if plat and o["platform"] != plat:
            return False
        if stat and o["status"] != stat:
            return False
        day = str(o.get("ordered_at") or "")[:10]
        if date_from and day < date_from:
            return False
        if date_to and day > date_to:
            return False
        if kw_text and not any(
                kw_text in str(o.get(f) or "").lower()
                for f in ("order_no", "product_name", "buyer_nick")):
            return False
        return True

    items_all = [o for o in all_items if _matches(o)]
    if _light:
        if not stat:
            items_all = [o for o in items_all if not o["archived"]]
        page_items = items_all[offset:offset + limit] if limit else items_all[offset:]
        return {"items": page_items, "total": len(items_all)}
    anomaly_ids = _anomaly_order_ids(raw_rows)
    views = _view_counts(all_items, anomaly_ids)
    if view:
        items_all = [o for o in items_all if _view_match(o, view, anomaly_ids)]
    elif not stat:
        items_all = [o for o in items_all if not o["archived"]]
    if sort == "ordered_asc":
        items_all.sort(key=lambda o: (o["ordered_at"] or "", o["id"]))
    elif sort == "amount_desc":
        items_all.sort(key=lambda o: (-(o["amount"] or 0), -o["id"]))
    elif sort == "amount_asc":
        items_all.sort(key=lambda o: ((o["amount"] or 0), o["id"]))
    # deep2-perf：汇总单遍聚合（原 by_* 循环 + 4 次 sum 全量遍历）
    by_status = {s: 0 for s in STATUSES}
    by_platform = {}
    total_amount = goods_amount = settlement_amount = 0.0
    # 已付口径：销售额只计已付款订单（排除待付款/已取消），供经营指标使用
    paid_amount = 0.0
    paid_count = 0
    goods_coverage = 0
    for it in items_all:
        by_status[it["status"]] = by_status.get(it["status"], 0) + 1
        amt = it["amount"] or 0
        total_amount += amt
        is_paid = it["status"] not in ("pending_pay", "cancelled")
        if is_paid:
            paid_amount += amt
            paid_count += 1
        if it.get("goods_amount") is not None:
            goods_coverage += 1
            goods_amount += it["goods_amount"] or 0
        settlement_amount += it.get("settlement_amount") or 0
        ch = by_platform.setdefault(it["platform"], {
            "platform": it["platform"], "platform_label": it["platform_label"],
            "order_count": 0, "total_amount": 0.0, "settlement_amount": 0.0,
            "paid_count": 0, "paid_amount": 0.0})
        ch["order_count"] += 1
        ch["total_amount"] += amt
        ch["settlement_amount"] += it.get("settlement_amount") or 0
        if is_paid:
            ch["paid_count"] += 1
            ch["paid_amount"] += amt
    for ch in by_platform.values():
        ch["total_amount"] = round(ch["total_amount"], 2)
        ch["settlement_amount"] = round(ch["settlement_amount"], 2)
        ch["paid_amount"] = round(ch["paid_amount"], 2)
    summary = {
        "order_count": len(items_all),
        "total_amount": round(total_amount, 2),
        "paid_count": paid_count,
        "paid_amount": round(paid_amount, 2),
        "goods_amount": round(goods_amount, 2),
        "goods_amount_coverage": goods_coverage,
        "settlement_amount": round(settlement_amount, 2),
        "by_status": by_status,
        "by_status_label": {STATUSES[k]: v for k, v in by_status.items()},
        "by_platform": sorted(by_platform.values(),
                               key=lambda x: -x["total_amount"]),
        "basis": "筛选口径（当前视图/筛选后全集）；来源：平台导出表导入/手工补录",
    }
    total = len(items_all)
    if page is not None:
        ps = max(1, int(page_size or 20))
        pg = max(1, int(page))
        page_items = items_all[(pg - 1) * ps:(pg - 1) * ps + ps]
        return {"items": page_items, "total": total, "summary": summary,
                "views": views, "page": pg, "page_size": ps,
                "total_pages": max(1, -(-total // ps))}
    page_items = items_all[offset:offset + limit] if limit else items_all[offset:]
    return {"items": page_items, "total": total, "summary": summary,
            "views": views, "page": 1, "page_size": len(page_items) or total,
            "total_pages": 1}


def _related_tickets(order: dict) -> list:
    """按订单号关联客服工单（工单 order_id 存订单号），防御式读取。"""
    try:
        tickets = db.list_tickets()
    except Exception:
        return []
    out = []
    for tk in tickets:
        if str(tk.get("order_id") or "") == str(order["order_no"]):
            out.append({
                "id": tk.get("id"), "category": tk.get("category"),
                "status": tk.get("status"), "created_at": tk.get("created_at"),
                "source": tk.get("source"),
                "text_excerpt": (tk.get("text") or "")[:120],
            })
    return out


def _operation_log(order: dict, logs: list, ships: list, tickets: list,
                   notes: list) -> list:
    events = []
    has_paid_transition = False
    for r in logs:
        frm, to = r["from_status"], r["to_status"]
        src = r["source"] or ""
        if frm == "pending_pay" and to == "pending_ship":
            has_paid_transition = True
        if src == "tag_reason":
            events.append({"type": "tag_reason", "label": "退款原因打标",
                           "actor": SOURCE_ACTORS.get(src, src),
                           "note": r["note"] or "", "created_at": r["created_at"],
                           "internal": False})
        elif not frm:
            events.append({"type": "created", "label": "订单创建",
                           "actor": SOURCE_ACTORS.get(src, src or "系统"),
                           "note": r["note"] or "", "created_at": r["created_at"],
                           "internal": False})
        elif src in ("ship", "batch_ship"):
            events.append({"type": "shipped", "label": "已发货",
                           "actor": SOURCE_ACTORS.get(src, "商家发货"),
                           "note": r["note"] or "", "created_at": r["created_at"],
                           "internal": False})
        else:
            events.append({"type": "status_change",
                           "label": f"状态变更：{STATUSES.get(frm, frm or '新建')} → {STATUSES.get(to, to)}",
                           "actor": SOURCE_ACTORS.get(src, src or "系统"),
                           "note": r["note"] or "", "created_at": r["created_at"],
                           "internal": False})
    if order["payment_status"] == "paid" and not has_paid_transition:
        _paid_at = logs[0]["created_at"] if logs else order["ordered_at"]
        events.append({"type": "paid", "label": "已付款",
                       "actor": "买家", "created_at": _paid_at,
                       "note": "导入口径：平台待发货及后续状态即已付款，付款时间以订单时间为准",
                       "internal": False})
    for tk in tickets:
        events.append({"type": "ticket_created", "label": f"售后工单创建（{tk['id']}）",
                       "actor": "客服系统", "note": tk.get("text_excerpt") or "",
                       "created_at": tk.get("created_at") or "", "internal": False})
    for n in notes:
        events.append({"type": "note", "label": "内部备注",
                       "actor": n["author"] or "商家", "note": n["text"],
                       "created_at": n["created_at"], "internal": True})
    _order = {"created": 0, "paid": 1, "shipped": 2, "status_change": 3,
              "tag_reason": 4, "ticket_created": 5, "note": 6}
    events.sort(key=lambda e: (e["created_at"] or "", _order.get(e["type"], 9)))
    return events


def get_order(order_id: int) -> dict:
    ensure_orders_schema()
    c = db.conn()
    row = _get_row(c, order_id)
    if not row:
        c.close()
        raise OrderNotFound(f"订单不存在: {order_id}")
    order = _public(dict(row))
    logs = c.execute(
        "SELECT * FROM order_status_log WHERE order_id=? ORDER BY id",
        (order_id,)).fetchall()
    ships = c.execute(
        "SELECT * FROM shipments WHERE order_id=? ORDER BY id",
        (order_id,)).fetchall()
    notes = c.execute(
        "SELECT * FROM order_notes WHERE order_id=? ORDER BY id",
        (order_id,)).fetchall()
    c.close()
    order["status_log"] = [
        {**dict(r),
         "from_status_label": STATUSES.get(r["from_status"], r["from_status"] or "新建"),
         "to_status_label": STATUSES.get(r["to_status"], r["to_status"])}
        for r in logs]
    order["shipments"] = [dict(r) for r in ships]
    labels = {i["code"]: i["label"]
              for i in list_reason_dictionary(include_inactive=True)["items"]}
    order["reason_label"] = labels.get(order.get("reason_code") or "", "")

    goods = order.get("goods_amount")
    qty = order.get("quantity") or 0
    order["items"] = [{
        "product_name": order["product_name"], "sku": order["sku"],
        "quantity": qty,
        "unit_price": round(goods / qty, 2) if (goods is not None and qty) else None,
        "line_amount": goods if goods is not None else order["amount"],
        "amount_basis": "商品金额（导入/补录拆分）" if goods is not None
                        else "订单未拆分商品金额，行金额按实付展示、单价不可算",
    }]
    missing = []
    if goods is None:
        missing.append("商品金额")
    if order.get("freight_amount") is None:
        missing.append("运费")
    if order.get("discount_amount") is None:
        missing.append("优惠")
    order["amount_breakdown"] = {
        "goods_amount": goods,
        "freight_amount": order.get("freight_amount"),
        "discount_amount": order.get("discount_amount"),
        "paid_amount": order["amount"],
        "settlement_amount": order.get("settlement_amount"),
        "missing": missing,
        "basis": "实付为订单金额；商品金额/运费/优惠来自导入拆分或手工补录，缺项不推算",
    }
    order["logistics"] = {
        "shipments": order["shipments"],
        "latest": order["shipments"][-1] if order["shipments"] else None,
        "note": "发货记录来自商家发货登记" if order["shipments"] else "暂无发货记录",
    }
    tickets = _related_tickets(order)
    order["after_sales"] = {
        "tickets": tickets,
        "refund_reason_code": order.get("reason_code") or "",
        "refund_reason_label": order["reason_label"],
        "note": "按订单号关联客服工单" if tickets else "暂无关联售后工单",
    }
    order["notes"] = [dict(r) for r in notes]
    order["operation_log"] = _operation_log(
        order, [dict(r) for r in logs], order["shipments"], tickets,
        order["notes"])
    risks = []
    if order.get("ship_overdue"):
        risks.append({"type": "overdue_ship", "label": "发货超时",
                      "detail": f"下单已超过 {SHIP_DEADLINE_HOURS} 小时未发货"})
    prov, city = (order.get("province") or "").strip(), (order.get("city") or "").strip()
    if order["status"] not in ("cancelled", "refunded") and (not prov or not city):
        risks.append({"type": "address_anomaly", "label": "地址不完整",
                      "detail": "收货省市缺失，发货前请核对"})
    if order["status"] == "refunding":
        risks.append({"type": "refunding", "label": "退款处理中",
                      "detail": "订单处于退款中，请跟进售后处理"})
    order["risks"] = risks
    tags = []
    if order["reason_label"]:
        tags.append(order["reason_label"])
    if order["archived"]:
        tags.append("已归档")
    if order.get("ship_overdue"):
        tags.append("发货超时")
    order["tags"] = tags
    return order


def add_order_note(order_id: int, text: str, author: str = "商家") -> dict:
    """内部备注：仅商家可见，写入时间线。"""
    ensure_orders_schema()
    text = str(text or "").strip()
    if not text:
        raise ValueError("备注内容不能为空")
    if len(text) > 500:
        raise ValueError("备注内容不能超过 500 字")
    c = db.conn()
    try:
        if not _get_row(c, order_id):
            raise OrderNotFound(f"订单不存在: {order_id}")
        cur = c.execute(
            "INSERT INTO order_notes(order_id,author,text,created_at) VALUES(?,?,?,?)",
            (order_id, str(author or "商家").strip() or "商家", text, _now()))
        c.commit()
        row = c.execute("SELECT * FROM order_notes WHERE id=?",
                        (cur.lastrowid,)).fetchone()
        return dict(row)
    finally:
        c.close()


def batch_ship_orders(order_ids, carrier: str = "", tracking_no: str = "",
                      tracking_map=None, shipped_at: str = "") -> dict:
    """批量发货：逐单校验、部分失败不回滚，返回逐单明细。"""
    ensure_orders_schema()
    ids = []
    seen = set()
    duplicates = []
    for raw in order_ids or []:
        try:
            oid = int(raw)
        except (TypeError, ValueError):
            continue
        if oid in seen:
            duplicates.append(oid)
            continue
        seen.add(oid)
        ids.append(oid)
    if not ids:
        raise ValueError("请选择要发货的订单")
    tracking_map = tracking_map or {}
    results = []
    for oid in ids:
        per_tracking = str(tracking_map.get(str(oid), tracking_map.get(oid, "")) or "").strip() or str(tracking_no or "").strip()
        try:
            order = ship_order(oid, carrier, per_tracking, shipped_at,
                               allow_missing_tracking=True,
                               log_source="batch_ship")
            results.append({
                "order_id": oid, "ok": True, "order_no": order["order_no"],
                "status": order["status"], "shipment": order["shipment"],
                "note": "单号待补" if order["shipment"]["tracking_pending"] else "",
            })
        except OrderNotFound:
            results.append({"order_id": oid, "ok": False, "order_no": "",
                            "error": "订单不存在"})
        except (OrderConflict, ValueError) as e:
            results.append({"order_id": oid, "ok": False, "order_no": "",
                            "error": str(e)})
    ok_count = sum(1 for r in results if r["ok"])
    return {"total": len(results), "success_count": ok_count,
            "failed_count": len(results) - ok_count, "results": results,
            "duplicates": duplicates,
            "basis": "逐单校验：仅待发货可发；单号缺失记录为单号待补，不编造"}


def batch_archive_orders(order_ids, archived: bool = True) -> dict:
    ensure_orders_schema()
    ids = []
    for raw in order_ids or []:
        try:
            ids.append(int(raw))
        except (TypeError, ValueError):
            continue
    if not ids:
        raise ValueError("请选择要归档的订单")
    results = []
    c = db.conn()
    try:
        for oid in ids:
            row = _get_row(c, oid)
            if not row:
                results.append({"order_id": oid, "ok": False, "error": "订单不存在"})
                continue
            c.execute("UPDATE orders SET archived=?, updated_at=? WHERE id=?",
                      (1 if archived else 0, _now(), oid))
            results.append({"order_id": oid, "ok": True,
                            "order_no": dict(row)["order_no"]})
        c.commit()
    finally:
        c.close()
    ok_count = sum(1 for r in results if r["ok"])
    return {"total": len(results), "success_count": ok_count,
            "failed_count": len(results) - ok_count, "results": results,
            "archived": bool(archived)}


EXPORT_COLUMNS = ["订单号", "渠道", "商品", "SKU", "数量", "商品金额", "运费",
                  "优惠", "实付金额", "结算金额", "付款状态", "履约状态",
                  "订单状态", "买家", "下单时间", "收货省份", "收货城市", "来源"]


def export_orders(platform: str = "", status: str = "", q: str = "",
                  view: str = "", date_from: str = "", date_to: str = "") -> dict:
    """同步生成订单 CSV 并落导出历史（口径明示：同步生成）。"""
    data = list_orders(platform=platform, status=status, q=q, view=view,
                       date_from=date_from, date_to=date_to,
                       limit=100000, offset=0)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(EXPORT_COLUMNS)
    for o in data["items"]:
        writer.writerow([
            o["order_no"], o["platform_label"], o["product_name"], o["sku"],
            o["quantity"],
            "" if o.get("goods_amount") is None else o["goods_amount"],
            "" if o.get("freight_amount") is None else o["freight_amount"],
            "" if o.get("discount_amount") is None else o["discount_amount"],
            o["amount"],
            "" if o.get("settlement_amount") is None else o["settlement_amount"],
            o["payment_status_label"], o["fulfillment_status_label"],
            o["status_label"], o["buyer_nick"], o["ordered_at"],
            o["province"], o["city"],
            "导入" if o["source"] == "import" else "手工补录"])
    csv_text = buf.getvalue()
    export_id = f"exp-{uuid.uuid4().hex[:10]}"
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    filename = f"orders-{stamp}.csv"
    filters = {"platform": platform, "status": status, "q": q, "view": view,
               "date_from": date_from, "date_to": date_to}
    c = db.conn()
    try:
        c.execute(
            "INSERT INTO order_exports(id,filename,row_count,filters_json,csv_text,created_at)"
            " VALUES(?,?,?,?,?,?)",
            (export_id, filename, len(data["items"]),
             json.dumps(filters, ensure_ascii=False), csv_text, _now()))
        c.commit()
    finally:
        c.close()
    return {"id": export_id, "filename": filename,
            "row_count": len(data["items"]), "filters": filters,
            "created_at": _now(),
            "basis": "同步生成 CSV（当前筛选口径），生成后可下载；历史保留在本机"}


def list_order_exports(limit: int = 50) -> dict:
    ensure_orders_schema()
    c = db.conn()
    rows = c.execute(
        "SELECT id,filename,row_count,filters_json,created_at FROM order_exports"
        " ORDER BY created_at DESC, id DESC LIMIT ?", (limit,)).fetchall()
    c.close()
    items = []
    for r in rows:
        d = dict(r)
        d["filters"] = json.loads(d.pop("filters_json") or "{}")
        items.append(d)
    return {"items": items, "total": len(items)}


def get_order_export(export_id: str) -> dict:
    ensure_orders_schema()
    c = db.conn()
    row = c.execute("SELECT * FROM order_exports WHERE id=?",
                    (export_id,)).fetchone()
    c.close()
    if not row:
        raise OrderNotFound("导出记录不存在")
    return dict(row)


def list_shipments(limit: int = 200) -> list:
    """发货记录（供库存履约域读取）。"""
    ensure_orders_schema()
    c = db.conn()
    rows = c.execute("SELECT * FROM shipments ORDER BY id DESC LIMIT ?",
                     (limit,)).fetchall()
    c.close()
    return [dict(r) for r in rows]


def detect_platform(headers: list) -> str:
    header_set = {str(h).strip() for h in headers if h is not None}
    best, best_score = "", 0
    for plat, sig in PLATFORM_SIGNATURES.items():
        score = sum(1 for col in sig if col in header_set)
        if score > best_score:
            best, best_score = plat, score
    return best


def _resolve_columns(headers: list, platform: str) -> dict:
    header_map = {str(h).strip(): h for h in headers if h is not None}
    resolved = {}
    fields = {**PLATFORM_COLUMNS[platform], **SETTLEMENT_COLUMNS,
              **BREAKDOWN_COLUMNS}
    for field, aliases in fields.items():
        for alias in aliases:
            if alias in header_map:
                resolved[field] = header_map[alias]
                break
    return resolved


def import_orders_csv(data, platform: str = "", filename: str = "",
                      mask_buyer: bool = True) -> dict:
    """导入平台导出表。自动识别平台列名集（platform 显式传入时以其为准）。

    报告：{batch_id, platform, platform_label, fields_mapped, total_rows,
    created, updated, unchanged, conflicts[], failed[], sales_bridge{...}}。
    """
    ensure_orders_schema()
    text = sales_svc._decode(data)
    reader = csv.DictReader(io.StringIO(text))
    headers = reader.fieldnames or []
    plat = normalize_platform(platform) if platform else detect_platform(headers)
    if not plat or plat not in PLATFORM_COLUMNS:
        return {"batch_id": "", "platform": "", "platform_label": "",
                "fields_mapped": {}, "total_rows": 0, "created": 0,
                "updated": 0, "unchanged": 0, "conflicts": [],
                "failed": [{"line": 0, "reason":
                            f"无法识别导出表平台（表头: {headers}），请确认是淘宝/拼多多/抖音导出表或显式指定平台"}],
                "sales_bridge": {"inserted": 0, "updated": 0}}
    resolved = _resolve_columns(headers, plat)
    report = {"batch_id": uuid.uuid4().hex[:12], "platform": plat,
              "platform_label": PLATFORMS[plat], "fields_mapped": resolved,
              "total_rows": 0, "created": 0, "updated": 0, "unchanged": 0,
              "conflicts": [], "failed": [],
              "sales_bridge": {"inserted": 0, "updated": 0}}
    missing = [f for f in ("order_no", "product", "amount") if f not in resolved]
    if missing:
        report["failed"].append(
            {"line": 0, "reason": f"缺少必填列映射: {','.join(missing)}（表头: {headers}）"})
        return report

    bridged = []
    c = db.conn()
    try:
        for lineno, row in enumerate(reader, start=2):
            if row is None or all(
                    (v is None or str(v).strip() == "") for v in row.values()):
                continue
            report["total_rows"] += 1
            try:
                order_no = str(row.get(resolved["order_no"]) or "").strip()
                product = str(row.get(resolved["product"]) or "").strip()
                if not order_no:
                    raise ValueError("订单号为空")
                if not product:
                    raise ValueError("商品名为空")
                amount = sales_svc._clean_number(row.get(resolved["amount"]), "金额")
                if amount is None:
                    raise ValueError("金额为空")
                quantity = 1.0
                if "quantity" in resolved:
                    q = sales_svc._clean_number(row.get(resolved["quantity"]), "数量")
                    if q is None:
                        raise ValueError("数量为空")
                    quantity = q
                ordered_at = str(row.get(resolved["ordered_at"]) or "").strip() \
                    if "ordered_at" in resolved else ""
                if ordered_at:
                    sales_svc._parse_date(ordered_at)  # 校验可解析
                status = "pending_ship"
                if "status" in resolved:
                    status_text = str(row.get(resolved["status"]) or "").strip()
                    if status_text:
                        if status_text not in STATUS_TEXT_MAP and \
                                status_text not in STATUS_BY_LABEL:
                            raise ValueError(f"订单状态文案不可识别: {status_text!r}")
                        status = normalize_status(status_text)
                buyer = str(row.get(resolved["buyer"]) or "").strip() \
                    if "buyer" in resolved else ""
                sku = str(row.get(resolved["sku"]) or "").strip() \
                    if "sku" in resolved else ""
                province = str(row.get(resolved["province"]) or "").strip() \
                    if "province" in resolved else ""
                city = str(row.get(resolved["city"]) or "").strip() \
                    if "city" in resolved else ""
                settle_amt = sales_svc._clean_number(
                    row.get(resolved["settlement_amount"]), "结算金额") \
                    if "settlement_amount" in resolved else None
                breakdown = {}
                for _f in ("goods_amount", "freight_amount", "discount_amount"):
                    breakdown[_f] = sales_svc._clean_number(
                        row.get(resolved[_f]), "金额构成") if _f in resolved else None
                settle_status = "unsettled"
                if "settlement_status" in resolved:
                    st = str(row.get(resolved["settlement_status"]) or "").strip()
                    if st:
                        settle_status = SETTLEMENT_TEXT_MAP.get(st, "unsettled")
            except ValueError as e:
                report["failed"].append({"line": lineno, "reason": str(e)})
                continue

            exist = c.execute(
                "SELECT * FROM orders WHERE platform=? AND order_no=?",
                (plat, order_no)).fetchone()
            if exist:
                cur = dict(exist)
                changed = False
                # 结算进度随重复导入更新（结算金额/状态以最新导出为准）
                if settle_amt is not None or "settlement_status" in resolved:
                    c.execute(
                        "UPDATE orders SET settlement_amount=COALESCE(?,settlement_amount),"
                        " settlement_status=?, updated_at=? WHERE id=?",
                        (settle_amt, settle_status, _now(), cur["id"]))
                if abs((cur["amount"] or 0) - amount) > 0.005:
                    report["conflicts"].append({
                        "line": lineno, "order_no": order_no,
                        "type": "amount", "existing_amount": cur["amount"],
                        "incoming_amount": amount,
                        "note": "金额不一致，保留原金额"})
                if status != cur["status"]:
                    try:
                        _check_transition(cur["status"], status)
                    except InvalidTransition as e:
                        report["conflicts"].append({
                            "line": lineno, "order_no": order_no,
                            "type": "status", "existing_status": cur["status"],
                            "incoming_status": status, "note": str(e)})
                    else:
                        c.execute(
                            "UPDATE orders SET status=?, import_batch_id=?, updated_at=?"
                            " WHERE id=?",
                            (status, report["batch_id"], _now(), cur["id"]))
                        _log_status(c, cur["id"], cur["status"], status,
                                    "import", f"导入批次 {report['batch_id']}")
                        cur["status"] = status
                        changed = True
                if changed:
                    report["updated"] += 1
                    bridged.append(cur)
                else:
                    report["unchanged"] += 1
                continue

            stored_buyer = _mask_buyer_nick(buyer) if (mask_buyer and buyer) else buyer
            cur2 = c.execute(
                "INSERT INTO orders(platform,order_no,product_name,sku,quantity,amount,"
                "buyer_nick,buyer_masked,ordered_at,status,province,city,source,"
                "import_batch_id,raw_json,created_at,updated_at,settlement_amount,"
                "settlement_status,reason_code,goods_amount,freight_amount,"
                "discount_amount,archived,buyer_key)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (plat, order_no, product, sku, quantity, amount, stored_buyer,
                 1 if (mask_buyer and buyer) else 0, ordered_at or _now(), status,
                 province, city, "import", report["batch_id"],
                 json.dumps(row, ensure_ascii=False, default=str), _now(), _now(),
                 settle_amt, settle_status, "", breakdown["goods_amount"],
                 breakdown["freight_amount"], breakdown["discount_amount"], 0,
                 _buyer_key(buyer)))
            oid = cur2.lastrowid
            _log_status(c, oid, "", status, "import",
                        f"导入批次 {report['batch_id']}")
            report["created"] += 1
            bridged.append(dict(_get_row(c, oid)))
        c.execute(
            "INSERT INTO order_import_batches(id,platform,filename,total_rows,"
            "created_count,updated_count,conflict_count,failed_count,created_at)"
            " VALUES(?,?,?,?,?,?,?,?,?)",
            (report["batch_id"], plat, filename, report["total_rows"],
             report["created"], report["updated"], len(report["conflicts"]),
             len(report["failed"]), _now()))
        c.commit()
    finally:
        c.close()

    for order in bridged:
        r = _bridge_sales(order)
        report["sales_bridge"]["inserted" if r["inserted"] else "updated"] += 1
    return report


# ================= 退款/售后原因字典 =================

def list_reason_dictionary(include_inactive: bool = False) -> dict:
    ensure_orders_schema()
    rows = perf_cache.thread_conn().execute(
        "SELECT * FROM order_reason_dictionary ORDER BY sort, code").fetchall()
    items = [dict(r) for r in rows]
    for it in items:
        it["active"] = bool(it["active"])
        it["is_seed"] = bool(it["is_seed"])
    if not include_inactive:
        items = [i for i in items if i["active"]]
    return {"items": items, "total": len(items)}


def add_reason(label: str, code: str = "") -> dict:
    ensure_orders_schema()
    label = str(label or "").strip()
    if not label:
        raise ValueError("原因名称不能为空")
    code = str(code or "").strip()
    c = db.conn()
    try:
        dup = c.execute("SELECT code FROM order_reason_dictionary WHERE label=?",
                        (label,)).fetchone()
        if dup:
            raise OrderConflict(f"原因「{label}」已存在")
        if not code:
            n = c.execute("SELECT COUNT(*) FROM order_reason_dictionary").fetchone()[0]
            code = f"custom_{n + 1}"
        if c.execute("SELECT 1 FROM order_reason_dictionary WHERE code=?",
                     (code,)).fetchone():
            raise OrderConflict(f"原因编码 {code} 已存在")
        mx = c.execute("SELECT COALESCE(MAX(sort),0) FROM order_reason_dictionary").fetchone()[0]
        c.execute(
            "INSERT INTO order_reason_dictionary(code,label,active,sort,is_seed,created_at,updated_at)"
            " VALUES(?,?,1,?,0,?,?)", (code, label, mx + 1, _now(), _now()))
        c.commit()
    finally:
        c.close()
    return {"code": code, "label": label, "active": True, "is_seed": False}


def update_reason(code: str, label: str = None, active: bool = None) -> dict:
    ensure_orders_schema()
    c = db.conn()
    try:
        row = c.execute("SELECT * FROM order_reason_dictionary WHERE code=?",
                        (code,)).fetchone()
        if not row:
            raise OrderNotFound(f"原因不存在: {code}")
        sets, vals = [], []
        if label is not None:
            if not str(label).strip():
                raise ValueError("原因名称不能为空")
            sets.append("label=?"); vals.append(str(label).strip())
        if active is not None:
            sets.append("active=?"); vals.append(1 if active else 0)
        if sets:
            sets.append("updated_at=?"); vals.append(_now())
            c.execute(f"UPDATE order_reason_dictionary SET {','.join(sets)} WHERE code=?",
                      (*vals, code))
            c.commit()
        row = c.execute("SELECT * FROM order_reason_dictionary WHERE code=?",
                        (code,)).fetchone()
    finally:
        c.close()
    d = dict(row)
    d["active"] = bool(d["active"]); d["is_seed"] = bool(d["is_seed"])
    return d


def _resolve_reason_code(value: str) -> str:
    v = str(value or "").strip()
    if not v:
        raise ValueError("退款原因不能为空")
    c = db.conn()
    row = c.execute(
        "SELECT * FROM order_reason_dictionary WHERE (code=? OR label=?) AND active=1",
        (v, v)).fetchone()
    c.close()
    if not row:
        raise ValueError(f"退款原因不在启用字典内: {value!r}")
    return row["code"]


def tag_order_reason(order_id: int, reason) -> dict:
    """退款订单打标：仅退款中/已退款可打标。"""
    ensure_orders_schema()
    code = _resolve_reason_code(reason)
    c = db.conn()
    try:
        row = _get_row(c, order_id)
        if not row:
            raise OrderNotFound(f"订单不存在: {order_id}")
        cur = dict(row)
        if cur["status"] not in ("refunding", "refunded"):
            raise OrderConflict(
                f"订单当前状态为{STATUSES[cur['status']]}，仅退款中/已退款订单可打标退款原因")
        c.execute("UPDATE orders SET reason_code=?, updated_at=? WHERE id=?",
                  (code, _now(), order_id))
        _log_status(c, order_id, cur["status"], cur["status"], "tag_reason",
                    f"退款原因：{code}")
        c.commit()
        order = _public(dict(_get_row(c, order_id)))
    finally:
        c.close()
    labels = {i["code"]: i["label"]
              for i in list_reason_dictionary(include_inactive=True)["items"]}
    order["reason_label"] = labels.get(code, code)
    return order


def reason_stats() -> dict:
    """退款原因分布（供经营复盘）：退款中+已退款口径。"""
    ensure_orders_schema()
    labels = {i["code"]: i["label"]
              for i in list_reason_dictionary(include_inactive=True)["items"]}
    # deep2-perf：SQL 分组聚合替代全量拉取退款订单
    rows = perf_cache.thread_conn().execute(
        "SELECT COALESCE(reason_code,'') AS code, COUNT(*) AS n,"
        " COALESCE(SUM(amount),0) AS amt FROM orders"
        " WHERE status IN ('refunding','refunded') GROUP BY code").fetchall()
    total = sum(r["n"] for r in rows)
    total_amount = round(sum(r["amt"] or 0 for r in rows), 2)
    by_reason = {}
    untagged = {"count": 0, "amount": 0.0}
    for r in rows:
        code = r["code"] or ""
        if not code:
            untagged["count"] += r["n"]
            untagged["amount"] += r["amt"] or 0
            continue
        by_reason[code] = {"reason_code": code,
            "reason_label": labels.get(code, code),
            "count": r["n"], "amount": r["amt"] or 0}
    dist = sorted(by_reason.values(), key=lambda x: -x["count"])
    for g in dist:
        g["amount"] = round(g["amount"], 2)
        g["share"] = round(g["count"] / total, 4) if total else 0.0
    untagged["amount"] = round(untagged["amount"], 2)
    return {"basis": "退款中+已退款订单", "total_refund_orders": total,
            "total_refund_amount": total_amount, "distribution": dist,
            "untagged": untagged}


# ================= Order Agent 异常巡检 =================

ADDRESS_ANOMALY_MARKS = ("测试", "异常", "未知", "暂无")


def _parse_ordered_at(value: str):
    s = str(value or "").strip()
    # deep2-perf：fromisoformat 快路径优先（原 ISO 字符串先失败 5 次 strptime）；
    # 语义等价：naive 结果补 UTC（与原 strptime 分支一致），斜杠格式走回退。
    try:
        dt = datetime.fromisoformat(s)
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        pass
    for fmt in ("%Y/%m/%d %H:%M:%S", "%Y/%m/%d"):
        try:
            return datetime.strptime(s, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def anomaly_scan(overdue_hours: float = 48, refund_window_days: int = 7,
                 refund_spike_ratio: float = 1.5, rows=None) -> dict:
    """规则巡检：超时未发货 / 退款激增 / 地址异常。每条标注口径与建议。

    rows 可传入已加载的订单原始行（list_orders 复用，避免重复扫表）。"""
    ensure_orders_schema()
    now = datetime.now(timezone.utc)
    if rows is None:
        rows = [dict(r) for r in perf_cache.thread_conn().execute(
            "SELECT * FROM orders").fetchall()]
    anomalies = []
    # deep2-perf：时间戳只解析一次、平台标签直查（原逐行 _public + 三遍解析）
    parsed = [(o, _parse_ordered_at(o["ordered_at"])) for o in rows]

    for o, ts in parsed:
        platform_label = PLATFORMS.get(o["platform"], o["platform"])
        if o["status"] == "pending_ship":
            if ts:
                age_h = (now - ts).total_seconds() / 3600
                if age_h > overdue_hours:
                    anomalies.append({
                        "type": "overdue_ship", "type_label": "超时未发货",
                        "severity": "high" if age_h > overdue_hours * 2 else "medium",
                        "order_id": o["id"], "order_no": o["order_no"],
                        "platform": o["platform"],
                        "platform_label": platform_label,
                        "product_name": o["product_name"],
                        "evidence": {"ordered_at": o["ordered_at"],
                                     "age_hours": round(age_h, 1),
                                     "threshold_hours": overdue_hours},
                        "basis": f"待发货且下单距今 {round(age_h, 1)} 小时 > 阈值 {overdue_hours} 小时",
                        "suggestion": "优先安排发货；如缺货，主动联系买家说明并提供等待补偿或退款选项，避免投诉升级。",
                    })
        if o["status"] not in ("cancelled", "refunded"):
            prov = (o.get("province") or "").strip()
            city = (o.get("city") or "").strip()
            marks = [m for m in ADDRESS_ANOMALY_MARKS
                     if m in prov or m in city]
            if not prov or not city or marks:
                anomalies.append({
                    "type": "address_anomaly", "type_label": "地址异常",
                    "severity": "medium",
                    "order_id": o["id"], "order_no": o["order_no"],
                    "platform": o["platform"],
                    "platform_label": platform_label,
                    "product_name": o["product_name"],
                    "evidence": {"province": prov, "city": city,
                                 "marks": marks},
                    "basis": "收货省市缺失或含异常标记，物流可能无法派送",
                    "suggestion": "发货前核对收货地址，联系买家确认省市信息后再出库。",
                })

    # 退款激增：近 N 天 vs 前一等长周期（按下单日期）
    from datetime import timedelta
    recent_from = now - timedelta(days=refund_window_days)
    prior_from = now - timedelta(days=refund_window_days * 2)

    def _window(frm, to):
        sel = [o for o, ts in parsed if ts and frm <= ts < to]
        refunds = [o for o in sel if o["status"] in ("refunding", "refunded")]
        rate = round(len(refunds) / len(sel), 4) if sel else 0.0
        return sel, refunds, rate

    r_sel, r_ref, r_rate = _window(recent_from, now + timedelta(seconds=1))
    p_sel, p_ref, p_rate = _window(prior_from, recent_from)
    spike = False
    if len(r_sel) >= 3 and r_ref:
        if p_sel and p_rate > 0:
            spike = r_rate >= p_rate * refund_spike_ratio and (r_rate - p_rate) >= 0.05
        elif not p_sel or p_rate == 0:
            spike = len(r_ref) >= 2 and r_rate >= 0.2
    if spike:
        anomalies.append({
            "type": "refund_spike", "type_label": "退款激增",
            "severity": "high",
            "order_id": r_ref[0]["id"] if r_ref else None,
            "order_no": r_ref[0]["order_no"] if r_ref else "",
            "order_ids": [o["id"] for o in r_ref],
            "platform": "", "platform_label": "全渠道",
            "product_name": "",
            "evidence": {
                "window_days": refund_window_days,
                "recent": {"orders": len(r_sel), "refunds": len(r_ref),
                           "refund_rate": r_rate},
                "prior": {"orders": len(p_sel), "refunds": len(p_ref),
                          "refund_rate": p_rate},
                "spike_ratio_threshold": refund_spike_ratio},
            "basis": f"近 {refund_window_days} 天退款率 {r_rate:.1%} vs 前周期 {p_rate:.1%}",
            "suggestion": "复核近期退款订单原因分布，排查商品质量/描述/物流问题；对未打标退款订单补打原因标后再判断主因。",
        })

    by_type = {}
    for a in anomalies:
        by_type[a["type"]] = by_type.get(a["type"], 0) + 1
    return {
        "scanned_at": now.isoformat(),
        "params": {"overdue_hours": overdue_hours,
                   "refund_window_days": refund_window_days,
                   "refund_spike_ratio": refund_spike_ratio},
        "basis_note": "规则巡检口径：超时未发货=待发货且下单超阈值；退款激增=近N天退款率较前周期突升；地址异常=省市缺失或含异常标记。",
        "total_orders_scanned": len(rows),
        "anomalies": anomalies,
        "summary": {"total": len(anomalies), "by_type": by_type},
    }


ANOMALY_SUGGESTIONS = {
    "overdue_ship": "订单超时未发货，请尽快发货并同步买家物流信息；如缺货请主动沟通补偿或退款。",
    "refund_spike": "近期退款激增，请复核该订单退款原因并跟进买家处理进度。",
    "address_anomaly": "订单收货地址异常，请联系买家核对省市地址后再发货。",
}


def create_anomaly_ticket(order_id: int, anomaly_type: str = "",
                          note: str = "") -> dict:
    """异常一键转售后工单：复用客服建单（防御式，失败明示）。"""
    ensure_orders_schema()
    order = get_order(order_id)
    label = {"overdue_ship": "超时未发货", "refund_spike": "退款激增",
             "address_anomaly": "地址异常"}.get(anomaly_type, anomaly_type or "订单异常")
    suggestion = ANOMALY_SUGGESTIONS.get(anomaly_type, "请客服跟进处理该订单异常。")
    text = (f"订单异常跟进：{order['platform_label']}订单 {order['order_no']}"
            f"（{order['product_name']}，金额 ¥{order['amount']}，状态 {order['status_label']}）"
            f"异常类型：{label}。{note or suggestion}")
    try:
        from .support import make_ticket
        ticket = make_ticket(text, order_hint=order["order_no"],
                             source="order_anomaly")
    except Exception as e:
        raise OrderConflict(f"转工单失败：{type(e).__name__}: {e}")
    return {"ticket_id": ticket["id"], "order_id": order_id,
            "order_no": order["order_no"], "anomaly_type": anomaly_type,
            "ticket_status": ticket.get("status"),
            "ticket_category": ticket.get("category")}


def adapters_status() -> dict:
    return {"items": ADAPTERS,
            "note": "平台订单 API 均需商家授权后接入；当前订单数据来源为导出表导入与手工补录。"}
