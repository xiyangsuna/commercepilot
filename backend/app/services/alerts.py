"""经营告警（市场洞察，domain-p1）。

规则引擎五规则（防御式读依赖表，缺表/无数据时跳过并在扫描报告明示）：
  1. low_stock       库存低水位：inventory_skus 数量≤预警阈值（阈值>0），
                     数量为 0 高级别。
  2. refund_spike    订单退款率突升：近 7 天退款率≥15% 且不低于前 7 天
                     1.5 倍、近 7 天订单≥5 单（orders 口径）；无订单数据时
                     回退 sales_records 金额口径并明示。
  3. price_change    商品价格异动：product_price_history 近 7 天单次
                     涨跌幅≥10%（≥25% 高级别）。
  4. hotspot_velocity 热点速度异常：watchlist 命中且 velocity≥2.0
                     （有基线）或 heat≥80。
  5. source_failure  数据源失效：source_status 状态为错误类
                     （error/failed/down/unavailable）。

接口（p1_router 挂载）：
    POST /api/alerts/scan          执行扫描产出告警
    GET  /api/alerts               列表（状态/级别/域筛选+汇总）
    PUT  /api/alerts/{id}/ack      确认/关闭
    POST /api/alerts/{id}/to-todo  转今日待办（防御式 supervisor_todos）

去重：同规则同实体（dedupe_key）的未关闭告警在重扫时刷新依据数据，
不重复新建。
"""
import json
from datetime import datetime, timedelta, timezone

from .. import db
from . import perf_cache
from .reviews import _write_supervisor_todo

LEVELS = {"high": "高", "medium": "中", "low": "低"}
DOMAINS = {"inventory": "库存履约", "orders": "交易中心", "products": "商品中心",
           "market": "市场洞察", "sources": "数据分析"}
STATUSES = {"open": "待处理", "acked": "已确认", "closed": "已关闭"}
RULES = {
    "low_stock": {"label": "库存低水位", "domain": "inventory"},
    "refund_spike": {"label": "订单退款率突升", "domain": "orders"},
    "price_change": {"label": "商品价格异动", "domain": "products"},
    "hotspot_velocity": {"label": "热点速度异常", "domain": "market"},
    "source_failure": {"label": "数据源失效", "domain": "sources"},
}
SOURCE_FAILURE_STATUSES = {"error", "failed", "down", "unavailable", "fail"}


class AlertError(ValueError):
    pass


class AlertNotFound(AlertError):
    pass


def _now():
    return datetime.now(timezone.utc).isoformat()


def _now_dt():
    return datetime.now(timezone.utc)


def ensure_alerts_schema():
    # deep2-perf：DDL 每库只跑一次
    perf_cache.schema_once("alerts", _create_alerts_schema)


def _create_alerts_schema():
    c = db.conn()
    c.executescript("""
    CREATE TABLE IF NOT EXISTS alerts(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        rule_code TEXT, level TEXT, domain TEXT, title TEXT, detail TEXT,
        evidence_json TEXT, suggested_action TEXT, entity_ref TEXT,
        dedupe_key TEXT, status TEXT, todo_ref TEXT,
        created_at TEXT, updated_at TEXT, acked_at TEXT);
    CREATE TABLE IF NOT EXISTS alert_scans(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        report_json TEXT, created_at TEXT);
    CREATE INDEX IF NOT EXISTS idx_alerts_status ON alerts(status);
    CREATE INDEX IF NOT EXISTS idx_alerts_dedupe ON alerts(dedupe_key, status);
    """)
    c.commit()
    c.close()
    perf_cache.invalidate_table_set()


def _table_exists(c, name) -> bool:
    return bool(c.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (name,)).fetchone())


def _public(row: dict) -> dict:
    d = dict(row)
    d["level_label"] = LEVELS.get(d.get("level"), d.get("level"))
    d["domain_label"] = DOMAINS.get(d.get("domain"), d.get("domain"))
    d["status_label"] = STATUSES.get(d.get("status"), d.get("status"))
    d["rule_label"] = RULES.get(d.get("rule_code"), {}).get("label", d.get("rule_code"))
    try:
        d["evidence"] = json.loads(d.pop("evidence_json") or "{}")
    except (ValueError, TypeError):
        d["evidence"] = {}
    return d


