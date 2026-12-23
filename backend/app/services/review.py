"""经营复盘报表（企业级 P0-7）：结论命中率、品类毛利排行、客服周报。

诚实口径：无回填样本时命中率返回 null 并标注样本不足；无成本数据
时毛利标注不可算，不编造数字。
"""
from datetime import datetime, timedelta, timezone

from .. import db
from . import perf_cache
from ..cases import list_cases_with_outcomes
from .sales import list_sales, sales_summary


def hit_rate(cases=None) -> dict:
    """选品结论命中率：verdict=go 且已回填实际毛利的案例中毛利为正比例。

    cases 可传入已加载案例复用（deep2-perf）。"""
    if cases is None:
        cases = list_cases_with_outcomes()
    go_cases = [c for c in cases if c.get("verdict") == "go"]
    sampled = [c for c in go_cases
               if c.get("outcome") and
               c["outcome"].get("actual_gross_profit") is not None]
    hits = sum(1 for c in sampled
               if c["outcome"]["actual_gross_profit"] > 0)
    listed = sum(1 for c in go_cases
                 if c.get("outcome") and c["outcome"].get("listed"))
    if not sampled:
        return {"hit_rate": None, "sample_size": 0, "hits": 0,
                "go_cases": len(go_cases), "listed_cases": listed,
                "note": "样本不足：尚无 go 结论回填实际毛利，命中率不可算"}
    return {"hit_rate": round(hits / len(sampled), 4),
            "sample_size": len(sampled), "hits": hits,
            "go_cases": len(go_cases), "listed_cases": listed,
            "note": "命中=go 结论回填后实际毛利为正"}


def category_profit_ranking(rows=None) -> list:
    """品类毛利排行：按品类聚合销量/金额/退款率；毛利需成本数据。

    rows 可传入已加载销售行复用（deep2-perf）。"""
    if rows is None:
        rows = list_sales(limit=100000)
    by_cat = {}
    for r in rows:
        cat = r["category"] or "未分类"
        g = by_cat.setdefault(cat, {"category": cat, "quantity": 0.0,
            "amount": 0.0, "refund_amount": 0.0, "cost_total": 0.0,
            "cost_rows": 0, "records": 0})
        g["quantity"] += r["quantity"] or 0
        g["amount"] += r["amount"] or 0
        g["refund_amount"] += r["refund_amount"] or 0
        g["records"] += 1
        if r["cost"] is not None:
            # cost 语义：该行总成本（成本金额），非单件成本
            g["cost_total"] += r["cost"] or 0
            g["cost_rows"] += 1
    out = []
    for g in by_cat.values():
        computable = g["cost_rows"] > 0
        gross = round(g["amount"] - g["cost_total"] - g["refund_amount"], 2) \
            if computable else None
        out.append({
            "category": g["category"],
            "quantity": round(g["quantity"], 2),
            "amount": round(g["amount"], 2),
            "refund_amount": round(g["refund_amount"], 2),
            "refund_rate": round(g["refund_amount"] / g["amount"], 4)
            if g["amount"] else 0.0,
            "gross_profit": gross,
            "gross_margin_rate": round(gross / g["amount"], 4)
            if gross is not None and g["amount"] else None,
            "profit_computable": computable,
            "cost_coverage": round(g["cost_rows"] / g["records"], 4)
            if g["records"] else 0.0,
            "note": None if computable else "无成本数据，毛利不可算",
        })
    out.sort(key=lambda x: (x["gross_profit"] is None,
                            -(x["gross_profit"] or 0), -x["amount"]))
    return out


def _parse_ts(ts: str):
    try:
        return datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None


