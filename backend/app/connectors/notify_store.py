"""连接器配置中心与投递账本（deep2-notify）。

存储（SQLite，经既有 db.conn 连接，表由本模块幂等创建）：
- notify_platform_config：逐平台配置（Fernet 加密 JSON）+ 启用开关
- notify_rules：事件→平台推送规则（platforms_json 为 null 表示全部已启用平台）
- notify_deliveries：投递运行记录与重试队列（中文失败原因、退避时间、尝试数）
- notify_inbound_log：入站回调归一化事件日志（只存脱敏摘要）

密钥口径：配置值加密落库（密钥文件 backend/data/notify_config.key，600 权限；
或 env NOTIFY_CONFIG_KEY）；API 只回脱敏值；日志与运行记录不落密钥与 webhook 全址。
配置解析优先级：配置中心 > 环境变量（env 名与配置字段 key 相同）。
"""
import json
import os
import stat
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from .. import db
from .base import env, now_iso
from .connector_base import EVENT_KINDS

_lock = threading.Lock()
_schema_ready_paths: set = set()

MAX_ATTEMPTS = 5
BACKOFF_S = (30, 120, 600, 1800, 3600)

DELIVERY_QUEUED = "queued"
DELIVERY_SENT = "sent"
DELIVERY_RETRY_WAIT = "retry_wait"
DELIVERY_DEAD = "dead"
DELIVERY_SKIPPED = "skipped"


def _ensure_schema() -> None:
    from ..config import db_path, db_identity
    # 缓存键含 schema 代次：核心 schema 重建后通知表自动补建
    path = (db_identity(), db.schema_generation())
    if path in _schema_ready_paths:
        return
    with _lock:
        if path in _schema_ready_paths:
            return
        c = db.conn()
        try:
            c.executescript("""
            CREATE TABLE IF NOT EXISTS notify_platform_config(
                platform TEXT PRIMARY KEY, config_enc TEXT, enabled INTEGER DEFAULT 1,
                updated_at TEXT);
            CREATE TABLE IF NOT EXISTS notify_rules(
                event_kind TEXT PRIMARY KEY, platforms_json TEXT,
                enabled INTEGER DEFAULT 1, updated_at TEXT);
            CREATE TABLE IF NOT EXISTS notify_deliveries(
                id TEXT PRIMARY KEY, event_kind TEXT, platform TEXT, status TEXT,
                attempts INTEGER DEFAULT 0, max_attempts INTEGER DEFAULT 5,
                next_retry_at TEXT, last_error_zh TEXT, category_zh TEXT,
                payload_json TEXT, task_id TEXT, created_at TEXT, updated_at TEXT);
            CREATE TABLE IF NOT EXISTS notify_inbound_log(
                id INTEGER PRIMARY KEY AUTOINCREMENT, platform TEXT, event_type TEXT,
                task_id TEXT, decision TEXT, actor TEXT, handled INTEGER,
                detail TEXT, created_at TEXT);
            """)
            c.commit()
        finally:
            c.close()
        _schema_ready_paths.add(path)


def reset_store_schema_flag() -> None:
    """测试隔离：切换临时 DB 后允许重建表。"""
    _schema_ready_paths.clear()


# ---- 加密（Fernet，借 cryptography；口径与 model_providers 一致） ----

def _key_path() -> Path:
    from ..config import db_path
    return Path(db_path()).parent / "notify_config.key"


def _fernet():
    try:
        from cryptography.fernet import Fernet
    except ImportError:
        return None
    env_key = env("NOTIFY_CONFIG_KEY")
    if env_key:
        return Fernet(env_key.encode())
    kp = _key_path()
    kp.parent.mkdir(parents=True, exist_ok=True)
    if kp.exists():
        return Fernet(kp.read_bytes().strip())
    key = Fernet.generate_key()
    kp.write_bytes(key)
    try:
        os.chmod(kp, stat.S_IRUSR | stat.S_IWUSR)
    except OSError:
        pass
    return Fernet(key)


