"""统一运行底座持久化（Agent-first P0，方案 §6.1/§7/§11）。

Task 落 tc_tasks、Run 落 runs（统一执行根记录）、Artifact 落 artifacts，
新增 agent_run_events / agent_outbox / tool_executions / agent_approvals /
agent_checkpoints / agent_messages / agent_evidence。迁移为守卫式增量
加列与建表：迁移前核查既有唯一键并记录到 agent_evidence，失败不删原表。

并发语义：状态迁移、计划设置、租约获取、预算预留均在单事务内完成
（PG 对 runs 行 SELECT ... FOR UPDATE；SQLite BEGIN IMMEDIATE），
状态更新与事件插入同事务（经 agent_events.emit_in_txn）。
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone

from . import db
from .agent_dto import (
    RUN_TRANSITIONS, TERMINAL_RUN_STATUSES, CreateTaskRequest, RunStatus,
    artifact_hash, can_transition, content_hash_of,
)
from .config import is_postgres


# ---------------------------------------------------------------- 异常
class VersionConflict(Exception):
    """乐观锁版本冲突（expected_version 与当前 version 不符）。"""


class InvalidTransition(Exception):
    """状态机非法迁移。"""


class FencingError(Exception):
    """租约 fencing token 不符（旧 worker 迟到提交被拦截）。"""


class NotFound(Exception):
    """目标记录不存在。"""


# ---------------------------------------------------------------- 基础
def _commit(c) -> None:
    """提交事务并发布事务内事件到事件总线（丝滑度 S4 即时推送）。

    emit_in_txn 只登记 pending；commit 成功后 publish_pending 才
    投递 SSE 订阅者，杜绝回滚幻影事件。发布失败不阻断已提交事务
    （SSE 层 DB 对账兜底）。
    """
    c.commit()
    try:
        from . import agent_events
        agent_events.publish_pending(c)
    except Exception:
        pass


def _rollback(c) -> None:
    """回滚事务并丢弃未提交的待发布事件。"""
    c.rollback()
    try:
        from . import agent_events
        agent_events.discard_pending(c)
    except Exception:
        pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _now_dt() -> datetime:
    return datetime.now(timezone.utc)


def _dumps(v) -> str:
    return json.dumps(v, ensure_ascii=False, default=str)


def _loads(v, default=None):
    try:
        return json.loads(v) if v else default
    except Exception:
        return default


def _begin_immediate(c):
    if is_postgres():
        return
    try:
        c.execute("BEGIN IMMEDIATE")
    except Exception:
        pass


def _lock_run(c, run_id):
    """事务内锁定并读取 runs 行（PG 行锁；SQLite 靠 BEGIN IMMEDIATE）。"""
    if is_postgres():
        return c.execute("SELECT * FROM runs WHERE run_id=? FOR UPDATE",
                         (run_id,)).fetchone()
    return c.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()


def _cols(c, table):
    try:
        return {r[1] for r in c.execute(f"PRAGMA table_info({table})").fetchall()}
    except Exception:
        try:
            _rollback(c)
        except Exception:
            pass
        return set()


def _add_columns(c, table, columns):
    existing = _cols(c, table)
    if not existing:
        return
    for name, decl in columns:
        if name not in existing:
            c.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")


# ---------------------------------------------------------------- schema
_RUN_COLUMNS = [
    ("task_id", "TEXT"), ("parent_run_id", "TEXT"), ("attempt_id", "TEXT"),
    ("version", "INTEGER DEFAULT 1"), ("plan_version", "INTEGER DEFAULT 0"),
    ("plan_json", "TEXT"), ("run_status", "TEXT"), ("result_quality", "TEXT"),
    ("approval_status", "TEXT"), ("execution_status", "TEXT"),
    ("stop_reason", "TEXT"), ("owner_id", "TEXT"),
    ("config_snapshot_json", "TEXT"), ("budget_json", "TEXT"),
    ("budget_used_json", "TEXT"), ("lease_owner", "TEXT"),
    ("lease_expires_at", "TEXT"), ("fencing_token", "INTEGER DEFAULT 0"),
    ("heartbeat_at", "TEXT"), ("cancel_requested", "INTEGER DEFAULT 0"),
    ("pause_requested", "INTEGER DEFAULT 0"),
    ("last_event_seq", "INTEGER DEFAULT 0"), ("updated_at", "TEXT"),
    ("create_idem_key", "TEXT"),
    # Codex 工作台：Thread=Task、Turn=Run（thread_id 旧列已存在时不重复加）
    ("thread_id", "TEXT"), ("turn_index", "INTEGER"),
]
_TC_TASK_COLUMNS = [("active_run_id", "TEXT"), ("owner_id", "TEXT")]
_OUTBOX_COLUMNS = [("claimed_at", "TEXT")]
_ARTIFACT_COLUMNS = [
    ("version", "INTEGER DEFAULT 1"), ("content_hash", "TEXT"),
    ("evidence_ids_json", "TEXT"), ("business_ref", "TEXT"),
    ("approval_status", "TEXT"), ("execution_status", "TEXT"),
    ("thread_id", "TEXT"), ("turn_index", "INTEGER"),
]

_migration_report: dict = {}


def migration_report() -> dict:
    """最近一次 ensure_schema 迁移核查报告（唯一键核查结果）。"""
    return dict(_migration_report)


def ensure_schema():
    from .services import perf_cache
    perf_cache.schema_once("agent_run_store", _create_schema)


def _create_schema():
    global _migration_report
    c = db.conn()
    try:
        # 迁移前核查：既有表行数与唯一键（PK 天然唯一，核查重复 id 计数）
        report = {"checked_at": _now(), "tables": {}}
        for table, pk in (("runs", "run_id"), ("artifacts", "id"),
                          ("tc_tasks", "id"), ("agent_threads", "thread_id"),
                          ("agent_steer_messages", "id"),
                          ("agent_session_grants", "id")):
            if _cols(c, table):
                total = c.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                dup = c.execute(
                    f"SELECT COUNT(*) FROM (SELECT {pk} FROM {table}"
                    f" GROUP BY {pk} HAVING COUNT(*)>1) d").fetchone()[0]
                report["tables"][table] = {"rows": int(total),
                                           "duplicate_pk_groups": int(dup)}
            else:
                report["tables"][table] = {"rows": 0, "duplicate_pk_groups": 0,
                                           "note": "表尚不存在，将新建"}
        # tc_tasks 可能尚未由 task_center 建表：同 DDL 守卫式新建（不改旧模块）
        c.execute(
            "CREATE TABLE IF NOT EXISTS tc_tasks("
            " id TEXT PRIMARY KEY, title TEXT, instruction TEXT, template_id TEXT,"
            " suite_id TEXT, route_json TEXT, status TEXT, loop_run_id TEXT,"
            " result_json TEXT, approval_status TEXT DEFAULT 'pending',"
            " decided_by TEXT, decided_at TEXT, source TEXT DEFAULT 'web',"
            " source_ref TEXT, created_by TEXT, attachments_json TEXT,"
            " error TEXT, created_at TEXT, finished_at TEXT)")
        c.executescript("""
        CREATE TABLE IF NOT EXISTS agent_run_events(
            id TEXT PRIMARY KEY, run_id TEXT, seq INTEGER,
            schema_version INTEGER, type TEXT, step_id TEXT, agent_role TEXT,
            attempt_id TEXT, payload_json TEXT, occurred_at TEXT,
            UNIQUE(run_id, seq));
        CREATE TABLE IF NOT EXISTS agent_outbox(
            id TEXT PRIMARY KEY, run_id TEXT, attempt_id TEXT, kind TEXT,
            payload_json TEXT, status TEXT DEFAULT 'pending',
            attempts INTEGER DEFAULT 0, created_at TEXT, dispatched_at TEXT,
            UNIQUE(run_id, attempt_id, kind));
        CREATE TABLE IF NOT EXISTS tool_executions(
            idem_key TEXT PRIMARY KEY, run_id TEXT, step_id TEXT,
            tool_name TEXT, args_hash TEXT, status TEXT, result_json TEXT,
            external_ref TEXT, created_at TEXT, updated_at TEXT);
        CREATE TABLE IF NOT EXISTS agent_approvals(
            id TEXT PRIMARY KEY, run_id TEXT, step_id TEXT, artifact_id TEXT,
            artifact_version INTEGER, artifact_hash TEXT, resource_ref TEXT,
            resource_version TEXT, action_json TEXT, risk_level TEXT,
            status TEXT DEFAULT 'pending', decided_by TEXT, decided_at TEXT,
            expires_at TEXT, created_at TEXT);
        CREATE TABLE IF NOT EXISTS agent_checkpoints(
            id TEXT PRIMARY KEY, run_id TEXT, kind TEXT, payload_json TEXT,
            created_at TEXT);
        CREATE TABLE IF NOT EXISTS agent_messages(
            id TEXT PRIMARY KEY, task_id TEXT, run_id TEXT, author TEXT,
            text TEXT, version INTEGER, attachment_ids_json TEXT,
            created_at TEXT);
        CREATE TABLE IF NOT EXISTS agent_evidence(
            evidence_id TEXT PRIMARY KEY, run_id TEXT, tool_call_id TEXT,
            source TEXT, domain TEXT, resource_ref TEXT, fetched_at TEXT,
            content_hash TEXT, is_demo INTEGER, quality_scope TEXT,
            summary TEXT, payload_json TEXT, created_at TEXT);
        CREATE TABLE IF NOT EXISTS agent_threads(
            thread_id TEXT PRIMARY KEY, task_id TEXT, owner_id TEXT,
            title TEXT, status TEXT DEFAULT 'active', last_run_id TEXT,
            created_at TEXT, updated_at TEXT);
        CREATE TABLE IF NOT EXISTS agent_steer_messages(
            id TEXT PRIMARY KEY, run_id TEXT, thread_id TEXT,
            message TEXT, idem_key TEXT, status TEXT DEFAULT 'received',
            boundary TEXT, applied_step_id TEXT, latency_ms INTEGER,
            received_at TEXT, applied_at TEXT,
            UNIQUE(run_id, idem_key));
        CREATE TABLE IF NOT EXISTS agent_session_grants(
            id TEXT PRIMARY KEY, thread_id TEXT, tool_name TEXT,
            owner_id TEXT, status TEXT DEFAULT 'active',
            created_at TEXT, revoked_at TEXT, expires_at TEXT,
            last_used_at TEXT, use_count INTEGER DEFAULT 0);
        """)
        _add_columns(c, "runs", _RUN_COLUMNS)
        _add_columns(c, "tc_tasks", _TC_TASK_COLUMNS)
        _add_columns(c, "agent_outbox", _OUTBOX_COLUMNS)
        _add_columns(c, "artifacts", _ARTIFACT_COLUMNS)
        for stmt in (
            "CREATE INDEX IF NOT EXISTS idx_agent_events_run_seq ON agent_run_events(run_id, seq)",
            "CREATE INDEX IF NOT EXISTS idx_agent_outbox_status ON agent_outbox(status, created_at)",
            "CREATE INDEX IF NOT EXISTS idx_runs_owner_status ON runs(owner_id, run_status)",
            "CREATE INDEX IF NOT EXISTS idx_runs_task ON runs(task_id)",
            "CREATE INDEX IF NOT EXISTS idx_agent_evidence_run ON agent_evidence(run_id)",
            "CREATE INDEX IF NOT EXISTS idx_agent_approvals_run ON agent_approvals(run_id, status)",
            "CREATE INDEX IF NOT EXISTS idx_agent_messages_task ON agent_messages(task_id, version)",
            "CREATE INDEX IF NOT EXISTS idx_agent_checkpoints_run ON agent_checkpoints(run_id, kind)",
            "CREATE INDEX IF NOT EXISTS idx_runs_thread_turn ON runs(task_id, turn_index)",
            "CREATE INDEX IF NOT EXISTS idx_runs_thread_id ON runs(thread_id, turn_index)",
            "CREATE INDEX IF NOT EXISTS idx_agent_steer_run ON agent_steer_messages(run_id, status)",
            "CREATE INDEX IF NOT EXISTS idx_agent_grants_thread ON agent_session_grants(thread_id, status)",
            "CREATE INDEX IF NOT EXISTS idx_agent_threads_owner ON agent_threads(owner_id, updated_at)",
        ):
            try:
                c.execute(stmt)
            except Exception:
                try:
                    _rollback(c)
                except Exception:
                    pass
                _begin_immediate(c)
        # DDL 先提交：回填失败只回滚回填事务，绝不连带撤销增量迁移
        # （PG 下 rollback 会撤销同事务全部 DDL，task_id 等加列会丢失）
        _commit(c)
        # ---- Codex 工作台增量回填（守卫式、幂等、失败不删原表）----
        # 旧任务 → 线程行（thread_id=task_id，旧入口历史可读）
        try:
            _begin_immediate(c)
            c.execute(
                "INSERT INTO agent_threads(thread_id, task_id, owner_id,"
                " title, status, last_run_id, created_at, updated_at)"
                " SELECT id, id, owner_id, title, 'active', active_run_id,"
                " created_at, created_at FROM tc_tasks"
                " ON CONFLICT(thread_id) DO NOTHING")
            _commit(c)
        except Exception:
            try:
                _rollback(c)
            except Exception:
                pass
            _begin_immediate(c)
        # 旧 runs 回填 thread_id / turn_index：重试子 run 与父 run 同轮次
        try:
            _begin_immediate(c)
            rows = c.execute(
                "SELECT run_id, task_id, parent_run_id, thread_id,"
                " turn_index FROM runs WHERE task_id IS NOT NULL"
                " ORDER BY task_id, created_at ASC, run_id ASC").fetchall()
            turn_of: dict = {}
            next_turn: dict = {}
            for r in rows:
                d = {k: r[k] for k in r.keys()}
                tid = d["task_id"]
                if d.get("turn_index"):
                    turn_of[d["run_id"]] = int(d["turn_index"])
                    next_turn[tid] = max(next_turn.get(tid, 0),
                                         int(d["turn_index"]))
                    continue
                parent_turn = turn_of.get(d.get("parent_run_id"))
                if parent_turn:
                    turn = parent_turn
                else:
                    turn = next_turn.get(tid, 0) + 1
                    next_turn[tid] = turn
                turn_of[d["run_id"]] = turn
                c.execute(
                    "UPDATE runs SET turn_index=?,"
                    " thread_id=COALESCE(thread_id, ?) WHERE run_id=?",
                    (turn, tid, d["run_id"]))
            dup = c.execute(
                "SELECT COUNT(*) FROM (SELECT task_id, turn_index,"
                " parent_run_id FROM runs WHERE task_id IS NOT NULL"
                " AND turn_index IS NOT NULL AND parent_run_id IS NULL"
                " GROUP BY task_id, turn_index HAVING COUNT(*)>1) d"
            ).fetchone()[0]
            report["thread_turn_root_duplicates"] = int(dup)
        except Exception:
            try:
                _rollback(c)
            except Exception:
                pass
            _begin_immediate(c)
            report["thread_turn_root_duplicates"] = None
        _commit(c)
        _migration_report = report
        # 迁移核查记录落 agent_evidence（可追溯，不冒充业务证据）
        try:
            c.execute(
                "INSERT INTO agent_evidence(evidence_id, run_id, tool_call_id,"
                " source, domain, resource_ref, fetched_at, content_hash,"
                " is_demo, quality_scope, summary, payload_json, created_at)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)"
                " ON CONFLICT(evidence_id) DO NOTHING",
                ("ev_migration_agent_run_store", "system-migration", None,
                 "agent_run_store.migration", "platform", "runs/artifacts/tc_tasks",
                 report["checked_at"], content_hash_of(report), 0,
                 "migration_check",
                 "Agent 运行底座增量迁移前唯一键核查",
                 _dumps(report), _now()))
            _commit(c)
        except Exception:
            try:
                _rollback(c)
            except Exception:
                pass
    finally:
        c.close()


# ---------------------------------------------------------------- 行塑造
def _run_row(r):
    if r is None:
        return None
    d = {k: r[k] for k in r.keys()}
    return {
        "run_id": d.get("run_id"),
        "task_id": d.get("task_id"),
        "parent_run_id": d.get("parent_run_id"),
        "attempt_id": d.get("attempt_id") or "",
        "thread_id": d.get("thread_id") or d.get("task_id"),
        "turn_index": int(d.get("turn_index") or 1),
        "goal": d.get("goal"),
        "status": d.get("status"),
        "run_status": d.get("run_status") or d.get("status") or "queued",
        "result_quality": d.get("result_quality") or "not_applicable",
        "approval_status": d.get("approval_status") or "not_required",
        "execution_status": d.get("execution_status") or "not_requested",
        "stop_reason": d.get("stop_reason"),
        "version": int(d.get("version") or 1),
        "plan_version": int(d.get("plan_version") or 0),
        "plan": _loads(d.get("plan_json"), None),
        "owner_id": d.get("owner_id"),
        "config_snapshot": _loads(d.get("config_snapshot_json"), {}),
        "budget": _loads(d.get("budget_json"), {}),
        "budget_used": _loads(d.get("budget_used_json"), {}),
        "payload": _loads(d.get("payload_json"), {}),
        "lease_owner": d.get("lease_owner"),
        "lease_expires_at": d.get("lease_expires_at"),
        "fencing_token": int(d.get("fencing_token") or 0),
        "heartbeat_at": d.get("heartbeat_at"),
        "cancel_requested": bool(d.get("cancel_requested")),
        "pause_requested": bool(d.get("pause_requested")),
        "last_event_seq": int(d.get("last_event_seq") or 0),
        "create_idem_key": d.get("create_idem_key"),
        "created_at": d.get("created_at"),
        "updated_at": d.get("updated_at"),
    }


def _task_row(r):
    if r is None:
        return None
    d = {k: r[k] for k in r.keys()}
    return {
        "task_id": d.get("id"),
        "id": d.get("id"),
        "title": d.get("title"),
        "instruction": d.get("instruction"),
        "template_id": d.get("template_id"),
        "suite_id": d.get("suite_id"),
        "route": _loads(d.get("route_json"), {}),
        "status": d.get("status"),
        "loop_run_id": d.get("loop_run_id"),
        "active_run_id": d.get("active_run_id"),
        "result": _loads(d.get("result_json"), None),
        "approval_status": d.get("approval_status"),
        "decided_by": d.get("decided_by"),
        "decided_at": d.get("decided_at"),
        "source": d.get("source"),
        "created_by": d.get("created_by"),
        "owner_id": d.get("owner_id") or d.get("created_by"),
        "attachments": _loads(d.get("attachments_json"), []),
        "error": d.get("error"),
        "created_at": d.get("created_at"),
        "finished_at": d.get("finished_at"),
    }


def _artifact_row(r):
    if r is None:
        return None
    d = {k: r[k] for k in r.keys()}
    payload = _loads(d.get("payload_json"), {})
    if not isinstance(payload, dict):
        payload = {"content": payload}
    return {
        "artifact_id": d.get("id"),
        "id": d.get("id"),
        "run_id": d.get("owner_id") if d.get("owner_type") == "agent_run" else None,
        "thread_id": d.get("thread_id"),
        "turn_index": (int(d["turn_index"])
                       if d.get("turn_index") is not None else None),
        "owner_type": d.get("owner_type"),
        "owner_id": d.get("owner_id"),
        "stage": d.get("stage"),
        "kind": d.get("kind"),
        "status": d.get("status"),
        "content": payload.get("content"),
        "payload": payload,
        "version": int(d.get("version") or 1),
        "content_hash": d.get("content_hash") or "",
        "evidence_ids": _loads(d.get("evidence_ids_json"), []),
        "business_ref": d.get("business_ref"),
        "approval_status": d.get("approval_status") or "not_required",
        "execution_status": d.get("execution_status") or "not_requested",
        "created_at": d.get("created_at"),
    }


def _normalize_action(action):
    """审批动作规范化：保证 old_value/new_value/diff 键齐备（前端 Diff 展示）。"""
    action = dict(action or {})
    action.setdefault("old_value", None)
    action.setdefault("new_value", None)
    if not action.get("diff"):
        if action.get("old_value") is not None or action.get("new_value") is not None:
            action["diff"] = {"old_value": action.get("old_value"),
                              "new_value": action.get("new_value")}
        else:
            action["diff"] = None
    return action


def _approval_tool_name(action) -> str:
    """审批动作 → 注册工具名（与 tool_executions.tool_name 同口径）。

    映射单一事实源在 agent_approvals._action_tool_name（懒导入防循环）；
    导入失败时回落同口径本地映射。
    """
    try:
        from .agent_approvals import _action_tool_name
        return _action_tool_name(action or {})
    except Exception:
        action = action or {}
        tool = action.get("tool") or action.get("tool_name")
        if tool:
            return str(tool)
        kind = str(action.get("action") or action.get("kind") or "")
        return {
            "create_anomaly_tickets": "orders.create_anomaly_ticket",
            "create_support_ticket": "support.create_ticket",
            "create_ticket": "support.create_ticket",
            "deliver_listing_draft": "listing.deliver_draft",
            "write_station_draft": "station.write_draft",
        }.get(kind, kind or "approved_action")


def _approval_row(r):
    if r is None:
        return None
    d = {k: r[k] for k in r.keys()}
    action = _normalize_action(_loads(d.get("action_json"), {}))
    return {
        "approval_id": d.get("id"),
        "id": d.get("id"),
        "run_id": d.get("run_id"),
        "step_id": d.get("step_id"),
        "artifact_id": d.get("artifact_id"),
        "artifact_version": (int(d["artifact_version"])
                             if d.get("artifact_version") is not None else None),
        "artifact_hash": d.get("artifact_hash") or "",
        "resource_ref": d.get("resource_ref") or "",
        "resource_version": d.get("resource_version") or "",
        "action": action,
        # 注册工具名：前端按此创建会话授权（grants 以工具名为键）
        "tool_name": _approval_tool_name(action),
        "risk_level": d.get("risk_level") or "medium",
        "status": d.get("status") or "pending",
        "decided_by": d.get("decided_by"),
        "decided_at": d.get("decided_at"),
        "expires_at": d.get("expires_at"),
        "created_at": d.get("created_at"),
    }


def _evidence_row(r):
    d = {k: r[k] for k in r.keys()}
    return {
        "evidence_id": d.get("evidence_id"),
        "run_id": d.get("run_id"),
        "tool_call_id": d.get("tool_call_id"),
        "source": d.get("source"),
        "domain": d.get("domain") or "",
        "resource_ref": d.get("resource_ref") or "",
        "fetched_at": d.get("fetched_at"),
        "content_hash": d.get("content_hash") or "",
        "is_demo": bool(d.get("is_demo")),
        "quality_scope": d.get("quality_scope") or "",
        "summary": d.get("summary") or "",
        "payload": _loads(d.get("payload_json"), {}),
        "created_at": d.get("created_at"),
    }


# ---------------------------------------------------------------- 所有者授权
def _user_field(user, *names):
    if user is None:
        return None
    if isinstance(user, dict):
        for n in names:
            if user.get(n) is not None:
                return user.get(n)
        return None
    for n in names:
        v = getattr(user, n, None)
        if v is not None:
            return v
    return None


def assert_run_owner(run, user):
    """所有者授权：owner_id 匹配或 admin/owner/superuser 放行。

    不符抛 PermissionError（路由层映射为 404，不泄漏存在性）。
    """
    if run is None:
        raise NotFound("运行不存在")
    owner = run.get("owner_id")
    username = _user_field(user, "username", "id", "user_id")
    role = str(_user_field(user, "role") or "")
    is_super = bool(_user_field(user, "is_superuser"))
    if is_super or role in ("admin", "owner"):
        return True
    if owner is not None and username is not None and str(owner) == str(username):
        return True
    raise PermissionError("无权访问该运行")


# ---------------------------------------------------------------- 创建与查询
def _attempt_no(attempt_id) -> int:
    try:
        return int(str(attempt_id).rsplit("_", 1)[-1])
    except Exception:
        return 1


def create_task_run(owner_id, req):
    """同事务写 tc_tasks + runs + agent_outbox + run.queued 事件。

    幂等键（req.idempotency_key）命中同一 owner 的既有 run 时返回已有
    (task_id, run_id)，不重复创建、不重复派发。
    """
    ensure_schema()
    if isinstance(req, dict):
        req = CreateTaskRequest(**req)
    idem = req.idempotency_key
    c = db.conn()
    try:
        _begin_immediate(c)
        if idem:
            hit = c.execute(
                "SELECT run_id, task_id FROM runs WHERE owner_id=?"
                " AND create_idem_key=? ORDER BY created_at ASC LIMIT 1",
                (owner_id, idem)).fetchone()
            if hit:
                _commit(c)
                return hit[1], hit[0]
        task_id = f"task_{uuid.uuid4().hex[:16]}"
        run_id = f"run_{uuid.uuid4().hex[:16]}"
        attempt_id = "attempt_1"
        now = _now()
        budget = req.budget.model_dump()
        config_snapshot = {
            "trigger_source": getattr(req, "trigger_source", None),
            "suite_id": req.suite_id,
            "context": req.context.model_dump(),
            "constraints": req.constraints.model_dump(),
            "expected_artifacts": list(req.expected_artifacts),
        }
        c.execute(
            "INSERT INTO tc_tasks(id, title, instruction, template_id,"
            " suite_id, route_json, status, approval_status, source,"
            " created_by, attachments_json, created_at, active_run_id,"
            " owner_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (task_id, getattr(req, "title", None) or req.instruction[:40],
             req.instruction, None,
             req.suite_id, _dumps({"suite_id": req.suite_id,
                                   "route_source": "agent_unified"}),
             "queued", "pending", "agent", owner_id, "[]", now,
             run_id, owner_id))
        c.execute(
            "INSERT INTO runs(run_id, thread_id, goal, status, payload_json,"
            " created_at, task_id, parent_run_id, attempt_id, version,"
            " plan_version, plan_json, run_status, result_quality,"
            " approval_status, execution_status, stop_reason, owner_id,"
            " config_snapshot_json, budget_json, budget_used_json,"
            " fencing_token, cancel_requested, pause_requested,"
            " last_event_seq, updated_at, create_idem_key, turn_index)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (run_id, task_id, req.instruction, "queued",
             _dumps(req.model_dump()), now, task_id, None, attempt_id, 1, 0,
             None, "queued", "not_applicable", "not_required",
             "not_requested", None, owner_id, _dumps(config_snapshot),
             _dumps(budget),
             _dumps({"credits_reserved": 0.0, "credits_used": 0.0,
                     "steps_reserved": 0, "steps_used": 0,
                     "tool_calls_reserved": 0, "tool_calls_used": 0}),
             0, 0, 0, 0, now, idem, 1))
        _insert_thread_row(c, task_id, owner_id,
                           getattr(req, "title", None) or req.instruction[:40],
                           run_id, now)
        _insert_outbox(c, run_id, attempt_id, "dispatch",
                       {"run_id": run_id, "attempt_id": attempt_id})
        from . import agent_events
        agent_events.emit_in_txn(
            c, run_id, "run.queued",
            {"task_id": task_id, "thread_id": task_id, "turn_index": 1,
             "instruction": req.instruction[:200]},
            attempt_id=attempt_id)
        _commit(c)
        return task_id, run_id
    except Exception:
        try:
            _rollback(c)
        except Exception:
            pass
        raise
    finally:
        c.close()


def _insert_outbox(c, run_id, attempt_id, kind, payload):
    oid = f"out_{uuid.uuid4().hex[:16]}"
    c.execute(
        "INSERT INTO agent_outbox(id, run_id, attempt_id, kind, payload_json,"
        " status, attempts, created_at) VALUES(?,?,?,?,?,'pending',0,?)"
        " ON CONFLICT(run_id, attempt_id, kind) DO NOTHING",
        (oid, run_id, attempt_id, kind, _dumps(payload or {}), _now()))
    return oid


def enqueue_outbox(run_id, attempt_id, kind="dispatch", payload=None):
    """派发记录入队（已存在则重置为 pending 供重派，唯一键去重）。"""
    ensure_schema()
    c = db.conn()
    try:
        _begin_immediate(c)
        oid = f"out_{uuid.uuid4().hex[:16]}"
        c.execute(
            "INSERT INTO agent_outbox(id, run_id, attempt_id, kind,"
            " payload_json, status, attempts, created_at)"
            " VALUES(?,?,?,?,?,'pending',0,?)"
            " ON CONFLICT(run_id, attempt_id, kind) DO UPDATE SET"
            " status='pending', payload_json=excluded.payload_json,"
            # 显式重入队（审批续跑/看门狗重派）是新的派发意图：必须
            # 重置 attempts，否则 attempts 达上限 5 后 claim_outbox
            # 永不领取，运行在看门狗恢复循环里永久挂起
            # （2026-12-17 审计 S1 批准后卡死根因）
            " attempts=0, dispatched_at=NULL",
            (oid, run_id, attempt_id, kind,
             _dumps(payload or {"run_id": run_id, "attempt_id": attempt_id}),
             _now()))
        row = c.execute(
            "SELECT id FROM agent_outbox WHERE run_id=? AND attempt_id=?"
            " AND kind=?", (run_id, attempt_id, kind)).fetchone()
        _commit(c)
        return row[0] if row else oid
    finally:
        c.close()


def get_run(run_id):
    ensure_schema()
    c = db.conn()
    try:
        return _run_row(c.execute("SELECT * FROM runs WHERE run_id=?",
                                  (run_id,)).fetchone())
    finally:
        c.close()


def get_task(task_id):
    ensure_schema()
    c = db.conn()
    try:
        return _task_row(c.execute("SELECT * FROM tc_tasks WHERE id=?",
                                   (task_id,)).fetchone())
    finally:
        c.close()


def list_runs(owner_id, run_status=None, limit=50):
    ensure_schema()
    c = db.conn()
    try:
        sql = "SELECT * FROM runs WHERE run_status IS NOT NULL"
        params = []
        if owner_id is not None:
            sql += " AND owner_id=?"
            params.append(owner_id)
        if run_status:
            sql += " AND run_status=?"
            params.append(run_status.value if isinstance(run_status, RunStatus)
                          else str(run_status))
        sql += " ORDER BY created_at DESC LIMIT ?"
        params.append(int(limit))
        return [_run_row(r) for r in c.execute(sql, params).fetchall()]
    finally:
        c.close()


def list_active_runs(limit=200):
    """非终态运行（看门狗用）：带租约/心跳/事件游标字段。"""
    ensure_schema()
    c = db.conn()
    try:
        rows = c.execute(
            "SELECT * FROM runs WHERE run_status IS NOT NULL"
            " AND run_status NOT IN ('completed','failed','cancelled')"
            " ORDER BY created_at ASC LIMIT ?",
            (int(limit),)).fetchall()
        return [_run_row(r) for r in rows]
    finally:
        c.close()


def list_stale_leased_runs():
    """租约已过期且非终态的运行（恢复器用）。"""
    ensure_schema()
    c = db.conn()
    try:
        rows = c.execute(
            "SELECT * FROM runs WHERE run_status IS NOT NULL"
            " AND lease_expires_at IS NOT NULL AND lease_expires_at < ?",
            (_now(),)).fetchall()
        out = []
        for r in rows:
            run = _run_row(r)
            try:
                st = RunStatus(run["run_status"])
            except ValueError:
                continue
            if st not in TERMINAL_RUN_STATUSES:
                out.append(run)
        return out
    finally:
        c.close()


# ---------------------------------------------------------------- 状态机
_DEFAULT_EVENT = {
    RunStatus.queued: "run.queued",
    RunStatus.planning: "run.started",
    RunStatus.running: "run.started",
    RunStatus.waiting_input: "input.required",
    RunStatus.waiting_approval: "approval.required",
    RunStatus.pausing: "run.paused",
    RunStatus.paused: "run.paused",
    RunStatus.cancelling: "run.cancelled",
    RunStatus.cancelled: "run.cancelled",
    RunStatus.completed: "run.completed",
    RunStatus.failed: "run.failed",
    RunStatus.interrupted: "run.interrupted",
}


def _check_fencing(row, fencing_token):
    if fencing_token is None:
        return
    current = int(row["fencing_token"] or 0)
    if int(fencing_token) != current:
        raise FencingError(
            f"fencing token 不符（提交 {fencing_token}，当前 {current}），"
            "旧 worker 提交已被拦截")


def mark_run_terminal_direct(run_id, status, *, stop_reason=None,
                             error=None) -> bool:
    """终态直写兜底：正常 transition 因 DB 冲突失败时最后手段。

    直写 runs 置终态（只动非终态行），保证运行有界终止不悬挂；
    事件通道恢复后由调用方补发说明事件。返回是否实际更新。
    """
    ensure_schema()
    st = getattr(status, "value", status)
    if st not in ("completed", "failed", "cancelled"):
        return False
    c = db.conn()
    try:
        try:
            cur = c.execute(
                "UPDATE runs SET run_status=?, status=?, stop_reason=?,"
                " error=?, version=COALESCE(version,1)+1, updated_at=?"
                " WHERE run_id=?"
                " AND run_status NOT IN ('completed','failed','cancelled')",
                (st, st, (stop_reason or "")[:200],
                 (error or "")[:500], _now(), run_id))
        except Exception:
            try:
                _rollback(c)
            except Exception:
                pass
            cur = c.execute(
                "UPDATE runs SET run_status=?, status=?, stop_reason=?,"
                " version=COALESCE(version,1)+1, updated_at=?"
                " WHERE run_id=?"
                " AND run_status NOT IN ('completed','failed','cancelled')",
                (st, st, (stop_reason or "")[:200], _now(), run_id))
        _commit(c)
        return bool(getattr(cur, "rowcount", 0))
    except Exception:
        try:
            _rollback(c)
        except Exception:
            pass
        return False
    finally:
        c.close()


def transition(run_id, to_status, *, expected_version=None, fencing_token=None,
               result_quality=None, approval_status=None,
               execution_status=None, stop_reason=None, event_type=None,
               event_payload=None):
    """状态机迁移：校验 RUN_TRANSITIONS、乐观锁与 fencing，状态更新与
    事件插入同事务。返回更新后的 run dict。

    底座为 run.* 事件唯一发射源：调用方经 event_type/event_payload
    承载附加信息（如 validation_errors、auto_confirmed、critic 结论），
    不要再自行 emit 同名事件；payload 的 from_status/to_status 由底座
    写入（event_payload 同名键可覆盖摘要字段但不应改状态语义）。
    """
    ensure_schema()
    to_status = RunStatus(to_status)
    c = db.conn()
    try:
        _begin_immediate(c)
        row = _lock_run(c, run_id)
        if row is None:
            raise NotFound(f"运行不存在: {run_id}")
        run = _run_row(row)
        _check_fencing(row, fencing_token)
        if expected_version is not None and int(expected_version) != run["version"]:
            raise VersionConflict(
                f"版本冲突（期望 {expected_version}，当前 {run['version']}），"
                "请刷新后重试")
        try:
            frm = RunStatus(run["run_status"])
        except ValueError:
            raise InvalidTransition(f"当前状态未知: {run['run_status']}")
        if not can_transition(frm, to_status):
            raise InvalidTransition(
                f"不允许从 {frm.value} 迁移到 {to_status.value}")
        sets = ["run_status=?", "status=?", "version=version+1", "updated_at=?"]
        params = [to_status.value, to_status.value, _now()]
        if result_quality is not None:
            sets.append("result_quality=?")
            params.append(getattr(result_quality, "value", result_quality))
        if approval_status is not None:
            sets.append("approval_status=?")
            params.append(getattr(approval_status, "value", approval_status))
        if execution_status is not None:
            sets.append("execution_status=?")
            params.append(getattr(execution_status, "value", execution_status))
        if stop_reason is not None:
            sets.append("stop_reason=?")
            params.append(stop_reason)
        params.append(run_id)
        c.execute(f"UPDATE runs SET {', '.join(sets)} WHERE run_id=?", params)
        payload = {"from_status": frm.value, "to_status": to_status.value}
        if stop_reason:
            payload["stop_reason"] = stop_reason
        if event_payload:
            payload.update(event_payload)
        if to_status == RunStatus.waiting_approval and "approval" not in payload:
            # approval.required 事件须带完整 approval 对象（前端审批卡直读）
            arow = c.execute(
                "SELECT * FROM agent_approvals WHERE run_id=?"
                " AND status='pending' ORDER BY created_at DESC LIMIT 1",
                (run_id,)).fetchone()
            if arow is not None:
                payload["approval"] = _approval_row(arow)
                payload.setdefault("approval_id", payload["approval"]["approval_id"])
        from . import agent_events
        agent_events.emit_in_txn(
            c, run_id, event_type or _DEFAULT_EVENT[to_status], payload,
            attempt_id=run["attempt_id"])
        _commit(c)
        return get_run(run_id)
    except Exception:
        try:
            _rollback(c)
        except Exception:
            pass
        raise
    finally:
        c.close()


def update_run_meta(run_id, *, result_quality=None, approval_status=None,
                    execution_status=None, stop_reason=None, event_type=None,
                    event_payload=None, fencing_token=None):
    """不迁移 run_status 的四类状态字段更新（version+1，事件同事务）。"""
    ensure_schema()
    c = db.conn()
    try:
        _begin_immediate(c)
        row = _lock_run(c, run_id)
        if row is None:
            raise NotFound(f"运行不存在: {run_id}")
        _check_fencing(row, fencing_token)
        sets, params = ["version=version+1", "updated_at=?"], [_now()]
        for col, val in (("result_quality", result_quality),
                         ("approval_status", approval_status),
                         ("execution_status", execution_status),
                         ("stop_reason", stop_reason)):
            if val is not None:
                sets.append(f"{col}=?")
                params.append(getattr(val, "value", val))
        params.append(run_id)
        c.execute(f"UPDATE runs SET {', '.join(sets)} WHERE run_id=?", params)
        if event_type:
            from . import agent_events
            agent_events.emit_in_txn(c, run_id, event_type,
                                     event_payload or {},
                                     attempt_id=_run_row(row)["attempt_id"])
        _commit(c)
        return get_run(run_id)
    except Exception:
        try:
            _rollback(c)
        except Exception:
            pass
        raise
    finally:
        c.close()


def _plan_diff(old_plan, new_plan):
    """计划变更 diff：added/skipped/rerun 步骤与预算增量（credits 分配口径）。"""
    def _steps(plan):
        return {s.get("step_id"): s for s in (plan or {}).get("steps") or []
                if isinstance(s, dict) and s.get("step_id")}

    def _credits(steps):
        total = 0.0
        for s in steps.values():
            alloc = s.get("budget_allocation") or {}
            try:
                total += float(alloc.get("credits") or 0)
            except (TypeError, ValueError):
                pass
        return round(total, 6)

    old_steps, new_steps = _steps(old_plan), _steps(new_plan)
    added = [sid for sid in new_steps if sid not in old_steps]
    skipped = [sid for sid in old_steps if sid not in new_steps]
    rerun = [sid for sid in new_steps
             if sid in old_steps and new_steps[sid] != old_steps[sid]]
    # 门控：新增 commit 步骤，或既有步骤副作用升级为 commit → 需重新确认
    requires_confirmation = any(
        (new_steps[sid].get("side_effect") == "commit")
        for sid in added) or any(
        new_steps[sid].get("side_effect") == "commit"
        and old_steps[sid].get("side_effect") != "commit"
        for sid in rerun)
    return {
        "added_steps": added,
        "skipped_steps": skipped,
        "rerun_steps": rerun,
        "budget_delta": round(_credits(new_steps) - _credits(old_steps), 6),
        "requires_confirmation": requires_confirmation,
    }


def set_plan(run_id, plan_dict, expected_version, *, event_payload=None,
             event_type=None):
    """写入新计划版本（plan_version+1、version+1），乐观锁校验。

    事件 payload 含 plan_version/added_steps/skipped_steps/rerun_steps/
    budget_delta；重规划新增 commit 副作用步骤时运行回到 planning
    等待 plan/confirm（同事务落状态，payload.requires_confirmation=True）。

    底座为 plan.* 事件唯一发射源：调用方（Supervisor）经 event_payload
    传入附加信息（validation_errors、auto_confirmed、clarifications 等），
    核心 diff 字段由底座计算并覆盖同名键；auto_confirmed 在门控
    （requires_confirmation）时强制为 False。event_type 可覆盖默认
    plan.created/plan.revised（如计划被拒时传 run.degraded 并带错误）。
    """
    ensure_schema()
    c = db.conn()
    try:
        _begin_immediate(c)
        row = _lock_run(c, run_id)
        if row is None:
            raise NotFound(f"运行不存在: {run_id}")
        run = _run_row(row)
        if int(expected_version) != run["version"]:
            raise VersionConflict(
                f"版本冲突（期望 {expected_version}，当前 {run['version']}），"
                "请刷新后重试")
        plan = dict(plan_dict or {})
        new_pv = run["plan_version"] + 1
        plan["plan_version"] = new_pv
        diff = _plan_diff(run["plan"], plan)
        gated = False
        sets = "plan_json=?, plan_version=?, version=version+1, updated_at=?"
        params = [_dumps(plan), new_pv, _now()]
        if diff["requires_confirmation"]:
            try:
                cur = RunStatus(run["run_status"])
            except ValueError:
                cur = None
            if cur is not None and cur != RunStatus.planning \
                    and can_transition(cur, RunStatus.planning):
                sets += ", run_status='planning', status='planning'"
                gated = True
            elif cur == RunStatus.planning:
                gated = True
        params.append(run_id)
        c.execute(f"UPDATE runs SET {sets} WHERE run_id=?", params)
        from . import agent_events
        payload = dict(event_payload or {})
        payload.update({
            "plan_version": new_pv,
            "step_count": len(plan.get("steps") or []),
            "added_steps": diff["added_steps"],
            "skipped_steps": diff["skipped_steps"],
            "rerun_steps": diff["rerun_steps"],
            "budget_delta": diff["budget_delta"],
            "requires_confirmation": diff["requires_confirmation"],
            "gated_to_planning": gated,
        })
        if "auto_confirmed" in payload:
            payload["auto_confirmed"] = bool(payload["auto_confirmed"]) \
                and not diff["requires_confirmation"]
        agent_events.emit_in_txn(
            c, run_id,
            event_type or ("plan.created" if run["plan_version"] == 0
                           else "plan.revised"),
            payload,
            attempt_id=run["attempt_id"])
        _commit(c)
        return get_run(run_id)
    except Exception:
        try:
            _rollback(c)
        except Exception:
            pass
        raise
    finally:
        c.close()


def create_retry_run(old_run_id):
    """终态运行重试：新建子 Run（parent_run_id=旧 run、attempt 递增、
    回 queued 并写 outbox），同 task 的 active_run_id 指向新 run。

    终态（failed/cancelled）在 RUN_TRANSITIONS 中无出边，故重试以新
    Run 承载新 attempt，旧 Run 历史保留可读。返回新 run dict。
    """
    ensure_schema()
    c = db.conn()
    try:
        _begin_immediate(c)
        row = _lock_run(c, old_run_id)
        if row is None:
            raise NotFound(f"运行不存在: {old_run_id}")
        old = _run_row(row)
        new_run_id = f"run_{uuid.uuid4().hex[:16]}"
        attempt_id = f"attempt_{_attempt_no(old['attempt_id']) + 1}"
        now = _now()
        c.execute(
            "INSERT INTO runs(run_id, thread_id, goal, status, payload_json,"
            " created_at, task_id, parent_run_id, attempt_id, version,"
            " plan_version, plan_json, run_status, result_quality,"
            " approval_status, execution_status, stop_reason, owner_id,"
            " config_snapshot_json, budget_json, budget_used_json,"
            " fencing_token, cancel_requested, pause_requested,"
            " last_event_seq, updated_at, create_idem_key, turn_index)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (new_run_id, old["thread_id"], old["goal"], "queued",
             _dumps(old["payload"]), now, old["task_id"], old_run_id,
             attempt_id, 1, 0, None, "queued", "not_applicable",
             "not_required", "not_requested", None, old["owner_id"],
             _dumps(old["config_snapshot"]), _dumps(old["budget"]),
             _dumps({"credits_reserved": 0.0, "credits_used": 0.0,
                     "steps_reserved": 0, "steps_used": 0,
                     "tool_calls_reserved": 0, "tool_calls_used": 0}),
             0, 0, 0, 0, now, None, int(old.get("turn_index") or 1)))
        if old["task_id"]:
            c.execute(
                "UPDATE tc_tasks SET active_run_id=?, status='queued'"
                " WHERE id=?", (new_run_id, old["task_id"]))
        _insert_outbox(c, new_run_id, attempt_id, "dispatch",
                       {"run_id": new_run_id, "attempt_id": attempt_id,
                        "retry_of": old_run_id})
        from . import agent_events
        agent_events.emit_in_txn(
            c, new_run_id, "run.queued",
            {"retry_of": old_run_id, "attempt_id": attempt_id},
            attempt_id=attempt_id)
        _commit(c)
        return get_run(new_run_id)
    except Exception:
        try:
            _rollback(c)
        except Exception:
            pass
        raise
    finally:
        c.close()


def new_attempt(run_id):
    """同 run 新 attempt（interrupted→queued 恢复路径）：attempt_id 递增、
    清暂停/取消标志、写 outbox。返回新 attempt_id。"""
    ensure_schema()
    c = db.conn()
    try:
        _begin_immediate(c)
        row = _lock_run(c, run_id)
        if row is None:
            raise NotFound(f"运行不存在: {run_id}")
        run = _run_row(row)
        attempt_id = f"attempt_{_attempt_no(run['attempt_id']) + 1}"
        c.execute(
            "UPDATE runs SET attempt_id=?, cancel_requested=0,"
            " pause_requested=0, version=version+1, updated_at=?"
            " WHERE run_id=?", (attempt_id, _now(), run_id))
        _insert_outbox(c, run_id, attempt_id, "dispatch",
                       {"run_id": run_id, "attempt_id": attempt_id})
        _commit(c)
        return attempt_id
    except Exception:
        try:
            _rollback(c)
        except Exception:
            pass
        raise
    finally:
        c.close()


# ---------------------------------------------------------------- 租约与标志
def acquire_lease(run_id, worker_id, ttl_s=120):
    """获取运行租约：成功返回递增后的 fencing_token，被他人持有返回 None。"""
    ensure_schema()
    c = db.conn()
    try:
        _begin_immediate(c)
        row = _lock_run(c, run_id)
        if row is None:
            raise NotFound(f"运行不存在: {run_id}")
        run = _run_row(row)
        now = _now_dt()
        expires = run["lease_expires_at"]
        if (run["lease_owner"] and run["lease_owner"] != worker_id
                and expires and expires > now.isoformat()):
            _commit(c)
            return None
        token = run["fencing_token"] + 1
        c.execute(
            "UPDATE runs SET lease_owner=?, lease_expires_at=?,"
            " fencing_token=?, heartbeat_at=?, updated_at=? WHERE run_id=?",
            (worker_id, (now + timedelta(seconds=int(ttl_s))).isoformat(),
             token, now.isoformat(), now.isoformat(), run_id))
        _commit(c)
        return token
    except Exception:
        try:
            _rollback(c)
        except Exception:
            pass
        raise
    finally:
        c.close()


def heartbeat(run_id, fencing_token):
    """续租心跳：token 匹配才更新，返回是否成功。"""
    ensure_schema()
    c = db.conn()
    try:
        _begin_immediate(c)
        row = _lock_run(c, run_id)
        if row is None:
            return False
        if int(row["fencing_token"] or 0) != int(fencing_token):
            _commit(c)
            return False
        now = _now_dt()
        c.execute(
            "UPDATE runs SET heartbeat_at=?, lease_expires_at=?,"
            " updated_at=? WHERE run_id=?",
            (now.isoformat(), (now + timedelta(seconds=120)).isoformat(),
             now.isoformat(), run_id))
        _commit(c)
        return True
    finally:
        c.close()


def release_lease(run_id, fencing_token):
    ensure_schema()
    c = db.conn()
    try:
        _begin_immediate(c)
        row = _lock_run(c, run_id)
        if row is not None and int(row["fencing_token"] or 0) == int(fencing_token):
            c.execute(
                "UPDATE runs SET lease_owner=NULL, lease_expires_at=NULL,"
                " updated_at=? WHERE run_id=?", (_now(), run_id))
        _commit(c)
    finally:
        c.close()


def _flag(run_id, column):
    ensure_schema()
    c = db.conn()
    try:
        r = c.execute(f"SELECT {column} FROM runs WHERE run_id=?",
                      (run_id,)).fetchone()
        return bool(r[0]) if r else False
    finally:
        c.close()


def is_pause_requested(run_id):
    return _flag(run_id, "pause_requested")


def is_cancel_requested(run_id):
    return _flag(run_id, "cancel_requested")


def set_pause_requested(run_id, value=True):
    ensure_schema()
    c = db.conn()
    try:
        c.execute("UPDATE runs SET pause_requested=?, updated_at=?"
                  " WHERE run_id=?", (1 if value else 0, _now(), run_id))
        _commit(c)
    finally:
        c.close()


def set_cancel_requested(run_id, value=True):
    ensure_schema()
    c = db.conn()
    try:
        c.execute("UPDATE runs SET cancel_requested=?, updated_at=?"
                  " WHERE run_id=?", (1 if value else 0, _now(), run_id))
        _commit(c)
    finally:
        c.close()


# ---------------------------------------------------------------- Outbox
def claim_outbox(limit=20):
    """领取待派发记录（pending/failed 且 attempts<5），原子置 dispatching。

    进程重启加固：dispatching 超过 120s 未完成标记的记录视为派发者
    已死，回收为 failed 重新领取（重复派发由租约 fencing 防双跑）。
    """
    ensure_schema()
    c = db.conn()
    try:
        _begin_immediate(c)
        from datetime import timedelta as _td
        _cutoff = (datetime.now(timezone.utc) - _td(seconds=120)).isoformat()
        c.execute(
            "UPDATE agent_outbox SET status='failed'"
            " WHERE status='dispatching'"
            " AND COALESCE(claimed_at, created_at) < ?", (_cutoff,))
        if is_postgres():
            rows = c.execute(
                "SELECT * FROM agent_outbox WHERE status IN ('pending','failed')"
                " AND attempts < 5 ORDER BY created_at ASC LIMIT ?"
                " FOR UPDATE SKIP LOCKED", (int(limit),)).fetchall()
        else:
            rows = c.execute(
                "SELECT * FROM agent_outbox WHERE status IN ('pending','failed')"
                " AND attempts < 5 ORDER BY created_at ASC LIMIT ?",
                (int(limit),)).fetchall()
        out = []
        for r in rows:
            d = {k: r[k] for k in r.keys()}
            c.execute(
                "UPDATE agent_outbox SET status='dispatching',"
                " attempts=attempts+1, claimed_at=? WHERE id=?",
                (_now(), d["id"]))
            out.append({
                "id": d["id"], "run_id": d["run_id"],
                "attempt_id": d["attempt_id"], "kind": d["kind"],
                "payload": _loads(d.get("payload_json"), {}),
                "status": "dispatching",
                "attempts": int(d.get("attempts") or 0) + 1,
                "created_at": d.get("created_at"),
            })
        _commit(c)
        return out
    except Exception:
        try:
            _rollback(c)
        except Exception:
            pass
        raise
    finally:
        c.close()


def mark_outbox(outbox_id, status):
    ensure_schema()
    c = db.conn()
    try:
        c.execute(
            "UPDATE agent_outbox SET status=?, dispatched_at=? WHERE id=?",
            (status, _now() if status == "dispatched" else None, outbox_id))
        _commit(c)
    finally:
        c.close()


# ---------------------------------------------------------------- 消息与 checkpoint
def add_message(task_id, run_id, author, text, attachment_ids):
    """追加任务消息（version 按 task 递增）；有 run 时同事务发 input.received。"""
    ensure_schema()
    c = db.conn()
    try:
        _begin_immediate(c)
        r = c.execute(
            "SELECT COALESCE(MAX(version),0) FROM agent_messages"
            " WHERE task_id=?", (task_id,)).fetchone()
        version = int(r[0] or 0) + 1
        mid = f"msg_{uuid.uuid4().hex[:16]}"
        now = _now()
        c.execute(
            "INSERT INTO agent_messages(id, task_id, run_id, author, text,"
            " version, attachment_ids_json, created_at)"
            " VALUES(?,?,?,?,?,?,?,?)",
            (mid, task_id, run_id, author, text, version,
             _dumps(list(attachment_ids or [])), now))
        if run_id:
            exists = c.execute("SELECT run_id FROM runs WHERE run_id=?",
                               (run_id,)).fetchone()
            if exists:
                from . import agent_events
                agent_events.emit_in_txn(
                    c, run_id, "input.received",
                    {"message_id": mid, "author": author,
                     "text": str(text)[:500], "version": version})
        _commit(c)
        return {"id": mid, "message_id": mid, "task_id": task_id,
                "run_id": run_id, "author": author, "text": text,
                "version": version,
                "attachment_ids": list(attachment_ids or []),
                "created_at": now}
    except Exception:
        try:
            _rollback(c)
        except Exception:
            pass
        raise
    finally:
        c.close()


def list_messages(task_id):
    ensure_schema()
    c = db.conn()
    try:
        rows = c.execute(
            "SELECT * FROM agent_messages WHERE task_id=?"
            " ORDER BY version ASC", (task_id,)).fetchall()
        out = []
        for r in rows:
            d = {k: r[k] for k in r.keys()}
            out.append({
                "id": d["id"], "message_id": d["id"], "task_id": d["task_id"],
                "run_id": d.get("run_id"), "author": d.get("author"),
                "text": d.get("text"), "version": int(d.get("version") or 0),
                "attachment_ids": _loads(d.get("attachment_ids_json"), []),
                "created_at": d.get("created_at"),
            })
        return out
    finally:
        c.close()


def save_checkpoint(run_id, kind, payload):
    ensure_schema()
    cid = f"ckpt_{uuid.uuid4().hex[:16]}"
    c = db.conn()
    try:
        c.execute(
            "INSERT INTO agent_checkpoints(id, run_id, kind, payload_json,"
            " created_at) VALUES(?,?,?,?,?)",
            (cid, run_id, kind, _dumps(payload or {}), _now()))
        _commit(c)
        return cid
    finally:
        c.close()


def load_checkpoint(run_id, kind=None):
    ensure_schema()
    c = db.conn()
    try:
        if kind:
            r = c.execute(
                "SELECT * FROM agent_checkpoints WHERE run_id=? AND kind=?"
                " ORDER BY created_at DESC, id DESC LIMIT 1",
                (run_id, kind)).fetchone()
        else:
            r = c.execute(
                "SELECT * FROM agent_checkpoints WHERE run_id=?"
                " ORDER BY created_at DESC, id DESC LIMIT 1",
                (run_id,)).fetchone()
        if not r:
            return None
        d = {k: r[k] for k in r.keys()}
        return {"id": d["id"], "run_id": d["run_id"], "kind": d["kind"],
                "payload": _loads(d.get("payload_json"), {}),
                "created_at": d.get("created_at")}
    finally:
        c.close()


# ---------------------------------------------------------------- 产物
def create_artifact(run_id, kind, content, evidence_ids=None,
                    business_ref=None, *, event_payload=None):
    """创建版本化产物（version=1、content_hash 落库），发 artifact.created。

    底座为 artifact.created 唯一发射源；event_payload 承载调用方附加
    信息（summary、validation 等），核心字段由底座覆盖同名键。
    """
    ensure_schema()
    aid = f"artifact_{uuid.uuid4().hex[:16]}"
    chash = artifact_hash(content)
    payload = {"content": content, "history": []}
    c = db.conn()
    try:
        _begin_immediate(c)
        _rrow = c.execute(
            "SELECT task_id, thread_id, turn_index FROM runs WHERE run_id=?",
            (run_id,)).fetchone()
        _thread_id = (_rrow[1] or _rrow[0]) if _rrow else None
        _turn_index = int(_rrow[2] or 1) if _rrow else None
        c.execute(
            "INSERT INTO artifacts(id, owner_type, owner_id, stage, kind,"
            " status, payload_json, created_at, version, content_hash,"
            " evidence_ids_json, business_ref, approval_status,"
            " execution_status, thread_id, turn_index)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (aid, "agent_run", run_id, "agent", kind, "ready",
             _dumps(payload), _now(), 1, chash,
             _dumps(list(evidence_ids or [])), business_ref,
             "not_required", "not_requested", _thread_id, _turn_index))
        exists = c.execute("SELECT run_id FROM runs WHERE run_id=?",
                           (run_id,)).fetchone()
        if exists:
            from . import agent_events
            payload = dict(event_payload or {})
            payload.update({"artifact_id": aid, "kind": kind, "version": 1,
                            "content_hash": chash})
            agent_events.emit_in_txn(
                c, run_id, "artifact.created", payload)
        _commit(c)
        return get_artifact(aid)
    except Exception:
        try:
            _rollback(c)
        except Exception:
            pass
        raise
    finally:
        c.close()


def revise_artifact(artifact_id, content, *, event_payload=None):
    """修订产物：同行 version+1 并把旧版本内容存入 payload.history
    （保留审计历史，artifact_id 不变，审批按 version/hash 失效）。
    artifact.revised 由底座唯一发射，event_payload 承载附加信息。"""
    ensure_schema()
    c = db.conn()
    try:
        _begin_immediate(c)
        r = c.execute("SELECT * FROM artifacts WHERE id=?",
                      (artifact_id,)).fetchone()
        if not r:
            raise NotFound(f"产物不存在: {artifact_id}")
        art = _artifact_row(r)
        payload = dict(art["payload"])
        history = list(payload.get("history") or [])
        history.append({"version": art["version"],
                        "content": payload.get("content"),
                        "content_hash": art["content_hash"],
                        "revised_at": _now()})
        payload["history"] = history
        payload["content"] = content
        new_version = art["version"] + 1
        new_hash = artifact_hash(content)
        c.execute(
            "UPDATE artifacts SET payload_json=?, version=?, content_hash=?,"
            " approval_status='pending' WHERE id=?",
            (_dumps(payload), new_version, new_hash, artifact_id))
        if art["run_id"]:
            from . import agent_events
            payload = dict(event_payload or {})
            payload.update({"artifact_id": artifact_id,
                            "version": new_version,
                            "content_hash": new_hash})
            agent_events.emit_in_txn(
                c, art["run_id"], "artifact.revised", payload)
        _commit(c)
        return get_artifact(artifact_id)
    except Exception:
        try:
            _rollback(c)
        except Exception:
            pass
        raise
    finally:
        c.close()


def get_artifact(artifact_id):
    ensure_schema()
    c = db.conn()
    try:
        return _artifact_row(c.execute(
            "SELECT * FROM artifacts WHERE id=?", (artifact_id,)).fetchone())
    finally:
        c.close()


def list_artifacts(run_id):
    ensure_schema()
    c = db.conn()
    try:
        rows = c.execute(
            "SELECT * FROM artifacts WHERE owner_type='agent_run'"
            " AND owner_id=? ORDER BY created_at ASC", (run_id,)).fetchall()
        return [_artifact_row(r) for r in rows]
    finally:
        c.close()


def update_artifact_status(artifact_id, *, approval_status=None,
                           execution_status=None, status=None,
                           business_ref=None):
    ensure_schema()
    sets, params = [], []
    for col, val in (("approval_status", approval_status),
                     ("execution_status", execution_status),
                     ("status", status), ("business_ref", business_ref)):
        if val is not None:
            sets.append(f"{col}=?")
            params.append(getattr(val, "value", val))
    if not sets:
        return get_artifact(artifact_id)
    c = db.conn()
    try:
        params.append(artifact_id)
        c.execute(f"UPDATE artifacts SET {', '.join(sets)} WHERE id=?", params)
        _commit(c)
        return get_artifact(artifact_id)
    finally:
        c.close()


# ---------------------------------------------------------------- 证据
def add_evidence(run_id, ev: dict, *, event_payload=None):
    """写入证据（content_hash 缺省按 payload/summary 计算），发 evidence.added。

    evidence.added 由底座唯一发射；event_payload 承载附加信息，
    ev 内的 step_id/agent_role 会透传到事件字段。
    """
    ensure_schema()
    ev = dict(ev or {})
    eid = ev.get("evidence_id") or f"ev_{uuid.uuid4().hex[:16]}"
    payload = ev.get("payload") or {}
    chash = ev.get("content_hash") or content_hash_of(
        payload or ev.get("summary") or "")
    c = db.conn()
    try:
        _begin_immediate(c)
        c.execute(
            "INSERT INTO agent_evidence(evidence_id, run_id, tool_call_id,"
            " source, domain, resource_ref, fetched_at, content_hash,"
            " is_demo, quality_scope, summary, payload_json, created_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)"
            " ON CONFLICT(evidence_id) DO NOTHING",
            (eid, run_id, ev.get("tool_call_id"), ev.get("source") or "",
             ev.get("domain") or "", ev.get("resource_ref") or "",
             ev.get("fetched_at") or _now(), chash,
             1 if ev.get("is_demo") else 0, ev.get("quality_scope") or "",
             ev.get("summary") or "", _dumps(payload), _now()))
        exists = c.execute("SELECT run_id FROM runs WHERE run_id=?",
                           (run_id,)).fetchone()
        if exists:
            from . import agent_events
            payload = dict(event_payload or {})
            payload.update({"evidence_id": eid,
                            "source": ev.get("source") or "",
                            "summary": (ev.get("summary") or "")[:300]})
            agent_events.emit_in_txn(
                c, run_id, "evidence.added", payload,
                step_id=ev.get("step_id"), agent_role=ev.get("agent_role"))
        _commit(c)
        return eid
    except Exception:
        try:
            _rollback(c)
        except Exception:
            pass
        raise
    finally:
        c.close()


def list_evidence(run_id, limit=100, offset=0):
    ensure_schema()
    c = db.conn()
    try:
        rows = c.execute(
            "SELECT * FROM agent_evidence WHERE run_id=?"
            " ORDER BY created_at ASC, evidence_id ASC LIMIT ? OFFSET ?",
            (run_id, int(limit), int(offset))).fetchall()
        return [_evidence_row(r) for r in rows]
    finally:
        c.close()


def count_evidence(run_id):
    ensure_schema()
    c = db.conn()
    try:
        return int(c.execute(
            "SELECT COUNT(*) FROM agent_evidence WHERE run_id=?",
            (run_id,)).fetchone()[0])
    finally:
        c.close()


# ---------------------------------------------------------------- 预算
def _budget_state(run):
    budget = run.get("budget") or {}
    used = dict(run.get("budget_used") or {})
    for k, dv in (("credits_reserved", 0.0), ("credits_used", 0.0),
                  ("steps_reserved", 0), ("steps_used", 0),
                  ("tool_calls_reserved", 0), ("tool_calls_used", 0)):
        used.setdefault(k, dv)
    return budget, used


def get_budget(run_id):
    run = get_run(run_id)
    if run is None:
        raise NotFound(f"运行不存在: {run_id}")
    budget, used = _budget_state(run)
    max_credits = float(budget.get("max_credits") or 0)
    max_steps = int(budget.get("max_steps") or 0)
    max_tools = int(budget.get("max_tool_calls") or 0)
    return {
        "budget": budget,
        "used": used,
        "remaining": {
            "credits": round(max_credits - used["credits_used"]
                             - used["credits_reserved"], 6),
            "steps": max_steps - used["steps_used"] - used["steps_reserved"],
            "tool_calls": (max_tools - used["tool_calls_used"]
                           - used["tool_calls_reserved"]),
        },
        "exhausted": (
            used["credits_used"] + used["credits_reserved"] >= max_credits
            or used["steps_used"] + used["steps_reserved"] >= max_steps
            or used["tool_calls_used"] + used["tool_calls_reserved"] >= max_tools),
    }


def reserve_budget(run_id, credits=0.0, steps=0, tool_calls=0):
    """预留预算：任一维度超限整体拒绝（返回 False，不部分预留）。"""
    ensure_schema()
    c = db.conn()
    try:
        _begin_immediate(c)
        row = _lock_run(c, run_id)
        if row is None:
            raise NotFound(f"运行不存在: {run_id}")
        run = _run_row(row)
        budget, used = _budget_state(run)
        if (used["credits_used"] + used["credits_reserved"] + float(credits)
                > float(budget.get("max_credits") or 0)):
            _commit(c)
            return False
        if (used["steps_used"] + used["steps_reserved"] + int(steps)
                > int(budget.get("max_steps") or 0)):
            _commit(c)
            return False
        if (used["tool_calls_used"] + used["tool_calls_reserved"]
                + int(tool_calls) > int(budget.get("max_tool_calls") or 0)):
            _commit(c)
            return False
        used["credits_reserved"] = round(
            used["credits_reserved"] + float(credits), 6)
        used["steps_reserved"] += int(steps)
        used["tool_calls_reserved"] += int(tool_calls)
        c.execute(
            "UPDATE runs SET budget_used_json=?, updated_at=? WHERE run_id=?",
            (_dumps(used), _now(), run_id))
        from . import agent_events
        agent_events.emit_in_txn(
            c, run_id, "budget.updated",
            {"action": "reserve", "credits": float(credits),
             "steps": int(steps), "tool_calls": int(tool_calls),
             "used": used}, attempt_id=run["attempt_id"])
        _commit(c)
        return True
    except Exception:
        try:
            _rollback(c)
        except Exception:
            pass
        raise
    finally:
        c.close()


def settle_budget(run_id, credits_actual=0.0, usage=None):
    """结算预算：实际用量计入 used，并按实际量冲减对应预留（不低于 0）。

    usage 可含 steps / tool_calls 实际量。返回 get_budget 结果。
    """
    ensure_schema()
    usage = usage or {}
    c = db.conn()
    try:
        _begin_immediate(c)
        row = _lock_run(c, run_id)
        if row is None:
            raise NotFound(f"运行不存在: {run_id}")
        run = _run_row(row)
        _budget, used = _budget_state(run)
        ca = float(credits_actual or 0)
        used["credits_used"] = round(used["credits_used"] + ca, 6)
        used["credits_reserved"] = round(
            max(0.0, used["credits_reserved"] - ca), 6)
        for key_used, key_res, ukey in (
                ("steps_used", "steps_reserved", "steps"),
                ("tool_calls_used", "tool_calls_reserved", "tool_calls")):
            actual = int(usage.get(ukey) or 0)
            used[key_used] += actual
            used[key_res] = max(0, used[key_res] - actual)
        c.execute(
            "UPDATE runs SET budget_used_json=?, updated_at=? WHERE run_id=?",
            (_dumps(used), _now(), run_id))
        from . import agent_events
        agent_events.emit_in_txn(
            c, run_id, "budget.updated",
            {"action": "settle", "credits_actual": ca, "usage": usage,
             "used": used}, attempt_id=run["attempt_id"])
        _commit(c)
        return get_budget(run_id)
    except Exception:
        try:
            _rollback(c)
        except Exception:
            pass
        raise
    finally:
        c.close()


# ---------------------------------------------------------------- 审批
def create_approval(run_id, step_id, artifact_id, action: dict,
                    risk_level="medium", resource_ref="",
                    resource_version=""):
    """创建审批：绑定 artifact 当前 version/hash 与资源版本，发 approval.required。"""
    ensure_schema()
    art = get_artifact(artifact_id) if artifact_id else None
    aid = f"approval_{uuid.uuid4().hex[:16]}"
    expires = (_now_dt() + timedelta(hours=72)).isoformat()
    c = db.conn()
    try:
        _begin_immediate(c)
        c.execute(
            "INSERT INTO agent_approvals(id, run_id, step_id, artifact_id,"
            " artifact_version, artifact_hash, resource_ref,"
            " resource_version, action_json, risk_level, status,"
            " expires_at, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,'pending',?,?)",
            (aid, run_id, step_id, artifact_id,
             art["version"] if art else None,
             art["content_hash"] if art else "",
             resource_ref or (art["business_ref"] if art else "") or "",
             resource_version or "", _dumps(action or {}), risk_level,
             expires, _now()))
        exists = c.execute("SELECT run_id FROM runs WHERE run_id=?",
                           (run_id,)).fetchone()
        if exists:
            c.execute(
                "UPDATE runs SET approval_status='pending', updated_at=?"
                " WHERE run_id=?", (_now(), run_id))
            # approval.required 事件携带完整 approval 对象（前端审批卡直读）
            approval_obj = _approval_row(c.execute(
                "SELECT * FROM agent_approvals WHERE id=?", (aid,)).fetchone())
            from . import agent_events
            agent_events.emit_in_txn(
                c, run_id, "approval.required",
                {"approval": approval_obj, "approval_id": aid,
                 "step_id": step_id, "artifact_id": artifact_id,
                 "touchpoint": {"type": "approval", "required": True,
                                "one_click": True, "label": "写动作审批",
                                "approval_id": aid},
                 "risk_level": risk_level},
                step_id=step_id)
        _commit(c)
        return get_approval(aid)
    except Exception:
        try:
            _rollback(c)
        except Exception:
            pass
        raise
    finally:
        c.close()


def get_approval(approval_id):
    ensure_schema()
    c = db.conn()
    try:
        return _approval_row(c.execute(
            "SELECT * FROM agent_approvals WHERE id=?",
            (approval_id,)).fetchone())
    finally:
        c.close()


def list_approvals(run_id):
    ensure_schema()
    c = db.conn()
    try:
        rows = c.execute(
            "SELECT * FROM agent_approvals WHERE run_id=?"
            " ORDER BY created_at ASC", (run_id,)).fetchall()
        return [_approval_row(r) for r in rows]
    finally:
        c.close()


_APPROVAL_FIELDS = {
    "status", "decided_by", "decided_at", "expires_at", "risk_level",
    "resource_ref", "resource_version", "artifact_version", "artifact_hash",
}


def update_approval(approval_id, **fields):
    ensure_schema()
    sets, params = [], []
    for k, v in fields.items():
        if k == "action":
            sets.append("action_json=?")
            params.append(_dumps(v or {}))
        elif k in _APPROVAL_FIELDS:
            sets.append(f"{k}=?")
            params.append(getattr(v, "value", v))
    if not sets:
        return get_approval(approval_id)
    c = db.conn()
    try:
        params.append(approval_id)
        c.execute(f"UPDATE agent_approvals SET {', '.join(sets)} WHERE id=?",
                  params)
        _commit(c)
        return get_approval(approval_id)
    finally:
        c.close()


# ---------------------------------------------------------------- 工具执行幂等
def _tool_row(r):
    if r is None:
        return None
    d = {k: r[k] for k in r.keys()}
    return {
        "idem_key": d.get("idem_key"),
        "run_id": d.get("run_id"),
        "step_id": d.get("step_id"),
        "tool_name": d.get("tool_name"),
        "args_hash": d.get("args_hash"),
        "status": d.get("status"),
        "result": _loads(d.get("result_json"), None),
        "external_ref": d.get("external_ref"),
        "created_at": d.get("created_at"),
        "updated_at": d.get("updated_at"),
    }


def claim_tool_execution(idem_key, run_id, step_id, tool_name, args_hash):
    """原子占位：INSERT ON CONFLICT DO NOTHING；冲突返回已有行 created=False。"""
    ensure_schema()
    c = db.conn()
    try:
        _begin_immediate(c)
        cur = c.execute(
            "INSERT INTO tool_executions(idem_key, run_id, step_id,"
            " tool_name, args_hash, status, created_at, updated_at)"
            " VALUES(?,?,?,?,?,'running',?,?)"
            " ON CONFLICT(idem_key) DO NOTHING",
            (idem_key, run_id, step_id, tool_name, args_hash, _now(), _now()))
        created = (cur.rowcount or 0) == 1
        row = _tool_row(c.execute(
            "SELECT * FROM tool_executions WHERE idem_key=?",
            (idem_key,)).fetchone())
        _commit(c)
        return row, created
    except Exception:
        try:
            _rollback(c)
        except Exception:
            pass
        raise
    finally:
        c.close()


def finish_tool_execution(idem_key, status, result=None, external_ref=None):
    ensure_schema()
    c = db.conn()
    try:
        c.execute(
            "UPDATE tool_executions SET status=?, result_json=?,"
            " external_ref=?, updated_at=? WHERE idem_key=?",
            (status, _dumps(result) if result is not None else None,
             external_ref, _now(), idem_key))
        _commit(c)
        return get_tool_execution(idem_key)
    finally:
        c.close()


def get_tool_execution(idem_key):
    ensure_schema()
    c = db.conn()
    try:
        return _tool_row(c.execute(
            "SELECT * FROM tool_executions WHERE idem_key=?",
            (idem_key,)).fetchone())
    finally:
        c.close()


# ---------------------------------------------------------------- 线程/轮次
def _insert_thread_row(c, task_id, owner_id, title, run_id, now):
    c.execute(
        "INSERT INTO agent_threads(thread_id, task_id, owner_id, title,"
        " status, last_run_id, created_at, updated_at)"
        " VALUES(?,?,?,?,?,?,?,?)"
        " ON CONFLICT(thread_id) DO UPDATE SET last_run_id=excluded.last_run_id,"
        " updated_at=excluded.updated_at",
        (task_id, task_id, owner_id, (title or "")[:200], "active",
         run_id, now, now))


def _thread_status_from_run(run_status):
    """线程状态 = 活跃运行的 run_status（规范状态集直通，前端同口径）。"""
    canonical = {s.value for s in RunStatus}
    return run_status if run_status in canonical else (run_status or "queued")


def _thread_row(c, task_id):
    r = c.execute("SELECT * FROM agent_threads WHERE thread_id=?",
                  (task_id,)).fetchone()
    if r is None:
        return None
    return {k: r[k] for k in r.keys()}


def _is_delegation_child(run) -> bool:
    """委派子运行（config_snapshot.delegation 标记）：不计入轮次。"""
    snap = run.get("config_snapshot") or {}
    return isinstance(snap, dict) and bool(snap.get("delegation"))


def _turn_runs(runs):
    """轮次运行集：排除委派子运行（子运行 completed 不得掩盖父运行
    waiting_approval 等活跃状态）。"""
    return [r for r in runs if not _is_delegation_child(r)]


def _active_turn_run(task, runs):
    """线程活跃运行：tc_tasks.active_run_id 优先；无活跃指针时取
    最新轮次运行（turn_index 最大、创建最晚的轮次运行）。"""
    turns = _turn_runs(runs)
    if not turns:
        return None
    by_id = {r["run_id"]: r for r in turns}
    active = by_id.get(task.get("active_run_id"))
    if active is not None:
        return active
    return sorted(
        turns, key=lambda r: (int(r.get("turn_index") or 1),
                              r.get("created_at") or "",
                              r["run_id"]))[-1]


def _thread_summary(task, runs):
    turns = _turn_runs(runs)
    active = _active_turn_run(task, runs)
    turn_count = max((int(r.get("turn_index") or 1) for r in turns),
                     default=0)
    updated = max((r.get("updated_at") or r.get("created_at") or ""
                   for r in turns), default=task.get("created_at"))
    active_id = active["run_id"] if active else task.get("active_run_id")
    domain = ""
    if active:
        domain = ((active.get("config_snapshot") or {}).get("context")
                  or {}).get("domain") or ""
    return {
        "thread_id": task["task_id"],
        "task_id": task["task_id"],
        "title": task.get("title") or (task.get("instruction") or "")[:40],
        # 状态取活跃运行（最新 turn）的 run_status：
        # waiting_approval/waiting_input/running/planning 优先于
        # 已完成的子运行/旧轮次
        "status": _thread_status_from_run(
            active["run_status"] if active else task.get("status")),
        "updated_at": updated,
        "last_run_id": active_id,
        "active_run_id": active_id,
        "run_ids": [r["run_id"] for r in sorted(
            turns, key=lambda r: (int(r.get("turn_index") or 1),
                                  r.get("created_at") or ""))],
        "domain": domain,
        "turn_count": turn_count,
        "owner_id": task.get("owner_id"),
        "created_at": task.get("created_at"),
    }


def list_threads(owner_id, limit=50, offset=0, q=None):
    """线程列表：Thread=Task、Turn=Run；旧任务经回填同口径可读。

    分页 limit/offset（按 updated_at 倒序切片）；q 按标题/指令过滤。
    """
    ensure_schema()
    c = db.conn()
    try:
        sql = "SELECT * FROM tc_tasks WHERE id IN (SELECT DISTINCT task_id" \
              " FROM runs WHERE task_id IS NOT NULL)"
        params = []
        if owner_id is not None:
            sql += " AND (owner_id=? OR created_by=?)"
            params += [owner_id, owner_id]
        if q:
            sql += " AND (title LIKE ? OR instruction LIKE ?)"
            params += [f"%{q}%", f"%{q}%"]
        sql += " ORDER BY created_at DESC LIMIT ?"
        params.append(int(limit) + int(offset))
        tasks = [_task_row(r) for r in c.execute(sql, params).fetchall()]
        # 单次 IN 查询替代逐任务 N+1（2026-12-24 性能基线：50 任务
        # 逐个查 runs 使 P95 194ms/max 738ms，行为不变只改取数方式）
        runs_by_task: dict = {}
        if tasks:
            marks = ",".join("?" for _ in tasks)
            rows = c.execute(
                "SELECT * FROM runs WHERE task_id IN (%s)"
                " ORDER BY created_at ASC" % marks,
                tuple(t["task_id"] for t in tasks)).fetchall()
            for r in rows:
                run = _run_row(r)
                runs_by_task.setdefault(run.get("task_id"), []).append(run)
        out = [_thread_summary(task, runs_by_task.get(task["task_id"], []))
               for task in tasks]
        out.sort(key=lambda t: t["updated_at"] or "", reverse=True)
        return out[int(offset):int(offset) + int(limit)]
    finally:
        c.close()


def thread_summary(thread_id):
    """轻量线程摘要（创建响应/列表复用，不聚合产物审批，保受理延迟）。"""
    ensure_schema()
    task = get_task(thread_id)
    if task is None:
        return None
    c = db.conn()
    try:
        rows = c.execute(
            "SELECT * FROM runs WHERE task_id=? ORDER BY created_at ASC",
            (thread_id,)).fetchall()
        return _thread_summary(task, [_run_row(r) for r in rows])
    finally:
        c.close()


def get_thread(thread_id):
    """线程详情聚合：{thread, turns, artifacts, approvals, last_event_seq}。"""
    ensure_schema()
    task = get_task(thread_id)
    if task is None:
        return None
    c = db.conn()
    try:
        rows = c.execute(
            "SELECT * FROM runs WHERE task_id=?"
            " ORDER BY turn_index ASC, created_at ASC",
            (thread_id,)).fetchall()
        runs = [_run_row(r) for r in rows]
    finally:
        c.close()
    turns, artifacts, approvals = [], [], []
    for run in _turn_runs(runs):
        arts = list_artifacts(run["run_id"])
        apprs = list_approvals(run["run_id"])
        artifacts.extend(arts)
        approvals.extend(apprs)
        turns.append({
            "turn_id": f"{thread_id}:turn-{int(run.get('turn_index') or 1)}"
                       f":{run['run_id']}",
            "run_id": run["run_id"], "task_id": run["task_id"],
            "thread_id": thread_id,
            "role": "user", "text": run["goal"],
            "turn_index": int(run.get("turn_index") or 1),
            "parent_run_id": run["parent_run_id"],
            "attempt_id": run["attempt_id"],
            "goal": run["goal"], "run_status": run["run_status"],
            "result_quality": run["result_quality"],
            "approval_status": run["approval_status"],
            "execution_status": run["execution_status"],
            "stop_reason": run["stop_reason"],
            "version": run["version"], "plan_version": run["plan_version"],
            "last_event_seq": run["last_event_seq"],
            "artifact_ids": [a["artifact_id"] for a in arts],
            "approval_ids": [a["approval_id"] for a in apprs],
            "created_at": run["created_at"], "updated_at": run["updated_at"],
        })
    active = _active_turn_run(task, runs)
    return {
        "thread": _thread_summary(task, runs),
        "turns": turns,
        "artifacts": artifacts,
        "approvals": approvals,
        "last_event_seq": int(active["last_event_seq"]) if active else 0,
        "messages": list_messages(thread_id),
    }


def _thread_history(runs):
    """上一轮结论/成果引用（进入新轮次计划上下文，事件可追溯）。"""
    history = []
    for run in runs:
        arts = list_artifacts(run["run_id"])
        history.append({
            "run_id": run["run_id"],
            "turn_index": int(run.get("turn_index") or 1),
            "goal": (run.get("goal") or "")[:300],
            "run_status": run["run_status"],
            "result_quality": run["result_quality"],
            "stop_reason": run.get("stop_reason"),
            "artifact_refs": [
                {"artifact_id": a["artifact_id"], "kind": a["kind"],
                 "version": a["version"],
                 "content_hash": a["content_hash"],
                 "business_ref": a["business_ref"]} for a in arts],
        })
    return history


def create_turn(owner_id, thread_id, req):
    """同线程新轮次：继承上下文（上一轮结论/成果引用进计划上下文）。

    上一轮非终态时拒绝（409 语义由 InvalidTransition 承载）：运行中
    转向请用 steer，等待审批/输入请先处理或取消。幂等键同 create 口径。
    返回 (thread_id, run_id, turn_index)。
    """
    from .agent_dto import CreateTurnRequest
    ensure_schema()
    if isinstance(req, dict):
        req = CreateTurnRequest(**req)
    task = get_task(thread_id)
    if task is None:
        raise NotFound("线程不存在")
    assert_run_owner({"owner_id": task.get("owner_id")},
                     {"username": owner_id} if isinstance(owner_id, str)
                     else owner_id)
    idem = req.idempotency_key
    c = db.conn()
    try:
        _begin_immediate(c)
        if idem:
            hit = c.execute(
                "SELECT run_id, task_id, turn_index FROM runs"
                " WHERE owner_id=? AND create_idem_key=?"
                " ORDER BY created_at ASC LIMIT 1",
                (task.get("owner_id"), idem)).fetchone()
            if hit:
                _commit(c)
                return hit[1], hit[0], int(hit[2] or 1)
        rows = c.execute(
            "SELECT * FROM runs WHERE task_id=?"
            " ORDER BY turn_index ASC, created_at ASC",
            (thread_id,)).fetchall()
        runs = [_run_row(r) for r in rows]
        if not runs:
            raise NotFound("线程不存在")
        # 上一轮判定与历史继承只看轮次运行（委派子运行不算轮次）
        runs = _turn_runs(runs)
        if not runs:
            raise NotFound("线程不存在")
        last = _active_turn_run(task, runs) or runs[-1]
        try:
            last_status = RunStatus(last["run_status"])
        except ValueError:
            last_status = None
        if last_status not in TERMINAL_RUN_STATUSES:
            raise InvalidTransition(
                f"上一轮运行仍处于 {last['run_status']}，不能开启新轮次；"
                "运行中转向请使用 steer，或先取消当前运行")
        turn_index = max(int(r.get("turn_index") or 1) for r in runs) + 1
        history = _thread_history(runs)
        inherited_ids = [ref["artifact_id"] for h in history
                         for ref in h["artifact_refs"]]
        prev_snapshot = dict(last.get("config_snapshot") or {})
        context = (req.context.model_dump() if req.context is not None
                   else dict(prev_snapshot.get("context") or {}))
        context["thread_history"] = history
        context["inherited_artifact_ids"] = inherited_ids
        constraints = (req.constraints.model_dump()
                       if req.constraints is not None
                       else dict(prev_snapshot.get("constraints") or {}))
        budget = (req.budget.model_dump() if req.budget is not None
                  else dict(last.get("budget") or {}))
        config_snapshot = {
            "suite_id": prev_snapshot.get("suite_id"),
            "context": context, "constraints": constraints,
            "expected_artifacts": list(req.expected_artifacts),
            "model_preference": getattr(req, "model_preference", None),
            "thread_context": {
                "thread_id": thread_id, "turn_index": turn_index,
                "previous_run_id": last["run_id"], "history": history,
                "inherited_artifact_ids": inherited_ids,
            },
        }
        run_id = f"run_{uuid.uuid4().hex[:16]}"
        attempt_id = "attempt_1"
        now = _now()
        payload = {"instruction": req.instruction, "context": context,
                   "constraints": constraints, "budget": budget,
                   "expected_artifacts": list(req.expected_artifacts),
                   "thread_id": thread_id, "turn_index": turn_index}
        c.execute(
            "INSERT INTO runs(run_id, thread_id, goal, status, payload_json,"
            " created_at, task_id, parent_run_id, attempt_id, version,"
            " plan_version, plan_json, run_status, result_quality,"
            " approval_status, execution_status, stop_reason, owner_id,"
            " config_snapshot_json, budget_json, budget_used_json,"
            " fencing_token, cancel_requested, pause_requested,"
            " last_event_seq, updated_at, create_idem_key, turn_index)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (run_id, thread_id, req.instruction, "queued", _dumps(payload),
             now, thread_id, last["run_id"], attempt_id, 1, 0, None,
             "queued", "not_applicable", "not_required", "not_requested",
             None, task.get("owner_id"), _dumps(config_snapshot),
             _dumps(budget),
             _dumps({"credits_reserved": 0.0, "credits_used": 0.0,
                     "steps_reserved": 0, "steps_used": 0,
                     "tool_calls_reserved": 0, "tool_calls_used": 0}),
             0, 0, 0, 0, now, idem, turn_index))
        c.execute(
            "UPDATE tc_tasks SET active_run_id=?, status='queued' WHERE id=?",
            (run_id, thread_id))
        _insert_thread_row(c, thread_id, task.get("owner_id"),
                           task.get("title"), run_id, now)
        _insert_outbox(c, run_id, attempt_id, "dispatch",
                       {"run_id": run_id, "attempt_id": attempt_id,
                        "thread_id": thread_id, "turn_index": turn_index})
        from . import agent_events
        agent_events.emit_in_txn(
            c, run_id, "thread.turn_created",
            {"thread_id": thread_id, "turn_index": turn_index,
             "previous_run_id": last["run_id"],
             "inherited_artifact_ids": inherited_ids,
             "instruction": req.instruction[:200]},
            attempt_id=attempt_id)
        agent_events.emit_in_txn(
            c, run_id, "run.queued",
            {"task_id": thread_id, "thread_id": thread_id,
             "turn_index": turn_index,
             "previous_run_id": last["run_id"],
             "instruction": req.instruction[:200]},
            attempt_id=attempt_id)
        _commit(c)
    except Exception:
        try:
            _rollback(c)
        except Exception:
            pass
        raise
    finally:
        c.close()
    # 轮次指令落消息（supervisor 参数解析/上下文读取同口径）
    add_message(thread_id, run_id, task.get("owner_id"), req.instruction, [])
    return thread_id, run_id, turn_index


# ---------------------------------------------------------------- Steer 队列
class RunTerminalError(Exception):
    """终态运行收到 steer（路由映射 409 run_terminal）。"""


def _steer_row(r):
    if r is None:
        return None
    d = {k: r[k] for k in r.keys()}
    return {
        "steer_id": d.get("id"), "id": d.get("id"),
        "run_id": d.get("run_id"), "thread_id": d.get("thread_id"),
        "message": d.get("message"), "idempotency_key": d.get("idem_key"),
        "status": d.get("status") or "received",
        "boundary": d.get("boundary"),
        "applied_step_id": d.get("applied_step_id"),
        "latency_ms": d.get("latency_ms"),
        "received_at": d.get("received_at"), "applied_at": d.get("applied_at"),
    }


def add_steer(run_id, message, idem_key=None, author=""):
    """运行中转向消息落库 + steer.received 事件（同事务）。

    终态/cancelling 运行抛 RunTerminalError；幂等键命中返回既有
    steer（deduped=True，不重复发事件）。返回 (steer, deduped)。
    """
    ensure_schema()
    run = get_run(run_id)
    if run is None:
        raise NotFound(f"运行不存在: {run_id}")
    try:
        st = RunStatus(run["run_status"])
    except ValueError:
        st = None
    if st in TERMINAL_RUN_STATUSES or st == RunStatus.cancelling:
        raise RunTerminalError(
            f"运行已处于终态 {run['run_status']}，不能再 steer；"
            "请在同一线程开启新轮次")
    c = db.conn()
    try:
        _begin_immediate(c)
        if idem_key:
            hit = c.execute(
                "SELECT * FROM agent_steer_messages WHERE run_id=?"
                " AND idem_key=?", (run_id, idem_key)).fetchone()
            if hit:
                _commit(c)
                return _steer_row(hit), True
        sid = f"steer_{uuid.uuid4().hex[:16]}"
        now = _now()
        thread_id = run.get("thread_id") or run.get("task_id")
        c.execute(
            "INSERT INTO agent_steer_messages(id, run_id, thread_id,"
            " message, idem_key, status, received_at)"
            " VALUES(?,?,?,?,?,'received',?)",
            (sid, run_id, thread_id, message, idem_key, now))
        from . import agent_events
        agent_events.emit_in_txn(
            c, run_id, "steer.received",
            {"steer_id": sid, "message": str(message)[:500],
             "author": author, "received_at": now,
             "run_status": run["run_status"]},
            attempt_id=run["attempt_id"])
        _commit(c)
        return get_steer(sid), False
    except Exception:
        try:
            _rollback(c)
        except Exception:
            pass
        raise
    finally:
        c.close()


def get_steer(steer_id):
    ensure_schema()
    c = db.conn()
    try:
        return _steer_row(c.execute(
            "SELECT * FROM agent_steer_messages WHERE id=?",
            (steer_id,)).fetchone())
    finally:
        c.close()


def list_steers(run_id, status=None):
    ensure_schema()
    c = db.conn()
    try:
        sql = "SELECT * FROM agent_steer_messages WHERE run_id=?"
        params = [run_id]
        if status:
            sql += " AND status=?"
            params.append(status)
        sql += " ORDER BY received_at ASC, id ASC"
        return [_steer_row(r) for r in c.execute(sql, params).fetchall()]
    finally:
        c.close()


def apply_pending_steers(run_id, boundary, step_id=None):
    """下一步边界注入：received → applied + steer.applied 事件。

    每条 applied 事件带 latency_ms（received→applied），供验收指标
    直接从事件流复算。返回本轮应用的 steer 列表。
    """
    ensure_schema()
    c = db.conn()
    try:
        _begin_immediate(c)
        rows = c.execute(
            "SELECT * FROM agent_steer_messages WHERE run_id=?"
            " AND status='received' ORDER BY received_at ASC, id ASC",
            (run_id,)).fetchall()
        if not rows:
            _commit(c)
            return []
        from . import agent_events
        applied = []
        for r in rows:
            steer = _steer_row(r)
            now_dt = _now_dt()
            try:
                recv_dt = datetime.fromisoformat(
                    str(steer["received_at"]).replace("Z", "+00:00"))
                latency_ms = max(0, int((now_dt - recv_dt).total_seconds()
                                        * 1000))
            except Exception:
                latency_ms = 0
            now = now_dt.isoformat()
            c.execute(
                "UPDATE agent_steer_messages SET status='applied',"
                " boundary=?, applied_step_id=?, latency_ms=?,"
                " applied_at=? WHERE id=?",
                (boundary, step_id, latency_ms, now, steer["steer_id"]))
            agent_events.emit_in_txn(
                c, run_id, "steer.applied",
                {"steer_id": steer["steer_id"], "boundary": boundary,
                 "step_id": step_id, "latency_ms": latency_ms,
                 "message": str(steer["message"])[:500],
                 "received_at": steer["received_at"], "applied_at": now},
                step_id=step_id)
            steer.update({"status": "applied", "boundary": boundary,
                          "applied_step_id": step_id,
                          "latency_ms": latency_ms, "applied_at": now})
            applied.append(steer)
        _commit(c)
        return applied
    except Exception:
        try:
            _rollback(c)
        except Exception:
            pass
        raise
    finally:
        c.close()


# ---------------------------------------------------------------- 会话授权
def _grant_row(r):
    if r is None:
        return None
    d = {k: r[k] for k in r.keys()}
    return {
        "grant_id": d.get("id"), "id": d.get("id"),
        "thread_id": d.get("thread_id"), "tool_name": d.get("tool_name"),
        "scope": "thread",
        "owner_id": d.get("owner_id"), "status": d.get("status") or "active",
        "created_at": d.get("created_at"), "revoked_at": d.get("revoked_at"),
        "expires_at": d.get("expires_at"),
        "last_used_at": d.get("last_used_at"),
        "use_count": int(d.get("use_count") or 0),
    }


def _grant_expired(grant, now_iso=None):
    expires = grant.get("expires_at")
    return bool(expires) and str(expires) <= (now_iso or _now())


def create_grant(thread_id, tool_name, owner_id, expires_at=None):
    """创建会话授权（同线程同工具 active 已存在则返回既有，幂等）。"""
    ensure_schema()
    c = db.conn()
    try:
        _begin_immediate(c)
        hit = c.execute(
            "SELECT * FROM agent_session_grants WHERE thread_id=?"
            " AND tool_name=? AND status='active' ORDER BY created_at DESC",
            (thread_id, tool_name)).fetchone()
        if hit:
            grant = _grant_row(hit)
            if not _grant_expired(grant):
                _commit(c)
                return grant, True
            c.execute(
                "UPDATE agent_session_grants SET status='expired'"
                " WHERE id=?", (grant["grant_id"],))
        gid = f"grant_{uuid.uuid4().hex[:16]}"
        now = _now()
        c.execute(
            "INSERT INTO agent_session_grants(id, thread_id, tool_name,"
            " owner_id, status, created_at, expires_at, use_count)"
            " VALUES(?,?,?,?, 'active', ?, ?, 0)",
            (gid, thread_id, tool_name, owner_id, now, expires_at))
        _commit(c)
        return get_grant(gid), False
    except Exception:
        try:
            _rollback(c)
        except Exception:
            pass
        raise
    finally:
        c.close()


def get_grant(grant_id):
    ensure_schema()
    c = db.conn()
    try:
        return _grant_row(c.execute(
            "SELECT * FROM agent_session_grants WHERE id=?",
            (grant_id,)).fetchone())
    finally:
        c.close()


def list_grants(thread_id, include_inactive=False):
    ensure_schema()
    c = db.conn()
    try:
        sql = "SELECT * FROM agent_session_grants WHERE thread_id=?"
        if not include_inactive:
            sql += " AND status='active'"
        sql += " ORDER BY created_at ASC"
        rows = c.execute(sql, (thread_id,)).fetchall()
        out = []
        for r in rows:
            grant = _grant_row(r)
            if grant["status"] == "active" and _grant_expired(grant):
                grant["status"] = "expired"
                if not include_inactive:
                    continue
            out.append(grant)
        return out
    finally:
        c.close()


def revoke_grant(thread_id, tool_name):
    """撤销授权：active→revoked（过期者标 expired）；无 active 返回 None。"""
    ensure_schema()
    c = db.conn()
    try:
        _begin_immediate(c)
        hit = c.execute(
            "SELECT * FROM agent_session_grants WHERE thread_id=?"
            " AND tool_name=? AND status='active' ORDER BY created_at DESC",
            (thread_id, tool_name)).fetchone()
        if not hit:
            _commit(c)
            return None
        grant = _grant_row(hit)
        now = _now()
        new_status = "expired" if _grant_expired(grant, now) else "revoked"
        c.execute(
            "UPDATE agent_session_grants SET status=?, revoked_at=?"
            " WHERE id=?", (new_status, now, grant["grant_id"]))
        _commit(c)
        return get_grant(grant["grant_id"])
    finally:
        c.close()


def find_active_grant(thread_id, tool_name):
    """审批门查询：仅同线程、active、未过期授权生效（跨线程不生效）。"""
    if not thread_id or not tool_name:
        return None
    ensure_schema()
    c = db.conn()
    try:
        hit = c.execute(
            "SELECT * FROM agent_session_grants WHERE thread_id=?"
            " AND tool_name=? AND status='active' ORDER BY created_at DESC",
            (thread_id, tool_name)).fetchone()
        if not hit:
            return None
        grant = _grant_row(hit)
        if _grant_expired(grant):
            c.execute(
                "UPDATE agent_session_grants SET status='expired'"
                " WHERE id=?", (grant["grant_id"],))
            _commit(c)
            return None
        return grant
    finally:
        c.close()


def mark_grant_used(grant_id):
    ensure_schema()
    c = db.conn()
    try:
        c.execute(
            "UPDATE agent_session_grants SET use_count=use_count+1,"
            " last_used_at=? WHERE id=?", (_now(), grant_id))
        _commit(c)
        return get_grant(grant_id)
    finally:
        c.close()


# ---------------------------------------------------------------- 工作台汇总
def workspace_summary(owner_id):
    """首页汇总：最近任务 / 等待人工 / 可继续失败 / 已交付成果计数。"""
    ensure_schema()
    runs = list_runs(owner_id, limit=200)
    waiting_statuses = {"waiting_input", "waiting_approval"}
    continuable_statuses = {"failed", "interrupted"}
    c = db.conn()
    try:
        if owner_id is not None:
            pending_approvals = int(c.execute(
                "SELECT COUNT(*) FROM agent_approvals a JOIN runs r"
                " ON r.run_id=a.run_id WHERE a.status='pending'"
                " AND r.owner_id=?", (owner_id,)).fetchone()[0])
            artifact_count = int(c.execute(
                "SELECT COUNT(*) FROM artifacts a JOIN runs r"
                " ON r.run_id=a.owner_id WHERE a.owner_type='agent_run'"
                " AND r.owner_id=?", (owner_id,)).fetchone()[0])
        else:
            pending_approvals = int(c.execute(
                "SELECT COUNT(*) FROM agent_approvals WHERE status='pending'"
            ).fetchone()[0])
            artifact_count = int(c.execute(
                "SELECT COUNT(*) FROM artifacts WHERE owner_type='agent_run'"
            ).fetchone()[0])
    finally:
        c.close()
    def _brief(run):
        return {"run_id": run["run_id"], "task_id": run["task_id"],
                "goal": (run["goal"] or "")[:80],
                "run_status": run["run_status"],
                "result_quality": run["result_quality"],
                "approval_status": run["approval_status"],
                "execution_status": run["execution_status"],
                "version": run["version"],
                "updated_at": run["updated_at"],
                "created_at": run["created_at"]}
    return {
        "recent_tasks": [_brief(r) for r in runs[:10]],
        "waiting_human": {
            "count": sum(1 for r in runs if r["run_status"] in waiting_statuses),
            "pending_approvals": pending_approvals,
            "items": [_brief(r) for r in runs
                      if r["run_status"] in waiting_statuses][:10],
        },
        "continuable_failures": {
            "count": sum(1 for r in runs
                         if r["run_status"] in continuable_statuses),
            "items": [_brief(r) for r in runs
                      if r["run_status"] in continuable_statuses][:10],
        },
        "delivered": {
            "artifact_count": artifact_count,
            "completed_runs": sum(1 for r in runs
                                  if r["run_status"] == "completed"),
        },
        "total_runs": len(runs),
    }