def support_weekly(days: int = 7) -> dict:
    """客服周报数据：近 N 天工单量、分类分布、响应时效、超时数。"""
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    tickets = []
    for t in db.list_tickets():
        ts = _parse_ts(t.get("created_at") or "")
        if ts is not None and ts >= cutoff:
            tickets.append(t)
    by_cat = {}
    for t in tickets:
        by_cat[t.get("category") or "unknown"] = \
            by_cat.get(t.get("category") or "unknown", 0) + 1
    vals = [t["first_response_minutes"] for t in tickets
            if t.get("first_response_minutes") is not None]
    return {
        "window_days": days,
        "total_tickets": len(tickets),
        "by_category": by_cat,
        "avg_first_response_minutes": round(sum(vals) / len(vals), 1)
        if vals else None,
        "timeout_count": sum(1 for v in vals if v > 60),
        "pending_approval": sum(1 for t in tickets
                                if t.get("status") == "pending_approval"),
        "approved": sum(1 for t in tickets if t.get("status") == "approved"),
        "demo_ticket_count": sum(1 for t in tickets if t.get("is_demo")),
    }


def review_report() -> dict:
    """复盘总报表：命中率 + 品类毛利排行 + 销售汇总 + 客服周报 + 案例回填概览。"""
    cases = list_cases_with_outcomes()
    with_outcome = [c for c in cases if c.get("outcome")]
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "hit_rate": hit_rate(cases=cases),
        "category_profit_ranking": category_profit_ranking(),
        "sales": sales_summary(),
        "support_weekly": support_weekly(),
        "cases": {
            "total": len(cases),
            "with_outcome": len(with_outcome),
            "pending_outcome": len(cases) - len(with_outcome),
            "recent_outcomes": [
                {"id": c["id"], "keyword": c["keyword"],
                 "verdict": c["verdict"], "outcome": c["outcome"]}
                for c in with_outcome[:10]],
        },
    }


# ================= 深度优化（模块 D）：四因素归因 / 类目复盘 / 结论沉淀 =================
import json as _json

from .sales import actuals_for_product


def _unit_profit(price, unit_cost, shipping, fee_rate, ad_rate,
                 return_rate, return_loss_rate):
    return price * (1 - fee_rate - ad_rate - return_rate * return_loss_rate) \
        - unit_cost - shipping


