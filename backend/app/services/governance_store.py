"""治理控制台存储底座（deep2-governance，P 线）。

治理表（懒建，governance_* 前缀，与业务表隔离）：
- gov_kv：站点品牌/安全策略等键值配置
- gov_departments / gov_memberships：部门树与成员归属（含自定义角色）
- gov_custom_roles：自定义角色权限点
- gov_user_prefs：用户级偏好
- gov_quotas：用量配额（用户/部门/组织三档 scope）
- gov_publications：网页发布（脱敏快照 + slug + 访问统计）
- gov_webhooks：开放平台 Webhook 订阅（签名密钥 Fernet 加密存储）
- gov_asset_state：AI 资产上下线状态覆盖
- gov_terminal_flags：终端异常标记
- gov_employee_state：数字员工工作状态覆盖（启停）

会话/锁定/审计数据只读复用 auth/db 既有表，不改 auth 核心。
全部治理写动作经 audit_governance() 写审计（governance.*）。
密钥处理：Webhook 签名密钥 Fernet 加密（密钥文件 600），永不回显明文，
创建响应仅返回一次明文供对接方保存。
"""
import base64
import json
import os
import secrets
from datetime import datetime, timezone
from pathlib import Path

from .. import audit, db
from ..config import DATA_DIR
from . import perf_cache

# ---- 权限点目录（治理平面） ----
PERMISSION_POINTS = [
    {"key": "gov.overview.view", "label": "查看管理概览"},
    {"key": "gov.users.view", "label": "查看用户与详情"},
    {"key": "gov.users.manage", "label": "管理用户（经账号矩阵接口）"},
    {"key": "gov.org.manage", "label": "组织与角色管理"},
    {"key": "gov.security.manage", "label": "安全策略管理"},
    {"key": "gov.terminals.manage", "label": "终端管理（踢出/标记）"},
    {"key": "gov.brand.manage", "label": "站点品牌配置"},
    {"key": "gov.employees.view", "label": "查看数字员工"},
    {"key": "gov.employees.manage", "label": "数字员工启停"},
    {"key": "gov.assets.view", "label": "查看 AI 资产"},
    {"key": "gov.assets.manage", "label": "AI 资产上下线"},
    {"key": "gov.publish.manage", "label": "网页发布管理"},
    {"key": "gov.usage.view", "label": "查看用量"},
    {"key": "gov.usage.quota", "label": "配额设置"},
    {"key": "gov.stats.view", "label": "数据统计"},
    {"key": "gov.audit.view", "label": "审计检索"},
    {"key": "gov.audit.export", "label": "审计导出"},
    {"key": "gov.openplatform.manage", "label": "开放平台（令牌/Webhook）"},
    {"key": "gov.integrations.view", "label": "集成管理查看"},
]
ALL_POINTS = [p["key"] for p in PERMISSION_POINTS]

# 内置角色权限点：owner/admin 全量（owner 不可削减），operator 治理平面为空
# （运营账号仅可自助偏好与查看已发布页，治理接口一律 403）。
BUILTIN_ROLE_POINTS = {
    "owner": list(ALL_POINTS),
    "admin": list(ALL_POINTS),
    "operator": [],
}

# 敏感操作二次确认清单（动作 key → 中文名）；命中且请求未带 confirm=true
# 时返回 409 要求二次确认（前端 confirm 后重发）。
SENSITIVE_ACTIONS = {
    "security.policy.update": "修改安全策略",
    "terminals.kick": "远程踢出会话",
    "usage.quota.update": "修改用量配额",
    "publish.offline": "下线已发布网页",
    "webhook.delete": "删除 Webhook 订阅",
    "assets.offline": "下线 AI 资产",
    "employees.disable": "停用数字员工",
    "org.role.update": "修改角色权限",
}

# 审计敏感动作高亮口径（日志审计页标红/标黄）
SENSITIVE_AUDIT_PREFIXES = (
    "user.", "backup.restore", "access.denied", "login_failed",
    "login_rate_limited", "governance.security", "governance.terminals",
    "governance.quota", "governance.publish.offline",
    "governance.webhook", "governance.assets.offline",
    "governance.org", "settings.",
)


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def today_prefix():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def month_prefix():
    return datetime.now(timezone.utc).strftime("%Y-%m")


def ensure_schema():
    perf_cache.schema_once("governance", _create_schema)


