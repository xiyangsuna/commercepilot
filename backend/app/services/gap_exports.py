"""导出中心（deep2-gap）：统一 CSV 导出任务与下载记录。

任务同步生成（单商家数据量级），但按任务模型落盘：状态、行数、筛选
条件、创建人、下载次数与时间齐全；下载走独立端点并回写记录。
数据源全部真实表（防御式读取）：orders / products / customers（聚合
视图）/ inventory_skus / tickets。无数据时生成仅表头 CSV 并明示 0 行。
"""
import csv
import io
import json
import uuid
from datetime import datetime, timezone

from .. import db
from . import perf_cache

KINDS = {
    "orders": "订单",
    "products": "商品",
    "customers": "客户",
    "inventory": "库存",
    "tickets": "客服工单",
}

MAX_ROWS = 5000


def _now():
    return datetime.now(timezone.utc).isoformat()


def ensure_gap_exports_schema():
    perf_cache.schema_once("gap_exports", _create_schema)


def _create_schema():
    c = db.conn()
    c.executescript("""
    CREATE TABLE IF NOT EXISTS gap_export_jobs(
        id TEXT PRIMARY KEY, kind TEXT, filename TEXT,
        filters_json TEXT, row_count INTEGER, csv_text TEXT,
        status TEXT, created_by TEXT, created_at TEXT,
        downloaded_at TEXT, download_count INTEGER DEFAULT 0);
    CREATE INDEX IF NOT EXISTS idx_gap_exports_created
        ON gap_export_jobs(created_at);
    """)
    c.commit()
    c.close()
    perf_cache.invalidate_table_set()


def _table_exists(c, name):
    return bool(c.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (name,)).fetchone())


def _to_csv(headers, rows):
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(headers)
    for r in rows:
        w.writerow(["" if v is None else v for v in r])
    return buf.getvalue()


def _export_orders(c, filters):
    if not _table_exists(c, "orders"):
        return ["订单号"], [], "订单台账尚未建立（未导入订单）"
    where, args = [], []
    if filters.get("platform"):
        where.append("platform=?")
        args.append(filters["platform"])
    if filters.get("status"):
        where.append("status=?")
        args.append(filters["status"])
    cond = (" WHERE " + " AND ".join(where)) if where else ""
    rows = c.execute(
        "SELECT platform,order_no,product_name,sku,quantity,amount,"
        "buyer_nick,ordered_at,status,province,city,settlement_amount "
        f"FROM orders{cond} ORDER BY ordered_at DESC LIMIT ?",
        (*args, MAX_ROWS)).fetchall()
    headers = ["渠道", "订单号", "商品名", "SKU", "数量", "金额", "买家",
               "下单时间", "状态", "省", "市", "结算金额"]
    return headers, [tuple(r) for r in rows], None


def _export_products(c, filters):
    if not _table_exists(c, "products"):
        return ["商品名"], [], "商品台账尚未建立（未建档商品）"
    where, args = [], []
    if filters.get("platform"):
        where.append("platform=?")
        args.append(filters["platform"])
    if filters.get("status"):
        where.append("status=?")
        args.append(filters["status"])
    cond = (" WHERE " + " AND ".join(where)) if where else ""
    rows = c.execute(
        "SELECT name,category,platform,price_cny,cost_cny,status,"
        f"lifecycle,url,created_at FROM products{cond} "
        "ORDER BY created_at DESC LIMIT ?", (*args, MAX_ROWS)).fetchall()
    headers = ["商品名", "类目", "渠道", "售价", "成本", "状态", "阶段",
               "链接", "创建时间"]
    return headers, [tuple(r) for r in rows], None


def _export_customers(c, filters):
    from .customers import list_customers
    data = list_customers(query=filters.get("q", ""), page=1,
                          page_size=200, sort="amount")
    headers = ["客户", "标签", "分群", "购买次数", "购买金额", "咨询次数",
               "最近下单", "风险"]
    rows = []
    for it in data.get("items", []):
        rows.append((it.get("label"), "、".join(it.get("tags") or []),
                     "、".join(it.get("segments") or []),
                     it.get("purchase_count"), it.get("purchase_amount"),
                     it.get("consultation_count"), it.get("last_order_at"),
                     it.get("risk_level")))
    note = data.get("notice")
    return headers, rows, note


def _export_inventory(c, filters):
    if not _table_exists(c, "inventory_skus"):
        return ["SKU"], [], "库存台账尚未建立（未导入 SKU）"
    cols = {r[1] for r in c.execute("PRAGMA table_info(inventory_skus)").fetchall()}
    pick = [x for x in ("sku_code", "product_name", "spec", "quantity",
                        "alert_threshold", "channel", "updated_at") if x in cols]
    rows = c.execute(
        f"SELECT {','.join(pick)} FROM inventory_skus "
        "ORDER BY quantity ASC LIMIT ?", (MAX_ROWS,)).fetchall()
    label = {"sku_code": "SKU", "product_name": "商品名", "spec": "规格",
             "quantity": "数量", "alert_threshold": "预警阈值",
             "channel": "渠道", "updated_at": "更新时间"}
    return [label[x] for x in pick], [tuple(r) for r in rows], None


