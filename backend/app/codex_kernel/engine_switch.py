"""engine 开关：engine=codex|model_loop per-run 分发与双写标记。

P1 验收后默认 codex；显式 engine=model_loop、CP_DEFAULT_ENGINE=
model_loop 或 CP_CODEX_ENGINE_ENABLED=0 时回退旧路径。分发点在
agent_coordinator._dispatch_one：codex run 跳过 model_loop 派发，
由 codex 执行线程接管。映射落 codex_run_map（user↔CODEX_HOME↔
threadId↔run_id 单一事实源）。
"""
from __future__ import annotations

import os
import threading
import uuid
from datetime import datetime, timezone

_SCHEMA_READY = False
_SCHEMA_LOCK = threading.Lock()  # 并发 ensure 防 PG DDL 竞态（E1 集成修复）


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def ensure_schema() -> None:
    with _SCHEMA_LOCK:
        _ensure_schema_locked()


def _ensure_schema_locked() -> None:
    global _SCHEMA_READY
    from .. import db
    if _SCHEMA_READY:
        # 测试隔离会 DROP 非核心表：每次探活表存在性，缺失则重建
        c = db.conn()
        try:
            c.execute("SELECT 1 FROM codex_run_map LIMIT 0")
            c.execute("SELECT 1 FROM codex_approval_decisions LIMIT 0")
            c.execute("SELECT 1 FROM codex_mcp_toggles LIMIT 0")
            return
        except Exception:
            try:
                c.rollback()
            except Exception:
                pass
            _SCHEMA_READY = False
        finally:
            c.close()
    c = db.conn()
    try:
        _exec_ddl(c)
        c.commit()
        _SCHEMA_READY = True
    finally:
        c.close()