def encryption_mode() -> str:
    return "fernet" if _fernet() is not None else "unavailable"


def _encrypt(plain: str) -> str:
    f = _fernet()
    if f is None:
        raise RuntimeError("cryptography 不可用，拒绝明文存储连接器密钥")
    return f.encrypt(plain.encode("utf-8")).decode("utf-8")


def _decrypt(token: str) -> str:
    f = _fernet()
    if f is None or not token:
        return ""
    try:
        return f.decrypt(token.encode("utf-8")).decode("utf-8")
    except Exception:
        return ""


def mask_value(value: str, secret: bool = True) -> str:
    """脱敏展示：密钥只露尾 4 位；URL 露协议+主机+尾 4 位。"""
    v = str(value or "")
    if not v:
        return ""
    if not secret:
        return v
    tail = v[-4:] if len(v) > 4 else ""
    if "://" in v:
        head = v.split("://", 1)[0] + "://"
        host = v.split("://", 1)[1].split("/", 1)[0]
        return f"{head}{host}/••••{tail}"
    return f"••••{tail}"


# ---- 平台配置 ----

def save_platform_config(platform: str, config: dict, enabled: bool = None) -> dict:
    _ensure_schema()
    current = get_platform_record(platform)
    merged = dict(current["config"]) if current else {}
    for k, v in (config or {}).items():
        if v is None:
            continue
        v = str(v).strip()
        if v == "":
            merged.pop(k, None)          # 空串=清除该字段
        elif "••••" in v:
            continue                      # 脱敏占位回传不覆盖真实值
        else:
            merged[k] = v
    en = current["enabled"] if current else True
    if enabled is not None:
        en = bool(enabled)
    c = db.conn()
    try:
        c.execute(
            "INSERT INTO notify_platform_config(platform, config_enc, enabled, updated_at)"
            " VALUES(?,?,?,?) ON CONFLICT(platform) DO UPDATE SET"
            " config_enc=excluded.config_enc, enabled=excluded.enabled,"
            " updated_at=excluded.updated_at",
            (platform, _encrypt(json.dumps(merged, ensure_ascii=False)),
             1 if en else 0, now_iso()))
        c.commit()
    finally:
        c.close()
    return {"platform": platform, "enabled": en,
            "config_keys": sorted(merged.keys())}


def get_platform_record(platform: str) -> Optional[dict]:
    _ensure_schema()
    c = db.conn()
    try:
        row = c.execute(
            "SELECT config_enc, enabled, updated_at FROM notify_platform_config"
            " WHERE platform=?", (platform,)).fetchone()
    finally:
        c.close()
    if not row:
        return None
    try:
        config = json.loads(_decrypt(row["config_enc"]) or "{}")
    except ValueError:
        config = {}
    return {"platform": platform, "config": config,
            "enabled": bool(row["enabled"]), "updated_at": row["updated_at"]}


def resolve_config(platform: str, fields: list) -> tuple:
    """解析生效配置：配置中心 > env。返回 (cfg, enabled, source_map)。"""
    record = get_platform_record(platform)
    stored = record["config"] if record else {}
    enabled = record["enabled"] if record else True
    cfg, sources = {}, {}
    for f in fields:
        v = stored.get(f.key)
        if v is not None and str(v).strip() != "":
            cfg[f.key] = str(v).strip()
            sources[f.key] = "store"
        elif env(f.key):
            cfg[f.key] = env(f.key)
            sources[f.key] = "env"
    return cfg, enabled, sources


def masked_config(platform: str, fields: list) -> dict:
    cfg, enabled, sources = resolve_config(platform, fields)
    values = {}
    for f in fields:
        raw = cfg.get(f.key, "")
        values[f.key] = {
            "value": mask_value(raw, secret=f.secret) if raw else "",
            "set": bool(raw), "source": sources.get(f.key, ""),
        }
    return {"platform": platform, "enabled": enabled, "values": values}


