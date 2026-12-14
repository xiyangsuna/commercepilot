"""业务操作日志时间线（deep2-gap）：合并审计与领域日志按对象查询。

来源（防御式读取）：
  - audit_log（target_type/target_id 匹配 + 路径含对象 id 的变更动作）
  - order_status_log / order_notes（订单）
  - product_operation_log / product_price_history（商品）
  - inventory_logs（库存 SKU）
  - customer_notes（客户，按 key 匹配）

统一事件形状：{at, actor, action_label, detail, source}，时间倒序。
无记录返回诚实空状态，不编造事件。
"""
import json

from .. import db

TARGET_TYPES = {
    "order": "订单",
    "product": "商品",
    "inventory": "库存 SKU",
    "customer": "客户",
    "global": "全站最近操作",
}

AUDIT_ACTION_LABELS = {
    "approval.approve": "批准",
    "approval.reject": "驳回",
    "approval.decide": "审批决策",
    "data.import": "数据导入",
    "data.refresh": "数据刷新",
    "automation.run": "运行自动化任务",
    "backup.create": "创建备份",
    "backup.restore": "恢复备份",
    "user.create": "创建用户",
    "login_success": "登录",
    "logout": "登出",
    "api.mutation": "数据变更",
}


def _table_exists(c, name):
    return bool(c.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (name,)).fetchone())


def _event(at, actor, label, detail, source):
    return {"at": at or "", "actor": actor or "系统",
            "action_label": label, "detail": detail or "",
            "source": source}


def _audit_events(c, target_type, target_id, limit):
    if not _table_exists(c, "audit_log"):
        return []
    rows = c.execute(
        "SELECT actor,action,target_type,target_id,detail_json,created_at "
        "FROM audit_log ORDER BY created_at DESC, id DESC LIMIT 300").fetchall()
    out = []
    for r in rows:
        if target_type != "global":
            tid = str(target_id or "")
            hit = (str(r["target_id"] or "") == tid and tid)
            if not hit:
                try:
                    detail = json.loads(r["detail_json"] or "{}")
                except (ValueError, TypeError):
                    detail = {}
                path = str(detail.get("path") or "")
                hit = bool(tid) and (f"/{tid}" in path or f"/{tid}/" in path)
            if not hit:
                continue
        out.append(_event(r["created_at"], r["actor"],
                          AUDIT_ACTION_LABELS.get(r["action"], r["action"]),
                          f"{r['target_type'] or ''} {r['target_id'] or ''}".strip(),
                          "审计日志"))
        if len(out) >= limit:
            break
    return out


def _order_events(c, target_id, limit):
    out = []
    if _table_exists(c, "order_status_log"):
        for r in c.execute(
                "SELECT from_status,to_status,source,note,created_at "
                "FROM order_status_log WHERE order_id=? "
                "ORDER BY created_at DESC LIMIT ?", (target_id, limit)).fetchall():
            label = f"状态 {r['from_status'] or '新建'} → {r['to_status']}"
            out.append(_event(r["created_at"], r["source"] or "商家", label,
                              r["note"], "订单状态流转"))
    if _table_exists(c, "order_notes"):
        for r in c.execute(
                "SELECT author,text,created_at FROM order_notes "
                "WHERE order_id=? ORDER BY created_at DESC LIMIT ?",
                (target_id, limit)).fetchall():
            out.append(_event(r["created_at"], r["author"], "内部备注",
                              r["text"], "订单备注"))
    if _table_exists(c, "shipments"):
        for r in c.execute(
                "SELECT carrier,tracking_no,shipped_at,created_at "
                "FROM shipments WHERE order_id=? ORDER BY created_at DESC "
                "LIMIT ?", (target_id, limit)).fetchall():
            out.append(_event(r["shipped_at"] or r["created_at"], "商家",
                              "发货", f"{r['carrier'] or ''} {r['tracking_no'] or ''}".strip(),
                              "发货记录"))
    return out


def _product_events(c, target_id, limit):
    out = []
    if _table_exists(c, "product_operation_log"):
        for r in c.execute(
                "SELECT action,detail,actor,created_at "
                "FROM product_operation_log WHERE product_id=? "
                "ORDER BY created_at DESC LIMIT ?", (target_id, limit)).fetchall():
            out.append(_event(r["created_at"], r["actor"], r["action"],
                              r["detail"], "商品操作日志"))
    if _table_exists(c, "product_price_history"):
        for r in c.execute(
                "SELECT old_price,new_price,source,created_at "
                "FROM product_price_history WHERE product_id=? "
                "ORDER BY created_at DESC LIMIT ?", (target_id, limit)).fetchall():
            out.append(_event(r["created_at"], r["source"] or "商家", "价格变更",
                              f"¥{r['old_price']} → ¥{r['new_price']}",
                              "价格历史"))
    return out


def _inventory_events(c, target_id, limit):
    out = []
    if _table_exists(c, "inventory_logs"):
        cols = {r[1] for r in c.execute("PRAGMA table_info(inventory_logs)").fetchall()}
        id_col = "sku_id" if "sku_id" in cols else None
        if id_col:
            for r in c.execute(
                    "SELECT * FROM inventory_logs WHERE sku_id=? "
                    "ORDER BY created_at DESC LIMIT ?",
                    (target_id, limit)).fetchall():
                d = dict(r)
                label = d.get("change_type") or "库存变动"
                detail = (f"{d.get('qty_before')} → {d.get('qty_after')} "
                          f"{d.get('note') or ''}").strip()
                out.append(_event(d.get("created_at"), d.get("actor") or "商家",
                                  label, detail, "库存流水"))
    return out


def _customer_events(c, target_id, limit):
    out = []
    if _table_exists(c, "customer_notes"):
        cols = {r[1] for r in c.execute("PRAGMA table_info(customer_notes)").fetchall()}
        key_col = "customer_key" if "customer_key" in cols else (
            "key" if "key" in cols else None)
        if key_col:
            for r in c.execute(
                    f"SELECT * FROM customer_notes WHERE {key_col}=? "
                    "ORDER BY created_at DESC LIMIT ?",
                    (target_id, limit)).fetchall():
                d = dict(r)
                out.append(_event(d.get("created_at"), d.get("author") or "商家",
                                  "客户备注", d.get("text") or d.get("note") or "",
                                  "客户备注"))
    return out


_BUILDERS = {"order": _order_events, "product": _product_events,
             "inventory": _inventory_events, "customer": _customer_events}


def list_activity(target_type="global", target_id="", limit=50):
    if target_type not in TARGET_TYPES:
        raise ValueError(f"不支持的对象类型：{target_type}")
    limit = min(max(1, limit), 200)
    c = db.conn()
    try:
        events = []
        if target_type in _BUILDERS and target_id:
            events += _BUILDERS[target_type](c, target_id, limit)
        events += _audit_events(c, target_type, target_id, limit)
    finally:
        c.close()
    events.sort(key=lambda e: e["at"], reverse=True)
    events = events[:limit]
    notice = None
    if not events:
        notice = ("暂无操作记录：该对象尚无状态流转、备注或审计动作。"
                  "产生发货、改价、审批等操作后，记录会出现在这里。")
    return {"items": events, "total": len(events), "notice": notice,
            "target_type": target_type,
            "target_label": TARGET_TYPES[target_type],
            "target_id": target_id}
