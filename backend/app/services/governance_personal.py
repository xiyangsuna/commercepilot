"""个性化配置（deep2-governance）：用户级偏好 + 站点品牌。

用户偏好（本人自助）：主题/语言/时区/默认渠道/通知偏好，运营端读取
生效。站点品牌（admin 维护）：站点名称/Logo 文案/主题色，运营端与
管理后台标题区读取生效。默认值明示 is_default（待确认口径）。
"""
import json
import re

from .. import db
from .governance_store import ensure_schema, kv_get, kv_meta, kv_set, now_iso

THEMES = ("light", "dark", "system")
LANGUAGES = ("zh-CN", "en-US")
TIMEZONES = ["Asia/Shanghai", "Asia/Hong_Kong", "Asia/Taipei",
             "Asia/Singapore", "Asia/Tokyo", "Europe/London",
             "America/New_York", "America/Los_Angeles", "UTC"]
CHANNELS = ["taobao", "tmall", "jd", "pinduoduo", "douyin",
            "xiaohongshu", "amazon", "shopify", "other"]

DEFAULT_PREFS = {
    "theme": "light",
    "language": "zh-CN",
    "timezone": "Asia/Shanghai",
    "default_channel": "taobao",
    "notify_daily_report": True,
    "notify_approval": True,
    "notify_anomaly": True,
}

DEFAULT_BRAND = {
    "site_name": "CommercePilot",
    "logo_text": "CP",
    "theme_color": "#2563eb",
    "slogan": "多 Agent 电商运营团队",
}


def get_prefs(user_id):
    ensure_schema()
    c = db.conn()
    try:
        row = c.execute("SELECT prefs_json, updated_at FROM gov_user_prefs "
                        "WHERE user_id=?", (int(user_id),)).fetchone()
    finally:
        c.close()
    stored = {}
    if row:
        try:
            stored = json.loads(row[0] or "{}")
        except ValueError:
            stored = {}
    prefs = {**DEFAULT_PREFS, **{k: v for k, v in stored.items()
                                 if k in DEFAULT_PREFS}}
    return {"prefs": prefs, "is_default": not bool(stored),
            "updated_at": row[1] if row else None,
            "options": {"themes": list(THEMES), "languages": list(LANGUAGES),
                        "timezones": TIMEZONES, "channels": CHANNELS}}


def update_prefs(user_id, payload):
    if not isinstance(payload, dict) or not payload:
        raise ValueError("请至少修改一项偏好")
    current = get_prefs(user_id)["prefs"]
    cleaned = dict(current)
    for k, v in payload.items():
        if k not in DEFAULT_PREFS:
            raise ValueError(f"未知偏好项：{k}")
        if k == "theme" and v not in THEMES:
            raise ValueError("主题须为 light/dark/system")
        if k == "language" and v not in LANGUAGES:
            raise ValueError("语言须为 zh-CN/en-US")
        if k == "timezone" and v not in TIMEZONES:
            raise ValueError("时区不在支持列表")
        if k == "default_channel" and v not in CHANNELS:
            raise ValueError("默认渠道不在支持列表")
        if k.startswith("notify_") and not isinstance(v, bool):
            raise ValueError("通知偏好须为开关值")
        cleaned[k] = v
    ensure_schema()
    c = db.conn()
    try:
        c.execute("INSERT INTO gov_user_prefs(user_id,prefs_json,updated_at) "
                  "VALUES(?,?,?) ON CONFLICT(user_id) DO UPDATE SET "
                  "prefs_json=excluded.prefs_json, "
                  "updated_at=excluded.updated_at",
                  (int(user_id), json.dumps(cleaned, ensure_ascii=False),
                   now_iso()))
        c.commit()
    finally:
        c.close()
    return get_prefs(user_id)


def get_brand():
    stored = kv_get("site_brand") or {}
    brand = {**DEFAULT_BRAND, **{k: v for k, v in stored.items()
                                 if k in DEFAULT_BRAND}}
    return {"brand": brand, "is_default": not bool(stored),
            **kv_meta("site_brand")}


def update_brand(payload, actor=""):
    if not isinstance(payload, dict) or not payload:
        raise ValueError("请至少修改一项品牌配置")
    cleaned = dict(get_brand()["brand"])
    for k, v in payload.items():
        if k not in DEFAULT_BRAND:
            raise ValueError(f"未知品牌项：{k}")
        v = str(v or "").strip()
        if k == "site_name" and (not v or len(v) > 40):
            raise ValueError("站点名称须为 1–40 字")
        if k == "logo_text" and len(v) > 8:
            raise ValueError("Logo 文案最多 8 字")
        if k == "theme_color" and not re.match(r"^#[0-9a-fA-F]{6}$", v):
            raise ValueError("主题色须为 #RRGGBB 格式")
        if k == "slogan" and len(v) > 60:
            raise ValueError("标语最多 60 字")
        cleaned[k] = v
    kv_set("site_brand", cleaned, actor)
    return get_brand()