# ---- 推送规则 ----

def get_rules() -> dict:
    _ensure_schema()
    c = db.conn()
    try:
        rows = c.execute(
            "SELECT event_kind, platforms_json, enabled FROM notify_rules").fetchall()
    finally:
        c.close()
    stored = {r["event_kind"]: r for r in rows}
    rules = {}
    for kind in EVENT_KINDS:
        r = stored.get(kind)
        if r is None:
            rules[kind] = {"platforms": None, "enabled": True}   # 默认全部
        else:
            platforms = json.loads(r["platforms_json"]) \
                if r["platforms_json"] else None
            rules[kind] = {"platforms": platforms,
                           "enabled": bool(r["enabled"])}
    return rules


def save_rules(rules: dict) -> dict:
    _ensure_schema()
    c = db.conn()
    try:
        for kind, rule in (rules or {}).items():
            if kind not in EVENT_KINDS:
                continue
            platforms = rule.get("platforms")
            c.execute(
                "INSERT INTO notify_rules(event_kind, platforms_json, enabled, updated_at)"
                " VALUES(?,?,?,?) ON CONFLICT(event_kind) DO UPDATE SET"
                " platforms_json=excluded.platforms_json, enabled=excluded.enabled,"
                " updated_at=excluded.updated_at",
                (kind, json.dumps(platforms) if platforms is not None else None,
                 1 if rule.get("enabled", True) else 0, now_iso()))
        c.commit()
    finally:
        c.close()
    return get_rules()


# ---- 投递运行记录与重试队列 ----

def _next_retry(attempts: int, now: datetime = None) -> str:
    now = now or datetime.now(timezone.utc)
    delay = BACKOFF_S[min(max(attempts - 1, 0), len(BACKOFF_S) - 1)]
    return (now + timedelta(seconds=delay)).isoformat()


def create_delivery(event_kind: str, platform: str, payload: dict,
                    task_id: str = "") -> str:
    _ensure_schema()
    did = f"NTF-{uuid.uuid4().hex[:12]}"
    now = now_iso()
    c = db.conn()
    try:
        c.execute(
            "INSERT INTO notify_deliveries(id, event_kind, platform, status,"
            " attempts, max_attempts, next_retry_at, last_error_zh, category_zh,"
            " payload_json, task_id, created_at, updated_at)"
            " VALUES(?,?,?,?,0,?,NULL,'','',?,?,?,?)",
            (did, event_kind, platform, DELIVERY_QUEUED, MAX_ATTEMPTS,
             json.dumps(payload or {}, ensure_ascii=False), task_id, now, now))
        c.commit()
    finally:
        c.close()
    return did


def record_attempt(delivery_id: str, result: dict,
                   now: datetime = None) -> dict:
    """记录一次投递尝试结果；失败且可重试→retry_wait（退避），超限→dead。"""
    _ensure_schema()
    c = db.conn()
    try:
        row = c.execute("SELECT attempts, max_attempts FROM notify_deliveries"
                        " WHERE id=?", (delivery_id,)).fetchone()
        if not row:
            return {}
        attempts = int(row["attempts"]) + 1
        max_attempts = int(row["max_attempts"])
        if result.get("ok"):
            status, next_retry = DELIVERY_SENT, None
        elif result.get("status") in ("needs_config", "disabled"):
            status, next_retry = DELIVERY_SKIPPED, None
        elif result.get("retryable") and attempts < max_attempts:
            status, next_retry = DELIVERY_RETRY_WAIT, _next_retry(attempts, now)
        else:
            status, next_retry = DELIVERY_DEAD, None
        c.execute(
            "UPDATE notify_deliveries SET status=?, attempts=?, next_retry_at=?,"
            " last_error_zh=?, category_zh=?, updated_at=? WHERE id=?",
            (status, attempts, next_retry,
             "" if result.get("ok") else str(result.get("detail_zh") or ""),
             str(result.get("category_zh") or ""), now_iso(), delivery_id))
        c.commit()
        return {"id": delivery_id, "status": status, "attempts": attempts,
                "next_retry_at": next_retry}
    finally:
        c.close()


