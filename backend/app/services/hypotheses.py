"""结论事后验证（数据分析，domain-p1）。

假设登记：选品/分析结论登记为可验证假设（来源类型/结论 id/商品/
结论内容/预期毛利率/预期销量/验证期限），事后用订单/销售数据对账。

接口（p1_router 挂载）：
    POST /api/hypotheses                    手工登记
    POST /api/hypotheses/sync-conclusions   自动登记（cases 结论 +
                                            review_predictions 预测，防御式）
    GET  /api/hypotheses                    列表+验证状态汇总
    POST /api/hypotheses/{id}/verify        对账验证
    GET  /api/reports/objects               报表对象库（聚合既有报表/运行/
                                            复盘结论/假设验证）

验证判定：销量达预期 80% 视为销量达标；实际毛利率不低于预期-5pp
视为毛利达标；有预期项全部达标→已验证成立；任一有数据项未达标→
已验证不成立；无实际数据或关键预期项无数据→数据不足并明示缺项，
不下成立/不成立结论。实际值口径：sales_records 按商品聚合（成本
覆盖明示），无销售时 orders 销量/金额兜底（毛利率不可算时明示）。
"""
import json
from datetime import datetime, timedelta, timezone

from .. import db

STATUSES = {"pending": "待验证", "verified_true": "已验证成立",
            "verified_false": "已验证不成立", "insufficient_data": "数据不足"}
SOURCE_TYPES = {"manual": "手工登记", "case": "分析结论", "prediction": "选品预测",
                "selection": "选品结论", "analysis": "深度分析"}


class HypothesisError(ValueError):
    pass


class HypothesisNotFound(HypothesisError):
    pass


def _now():
    return datetime.now(timezone.utc).isoformat()


def _today():
    return datetime.now(timezone.utc).date()


def ensure_hypotheses_schema():
    from . import perf_cache
    perf_cache.schema_once("hypotheses", _create_hypotheses_schema)


def _create_hypotheses_schema():
    c = db.conn()
    c.executescript("""
    CREATE TABLE IF NOT EXISTS hypotheses(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        source_type TEXT, source_id TEXT, product TEXT, conclusion TEXT,
        expected_margin_rate REAL, expected_units REAL,
        verify_deadline TEXT, status TEXT,
        actual_margin_rate REAL, actual_units REAL, actual_amount REAL,
        verification_json TEXT, created_at TEXT, verified_at TEXT,
        UNIQUE(source_type, source_id));
    CREATE INDEX IF NOT EXISTS idx_hypotheses_status ON hypotheses(status);
    """)
    c.commit()
    # M2：补 run_id/artifact_id/link_* 链接列（存量回填见 decision_records）
    try:
        from .. import decision_records
        decision_records.ensure_link_columns(c)
    except Exception:
        pass
    c.close()


def _table_exists(c, name) -> bool:
    return bool(c.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (name,)).fetchone())


def _public(row: dict) -> dict:
    d = dict(row)
    d["status_label"] = STATUSES.get(d.get("status"), d.get("status"))
    d["source_type_label"] = SOURCE_TYPES.get(d.get("source_type"),
                                              d.get("source_type"))
    deadline = d.get("verify_deadline") or ""
    d["overdue"] = bool(deadline and deadline < _today().isoformat()
                        and d.get("status") == "pending")
    try:
        d["verification"] = json.loads(d.pop("verification_json") or "null")
    except (ValueError, TypeError):
        d["verification"] = None
    return d


def create_hypothesis(product: str, conclusion: str,
                      expected_margin_rate=None, expected_units=None,
                      verify_deadline: str = "", source_type: str = "manual",
                      source_id: str = "") -> dict:
    ensure_hypotheses_schema()
    product = (product or "").strip()
    conclusion = (conclusion or "").strip()
    if not product:
        raise HypothesisError("假设登记需要商品名（对账按商品匹配销售数据）")
    if not conclusion:
        raise HypothesisError("假设登记需要结论内容")
    if expected_margin_rate is None and expected_units is None:
        raise HypothesisError("预期毛利率与预期销量至少填写一项，否则无法验证")
    if expected_margin_rate is not None and not (-1 <= float(expected_margin_rate) <= 1):
        raise HypothesisError("预期毛利率应为 -1 到 1 之间的小数（如 0.3 表示 30%）")
    if expected_units is not None and float(expected_units) <= 0:
        raise HypothesisError("预期销量必须大于 0")
    if not verify_deadline:
        verify_deadline = (_today() + timedelta(days=30)).isoformat()
    if source_type == "manual" and not source_id:
        source_id = f"manual-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S%f')}"
    c = db.conn()
    try:
        cur = c.execute(
            "INSERT INTO hypotheses(source_type,source_id,product,conclusion,"
            "expected_margin_rate,expected_units,verify_deadline,status,"
            "created_at) VALUES(?,?,?,?,?,?,?,?,?)",
            (source_type, str(source_id), product, conclusion,
             expected_margin_rate, expected_units, verify_deadline,
             "pending", _now()))
        c.commit()
        hid = cur.lastrowid
    except Exception as exc:
        if "UNIQUE" in str(exc):
            raise HypothesisError("该结论已登记为假设（来源+结论 id 唯一），请勿重复登记")
        raise
    finally:
        c.close()
    return get_hypothesis(hid)