# ---------------------------------------------------------------- 五规则
def _rule_low_stock(c):
    if not _table_exists(c, "inventory_skus"):
        return None, "inventory_skus 表不存在（库存域未建设或未导入）"
    rows = c.execute(
        "SELECT * FROM inventory_skus WHERE alert_threshold>0"
        " AND quantity<=alert_threshold ORDER BY quantity ASC").fetchall()
    if not rows:
        total = c.execute("SELECT COUNT(*) FROM inventory_skus").fetchone()[0]
        return [], (f"无低库存 SKU（共 {total} 个 SKU）" if total else "库存台账为空")
    found = []
    for r in rows:
        d = dict(r)
        level = "high" if d["quantity"] <= 0 else "medium"
        found.append({
            "rule_code": "low_stock", "level": level, "domain": "inventory",
            "title": f"库存低水位：{d['product_name']}（{d['sku_code']}）",
            "detail": (f"当前库存 {d['quantity']} 件，已达/低于预警阈值 "
                       f"{d['alert_threshold']} 件（仓库：{d.get('warehouse') or '未标注'}）"),
            "evidence": {"sku_code": d["sku_code"], "product_name": d["product_name"],
                         "spec": d.get("spec") or "", "quantity": d["quantity"],
                         "alert_threshold": d["alert_threshold"],
                         "shortage_to_threshold": d["alert_threshold"] - d["quantity"]},
            "suggested_action": "立即补货或下架暂停推广，避免断货；核对在途订单占用量",
            "entity_ref": d["sku_code"],
            "dedupe_key": f"low_stock:{d['sku_code']}",
        })
    return found, None


def _parse_day(text):
    if not text:
        return None
    try:
        return datetime.fromisoformat(str(text).replace("Z", "+00:00")).date()
    except ValueError:
        try:
            return datetime.strptime(str(text)[:10], "%Y-%m-%d").date()
        except ValueError:
            return None


def _rule_refund_spike(c):
    now_day = _now_dt().date()
    recent_from = now_day - timedelta(days=7)
    prior_from = now_day - timedelta(days=14)
    if _table_exists(c, "orders"):
        rows = c.execute(
            "SELECT ordered_at, status, amount FROM orders").fetchall()
        recent, prior = [], []
        for r in rows:
            day = _parse_day(r["ordered_at"])
            if day is None:
                continue
            if day >= recent_from:
                recent.append(r)
            elif day >= prior_from:
                prior.append(r)
        if len(recent) >= 5:
            def _rate(bucket):
                if not bucket:
                    return 0.0
                refunded = sum(1 for r in bucket
                               if r["status"] in ("refunded", "refunding"))
                return refunded / len(bucket)
            recent_rate, prior_rate = _rate(recent), _rate(prior)
            evidence = {"basis": "orders 订单件数口径（退款中+已退款/订单数）",
                        "recent_7d_orders": len(recent),
                        "recent_refund_rate": round(recent_rate, 4),
                        "prior_7d_orders": len(prior),
                        "prior_refund_rate": round(prior_rate, 4)}
            if recent_rate >= 0.15 and (prior_rate == 0 or recent_rate >= prior_rate * 1.5):
                level = "high" if recent_rate >= 0.3 else "medium"
                return [{
                    "rule_code": "refund_spike", "level": level, "domain": "orders",
                    "title": "订单退款率突升",
                    "detail": (f"近 7 天退款率 {recent_rate:.1%}（{len(recent)} 单），"
                               f"前 7 天 {prior_rate:.1%}（{len(prior)} 单）"),
                    "evidence": evidence,
                    "suggested_action": "排查近期差评与退款原因分布，检查商品描述/质量/物流是否出现系统性问题",
                    "entity_ref": "orders:all",
                    "dedupe_key": "refund_spike:orders",
                }], None
            return [], (f"退款率未达突升阈值（近7天 {recent_rate:.1%} / "
                        f"前7天 {prior_rate:.1%}）")
    # 回退：sales_records 金额口径
    if _table_exists(c, "sales_records"):
        rows = c.execute(
            "SELECT sale_date, amount, refund_amount FROM sales_records").fetchall()
        def _sum(bucket):
            amt = sum(r["amount"] or 0 for r in bucket)
            ref = sum(r["refund_amount"] or 0 for r in bucket)
            return amt, ref
        recent = [r for r in rows if (_parse_day(r["sale_date"]) or now_day) >= recent_from]
        prior = [r for r in rows
                 if prior_from <= (_parse_day(r["sale_date"]) or now_day) < recent_from]
        r_amt, r_ref = _sum(recent)
        p_amt, p_ref = _sum(prior)
        if r_amt > 0 and len(recent) >= 5:
            recent_rate = r_ref / r_amt
            prior_rate = (p_ref / p_amt) if p_amt else 0.0
            if recent_rate >= 0.15 and (prior_rate == 0 or recent_rate >= prior_rate * 1.5):
                return [{
                    "rule_code": "refund_spike",
                    "level": "high" if recent_rate >= 0.3 else "medium",
                    "domain": "orders", "title": "订单退款率突升",
                    "detail": (f"近 7 天退款率 {recent_rate:.1%}（金额口径，订单表无数据时回退），"
                               f"前 7 天 {prior_rate:.1%}"),
                    "evidence": {"basis": "sales_records 金额口径（退款金额/成交金额，订单表无足够数据时回退）",
                                 "recent_records": len(recent),
                                 "recent_refund_rate": round(recent_rate, 4),
                                 "prior_refund_rate": round(prior_rate, 4)},
                    "suggested_action": "排查近期差评与退款原因分布，检查商品描述/质量/物流是否出现系统性问题",
                    "entity_ref": "sales:all", "dedupe_key": "refund_spike:sales",
                }], None
            return [], f"退款率未达突升阈值（sales 口径近7天 {recent_rate:.1%}）"
        return [], "订单与销售数据不足（近 7 天样本 <5），退款率规则无法判定"
    return None, "orders 与 sales_records 表均不存在"