def list_deliveries(platform: str = "", status: str = "",
                    limit: int = 50) -> list:
    _ensure_schema()
    sql = "SELECT * FROM notify_deliveries WHERE 1=1"
    args: list = []
    if platform:
        sql += " AND platform=?"
        args.append(platform)
    if status:
        sql += " AND status=?"
        args.append(status)
    sql += " ORDER BY created_at DESC LIMIT ?"
    args.append(max(1, min(int(limit), 200)))
    c = db.conn()
    try:
        rows = c.execute(sql, args).fetchall()
    finally:
        c.close()
    return [_delivery_dict(r) for r in rows]


def _delivery_dict(r) -> dict:
    return {"id": r["id"], "event_kind": r["event_kind"],
            "platform": r["platform"], "status": r["status"],
            "attempts": r["attempts"], "max_attempts": r["max_attempts"],
            "next_retry_at": r["next_retry_at"],
            "last_error_zh": r["last_error_zh"],
            "category_zh": r["category_zh"], "task_id": r["task_id"],
            "created_at": r["created_at"], "updated_at": r["updated_at"]}


def get_delivery(delivery_id: str) -> Optional[dict]:
    _ensure_schema()
    c = db.conn()
    try:
        row = c.execute("SELECT * FROM notify_deliveries WHERE id=?",
                        (delivery_id,)).fetchone()
    finally:
        c.close()
    if not row:
        return None
    d = _delivery_dict(row)
    try:
        d["payload"] = json.loads(row["payload_json"] or "{}")
    except ValueError:
        d["payload"] = {}
    return d


def due_deliveries(now: datetime = None, limit: int = 20) -> list:
    _ensure_schema()
    now = now or datetime.now(timezone.utc)
    c = db.conn()
    try:
        rows = c.execute(
            "SELECT * FROM notify_deliveries WHERE status=? AND next_retry_at<=?"
            " ORDER BY next_retry_at ASC LIMIT ?",
            (DELIVERY_RETRY_WAIT, now.isoformat(), int(limit))).fetchall()
    finally:
        c.close()
    out = []
    for r in rows:
        d = _delivery_dict(r)
        try:
            d["payload"] = json.loads(r["payload_json"] or "{}")
        except ValueError:
            d["payload"] = {}
        out.append(d)
    return out


def delivery_counts() -> dict:
    _ensure_schema()
    c = db.conn()
    try:
        rows = c.execute(
            "SELECT status, COUNT(*) AS n FROM notify_deliveries"
            " GROUP BY status").fetchall()
    finally:
        c.close()
    return {r["status"]: r["n"] for r in rows}


# ---- 入站事件日志 ----

def log_inbound(platform: str, event_type: str, task_id: str, decision: str,
                actor: str, handled: bool, detail: str) -> None:
    _ensure_schema()
    c = db.conn()
    try:
        c.execute(
            "INSERT INTO notify_inbound_log(platform, event_type, task_id,"
            " decision, actor, handled, detail, created_at)"
            " VALUES(?,?,?,?,?,?,?,?)",
            (platform, event_type, task_id, decision, actor,
             1 if handled else 0, str(detail or "")[:300], now_iso()))
        c.commit()
    finally:
        c.close()


def list_inbound(limit: int = 50) -> list:
    _ensure_schema()
    c = db.conn()
    try:
        rows = c.execute(
            "SELECT * FROM notify_inbound_log ORDER BY id DESC LIMIT ?",
            (max(1, min(int(limit), 200)),)).fetchall()
    finally:
        c.close()
    return [{"platform": r["platform"], "event_type": r["event_type"],
             "task_id": r["task_id"], "decision": r["decision"],
             "actor": r["actor"], "handled": bool(r["handled"]),
             "detail": r["detail"], "created_at": r["created_at"]}
            for r in rows]
