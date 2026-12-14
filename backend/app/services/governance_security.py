"""安全管控与用户终端（deep2-governance）。

策略存 gov_kv（security_policy）：登录锁定阈值/时长、密码策略、会话
超时、IP 白名单开关与名单、异常登录告警开关、敏感操作二次确认开关。
生效口径（如实标注）：IP 白名单对治理接口即时强制；锁定/密码/会话
超时与 auth 既有 env 机制并行回读（effective 字段给出当前生效来源，
协调者把 auth 读取切到本策略后全站生效，见汇报对齐点）。
终端：sessions 表为数据源（设备/IP 取最近登录审计补全并标注来源），
支持远程踢出与异常标记；异常登录告警由审计 login_failed/
login_rate_limited/access.denied 聚合计算。
"""
import ipaddress
import os
from datetime import datetime, timedelta, timezone

from .. import db
from .governance_store import (SENSITIVE_ACTIONS, ensure_schema, kv_get,
                               kv_meta, kv_set, now_iso)

DEFAULT_POLICY = {
    "login_fail_limit": 5,
    "login_lock_seconds": 300,
    "password_min_length": 8,
    "password_require_letter_digit": True,
    "session_ttl_hours": 168,
    "ip_whitelist_enabled": False,
    "ip_whitelist": [],
    "anomaly_alert_enabled": True,
    "anomaly_fail_threshold": 5,
    "sensitive_confirm_enabled": True,
}


def get_policy():
    stored = kv_get("security_policy") or {}
    policy = {**DEFAULT_POLICY, **{k: v for k, v in stored.items()
                                   if k in DEFAULT_POLICY}}
    return {
        "policy": policy,
        "is_default": not bool(stored),
        **kv_meta("security_policy"),
        "effective": {
            "login_fail_limit": _env_int("LOGIN_FAIL_LIMIT",
                                         policy["login_fail_limit"]),
            "login_lock_seconds": _env_int("LOGIN_LOCK_SECONDS",
                                           policy["login_lock_seconds"]),
            "session_ttl_hours": _env_int("SESSION_TTL_HOURS",
                                          policy["session_ttl_hours"]),
            "ip_whitelist": "治理接口即时强制" if policy["ip_whitelist_enabled"]
                            else "未开启",
            "note": "锁定/会话超时由 auth 回读本策略生效（部署环境变量显式设置时优先）；IP 白名单对治理接口即时强制",
        },
        "sensitive_actions": [{"key": k, "label": v}
                              for k, v in SENSITIVE_ACTIONS.items()],
    }


def _env_int(name, default):
    try:
        return max(1, int(os.environ.get(name, "") or default))
    except ValueError:
        return default


def update_policy(payload, actor=""):
    if not isinstance(payload, dict) or not payload:
        raise ValueError("请至少修改一项安全策略")
    current = get_policy()["policy"]
    cleaned = dict(current)
    for k, v in payload.items():
        if k not in DEFAULT_POLICY:
            raise ValueError(f"未知策略项：{k}")
        if k in ("login_fail_limit", "anomaly_fail_threshold"):
            v = _as_int(v, k, 1, 50)
        elif k == "login_lock_seconds":
            v = _as_int(v, k, 30, 86400)
        elif k == "password_min_length":
            v = _as_int(v, k, 6, 64)
        elif k == "session_ttl_hours":
            v = _as_int(v, k, 1, 24 * 30)
        elif k in ("password_require_letter_digit", "ip_whitelist_enabled",
                   "anomaly_alert_enabled", "sensitive_confirm_enabled"):
            if not isinstance(v, bool):
                raise ValueError(f"{k} 须为开关值")
        elif k == "ip_whitelist":
            if not isinstance(v, list):
                raise ValueError("IP 白名单须为列表")
            v = [str(x).strip() for x in v if str(x).strip()]
            for item in v:
                _validate_ip_entry(item)
            if len(v) > 50:
                raise ValueError("IP 白名单最多 50 条")
        cleaned[k] = v
    if cleaned["ip_whitelist_enabled"] and not cleaned["ip_whitelist"]:
        raise ValueError("开启 IP 白名单前请先填写至少一条 IP 或网段")
    kv_set("security_policy", cleaned, actor)
    return get_policy()


