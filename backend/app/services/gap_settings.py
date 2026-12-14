"""店铺设置与 API 令牌（deep2-gap）。

店铺设置：店铺名、默认渠道、时区、货币、联系方式、公告。未设置时
返回明示默认值并标记 is_default（待商家确认），不冒充真实参数。
时区/货币校验走白名单，避免非法值污染全站展示口径。

API 令牌：创建时明文仅返回一次；服务端只存 SHA-256 哈希；列表
脱敏（前缀 cp_ + 前 4 位 + 掩码）；支持吊销、过期与校验端点。
明文绝不落库、不进日志、不进列表响应。
"""
import hashlib
import json
import secrets
from datetime import datetime, timedelta, timezone

from .. import db
from . import perf_cache

TIMEZONES = ["Asia/Shanghai", "Asia/Hong_Kong", "Asia/Taipei",
             "Asia/Singapore", "Asia/Tokyo", "Europe/London",
             "America/New_York", "America/Los_Angeles", "UTC"]
CURRENCIES = ["CNY", "USD", "EUR", "JPY", "HKD", "GBP"]
CHANNELS = ["taobao", "tmall", "jd", "pinduoduo", "douyin",
            "xiaohongshu", "amazon", "shopify", "other"]

DEFAULTS = {
    "shop_name": "",
    "default_channel": "taobao",
    "timezone": "Asia/Shanghai",
    "currency": "CNY",
    "contact": "",
    "announcement": "",
}


def _now():
    return datetime.now(timezone.utc).isoformat()


def ensure_gap_settings_schema():
    perf_cache.schema_once("gap_settings", _create_schema)


def _create_schema():
    c = db.conn()
    c.executescript("""
    CREATE TABLE IF NOT EXISTS gap_shop_settings(
        key TEXT PRIMARY KEY, value_json TEXT,
        updated_at TEXT, updated_by TEXT);
    CREATE TABLE IF NOT EXISTS gap_api_tokens(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT, token_hash TEXT UNIQUE, prefix TEXT,
        scopes TEXT, created_by TEXT, created_at TEXT,
        expires_at TEXT, last_used_at TEXT, revoked_at TEXT);
    """)
    c.commit()
    c.close()
    perf_cache.invalidate_table_set()


def get_settings():
    ensure_gap_settings_schema()
    c = db.conn()
    try:
        rows = c.execute("SELECT key,value_json,updated_at,updated_by "
                         "FROM gap_shop_settings").fetchall()
    finally:
        c.close()
    stored = {}
    meta = {}
    for r in rows:
        try:
            stored[r["key"]] = json.loads(r["value_json"])
        except (ValueError, TypeError):
            stored[r["key"]] = r["value_json"]
        meta[r["key"]] = {"updated_at": r["updated_at"],
                          "updated_by": r["updated_by"]}
    out = {}
    for k, default in DEFAULTS.items():
        if k in stored:
            out[k] = stored[k]
        else:
            out[k] = default
    return {"settings": out,
            "is_default": {k: k not in stored for k in DEFAULTS},
            "meta": meta,
            "options": {"timezones": TIMEZONES, "currencies": CURRENCIES,
                        "channels": CHANNELS},
            "notice": ("以下为系统默认值（待确认）：请在店铺设置中填写"
                       "真实店铺资料后保存，默认值将不再生效。"
                       if len(stored) < len(DEFAULTS) else None)}


def update_settings(payload, actor=""):
    ensure_gap_settings_schema()
    if not isinstance(payload, dict) or not payload:
        raise ValueError("请至少填写一项设置")
    cleaned = {}
    for k, v in payload.items():
        if k not in DEFAULTS:
            raise ValueError(f"未知设置项：{k}")
        v = str(v or "").strip()
        if k == "timezone" and v not in TIMEZONES:
            raise ValueError(f"时区不在支持列表：{v}")
        if k == "currency" and v not in CURRENCIES:
            raise ValueError(f"货币不在支持列表：{v}")
        if k == "default_channel" and v not in CHANNELS:
            raise ValueError(f"渠道不在支持列表：{v}")
        if k == "shop_name" and len(v) > 60:
            raise ValueError("店铺名称过长（最多 60 字）")
        cleaned[k] = v
    c = db.conn()
    try:
        for k, v in cleaned.items():
            c.execute(
                "INSERT INTO gap_shop_settings(key,value_json,updated_at,"
                "updated_by) VALUES(?,?,?,?) ON CONFLICT(key) DO UPDATE "
                "SET value_json=excluded.value_json,"
                "updated_at=excluded.updated_at,updated_by=excluded.updated_by",
                (k, json.dumps(v, ensure_ascii=False), _now(), actor))
        c.commit()
    finally:
        c.close()
    return get_settings()