def get_hypothesis(hypothesis_id: int) -> dict:
    ensure_hypotheses_schema()
    c = db.conn()
    row = c.execute("SELECT * FROM hypotheses WHERE id=?",
                    (hypothesis_id,)).fetchone()
    c.close()
    if not row:
        raise HypothesisNotFound("假设不存在或已被删除")
    return _public(dict(row))


def list_hypotheses(status="", limit=200) -> dict:
    ensure_hypotheses_schema()
    c = db.conn()
    if status:
        rows = c.execute(
            "SELECT * FROM hypotheses WHERE status=? ORDER BY id DESC",
            (status,)).fetchall()
    else:
        rows = c.execute(
            "SELECT * FROM hypotheses ORDER BY id DESC").fetchall()
    c.close()
    items = [_public(dict(r)) for r in rows]
    summary = {k: sum(1 for i in items if i["status"] == k) for k in STATUSES}
    summary["overdue_pending"] = sum(1 for i in items if i["overdue"])
    return {"items": items[:limit], "total": len(items), "summary": summary,
            "notice": ("暂无假设：可手工登记选品/分析结论，或点「同步结论」"
                       "自动登记既有分析结论与选品预测。" if not items else None)}


def _predicted_margin(pred: dict):
    """由选品预测参数推算预期毛利率（明示口径）：
    毛利率 = (售价 - 单位成本 - 运费 - 售价*费率) / 售价。"""
    price = pred.get("price")
    if not price or float(price) <= 0:
        return None, "预测无有效售价，毛利率不可推算"
    unit_cost = float(pred.get("unit_cost") or 0)
    shipping = float(pred.get("shipping") or 0)
    fee_rate = float(pred.get("fee_rate") or 0)
    margin = (float(price) - unit_cost - shipping - float(price) * fee_rate) / float(price)
    return round(margin, 4), "由预测参数推算：(售价-单位成本-运费-售价×费率)/售价"


