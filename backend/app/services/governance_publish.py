"""网页发布 + 开放平台 + 集成聚合（deep2-governance）。

网页发布：站内真实内容（经营日报/选品结论/活动摘要）一键发布为可
分享链接。slug 为随机串（不暴露内部 ID），内容发布时做脱敏扫描
（密钥样式串、内部运行 ID 替换），支持下线、有效期、访问统计。
开放平台：令牌复用 J 线 gap_settings 实现（本模块只做聚合视图与
权限域标注）；Webhook 订阅 HMAC-SHA256 签名（Stripe 式头），签名
密钥 Fernet 加密存储、仅创建时返回一次；开放 API 文档为接口清单。
集成管理：平台聚合骨架（数据源 registry + 连接器状态），适配器由
M/O 线提供，协调者集成时对齐。
"""
import hashlib
import hmac
import json
import re
import secrets
import time
import urllib.request
from datetime import datetime, timedelta, timezone

from .. import db
from .governance_store import (decrypt_secret, encrypt_secret, ensure_schema,
                               new_slug, now_iso)

PUBLISH_KINDS = {
    "daily_report": "经营日报",
    "selection": "选品结论页",
    "activity": "活动页",
}
WEBHOOK_EVENTS = ("report.daily", "analysis.completed", "ticket.approved",
                  "selection.decided", "governance.alert", "test.ping")

_SECRET_PATTERNS = [
    re.compile(r"(sk-[A-Za-z0-9]{8,})"),
    re.compile(r"(cp_[A-Za-z0-9]{8,})"),
    re.compile(r"((?:api[_-]?key|secret|token|password)\s*[:=]\s*)\S+",
               re.IGNORECASE),
    re.compile(r"\b(?:ana|run|pipe|TKT|APR)-[A-Za-z0-9]{6,}\b"),
]


def sanitize_content(text):
    """发布脱敏：密钥样式串与内部 ID 一律替换，返回 (文本, 命中数)。"""
    hits = 0
    out = str(text or "")
    for i, pat in enumerate(_SECRET_PATTERNS):
        def _rep(m, i=i):
            nonlocal hits
            hits += 1
            return (m.group(1) + "••••") if i == 2 else "（已脱敏）"
        out = pat.sub(_rep, out)
    return out, hits


def _content_for(kind):
    if kind == "daily_report":
        from .reports import daily_report
        rep = daily_report()
        md = rep.get("markdown") or rep.get("content") or ""
        if not md and rep.get("lines"):
            md = "\n".join(rep["lines"])
        return rep.get("title") or "经营日报", md or json.dumps(
            rep, ensure_ascii=False, indent=2)[:8000]
    if kind == "selection":
        analyses = db.list_analyses(limit=1)
        if not analyses:
            raise ValueError("暂无选品/分析结论可发布，请先在运营端完成一次分析")
        a = analyses[0]
        lines = [f"# 选品结论：{a.get('question', '选品分析')}", "",
                 f"结论：{a.get('conclusion') or a.get('summary') or '见运营端详情'}",
                 f"置信度：{a.get('confidence', '-')}", "",
                 "证据摘要："]
        for ev in (a.get("evidence") or a.get("evidence_chain") or [])[:8]:
            if isinstance(ev, dict):
                lines.append(f"- {ev.get('title') or ev.get('summary') or ev}")
            else:
                lines.append(f"- {ev}")
        return "选品结论页", "\n".join(lines)
    if kind == "activity":
        c = db.conn()
        try:
            has = c.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                            "AND name='marketing_campaigns'").fetchone()
            rows = c.execute("SELECT name, platform, start_date, end_date, "
                             "campaign_type FROM marketing_campaigns "
                             "ORDER BY id DESC LIMIT 5").fetchall() if has else []
        finally:
            c.close()
        if not rows:
            raise ValueError("暂无活动可发布，请先在营销中心创建活动")
        lines = ["# 店铺活动", ""]
        for r in rows:
            lines.append(f"- {r[0]}（{r[1]}，{r[2]} 至 {r[3]}，{r[4]}）")
        return "活动页", "\n".join(lines)
    raise ValueError("发布类型须为 daily_report/selection/activity")


