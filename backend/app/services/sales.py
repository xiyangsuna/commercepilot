"""销售数据导入（企业级 P0-7）：商家后台订单/销售 CSV → sales_records。

列名映射：内置淘宝/拼多多商家后台常见导出列名别名，调用方可传
自定义映射 {字段: 列名} 覆盖。内容哈希去重：重复导入同一文件或
重叠区间不产生重复行。坏行计入导入报告，不静默丢弃。
"""
import csv
import hashlib
import io
import json
import re
from datetime import datetime, timezone

from .. import db
from . import perf_cache

# 字段 -> 常见导出列名别名（淘宝/拼多多商家后台 + 通用英文）
FIELD_ALIASES = {
    "date": ["日期", "订单创建时间", "订单日期", "付款时间", "支付时间",
             "交易时间", "下单时间", "统计日期", "成交时间", "date"],
    "product": ["商品名称", "宝贝标题", "商品标题", "商品名", "商品",
                "SKU名称", "货品名称", "product", "title"],
    "category": ["品类", "类目", "商品类目", "一级类目", "类目名称", "category"],
    "quantity": ["销量", "购买数量", "销售数量", "数量", "件数", "成交件数",
                 "quantity", "qty"],
    "amount": ["金额", "实付金额", "订单金额", "销售额", "成交金额",
               "支付金额", "实收金额", "买家实付", "amount", "gmv"],
    "refund": ["退款金额", "退款", "退货金额", "退款总额", "refund"],
    # cost 语义为该行总成本（成本金额）；单件成本列请先在导出中汇总或用自定义映射指向总成本列
    "cost": ["成本", "商品成本", "采购成本", "成本金额", "总成本", "cost"],
    "order_id": ["订单号", "订单编号", "交易单号", "订单ID", "order_id"],
}

REQUIRED_FIELDS = ("date", "product", "quantity", "amount")


def _now():
    return datetime.now(timezone.utc).isoformat()


def ensure_sales_schema():
    # deep2-perf：DDL 每库只跑一次
    perf_cache.schema_once("sales", _create_sales_schema)


def _create_sales_schema():
    c = db.conn()
    c.execute("""
    CREATE TABLE IF NOT EXISTS sales_records(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        sale_date TEXT, product TEXT, category TEXT,
        quantity REAL, amount REAL, refund_amount REAL, cost REAL,
        order_id TEXT, source TEXT, dedupe_hash TEXT UNIQUE,
        raw_json TEXT, created_at TEXT)
    """)
    c.commit()
    c.close()
    perf_cache.invalidate_table_set()


def _resolve_mapping(headers: list, custom: dict = None) -> dict:
    """返回 {字段: 实际列名}。自定义映射优先，其次别名匹配。"""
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


def _clean_number(value, field: str):
    """数值清洗：去货币符号/千分位/空格；空值返回 None；不可解析抛 ValueError。"""
    if value is None:
        return None
    s = str(value).strip().replace(",", "").replace("，", "")
    s = re.sub(r"[¥￥$元\s]", "", s)
    if s in ("", "-", "—", "无"):
        return None
    try:
        return float(s)
    except ValueError:
        raise ValueError(f"{field} 不可解析: {value!r}")


def _parse_date(value) -> str:
    if value is None or str(value).strip() == "":
        raise ValueError("日期为空")
    s = str(value).strip()
    # 去掉时间部分
    s_date = re.split(r"[ T]", s)[0]
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d", "%Y%m%d"):
        try:
            return datetime.strptime(s_date, fmt).date().isoformat()
        except ValueError:
            continue
    raise ValueError(f"日期不可解析: {value!r}")


def _dedupe_hash(rec: dict) -> str:
    key = "|".join(str(rec.get(k) if rec.get(k) is not None else "")
                   for k in ("sale_date", "product", "quantity", "amount",
                             "refund_amount", "order_id"))
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def _decode(data) -> str:
    if isinstance(data, str):
        return data
    for enc in ("utf-8-sig", "gbk", "utf-8"):
        try:
            return data.decode(enc)
        except (UnicodeDecodeError, AttributeError):
            continue
    raise ValueError("CSV 编码不可识别（支持 UTF-8/GBK）")