def sync_conclusions() -> dict:
    """自动登记：cases 分析结论 + review_predictions 选品预测。防御式。"""
    ensure_hypotheses_schema()
    report = {"sources": [], "created": 0, "skipped_existing": 0,
              "skipped_invalid": 0, "new_ids": []}
    c = db.conn()
    try:
        # cases：分析结论沉淀（conclusion/verdict/confidence）
        if _table_exists(c, "cases"):
            rows = c.execute(
                "SELECT * FROM cases ORDER BY created_at DESC LIMIT 200").fetchall()
            created = skipped = invalid = 0
            for r in rows:
                d = dict(r)
                conclusion = (d.get("conclusion") or "").strip()
                product = (d.get("keyword") or "").strip()
                if not conclusion or not product:
                    invalid += 1
                    continue
                exists = c.execute(
                    "SELECT 1 FROM hypotheses WHERE source_type='case'"
                    " AND source_id=?", (str(d["id"]),)).fetchone()
                if exists:
                    skipped += 1
                    continue
                verdict_note = f"（分析判定：{d.get('verdict') or '未标注'}"
                if d.get("confidence") is not None:
                    verdict_note += f"，置信度 {float(d['confidence']):.0%}"
                verdict_note += "）"
                cur = c.execute(
                    "INSERT OR IGNORE INTO hypotheses(source_type,source_id,"
                    "product,conclusion,expected_margin_rate,expected_units,"
                    "verify_deadline,status,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                    ("case", str(d["id"]), product,
                     conclusion + verdict_note, None, None,
                     (_today() + timedelta(days=30)).isoformat(),
                     "pending", _now()))
                if cur.rowcount:
                    created += 1
                    report["new_ids"].append(cur.lastrowid)
                else:
                    skipped += 1
            report["sources"].append({
                "source": "cases", "label": "分析结论（cases）", "available": True,
                "scanned": len(rows), "created": created,
                "skipped_existing": skipped, "skipped_invalid": invalid,
                "note": "分析结论无结构化预期指标，登记后请补充预期毛利率/销量再验证"})
            report["created"] += created
            report["skipped_existing"] += skipped
            report["skipped_invalid"] += invalid
        else:
            report["sources"].append({
                "source": "cases", "label": "分析结论（cases）",
                "available": False, "scanned": 0, "created": 0,
                "skipped_existing": 0, "skipped_invalid": 0,
                "note": "cases 表不存在，跳过"})
        # review_predictions：选品预测（带结构化预期）
        if _table_exists(c, "review_predictions"):
            rows = c.execute(
                "SELECT * FROM review_predictions ORDER BY id DESC LIMIT 200").fetchall()
            created = skipped = invalid = 0
            for r in rows:
                d = dict(r)
                product = (d.get("product") or "").strip()
                if not product:
                    invalid += 1
                    continue
                margin, margin_basis = _predicted_margin(d)
                units = d.get("units")
                if margin is None and not units:
                    invalid += 1
                    continue
                exists = c.execute(
                    "SELECT 1 FROM hypotheses WHERE source_type='prediction'"
                    " AND source_id=?", (str(d["id"]),)).fetchone()
                if exists:
                    skipped += 1
                    continue
                conclusion = (f"选品预测：{product} 售价 {d.get('price')} 元、"
                              f"预测销量 {units} 件（{margin_basis}）")
                cur = c.execute(
                    "INSERT OR IGNORE INTO hypotheses(source_type,source_id,"
                    "product,conclusion,expected_margin_rate,expected_units,"
                    "verify_deadline,status,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                    ("prediction", str(d["id"]), product, conclusion,
                     margin, units,
                     (_today() + timedelta(days=30)).isoformat(),
                     "pending", _now()))
                if cur.rowcount:
                    created += 1
                    report["new_ids"].append(cur.lastrowid)
                else:
                    skipped += 1
            report["sources"].append({
                "source": "review_predictions", "label": "选品预测（review_predictions）",
                "available": True, "scanned": len(rows), "created": created,
                "skipped_existing": skipped, "skipped_invalid": invalid,
                "note": "预期毛利率由预测参数推算（售价/单位成本/运费/费率）"})
            report["created"] += created
            report["skipped_existing"] += skipped
            report["skipped_invalid"] += invalid
        else:
            report["sources"].append({
                "source": "review_predictions", "label": "选品预测（review_predictions）",
                "available": False, "scanned": 0, "created": 0,
                "skipped_existing": 0, "skipped_invalid": 0,
                "note": "review_predictions 表不存在，跳过"})
        c.commit()
    finally:
        c.close()
    return report


def update_expectations(hypothesis_id: int, expected_margin_rate=None,
                        expected_units=None, verify_deadline=None) -> dict:
    """补充/修正预期指标（自动登记的分析结论无结构化预期时用）。"""
    ensure_hypotheses_schema()
    hypo = get_hypothesis(hypothesis_id)
    sets, params = [], []
    if expected_margin_rate is not None:
        if not (-1 <= float(expected_margin_rate) <= 1):
            raise HypothesisError("预期毛利率应为 -1 到 1 之间的小数（如 0.3 表示 30%）")
        sets.append("expected_margin_rate=?")
        params.append(float(expected_margin_rate))
    if expected_units is not None:
        if float(expected_units) <= 0:
            raise HypothesisError("预期销量必须大于 0")
        sets.append("expected_units=?")
        params.append(float(expected_units))
    if verify_deadline:
        sets.append("verify_deadline=?")
        params.append(verify_deadline)
    if not sets:
        raise HypothesisError("没有可更新的预期字段（预期毛利率/预期销量/验证期限）")
    params.append(hypothesis_id)
    c = db.conn()
    c.execute(f"UPDATE hypotheses SET {', '.join(sets)} WHERE id=?", params)
    c.commit()
    c.close()
    return get_hypothesis(hypothesis_id)