def profit_attribution(predicted: dict, actual: dict) -> dict:
    """利润偏差四因素归因（链式替代法，确定性公式）。

    模型：单位利润 = 价格×(1−扣点−广告占比−退货率×退货损失率)
    −单位成本−运费；总利润 = 销量×单位利润。替代顺序
    价格→销量→退货→广告；成本/运费/扣点差异计入
    other_residual。四因素+residual 之和恒等于总偏差。
    predicted/actual 字段：price, units, return_rate, ad_rate,
    unit_cost, shipping, fee_rate, return_loss_rate。
    """
    keys = ("price", "units", "return_rate", "ad_rate", "unit_cost")
    missing = [f"预测.{k}" for k in keys if predicted.get(k) is None] + \
              [f"实际.{k}" for k in keys if actual.get(k) is None]
    if missing:
        return {"computable": False, "missing": missing,
                "note": "关键参数缺失，归因不可算（不以假设值填充）"}
    p = {**{"shipping": 0.0, "fee_rate": 0.0, "return_loss_rate": 0.5},
         **predicted}
    a = {**{"shipping": p["shipping"], "fee_rate": p["fee_rate"],
            "return_loss_rate": p["return_loss_rate"]}, **actual}

    def total(price, units, ret, ad, cost, ship, fee):
        return units * _unit_profit(price, cost, ship, fee, ad, ret,
                                    p["return_loss_rate"])

    base = total(p["price"], p["units"], p["return_rate"], p["ad_rate"],
                 p["unit_cost"], p["shipping"], p["fee_rate"])
    s_price = total(a["price"], p["units"], p["return_rate"], p["ad_rate"],
                    p["unit_cost"], p["shipping"], p["fee_rate"])
    s_units = total(a["price"], a["units"], p["return_rate"], p["ad_rate"],
                    p["unit_cost"], p["shipping"], p["fee_rate"])
    s_ret = total(a["price"], a["units"], a["return_rate"], p["ad_rate"],
                  p["unit_cost"], p["shipping"], p["fee_rate"])
    s_ad = total(a["price"], a["units"], a["return_rate"], a["ad_rate"],
                 p["unit_cost"], p["shipping"], p["fee_rate"])
    actual_total = total(a["price"], a["units"], a["return_rate"], a["ad_rate"],
                         a["unit_cost"], a["shipping"], a["fee_rate"])
    variance = round(actual_total - base, 2)
    factors = {
        "price": round(s_price - base, 2),
        "volume": round(s_units - s_price, 2),
        "return": round(s_ret - s_units, 2),
        "ad": round(s_ad - s_ret, 2),
    }
    # 残差吸收舍入差，使四因素+残差与总偏差分毫不差
    factors["other_residual"] = round(
        variance - sum(factors.values()), 2)
    dominant = max(("price", "volume", "return", "ad"),
                   key=lambda k: abs(factors[k]))
    labels = {"price": "价格", "volume": "销量", "return": "退货", "ad": "广告"}
    return {
        "computable": True,
        "predicted_profit": round(base, 2),
        "actual_profit": round(actual_total, 2),
        "variance": variance,
        "variance_rate": round(variance / abs(base), 4) if base else None,
        "factors": factors,
        "factor_labels": {**labels, "other_residual": "成本/运费/扣点等其他"},
        "identity_check": round(sum(factors.values()) - variance, 2),
        "dominant_factor": dominant,
        "dominant_label": labels[dominant],
        "method": "链式替代法（价格→销量→退货→广告），四因素+其他残差=总偏差",
        "predicted": {k: p[k] for k in ("price", "units", "return_rate",
                                        "ad_rate", "unit_cost", "shipping",
                                        "fee_rate", "return_loss_rate")},
        "actual": {k: a[k] for k in ("price", "units", "return_rate",
                                     "ad_rate", "unit_cost", "shipping",
                                     "fee_rate", "return_loss_rate")},
    }


def ensure_prediction_schema():
    # deep2-perf：DDL 每库只跑一次
    perf_cache.schema_once("review_predictions", _create_prediction_schema)


def _create_prediction_schema():
    c = db.conn()
    c.execute("""
    CREATE TABLE IF NOT EXISTS review_predictions(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        product TEXT, category TEXT, case_id TEXT,
        price REAL, units REAL, return_rate REAL, ad_rate REAL,
        unit_cost REAL, shipping REAL, fee_rate REAL,
        return_loss_rate REAL, source TEXT, created_at TEXT)
    """)
    c.execute("""
    CREATE TABLE IF NOT EXISTS review_conclusions(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT, body TEXT, evidence_json TEXT, category TEXT,
        status TEXT, approved_by TEXT, playbook_id INTEGER,
        created_at TEXT, updated_at TEXT)
    """)
    c.commit()
    # M2：补 run_id/artifact_id/link_* 链接列（存量回填见 decision_records）
    try:
        from .. import decision_records
        decision_records.ensure_link_columns(c)
    except Exception:
        pass
    c.close()
    perf_cache.invalidate_table_set()


def record_prediction(product: str, price, units, return_rate, ad_rate,
                      unit_cost, category: str = "", case_id: str = "",
                      shipping=0.0, fee_rate=0.0, return_loss_rate=0.5,
                      source: str = "manual") -> dict:
    """登记选品预测参数（归因的预测侧）。"""
    if not (product or "").strip():
        raise ValueError("预测登记需要商品名")
    ensure_prediction_schema()
    c = db.conn()
    cur = c.execute(
        "INSERT INTO review_predictions(product,category,case_id,price,units,"
        "return_rate,ad_rate,unit_cost,shipping,fee_rate,return_loss_rate,"
        "source,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (product.strip(), category, case_id, price, units, return_rate,
         ad_rate, unit_cost, shipping, fee_rate, return_loss_rate, source,
         datetime.now(timezone.utc).isoformat()))
    rid = cur.lastrowid
    c.commit()
    c.close()
    return {"id": rid, "product": product.strip(), "category": category,
            "price": price, "units": units, "return_rate": return_rate,
            "ad_rate": ad_rate, "unit_cost": unit_cost}


