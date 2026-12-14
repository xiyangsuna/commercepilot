"""数据导入向导（deep2-gap）：字段映射预览 + 错误行报告 + 确认提交。

三步：preview（解析 CSV、建议映射、预览映射后前 10 行、逐行校验
错误报告）→ 商家确认/调整映射 → commit（仅合法行入库，写批次记录）。
目标：products（商品建档）、orders（订单补录）、inventory（库存 SKU）。
提交复用各域既有服务函数（create_manual / create_order / create_sku），
不另写入库逻辑；校验规则与服务层一致，错误行给出中文原因。
"""
import csv
import io
import json
import uuid
from datetime import datetime, timezone

from .. import db
from . import perf_cache

MAX_ROWS = 2000
PREVIEW_ROWS = 10

# 目标字段定义：field -> (中文名, 必填, 列名别名)
TARGETS = {
    "products": {
        "label": "商品建档",
        "fields": {
            "name": ("商品名", True, ["商品名", "商品名称", "标题", "name", "title"]),
            "platform": ("渠道", False, ["渠道", "平台", "platform", "channel"]),
            "price_cny": ("售价", False, ["售价", "价格", "price", "price_cny"]),
            "cost_cny": ("成本", False, ["成本", "cost", "cost_cny"]),
            "category": ("类目", False, ["类目", "分类", "category"]),
            "url": ("链接", False, ["链接", "url", "商品链接"]),
            "stock": ("库存", False, ["库存", "stock", "数量"]),
        },
    },
    "orders": {
        "label": "订单补录",
        "fields": {
            "order_no": ("订单号", True, ["订单号", "order_no", "单号", "订单编号"]),
            "product_name": ("商品名", True, ["商品名", "商品名称", "product_name", "商品"]),
            "platform": ("渠道", False, ["渠道", "平台", "platform"]),
            "quantity": ("数量", True, ["数量", "quantity", "件数"]),
            "amount": ("金额", True, ["金额", "amount", "实付金额", "总价"]),
            "buyer_nick": ("买家", False, ["买家", "buyer", "buyer_nick", "买家昵称"]),
            "ordered_at": ("下单时间", False, ["下单时间", "ordered_at", "时间", "日期"]),
            "status": ("状态", False, ["状态", "status", "订单状态"]),
        },
    },
    "inventory": {
        "label": "库存 SKU",
        "fields": {
            "sku_code": ("SKU 编码", True, ["sku", "SKU", "sku_code", "编码", "货号"]),
            "product_name": ("商品名", True, ["商品名", "商品名称", "product_name", "商品"]),
            "spec": ("规格", False, ["规格", "spec", "型号"]),
            "quantity": ("数量", False, ["数量", "quantity", "库存", "库存数量"]),
            "alert_threshold": ("预警阈值", False, ["预警阈值", "阈值", "alert_threshold"]),
            "channel": ("渠道", False, ["渠道", "channel", "平台"]),
        },
    },
}


def _now():
    return datetime.now(timezone.utc).isoformat()


def ensure_gap_imports_schema():
    perf_cache.schema_once("gap_imports", _create_schema)


def _create_schema():
    c = db.conn()
    c.executescript("""
    CREATE TABLE IF NOT EXISTS gap_import_batches(
        id TEXT PRIMARY KEY, target TEXT, filename TEXT,
        total_rows INTEGER, valid_rows INTEGER, invalid_rows INTEGER,
        committed_rows INTEGER, mapping_json TEXT, errors_json TEXT,
        created_by TEXT, created_at TEXT);
    """)
    c.commit()
    c.close()
    perf_cache.invalidate_table_set()