def import_sales_csv(data, source: str = "manual", mapping: dict = None) -> dict:
    """导入销售 CSV。data 为 str 或 bytes。

    返回导入报告：{source, fields_mapped, total_rows, imported,
    deduped, failed: [{line, reason}]}。必填字段（日期/商品/销量/
    金额）缺列时整表失败并在报告中明示。
    """
    ensure_sales_schema()
    text = _decode(data)
    reader = csv.DictReader(io.StringIO(text))
    headers = reader.fieldnames or []
    resolved = _resolve_mapping(headers, mapping)
    report = {"source": source, "fields_mapped": resolved,
              "total_rows": 0, "imported": 0, "deduped": 0, "failed": []}
    missing = [f for f in REQUIRED_FIELDS if f not in resolved]
    if missing:
        report["failed"].append(
            {"line": 0, "reason": f"缺少必填列映射: {','.join(missing)}"
                                  f"（表头: {headers}）"})
        return report

    c = db.conn()
    try:
        for lineno, row in enumerate(reader, start=2):
            if row is None or all(
                    (v is None or str(v).strip() == "") for v in row.values()):
                continue
            report["total_rows"] += 1
            try:
                quantity = _clean_number(row.get(resolved["quantity"]), "销量")
                amount = _clean_number(row.get(resolved["amount"]), "金额")
                if quantity is None:
                    raise ValueError("销量为空")
                if amount is None:
                    raise ValueError("金额为空")
                rec = {
                    "sale_date": _parse_date(row.get(resolved["date"])),
                    "product": str(row.get(resolved["product"]) or "").strip(),
                    "category": (str(row.get(resolved["category"]) or "").strip()
                                 if "category" in resolved else ""),
                    "quantity": quantity,
                    "amount": amount,
                    "refund_amount": (_clean_number(
                        row.get(resolved["refund"]), "退款") or 0.0)
                    if "refund" in resolved else 0.0,
                    "cost": _clean_number(row.get(resolved["cost"]), "成本")
                    if "cost" in resolved else None,
                    "order_id": (str(row.get(resolved["order_id"]) or "").strip()
                                 if "order_id" in resolved else ""),
                }
                if not rec["product"]:
                    raise ValueError("商品名为空")
            except ValueError as e:
                report["failed"].append({"line": lineno, "reason": str(e)})
                continue
            rec["dedupe_hash"] = _dedupe_hash(rec)
            cur = c.execute(
                "INSERT OR IGNORE INTO sales_records"
                "(sale_date,product,category,quantity,amount,refund_amount,"
                "cost,order_id,source,dedupe_hash,raw_json,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (rec["sale_date"], rec["product"], rec["category"],
                 rec["quantity"], rec["amount"], rec["refund_amount"],
                 rec["cost"], rec["order_id"], source, rec["dedupe_hash"],
                 json.dumps(row, ensure_ascii=False, default=str), _now()))
            if cur.rowcount:
                report["imported"] += 1
            else:
                report["deduped"] += 1
        c.commit()
    finally:
        c.close()
    return report


def upsert_sales_from_order(platform: str, order_no: str, sale_date: str,
                            product: str, quantity: float, amount: float,
                            refund_amount: float = 0.0, category: str = "") -> dict:
    """订单桥接（domain-orders）：按平台+订单号派生 sales_records 行。

    桥接哈希以 order|平台|订单号 为键，与 CSV 内容哈希互不干扰：
    同一订单重复桥接只更新既有行（状态变化时退款金额随之更新），
    不产生重复销售行。既有 CSV 导入与汇总口径不变。
    """
    ensure_sales_schema()
    dedupe = hashlib.sha256(
        f"order|{platform}|{order_no}".encode("utf-8")).hexdigest()
    c = db.conn()
    exist = c.execute("SELECT id FROM sales_records WHERE dedupe_hash=?",
                      (dedupe,)).fetchone()
    if exist:
        c.execute(
            "UPDATE sales_records SET sale_date=?,product=?,category=?,quantity=?,"
            "amount=?,refund_amount=?,order_id=?,source='order_bridge' WHERE dedupe_hash=?",
            (sale_date, product, category, quantity, amount, refund_amount,
             order_no, dedupe))
        inserted = False
    else:
        c.execute(
            "INSERT INTO sales_records(sale_date,product,category,quantity,amount,"
            "refund_amount,cost,order_id,source,dedupe_hash,raw_json,created_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (sale_date, product, category, quantity, amount, refund_amount,
             None, order_no, "order_bridge", dedupe,
             json.dumps({"bridge": "order", "platform": platform,
                         "order_no": order_no}, ensure_ascii=False), _now()))
        inserted = True
    c.commit()
    c.close()
    return {"inserted": inserted, "order_no": order_no, "platform": platform}