def publish(kind, title="", expires_days=30, actor=""):
    if kind not in PUBLISH_KINDS:
        raise ValueError("发布类型须为 daily_report/selection/activity")
    try:
        days = int(expires_days)
    except (TypeError, ValueError):
        raise ValueError("有效期天数须为数字")
    if days < 1 or days > 365:
        raise ValueError("有效期须在 1–365 天之间")
    default_title, raw = _content_for(kind)
    content, hits = sanitize_content(raw)
    title = (str(title or "").strip() or default_title)[:80]
    slug = new_slug()
    expires = (datetime.now(timezone.utc) + timedelta(days=days)).isoformat()
    ensure_schema()
    c = db.conn()
    try:
        cur = c.execute(
            "INSERT INTO gov_publications(slug,kind,title,content_md,status,"
            "expires_at,views,created_by,created_at,updated_at) "
            "VALUES(?,?,?,?, 'published', ?,0,?,?,?)",
            (slug, kind, title, content, expires, actor, now_iso(), now_iso()))
        c.commit()
        pid = cur.lastrowid
    finally:
        c.close()
    return {"id": pid, "slug": slug, "kind": kind,
            "kind_label": PUBLISH_KINDS[kind], "title": title,
            "status": "published", "expires_at": expires,
            "share_path": f"/api/governance/published/{slug}",
            "sanitized_hits": hits, "views": 0}


def list_publications():
    ensure_schema()
    c = db.conn()
    try:
        rows = c.execute("SELECT id, slug, kind, title, status, expires_at, "
                         "views, created_by, created_at FROM gov_publications "
                         "ORDER BY id DESC").fetchall()
    finally:
        c.close()
    now = now_iso()
    items = []
    for r in rows:
        expired = bool(r[5] and r[5] <= now)
        items.append({"id": r[0], "slug": r[1], "kind": r[2],
                      "kind_label": PUBLISH_KINDS.get(r[2], r[2]),
                      "title": r[3], "status": r[4], "expired": expired,
                      "expires_at": r[5], "views": r[6],
                      "created_by": r[7], "created_at": r[8],
                      "share_path": f"/api/governance/published/{r[1]}"})
    return {"items": items, "total": len(items),
            "note": "分享链接为随机 slug，不暴露内部 ID；内容发布时已脱敏"}


def set_publication_status(pub_id, status, actor=""):
    if status not in ("published", "offline"):
        raise ValueError("状态须为 published/offline")
    ensure_schema()
    c = db.conn()
    try:
        cur = c.execute("UPDATE gov_publications SET status=?, updated_at=? "
                        "WHERE id=?", (status, now_iso(), int(pub_id)))
        c.commit()
        if not cur.rowcount:
            raise ValueError("发布不存在")
        row = c.execute("SELECT slug, title FROM gov_publications WHERE id=?",
                        (int(pub_id),)).fetchone()
    finally:
        c.close()
    return {"id": int(pub_id), "slug": row[0], "title": row[1],
            "status": status}


def view_publication(slug):
    ensure_schema()
    c = db.conn()
    try:
        row = c.execute("SELECT id, kind, title, content_md, status, "
                        "expires_at, views FROM gov_publications WHERE slug=?",
                        (slug,)).fetchone()
        if not row:
            raise LookupError("分享链接不存在或已被删除")
        if row[4] != "published":
            raise LookupError("该页面已下线，暂不可访问")
        if row[5] and row[5] <= now_iso():
            raise LookupError("该分享链接已过期")
        c.execute("UPDATE gov_publications SET views=views+1 WHERE id=?",
                  (row[0],))
        c.commit()
    finally:
        c.close()
    return {"title": row[2], "kind": row[1],
            "kind_label": PUBLISH_KINDS.get(row[1], row[1]),
            "content_md": row[3], "views": row[6] + 1,
            "expires_at": row[5]}


# ---- Webhook ----
def _sign(secret, body_bytes, ts=None):
    ts = ts or int(time.time())
    sig = hmac.new(secret.encode(), f"{ts}.".encode() + body_bytes,
                   hashlib.sha256).hexdigest()
    return f"t={ts},v1={sig}"