def _parse_csv(csv_text):
    if not csv_text or not csv_text.strip():
        raise ValueError("CSV 内容为空，请先粘贴或上传 CSV")
    reader = csv.DictReader(io.StringIO(csv_text.lstrip("\ufeff")))
    if not reader.fieldnames:
        raise ValueError("CSV 缺少表头行")
    headers = [h.strip() for h in reader.fieldnames if h and h.strip()]
    rows = []
    for raw in reader:
        row = {(k or "").strip(): (v or "").strip()
               for k, v in raw.items() if k}
        if any(row.values()):
            rows.append(row)
        if len(rows) > MAX_ROWS:
            raise ValueError(f"单次导入最多 {MAX_ROWS} 行，请拆分后重试")
    return headers, rows


def suggest_mapping(target, headers):
    fields = TARGETS[target]["fields"]
    mapping = {}
    for field, (_label, _req, aliases) in fields.items():
        for h in headers:
            if h in aliases or h.lower() in [a.lower() for a in aliases]:
                mapping[field] = h
                break
    return mapping


def _validate_row(target, mapped):
    """返回错误原因列表（空=合法）。规则与各域服务层一致。"""
    errors = []
    fields = TARGETS[target]["fields"]
    for field, (label, required, _a) in fields.items():
        if required and not str(mapped.get(field) or "").strip():
            errors.append(f"缺必填字段「{label}」")
    def _num(field, label, allow_zero=True):
        v = mapped.get(field)
        if v in (None, ""):
            return
        try:
            n = float(v)
        except (TypeError, ValueError):
            errors.append(f"「{label}」不是数字：{v}")
            return
        if n < 0 or (not allow_zero and n == 0):
            errors.append(f"「{label}」必须{'大于 0' if not allow_zero else '不为负'}")
    if target == "products":
        _num("price_cny", "售价")
        _num("cost_cny", "成本")
        _num("stock", "库存")
    elif target == "orders":
        _num("quantity", "数量", allow_zero=False)
        _num("amount", "金额")
    elif target == "inventory":
        _num("quantity", "数量")
        _num("alert_threshold", "预警阈值")
    return errors


def _map_row(row, mapping):
    return {f: row.get(col, "") for f, col in mapping.items() if col}


def preview_import(target, csv_text, mapping=None):
    if target not in TARGETS:
        raise ValueError(f"不支持的导入目标：{target}")
    headers, rows = _parse_csv(csv_text)
    mapping = mapping or suggest_mapping(target, headers)
    fields = TARGETS[target]["fields"]
    preview, errors = [], []
    valid = 0
    for i, row in enumerate(rows, start=2):  # CSV 第 1 行是表头
        mapped = _map_row(row, mapping)
        errs = _validate_row(target, mapped)
        if errs:
            errors.append({"row": i, "errors": errs,
                           "raw": {k: row.get(k, "") for k in headers}})
        else:
            valid += 1
        if len(preview) < PREVIEW_ROWS:
            preview.append({"row": i, "mapped": mapped,
                            "errors": errs})
    unmapped_required = [fields[f][0] for f, (_l, req, _a) in fields.items()
                         if req and f not in mapping]
    return {
        "target": target, "target_label": TARGETS[target]["label"],
        "headers": headers, "mapping": mapping,
        "fields": [{"field": f, "label": l, "required": r}
                   for f, (l, r, _a) in fields.items()],
        "total_rows": len(rows), "valid_rows": valid,
        "invalid_rows": len(rows) - valid,
        "preview": preview, "errors": errors[:100],
        "unmapped_required": unmapped_required,
        "notice": ("有必填字段未映射，请先补齐映射再提交。"
                   if unmapped_required else None),
    }