def list_sales(date_from: str = "", date_to: str = "", limit: int = 500) -> list:
    ensure_sales_schema()
    rows = perf_cache.thread_conn().execute(
        "SELECT * FROM sales_records WHERE (?='' OR sale_date>=?) "
        "AND (?='' OR sale_date<=?) ORDER BY sale_date DESC, id DESC LIMIT ?",
        (date_from, date_from, date_to, date_to, limit)).fetchall()
    return [dict(r) for r in rows]


def sales_summary(date_from: str = "", date_to: str = "") -> dict:
    """销售汇总：总销量/金额/退款/退款率 + 商品 Top + 品类聚合。"""
    rows = list_sales(date_from, date_to, limit=100000)
    total_qty = sum(r["quantity"] or 0 for r in rows)
    total_amt = sum(r["amount"] or 0 for r in rows)
    total_refund = sum(r["refund_amount"] or 0 for r in rows)
    by_product, by_category = {}, {}
    for r in rows:
        p = by_product.setdefault(r["product"], {"product": r["product"],
            "quantity": 0.0, "amount": 0.0, "refund_amount": 0.0})
        p["quantity"] += r["quantity"] or 0
        p["amount"] += r["amount"] or 0
        p["refund_amount"] += r["refund_amount"] or 0
        cat = r["category"] or "未分类"
        g = by_category.setdefault(cat, {"category": cat, "quantity": 0.0,
            "amount": 0.0, "refund_amount": 0.0})
        g["quantity"] += r["quantity"] or 0
        g["amount"] += r["amount"] or 0
        g["refund_amount"] += r["refund_amount"] or 0
    for p in list(by_product.values()) + list(by_category.values()):
        p["quantity"] = round(p["quantity"], 2)
        p["amount"] = round(p["amount"], 2)
        p["refund_amount"] = round(p["refund_amount"], 2)
        p["refund_rate"] = round(p["refund_amount"] / p["amount"], 4) \
            if p["amount"] else 0.0
    return {
        "date_from": date_from or None, "date_to": date_to or None,
        "record_count": len(rows),
        "total_quantity": round(total_qty, 2),
        "total_amount": round(total_amt, 2),
        "total_refund": round(total_refund, 2),
        "refund_rate": round(total_refund / total_amt, 4) if total_amt else 0.0,
        "top_products": sorted(by_product.values(),
                               key=lambda x: -x["amount"])[:10],
        "by_category": sorted(by_category.values(),
                              key=lambda x: -x["amount"]),
    }


def product_sales(product: str) -> dict:
    """单商品销售汇总（outcome 回填核对用）：模糊包含匹配商品名。"""
    ensure_sales_schema()
    c = db.conn()
    rows = c.execute(
        "SELECT * FROM sales_records WHERE product LIKE ?",
        (f"%{product}%",)).fetchall()
    c.close()
    rows = [dict(r) for r in rows]
    return {
        "product_query": product,
        "matched_records": len(rows),
        "total_quantity": round(sum(r["quantity"] or 0 for r in rows), 2),
        "total_amount": round(sum(r["amount"] or 0 for r in rows), 2),
        "total_refund": round(sum(r["refund_amount"] or 0 for r in rows), 2),
        "first_sale_date": min((r["sale_date"] for r in rows), default=None),
        "last_sale_date": max((r["sale_date"] for r in rows), default=None),
    }


# ================= 深度优化（模块 D）：归因实际值聚合 + 广告支出登记 =================

def ensure_ad_spend_schema():
    # deep2-perf：DDL 每库只跑一次
    perf_cache.schema_once("ad_spend", _create_ad_spend_schema)


def _create_ad_spend_schema():
    c = db.conn()
    c.execute("""
    CREATE TABLE IF NOT EXISTS ad_spend_records(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        product TEXT, category TEXT, spend REAL,
        period_from TEXT, period_to TEXT, source TEXT, created_at TEXT)
    """)
    c.commit()
    c.close()


