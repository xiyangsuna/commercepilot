"""审批模式三档（2026-12-22 用户定版）：

批 7 D7 口径：本模块的 per-run 模式登记只是 agent_approvals 决策
的「策略来源标注」（policy source），不是独立审批状态——决策记录
真源是 agent_approvals（decided_by=auto_approval_mode 的自动批准
记录同落该表）。本模块不改自动批准行为，只登记模式来源。


- per_item 逐项审批（默认）：elicitation 与草稿发布都停卡等人工决定。
- session 本会话免审批：前端会话内选择，随任务创建下发，仅该 run
  自动批准（不持久化，关页面即失效）。
- off 完全免审批：按 owner 持久化，自动批准所有写操作（含客服发送/
  上架）；切换时前端风险确认。审计照常：审批记录以
  decided_by=auto_approval_mode 落库并 emit approval_decided 事件。
"""
from __future__ import annotations

import threading
from datetime import datetime, timezone

MODES = ("per_item", "session", "off")
_SCHEMA_READY = False
_run_modes: dict[str, str] = {}
_real_store_runs: set[str] = set()  # 真实店铺 run：锁定逐项审批
_lock = threading.Lock()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def ensure_schema() -> None:
    global _SCHEMA_READY
    from .. import db
    c = db.conn()
    try:
        if _SCHEMA_READY:
            try:
                c.execute("SELECT 1 FROM codex_approval_mode LIMIT 0")
                return
            except Exception:
                try:
                    c.rollback()
                except Exception:
                    pass
                _SCHEMA_READY = False
        c.executescript("""
        CREATE TABLE IF NOT EXISTS codex_approval_mode(
            owner_id TEXT PRIMARY KEY, mode TEXT NOT NULL DEFAULT 'per_item',
            updated_at TEXT);
        """)
        c.commit()
        _SCHEMA_READY = True
    finally:
        c.close()


def get_persisted_mode(owner_id: str) -> str:
    """持久化档位：仅 off/per_item 落库；session 不落库。"""
    ensure_schema()
    from .. import db
    c = db.conn()
    try:
        row = c.execute(
            "SELECT mode FROM codex_approval_mode WHERE owner_id=?",
            (owner_id,)).fetchone()
        mode = row[0] if row else "per_item"
        return mode if mode in ("per_item", "off") else "per_item"
    finally:
        c.close()


def set_persisted_mode(owner_id: str, mode: str) -> str:
    if mode not in ("per_item", "off"):
        raise ValueError(f"持久化审批模式仅 per_item/off，收到 {mode}")
    ensure_schema()
    from .. import db
    c = db.conn()
    try:
        c.execute(
            "INSERT INTO codex_approval_mode(owner_id, mode, updated_at) "
            "VALUES(?,?,?) ON CONFLICT(owner_id) DO UPDATE SET "
            "mode=excluded.mode, updated_at=excluded.updated_at",
            (owner_id, mode, _now()))
        c.commit()
        return mode
    finally:
        c.close()


def register_run_mode(run_id: str, owner_id: str,
                      requested: str | None,
                      real_store: bool = False) -> str:
    """任务创建时固化本 run 审批模式：显式 session/off 优先，
    否则取 owner 持久化档位。真实店铺任务（real_store=True）系统层
    锁定 per_item，session/off 不生效（方案 §5.1）。"""
    if real_store:
        with _lock:
            _real_store_runs.add(run_id)
            _run_modes[run_id] = "per_item"
        return "per_item"
    if requested in ("session", "off"):
        mode = requested
    elif requested == "per_item":
        mode = "per_item"
    else:
        mode = get_persisted_mode(owner_id)
    with _lock:
        _run_modes[run_id] = mode
    return mode


def run_mode(run_id: str) -> str:
    with _lock:
        return _run_modes.get(run_id, "per_item")


def is_real_store_run(run_id: str) -> bool:
    with _lock:
        return run_id in _real_store_runs


def auto_approve(run_id: str) -> bool:
    if is_real_store_run(run_id):
        return False
    return run_mode(run_id) in ("session", "off")


# D7：策略来源标注（approvals 记录据此标注自动批准的策略出处）
POLICY_SOURCE = "codex_kernel.approval_mode"


def policy_source(run_id: str) -> dict:
    """返回该 run 审批模式的策略来源标注（供 approvals 记录引用）。"""
    return {"source": POLICY_SOURCE, "mode": run_mode(run_id),
            "real_store_locked": is_real_store_run(run_id)}