# ---- API 令牌 ----

def _hash(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_token(name, actor="", expires_days=90):
    ensure_gap_settings_schema()
    name = str(name or "").strip()
    if not name:
        raise ValueError("请填写令牌名称（如：ERP 对接）")
    if len(name) > 40:
        raise ValueError("令牌名称过长（最多 40 字）")
    try:
        days = int(expires_days)
    except (TypeError, ValueError):
        raise ValueError("有效期天数必须是数字")
    if days < 1 or days > 365:
        raise ValueError("有效期须在 1–365 天之间")
    token = "cp_" + secrets.token_urlsafe(32)
    expires = (datetime.now(timezone.utc) + timedelta(days=days)).isoformat()
    c = db.conn()
    try:
        cur = c.execute(
            "INSERT INTO gap_api_tokens(name,token_hash,prefix,scopes,"
            "created_by,created_at,expires_at) VALUES(?,?,?,?,?,?,?)",
            (name, _hash(token), token[:7], "read", actor, _now(), expires))
        c.commit()
        tid = cur.lastrowid
    finally:
        c.close()
    # 明文仅此一次返回；调用方不得落盘
    return {"id": tid, "name": name, "token": token,
            "masked": _mask(token[:7]), "expires_at": expires,
            "notice": "令牌明文仅显示这一次，请立即保存；关闭后无法再查看。"}


def _mask(prefix):
    return f"{prefix}••••••••"


def list_tokens(actor="", is_admin=False):
    ensure_gap_settings_schema()
    c = db.conn()
    try:
        if is_admin:
            rows = c.execute("SELECT * FROM gap_api_tokens "
                             "ORDER BY created_at DESC").fetchall()
        else:
            rows = c.execute(
                "SELECT * FROM gap_api_tokens WHERE created_by=? "
                "ORDER BY created_at DESC", (actor,)).fetchall()
    finally:
        c.close()
    items = []
    now = datetime.now(timezone.utc)
    for r in rows:
        d = dict(r)
        d.pop("token_hash", None)
        d["masked"] = _mask(d.get("prefix") or "cp_")
        expired = False
        if d.get("expires_at"):
            try:
                expired = datetime.fromisoformat(d["expires_at"]) < now
            except ValueError:
                expired = False
        d["status"] = ("revoked" if d.get("revoked_at")
                       else "expired" if expired else "active")
        d["status_label"] = {"active": "生效中", "revoked": "已吊销",
                             "expired": "已过期"}[d["status"]]
        items.append(d)
    notice = None
    if not items:
        notice = "暂无 API 令牌：为自有脚本或 ERP 对接创建令牌后会出现在这里（明文仅创建时显示一次）。"
    return {"items": items, "total": len(items), "notice": notice}


def revoke_token(token_id, actor="", is_admin=False):
    ensure_gap_settings_schema()
    c = db.conn()
    try:
        row = c.execute("SELECT * FROM gap_api_tokens WHERE id=?",
                        (token_id,)).fetchone()
        if row is None:
            raise ValueError("令牌不存在")
        if not is_admin and row["created_by"] != actor:
            raise ValueError("只能吊销自己创建的令牌")
        if row["revoked_at"]:
            return {"id": token_id, "status": "revoked", "changed": False}
        c.execute("UPDATE gap_api_tokens SET revoked_at=? WHERE id=?",
                  (_now(), token_id))
        c.commit()
    finally:
        c.close()
    return {"id": token_id, "status": "revoked", "changed": True}


def verify_token(token):
    """校验令牌（供外部脚本探活）；只回有效性与归属，不回哈希。"""
    ensure_gap_settings_schema()
    token = str(token or "").strip()
    if not token:
        return {"valid": False, "reason": "未提供令牌"}
    c = db.conn()
    try:
        row = c.execute("SELECT * FROM gap_api_tokens WHERE token_hash=?",
                        (_hash(token),)).fetchone()
        if row is None:
            return {"valid": False, "reason": "令牌无效"}
        if row["revoked_at"]:
            return {"valid": False, "reason": "令牌已吊销"}
        if row["expires_at"] and datetime.fromisoformat(row["expires_at"]) < datetime.now(timezone.utc):
            return {"valid": False, "reason": "令牌已过期"}
        c.execute("UPDATE gap_api_tokens SET last_used_at=? WHERE id=?",
                  (_now(), row["id"]))
        c.commit()
        return {"valid": True, "name": row["name"],
                "created_by": row["created_by"], "scopes": row["scopes"]}
    finally:
        c.close()