def _create_schema():
    c = db.conn()
    c.executescript("""
    CREATE TABLE IF NOT EXISTS gov_kv(
        key TEXT PRIMARY KEY, value_json TEXT,
        updated_by TEXT, updated_at TEXT);
    CREATE TABLE IF NOT EXISTS gov_departments(
        id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT,
        parent_id INTEGER DEFAULT 0, sort INTEGER DEFAULT 0,
        created_by TEXT, created_at TEXT);
    CREATE TABLE IF NOT EXISTS gov_memberships(
        user_id INTEGER PRIMARY KEY, dept_id INTEGER DEFAULT 0,
        custom_role TEXT DEFAULT '', data_scope TEXT DEFAULT 'dept',
        updated_by TEXT, updated_at TEXT);
    CREATE TABLE IF NOT EXISTS gov_custom_roles(
        id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE,
        permissions_json TEXT, created_by TEXT, created_at TEXT);
    CREATE TABLE IF NOT EXISTS gov_user_prefs(
        user_id INTEGER PRIMARY KEY, prefs_json TEXT, updated_at TEXT);
    CREATE TABLE IF NOT EXISTS gov_quotas(
        scope_type TEXT, scope_id TEXT, monthly_calls INTEGER,
        monthly_tokens INTEGER, monthly_cost_cny REAL,
        over_action TEXT DEFAULT 'warn', updated_by TEXT, updated_at TEXT,
        PRIMARY KEY(scope_type, scope_id));
    CREATE TABLE IF NOT EXISTS gov_publications(
        id INTEGER PRIMARY KEY AUTOINCREMENT, slug TEXT UNIQUE,
        kind TEXT, title TEXT, content_md TEXT, status TEXT DEFAULT 'published',
        expires_at TEXT, views INTEGER DEFAULT 0,
        created_by TEXT, created_at TEXT, updated_at TEXT);
    CREATE TABLE IF NOT EXISTS gov_webhooks(
        id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, event TEXT,
        url TEXT, secret_enc TEXT, secret_prefix TEXT,
        enabled INTEGER DEFAULT 1, created_by TEXT, created_at TEXT,
        last_status TEXT, last_at TEXT, deliveries INTEGER DEFAULT 0);
    CREATE TABLE IF NOT EXISTS gov_asset_state(
        asset_key TEXT PRIMARY KEY, status TEXT,
        updated_by TEXT, updated_at TEXT);
    CREATE TABLE IF NOT EXISTS gov_terminal_flags(
        session_prefix TEXT PRIMARY KEY, flagged INTEGER DEFAULT 1,
        note TEXT, updated_by TEXT, updated_at TEXT);
    CREATE TABLE IF NOT EXISTS gov_employee_state(
        agent_id TEXT PRIMARY KEY, enabled INTEGER DEFAULT 1,
        updated_by TEXT, updated_at TEXT);
    """)
    c.commit()
    c.close()
    perf_cache.invalidate_table_set()


def audit_governance(actor, role, action, target_id="", detail=None, ip=""):
    """治理动作统一审计：action 形如 governance.xxx。"""
    return audit.record(actor or "anonymous", role or "",
                        f"governance.{action}", "governance",
                        str(target_id or ""), detail or {}, ip=ip)


# ---- KV 配置 ----
def kv_get(key, default=None):
    ensure_schema()
    c = db.conn()
    try:
        row = c.execute("SELECT value_json FROM gov_kv WHERE key=?",
                        (key,)).fetchone()
    finally:
        c.close()
    if not row:
        return default
    try:
        return json.loads(row[0])
    except (ValueError, TypeError):
        return default


def kv_set(key, value, actor=""):
    ensure_schema()
    c = db.conn()
    try:
        c.execute(
            "INSERT INTO gov_kv(key,value_json,updated_by,updated_at) "
            "VALUES(?,?,?,?) ON CONFLICT(key) DO UPDATE SET "
            "value_json=excluded.value_json, updated_by=excluded.updated_by, "
            "updated_at=excluded.updated_at",
            (key, json.dumps(value, ensure_ascii=False), actor, now_iso()))
        c.commit()
    finally:
        c.close()


def kv_meta(key):
    ensure_schema()
    c = db.conn()
    try:
        row = c.execute("SELECT updated_by, updated_at FROM gov_kv "
                        "WHERE key=?", (key,)).fetchone()
    finally:
        c.close()
    return {"updated_by": row[0], "updated_at": row[1]} if row else {
        "updated_by": None, "updated_at": None}


# ---- 密钥加密（Webhook 签名密钥，Fernet + 600 密钥文件） ----
def _chmod600(path: Path):
    try:
        os.chmod(path, 0o600)
    except Exception:
        pass


def _fernet():
    try:
        from cryptography.fernet import Fernet
    except Exception:
        return None
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    kp = DATA_DIR / ".governance.key"
    if kp.exists():
        return Fernet(kp.read_bytes().strip())
    key = Fernet.generate_key()
    kp.write_bytes(key)
    _chmod600(kp)
    return Fernet(key)


def encrypt_secret(plain: str) -> str:
    f = _fernet()
    if f is not None:
        return "fernet:" + f.encrypt(plain.encode()).decode()
    return "b64:" + base64.b64encode(plain.encode()).decode()


def decrypt_secret(token: str) -> str:
    if not token:
        return ""
    if token.startswith("fernet:"):
        f = _fernet()
        return f.decrypt(token[7:].encode()).decode() if f else ""
    if token.startswith("b64:"):
        return base64.b64decode(token[4:].encode()).decode()
    return ""


def new_slug() -> str:
    return secrets.token_urlsafe(9).replace("-", "").replace("_", "")[:12]


def mask_secret(value: str) -> str:
    if not value:
        return ""
    return f"{value[:4]}••••{value[-2:]}" if len(value) > 6 else "••••"
