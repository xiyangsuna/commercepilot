"""统一运行事件（Agent-first P0，方案 §9.3/§9.4）。

agent_run_events 是产品运行日志真源：(run_id, seq) 唯一，seq 在数据库
事务内串行分配（PG 对 runs 行 SELECT ... FOR UPDATE；SQLite 用
BEGIN IMMEDIATE 语义），事件插入与 runs.last_event_seq 更新同事务提交。
payload 落库前脱敏：敏感键剔除、长字符串截断 2000 字符。
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

from . import db
from .config import is_postgres

_SENSITIVE_SUBSTRINGS = (
    "token", "secret", "password", "passwd", "authorization",
    "api_key", "apikey", "credential", "private_key", "access_key",
)
_MAX_STR = 2000

# ---------------------------------------------------------------- 真实链路事件契约
# Codex 式真实回答链路：计划→工具→反思→补查→Critic→结论全程可见。
# 工具终态沿用既有 tool.completed/tool.failed（即 tool.finished 契约：
# 带 duration_ms 与 evidence_summary）；新增类型如下。前端按本表渲染
# 反思/Critic 轮次行；payload 字段为最小保证集（可多不可少）。
REAL_CHAIN_EVENT_TYPES = {
    "plan.round",          # 循环逐轮规划决策（理由摘要+拟调工具）
    "reflection.round",    # 反思轮次（证据账本裁决与下一步决定）
    "requery.started",     # 补查（关联触发它的证据缺口）
    "critic.challenge",    # Critic 单条质疑
    "critic.revision",     # Critic 修正动作（拦截/降级/剥离无据断言）
    "conclusion.emitted",  # 结论发出（带证据引用；被拦截时带 missing）
}

# 事件字段契约（前端跟进线据此渲染；测试以此断言字段完备性）
EVENT_CONTRACT = {
    "plan.created": ["rationale", "execution_mode"],
    "plan.round": ["round", "rationale", "execution_mode", "finish",
                   "tool_calls"],
    "tool.started": ["tool", "tool_call_id", "args_summary", "args_keys"],
    "tool.completed": ["tool", "tool_call_id", "status", "duration_ms",
                       "evidence_summary"],
    "tool.failed": ["tool", "tool_call_id", "status", "duration_ms",
                    "evidence_summary"],
    "evidence.added": ["evidence_id", "source"],
    "reflection.round": ["round", "phase", "present_kinds", "missing_kinds",
                         "sufficient", "note", "decision",
                         "independent_source_count"],
    "requery.started": ["tool", "gap", "origin"],
    "critic.challenge": ["issue_type", "severity", "detail"],
    "critic.revision": ["action", "detail"],
    "critic.completed": ["passed", "reasons", "independent_source_count",
                         "missing"],
    "conclusion.emitted": ["status", "verdict", "execution_mode",
                           "evidence_ids", "missing"],
}


def summarize_args(args, max_chars=240):
    """工具参数摘要：键=值截断串（脱敏后），供 tool.started 展示。

    只展示执行摘要，不含思维链；敏感键经 redact 剔除，长值截断。
    """
    clean = redact(args or {})
    if not isinstance(clean, dict) or not clean:
        return "（无参数）"
    parts = []
    for k in sorted(clean):
        v = clean[k]
        text = v if isinstance(v, str) else _dumps(v)
        parts.append(f"{k}={str(text)[:60]}")
    out = "，".join(parts)
    return out[:max_chars]


def summarize_evidence(items, cap=8):
    """证据摘要：条数 + 前 cap 条 {id,kind,source,title}（截断）。"""
    items = list(items or [])
    return {
        "count": len(items),
        "items": [{"id": e.get("id"), "kind": e.get("kind"),
                   "source": e.get("source"),
                   "title": str(e.get("title") or e.get("summary") or "")[:60],
                   "is_demo": bool(e.get("is_demo"))}
                  for e in items[:cap]],
        "sources": sorted({str(e.get("source")) for e in items
                           if e.get("source")}),
    }


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _dumps(v) -> str:
    return json.dumps(v, ensure_ascii=False, default=str)


def _loads(v, default=None):
    try:
        return json.loads(v) if v else default
    except Exception:
        return default


def _is_sensitive_key(key) -> bool:
    k = str(key).lower()
    if k == "key" or k.endswith("_key"):
        return True
    return any(s in k for s in _SENSITIVE_SUBSTRINGS)


def redact(payload):
    """递归脱敏：剔除敏感键，长字符串截断 2000 字符。返回新对象。"""
    if isinstance(payload, dict):
        out = {}
        for k, v in payload.items():
            if _is_sensitive_key(k):
                continue
            out[k] = redact(v)
        return out
    if isinstance(payload, (list, tuple)):
        return [redact(v) for v in payload]
    if isinstance(payload, str):
        return payload[:_MAX_STR]
    return payload


def _begin_immediate(c):
    """SQLite 下开启 BEGIN IMMEDIATE 事务（写锁前置，串行化 seq 分配）。"""
    if is_postgres():
        return
    try:
        c.execute("BEGIN IMMEDIATE")
    except Exception:
        # 已在事务内（调用方已开启）：busy_timeout 兜底串行化
        pass


def emit_in_txn(c, run_id, type, payload=None, *, step_id=None,
                agent_role=None, attempt_id=""):
    """在调用方已开启的事务内分配 seq 并插入事件（不 commit）。

    调用方须已持有 runs 行锁（PG: SELECT ... FOR UPDATE；SQLite:
    BEGIN IMMEDIATE）。供 agent_run_store.transition 等同事务复用。
    """
    if is_postgres():
        # 原子递增分配 seq：UPDATE 行锁串行化，不依赖先行 SELECT 锁的可见性；
        # 插入失败时同事务回滚，递增一并撤销，不产生空洞。
        row = c.execute(
            "UPDATE runs SET last_event_seq=COALESCE(last_event_seq,0)+1"
            " WHERE run_id=? RETURNING last_event_seq, task_id, attempt_id",
            (run_id,)).fetchone()
        if row is None:
            raise KeyError(f"run 不存在: {run_id}")
        seq = int(row[0])
        task_id, run_attempt = row[1] or "", row[2] or ""
    else:
        row = c.execute(
            "SELECT last_event_seq, task_id, attempt_id FROM runs"
            " WHERE run_id=?", (run_id,)).fetchone()
        if row is None:
            raise KeyError(f"run 不存在: {run_id}")
        seq = int(row[0] or 0) + 1
        task_id, run_attempt = row[1] or "", row[2] or ""
        c.execute("UPDATE runs SET last_event_seq=? WHERE run_id=?",
                  (seq, run_id))
    event = {
        "schema_version": 1,
        "event_id": f"evt_{uuid.uuid4().hex}",
        "seq": seq,
        "task_id": task_id,
        "run_id": run_id,
        "attempt_id": attempt_id or run_attempt,
        "step_id": step_id,
        "agent_role": agent_role,
        "type": type,
        "occurred_at": _now(),
        "payload": redact(payload or {}),
    }
    c.execute(
        "INSERT INTO agent_run_events(id, run_id, seq, schema_version, type,"
        " step_id, agent_role, attempt_id, payload_json, occurred_at)"
        " VALUES(?,?,?,?,?,?,?,?,?,?)",
        (event["event_id"], run_id, seq, 1, type, step_id, agent_role,
         event["attempt_id"], _dumps(event["payload"]), event["occurred_at"]))
    return event


def emit(run_id, type, payload=None, *, step_id=None, agent_role=None,
         attempt_id="", conn=None):
    """写入一条运行事件并返回事件 dict（RunEvent 形状）。

    conn 给定时在该连接事务内写入且不 commit（调用方负责提交）；
    否则自开事务：PG 锁 runs 行、SQLite BEGIN IMMEDIATE，串行分配 seq。
    """
    from . import agent_run_store as store
    store.ensure_schema()
    if conn is not None:
        return emit_in_txn(conn, run_id, type, payload, step_id=step_id,
                           agent_role=agent_role, attempt_id=attempt_id)
    last_exc = None
    for _attempt in range(10):
        c = db.conn()
        try:
            _begin_immediate(c)
            if is_postgres():
                c.execute("SELECT run_id FROM runs WHERE run_id=? FOR UPDATE",
                          (run_id,)).fetchone()
            event = emit_in_txn(c, run_id, type, payload, step_id=step_id,
                                agent_role=agent_role, attempt_id=attempt_id)
            c.commit()
            return event
        except Exception as e:  # 唯一键冲突等：回滚后重试分配
            last_exc = e
            try:
                c.rollback()
            except Exception:
                pass
            if isinstance(e, KeyError):
                raise
        finally:
            c.close()
    raise RuntimeError(f"事件写入失败（重试耗尽）: {last_exc}")


def _event_row(r):
    payload = _loads(r["payload_json"], {})
    # task_id 不在事件表内：由 list_events 关联 runs 补齐；单行构造时留空
    return {
        "schema_version": int(r["schema_version"] or 1),
        "event_id": r["id"],
        "seq": int(r["seq"]),
        "task_id": r["task_id"] if "task_id" in r.keys() else "",
        "run_id": r["run_id"],
        "attempt_id": r["attempt_id"] or "",
        "step_id": r["step_id"],
        "agent_role": r["agent_role"],
        "type": r["type"],
        "occurred_at": r["occurred_at"],
        "payload": payload if isinstance(payload, dict) else {"value": payload},
    }


def list_events(run_id, after_seq=0, limit=200):
    """按 seq 升序返回 after_seq 之后的事件（SSE 补发/重放用）。"""
    from . import agent_run_store as store
    store.ensure_schema()
    c = db.conn()
    try:
        rows = c.execute(
            "SELECT e.*, r.task_id AS task_id FROM agent_run_events e"
            " LEFT JOIN runs r ON r.run_id = e.run_id"
            " WHERE e.run_id=? AND e.seq>? ORDER BY e.seq ASC LIMIT ?",
            (run_id, int(after_seq or 0), int(limit))).fetchall()
        return [_event_row(r) for r in rows]
    finally:
        c.close()
