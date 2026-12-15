"""办公能力包核心（deep2-office）：表结构、站内数据快照、报告构建。

口径：所有数字来自站内既有服务（sales/orders/products/inventory/
customers/review/selection），本模块只聚合与排版，不产生新口径；
数据为空时明示缺项，不编造。无 LLM key 时报告为模板化规则版，
在报告元信息中诚实标注 mode。
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone

from .. import db


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _today() -> str:
    return datetime.now(timezone.utc).date().isoformat()


# ---------------------------------------------------------------- 表结构
def ensure_office_schema() -> None:
    from . import perf_cache
    perf_cache.schema_once("office_core", _create_office_schema)


def _create_office_schema() -> None:
    c = db.conn()
    c.executescript("""
    CREATE TABLE IF NOT EXISTS office_reports(
        id TEXT PRIMARY KEY, kind TEXT, title TEXT, payload_json TEXT,
        markdown TEXT, created_at TEXT);
    CREATE TABLE IF NOT EXISTS office_decks(
        id TEXT PRIMARY KEY, report_id TEXT, title TEXT, outline_json TEXT,
        created_at TEXT);
    CREATE TABLE IF NOT EXISTS office_sheets(
        id TEXT PRIMARY KEY, filename TEXT, sheet_kind TEXT, headers_json TEXT,
        rows_json TEXT, analysis_json TEXT, backfill_status TEXT,
        backfill_json TEXT, created_at TEXT);
    CREATE TABLE IF NOT EXISTS office_minutes(
        id TEXT PRIMARY KEY, title TEXT, source_text TEXT, result_json TEXT,
        created_at TEXT);
    CREATE TABLE IF NOT EXISTS office_actions(
        id TEXT PRIMARY KEY, title TEXT, owner TEXT, due TEXT, source TEXT,
        status TEXT, created_at TEXT, done_at TEXT);
    CREATE TABLE IF NOT EXISTS office_outputs(
        id TEXT PRIMARY KEY, task_kind TEXT, title TEXT, content TEXT,
        run_id TEXT, status TEXT, detail_json TEXT, created_at TEXT,
        decided_at TEXT, decided_by TEXT);
    """)
    c.commit()
    c.close()


# ---------------------------------------------------------------- 数据快照
def data_snapshot(days: int = 7) -> dict:
    """站内真实数据快照（报告/问答/任务共用同一口径）。"""
    now = datetime.now(timezone.utc)
    date_from = (now - timedelta(days=days)).date().isoformat()
    date_to = now.date().isoformat()
    snap: dict = {"generated_at": _now(), "window_days": days,
                  "date_from": date_from, "date_to": date_to, "domains": {}}
    try:
        from .sales import sales_summary
        snap["domains"]["sales"] = {"ok": True, "source": "销售记录（sales_records）",
                                    "data": sales_summary(date_from, date_to)}
    except Exception as e:  # 域失败明示，不拖垮整包
        snap["domains"]["sales"] = {"ok": False, "source": "销售记录（sales_records）",
                                    "error": f"读取失败：{type(e).__name__}"}
    try:
        from .orders import list_orders
        o = list_orders(date_from=date_from, date_to=date_to, limit=1)
        snap["domains"]["orders"] = {"ok": True, "source": "订单中心（orders）",
                                     "data": o.get("summary") or {}}
    except Exception as e:
        snap["domains"]["orders"] = {"ok": False, "source": "订单中心（orders）",
                                     "error": f"读取失败：{type(e).__name__}"}
    try:
        from .products import list_products
        p = list_products()
        snap["domains"]["products"] = {"ok": True, "source": "商品中心（products）",
                                       "data": {"total": p.get("total"),
                                                "total_all": p.get("total_all"),
                                                "summary": p.get("summary") or {}}}
    except Exception as e:
        snap["domains"]["products"] = {"ok": False, "source": "商品中心（products）",
                                       "error": f"读取失败：{type(e).__name__}"}
    try:
        from .inventory import list_inventory
        inv = list_inventory(page=1, page_size=1)
        snap["domains"]["inventory"] = {"ok": True, "source": "库存台账（inventory_skus）",
                                        "data": {"total_skus": inv.get("total"),
                                                 "total_quantity": inv.get("total_quantity"),
                                                 "low_stock_count": inv.get("low_stock_count")}}
    except Exception as e:
        snap["domains"]["inventory"] = {"ok": False, "source": "库存台账（inventory_skus）",
                                        "error": f"读取失败：{type(e).__name__}"}
    try:
        from .customers import list_customers
        cu = list_customers(page=1, page_size=1)
        snap["domains"]["customers"] = {"ok": True, "source": "客户中心（订单买家+工单聚合）",
                                        "data": {"total": cu.get("total"),
                                                 "segment_counts": cu.get("segment_counts") or {}}}
    except Exception as e:
        snap["domains"]["customers"] = {"ok": False, "source": "客户中心",
                                        "error": f"读取失败：{type(e).__name__}"}
    try:
        from . import review as review_svc
        snap["domains"]["review"] = {"ok": True, "source": "经营复盘（预测案例+客服周报）",
                                     "data": {"hit_rate": review_svc.hit_rate(),
                                              "support_weekly": review_svc.support_weekly(days)}}
    except Exception as e:
        snap["domains"]["review"] = {"ok": False, "source": "经营复盘",
                                     "error": f"读取失败：{type(e).__name__}"}
    return snap


def _money(v) -> str:
    try:
        return f"¥{float(v):,.2f}"
    except (TypeError, ValueError):
        return "不可算"


def _pct(v) -> str:
    try:
        return f"{float(v):.1%}"
    except (TypeError, ValueError):
        return "不可算"


def _section(heading, paragraphs=None, bullets=None, table=None):
    return {"heading": heading, "paragraphs": paragraphs or [],
            "bullets": bullets or [], "table": table}


def _mode_label() -> dict:
    try:
        from ..config import llm_status
        st = llm_status()
        enabled = bool(st.get("enabled") or st.get("configured"))
    except Exception:
        enabled = False
    if enabled:
        return {"mode": "template_with_llm_available",
                "mode_label": "模板化报告（数据由站内服务实时聚合；正文为规则模板排版，未调用大模型改写）"}
    return {"mode": "rule_template",
            "mode_label": "规则版报告（无大模型密钥：模板排版 + 站内真实数据，不含智能改写）"}


# ---------------------------------------------------------------- 报告构建
def build_weekly_report(days: int = 7) -> dict:
    snap = data_snapshot(days)
    d = snap["domains"]
    sections = []
    metrics: dict = {}
    sales = (d.get("sales") or {}).get("data") or {}
    if sales and sales.get("record_count"):
        metrics["sales_total_amount"] = sales.get("total_amount")
        metrics["sales_record_count"] = sales.get("record_count")
        metrics["sales_refund_rate"] = sales.get("refund_rate")
        rows = [[p["product"], str(p["quantity"]), _money(p["amount"]),
                 _pct(p["refund_rate"])] for p in sales.get("top_products", [])[:8]]
        sections.append(_section("销售概览", bullets=[
            f"窗口内销售记录 {sales['record_count']} 条，销量 {sales['total_quantity']}，金额 {_money(sales['total_amount'])}，退款 {_money(sales['total_refund'])}（退款率 {_pct(sales['refund_rate'])}）。",
        ], table={"headers": ["商品", "销量", "金额", "退款率"], "rows": rows} if rows else None))
    else:
        sections.append(_section("销售概览", paragraphs=[
            "本窗口无销售记录：请先在销售导入或订单中心补齐数据，本节不以演示数据填充。"]))
    orders = (d.get("orders") or {}).get("data") or {}
    if orders and orders.get("order_count"):
        metrics["order_count"] = orders.get("order_count")
        metrics["order_total_amount"] = orders.get("total_amount")
        rows = [[x.get("platform_label") or x.get("platform"), str(x["order_count"]),
                 _money(x["total_amount"])] for x in orders.get("by_platform", [])]
        sections.append(_section("订单概览", bullets=[
            f"窗口内订单 {orders['order_count']} 单，订单金额 {_money(orders['total_amount'])}，结算金额 {_money(orders.get('settlement_amount'))}。",
        ], table={"headers": ["渠道", "订单数", "订单金额"], "rows": rows} if rows else None))
    else:
        sections.append(_section("订单概览", paragraphs=[
            "本窗口无订单：请先导入平台订单或手工补录，本节不以演示数据填充。"]))
    prod = (d.get("products") or {}).get("data") or {}
    inv = (d.get("inventory") or {}).get("data") or {}
    bullets = []
    if prod:
        metrics["product_total"] = prod.get("total")
        bullets.append(f"在册商品 {prod.get('total')} 个（全部档案 {prod.get('total_all')} 个）。")
    if inv:
        metrics["inventory_skus"] = inv.get("total_skus")
        metrics["low_stock_count"] = inv.get("low_stock_count")
        bullets.append(f"库存 SKU {inv.get('total_skus')} 个，总库存 {inv.get('total_quantity')} 件，低库存预警 {inv.get('low_stock_count')} 个。")
    sections.append(_section("商品与库存", bullets=bullets or ["暂无商品/库存数据。"]))
    cust = (d.get("customers") or {}).get("data") or {}
    sections.append(_section("客户概览", bullets=[
        f"已识别客户 {cust.get('total')} 位（按买家昵称/工单联系人聚合）。"] if cust else ["暂无客户数据。"]))
    rev = (d.get("review") or {}).get("data") or {}
    hr = rev.get("hit_rate") or {}
    sup = rev.get("support_weekly") or {}
    rb = []
    if hr:
        rb.append(f"选品结论命中率：{hr.get('hit_rate') if hr.get('hit_rate') is not None else '不可算'}（样本 {hr.get('sample_size')}，go 结论 {hr.get('go_cases')}）。")
    if sup:
        rb.append(f"客服：工单 {sup.get('total_tickets')} 单，平均首次响应 {sup.get('avg_first_response_minutes')} 分钟，超时 {sup.get('timeout_count')} 单。")
    sections.append(_section("复盘与客服", bullets=rb or ["暂无复盘数据。"]))
    risks = []
    if inv and (inv.get("low_stock_count") or 0) > 0:
        risks.append(f"低库存 {inv['low_stock_count']} 个 SKU，建议在库存中心生成补货草稿并人工确认。")
    if sales and (sales.get("refund_rate") or 0) >= 0.1:
        risks.append(f"退款率 {_pct(sales['refund_rate'])} 偏高，建议查看退款原因分布并核对商品描述与发货时效。")
    if not risks:
        risks.append("本窗口未触发规则风险项（低库存/高退款率）；结论仅覆盖上述规则口径。")
    sections.append(_section("风险与下一步（规则提示）", bullets=risks))
    return _finish_report("weekly", f"经营周报（{snap['date_from']} ~ {snap['date_to']}）",
                          snap, sections, metrics)


def build_selection_report(keyword: str = "宠物用品", market: str = "both",
                           budget_cny: float = 10000) -> dict:
    snap = data_snapshot(7)
    sections = []
    metrics: dict = {"keyword": keyword, "market": market, "budget_cny": budget_cny}
    try:
        from .selection import analyze
        result = analyze(keyword, market, budget_cny)
        candidates = result.get("candidates") or []
    except Exception as e:
        candidates = []
        sections.append(_section("选品分析", paragraphs=[
            f"选品分析暂时不可用（{type(e).__name__}），请稍后重试；本节未生成候选结论。"]))
    if candidates:
        metrics["candidate_count"] = len(candidates)
        go = [c for c in candidates if c.get("verdict") == "go"]
        metrics["go_count"] = len(go)
        rows = []
        for c in candidates[:10]:
            profit = c.get("profit") or {}
            rows.append([str(c.get("name")), str(c.get("market") or ""),
                         str(c.get("total_score")), _pct(profit.get("margin_rate")),
                         str(c.get("verdict") or "")])
        demo_note = ""
        if any(c.get("is_demo") for c in candidates[:10]):
            demo_note = "候选含演示品类库测算（is_demo），真实决策请以联盟/平台真实价样本复核。"
        sections.append(_section("候选清单", paragraphs=[demo_note] if demo_note else [],
                                 bullets=[f"共 {len(candidates)} 个候选，其中 go {len(go)} 个（预算 ¥{budget_cny:,.0f}，市场 {market}）。"],
                                 table={"headers": ["候选", "市场", "总分", "毛利率", "结论"], "rows": rows}))
        for c in go[:3]:
            profit = c.get("profit") or {}
            sections.append(_section(f"入选理由：{c.get('name')}", bullets=[
                f"总分 {c.get('total_score')}，毛利率 {_pct(profit.get('margin_rate'))}，单件利润 {_money(profit.get('profit_per_unit'))}（口径：售价−成本−运费−平台费−广告−退货损耗）。",
                "下一步：到选品实验室核对真实价样本与成本输入后，再决定是否建档上架。"]))
    elif not sections:
        sections.append(_section("选品分析", paragraphs=[
            "当前关键词无候选结果：请调整关键词/市场/预算后重试。"]))
    return _finish_report("selection", f"选品分析报告：{keyword}", snap, sections, metrics)


def build_review_report(days: int = 7) -> dict:
    snap = data_snapshot(days)
    sections = []
    metrics: dict = {}
    try:
        from .reports import weekly_review_report
        weekly = weekly_review_report(days)
        metrics["hit_rate"] = (weekly.get("summary") or {}).get("hit_rate")
        metrics["attribution_count"] = (weekly.get("summary") or {}).get("attribution_count")
        sections.append(_section("周复盘正文（复盘服务口径）",
                                 paragraphs=[weekly.get("markdown", "")]))
    except Exception as e:
        sections.append(_section("周复盘正文", paragraphs=[
            f"复盘服务暂时不可用（{type(e).__name__}），请稍后重试。"]))
    return _finish_report("review", f"复盘报告（{snap['date_from']} ~ {snap['date_to']}）",
                          snap, sections, metrics)


def _finish_report(kind: str, title: str, snap: dict, sections: list, metrics: dict) -> dict:
    mode = _mode_label()
    sources = [{"domain": k, "source": v.get("source"), "ok": v.get("ok"),
                "error": v.get("error")} for k, v in snap["domains"].items()]
    report = {"id": f"off-{uuid.uuid4().hex[:12]}", "kind": kind, "title": title,
              "generated_at": _now(), "window": {"date_from": snap["date_from"],
                                                 "date_to": snap["date_to"],
                                                 "days": snap["window_days"]},
              "sources": sources, "sections": sections, "metrics": metrics,
              **mode}
    report["markdown"] = report_to_markdown(report)
    return report


def report_to_markdown(report: dict) -> str:
    lines = [f"# {report['title']}", "",
             f"> 生成时间：{report['generated_at']}｜数据窗口：{report['window']['date_from']} ~ {report['window']['date_to']}",
             f"> {report['mode_label']}", "",
             "## 数据来源"]
    for s in report["sources"]:
        lines.append(f"- {s['domain']}：{s['source']}" + ("" if s["ok"] else f"（{s.get('error') or '读取失败'}）"))
    for sec in report["sections"]:
        lines += ["", f"## {sec['heading']}"]
        for p in sec.get("paragraphs", []):
            lines += ["", p]
        for b in sec.get("bullets", []):
            lines.append(f"- {b}")
        table = sec.get("table")
        if table and table.get("rows"):
            lines += ["", "| " + " | ".join(table["headers"]) + " |",
                      "|" + "---|" * len(table["headers"])]
            for row in table["rows"]:
                lines.append("| " + " | ".join(str(x) for x in row) + " |")
    lines += ["", "---", "本报告由 CommercePilot 办公能力包生成，数字以站内数据为准，关键结论请人工复核后使用。"]
    return "\n".join(lines)


# ---------------------------------------------------------------- 报告存取
def save_report(report: dict) -> dict:
    ensure_office_schema()
    c = db.conn()
    c.execute("INSERT OR REPLACE INTO office_reports VALUES(?,?,?,?,?,?)",
              (report["id"], report["kind"], report["title"],
               json.dumps(report, ensure_ascii=False), report["markdown"],
               report["generated_at"]))
    c.commit()
    c.close()
    return report


def get_report(report_id: str) -> dict | None:
    ensure_office_schema()
    c = db.conn()
    row = c.execute("SELECT payload_json FROM office_reports WHERE id=?",
                    (report_id,)).fetchone()
    c.close()
    return json.loads(row[0]) if row else None


def list_reports(limit: int = 30) -> list:
    ensure_office_schema()
    c = db.conn()
    rows = c.execute("SELECT payload_json FROM office_reports ORDER BY created_at DESC LIMIT ?",
                     (limit,)).fetchall()
    c.close()
    out = []
    for r in rows:
        rep = json.loads(r[0])
        out.append({"id": rep["id"], "kind": rep["kind"], "title": rep["title"],
                    "generated_at": rep["generated_at"], "mode": rep.get("mode")})
    return out


def generate_report(kind: str, **kwargs) -> dict:
    if kind == "weekly":
        report = build_weekly_report(int(kwargs.get("days") or 7))
    elif kind == "selection":
        report = build_selection_report(kwargs.get("keyword") or "宠物用品",
                                        kwargs.get("market") or "both",
                                        float(kwargs.get("budget_cny") or 10000))
    elif kind == "review":
        report = build_review_report(int(kwargs.get("days") or 7))
    else:
        raise ValueError("报告类型不受支持，请选择经营周报、选品分析或复盘报告。")
    return save_report(report)


# ---------------------------------------------------------------- PPT 大纲
def build_outline(report: dict) -> list:
    outline = [{"title": report["title"],
                "bullets": [f"数据窗口：{report['window']['date_from']} ~ {report['window']['date_to']}",
                            report["mode_label"]]}]
    for sec in report["sections"]:
        bullets = list(sec.get("bullets", []))[:5]
        for p in sec.get("paragraphs", [])[:2]:
            text = " ".join(str(p).split())[:120]
            if text:
                bullets.append(text)
        table = sec.get("table")
        if table and table.get("rows"):
            bullets.append("数据表：" + "；".join(
                " ".join(str(x) for x in row) for row in table["rows"][:3]))
        outline.append({"title": sec["heading"], "bullets": bullets[:6]})
    outline.append({"title": "数据来源与复核",
                    "bullets": [f"{s['domain']}：{s['source']}" for s in report["sources"]]
                               + ["关键结论请人工复核后使用。"]})
    return outline


def save_deck(report_id: str, title: str, outline: list) -> dict:
    ensure_office_schema()
    deck = {"id": f"deck-{uuid.uuid4().hex[:12]}", "report_id": report_id,
            "title": title, "outline": outline, "created_at": _now()}
    c = db.conn()
    c.execute("INSERT INTO office_decks VALUES(?,?,?,?,?)",
              (deck["id"], report_id, title,
               json.dumps(outline, ensure_ascii=False), deck["created_at"]))
    c.commit()
    c.close()
    return deck


def get_deck(deck_id: str) -> dict | None:
    ensure_office_schema()
    c = db.conn()
    row = c.execute("SELECT id,report_id,title,outline_json,created_at FROM office_decks WHERE id=?",
                    (deck_id,)).fetchone()
    c.close()
    if not row:
        return None
    return {"id": row[0], "report_id": row[1], "title": row[2],
            "outline": json.loads(row[3]), "created_at": row[4]}