def create_webhook(name, event, url, actor=""):
    name = str(name or "").strip()
    url = str(url or "").strip()
    if not name:
        raise ValueError("请填写订阅名称")
    if event not in WEBHOOK_EVENTS:
        raise ValueError(f"事件须为 {list(WEBHOOK_EVENTS)} 之一")
    if not (url.startswith("https://") or url.startswith("http://")):
        raise ValueError("回调 URL 须以 http(s):// 开头")
    secret = "whsec_" + secrets.token_hex(16)
    ensure_schema()
    c = db.conn()
    try:
        cur = c.execute(
            "INSERT INTO gov_webhooks(name,event,url,secret_enc,secret_prefix,"
            "enabled,created_by,created_at) VALUES(?,?,?,?,?,1,?,?)",
            (name[:60], event, url[:500], encrypt_secret(secret),
             secret[:10], actor, now_iso()))
        c.commit()
        wid = cur.lastrowid
    finally:
        c.close()
    return {"id": wid, "name": name[:60], "event": event, "url": url,
            "signing_secret_once": secret,
            "note": "签名密钥仅本次返回，请立即保存；列表接口不再回显"}


def list_webhooks():
    ensure_schema()
    c = db.conn()
    try:
        rows = c.execute("SELECT id, name, event, url, secret_prefix, "
                         "enabled, created_by, created_at, last_status, "
                         "last_at, deliveries FROM gov_webhooks ORDER BY id DESC").fetchall()
    finally:
        c.close()
    return {"items": [{"id": r[0], "name": r[1], "event": r[2], "url": r[3],
                       "secret_prefix": r[4] + "••••", "enabled": bool(r[5]),
                       "created_by": r[6], "created_at": r[7],
                       "last_status": r[8], "last_at": r[9],
                       "deliveries": r[10]} for r in rows],
            "events": list(WEBHOOK_EVENTS)}


def set_webhook_enabled(wid, enabled, actor=""):
    ensure_schema()
    c = db.conn()
    try:
        cur = c.execute("UPDATE gov_webhooks SET enabled=? WHERE id=?",
                        (1 if enabled else 0, int(wid)))
        c.commit()
        if not cur.rowcount:
            raise ValueError("Webhook 订阅不存在")
    finally:
        c.close()
    return {"id": int(wid), "enabled": bool(enabled)}


def delete_webhook(wid, actor=""):
    ensure_schema()
    c = db.conn()
    try:
        cur = c.execute("DELETE FROM gov_webhooks WHERE id=?", (int(wid),))
        c.commit()
        if not cur.rowcount:
            raise ValueError("Webhook 订阅不存在")
    finally:
        c.close()
    return {"deleted": True, "id": int(wid)}


def test_webhook(wid, actor=""):
    ensure_schema()
    c = db.conn()
    try:
        row = c.execute("SELECT url, secret_enc, event FROM gov_webhooks "
                        "WHERE id=?", (int(wid),)).fetchone()
    finally:
        c.close()
    if not row:
        raise ValueError("Webhook 订阅不存在")
    secret = decrypt_secret(row[1])
    body = json.dumps({"event": "test.ping", "source": "commercepilot",
                       "at": now_iso()}, ensure_ascii=False).encode()
    req = urllib.request.Request(row[0], data=body, method="POST", headers={
        "Content-Type": "application/json",
        "X-CommercePilot-Signature": _sign(secret, body)})
    status = ""
    try:
        with urllib.request.urlopen(req, timeout=3) as resp:
            status = f"HTTP {resp.status}"
        ok = True
    except Exception as e:  # 网络失败如实记录，不外抛异常原文
        status = f"投递失败：{type(e).__name__}"
        ok = False
    c = db.conn()
    try:
        c.execute("UPDATE gov_webhooks SET last_status=?, last_at=?, "
                  "deliveries=deliveries+1 WHERE id=?",
                  (status, now_iso(), int(wid)))
        c.commit()
    finally:
        c.close()
    return {"id": int(wid), "ok": ok, "status": status,
            "signature_header": "X-CommercePilot-Signature: t=<ts>,v1=<hmac>"}


def verify_signature(secret, body_bytes, header):
    try:
        parts = dict(p.split("=", 1) for p in header.split(","))
        expected = hmac.new(secret.encode(),
                            f"{parts['t']}.".encode() + body_bytes,
                            hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, parts.get("v1", ""))
    except Exception:
        return False


