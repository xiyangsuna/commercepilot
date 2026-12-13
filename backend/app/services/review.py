"""经营复盘报表（企业级 P0-7）：结论命中率、品类毛利排行、客服周报。

诚实口径：无回填样本时命中率返回 null 并标注样本不足；无成本数据
时毛利标注不可算，不编造数字。
"""
from datetime import datetime, timedelta, timezone

from .. import db
from ..cases import list_cases_with_outcomes
from .sales import list_sales, sales_summary


def hit_rate() -> dict:
    """选品结论命中率：verdict=go 且已回填实际毛利的案例中毛利为正比例。"""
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


def category_profit_ranking() -> list:
    """品类毛利排行：按品类聚合销量/金额/退款率；毛利需成本数据。"""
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
        "hit_rate": hit_rate(),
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