def list_predictions(limit: int = 100) -> list:
    ensure_prediction_schema()
    c = db.conn()
    rows = c.execute("SELECT * FROM review_predictions ORDER BY id DESC LIMIT ?",
                     (limit,)).fetchall()
    c.close()
    return [dict(r) for r in rows]


def attribution_for_product(product: str, date_from: str = "",
                            date_to: str = "", predictions=None) -> dict:
    """按商品归因：预测取最近一条登记，实际由销售记录聚合。

    predictions 可传入已加载预测列表复用（deep2-perf，周报批量归因）。"""
    pool = predictions if predictions is not None else list_predictions(limit=500)
    preds = [p for p in pool if product in (p["product"] or "")]
    act = actuals_for_product(product, date_from, date_to)
    if not preds:
        return {"computable": False, "product": product,
                "missing": ["预测登记（review_predictions 无该商品记录）"]
                + act.get("missing", []),
                "actuals": act,
                "note": "先登记预测参数再做归因，不以假设值填充"}
    pred = preds[0]
    actual = {"price": act.get("avg_price"), "units": act.get("units"),
              "return_rate": act.get("return_rate"),
              "ad_rate": act.get("ad_rate"),
              "unit_cost": act.get("unit_cost")}
    result = profit_attribution(
        {"price": pred["price"], "units": pred["units"],
         "return_rate": pred["return_rate"], "ad_rate": pred["ad_rate"],
         "unit_cost": pred["unit_cost"], "shipping": pred["shipping"] or 0,
         "fee_rate": pred["fee_rate"] or 0,
         "return_loss_rate": pred["return_loss_rate"] if pred["return_loss_rate"] is not None else 0.5},
        actual)
    result.update({"product": product, "prediction_id": pred["id"],
                   "category": pred.get("category") or (act.get("categories") or [""])[0],
                   "actuals_detail": act})
    if not result["computable"]:
        result["missing"] = result.get("missing", []) + act.get("missing", [])
    return result


def _case_category(case: dict, product_category: dict):
    """go 案例→类目：outcome 商品在销售记录中的类目；其次关键词含类目词。"""
    outcome = case.get("outcome") or {}
    product = outcome.get("product") or ""
    for prod, cat in product_category.items():
        if product and (product in prod or prod in product):
            return cat
    keyword = case.get("keyword") or ""
    for cat in set(product_category.values()):
        if cat and cat in keyword:
            return cat
    return None