def _as_int(v, key, lo, hi):
    try:
        v = int(v)
    except (TypeError, ValueError):
        raise ValueError(f"{key} 须为数字")
    if v < lo or v > hi:
        raise ValueError(f"{key} 须在 {lo}–{hi} 之间")
    return v


def _validate_ip_entry(entry):
    try:
        ipaddress.ip_network(entry, strict=False)
        return
    except ValueError:
        pass
    # 非 IP 主机标识（如测试客户端标识）允许精确匹配登记
    if entry.replace("-", "").replace("_", "").replace(".", "").isalnum() \
            and len(entry) <= 64:
        return
    raise ValueError(f"IP 白名单条目不合法：{entry}")


def ip_allowed(ip):
    """治理面 IP 白名单判定：未开启恒允许；开启后精确 IP/CIDR/主机标识匹配。"""
    policy = get_policy()["policy"]
    if not policy["ip_whitelist_enabled"]:
        return True
    ip = str(ip or "")
    for entry in policy["ip_whitelist"]:
        if entry == ip:
            return True
        try:
            net = ipaddress.ip_network(entry, strict=False)
            if ipaddress.ip_address(ip) in net:
                return True
        except ValueError:
            continue
    return False


def sensitive_confirm_required(action_key):
    policy = get_policy()["policy"]
    return bool(policy["sensitive_confirm_enabled"]
                and action_key in SENSITIVE_ACTIONS)


# ---- 用户终端 ----
def _last_login_ip(username):
    c = db.conn()
    try:
        row = c.execute(
            "SELECT ip, created_at FROM audit_log WHERE actor=? AND "
            "action='login_success' ORDER BY id DESC LIMIT 1",
            (username,)).fetchone()
    finally:
        c.close()
    return (row[0], row[1]) if row else ("", "")


def list_terminals():
    ensure_schema()
    now = now_iso()
    c = db.conn()
    try:
        rows = c.execute(
            "SELECT s.token_hash, s.user_id, s.created_at, s.expires_at, "
            "s.last_seen_at, u.username, u.role FROM sessions s "
            "JOIN users u ON u.id=s.user_id WHERE s.expires_at>? "
            "ORDER BY s.last_seen_at DESC", (now,)).fetchall()
        flags = {r[0]: {"flagged": bool(r[1]), "note": r[2]}
                 for r in c.execute(
                     "SELECT session_prefix, flagged, note "
                     "FROM gov_terminal_flags").fetchall()}
    finally:
        c.close()
    items = []
    for r in rows:
        prefix = r[0][:16]
        ip, login_at = _last_login_ip(r[5])
        flag = flags.get(prefix, {"flagged": False, "note": ""})
        items.append({
            "session_id": prefix, "user_id": r[1], "username": r[5],
            "role": r[6], "ip": ip or "未记录",
            "ip_source": "最近登录审计" if ip else "无登录审计记录",
            "device": "浏览器会话（Cookie）",
            "created_at": r[2], "expires_at": r[3],
            "last_seen_at": r[4], "last_login_at": login_at,
            "flagged": flag["flagged"], "flag_note": flag["note"] or "",
        })
    return {"items": items, "total": len(items),
            "flagged_count": sum(1 for i in items if i["flagged"]),
            "note": "设备/IP 由最近登录审计补全（会话表不存设备指纹），来源已标注"}


def kick_session(session_prefix, actor=""):
    ensure_schema()
    c = db.conn()
    try:
        rows = c.execute(
            "SELECT s.token_hash, u.username FROM sessions s JOIN users u "
            "ON u.id=s.user_id").fetchall()
        target = None
        for token_hash, username in rows:
            if token_hash[:16] == session_prefix:
                target = (token_hash, username)
                break
        if not target:
            raise ValueError("会话不存在或已失效")
        c.execute("DELETE FROM sessions WHERE token_hash=?", (target[0],))
        c.execute("DELETE FROM gov_terminal_flags WHERE session_prefix=?",
                  (session_prefix,))
        c.commit()
    finally:
        c.close()
    return {"kicked": True, "session_id": session_prefix,
            "username": target[1]}