# ---- 开放 API 文档与集成聚合 ----
def open_api_docs():
    return {
        "title": "CommercePilot 开放 API（治理与集成）",
        "auth": "登录 Cookie（cp_session）或 API 令牌（开放平台创建，脱敏管理）；治理接口限 admin/owner 或具对应权限点的自定义角色",
        "endpoints": [
            {"method": "GET", "path": "/api/governance/overview",
             "desc": "治理概览指标", "example": "curl -b cookies.txt /api/governance/overview"},
            {"method": "GET", "path": "/api/governance/usage/summary?period=month",
             "desc": "用量汇总（按用户/部门/Agent/模型）",
             "example": "curl -b cookies.txt '/api/governance/usage/summary?period=month'"},
            {"method": "GET", "path": "/api/governance/usage/report.csv",
             "desc": "用量报表 CSV 导出", "example": "curl -b cookies.txt /api/governance/usage/report.csv -o usage.csv"},
            {"method": "POST", "path": "/api/governance/publish",
             "desc": "一键发布站内内容为分享链接",
             "example": "curl -b cookies.txt -X POST /api/governance/publish -d '{\"kind\":\"daily_report\"}'"},
            {"method": "GET", "path": "/api/governance/published/{slug}",
             "desc": "访问已发布页面（脱敏内容）", "example": "curl /api/governance/published/<slug>"},
            {"method": "POST", "path": "/api/gap/tokens",
             "desc": "创建 API 令牌（J 线实现，明文仅返回一次）",
             "example": "curl -b cookies.txt -X POST /api/gap/tokens -d '{\"name\":\"ERP 对接\"}'"},
            {"method": "POST", "path": "/api/governance/webhooks",
             "desc": "创建 Webhook 订阅（签名密钥仅返回一次）",
             "example": "curl -b cookies.txt -X POST /api/governance/webhooks -d '{\"name\":\"日报推送\",\"event\":\"report.daily\",\"url\":\"https://example.com/hook\"}'"},
            {"method": "GET", "path": "/api/governance/audit/search?action=&actor=",
             "desc": "审计检索（敏感操作高亮）", "example": "curl -b cookies.txt '/api/governance/audit/search?action=login_failed'"},
        ],
        "webhook_signature": "请求头 X-CommercePilot-Signature: t=<unix秒>,v1=<HMAC-SHA256(secret, t + '.' + body)>；接收方用创建时保存的签名密钥验签",
        "events": list(WEBHOOK_EVENTS),
    }


def integrations_overview():
    items = []
    try:
        from ..sources.registry import list_sources
        sources = list_sources()
        for s in sources.get("items", []):
            items.append({"id": s.get("id"), "name": s.get("name"),
                          "platform": s.get("platform"),
                          "kind": "数据源",
                          "status": s.get("status") or s.get("default_status") or "",
                          "config_entry": "集成管理 > 数据源与连接器",
                          "sync_record": s.get("last_checked") or "未同步"})
    except Exception:
        pass
    try:
        from ..connectors.service import connector_status
        cs = connector_status()
        for name, info in (cs.get("connectors") or {}).items():
            items.append({"id": name, "name": name, "platform": name,
                          "kind": "通知连接器",
                          "status": "connected" if info.get("configured")
                                    else "not_configured",
                          "config_entry": "集成管理 > 数据源与连接器",
                          "sync_record": info.get("last_at") or "未同步"})
    except Exception:
        pass
    # 通知平台适配器（deep2-notify）：实时读取注册表与配置状态
    try:
        from ..connectors import notify_dispatch
        for st in notify_dispatch.all_platform_status().get("platforms", []):
            items.append({"id": f"notify-{st.get('id')}", "name": st.get("name"),
                          "platform": st.get("id"), "kind": "通知平台",
                          "status": st.get("status") or "needs_config",
                          "config_entry": "集成管理 > 通知连接器",
                          "sync_record": st.get("last_delivery_at") or "未同步"})
    except Exception:
        pass
    # 项目管理平台适配器（deep2-pm）：实时读取注册表与配置状态
    try:
        from ..connectors import pm_base
        from ..connectors.pm_registry import get_pm_adapter, pm_platform_catalog
        for cat in pm_platform_catalog():
            cfg = pm_base.public_config(cat["id"], get_pm_adapter(cat["id"]))
            items.append({"id": f"pm-{cat['id']}", "name": cat.get("name"),
                          "platform": cat["id"], "kind": "项目管理平台",
                          "status": cfg.get("status") or "needs_config",
                          "config_entry": "集成管理 > 项目连接器",
                          "sync_record": cfg.get("last_sync_at") or "未同步"})
    except Exception:
        pass
    return {"items": items, "total": len(items),
            "note": "数据源、通知平台与项目管理平台状态实时读取；未配置平台明示待配置，配置入口见各行"}