def _export_tickets(c, filters):
    if not _table_exists(c, "tickets"):
        return ["工单号"], [], "暂无客服工单"
    headers = ["工单号", "状态", "主题", "创建时间"]
    rows = []
    for r in c.execute(
            "SELECT id,payload_json,created_at FROM tickets "
            "ORDER BY created_at DESC LIMIT ?", (MAX_ROWS,)).fetchall():
        try:
            t = json.loads(r["payload_json"] or "{}")
        except (ValueError, TypeError):
            t = {}
        if filters.get("status") and t.get("status") != filters["status"]:
            continue
        rows.append((r["id"], t.get("status"),
                     t.get("subject") or t.get("summary") or "",
                     t.get("created_at") or r["created_at"]))
    return headers, rows, None


_BUILDERS = {"orders": _export_orders, "products": _export_products,
             "customers": _export_customers, "inventory": _export_inventory,
             "tickets": _export_tickets}


def create_export(kind, filters=None, actor=""):
    if kind not in KINDS:
        raise ValueError(f"不支持的导出类型：{kind}（可选 {'、'.join(KINDS)}）")
    ensure_gap_exports_schema()
    # 先确保各域台账表就绪（新鲜库导出也要给完整表头，而非降级表头）
    if kind == "orders":
        from .orders import ensure_orders_schema
        ensure_orders_schema()
    elif kind == "inventory":
        from .inventory import ensure_schema as _inv_schema
        _inv_schema()
    filters = filters or {}
    c = db.conn()
    try:
        headers, rows, note = _BUILDERS[kind](c, filters)
        csv_text = _to_csv(headers, rows)
        job_id = f"exp-{uuid.uuid4().hex[:12]}"
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        filename = f"{kind}-{stamp}.csv"
        c.execute(
            "INSERT INTO gap_export_jobs(id,kind,filename,filters_json,"
            "row_count,csv_text,status,created_by,created_at,download_count) "
            "VALUES(?,?,?,?,?,?, 'done', ?,?,0)",
            (job_id, kind, filename, json.dumps(filters, ensure_ascii=False),
             len(rows), csv_text, actor, _now()))
        c.commit()
    finally:
        c.close()
    return {"id": job_id, "kind": kind, "kind_label": KINDS[kind],
            "filename": filename, "row_count": len(rows), "status": "done",
            "note": note or (f"已生成 {len(rows)} 行" if rows else
                             "当前筛选下无数据，已生成仅表头的 CSV")}


def _public(r):
    d = dict(r)
    d.pop("csv_text", None)
    d["kind_label"] = KINDS.get(d.get("kind"), d.get("kind"))
    try:
        d["filters"] = json.loads(d.pop("filters_json") or "{}")
    except (ValueError, TypeError):
        d["filters"] = {}
    return d


def list_exports(kind="", limit=50):
    ensure_gap_exports_schema()
    c = db.conn()
    try:
        cond, args = "", []
        if kind:
            cond, args = " WHERE kind=?", [kind]
        rows = c.execute(
            "SELECT id,kind,filename,filters_json,row_count,status,"
            "created_by,created_at,downloaded_at,download_count "
            f"FROM gap_export_jobs{cond} ORDER BY created_at DESC LIMIT ?",
            (*args, min(max(1, limit), 200))).fetchall()
    finally:
        c.close()
    items = [_public(r) for r in rows]
    notice = None
    if not items:
        notice = "暂无导出记录：选择数据类型发起导出后，任务与下载记录会出现在这里。"
    return {"items": items, "total": len(items), "notice": notice,
            "kinds": [{"value": k, "label": v} for k, v in KINDS.items()]}


def download_export(job_id):
    ensure_gap_exports_schema()
    c = db.conn()
    try:
        row = c.execute("SELECT * FROM gap_export_jobs WHERE id=?",
                        (job_id,)).fetchone()
        if row is None:
            raise ValueError("导出任务不存在")
        c.execute(
            "UPDATE gap_export_jobs SET downloaded_at=?, "
            "download_count=download_count+1 WHERE id=?", (_now(), job_id))
        c.commit()
        return {"filename": row["filename"], "csv_text": row["csv_text"] or ""}
    finally:
        c.close()


def delete_export(job_id):
    ensure_gap_exports_schema()
    c = db.conn()
    try:
        cur = c.execute("DELETE FROM gap_export_jobs WHERE id=?", (job_id,))
        c.commit()
    finally:
        c.close()
    if cur.rowcount == 0:
        raise ValueError("导出任务不存在")
    return {"deleted": job_id}