def _actuals_from_sales(c, product: str):
    if not _table_exists(c, "sales_records"):
        return None
    rows = c.execute(
        "SELECT * FROM sales_records WHERE product LIKE ?",
        (f"%{product}%",)).fetchall()
    if not rows:
        return None
    rows = [dict(r) for r in rows]
    qty = sum(r["quantity"] or 0 for r in rows)
    amt = sum(r["amount"] or 0 for r in rows)
    refund = sum(r["refund_amount"] or 0 for r in rows)
    cost_rows = [r for r in rows if r["cost"] is not None]
    cost_total = sum(r["cost"] or 0 for r in cost_rows)
    net = amt - refund
    margin = None
    if cost_rows and net > 0:
        margin = round((net - cost_total) / net, 4)
    return {"basis": "sales_records 销售记录聚合（商品名模糊匹配）",
            "matched_records": len(rows), "units": round(qty, 2),
            "amount": round(amt, 2), "refund_amount": round(refund, 2),
            "cost_total": round(cost_total, 2) if cost_rows else None,
            "cost_coverage": round(len(cost_rows) / len(rows), 4),
            "margin_rate": margin,
            "margin_basis": ("实际毛利率=(金额-退款-成本)/(金额-退款)，成本仅覆盖行计入"
                             if margin is not None else
                             "成本数据缺失，毛利率不可算")}


def _actuals_from_orders(c, product: str):
    if not _table_exists(c, "orders"):
        return None
    rows = c.execute(
        "SELECT * FROM orders WHERE product_name LIKE ? AND status!='cancelled'",
        (f"%{product}%",)).fetchall()
    if not rows:
        return None
    rows = [dict(r) for r in rows]
    units = sum(r["quantity"] or 0 for r in rows
                if r["status"] not in ("refunded",))
    amt = sum(r["amount"] or 0 for r in rows if r["status"] not in ("refunded",))
    refunded = sum(r["amount"] or 0 for r in rows if r["status"] == "refunded")
    return {"basis": "orders 订单聚合兜底（sales 无数据时；已退款单不计销量/金额）",
            "matched_records": len(rows), "units": round(units, 2),
            "amount": round(amt, 2), "refund_amount": round(refunded, 2),
            "cost_total": None, "cost_coverage": 0.0, "margin_rate": None,
            "margin_basis": "订单无成本数据，毛利率不可算"}


def verify_hypothesis(hypothesis_id: int) -> dict:
    ensure_hypotheses_schema()
    hypo = get_hypothesis(hypothesis_id)
    c = db.conn()
    try:
        actuals = _actuals_from_sales(c, hypo["product"]) \
            or _actuals_from_orders(c, hypo["product"])
    finally:
        c.close()
    checks, missing = [], []
    expected_margin = hypo.get("expected_margin_rate")
    expected_units = hypo.get("expected_units")
    if expected_margin is None and expected_units is None:
        verification = {
            "status": "insufficient_data", "actuals": actuals,
            "checks": [], "missing": ["预期指标（该假设未登记预期毛利率/销量，请先补充预期再验证）"],
            "verified_at": _now()}
        _save_verification(hypothesis_id, verification)
        return get_hypothesis(hypothesis_id)
    if actuals is None:
        missing.append(f"销售/订单数据（商品「{hypo['product']}」无 sales_records 与 orders 记录）")
    else:
        if expected_units is not None:
            # 有匹配记录时销量为 0 也是实际数据（判未达标），不算数据不足
            passed = (actuals["units"] or 0) >= float(expected_units) * 0.8
            checks.append({
                "metric": "销量", "expected": float(expected_units),
                "actual": actuals["units"] or 0,
                "rule": "实际销量 ≥ 预期 80% 视为达标",
                "passed": bool(passed)})
        if expected_margin is not None:
            if actuals["margin_rate"] is not None:
                passed = actuals["margin_rate"] >= float(expected_margin) - 0.05
                checks.append({
                    "metric": "毛利率", "expected": float(expected_margin),
                    "actual": actuals["margin_rate"],
                    "rule": "实际毛利率 ≥ 预期-5 个百分点视为达标",
                    "passed": bool(passed)})
            else:
                missing.append("成本数据（无成本无法计算实际毛利率）")
    if not checks:
        status = "insufficient_data"
    elif missing and len(checks) < sum(
            1 for v in (expected_margin, expected_units) if v is not None):
        # 有预期项无数据：不下成立/不成立结论
        status = "insufficient_data"
    elif all(ch["passed"] for ch in checks):
        status = "verified_true"
    else:
        status = "verified_false"
    verification = {"status": status, "actuals": actuals, "checks": checks,
                    "missing": missing, "verified_at": _now(),
                    "deadline": hypo.get("verify_deadline"),
                    "overdue": hypo.get("overdue", False)}
    _save_verification(hypothesis_id, verification)
    return get_hypothesis(hypothesis_id)


