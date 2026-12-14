"""办公表格分析（deep2-office）：CSV/XLSX 清洗、透视、异常、图表建议。

XLSX 读取借 openpyxl（MIT）；CSV 用标准库。回填走站内既有导入路径
（订单 import_orders_csv / 库存 import_inventory_csv / 销售
import_sales_csv），且必须人工确认后才执行，分析本身零写入。
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import uuid
from collections import Counter
from datetime import datetime, timezone

from .. import db
from .office_core import ensure_office_schema

MAX_ROWS = 2000
_DATE_RE = re.compile(r"^\d{4}[-/]\d{1,2}[-/]\d{1,2}")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def parse_sheet(data: bytes, filename: str = "") -> dict:
    """解析 CSV/XLSX 字节 → {headers, rows(list[dict])}。失败抛 ValueError（中文）。"""
    if not data:
        raise ValueError("文件为空，请重新选择表格文件。")
    is_xlsx = data[:2] == b"PK" or filename.lower().endswith((".xlsx", ".xlsm"))
    if is_xlsx:
        try:
            from openpyxl import load_workbook
            wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
            ws = wb.active
            raw = list(ws.iter_rows(values_only=True))
        except Exception:
            raise ValueError("XLSX 文件无法解析，请确认文件未损坏后重试。")
        if not raw:
            raise ValueError("表格没有数据行。")
        headers = [str(h).strip() if h is not None else f"列{i+1}"
                   for i, h in enumerate(raw[0])]
        rows = []
        for r in raw[1:MAX_ROWS + 1]:
            rows.append({headers[i]: ("" if v is None else str(v).strip())
                         for i, v in enumerate(r) if i < len(headers)})
        return {"headers": headers, "rows": rows, "format": "xlsx"}
    text = None
    for enc in ("utf-8-sig", "utf-8", "gbk"):
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        raise ValueError("CSV 编码不可识别（支持 UTF-8/GBK），请转换编码后重试。")
    reader = csv.DictReader(io.StringIO(text))
    headers = [str(h).strip() for h in (reader.fieldnames or []) if h is not None]
    if not headers:
        raise ValueError("表格缺少表头行。")
    rows = []
    for raw_row in reader:
        rows.append({h: ("" if raw_row.get(h) is None else str(raw_row.get(h)).strip())
                     for h in headers})
        if len(rows) >= MAX_ROWS:
            break
    return {"headers": headers, "rows": rows, "format": "csv"}


def _to_num(value):
    if value is None:
        return None
    s = str(value).strip().replace(",", "").replace("¥", "").replace("￥", "").replace("%", "")
    if s in ("", "-", "—"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _quantile(sorted_vals, q):
    if not sorted_vals:
        return None
    pos = (len(sorted_vals) - 1) * q
    lo = int(pos)
    hi = min(lo + 1, len(sorted_vals) - 1)
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (pos - lo)


def analyze_sheet(headers: list, rows: list) -> dict:
    """清洗统计 + 透视 + 异常 + 图表建议（纯规则，零写入）。"""
    total = len(rows)
    empty_rows = sum(1 for r in rows if all(not str(v).strip() for v in r.values()))
    seen, dup_rows = set(), 0
    for r in rows:
        h = hashlib.md5(json.dumps(r, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        if h in seen:
            dup_rows += 1
        seen.add(h)
    columns = {}
    numeric_cols, cat_cols, date_cols = [], [], []
    for h in headers:
        vals = [str(r.get(h, "")).strip() for r in rows]
        missing = sum(1 for v in vals if v == "")
        nums = [n for n in (_to_num(v) for v in vals) if n is not None]
        distinct = len({v for v in vals if v != ""})
        is_num = bool(nums) and len(nums) >= max(1, (total - missing) * 0.8)
        is_date = bool(vals) and sum(1 for v in vals if _DATE_RE.match(v)) >= max(1, (total - missing) * 0.8)
        col = {"missing": missing, "missing_rate": round(missing / total, 4) if total else 0,
               "distinct": distinct, "numeric": is_num, "date_like": is_date}
        if is_num:
            svals = sorted(nums)
            col.update({"sum": round(sum(nums), 2), "avg": round(sum(nums) / len(nums), 2),
                        "min": svals[0], "max": svals[-1],
                        "q1": _quantile(svals, 0.25), "q3": _quantile(svals, 0.75)})
            numeric_cols.append(h)
        elif is_date:
            date_cols.append(h)
        elif distinct <= 50:
            cat_cols.append(h)
        columns[h] = col
    anomalies = []
    for h in numeric_cols:
        col = columns[h]
        if col["q1"] is None or col["q3"] is None:
            continue
        iqr = col["q3"] - col["q1"]
        lo, hi = col["q1"] - 1.5 * iqr, col["q3"] + 1.5 * iqr
        for i, r in enumerate(rows):
            n = _to_num(r.get(h))
            if n is None:
                continue
            if n < lo or n > hi:
                anomalies.append({"row": i + 2, "column": h, "value": n,
                                  "type": "outlier", "note": f"超出四分位距范围 [{lo:.2f}, {hi:.2f}]，请核对原始单据"})
            if n < 0 and any(k in h for k in ("金额", "数量", "库存", "价格", "销量")):
                anomalies.append({"row": i + 2, "column": h, "value": n,
                                  "type": "negative", "note": "金额/数量类字段为负数，请核对是否为退款或录入错误"})
    for h in headers:
        if columns[h]["missing_rate"] >= 0.3 and total:
            anomalies.append({"row": None, "column": h, "value": None, "type": "missing",
                              "note": f"缺失率 {columns[h]['missing_rate']:.0%}，回填前建议补齐或确认可空"})
    if dup_rows:
        anomalies.append({"row": None, "column": None, "value": dup_rows, "type": "duplicate",
                          "note": f"发现 {dup_rows} 行完全重复，回填时既有导入路径会按内容去重"})
    pivots = []
    for cat in cat_cols[:2]:
        for num in numeric_cols[:2]:
            agg: dict = {}
            for r in rows:
                key = str(r.get(cat, "")).strip() or "（空）"
                n = _to_num(r.get(num)) or 0
                agg[key] = agg.get(key, 0) + n
            pivots.append({"group_by": cat, "measure": num,
                           "rows": [{"key": k, "sum": round(v, 2)}
                                    for k, v in sorted(agg.items(), key=lambda x: -x[1])[:20]]})
    if date_cols and numeric_cols:
        agg = {}
        for r in rows:
            key = str(r.get(date_cols[0], ""))[:10]
            agg[key] = agg.get(key, 0) + (_to_num(r.get(numeric_cols[0])) or 0)
        pivots.append({"group_by": date_cols[0], "measure": numeric_cols[0],
                       "rows": [{"key": k, "sum": round(v, 2)} for k, v in sorted(agg.items())[:60]]})
    charts = []
    if cat_cols and numeric_cols:
        charts.append({"type": "bar", "x": cat_cols[0], "y": numeric_cols[0],
                       "reason": "分类维度对比数值大小，柱状图最易读"})
    if date_cols and numeric_cols:
        charts.append({"type": "line", "x": date_cols[0], "y": numeric_cols[0],
                       "reason": "时间序列趋势用折线图呈现变化"})
    if cat_cols and numeric_cols and columns[cat_cols[0]]["distinct"] <= 8:
        charts.append({"type": "pie", "x": cat_cols[0], "y": numeric_cols[0],
                       "reason": "类别不超过 8 个时可看占比构成"})
    cleaned = [r for r in rows if any(str(v).strip() for v in r.values())]
    return {"total_rows": total, "empty_rows": empty_rows, "duplicate_rows": dup_rows,
            "cleaned_rows": len(cleaned), "columns": columns,
            "numeric_columns": numeric_cols, "categorical_columns": cat_cols,
            "date_columns": date_cols, "pivots": pivots, "anomalies": anomalies[:100],
            "anomaly_count": len(anomalies), "chart_suggestions": charts,
            "mode": "rule", "mode_label": "规则版分析（清洗/透视/IQR 异常/图表建议均为确定性规则，非大模型推理）"}


def guess_sheet_kind(headers: list) -> str:
    text = " ".join(headers)
    if any(k in text for k in ("订单号", "订单编号", "交易单号")):
        return "orders"
    if any(k in text for k in ("SKU", "库存", "货品编码")):
        return "inventory"
    if any(k in text for k in ("销量", "销售额", "成交金额")):
        return "sales"
    if any(k in text for k in ("竞品", "对手", "链接", "url", "URL")):
        return "competitor"
    return "generic"


def save_sheet(filename: str, parsed: dict, analysis: dict) -> dict:
    ensure_office_schema()
    sheet_id = f"sheet-{uuid.uuid4().hex[:12]}"
    kind = guess_sheet_kind(parsed["headers"])
    cleaned = [r for r in parsed["rows"] if any(str(v).strip() for v in r.values())]
    c = db.conn()
    c.execute("INSERT INTO office_sheets VALUES(?,?,?,?,?,?,?,?,?)",
              (sheet_id, filename, kind, json.dumps(parsed["headers"], ensure_ascii=False),
               json.dumps(cleaned, ensure_ascii=False),
               json.dumps(analysis, ensure_ascii=False), "not_backfilled", None, _now()))
    c.commit()
    c.close()
    return {"id": sheet_id, "filename": filename, "sheet_kind": kind,
            "format": parsed["format"], "headers": parsed["headers"],
            "analysis": analysis, "backfill_status": "not_backfilled",
            "preview_rows": cleaned[:10]}


def get_sheet(sheet_id: str) -> dict | None:
    ensure_office_schema()
    c = db.conn()
    row = c.execute("SELECT id,filename,sheet_kind,headers_json,rows_json,analysis_json,"
                    "backfill_status,backfill_json,created_at FROM office_sheets WHERE id=?",
                    (sheet_id,)).fetchone()
    c.close()
    if not row:
        return None
    return {"id": row[0], "filename": row[1], "sheet_kind": row[2],
            "headers": json.loads(row[3]), "rows": json.loads(row[4]),
            "analysis": json.loads(row[5]), "backfill_status": row[6],
            "backfill": json.loads(row[7]) if row[7] else None, "created_at": row[8]}


def _rows_to_csv(headers: list, rows: list) -> str:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=headers)
    writer.writeheader()
    for r in rows:
        writer.writerow({h: r.get(h, "") for h in headers})
    return buf.getvalue()


def backfill_sheet(sheet_id: str, target: str = "") -> dict:
    """人工确认后的回填：走既有导入路径。target 缺省按 sheet_kind。"""
    sheet = get_sheet(sheet_id)
    if sheet is None:
        raise ValueError("表格不存在或已删除，请重新上传分析。")
    target = target or sheet["sheet_kind"]
    csv_text = _rows_to_csv(sheet["headers"], sheet["rows"])
    if target == "orders":
        from .orders import import_orders_csv
        result = import_orders_csv(csv_text, filename=sheet["filename"])
        path = "订单中心 import_orders_csv"
    elif target == "inventory":
        from .inventory import import_inventory_csv
        result = import_inventory_csv(csv_text, source="office_backfill")
        path = "库存台账 import_inventory_csv"
    elif target == "sales":
        from .sales import import_sales_csv
        result = import_sales_csv(csv_text, source="office_backfill")
        path = "销售记录 import_sales_csv"
    else:
        raise ValueError("该表格类型暂不支持自动回填（仅支持订单/库存/销售三类走既有导入路径），"
                         "请在对应域手工导入或调整表头后重试。")
    payload = {"target": target, "import_path": path, "result": result, "at": _now()}
    c = db.conn()
    c.execute("UPDATE office_sheets SET backfill_status=?, backfill_json=? WHERE id=?",
              ("backfilled", json.dumps(payload, ensure_ascii=False, default=str), sheet_id))
    c.commit()
    c.close()
    return payload