def record_ad_spend(product: str, spend: float, category: str = "",
                    period_from: str = "", period_to: str = "",
                    source: str = "manual") -> dict:
    """登记广告实际支出（归因广告因素实际值来源）。"""
    product = (product or "").strip()
    if not product:
        raise ValueError("广告支出登记需要商品名")
    if spend is None or float(spend) < 0:
        raise ValueError("广告支出不能为负")
    ensure_ad_spend_schema()
    c = db.conn()
    cur = c.execute(
        "INSERT INTO ad_spend_records(product,category,spend,period_from,"
        "period_to,source,created_at) VALUES(?,?,?,?,?,?,?)",
        (product, category, float(spend), period_from, period_to, source, _now()))
    rid = cur.lastrowid
    c.commit()
    c.close()
    return {"id": rid, "product": product, "spend": float(spend),
            "category": category, "source": source}


def ad_spend_for(product: str = "", category: str = "") -> dict:
    """按商品（模糊）或类目汇总广告支出；无记录返回 total=None 明示缺项。"""
    ensure_ad_spend_schema()
    c = db.conn()
    if product:
        rows = c.execute("SELECT * FROM ad_spend_records WHERE product LIKE ?",
                         (f"%{product}%",)).fetchall()
    elif category:
        rows = c.execute("SELECT * FROM ad_spend_records WHERE category=?",
                         (category,)).fetchall()
    else:
        rows = c.execute("SELECT * FROM ad_spend_records").fetchall()
    c.close()
    rows = [dict(r) for r in rows]
    return {"total": round(sum(r["spend"] or 0 for r in rows), 2) if rows else None,
            "records": len(rows), "items": rows}


def actuals_for_product(product: str, date_from: str = "",
                        date_to: str = "") -> dict:
    """归因实际值：由 sales_records 聚合单商品销量/均价/退款率/单位成本。

    口径：均价=金额/销量；退款率=退款金额/金额（金额口径，与
    预测 return_rate 的件数口径近似，归因结果中明示）；单位
    成本=总成本/销量（仅有成本的行计入，无成本行明示缺项）。
    广告占比=广告支出/金额（无广告登记时为 None）。
    """
    ensure_sales_schema()
    c = db.conn()
    rows = c.execute(
        "SELECT * FROM sales_records WHERE product LIKE ? "
        "AND (?='' OR sale_date>=?) AND (?='' OR sale_date<=?)",
        (f"%{product}%", date_from, date_from, date_to, date_to)).fetchall()
    c.close()
    rows = [dict(r) for r in rows]
    missing = []
    if not rows:
        return {"product_query": product, "matched_records": 0,
                "missing": ["销售记录（该商品无 sales_records）"]}
    qty = sum(r["quantity"] or 0 for r in rows)
    amt = sum(r["amount"] or 0 for r in rows)
    refund = sum(r["refund_amount"] or 0 for r in rows)
    cost_rows = [r for r in rows if r["cost"] is not None]
    cost_total = sum(r["cost"] or 0 for r in cost_rows)
    cost_qty = sum(r["quantity"] or 0 for r in cost_rows)
    categories = sorted({r["category"] for r in rows if r["category"]})
    ad = ad_spend_for(product=product)
    if not cost_rows:
        missing.append("成本（sales_records 无成本列数据，单位成本不可算）")
    if ad["total"] is None:
        missing.append("广告支出（未登记 ad_spend_records）")
    if qty <= 0:
        missing.append("销量（聚合销量为 0）")
    return {
        "product_query": product, "matched_records": len(rows),
        "categories": categories,
        "units": round(qty, 2),
        "revenue": round(amt, 2),
        "avg_price": round(amt / qty, 4) if qty else None,
        "refund_amount": round(refund, 2),
        "return_rate": round(refund / amt, 4) if amt else None,
        "return_rate_basis": "金额口径（退款金额/成交金额）",
        "unit_cost": round(cost_total / cost_qty, 4) if cost_qty else None,
        "cost_coverage": round(len(cost_rows) / len(rows), 4),
        "ad_spend": ad["total"],
        "ad_rate": round(ad["total"] / amt, 4) if (ad["total"] is not None and amt) else None,
        "first_sale_date": min(r["sale_date"] for r in rows),
        "last_sale_date": max(r["sale_date"] for r in rows),
        "missing": missing,
    }