def _save_verification(hypothesis_id, verification):
    actuals = verification.get("actuals") or {}
    c = db.conn()
    c.execute(
        "UPDATE hypotheses SET status=?, actual_margin_rate=?, actual_units=?,"
        " actual_amount=?, verification_json=?, verified_at=? WHERE id=?",
        (verification["status"], actuals.get("margin_rate"),
         actuals.get("units"), actuals.get("amount"),
         json.dumps(verification, ensure_ascii=False),
         verification["verified_at"], hypothesis_id))
    c.commit()
    c.close()


# ---------------------------------------------------------------- 报表对象库
def report_objects(limit: int = 100) -> dict:
    """聚合报表对象：reports 表、analysis_runs 已完成、复盘结论、假设验证。"""
    ensure_hypotheses_schema()
    c = db.conn()
    objects, sources = [], []
    try:
        # reports 表（日报/周报等落库报告）
        if _table_exists(c, "reports"):
            rows = c.execute(
                "SELECT id, kind, report_date, created_at FROM reports"
                " ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
            for r in rows:
                objects.append({
                    "object_id": f"report:{r['id']}", "type": "report",
                    "type_label": "经营报告", "title": f"{r['kind']} 报告（{r['report_date']}）",
                    "source": "reports", "created_at": r["created_at"],
                    "summary": f"报告类型 {r['kind']}，日期 {r['report_date']}"})
            sources.append({"source": "reports", "label": "经营报告（reports）",
                            "available": True, "count": len(rows)})
        else:
            sources.append({"source": "reports", "label": "经营报告（reports）",
                            "available": False, "count": 0,
                            "note": "reports 表不存在"})
        # analysis_runs 已完成分析
        if _table_exists(c, "analysis_runs"):
            rows = c.execute(
                "SELECT id, question, status, created_at FROM analysis_runs"
                " WHERE status IN ('completed','done','success')"
                " ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
            for r in rows:
                objects.append({
                    "object_id": f"analysis:{r['id']}", "type": "analysis",
                    "type_label": "分析报告", "title": (r["question"] or "分析运行")[:60],
                    "source": "analysis_runs", "created_at": r["created_at"],
                    "summary": f"分析运行 {r['id']}，状态 {r['status']}"})
            sources.append({"source": "analysis_runs", "label": "分析报告（analysis_runs 已完成）",
                            "available": True, "count": len(rows)})
        else:
            sources.append({"source": "analysis_runs", "label": "分析报告（analysis_runs）",
                            "available": False, "count": 0,
                            "note": "analysis_runs 表不存在"})
        # 复盘结论（review_conclusions，含周报沉淀结论）
        if _table_exists(c, "review_conclusions"):
            rows = c.execute(
                "SELECT id, title, status, created_at FROM review_conclusions"
                " ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
            for r in rows:
                objects.append({
                    "object_id": f"conclusion:{r['id']}", "type": "review_conclusion",
                    "type_label": "复盘结论", "title": (r["title"] or "复盘结论")[:60],
                    "source": "review_conclusions", "created_at": r["created_at"],
                    "summary": f"复盘结论状态 {r['status'] or '未标注'}"})
            sources.append({"source": "review_conclusions", "label": "复盘结论/周报沉淀（review_conclusions）",
                            "available": True, "count": len(rows)})
        else:
            sources.append({"source": "review_conclusions", "label": "复盘结论（review_conclusions）",
                            "available": False, "count": 0,
                            "note": "review_conclusions 表不存在"})
        # 假设验证记录
        rows = c.execute(
            "SELECT * FROM hypotheses WHERE verified_at IS NOT NULL"
            " ORDER BY verified_at DESC LIMIT ?", (limit,)).fetchall()
        for r in rows:
            d = dict(r)
            objects.append({
                "object_id": f"hypothesis:{d['id']}", "type": "hypothesis_verification",
                "type_label": "假设验证", "title": f"{d['product']}：{(d['conclusion'] or '')[:40]}",
                "source": "hypotheses", "created_at": d["verified_at"],
                "summary": (f"验证状态 {STATUSES.get(d['status'], d['status'])}；"
                            f"实际销量 {d['actual_units']}，实际毛利率 {d['actual_margin_rate']}")})
        sources.append({"source": "hypotheses", "label": "假设验证（hypotheses）",
                        "available": True, "count": len(rows)})
    finally:
        c.close()
    objects.sort(key=lambda o: o["created_at"] or "", reverse=True)
    return {"items": objects[:limit], "total": len(objects), "sources": sources,
            "notice": "报表对象库聚合既有报告/分析运行/复盘结论/假设验证，各源可用性见 sources。"}