def _rule_price_change(c):
    if not _table_exists(c, "product_price_history"):
        return None, "product_price_history 表不存在（商品域未建设或无改价记录）"
    since = (_now_dt() - timedelta(days=7)).isoformat()
    rows = c.execute(
        "SELECT * FROM product_price_history WHERE created_at>=?"
        " ORDER BY id DESC", (since,)).fetchall()
    if not rows:
        return [], "近 7 天无价格变更记录"
    names = {}
    if _table_exists(c, "products"):
        for r in c.execute("SELECT id, name FROM products").fetchall():
            names[r["id"]] = r["name"]
    found, seen = [], set()
    for r in rows:
        d = dict(r)
        old, new = d.get("old_price"), d.get("new_price")
        if not old or new is None or old <= 0:
            continue
        change = (new - old) / old
        if abs(change) < 0.10 or d["product_id"] in seen:
            continue
        seen.add(d["product_id"])
        name = names.get(d["product_id"], d["product_id"])
        found.append({
            "rule_code": "price_change",
            "level": "high" if abs(change) >= 0.25 else "medium",
            "domain": "products",
            "title": f"商品价格异动：{name}",
            "detail": (f"价格 {old:g} → {new:g} 元，{'上涨' if change > 0 else '下跌'} "
                       f"{abs(change):.1%}（来源：{d.get('source') or '未标注'}）"),
            "evidence": {"product_id": d["product_id"], "product_name": name,
                         "old_price": old, "new_price": new,
                         "change_rate": round(change, 4),
                         "changed_at": d.get("created_at")},
            "suggested_action": "核对改价意图与毛利影响；降价时同步检查广告与活动价是否冲突",
            "entity_ref": str(d["product_id"]),
            "dedupe_key": f"price_change:{d['product_id']}",
        })
    return found, (None if found else "近 7 天价格变更均未达 10% 异动阈值")


