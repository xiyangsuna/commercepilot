"""库存履约服务（库存履约+客户中心域）。

SKU 台账 + 变动日志 + CSV 导入（列名映射 + 内容哈希去重）+ 低库存
预警 + 手动发货扣减。扣减默认不自动执行：仅 POST
/api/inventory/deduct-by-order 手动触发，按 SKU 编码精确匹配或商品名
包含匹配，逐发货记录幂等（inventory_deductions 去重键），无匹配行
明示未扣减清单，库存不足时扣至 0 并明示缺口。

自建 schema（幂等）：inventory_skus / inventory_logs /
inventory_import_hashes / inventory_deductions。订单与发货数据经
customers.read_orders/read_shipments 防御式只读，不写订单域表。
"""
import csv
import hashlib
import io
import json
import re
import uuid
from datetime import datetime, timezone

from .. import db
from . import customers as customers_svc, perf_cache

MAX_IMPORT_ROWS = 1000

FIELD_ALIASES = {
    "sku_code": ["SKU编码", "商品编码", "商家编码", "货号", "SKU", "sku",
                 "sku_code", "编码", "商品SKU", "SKU号"],
    "product_name": ["商品名称", "商品名", "宝贝标题", "商品标题", "产品名",
                     "名称", "product_name", "product", "name", "货品名称"],
    "spec": ["规格", "规格名称", "SKU规格", "属性", "spec", "规格属性"],
    "quantity": ["库存数量", "库存", "可售库存", "现有库存", "数量", "在库数量",
                 "quantity", "qty", "stock"],
    "alert_threshold": ["预警阈值", "低库存阈值", "预警库存", "安全库存", "阈值",
                        "alert_threshold", "threshold"],
    "warehouse": ["仓库", "存放地", "存放位置", "库位", "warehouse", "location"],
    "channel": ["渠道", "平台", "销售渠道", "channel", "platform"],
}
REQUIRED_FIELDS = ("sku_code", "product_name", "quantity")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS inventory_skus(
    id TEXT PRIMARY KEY,
    sku_code TEXT NOT NULL,
    product_name TEXT NOT NULL,
    spec TEXT NOT NULL DEFAULT '',
    quantity INTEGER NOT NULL DEFAULT 0,
    alert_threshold INTEGER NOT NULL DEFAULT 0,
    warehouse TEXT NOT NULL DEFAULT '',
    channel TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'manual',
    created_at TEXT,
    updated_at TEXT,
    UNIQUE(sku_code, channel)
);
CREATE TABLE IF NOT EXISTS inventory_suppliers(
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    contact TEXT NOT NULL DEFAULT '',
    categories TEXT NOT NULL DEFAULT '',
    payment_terms TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS inventory_purchases(
    id TEXT PRIMARY KEY,
    supplier_id TEXT,
    supplier_name TEXT NOT NULL DEFAULT '',
    sku_id TEXT NOT NULL,
    sku_code TEXT NOT NULL,
    product_name TEXT NOT NULL DEFAULT '',
    quantity INTEGER NOT NULL,
    unit_price REAL,
    total_amount REAL,
    status TEXT NOT NULL DEFAULT 'draft',
    source TEXT NOT NULL DEFAULT 'manual',
    note TEXT NOT NULL DEFAULT '',
    stock_in_done INTEGER NOT NULL DEFAULT 0,
    created_at TEXT,
    ordered_at TEXT,
    received_at TEXT,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS inventory_logs(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sku_id TEXT, sku_code TEXT, change_type TEXT,
    qty_before INTEGER, qty_after INTEGER, qty_delta INTEGER,
    threshold_before INTEGER, threshold_after INTEGER,
    note TEXT, ref TEXT, created_at TEXT
);
CREATE TABLE IF NOT EXISTS inventory_import_hashes(
    hash TEXT PRIMARY KEY, sku_code TEXT, created_at TEXT
);
CREATE TABLE IF NOT EXISTS inventory_deductions(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    dedupe_key TEXT NOT NULL UNIQUE,
    shipment_ref TEXT, order_id TEXT, sku_id TEXT, sku_code TEXT,
    quantity INTEGER, deducted INTEGER, shortage INTEGER,
    detail_json TEXT, created_at TEXT
);
"""


class InventoryNotFound(Exception):
    """SKU 不存在。"""


class InventoryConflict(Exception):
    """SKU 编码冲突。"""


def _now():
    return datetime.now(timezone.utc).isoformat()


def ensure_schema():
    # deep2-perf：DDL 每库只跑一次
    perf_cache.schema_once("inventory", _create_schema)


def _create_schema():
    c = db.conn()
    c.executescript(_SCHEMA)
    # 增量迁移：旧台账表补 channel 列（空=通用渠道）
    cols = [r[1] for r in c.execute("PRAGMA table_info(inventory_skus)").fetchall()]
    if "channel" not in cols:
        c.execute("ALTER TABLE inventory_skus ADD COLUMN channel TEXT NOT NULL DEFAULT ''")
    c.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_inventory_sku_channel"
              " ON inventory_skus(sku_code, channel)")
    c.executescript("""
    CREATE TABLE IF NOT EXISTS inventory_stocktakes(
        id TEXT PRIMARY KEY, status TEXT NOT NULL DEFAULT 'counting',
        note TEXT, created_at TEXT, completed_at TEXT);
    CREATE TABLE IF NOT EXISTS inventory_stocktake_items(
        id INTEGER PRIMARY KEY AUTOINCREMENT, stocktake_id TEXT NOT NULL,
        sku_id TEXT NOT NULL, sku_code TEXT, product_name TEXT,
        book_qty INTEGER NOT NULL, counted_qty INTEGER,
        UNIQUE(stocktake_id, sku_id));
    CREATE TABLE IF NOT EXISTS inventory_transfers(
        id TEXT PRIMARY KEY, sku_code TEXT, product_name TEXT,
        quantity INTEGER NOT NULL, from_channel TEXT, to_channel TEXT,
        from_sku_id TEXT, to_sku_id TEXT, note TEXT, created_at TEXT);
    """)
    c.commit()
    c.close()
    perf_cache.invalidate_table_set()


def _to_int(value, field):
    if value is None or str(value).strip() == "":
        raise ValueError(f"{field} 不能为空")
    s = str(value).strip().replace(",", "").replace("，", "")
    try:
        return int(float(s))
    except ValueError:
        raise ValueError(f"{field} 必须是整数：{value!r}")


def _validate(sku_code, product_name, quantity, alert_threshold):
    errs = []
    if not (sku_code or "").strip():
        errs.append("SKU 编码不能为空")
    if not (product_name or "").strip():
        errs.append("商品名不能为空")
    if quantity is not None and quantity < 0:
        errs.append("库存数量不能为负")
    if alert_threshold is not None and alert_threshold < 0:
        errs.append("预警阈值不能为负")
    return errs


def _row(r):
    if r is None:
        return None
    d = dict(r)
    d["low_stock"] = d["quantity"] <= d["alert_threshold"]
    d["shortage_to_threshold"] = max(0, d["alert_threshold"] - d["quantity"])
    return d


def _write_log(c, sku, change_type, qty_before, qty_after,
               threshold_before=None, threshold_after=None, note="", ref=""):
    c.execute(
        "INSERT INTO inventory_logs(sku_id,sku_code,change_type,qty_before,"
        "qty_after,qty_delta,threshold_before,threshold_after,note,ref,created_at)"
        " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (sku["id"], sku["sku_code"], change_type, qty_before, qty_after,
         (qty_after - qty_before) if (qty_before is not None and qty_after is not None) else None,
         threshold_before, threshold_after, note, ref, _now()))


def create_sku(sku_code, product_name, spec="", quantity=0, alert_threshold=0,
               warehouse="", channel="", source="manual", note="手工建 SKU"):
    quantity = _to_int(quantity, "库存数量") if not isinstance(quantity, int) else quantity
    alert_threshold = (_to_int(alert_threshold, "预警阈值")
                       if not isinstance(alert_threshold, int) else alert_threshold)
    errs = _validate(sku_code, product_name, quantity, alert_threshold)
    if errs:
        raise ValueError("；".join(errs))
    ensure_schema()
    now = _now()
    sku = {"id": f"sku-{uuid.uuid4().hex[:10]}", "sku_code": sku_code.strip(),
           "product_name": product_name.strip(), "spec": (spec or "").strip(),
           "quantity": quantity, "alert_threshold": alert_threshold,
           "warehouse": (warehouse or "").strip(),
           "channel": (channel or "").strip(), "source": source,
           "created_at": now, "updated_at": now}
    c = db.conn()
    try:
        exists = c.execute(
            "SELECT id FROM inventory_skus WHERE sku_code=? AND channel=?",
            (sku["sku_code"], sku["channel"])).fetchone()
        if exists:
            scope = sku["channel"] or "通用"
            raise InventoryConflict(
                f"SKU 编码已存在：{sku['sku_code']}（渠道：{scope}），请直接修改该 SKU 的库存")
        c.execute(
            "INSERT INTO inventory_skus VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (sku["id"], sku["sku_code"], sku["product_name"], sku["spec"],
             sku["quantity"], sku["alert_threshold"], sku["warehouse"],
             sku["channel"], sku["source"], now, now))
        _write_log(c, sku, "create", 0, quantity, 0, alert_threshold, note=note)
        c.commit()
    finally:
        c.close()
    return get_sku(sku["id"])


def get_sku(sku_id):
    ensure_schema()
    c = db.conn()
    r = c.execute("SELECT * FROM inventory_skus WHERE id=?", (sku_id,)).fetchone()
    c.close()
    if r is None:
        raise InventoryNotFound(f"SKU 不存在：{sku_id}")
    return _row(r)


def _get_by_code(c, sku_code, channel=""):
    r = c.execute("SELECT * FROM inventory_skus WHERE sku_code=? AND channel=?",
                  (sku_code, channel or "")).fetchone()
    return dict(r) if r else None


LAYER_BASIS = ("数量口径：在手=台账库存；已占用=待发货订单匹配数量（按 SKU 编码/商品名匹配）；"
               "在途=已下单未到货采购数量；可用=在手−已占用。可售天数=在手÷近30日日均销量，"
               "无销量数据时不显示天数。")
_COMMITTED_STATUSES = ("pending_ship", "待发货")
INVENTORY_SORTS = ("sku", "quantity", "shortage", "updated", "sellable_days")


def _layers_and_sales(skus: list, days: int = 30) -> dict:
    """为 SKU 列表计算数量分层与近 days 日销量。返回 {sku_id: {...}}。"""
    from datetime import timedelta
    out = {s["id"]: {"committed": 0.0, "in_transit": 0, "sales_qty": 0.0}
           for s in skus}
    ensure_schema()
    for r in perf_cache.thread_conn().execute(
            "SELECT sku_id, COALESCE(SUM(quantity),0) AS q FROM inventory_purchases"
            " WHERE status='ordered' GROUP BY sku_id").fetchall():
        if r["sku_id"] in out:
            out[r["sku_id"]]["in_transit"] = int(r["q"] or 0)
    orders_ready, orders, _t = customers_svc.read_orders()
    if not orders_ready:
        return out
    now = datetime.now(timezone.utc)
    window_start = now - timedelta(days=days)
    # deep2-perf：按平台建一次 SKU 索引（原逐订单行全扫描 SKU 列表）
    indexes = {}
    for o in orders:
        status = o.get("status") or ""
        platform = o.get("platform") or ""
        dt = _parse_dt(o.get("created_at"))
        in_window = dt is not None and dt >= window_start
        if platform not in indexes:
            indexes[platform] = _SkuIndex(
                [s for s in skus if not s.get("channel") or s["channel"] == platform])
        index = indexes[platform]
        for line in o.get("items") or []:
            sku, _mt, _amb = index.match(line)
            if sku is None:
                continue
            qty = line.get("quantity") or 0
            try:
                qty = float(qty)
            except (TypeError, ValueError):
                qty = 0.0
            if status in _COMMITTED_STATUSES:
                out[sku["id"]]["committed"] += qty
            if in_window and status not in ("cancelled", "refunding", "refunded"):
                out[sku["id"]]["sales_qty"] += qty
    return out


def _enrich(item: dict, layer: dict, days: int = 30) -> dict:
    committed = layer["committed"]
    committed = int(committed) if float(committed).is_integer() else committed
    sales = layer["sales_qty"]
    daily = round(sales / days, 3) if sales else 0.0
    item["on_hand"] = item["quantity"]
    item["committed"] = committed
    item["in_transit"] = layer["in_transit"]
    item["available"] = item["quantity"] - committed
    item["sales_qty_30d"] = sales
    item["daily_avg_30d"] = daily
    if daily > 0:
        item["sellable_days"] = round(item["quantity"] / daily, 1)
        item["sellable_note"] = None
    else:
        item["sellable_days"] = None
        item["sellable_note"] = "无销量数据（近30日无匹配订单销量）"
    return item


def list_inventory(query="", low_only=False, channel="", page=1, page_size=20,
                   sort="sku") -> dict:
    """渠道筛选：channel=X 返回该渠道 SKU + 通用（channel 空）SKU。"""
    ensure_schema()
    rows = perf_cache.thread_conn().execute(
        "SELECT * FROM inventory_skus ORDER BY sku_code").fetchall()
    all_items = [_row(r) for r in rows]
    channels = sorted({i["channel"] for i in all_items if i.get("channel")})
    layers = _layers_and_sales(all_items)
    all_items = [_enrich(i, layers[i["id"]]) for i in all_items]
    items = all_items
    if channel:
        items = [i for i in items if i.get("channel") in (channel, "")]
    if query:
        q = query.lower()
        items = [i for i in items if q in i["sku_code"].lower()
                 or q in i["product_name"].lower() or q in i["spec"].lower()]
    if low_only:
        items = [i for i in items if i["low_stock"]]
    if sort == "quantity":
        items.sort(key=lambda x: (x["quantity"], x["sku_code"]))
    elif sort == "shortage":
        items.sort(key=lambda x: (-x["shortage_to_threshold"], x["sku_code"]))
    elif sort == "updated":
        items.sort(key=lambda x: x.get("updated_at") or "", reverse=True)
    elif sort == "sellable_days":
        items.sort(key=lambda x: (x["sellable_days"] is None,
                                  x["sellable_days"] or 0, x["sku_code"]))
    else:
        items.sort(key=lambda x: x["sku_code"])
    page = max(1, int(page or 1))
    page_size = min(100, max(1, int(page_size or 20)))
    total = len(items)
    total_pages = (total + page_size - 1) // page_size if total else 0
    start = (page - 1) * page_size
    return {"items": items[start:start + page_size], "total": total,
            "page": page, "page_size": page_size, "total_pages": total_pages,
            "low_stock_count": sum(1 for i in items if i["low_stock"]),
            "total_quantity": sum(i["quantity"] for i in items),
            "total_available": sum(i["available"] for i in items),
            "total_in_transit": sum(i["in_transit"] for i in items),
            "channels": channels, "channel_filter": channel or "",
            "layer_basis": LAYER_BASIS, "data_as_of": _now(),
            "generated_at": _now()}


def update_sku(sku_id, quantity=None, alert_threshold=None, product_name=None,
               spec=None, warehouse=None, channel=None, note="手工调整"):
    ensure_schema()
    c = db.conn()
    try:
        r = c.execute("SELECT * FROM inventory_skus WHERE id=?", (sku_id,)).fetchone()
        if r is None:
            raise InventoryNotFound(f"SKU 不存在：{sku_id}")
        cur = dict(r)
        new_qty = cur["quantity"] if quantity is None else (
            quantity if isinstance(quantity, int) else _to_int(quantity, "库存数量"))
        new_thr = cur["alert_threshold"] if alert_threshold is None else (
            alert_threshold if isinstance(alert_threshold, int)
            else _to_int(alert_threshold, "预警阈值"))
        errs = _validate(cur["sku_code"],
                         product_name if product_name is not None else cur["product_name"],
                         new_qty, new_thr)
        if errs:
            raise ValueError("；".join(errs))
        now = _now()
        c.execute(
            "UPDATE inventory_skus SET quantity=?, alert_threshold=?,"
            " product_name=?, spec=?, warehouse=?, channel=?, updated_at=? WHERE id=?",
            (new_qty, new_thr,
             (product_name.strip() if product_name is not None else cur["product_name"]),
             (spec.strip() if spec is not None else cur["spec"]),
             (warehouse.strip() if warehouse is not None else cur["warehouse"]),
             (channel.strip() if channel is not None else cur.get("channel", "")),
             now, sku_id))
        _write_log(c, cur, "update", cur["quantity"], new_qty,
                   cur["alert_threshold"], new_thr, note=note)
        c.commit()
    finally:
        c.close()
    return get_sku(sku_id)


def list_logs(sku_id, limit=100) -> dict:
    sku = get_sku(sku_id)
    c = db.conn()
    rows = c.execute(
        "SELECT * FROM inventory_logs WHERE sku_id=? ORDER BY id DESC LIMIT ?",
        (sku_id, limit)).fetchall()
    c.close()
    return {"sku": sku, "items": [dict(r) for r in rows], "total": len(rows)}


LOG_TYPE_LABELS = {
    "create": "建档", "update": "手工调整", "import": "导入",
    "deduct": "发货扣减", "purchase_receive": "采购到货",
    "stocktake_adjust": "盘点调整", "transfer_out": "调拨调出",
    "transfer_in": "调拨调入", "bulk_threshold": "批量阈值调整",
}


def sku_detail(sku_id, days=30, lead_time_days=7, review_days=7) -> dict:
    """SKU 详情：档案+数量分层+流水时间线+周转+补货建议。"""
    import math
    sku = get_sku(sku_id)
    ensure_schema()
    c = db.conn()
    all_skus = [dict(r) for r in c.execute(
        "SELECT * FROM inventory_skus ORDER BY sku_code").fetchall()]
    log_rows = c.execute(
        "SELECT * FROM inventory_logs WHERE sku_id=? ORDER BY id DESC LIMIT 200",
        (sku_id,)).fetchall()
    c.close()
    layers = _layers_and_sales(all_skus, days=days)
    enriched = _enrich(dict(sku), layers[sku_id], days=days)
    timeline = []
    for r in log_rows:
        d = dict(r)
        timeline.append({
            "at": d.get("created_at"), "type": d.get("change_type"),
            "type_label": LOG_TYPE_LABELS.get(d.get("change_type"), d.get("change_type")),
            "qty_before": d.get("qty_before"), "qty_after": d.get("qty_after"),
            "qty_delta": d.get("qty_delta"), "note": d.get("note"),
            "ref": d.get("ref")})
    daily = enriched["daily_avg_30d"]
    if daily > 0:
        safety = math.ceil(daily * lead_time_days)
        target = math.ceil(daily * (lead_time_days + review_days))
        suggested = max(0, target - sku["quantity"] - enriched["in_transit"])
        turnover = {
            "ready": True, "sales_qty_window": enriched["sales_qty_30d"],
            "daily_avg": daily, "sellable_days": enriched["sellable_days"],
            "turnover_days": enriched["sellable_days"], "safety_stock": safety,
            "target_stock": target,
            "basis": (f"近{days}日订单销量÷{days}=日均；可售天数=在手÷日均；"
                      f"安全库存=日均×提前期{lead_time_days}天；目标库存=日均×"
                      f"（提前期+复核期{review_days}天）。"),
        }
        restock = {
            "status": "需补货" if sku["quantity"] <= safety else (
                "关注" if (enriched["sellable_days"] or 0) < lead_time_days + review_days
                else "充足"),
            "suggested_reorder_qty": suggested,
            "next_action": (f"建议补货 {suggested} 件（已扣在途 {enriched['in_transit']} 件），"
                            "可一键生成采购草稿" if suggested > 0
                            else "库存覆盖目标天数，暂无需补货"),
        }
    else:
        turnover = {
            "ready": False, "sales_qty_window": 0, "daily_avg": 0,
            "sellable_days": None, "turnover_days": None,
            "missing": [f"近{days}日无该 SKU 匹配订单销量（订单未导入或销量行未匹配到台账）"],
            "basis": "无销量数据时不计算周转与补货量，避免编造。",
        }
        restock = {
            "status": "无销量数据", "suggested_reorder_qty": None,
            "next_action": "先导入订单产生销量记录，或按预警阈值手工判断补货",
        }
    return {"sku": enriched, "layer_basis": LAYER_BASIS, "timeline": timeline,
            "turnover": turnover, "restock": restock, "data_as_of": _now()}


def bulk_update_threshold(sku_ids: list, threshold) -> dict:
    """批量调整预警阈值：逐条更新并写变动日志，失败明示。"""
    if not sku_ids:
        raise ValueError("请选择至少一个 SKU")
    thr = threshold if isinstance(threshold, int) else _to_int(threshold, "预警阈值")
    if thr < 0:
        raise ValueError("预警阈值不能为负")
    updated, failed = 0, []
    for sid in sku_ids:
        try:
            cur = get_sku(sid)
        except InventoryNotFound:
            failed.append({"id": sid, "reason": "SKU 不存在"})
            continue
        update_sku(sid, alert_threshold=thr, note=f"批量调整预警阈值为 {thr}")
        updated += 1
    return {"updated": updated, "failed": failed, "threshold": thr,
            "notice": f"已更新 {updated} 个 SKU 的预警阈值"
                      + (f"，{len(failed)} 个失败" if failed else "")}


# ---------------------------------------------------------------- 盘点单

class StocktakeNotFound(Exception):
    """盘点单不存在。"""


class TransferError(ValueError):
    """调拨校验失败。"""


def create_stocktake(sku_ids=None, note="") -> dict:
    ensure_schema()
    c = db.conn()
    if sku_ids:
        rows = [c.execute("SELECT * FROM inventory_skus WHERE id=?", (sid,)).fetchone()
                for sid in sku_ids]
        rows = [r for r in rows if r is not None]
        if not rows:
            c.close()
            raise ValueError("所选 SKU 均不存在，无法创建盘点单")
    else:
        rows = c.execute("SELECT * FROM inventory_skus ORDER BY sku_code").fetchall()
        if not rows:
            c.close()
            raise ValueError("库存台账为空，请先导入或新建 SKU 后再盘点")
    sid = f"stk-{uuid.uuid4().hex[:10]}"
    c.execute("INSERT INTO inventory_stocktakes VALUES(?,?,?,?,?)",
              (sid, "counting", (note or "").strip(), _now(), None))
    for r in rows:
        d = dict(r)
        c.execute("INSERT INTO inventory_stocktake_items"
                  "(stocktake_id,sku_id,sku_code,product_name,book_qty,counted_qty)"
                  " VALUES(?,?,?,?,?,NULL)",
                  (sid, d["id"], d["sku_code"], d["product_name"], d["quantity"]))
    c.commit()
    c.close()
    return get_stocktake(sid)


def get_stocktake(stocktake_id) -> dict:
    ensure_schema()
    c = db.conn()
    r = c.execute("SELECT * FROM inventory_stocktakes WHERE id=?",
                  (stocktake_id,)).fetchone()
    if r is None:
        c.close()
        raise StocktakeNotFound(f"盘点单不存在：{stocktake_id}")
    items = [dict(x) for x in c.execute(
        "SELECT * FROM inventory_stocktake_items WHERE stocktake_id=?"
        " ORDER BY sku_code", (stocktake_id,)).fetchall()]
    c.close()
    for it in items:
        it["diff"] = (it["counted_qty"] - it["book_qty"]
                      if it["counted_qty"] is not None else None)
    d = dict(r)
    d["items"] = items
    d["counted_count"] = sum(1 for i in items if i["counted_qty"] is not None)
    d["total_items"] = len(items)
    return d


def list_stocktakes() -> dict:
    ensure_schema()
    c = db.conn()
    rows = c.execute("SELECT * FROM inventory_stocktakes ORDER BY created_at DESC").fetchall()
    c.close()
    items = []
    for r in rows:
        d = dict(r)
        full = get_stocktake(d["id"])
        d["total_items"] = full["total_items"]
        d["counted_count"] = full["counted_count"]
        items.append(d)
    return {"items": items, "total": len(items), "generated_at": _now()}


def set_stocktake_counted(stocktake_id, sku_id, counted_qty) -> dict:
    st = get_stocktake(stocktake_id)
    if st["status"] != "counting":
        raise ValueError("盘点单已完成，不能再录入实盘")
    qty = counted_qty if isinstance(counted_qty, int) else _to_int(counted_qty, "实盘数量")
    if qty < 0:
        raise ValueError("实盘数量不能为负")
    ensure_schema()
    c = db.conn()
    cur = c.execute("UPDATE inventory_stocktake_items SET counted_qty=?"
                    " WHERE stocktake_id=? AND sku_id=?", (qty, stocktake_id, sku_id))
    c.commit()
    n = cur.rowcount
    c.close()
    if not n:
        raise ValueError("该 SKU 不在本盘点单范围内")
    return get_stocktake(stocktake_id)


def complete_stocktake(stocktake_id) -> dict:
    st = get_stocktake(stocktake_id)
    if st["status"] != "counting":
        raise ValueError("盘点单已完成，不能重复完成")
    ensure_schema()
    c = db.conn()
    adjusted, surplus, shortage = 0, 0, 0
    try:
        for it in st["items"]:
            if it["counted_qty"] is None or it["counted_qty"] == it["book_qty"]:
                continue
            r = c.execute("SELECT * FROM inventory_skus WHERE id=?",
                          (it["sku_id"],)).fetchone()
            if r is None:
                continue
            cur = dict(r)
            diff = it["counted_qty"] - cur["quantity"]
            c.execute("UPDATE inventory_skus SET quantity=?, updated_at=? WHERE id=?",
                      (it["counted_qty"], _now(), it["sku_id"]))
            _write_log(c, cur, "stocktake_adjust", cur["quantity"], it["counted_qty"],
                       cur["alert_threshold"], cur["alert_threshold"],
                       note=f"盘点调整（盘点单 {stocktake_id}）", ref=stocktake_id)
            adjusted += 1
            if diff > 0:
                surplus += diff
            else:
                shortage += -diff
        c.execute("UPDATE inventory_stocktakes SET status='completed', completed_at=?"
                  " WHERE id=?", (_now(), stocktake_id))
        c.commit()
    finally:
        c.close()
    out = get_stocktake(stocktake_id)
    out["summary"] = {"adjusted_skus": adjusted, "surplus_qty": surplus,
                      "shortage_qty": shortage,
                      "uncounted_skus": sum(1 for i in st["items"]
                                            if i["counted_qty"] is None)}
    return out


# ---------------------------------------------------------------- 调拨单

def create_transfer(sku_id, quantity, to_channel, note="") -> dict:
    src = get_sku(sku_id)
    qty = quantity if isinstance(quantity, int) else _to_int(quantity, "调拨数量")
    if qty <= 0:
        raise TransferError("调拨数量必须大于 0")
    to_channel = (to_channel or "").strip()
    if to_channel == (src.get("channel") or ""):
        raise TransferError("目标渠道与源渠道相同，无需调拨")
    if qty > src["quantity"]:
        raise TransferError(f"源库存不足：当前在手 {src['quantity']} 件，调拨 {qty} 件")
    ensure_schema()
    tid = f"trf-{uuid.uuid4().hex[:10]}"
    c = db.conn()
    try:
        dst = _get_by_code(c, src["sku_code"], to_channel)
        now = _now()
        c.execute("UPDATE inventory_skus SET quantity=?, updated_at=? WHERE id=?",
                  (src["quantity"] - qty, now, src["id"]))
        _write_log(c, src, "transfer_out", src["quantity"], src["quantity"] - qty,
                   src["alert_threshold"], src["alert_threshold"],
                   note=f"调拨至渠道「{to_channel or '通用'}」（调拨单 {tid}）", ref=tid)
        if dst is None:
            dst_id = f"sku-{uuid.uuid4().hex[:10]}"
            c.execute("INSERT INTO inventory_skus VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                      (dst_id, src["sku_code"], src["product_name"], src["spec"], qty,
                       src["alert_threshold"], src["warehouse"], to_channel,
                       "transfer", now, now))
            dst = {"id": dst_id, "sku_code": src["sku_code"], "quantity": 0,
                   "alert_threshold": src["alert_threshold"]}
            _write_log(c, dst, "transfer_in", 0, qty, src["alert_threshold"],
                       src["alert_threshold"],
                       note=f"调拨调入（调拨单 {tid}）", ref=tid)
        else:
            dst_id = dst["id"]
            c.execute("UPDATE inventory_skus SET quantity=?, updated_at=? WHERE id=?",
                      (dst["quantity"] + qty, now, dst_id))
            _write_log(c, dst, "transfer_in", dst["quantity"], dst["quantity"] + qty,
                       dst["alert_threshold"], dst["alert_threshold"],
                       note=f"调拨调入（调拨单 {tid}）", ref=tid)
        c.execute("INSERT INTO inventory_transfers VALUES(?,?,?,?,?,?,?,?,?,?)",
                  (tid, src["sku_code"], src["product_name"], qty,
                   src.get("channel") or "", to_channel, src["id"], dst_id,
                   (note or "").strip(), now))
        c.commit()
    finally:
        c.close()
    return get_transfer(tid)


def get_transfer(transfer_id) -> dict:
    ensure_schema()
    c = db.conn()
    r = c.execute("SELECT * FROM inventory_transfers WHERE id=?",
                  (transfer_id,)).fetchone()
    c.close()
    if r is None:
        raise InventoryNotFound(f"调拨单不存在：{transfer_id}")
    return dict(r)


def list_transfers() -> dict:
    ensure_schema()
    c = db.conn()
    rows = c.execute("SELECT * FROM inventory_transfers ORDER BY created_at DESC").fetchall()
    channels = sorted({r[0] for r in c.execute(
        "SELECT DISTINCT channel FROM inventory_skus WHERE channel<>''").fetchall()})
    c.close()
    items = [dict(r) for r in rows]
    return {"items": items, "total": len(items), "channels": channels,
            "notice": ("当前仅一个渠道（或全部通用），调拨适用于多渠道分仓时在渠道间移动库存。"
                       if len(channels) < 1 else None),
            "generated_at": _now()}


def export_inventory_csv(query="", low_only=False, channel="") -> dict:
    import csv as _csv
    import io as _io
    data = list_inventory(query=query, low_only=low_only, channel=channel,
                          page=1, page_size=100)
    items = list(data["items"])
    page = 2
    while len(items) < data["total"]:
        more = list_inventory(query=query, low_only=low_only, channel=channel,
                              page=page, page_size=100)
        if not more["items"]:
            break
        items.extend(more["items"])
        page += 1
    buf = _io.StringIO()
    w = _csv.writer(buf)
    w.writerow(["SKU编码", "商品名", "规格", "渠道", "在手", "可用", "已占用",
                "在途", "预警阈值", "低库存", "可售天数", "近30日销量", "更新时间"])
    for i in items:
        w.writerow([i["sku_code"], i["product_name"], i["spec"], i.get("channel") or "通用",
                    i["on_hand"], i["available"], i["committed"], i["in_transit"],
                    i["alert_threshold"], "是" if i["low_stock"] else "否",
                    i["sellable_days"] if i["sellable_days"] is not None else "无销量数据",
                    i["sales_qty_30d"], i.get("updated_at") or ""])
    desc = "；".join(x for x in [f"关键词={query}" if query else "",
                                 "仅低库存" if low_only else "",
                                 f"渠道={channel}" if channel else ""] if x) or "全部 SKU"
    rec = customers_svc.record_export("inventory", "库存台账导出.csv",
                                      buf.getvalue(), len(items), desc)
    rec["notice"] = (f"已导出 {len(items)} 个 SKU" if items
                     else "当前筛选下无 SKU，已生成仅含表头的空文件（0 行）")
    return rec


def alerts() -> dict:
    # 全量扫描低库存（此前只看第一页 20 条，量级下会漏报；deep2-perf 发现，集成轮修复）。
    # list_inventory 单页上限 100，逐页拉全量 low_only 结果。
    items, page = [], 1
    while True:
        data = list_inventory(low_only=True, page=page, page_size=100)
        items.extend(data["items"])
        if page >= (data.get("total_pages") or 0) or not data["items"]:
            break
        page += 1
    items.sort(key=lambda x: (x["quantity"] - x["alert_threshold"], x["sku_code"]))
    return {"items": items, "total": len(items), "generated_at": _now(),
            "notice": (f"{len(items)} 个 SKU 低于或等于预警阈值，建议尽快补货。"
                       if items else "当前无低库存 SKU。")}


# ---------------------------------------------------------------- CSV 导入

def _decode(data) -> str:
    if isinstance(data, str):
        return data
    for enc in ("utf-8-sig", "gbk", "utf-8"):
        try:
            return data.decode(enc)
        except (UnicodeDecodeError, AttributeError):
            continue
    raise ValueError("CSV 编码不可识别（支持 UTF-8/GBK）")


def _resolve_mapping(headers, custom=None):
    custom = custom or {}
    header_set = {h.strip(): h for h in headers if h is not None}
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


def _row_hash(rec) -> str:
    key = "|".join(str(rec.get(k) if rec.get(k) is not None else "")
                   for k in ("sku_code", "product_name", "spec", "quantity",
                             "alert_threshold", "warehouse", "channel"))
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def import_inventory_csv(data, source="csv_import", mapping=None) -> dict:
    """导入库存 CSV：SKU 已存在则更新库存/阈值并写日志；内容哈希去重。"""
    ensure_schema()
    text = _decode(data)
    reader = csv.DictReader(io.StringIO(text))
    headers = reader.fieldnames or []
    resolved = _resolve_mapping(headers, mapping)
    report = {"source": source, "fields_mapped": resolved, "total_rows": 0,
              "imported": 0, "updated": 0, "deduped": 0, "failed": []}
    missing = [f for f in REQUIRED_FIELDS if f not in resolved]
    if missing:
        report["failed"].append({
            "line": 0,
            "reason": f"缺少必填列映射：{','.join(missing)}（表头：{headers}）"})
        return report

    rows = list(reader)
    if len(rows) > MAX_IMPORT_ROWS:
        raise ValueError(f"单次导入上限 {MAX_IMPORT_ROWS} 行")
    c = db.conn()
    try:
        for lineno, row in enumerate(rows, start=2):
            if row is None or all(v is None or str(v).strip() == ""
                                   for v in row.values()):
                continue
            report["total_rows"] += 1
            try:
                rec = {
                    "sku_code": str(row.get(resolved["sku_code"]) or "").strip(),
                    "product_name": str(row.get(resolved["product_name"]) or "").strip(),
                    "spec": (str(row.get(resolved["spec"]) or "").strip()
                             if "spec" in resolved else ""),
                    "quantity": _to_int(row.get(resolved["quantity"]), "库存数量"),
                    "alert_threshold": (_to_int(row.get(resolved["alert_threshold"]),
                                                "预警阈值")
                                        if "alert_threshold" in resolved
                                        and str(row.get(resolved["alert_threshold"]) or "").strip() != ""
                                        else 0),
                    "warehouse": (str(row.get(resolved["warehouse"]) or "").strip()
                                  if "warehouse" in resolved else ""),
                    "channel": (str(row.get(resolved["channel"]) or "").strip()
                                if "channel" in resolved else ""),
                }
                errs = _validate(rec["sku_code"], rec["product_name"],
                                 rec["quantity"], rec["alert_threshold"])
                if errs:
                    raise ValueError("；".join(errs))
            except ValueError as e:
                report["failed"].append({"line": lineno, "reason": str(e)})
                continue
            h = _row_hash(rec)
            seen = c.execute("SELECT 1 FROM inventory_import_hashes WHERE hash=?",
                             (h,)).fetchone()
            if seen:
                report["deduped"] += 1
                continue
            now = _now()
            prev = _get_by_code(c, rec["sku_code"], rec["channel"])
            if prev:
                c.execute(
                    "UPDATE inventory_skus SET product_name=?, spec=?, quantity=?,"
                    " alert_threshold=?, warehouse=?, source=?, updated_at=?"
                    " WHERE id=?",
                    (rec["product_name"], rec["spec"], rec["quantity"],
                     rec["alert_threshold"], rec["warehouse"], source, now,
                     prev["id"]))
                _write_log(c, prev, "import_update", prev["quantity"],
                           rec["quantity"], prev["alert_threshold"],
                           rec["alert_threshold"],
                           note=f"CSV 导入更新（{source}）", ref=h[:12])
                report["updated"] += 1
            else:
                sku = {"id": f"sku-{uuid.uuid4().hex[:10]}", **rec}
                c.execute(
                    "INSERT INTO inventory_skus VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (sku["id"], rec["sku_code"], rec["product_name"], rec["spec"],
                     rec["quantity"], rec["alert_threshold"], rec["warehouse"],
                     rec["channel"], source, now, now))
                _write_log(c, sku, "import_create", 0, rec["quantity"], 0,
                           rec["alert_threshold"],
                           note=f"CSV 导入新建（{source}）", ref=h[:12])
                report["imported"] += 1
            c.execute("INSERT OR IGNORE INTO inventory_import_hashes VALUES(?,?,?)",
                      (h, rec["sku_code"], now))
        c.commit()
    finally:
        c.close()
    return report


# ---------------------------------------------------------------- 发货扣减

def _norm_text(s):
    return re.sub(r"\s+", "", str(s or "")).lower()


class _SkuIndex:
    """SKU 匹配索引（deep2-perf）：预计算归一化编码/商品名，避免逐行全扫描。

    匹配语义与原 _match_sku 完全一致：编码精确优先；商品名精确其次；
    包含匹配按商品名长度降序（稳定序）取首个，ambiguous=命中数>1。
    """

    def __init__(self, skus):
        self.by_code = {}
        self.by_name = {}
        self.names = []  # (norm_name, sku)，按 -len 稳定排序
        for s in skus:
            code = _norm_text(s["sku_code"])
            if code and code not in self.by_code:
                self.by_code[code] = s
            name = _norm_text(s["product_name"])
            self.by_name.setdefault(name, []).append(s)
            if name:
                self.names.append((name, s))
        self.names.sort(key=lambda x: -len(x[0]))
        self._memo = {}

    def match(self, line):
        sku_code = _norm_text(line.get("sku_code"))
        product = _norm_text(line.get("product_name"))
        key = (sku_code, product)
        if key in self._memo:
            return self._memo[key]
        result = self._match(sku_code, product)
        self._memo[key] = result
        return result

    def _match(self, sku_code, product):
        if sku_code:
            s = self.by_code.get(sku_code)
            if s is not None:
                return s, "sku_code", False
        if product:
            exact = self.by_name.get(product)
            if exact:
                return exact[0], "product_exact", len(exact) > 1
            hits = [s for name, s in self.names
                    if name in product or product in name]
            if hits:
                return hits[0], "product_contains", len(hits) > 1
        return None, None, False


def _match_sku(line, skus):
    """匹配规则：SKU 编码精确（忽略大小写）优先；否则商品名包含。"""
    return _SkuIndex(skus).match(line)


def _collect_lines(order_id=None, shipment_id=None, items=None):
    """收集待扣减行。items 显式传入时用之（手动演练）；否则读发货记录。"""
    if items:
        lines = []
        for i, it in enumerate(items):
            lines.append({
                "shipment_ref": str(it.get("shipment_id") or shipment_id or "manual"),
                "order_id": str(it.get("order_id") or order_id or ""),
                "sku_code": str(it.get("sku_code") or "").strip(),
                "product_name": str(it.get("product_name") or "").strip(),
                "quantity": it.get("quantity") or 1,
                "line_index": i,
            })
        return True, lines, "manual_items"
    ready, ships, source = customers_svc.read_shipments()
    if not ready:
        return False, [], source
    lines = []
    for s in ships:
        if order_id and s["order_id"] != str(order_id):
            continue
        if shipment_id and s["id"] != str(shipment_id):
            continue
        for i, it in enumerate(s["items"] or []):
            lines.append({
                "shipment_ref": s["id"] or f"order:{s['order_id']}",
                "order_id": s["order_id"],
                "sku_code": it.get("sku_code", ""),
                "product_name": it.get("product_name", ""),
                "quantity": it.get("quantity") or 1,
                "line_index": i,
            })
    return True, lines, source


def deduct_by_order(order_id=None, shipment_id=None, items=None,
                    dry_run=False, note="发货扣减（手动触发）") -> dict:
    """手动触发发货扣减。默认不自动扣减；逐行幂等，返回扣减与未扣减清单。"""
    ensure_schema()
    ready, lines, source = _collect_lines(order_id, shipment_id, items)
    result = {"ready": ready, "source": source, "dry_run": bool(dry_run),
              "deducted": [], "unmatched": [], "already_deducted": [],
              "notice": None, "generated_at": _now()}
    if not ready:
        result["notice"] = ("订单模块未就绪：尚无发货记录可扣减。可先在订单域发货后"
                            "再手动触发，或传入 items 做扣减演练。")
        return result
    if not lines:
        result["notice"] = "未找到可扣减的发货行（发货记录为空或筛选无结果），库存未变动。"
        return result

    c = db.conn()
    try:
        skus = [dict(r) for r in c.execute(
            "SELECT * FROM inventory_skus ORDER BY sku_code").fetchall()]
        by_id = {s["id"]: s for s in skus}
        for line in lines:
            try:
                qty = _to_int(line["quantity"], "发货数量")
                if qty <= 0:
                    raise ValueError("发货数量必须大于 0")
            except ValueError as e:
                result["unmatched"].append({**line, "reason": str(e)})
                continue
            sku, match_type, ambiguous = _match_sku(line, skus)
            if sku is None:
                result["unmatched"].append({
                    **line,
                    "reason": "未匹配到 SKU：编码不存在且商品名无包含关系，请先在库存台账建该 SKU 后重试"})
                continue
            dedupe_key = hashlib.sha256(
                f"{line['shipment_ref']}|{line['order_id']}|{line['line_index']}"
                f"|{sku['sku_code']}|{qty}".encode("utf-8")).hexdigest()
            seen = c.execute(
                "SELECT id FROM inventory_deductions WHERE dedupe_key=?",
                (dedupe_key,)).fetchone()
            if seen:
                result["already_deducted"].append({
                    **line, "sku_code_matched": sku["sku_code"],
                    "match_type": match_type,
                    "reason": "该发货行已扣减过，跳过以免重复扣减"})
                continue
            current = by_id[sku["id"]]
            deducted = min(current["quantity"], qty)
            shortage = qty - deducted
            entry = {**line, "sku_id": sku["id"],
                     "sku_code_matched": sku["sku_code"],
                     "product_name_matched": sku["product_name"],
                     "match_type": match_type, "ambiguous": ambiguous,
                     "quantity_requested": qty, "deducted": deducted,
                     "shortage": shortage,
                     "quantity_before": current["quantity"],
                     "quantity_after": current["quantity"] - deducted}
            if not dry_run:
                now = _now()
                c.execute("UPDATE inventory_skus SET quantity=?, updated_at=?"
                          " WHERE id=?",
                          (entry["quantity_after"], now, sku["id"]))
                _write_log(c, current, "shipment_deduct", current["quantity"],
                           entry["quantity_after"],
                           current["alert_threshold"], current["alert_threshold"],
                           note=(f"{note}；订单 {line['order_id'] or '-'}，"
                                 f"发货 {line['shipment_ref']}，匹配 {match_type}"
                                 + (f"，缺口 {shortage}" if shortage else "")),
                           ref=dedupe_key[:12])
                c.execute(
                    "INSERT INTO inventory_deductions(dedupe_key,shipment_ref,"
                    "order_id,sku_id,sku_code,quantity,deducted,shortage,"
                    "detail_json,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (dedupe_key, line["shipment_ref"], line["order_id"],
                     sku["id"], sku["sku_code"], qty, deducted, shortage,
                     json.dumps(entry, ensure_ascii=False), now))
                current["quantity"] = entry["quantity_after"]
            result["deducted"].append(entry)
        if not dry_run:
            c.commit()
    finally:
        c.close()
    parts = [f"已扣减 {len(result['deducted'])} 行"]
    if result["already_deducted"]:
        parts.append(f"跳过已扣减 {len(result['already_deducted'])} 行")
    if result["unmatched"]:
        parts.append(f"未扣减 {len(result['unmatched'])} 行（见清单）")
    result["notice"] = "；".join(parts) + ("（演练模式，未实际变动库存）" if dry_run else "。")
    return result


def shipments_view(limit=500) -> dict:
    return customers_svc.shipments_view(limit)


# ---------------------------------------------------------------- 补货预测

def _parse_dt(value):
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def forecast(days=30, lead_time_days=7, review_days=7) -> dict:
    """基于订单销量的补货预测（Inventory Agent）。

    口径：近 days 天内订单（排除已取消/退款中/已退款）行项按 SKU 编码
    或商品名包含匹配到台账 SKU；渠道 SKU 仅计同渠道（订单 platform）
    销量，通用 SKU 计全部渠道。日均=销量/days；安全库存=日均×提前期；
    目标库存=日均×(提前期+复核期)；建议补货量=max(0, 目标库存-现有库存)；
    周转天数=现有库存/日均。订单数据缺失时明示缺什么，不编造数字。
    """
    import math
    from datetime import timedelta

    days = max(1, int(days))
    lead_time_days = max(0, int(lead_time_days))
    review_days = max(0, int(review_days))
    params = {"days": days, "lead_time_days": lead_time_days,
              "review_days": review_days}
    base = {"ready": False, "params": params, "items": [],
            "notice": None, "missing": [], "generated_at": _now(),
            "basis": ("销量口径：近 %d 天订单行项（排除已取消/退款中/已退款），"
                      "按 SKU 编码或商品名包含匹配台账；渠道 SKU 仅计同渠道订单。"
                      "安全库存=日均销量×提前期，建议补货量=目标库存（日均×"
                      "（提前期+复核期））-现有库存。" % days)}

    orders_ready, orders, _table = customers_svc.read_orders()
    if not orders_ready:
        base["missing"] = ["订单表（orders）尚未就绪：需订单域导入订单后才能按销量预测"]
        base["notice"] = "缺订单数据，无法预测：订单模块未就绪，暂无销量依据，不编造预测数字。"
        return base

    now = datetime.now(timezone.utc)
    window_start = now - timedelta(days=days)
    in_window = []
    for o in orders:
        if (o.get("status") or "") in ("cancelled", "refunding", "refunded"):
            continue
        dt = _parse_dt(o.get("created_at"))
        if dt is None or dt < window_start:
            continue
        in_window.append(o)
    if not in_window:
        base["missing"] = [f"近 {days} 天内无可计入的订单销量记录"
                           "（订单表已就绪，但窗口内无订单或订单均已取消/退款）"]
        base["notice"] = f"缺订单数据，无法预测：近 {days} 天无销量记录，不编造预测数字。"
        return base

    ensure_schema()
    c = db.conn()
    skus = [dict(r) for r in c.execute(
        "SELECT * FROM inventory_skus ORDER BY sku_code").fetchall()]
    c.close()

    sales_by_sku = {s["id"]: 0.0 for s in skus}
    unmatched_lines = 0
    unmatched_qty = 0.0
    indexes = {}
    for o in in_window:
        platform = o.get("platform") or ""
        if platform not in indexes:
            indexes[platform] = _SkuIndex(
                [s for s in skus if not s.get("channel") or s["channel"] == platform])
        index = indexes[platform]
        for line in o.get("items") or []:
            sku, _mt, _amb = index.match(line)
            qty = line.get("quantity") or 0
            try:
                qty = float(qty)
            except (TypeError, ValueError):
                qty = 0.0
            if sku is None:
                unmatched_lines += 1
                unmatched_qty += qty
                continue
            sales_by_sku[sku["id"]] += qty

    items = []
    for s in skus:
        sales = sales_by_sku[s["id"]]
        daily = round(sales / days, 3) if sales else 0.0
        if daily > 0:
            turnover = round(s["quantity"] / daily, 1)
            safety = math.ceil(daily * lead_time_days)
            target = math.ceil(daily * (lead_time_days + review_days))
            suggested = max(0, target - s["quantity"])
            stockout = (now + timedelta(days=turnover)).date().isoformat()
            if s["quantity"] <= safety:
                status = "需补货"
            elif turnover < (lead_time_days + review_days):
                status = "关注"
            else:
                status = "充足"
        else:
            turnover, safety, target, suggested, stockout = None, 0, 0, 0, None
            status = "无销量"
        items.append({
            "sku_id": s["id"], "sku_code": s["sku_code"],
            "product_name": s["product_name"], "spec": s["spec"],
            "channel": s.get("channel", ""), "quantity": s["quantity"],
            "alert_threshold": s["alert_threshold"],
            "sales_qty_window": sales, "daily_avg": daily,
            "turnover_days": turnover, "safety_stock": safety,
            "target_stock": target, "suggested_reorder_qty": suggested,
            "projected_stockout_date": stockout, "status": status,
        })
    order_rank = {"需补货": 0, "关注": 1, "充足": 2, "无销量": 3}
    items.sort(key=lambda x: (order_rank[x["status"]],
                              x["turnover_days"] if x["turnover_days"] is not None else 10 ** 9))
    base.update({
        "ready": True, "items": items,
        "order_count_window": len(in_window),
        "unmatched_sales_lines": unmatched_lines,
        "unmatched_sales_qty": unmatched_qty,
        "notice": (f"基于近 {days} 天 {len(in_window)} 单订单销量预测；"
                   f"{sum(1 for i in items if i['status'] == '需补货')} 个 SKU 需补货，"
                   f"{sum(1 for i in items if i['status'] == '关注')} 个需关注。"
                   + (f"另有 {unmatched_lines} 条销量行未匹配到台账 SKU（共 {unmatched_qty:g} 件），未计入预测。"
                      if unmatched_lines else "")),
    })
    return base


# ---------------------------------------------------------------- 供应商与采购

PURCHASE_STATUSES = {"draft": "草稿", "ordered": "已下单",
                     "received": "已到货", "cancelled": "已取消"}
_PURCHASE_TRANSITIONS = {"draft": {"ordered", "cancelled"},
                         "ordered": {"received", "cancelled"},
                         "received": set(), "cancelled": set()}


class SupplierNotFound(Exception):
    """供应商不存在。"""


class PurchaseNotFound(Exception):
    """采购单不存在。"""


def _supplier_row(r):
    return dict(r) if r else None


def create_supplier(name, contact="", categories="", payment_terms="", note=""):
    if not (name or "").strip():
        raise ValueError("供应商名称不能为空")
    ensure_schema()
    now = _now()
    sid = f"sup-{uuid.uuid4().hex[:10]}"
    c = db.conn()
    c.execute("INSERT INTO inventory_suppliers VALUES(?,?,?,?,?,?,?,?)",
              (sid, name.strip(), (contact or "").strip(),
               (categories or "").strip(), (payment_terms or "").strip(),
               (note or "").strip(), now, now))
    c.commit()
    c.close()
    return get_supplier(sid)


def get_supplier(supplier_id):
    ensure_schema()
    c = db.conn()
    r = c.execute("SELECT * FROM inventory_suppliers WHERE id=?",
                  (supplier_id,)).fetchone()
    c.close()
    if r is None:
        raise SupplierNotFound(f"供应商不存在：{supplier_id}")
    return _supplier_row(r)


def list_suppliers() -> dict:
    ensure_schema()
    c = db.conn()
    rows = c.execute("SELECT * FROM inventory_suppliers ORDER BY created_at").fetchall()
    counts = {}
    for r in c.execute("SELECT supplier_id, COUNT(*) n FROM inventory_purchases"
                       " GROUP BY supplier_id").fetchall():
        counts[r["supplier_id"]] = r["n"]
    c.close()
    items = []
    for r in rows:
        d = dict(r)
        d["purchase_count"] = counts.get(d["id"], 0)
        items.append(d)
    return {"items": items, "total": len(items), "generated_at": _now()}


def update_supplier(supplier_id, name=None, contact=None, categories=None,
                    payment_terms=None, note=None):
    cur = get_supplier(supplier_id)
    if name is not None and not name.strip():
        raise ValueError("供应商名称不能为空")
    c = db.conn()
    c.execute("UPDATE inventory_suppliers SET name=?, contact=?, categories=?,"
              " payment_terms=?, note=?, updated_at=? WHERE id=?",
              (name.strip() if name is not None else cur["name"],
               contact.strip() if contact is not None else cur["contact"],
               categories.strip() if categories is not None else cur["categories"],
               payment_terms.strip() if payment_terms is not None else cur["payment_terms"],
               note.strip() if note is not None else cur["note"],
               _now(), supplier_id))
    c.commit()
    c.close()
    return get_supplier(supplier_id)


def delete_supplier(supplier_id):
    get_supplier(supplier_id)
    c = db.conn()
    c.execute("DELETE FROM inventory_suppliers WHERE id=?", (supplier_id,))
    c.commit()
    c.close()
    return {"removed": True, "id": supplier_id,
            "note": "供应商档案已删除；历史采购单保留供应商名称快照"}


def _purchase_row(r):
    if r is None:
        return None
    d = dict(r)
    d["status_label"] = PURCHASE_STATUSES.get(d["status"], d["status"])
    return d


def create_purchase(sku_id, quantity, unit_price=None, supplier_id=None,
                    source="manual", note=""):
    sku = get_sku(sku_id)
    qty = quantity if isinstance(quantity, int) else _to_int(quantity, "采购数量")
    if qty <= 0:
        raise ValueError("采购数量必须大于 0")
    price = None
    if unit_price is not None and str(unit_price).strip() != "":
        try:
            price = float(unit_price)
        except (TypeError, ValueError):
            raise ValueError(f"单价必须是数字：{unit_price!r}")
        if price < 0:
            raise ValueError("单价不能为负")
    supplier_name = ""
    if supplier_id:
        supplier_name = get_supplier(supplier_id)["name"]
    ensure_schema()
    now = _now()
    pid = f"po-{uuid.uuid4().hex[:10]}"
    total = round(qty * price, 2) if price is not None else None
    c = db.conn()
    c.execute(
        "INSERT INTO inventory_purchases(id,supplier_id,supplier_name,sku_id,"
        "sku_code,product_name,quantity,unit_price,total_amount,status,source,"
        "note,stock_in_done,created_at,ordered_at,received_at,updated_at)"
        " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (pid, supplier_id or None, supplier_name, sku["id"], sku["sku_code"],
         sku["product_name"], qty, price, total, "draft", source,
         (note or "").strip(), 0, now, None, None, now))
    c.commit()
    c.close()
    return get_purchase(pid)


def get_purchase(purchase_id):
    ensure_schema()
    c = db.conn()
    r = c.execute("SELECT * FROM inventory_purchases WHERE id=?",
                  (purchase_id,)).fetchone()
    c.close()
    if r is None:
        raise PurchaseNotFound(f"采购单不存在：{purchase_id}")
    return _purchase_row(r)


def list_purchases(status="") -> dict:
    ensure_schema()
    c = db.conn()
    if status:
        rows = c.execute("SELECT * FROM inventory_purchases WHERE status=?"
                         " ORDER BY created_at DESC", (status,)).fetchall()
    else:
        rows = c.execute("SELECT * FROM inventory_purchases"
                         " ORDER BY created_at DESC").fetchall()
    c.close()
    items = [_purchase_row(r) for r in rows]
    return {"items": items, "total": len(items),
            "status_counts": {s: sum(1 for i in items if i["status"] == s)
                              for s in PURCHASE_STATUSES},
            "generated_at": _now()}


def update_purchase(purchase_id, status=None, supplier_id=None, quantity=None,
                    unit_price=None, note=None):
    """采购单更新与状态流转；到货（received）自动入库写库存流水，幂等。"""
    cur = get_purchase(purchase_id)
    ensure_schema()
    c = db.conn()
    try:
        new_supplier_id = cur["supplier_id"]
        new_supplier_name = cur["supplier_name"]
        if supplier_id is not None:
            if supplier_id:
                new_supplier_name = get_supplier(supplier_id)["name"]
                new_supplier_id = supplier_id
            else:
                new_supplier_id, new_supplier_name = None, ""
        new_qty = cur["quantity"]
        if quantity is not None:
            if cur["status"] not in ("draft",):
                raise ValueError("仅草稿状态可修改采购数量")
            new_qty = quantity if isinstance(quantity, int) else _to_int(quantity, "采购数量")
            if new_qty <= 0:
                raise ValueError("采购数量必须大于 0")
        new_price = cur["unit_price"]
        if unit_price is not None:
            try:
                new_price = float(unit_price)
            except (TypeError, ValueError):
                raise ValueError(f"单价必须是数字：{unit_price!r}")
            if new_price < 0:
                raise ValueError("单价不能为负")
        new_total = round(new_qty * new_price, 2) if new_price is not None else None
        new_note = note.strip() if note is not None else cur["note"]
        new_status = cur["status"]
        ordered_at, received_at = cur["ordered_at"], cur["received_at"]
        now = _now()
        if status is not None and status == cur["status"] and status == "received":
            raise InventoryConflict("采购单已到货入库，不可重复到货（库存未重复增加）")
        if status is not None and status != cur["status"]:
            if status not in PURCHASE_STATUSES:
                raise ValueError(f"采购状态不支持：{status}")
            if status not in _PURCHASE_TRANSITIONS[cur["status"]]:
                raise InventoryConflict(
                    f"采购单状态不可由「{PURCHASE_STATUSES[cur['status']]}」流转到"
                    f"「{PURCHASE_STATUSES[status]}」")
            if status == "ordered":
                if not new_supplier_id:
                    raise ValueError("下单前必须指定供应商")
                ordered_at = now
            if status == "received":
                received_at = now
            new_status = status
        c.execute(
            "UPDATE inventory_purchases SET supplier_id=?, supplier_name=?,"
            " quantity=?, unit_price=?, total_amount=?, status=?, note=?,"
            " ordered_at=?, received_at=?, updated_at=? WHERE id=?",
            (new_supplier_id, new_supplier_name, new_qty, new_price, new_total,
             new_status, new_note, ordered_at, received_at, now, purchase_id))
        if new_status == "received" and not cur["stock_in_done"]:
            sku_row = c.execute("SELECT * FROM inventory_skus WHERE id=?",
                                (cur["sku_id"],)).fetchone()
            if sku_row is None:
                raise InventoryNotFound(f"SKU 不存在：{cur['sku_id']}")
            sku = dict(sku_row)
            after = sku["quantity"] + new_qty
            c.execute("UPDATE inventory_skus SET quantity=?, updated_at=? WHERE id=?",
                      (after, now, sku["id"]))
            _write_log(c, sku, "purchase_receive", sku["quantity"], after,
                       sku["alert_threshold"], sku["alert_threshold"],
                       note=(f"采购到货入库：采购单 {purchase_id}，供应商 "
                             f"{new_supplier_name or '未指定'}，到货 {new_qty} 件"),
                       ref=purchase_id)
            c.execute("UPDATE inventory_purchases SET stock_in_done=1 WHERE id=?",
                      (purchase_id,))
        c.commit()
    finally:
        c.close()
    return get_purchase(purchase_id)


def create_purchase_draft_from_forecast(sku_id, quantity=None, supplier_id=None,
                                        unit_price=None, days=30,
                                        lead_time_days=7, review_days=7):
    """按补货预测一键生成采购单草稿。quantity 缺省用预测建议补货量。"""
    fc = forecast(days=days, lead_time_days=lead_time_days, review_days=review_days)
    if not fc["ready"]:
        raise ValueError(fc["notice"])
    entry = next((i for i in fc["items"] if i["sku_id"] == sku_id), None)
    if entry is None:
        raise InventoryNotFound(f"SKU 不存在：{sku_id}")
    qty = quantity if quantity is not None else entry["suggested_reorder_qty"]
    if not qty or int(qty) <= 0:
        raise ValueError(
            f"SKU {entry['sku_code']} 当前预测建议补货量为 0（状态：{entry['status']}），"
            "无需生成采购草稿；如确需采购请手工指定数量")
    return create_purchase(
        sku_id, int(qty), unit_price=unit_price, supplier_id=supplier_id,
        source="forecast",
        note=(f"补货预测生成：近 {days} 天销量 {entry['sales_qty_window']:g}，"
              f"日均 {entry['daily_avg']}，安全库存 {entry['safety_stock']}，"
              f"周转 {entry['turnover_days']} 天"))