def _exec_ddl(c) -> None:
    try:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS codex_run_map(
            run_id TEXT PRIMARY KEY, task_id TEXT, owner_id TEXT,
            engine TEXT, codex_home TEXT, codex_thread_id TEXT,
            codex_turn_id TEXT, status TEXT, credits REAL DEFAULT 0,
            first_content_s REAL, max_silence_s REAL,
            terminal_state TEXT, created_at TEXT, updated_at TEXT);
        CREATE TABLE IF NOT EXISTS codex_approval_decisions(
            idem_key TEXT PRIMARY KEY, run_id TEXT, elicitation_id TEXT,
            approval_id TEXT, decision TEXT, decided_by TEXT,
            created_at TEXT);
        CREATE TABLE IF NOT EXISTS codex_mcp_toggles(
            server TEXT PRIMARY KEY, enabled INTEGER DEFAULT 1,
            updated_at TEXT);
        CREATE INDEX IF NOT EXISTS idx_codex_run_map_thread
            ON codex_run_map(codex_thread_id);
        CREATE INDEX IF NOT EXISTS idx_codex_run_map_owner
            ON codex_run_map(owner_id, updated_at);
        """)
    except Exception as exc:  # 跨进程并发建表竞态：回滚后重试一次
        try:
            c.rollback()
        except Exception:
            pass
        if "already exists" not in str(exc).lower() \
                and "duplicate" not in str(exc).lower():
            raise
        c.executescript("""
        CREATE TABLE IF NOT EXISTS codex_run_map(
            run_id TEXT PRIMARY KEY, task_id TEXT, owner_id TEXT,
            engine TEXT, codex_home TEXT, codex_thread_id TEXT,
            codex_turn_id TEXT, status TEXT, credits REAL DEFAULT 0,
            first_content_s REAL, max_silence_s REAL,
            terminal_state TEXT, created_at TEXT, updated_at TEXT);
        CREATE TABLE IF NOT EXISTS codex_approval_decisions(
            idem_key TEXT PRIMARY KEY, run_id TEXT, elicitation_id TEXT,
            approval_id TEXT, decision TEXT, decided_by TEXT,
            created_at TEXT);
        CREATE TABLE IF NOT EXISTS codex_mcp_toggles(
            server TEXT PRIMARY KEY, enabled INTEGER DEFAULT 1,
            updated_at TEXT);
        CREATE INDEX IF NOT EXISTS idx_codex_run_map_thread
            ON codex_run_map(codex_thread_id);
        CREATE INDEX IF NOT EXISTS idx_codex_run_map_owner
            ON codex_run_map(owner_id, updated_at);
        """)


def codex_enabled() -> bool:
    return os.environ.get("CP_CODEX_ENGINE_ENABLED", "1") != "0"


def default_engine() -> str:
    """默认引擎：P1 验收后 codex；env 可整体回退 model_loop。"""
    configured = os.environ.get("CP_DEFAULT_ENGINE", "codex").strip().lower()
    if configured == "model_loop" or not codex_enabled():
        return "model_loop"
    return "codex"


def resolve_engine(requested: str | None) -> str:
    normalized = (requested or "").strip().lower()
    if normalized == "model_loop":
        return "model_loop"
    if normalized == "codex":
        return "codex" if codex_enabled() else "model_loop"
    return default_engine()


def ensure_run_engine(run_id: str, task_id: str, owner_id: str,
                      requested: str | None = None) -> str:
    """为新 run 固化 engine；幂等命中已有映射时不改写原引擎。"""
    existing = get_run_map(run_id)
    if existing and existing.get("engine"):
        return str(existing["engine"])
    engine = resolve_engine(requested)
    home = ""
    if engine == "codex":
        from . import config_render
        home = config_render.codex_home_for(owner_id)
    mark_run(run_id, task_id, owner_id, engine, home)
    return engine


def mark_run(run_id: str, task_id: str, owner_id: str, engine: str,
             codex_home: str = "") -> dict:
    ensure_schema()
    from .. import db
    c = db.conn()
    try:
        c.execute(
            "INSERT INTO codex_run_map(run_id, task_id, owner_id, engine,"
            " codex_home, status, created_at, updated_at)"
            " VALUES(?,?,?,?,?,?,?,?)"
            " ON CONFLICT(run_id) DO UPDATE SET engine=excluded.engine,"
            " codex_home=excluded.codex_home, updated_at=excluded.updated_at",
            (run_id, task_id, owner_id, engine, codex_home, "queued",
             _now(), _now()))
        c.commit()
    finally:
        c.close()
    return get_run_map(run_id) or {}


def update_run_map(run_id: str, **fields) -> None:
    ensure_schema()
    allowed = {"codex_thread_id", "codex_turn_id", "status", "credits",
               "first_content_s", "max_silence_s", "terminal_state",
               "codex_home"}
    sets, params = [], []
    for k, v in fields.items():
        if k in allowed:
            sets.append(f"{k}=?")
            params.append(v)
    if not sets:
        return
    sets.append("updated_at=?")
    params.append(_now())
    params.append(run_id)
    from .. import db
    c = db.conn()
    try:
        c.execute(f"UPDATE codex_run_map SET {', '.join(sets)}"
                  " WHERE run_id=?", params)
        c.commit()
    finally:
        c.close()


def get_run_map(run_id: str) -> dict | None:
    ensure_schema()
    from .. import db
    c = db.conn()
    try:
        r = c.execute("SELECT * FROM codex_run_map WHERE run_id=?",
                      (run_id,)).fetchone()
        return {k: r[k] for k in r.keys()} if r else None
    finally:
        c.close()


def run_id_for_thread(thread_id: str) -> str | None:
    if not thread_id:
        return None
    ensure_schema()
    from .. import db
    c = db.conn()
    try:
        r = c.execute(
            "SELECT run_id FROM codex_run_map WHERE codex_thread_id=?"
            " ORDER BY updated_at DESC LIMIT 1", (thread_id,)).fetchone()
        return r[0] if r else None
    finally:
        c.close()


def is_codex_run(run_id: str) -> bool:
    m = get_run_map(run_id)
    return bool(m and m.get("engine") == "codex")


def engine_of(run_id: str) -> str:
    m = get_run_map(run_id)
    return (m or {}).get("engine") or "model_loop"


# ------------------------------------------------------------ 审批防重放
def record_decision(run_id: str, elicitation_id: str,
                    artifact_hash: str, approval_id: str,
                    decision: str, decided_by: str) -> tuple[bool, dict]:
    """(run_id, elicitation_id, artifact_version_hash) 幂等落库。

    返回 (是否首次, 记录)。重复决定返回既有记录，不重复执行。
    """
    ensure_schema()
    idem = f"{run_id}|{elicitation_id}|{artifact_hash or ''}"
    from .. import db
    c = db.conn()
    try:
        existing = c.execute(
            "SELECT * FROM codex_approval_decisions WHERE idem_key=?",
            (idem,)).fetchone()
        if existing is not None:
            return False, {k: existing[k] for k in existing.keys()}
        c.execute(
            "INSERT INTO codex_approval_decisions(idem_key, run_id,"
            " elicitation_id, approval_id, decision, decided_by,"
            " created_at) VALUES(?,?,?,?,?,?,?)"
            " ON CONFLICT(idem_key) DO NOTHING",
            (idem, run_id, elicitation_id, approval_id, decision,
             decided_by, _now()))
        c.commit()
        r = c.execute(
            "SELECT * FROM codex_approval_decisions WHERE idem_key=?",
            (idem,)).fetchone()
        rec = {k: r[k] for k in r.keys()}
        first = rec.get("approval_id") == approval_id and \
            rec.get("decision") == decision and \
            rec.get("decided_by") == decided_by
        return first, rec
    finally:
        c.close()


def get_decision(run_id: str, elicitation_id: str,
                 artifact_hash: str = "") -> dict | None:
    ensure_schema()
    idem = f"{run_id}|{elicitation_id}|{artifact_hash or ''}"
    from .. import db
    c = db.conn()
    try:
        r = c.execute(
            "SELECT * FROM codex_approval_decisions WHERE idem_key=?",
            (idem,)).fetchone()
        return {k: r[k] for k in r.keys()} if r else None
    finally:
        c.close()


def new_elicitation_id() -> str:
    return f"elic_{uuid.uuid4().hex[:16]}"


# ------------------------------------------------------------ 逐域开关
def set_mcp_server_enabled(server: str, enabled: bool) -> None:
    ensure_schema()
    from .. import db
    c = db.conn()
    try:
        c.execute(
            "INSERT INTO codex_mcp_toggles(server, enabled, updated_at)"
            " VALUES(?,?,?) ON CONFLICT(server) DO UPDATE SET"
            " enabled=excluded.enabled, updated_at=excluded.updated_at",
            (server, 1 if enabled else 0, _now()))
        c.commit()
    finally:
        c.close()


def mcp_server_enabled(server: str) -> bool:
    ensure_schema()
    from .. import db
    c = db.conn()
    try:
        r = c.execute(
            "SELECT enabled FROM codex_mcp_toggles WHERE server=?",
            (server,)).fetchone()
        return True if r is None else bool(r[0])
    finally:
        c.close()


def mcp_toggles() -> dict:
    ensure_schema()
    from .. import db
    c = db.conn()
    try:
        rows = c.execute(
            "SELECT server, enabled FROM codex_mcp_toggles").fetchall()
        return {r[0]: bool(r[1]) for r in rows}
    finally:
        c.close()