def _commit_row(target, mapped):
    """单行入库；抛 ValueError 表示该行失败。"""
    if target == "products":
        from .products import create_manual
        payload = {"name": mapped.get("name"), "platform": mapped.get("platform") or "other",
                   "url": mapped.get("url", ""), "category": mapped.get("category", "")}
        for f in ("price_cny", "cost_cny"):
            if mapped.get(f):
                payload[f] = float(mapped[f])
        if mapped.get("stock"):
            payload["stock"] = int(float(mapped["stock"]))
        return create_manual(payload)
    if target == "orders":
        from .orders import create_order
        payload = {"order_no": mapped.get("order_no"),
                   "product_name": mapped.get("product_name"),
                   "platform": mapped.get("platform") or "manual",
                   "quantity": float(mapped["quantity"]),
                   "amount": float(mapped["amount"]),
                   "buyer_nick": mapped.get("buyer_nick", ""),
                   "ordered_at": mapped.get("ordered_at", ""),
                   "status": mapped.get("status") or "pending_ship"}
        return create_order(payload)
    if target == "inventory":
        from .inventory import create_sku
        return create_sku(
            sku_code=mapped.get("sku_code"),
            product_name=mapped.get("product_name"),
            spec=mapped.get("spec", ""),
            quantity=int(float(mapped["quantity"])) if mapped.get("quantity") else 0,
            alert_threshold=int(float(mapped["alert_threshold"]))
            if mapped.get("alert_threshold") else 0,
            channel=mapped.get("channel", ""))
    raise ValueError(f"不支持的导入目标：{target}")


def commit_import(target, csv_text, mapping=None, filename="", actor=""):
    if target not in TARGETS:
        raise ValueError(f"不支持的导入目标：{target}")
    ensure_gap_imports_schema()
    headers, rows = _parse_csv(csv_text)
    mapping = mapping or suggest_mapping(target, headers)
    fields = TARGETS[target]["fields"]
    missing = [fields[f][0] for f, (_l, req, _a) in fields.items()
               if req and f not in mapping]
    if missing:
        raise ValueError(f"必填字段未映射：{'、'.join(missing)}，请补齐映射后提交")
    committed, errors = 0, []
    valid = 0
    for i, row in enumerate(rows, start=2):
        mapped = _map_row(row, mapping)
        errs = _validate_row(target, mapped)
        if errs:
            errors.append({"row": i, "errors": errs})
            continue
        valid += 1
        try:
            _commit_row(target, mapped)
            committed += 1
        except Exception as e:  # 服务层业务错误转行级报告，不外抛堆栈
            errors.append({"row": i, "errors": [str(e)[:200]]})
    batch_id = f"imp-{uuid.uuid4().hex[:12]}"
    c = db.conn()
    try:
        c.execute(
            "INSERT INTO gap_import_batches(id,target,filename,total_rows,"
            "valid_rows,invalid_rows,committed_rows,mapping_json,"
            "errors_json,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (batch_id, target, filename or "粘贴导入", len(rows), valid,
             len(rows) - valid, committed,
             json.dumps(mapping, ensure_ascii=False),
             json.dumps(errors[:200], ensure_ascii=False), actor, _now()))
        c.commit()
    finally:
        c.close()
    return {"batch_id": batch_id, "target": target,
            "target_label": TARGETS[target]["label"],
            "total_rows": len(rows), "valid_rows": valid,
            "invalid_rows": len(rows) - valid, "committed_rows": committed,
            "failed_rows": valid - committed, "errors": errors[:100]}


def list_batches(limit=30):
    ensure_gap_imports_schema()
    c = db.conn()
    try:
        rows = c.execute(
            "SELECT * FROM gap_import_batches ORDER BY created_at DESC "
            "LIMIT ?", (min(max(1, limit), 100),)).fetchall()
    finally:
        c.close()
    items = []
    for r in rows:
        d = dict(r)
        d["target_label"] = TARGETS.get(d["target"], {}).get("label", d["target"])
        for k in ("mapping_json", "errors_json"):
            try:
                d[k[:-5]] = json.loads(d.pop(k) or ("{}" if k == "mapping_json" else "[]"))
            except (ValueError, TypeError):
                d[k[:-5]] = {} if k == "mapping_json" else []
        items.append(d)
    notice = None
    if not items:
        notice = "暂无导入批次：完成一次导入向导提交后，批次与错误报告会出现在这里。"
    return {"items": items, "total": len(items), "notice": notice,
            "targets": [{"value": k, "label": v["label"]}
                        for k, v in TARGETS.items()]}