def _rule_hotspot_velocity(c):
    try:
        from .hotspots import list_hotspots
        from .watchlist import list_items, match_hotspot
        flat = list_items()["items"]
        if not flat:
            return [], "watchlist 为空，无关注词可命中（请先在市场洞察配置关注词）"
        items = list_hotspots("all", 1, 50)["items"]
    except Exception as exc:  # 热点源不可用时明示跳过，不伪造
        return None, f"热点数据不可用：{type(exc).__name__}"
    found = []
    for item in items:
        match = match_hotspot(item, flat)
        if not match["matched"]:
            continue
        velocity = item.get("velocity") or 0
        heat = item.get("heat") or 0
        baseline_missing = item.get("baseline_missing", True)
        velocity_anomaly = (not baseline_missing and velocity >= 2.0) or heat >= 80
        if not velocity_anomaly:
            continue
        terms = "、".join(h["term"] for h in match["matched_terms"])
        found.append({
            "rule_code": "hotspot_velocity",
            "level": "high" if heat >= 90 or velocity >= 3 else "medium",
            "domain": "market",
            "title": f"热点速度异常：{item.get('topic') or '未命名热点'}",
            "detail": (f"命中关注词（{terms}），热度 {heat:g}"
                       + (f"，velocity {velocity:g}（7 天基线对比）"
                          if not baseline_missing else "（无 7 天基线，按热度阈值判定）")),
            "evidence": {"topic": item.get("topic"), "heat": heat,
                         "velocity": velocity, "baseline_missing": baseline_missing,
                         "matched_terms": match["matched_terms"],
                         "is_demo": item.get("is_demo", True),
                         "source_count": item.get("source_count")},
            "suggested_action": "评估是否跟进选品/内容：先看热点证据佐证数与品类相关性，再决定上架或蹭热点动作",
            "entity_ref": str(item.get("id") or item.get("topic") or ""),
            "dedupe_key": f"hotspot_velocity:{item.get('id') or item.get('topic')}",
        })
    return found, (None if found else "无 watchlist 命中的速度异常热点")


def _rule_source_failure(c):
    if not _table_exists(c, "source_status"):
        return None, "source_status 表不存在"
    rows = c.execute("SELECT * FROM source_status").fetchall()
    if not rows:
        return [], "尚无数据源状态记录（未执行过数据源巡检）"
    found = []
    for r in rows:
        d = dict(r)
        status = str(d.get("status") or "").strip().lower()
        if status not in SOURCE_FAILURE_STATUSES:
            continue
        found.append({
            "rule_code": "source_failure", "level": "medium", "domain": "sources",
            "title": f"数据源失效：{d['id']}",
            "detail": f"状态 {d.get('status')}，最近检查 {d.get('last_checked') or '未知'}：{d.get('detail') or ''}",
            "evidence": {"source_id": d["id"], "status": d.get("status"),
                         "last_checked": d.get("last_checked"),
                         "detail": d.get("detail")},
            "suggested_action": "检查数据源配置/密钥/网络，恢复前相关分析结论标注数据缺失",
            "entity_ref": d["id"],
            "dedupe_key": f"source_failure:{d['id']}",
        })
    return found, (None if found else "无失效数据源")


_RULE_FUNCS = {
    "low_stock": _rule_low_stock,
    "refund_spike": _rule_refund_spike,
    "price_change": _rule_price_change,
    "hotspot_velocity": _rule_hotspot_velocity,
    "source_failure": _rule_source_failure,
}


def scan_alerts() -> dict:
    ensure_alerts_schema()
    c = db.conn()
    rule_reports, created, refreshed = [], 0, 0
    new_alert_ids = []
    try:
        for code, fn in _RULE_FUNCS.items():
            found, skip_reason = fn(c)
            if found is None:
                rule_reports.append({"rule_code": code,
                                     "rule_label": RULES[code]["label"],
                                     "status": "skipped", "hits": 0,
                                     "created": 0, "refreshed": 0,
                                     "note": skip_reason})
                continue
            r_created = r_refreshed = 0
            for alert in found:
                existing = c.execute(
                    "SELECT id FROM alerts WHERE dedupe_key=? AND status!='closed'"
                    " ORDER BY id DESC LIMIT 1", (alert["dedupe_key"],)).fetchone()
                if existing:
                    c.execute(
                        "UPDATE alerts SET level=?, title=?, detail=?,"
                        " evidence_json=?, suggested_action=?, updated_at=?"
                        " WHERE id=?",
                        (alert["level"], alert["title"], alert["detail"],
                         json.dumps(alert["evidence"], ensure_ascii=False),
                         alert["suggested_action"], _now(), existing[0]))
                    r_refreshed += 1
                else:
                    cur = c.execute(
                        "INSERT INTO alerts(rule_code,level,domain,title,detail,"
                        "evidence_json,suggested_action,entity_ref,dedupe_key,"
                        "status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                        (alert["rule_code"], alert["level"], alert["domain"],
                         alert["title"], alert["detail"],
                         json.dumps(alert["evidence"], ensure_ascii=False),
                         alert["suggested_action"], alert["entity_ref"],
                         alert["dedupe_key"], "open", _now(), _now()))
                    r_created += 1
                    new_alert_ids.append(cur.lastrowid)
            created += r_created
            refreshed += r_refreshed
            rule_reports.append({"rule_code": code,
                                 "rule_label": RULES[code]["label"],
                                 "status": "ok", "hits": len(found),
                                 "created": r_created, "refreshed": r_refreshed,
                                 "note": skip_reason})
        report = {"scanned_at": _now(), "rules": rule_reports,
                  "created": created, "refreshed": refreshed,
                  "new_alert_ids": new_alert_ids,
                  "notice": "同规则同实体的未关闭告警重扫时刷新依据不重复新建；依赖缺失的规则明示跳过。"}
        cur = c.execute("INSERT INTO alert_scans(report_json,created_at)"
                        " VALUES(?,?)",
                        (json.dumps(report, ensure_ascii=False), _now()))
        report["scan_id"] = cur.lastrowid
        c.commit()
    finally:
        c.close()
    return report


