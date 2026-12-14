"""通知中心（deep2-gap）：由真实业务来源物化站内通知，带未读状态。

来源（全部真实表，防御式读取，缺表/无数据跳过并在 sync 报告明示）：
  - alerts（status=open）经营告警
  - proposals（status=pending）自动化提案待审批
  - tickets（pending_approval / pending_send）客服草稿待批准/待发送
  - price_proposals（status=pending）调价提议待审
  - gap_export_jobs（status=done）导出完成
  - backups（最近一条）备份完成

去重：dedupe_key 唯一，重复 sync 只刷新标题/正文，不复活已读。
无真实事件时列表为空并返回诚实空状态文案，不编造通知。
"""
import json
from datetime import datetime, timezone

from .. import db
from . import perf_cache


def _now():
    return datetime.now(timezone.utc).isoformat()


def ensure_gap_notifications_schema():
    perf_cache.schema_once("gap_notifications", _create_schema)


def _create_schema():
    c = db.conn()
    c.executescript("""
    CREATE TABLE IF NOT EXISTS gap_notifications(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        dedupe_key TEXT UNIQUE,
        kind TEXT, title TEXT, body TEXT,
        domain TEXT, entity_ref TEXT, severity TEXT,
        created_at TEXT, read_at TEXT, read_by TEXT);
    CREATE INDEX IF NOT EXISTS idx_gap_notif_read ON gap_notifications(read_at);
    CREATE INDEX IF NOT EXISTS idx_gap_notif_created ON gap_notifications(created_at);
    """)
    c.commit()
    c.close()
    perf_cache.invalidate_table_set()


def _table_exists(c, name):
    return bool(c.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (name,)).fetchone())


def _upsert(c, dedupe_key, kind, title, body, domain, entity_ref,
            severity, created_at):
    c.execute(
        "INSERT INTO gap_notifications(dedupe_key,kind,title,body,domain,"
        "entity_ref,severity,created_at) VALUES(?,?,?,?,?,?,?,?) "
        "ON CONFLICT(dedupe_key) DO UPDATE SET title=excluded.title,"
        "body=excluded.body,severity=excluded.severity",
        (dedupe_key, kind, title, body, domain, entity_ref, severity,
         created_at or _now()))


def sync_notifications() -> dict:
    """从真实来源物化通知；返回各来源计数与跳过说明。"""
    ensure_gap_notifications_schema()
    report = {"synced": {}, "skipped": []}
    c = db.conn()
    try:
        # 经营告警（open）
        if _table_exists(c, "alerts"):
            rows = c.execute(
                "SELECT id,level,domain,title,detail,created_at FROM alerts "
                "WHERE status='open' ORDER BY created_at DESC LIMIT 100").fetchall()
            for r in rows:
                _upsert(c, f"alert:{r['id']}", "alert", r["title"] or "经营告警",
                        r["detail"] or "", r["domain"] or "market",
                        str(r["id"]), r["level"] or "medium", r["created_at"])
            report["synced"]["alerts"] = len(rows)
        else:
            report["skipped"].append("alerts 表不存在，告警来源跳过")
        # 自动化提案待审批
        if _table_exists(c, "proposals"):
            rows = c.execute(
                "SELECT id,title,created_at FROM proposals "
                "WHERE status='pending' ORDER BY created_at DESC LIMIT 50").fetchall()
            for r in rows:
                _upsert(c, f"proposal:{r['id']}", "approval",
                        f"自动化提案待审批：{r['title'] or r['id']}",
                        "在今日运营的提案卡中批准或驳回。", "today",
                        str(r["id"]), "medium", r["created_at"])
            report["synced"]["proposals"] = len(rows)
        # 客服草稿待批准/待发送（tickets payload_json）
        if _table_exists(c, "tickets"):
            n = 0
            for r in c.execute(
                    "SELECT id,payload_json,created_at FROM tickets "
                    "ORDER BY created_at DESC LIMIT 200").fetchall():
                try:
                    t = json.loads(r["payload_json"] or "{}")
                except (ValueError, TypeError):
                    continue
                st = t.get("status")
                if st not in ("pending_approval", "pending_send"):
                    continue
                label = "待批准" if st == "pending_approval" else "待发送"
                _upsert(c, f"ticket:{r['id']}:{st}", "support",
                        f"客服草稿{label}：{t.get('subject') or t.get('summary') or r['id']}",
                        "在客户中心客服处理中审阅后发送。", "customers",
                        str(r["id"]), "medium", t.get("created_at") or r["created_at"])
                n += 1
            report["synced"]["tickets"] = n
        # 调价提议待审
        if _table_exists(c, "price_proposals"):
            rows = c.execute(
                "SELECT id,product_id,suggested_price,created_at "
                "FROM price_proposals WHERE status='pending' "
                "ORDER BY created_at DESC LIMIT 50").fetchall()
            for r in rows:
                _upsert(c, f"price:{r['id']}", "approval",
                        f"调价提议待审：建议价 ¥{r['suggested_price']}",
                        "在商品中心价格管理中逐条审阅。", "products",
                        str(r["product_id"] or r["id"]), "low", r["created_at"])
            report["synced"]["price_proposals"] = len(rows)
        # 导出完成
        if _table_exists(c, "gap_export_jobs"):
            rows = c.execute(
                "SELECT id,kind,filename,row_count,created_at "
                "FROM gap_export_jobs WHERE status='done' "
                "ORDER BY created_at DESC LIMIT 20").fetchall()
            for r in rows:
                _upsert(c, f"export:{r['id']}", "export",
                        f"导出完成：{r['filename']}（{r['row_count']} 行）",
                        "在数据分析导出中心下载。", "data",
                        str(r["id"]), "low", r["created_at"])
            report["synced"]["exports"] = len(rows)
        # 最近备份完成
        if _table_exists(c, "backups"):
            r = c.execute(
                "SELECT filename,kind,created_at FROM backups "
                "ORDER BY created_at DESC, id DESC LIMIT 1").fetchone()
            if r:
                _upsert(c, f"backup:{r['filename']}", "system",
                        f"备份完成：{r['filename']}",
                        "在管理后台备份与恢复中查看。", "system",
                        r["filename"], "low", r["created_at"])
                report["synced"]["backups"] = 1
        c.commit()
    finally:
        c.close()
    return report