def category_review() -> dict:
    """类目维度复盘：命中率/毛利/退款率/预测偏差 + 强弱标注。"""
    rows = list_sales(limit=100000)
    ranking = {r["category"]: r for r in category_profit_ranking(rows=rows)}
    product_category = {}
    for r in rows:
        if r["product"] and r["category"]:
            product_category[r["product"]] = r["category"]
    cases = list_cases_with_outcomes()
    go_cases = [c for c in cases if c.get("verdict") == "go"]
    sampled = [c for c in go_cases if c.get("outcome")
               and c["outcome"].get("actual_gross_profit") is not None]
    per_cat_hits = {}
    unmapped = 0
    for c in sampled:
        cat = _case_category(c, product_category)
        if cat is None:
            unmapped += 1
            continue
        g = per_cat_hits.setdefault(cat, {"sampled": 0, "hits": 0})
        g["sampled"] += 1
        if c["outcome"]["actual_gross_profit"] > 0:
            g["hits"] += 1
    preds_by_cat = {}
    for p in list_predictions(limit=500):
        if p.get("category"):
            preds_by_cat.setdefault(p["category"], []).append(p)
    out = []
    for cat, r in ranking.items():
        h = per_cat_hits.get(cat, {"sampled": 0, "hits": 0})
        hit_rate = round(h["hits"] / h["sampled"], 4) if h["sampled"] else None
        deviation = None
        cat_preds = preds_by_cat.get(cat, [])
        if cat_preds and r["gross_profit"] is not None:
            pred_profit = sum(
                (p["units"] or 0) * _unit_profit(
                    p["price"] or 0, p["unit_cost"] or 0, p["shipping"] or 0,
                    p["fee_rate"] or 0, p["ad_rate"] or 0,
                    p["return_rate"] or 0,
                    p["return_loss_rate"] if p["return_loss_rate"] is not None else 0.5)
                for p in cat_preds)
            deviation = {
                "predicted_profit": round(pred_profit, 2),
                "actual_profit": r["gross_profit"],
                "variance": round(r["gross_profit"] - pred_profit, 2),
                "variance_rate": round((r["gross_profit"] - pred_profit) / abs(pred_profit), 4)
                if pred_profit else None,
                "prediction_count": len(cat_preds),
                "basis": "类目毛利（销售聚合）vs 该类目预测登记利润之和"}
        margin = r["gross_margin_rate"]
        if margin is not None and hit_rate is not None:
            strength = "强类目" if (margin >= 0.25 and hit_rate >= 0.5) else \
                ("弱类目" if (margin < 0.1 or hit_rate < 0.5) else "中性类目")
        elif margin is not None:
            strength = "强类目" if margin >= 0.25 else ("弱类目" if margin < 0.1 else "中性类目")
        else:
            strength = "不可判定（无成本数据）"
        out.append({**r, "hit_rate": hit_rate,
                    "hit_sample_size": h["sampled"], "hits": h["hits"],
                    "deviation": deviation, "strength": strength})
    out.sort(key=lambda x: (x["gross_profit"] is None,
                            -(x["gross_profit"] or 0)))
    return {"categories": out,
            "unmapped_cases": unmapped,
            "sampled_go_cases": len(sampled),
            "strength_rule": "强类目=毛利率≥25% 且命中率≥50%（命中率缺失时仅按毛利率）；弱类目=毛利率<10% 或命中率<50%；无成本数据不可判定",
            "note": "命中率按 outcome 商品映射销售类目，映射不到计入 unmapped_cases"}


def draft_conclusions() -> list:
    """由归因与类目复盘规则生成结论草稿（带证据数字，未写入）。"""
    drafts = []
    cat = category_review()
    for c in cat["categories"]:
        if c["strength"] == "强类目":
            drafts.append({
                "title": f"类目「{c['category']}」为强类目，可加码选品",
                "category": c["category"],
                "body": (f"类目 {c['category']} 毛利率 {c['gross_margin_rate']:.1%}、"
                         f"命中率 {c['hit_rate']}（样本 {c['hit_sample_size']}）、"
                         f"退款率 {c['refund_rate']:.1%}。后续同类目选品可优先，"
                         "但仍需逐个过样本门槛。"),
                "evidence": {"gross_margin_rate": c["gross_margin_rate"],
                             "hit_rate": c["hit_rate"],
                             "refund_rate": c["refund_rate"],
                             "gross_profit": c["gross_profit"]}})
        elif c["strength"] == "弱类目":
            drafts.append({
                "title": f"类目「{c['category']}」偏弱，新品先降优先级",
                "category": c["category"],
                "body": (f"类目 {c['category']} 毛利率 {c['gross_margin_rate']}、"
                         f"命中率 {c['hit_rate']}（样本 {c['hit_sample_size']}）、"
                         f"退款率 {c['refund_rate']:.1%}。新品进入前先复核成本与退货。"),
                "evidence": {"gross_margin_rate": c["gross_margin_rate"],
                             "hit_rate": c["hit_rate"],
                             "refund_rate": c["refund_rate"],
                             "gross_profit": c["gross_profit"]}})
    for p in list_predictions(limit=100):
        att = attribution_for_product(p["product"])
        if att.get("computable") and att["variance_rate"] is not None \
                and abs(att["variance_rate"]) >= 0.2:
            f = att["factors"]
            drafts.append({
                "title": f"「{p['product']}」利润偏差主因：{att['dominant_label']}",
                "category": att.get("category") or p.get("category") or "",
                "body": (f"商品 {p['product']} 预测利润 ¥{att['predicted_profit']}、"
                         f"实际 ¥{att['actual_profit']}，偏差 ¥{att['variance']}；"
                         f"四因素贡献 价格 {f['price']} / 销量 {f['volume']} / "
                         f"退货 {f['return']} / 广告 {f['ad']}，主导因素为"
                         f"{att['dominant_label']}。同类选品预测时上调该因素的保守估计。"),
                "evidence": {"variance": att["variance"], "factors": f,
                             "dominant_factor": att["dominant_factor"]}})
    return drafts