def flag_terminal(session_prefix, flagged, note="", actor=""):
    ensure_schema()
    c = db.conn()
    try:
        exists = c.execute(
            "SELECT 1 FROM sessions WHERE substr(token_hash,1,16)=?",
            (session_prefix,)).fetchone()
        if not exists:
            raise ValueError("会话不存在或已失效")
        c.execute(
            "INSERT INTO gov_terminal_flags(session_prefix,flagged,note,"
            "updated_by,updated_at) VALUES(?,?,?,?,?) ON CONFLICT(session_prefix) "
            "DO UPDATE SET flagged=excluded.flagged, note=excluded.note, "
            "updated_by=excluded.updated_by, updated_at=excluded.updated_at",
            (session_prefix, 1 if flagged else 0, str(note or "")[:200],
             actor, now_iso()))
        c.commit()
    finally:
        c.close()
    return {"session_id": session_prefix, "flagged": bool(flagged),
            "note": str(note or "")[:200]}


# ---- 异常登录告警与登录历史 ----
def anomaly_alerts(hours=24):
    policy = get_policy()["policy"]
    if not policy["anomaly_alert_enabled"]:
        return {"items": [], "enabled": False,
                "note": "异常登录告警已关闭（安全策略中可开启）"}
    since = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
    c = db.conn()
    try:
        fails = c.execute(
            "SELECT actor, ip, COUNT(*) n FROM audit_log WHERE "
            "action IN ('login_failed','login_rate_limited') AND created_at>=? "
            "GROUP BY actor, ip ORDER BY n DESC", (since,)).fetchall()
        denied = c.execute(
            "SELECT actor, COUNT(*) n FROM audit_log WHERE "
            "action='access.denied' AND created_at>=? GROUP BY actor "
            "ORDER BY n DESC", (since,)).fetchall()
        lockouts = []
        has = c.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                        "AND name='login_lockouts'").fetchone()
        if has:
            lockouts = c.execute(
                "SELECT ip, username, failures, locked_until FROM "
                "login_lockouts WHERE locked_until IS NOT NULL AND "
                "locked_until>?", (now_iso(),)).fetchall()
    finally:
        c.close()
    items = []
    threshold = policy["anomaly_fail_threshold"]
    for actor, ip, n in fails:
        if n >= threshold:
            items.append({"kind": "login_failures", "level": "高",
                          "actor": actor, "ip": ip, "count": n,
                          "detail": f"近 {hours} 小时登录失败 {n} 次（阈值 {threshold}）"})
    for actor, n in denied:
        items.append({"kind": "access_denied", "level": "中", "actor": actor,
                      "ip": "", "count": n,
                      "detail": f"近 {hours} 小时越权访问被拒 {n} 次"})
    for ip, username, failures, locked_until in lockouts:
        items.append({"kind": "locked", "level": "高", "actor": username,
                      "ip": ip, "count": failures,
                      "detail": f"账号锁定中，至 {locked_until}"})
    return {"items": items, "enabled": True, "hours": hours,
            "threshold": threshold, "total": len(items)}


def login_history(username, limit=50):
    c = db.conn()
    try:
        rows = c.execute(
            "SELECT action, ip, created_at, detail_json FROM audit_log "
            "WHERE actor=? AND action IN ('login_success','login_failed',"
            "'login_rate_limited','logout') ORDER BY id DESC LIMIT ?",
            (username, int(limit))).fetchall()
    finally:
        c.close()
    import json as _json
    items = []
    for action, ip, created_at, detail in rows:
        try:
            d = _json.loads(detail or "{}")
        except ValueError:
            d = {}
        items.append({"action": action, "ip": ip, "created_at": created_at,
                      "reason": d.get("reason", "")})
    return {"items": items, "total": len(items)}