def _public(r):
    d = dict(r)
    d["read"] = bool(d.get("read_at"))
    return d


def list_notifications(unread_only=False, kind="", page=1, page_size=20):
    ensure_gap_notifications_schema()
    sync_notifications()
    c = db.conn()
    try:
        where, args = [], []
        if unread_only:
            where.append("read_at IS NULL")
        if kind:
            where.append("kind=?")
            args.append(kind)
        cond = (" WHERE " + " AND ".join(where)) if where else ""
        total = c.execute(
            f"SELECT COUNT(*) FROM gap_notifications{cond}", args).fetchone()[0]
        unread = c.execute(
            "SELECT COUNT(*) FROM gap_notifications WHERE read_at IS NULL"
        ).fetchone()[0]
        page = max(1, page)
        page_size = min(max(1, page_size), 100)
        rows = c.execute(
            f"SELECT * FROM gap_notifications{cond} "
            "ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?",
            (*args, page_size, (page - 1) * page_size)).fetchall()
        kinds = [dict(r) for r in c.execute(
            "SELECT kind, COUNT(*) AS n, "
            "SUM(CASE WHEN read_at IS NULL THEN 1 ELSE 0 END) AS unread "
            "FROM gap_notifications GROUP BY kind").fetchall()]
    finally:
        c.close()
    items = [_public(r) for r in rows]
    notice = None
    if total == 0:
        notice = ("暂无通知：当前没有未处理告警、待审批事项或新完成的任务。"
                  "产生告警、待批准草稿、导出或备份后，通知会出现在这里。")
    return {"items": items, "total": total, "unread_count": unread,
            "kinds": kinds, "page": page, "page_size": page_size,
            "notice": notice}


def unread_count():
    ensure_gap_notifications_schema()
    sync_notifications()
    c = db.conn()
    try:
        n = c.execute(
            "SELECT COUNT(*) FROM gap_notifications WHERE read_at IS NULL"
        ).fetchone()[0]
    finally:
        c.close()
    return {"unread_count": n}


def mark_read(notification_id, actor=""):
    ensure_gap_notifications_schema()
    c = db.conn()
    try:
        cur = c.execute(
            "UPDATE gap_notifications SET read_at=?, read_by=? "
            "WHERE id=? AND read_at IS NULL", (_now(), actor, notification_id))
        c.commit()
        row = c.execute("SELECT * FROM gap_notifications WHERE id=?",
                        (notification_id,)).fetchone()
    finally:
        c.close()
    if row is None:
        raise ValueError("通知不存在")
    return {"item": _public(row), "changed": cur.rowcount > 0}


def mark_all_read(actor=""):
    ensure_gap_notifications_schema()
    c = db.conn()
    try:
        cur = c.execute(
            "UPDATE gap_notifications SET read_at=?, read_by=? "
            "WHERE read_at IS NULL", (_now(), actor))
        c.commit()
        n = cur.rowcount
    finally:
        c.close()
    return {"marked": n}