def list_alerts(status="", level="", domain="", limit=200) -> dict:
    ensure_alerts_schema()
    c = db.conn()
    clauses, params = [], []
    if status:
        clauses.append("status=?")
        params.append(status)
    if level:
        clauses.append("level=?")
        params.append(level)
    if domain:
        clauses.append("domain=?")
        params.append(domain)
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    rows = c.execute(
        f"SELECT * FROM alerts{where} ORDER BY CASE level WHEN 'high' THEN 0"
        " WHEN 'medium' THEN 1 ELSE 2 END, id DESC", params).fetchall()
    c.close()
    items = [_public(dict(r)) for r in rows]
    summary = {
        "total": len(items),
        "by_status": {k: sum(1 for i in items if i["status"] == k) for k in STATUSES},
        "by_level": {k: sum(1 for i in items if i["level"] == k) for k in LEVELS},
        "by_domain": {k: sum(1 for i in items if i["domain"] == k)
                      for k in DOMAINS if any(i["domain"] == k for i in items)},
        "open_high": sum(1 for i in items
                         if i["status"] == "open" and i["level"] == "high"),
    }
    return {"items": items[:limit], "summary": summary,
            "rules": [{"code": k, "label": v["label"],
                       "domain": v["domain"],
                       "domain_label": DOMAINS[v["domain"]]}
                      for k, v in RULES.items()],
            "notice": ("暂无告警：点击「执行扫描」按五规则检查库存/退款/价格/热点/数据源。"
                       if not items else None)}


def get_alert(alert_id: int) -> dict:
    ensure_alerts_schema()
    c = db.conn()
    row = c.execute("SELECT * FROM alerts WHERE id=?", (alert_id,)).fetchone()
    c.close()
    if not row:
        raise AlertNotFound("告警不存在或已被删除")
    return _public(dict(row))


def ack_alert(alert_id: int, action: str = "ack") -> dict:
    ensure_alerts_schema()
    alert = get_alert(alert_id)
    if action not in ("ack", "close"):
        raise AlertError("处置动作不支持，可选：确认（ack）/关闭（close）")
    if alert["status"] == "closed":
        raise AlertError("该告警已关闭，不能再次确认或关闭")
    new_status = "acked" if action == "ack" else "closed"
    c = db.conn()
    c.execute("UPDATE alerts SET status=?, acked_at=?, updated_at=? WHERE id=?",
              (new_status, _now(), _now(), alert_id))
    c.commit()
    c.close()
    return get_alert(alert_id)


def alert_to_todo(alert_id: int) -> dict:
    ensure_alerts_schema()
    alert = get_alert(alert_id)
    priority = {"high": "high", "medium": "medium", "low": "low"}[alert["level"]]
    title = f"[告警] {alert['title']}"
    detail = (f"{alert['detail']}；建议动作：{alert['suggested_action']}"
              f"（规则：{alert['rule_label']}，域：{alert['domain_label']}）")
    c = db.conn()
    try:
        todo_ref = _write_supervisor_todo(c, title, detail, priority=priority)
        if todo_ref:
            c.execute("UPDATE alerts SET todo_ref=?, updated_at=? WHERE id=?",
                      (todo_ref, _now(), alert_id))
        c.commit()
    finally:
        c.close()
    return {"alert_id": alert_id,
            "todo": {"title": title, "detail": detail,
                     "priority": LEVELS[alert["level"]],
                     "domain": alert["domain_label"]},
            "written_to": todo_ref,
            "notice": (f"已写入今日待办（{todo_ref}）" if todo_ref else
                       "supervisor_todos 表不存在，已返回待办草稿（未落库），"
                       "今日待办聚合接线后可一键写入")}