def approve_conclusion(title: str, body: str, approved: bool,
                       approved_by: str = "", category: str = "",
                       evidence: dict = None) -> dict:
    """批准并沉淀结论：approved=false 拒绝；true 时经现有
    knowledge.import_playbook 写入 playbook 并记录。"""
    ensure_prediction_schema()
    now = datetime.now(timezone.utc).isoformat()
    if not approved:
        c = db.conn()
        cur = c.execute(
            "INSERT INTO review_conclusions(title,body,evidence_json,category,"
            "status,approved_by,playbook_id,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?)",
            (title, body, _json.dumps(evidence or {}, ensure_ascii=False),
             category, "rejected", approved_by, None, now, now))
        rid = cur.lastrowid
        c.commit()
        c.close()
        return {"id": rid, "status": "rejected", "written": False,
                "note": "未批准，拒绝写入 playbook"}
    from . import knowledge as knowledge_svc
    text = f"{title}\n{body}"
    pb = knowledge_svc.import_playbook(text=text, scene="review",
                                       market="both")
    c = db.conn()
    cur = c.execute(
        "INSERT INTO review_conclusions(title,body,evidence_json,category,"
        "status,approved_by,playbook_id,created_at,updated_at) "
        "VALUES(?,?,?,?,?,?,?,?,?)",
        (title, body, _json.dumps(evidence or {}, ensure_ascii=False),
         category, "written", approved_by, pb.get("id"), now, now))
    rid = cur.lastrowid
    c.commit()
    c.close()
    return {"id": rid, "status": "written", "written": True,
            "playbook_id": pb.get("id"), "playbook_title": pb.get("title"),
            "note": "已写入 knowledge playbook，选品侧可经引用检索命中"}


def list_conclusions(limit: int = 50) -> list:
    ensure_prediction_schema()
    c = db.conn()
    rows = c.execute("SELECT * FROM review_conclusions ORDER BY id DESC LIMIT ?",
                     (limit,)).fetchall()
    c.close()
    out = []
    for r in rows:
        d = dict(r)
        try:
            d["evidence"] = _json.loads(d.pop("evidence_json") or "{}")
        except ValueError:
            d["evidence"] = {}
        out.append(d)
    return out


def playbook_references_for(keyword: str, limit: int = 5) -> dict:
    """选品侧引用通路：按关键词检索已沉淀 playbook（经 knowledge.search）。"""
    from . import knowledge as knowledge_svc
    hits = knowledge_svc.search(q=keyword, limit=limit)
    refs = [{"playbook_id": h.get("id"), "title": h.get("title"),
             "scene": h.get("scene"), "source_type": h.get("source_type"),
             "score": h.get("_score")} for h in hits]
    return {"keyword": keyword, "references": refs,
            "note": "引用通路：选品结论页可展示这些 playbook 作为历史复盘依据"}
