"""E1 观测适配层：Codex 事件离线消费 → 本地 trace/scores 双写。

设计（docs/design-eval-observability-and-memory-2026-12-22.md §3）：
- 事件订阅离线消费，不侵入 supervisor 主链路：后台轮询线程（+
  面板打开时同步追赶）扫描已终态（含 waiting_approval）的 codex
  run，从事件真源 agent_run_events 组装本地 trace（trace_events
  span 树）与 scores（trace_scores），五指标沿用
  services.metrics.compute_metrics_from_events 口径。
- 观测失败只计数留痕（codex_observation_state.error），绝不影响
  任务执行；同 run 重复消费幂等（适配层标记整批替换），事件 seq
  前进（waiting_approval→终态）自动重消费刷新。
- Langfuse：有 key 时终态 run 本地双写后经 observability.
  backfill_run 上报（只报一次）；无 key 本地完整落盘并诚实标注
  not_configured_local_only（未连通·本地观测），不阻塞。
- migration 归本模块：agent_evidence.data_time 列（加列+回填，
  payload.data_time 优先、fetched_at 兜底）、trace_scores.source
  列、codex_observation_state 表、成本统一视图 v_run_cost
  （Codex credits / Harness credits / trace cost_usd 三口径归一；
  人民币估算仅 CP_CREDIT_CNY_RATE 配置时由面板层给出，不编造
  汇率；token 标注路由层数值不可信）。
- 字段命名对齐 OTel GenAI 语义约定（gen_ai.*，锁当前口径）。
"""
from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime, timedelta, timezone

from .. import db

ADAPTER_NODE = "codex_observability"
SCORE_SOURCE = "codex_observability"
TERMINAL_STATUSES = ("completed", "failed", "cancelled", "interrupted",
                     "waiting_approval")
FINAL_STATUSES = ("completed", "failed", "cancelled", "interrupted")
DELTA_TYPES = {"message_delta", "reasoning_delta", "plan_delta",
               "tool_progress", "token_usage"}
SKIP_TYPES = {"host_heartbeat"}

_schema_ready = None
_schema_lock = threading.Lock()
_consume_lock = threading.Lock()

_poller_thread: threading.Thread | None = None
_poller_stop = threading.Event()
_poller_status: dict = {"running": False, "last_cycle_at": None,
                        "last_result": None, "cycles": 0, "errors": 0}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _loads(v, default=None):
    if isinstance(v, (dict, list)):
        return v
    try:
        return json.loads(v) if v else default
    except Exception:
        return default


def _parse_ts(v):
    if not v:
        return None
    try:
        dt = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None


# ---------------------------------------------------------------- schema
_VIEW_SQL = """
CREATE VIEW v_run_cost AS
SELECT r.run_id AS run_id,
       COALESCE(m.engine, 'model_loop') AS engine,
       r.task_id AS task_id,
       r.owner_id AS owner_id,
       r.run_status AS run_status,
       r.result_quality AS result_quality,
       COALESCE(l.credits,
                CAST(json_extract(r.budget_used_json, '$.credits_used')
                     AS REAL), 0) AS credits,
       COALESCE(t.cost_usd, 0) AS cost_usd,
       COALESCE(l.tokens_input, 0) AS tokens_input,
       COALESCE(l.tokens_output, 0) AS tokens_output,
       COALESCE(l.tokens_reasoning, 0) AS tokens_reasoning,
       COALESCE(l.tokens_total, 0) AS tokens_total,
       COALESCE(l.evidence_count, e.evidence_count, 0) AS evidence_count,
       COALESCE(l.delegate_calls, 0) AS delegate_calls,
       COALESCE(l.budget_tripped, 0) AS budget_tripped,
       l.terminal_state AS terminal_state,
       CASE WHEN l.run_id IS NOT NULL THEN 'codex_cost_ledger'
            WHEN CAST(json_extract(r.budget_used_json, '$.credits_used')
                      AS REAL) > 0 THEN 'harness_budget_settle'
            ELSE 'no_cost_record' END AS credits_source,
       'token 为路由层数值，不计真实成本' AS token_note,
       r.created_at AS created_at,
       r.updated_at AS updated_at
FROM runs r
LEFT JOIN codex_run_map m ON m.run_id = r.run_id
LEFT JOIN codex_cost_ledger l ON l.run_id = r.run_id
LEFT JOIN (SELECT run_id, SUM(cost_usd) AS cost_usd FROM trace_events
           GROUP BY run_id) t ON t.run_id = r.run_id
LEFT JOIN (SELECT run_id, COUNT(*) AS evidence_count FROM agent_evidence
           GROUP BY run_id) e ON e.run_id = r.run_id
"""


def _cols(c, table):
    try:
        return {r[1] for r in c.execute(
            f"PRAGMA table_info({table})").fetchall()}
    except Exception:
        try:
            c.rollback()
        except Exception:
            pass
        return set()


def ensure_e1_schema() -> None:
    """E1 migration（幂等，SQLite/PG 双兼容）。"""
    global _schema_ready
    from ..config import db_identity
    key = (db_identity(), db.schema_generation())
    if _schema_ready == key:
        # 探活：测试隔离 DROP 非核心表/视图时重建
        c = db.conn()
        try:
            c.execute("SELECT 1 FROM codex_observation_state LIMIT 0")
            c.execute("SELECT 1 FROM v_run_cost LIMIT 0")
            if "data_time" in _cols(c, "agent_evidence"):
                return
        except Exception:
            try:
                c.rollback()
            except Exception:
                pass
        finally:
            c.close()
        _schema_ready = None
    with _schema_lock:
        if _schema_ready == key:
            return
        from .. import agent_run_store as store
        from .. import observability
        from . import cost_ledger, engine_switch
        db.init_db()
        store.ensure_schema()
        observability.ensure_observability_schema()
        engine_switch.ensure_schema()
        cost_ledger.ensure_schema()
        c = db.conn()
        try:
            for table, col, typ in (
                    ("agent_evidence", "data_time", "TEXT"),
                    ("trace_scores", "source", "TEXT")):
                cols = _cols(c, table)
                if cols and col not in cols:
                    try:
                        c.execute(
                            f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
                        c.commit()
                    except Exception as exc:
                        try:
                            c.rollback()
                        except Exception:
                            pass
                        if "duplicate" not in str(exc).lower() \
                                and "already exists" not in str(exc).lower():
                            raise
            c.executescript("""
            CREATE TABLE IF NOT EXISTS codex_observation_state(
                run_id TEXT PRIMARY KEY, trace_id TEXT, engine TEXT,
                run_status TEXT, result_quality TEXT,
                source_last_seq INTEGER DEFAULT 0,
                source_event_count INTEGER DEFAULT 0,
                trace_event_count INTEGER DEFAULT 0,
                score_count INTEGER DEFAULT 0,
                metrics_json TEXT, langfuse_status TEXT,
                langfuse_trace_url TEXT, error TEXT,
                observed_at TEXT, updated_at TEXT);
            CREATE INDEX IF NOT EXISTS idx_codex_obs_state_status
                ON codex_observation_state(run_status, updated_at);
            CREATE INDEX IF NOT EXISTS idx_agent_evidence_data_time
                ON agent_evidence(data_time);
            CREATE INDEX IF NOT EXISTS idx_trace_scores_run_source
                ON trace_scores(run_id, source);
            """)
            c.commit()
            # 视图重建（SQLite 无 CREATE OR REPLACE VIEW，统一 drop+create）
            try:
                c.execute("DROP VIEW IF EXISTS v_run_cost")
                c.execute(_VIEW_SQL)
                c.commit()
            except Exception:
                try:
                    c.rollback()
                except Exception:
                    pass
                raise
        finally:
            c.close()
        _schema_ready = key
        backfill_evidence_data_time()


def _find_data_time(obj, depth: int = 0):
    """payload 内递归找 data_time（顶层/provenance/嵌套证据，深度≤3）。"""
    if depth > 3 or not isinstance(obj, dict):
        return None
    v = obj.get("data_time")
    if isinstance(v, str) and v:
        return v
    for key in ("provenance", "evidence", "data", "payload"):
        found = _find_data_time(obj.get(key), depth + 1)
        if found:
            return found
    return None


def backfill_evidence_data_time(limit: int = 20000,
                                run_id: str = "") -> int:
    """agent_evidence.data_time 回填：payload.data_time 优先，
    fetched_at 兜底。分批循环至补完或达 limit 上限；只补空列，
    不覆盖已有值。无可填来源的行留 NULL 并在面板计数明示。"""
    total_filled = 0
    while total_filled < int(limit):
        c = db.conn()
        try:
            if "data_time" not in _cols(c, "agent_evidence"):
                return total_filled
            sql = ("SELECT evidence_id, payload_json, fetched_at"
                   " FROM agent_evidence WHERE data_time IS NULL")
            params: list = []
            if run_id:
                sql += " AND run_id=?"
                params.append(run_id)
            sql += " LIMIT ?"
            params.append(min(500, int(limit) - total_filled))
            rows = c.execute(sql, params).fetchall()
            if not rows:
                return total_filled
            filled = 0
            for r in rows:
                payload = _loads(r["payload_json"], {}) or {}
                data_time = _find_data_time(payload) or r["fetched_at"]
                if data_time:
                    c.execute("UPDATE agent_evidence SET data_time=?"
                              " WHERE evidence_id=? AND data_time IS NULL",
                              (str(data_time), r["evidence_id"]))
                    filled += 1
            c.commit()
            total_filled += filled
            if filled == 0:
                return total_filled  # 剩余行无可填来源，避免死循环
        except Exception:
            try:
                c.rollback()
            except Exception:
                pass
            raise
        finally:
            c.close()
    return total_filled


# ---------------------------------------------------------------- 读取
def _row_dict(r):
    return {k: r[k] for k in r.keys()} if r is not None else None


def _load_run_bundle(run_id: str) -> dict | None:
    c = db.conn()
    try:
        run = _row_dict(c.execute(
            "SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone())
        if run is None:
            return None
        run_map = _row_dict(c.execute(
            "SELECT * FROM codex_run_map WHERE run_id=?",
            (run_id,)).fetchone())
        events = []
        after = 0
        while True:
            rows = c.execute(
                "SELECT seq, type, agent_role, step_id, payload_json,"
                " occurred_at FROM agent_run_events"
                " WHERE run_id=? AND seq>? ORDER BY seq ASC LIMIT 2000",
                (run_id, after)).fetchall()
            if not rows:
                break
            for r in rows:
                payload = _loads(r["payload_json"], {}) or {}
                events.append({
                    "seq": int(r["seq"]), "type": r["type"],
                    "agent_role": r["agent_role"], "step_id": r["step_id"],
                    "payload": payload if isinstance(payload, dict)
                    else {"value": payload},
                    "occurred_at": r["occurred_at"]})
            after = events[-1]["seq"]
            if len(rows) < 2000:
                break
        evidence = [_row_dict(r) for r in c.execute(
            "SELECT evidence_id, source, domain, fetched_at, data_time,"
            " content_hash, quality_scope, is_demo FROM agent_evidence"
            " WHERE run_id=? ORDER BY created_at ASC", (run_id,)).fetchall()]
        ledger = _row_dict(c.execute(
            "SELECT * FROM codex_cost_ledger WHERE run_id=?",
            (run_id,)).fetchone())
        approvals = [_row_dict(r) for r in c.execute(
            "SELECT status, decided_by FROM agent_approvals"
            " WHERE run_id=?", (run_id,)).fetchall()]
        state = _row_dict(c.execute(
            "SELECT * FROM codex_observation_state WHERE run_id=?",
            (run_id,)).fetchone())
        return {"run": run, "run_map": run_map, "events": events,
                "evidence": evidence, "ledger": ledger,
                "approvals": approvals, "state": state}
    finally:
        c.close()


def _is_codex_bundle(bundle: dict) -> bool:
    if (bundle.get("run_map") or {}).get("engine") == "codex":
        return True
    return any(e.get("agent_role") == "codex_kernel"
               for e in bundle.get("events") or [])


# ---------------------------------------------------------------- 组装
def _trim_payload(ev: dict) -> dict:
    """事件 payload 瘦身：只留观测所需字段，不落原始通知全量。"""
    p = ev.get("payload") or {}
    out = {"source_seq": ev["seq"], "occurred_at": ev.get("occurred_at"),
           "source_type": ev["type"]}
    for key in ("tool", "server", "status", "item_type", "human_summary",
                "message", "quality", "verdict", "delegate_status",
                "delegate_credits", "delegate_evidence_count",
                "turn_status", "passed", "invalid_refs",
                "independent_source_count", "evidence_id", "source",
                "summary", "decision", "approval_id", "stop_reason",
                "gap_recovered", "note"):
        if p.get(key) is not None:
            v = p[key]
            out[key] = v[:300] if isinstance(v, str) else v
    if p.get("tool"):
        out["gen_ai.tool.name"] = p["tool"]
    if isinstance(p.get("evidence_ids"), list):
        out["evidence_ids"] = p["evidence_ids"][:50]
        out["evidence_count"] = len(p["evidence_ids"])
    if isinstance(p.get("plan"), list):
        out["plan_steps"] = len(p["plan"])
    if isinstance(p.get("missing"), list):
        out["missing_count"] = len(p["missing"])
    if p.get("duration_ms") is not None:
        out["duration_ms"] = p["duration_ms"]
    if ev["type"] in ("critic.completed", "critic_rejected",
                      "delegate_guardrail_tripped"):
        out["structured"] = True
        if ev["type"] != "critic.completed":
            out["validation_failed"] = True
    if ev["type"] == "tool_call" or (
            ev["type"] == "item_completed"
            and p.get("item_type") == "mcpToolCall"):
        if p.get("status") in ("failed", "error"):
            out["error"] = f"tool {p.get('tool')} status={p.get('status')}"
    return out


def _observation_type(ev: dict) -> str:
    t = ev["type"]
    p = ev.get("payload") or {}
    if t.startswith("critic"):
        return "evaluator"
    if t.startswith("approval"):
        return "guardrail"
    if t == "evidence.added":
        return "retriever"
    if p.get("item_type") == "mcpToolCall" or t in DELTA_TYPES:
        return "tool"
    if t in ("plan_updated", "turn_started", "turn_completed"):
        return "agent"
    return "span"


def _event_type_name(ev: dict) -> str:
    p = ev.get("payload") or {}
    if ev["type"] == "item_completed" \
            and p.get("item_type") == "mcpToolCall":
        return "tool_call"
    if ev["type"] == "conclusion.emitted":
        return "conclusion"
    return ev["type"]


def _build_trace(bundle: dict, trace_id: str, langfuse_on: bool):
    """事件流 → trace 行（seq 自 1 连续）+ 指标输入 + 结论 claims。"""
    run = bundle["run"]
    events = bundle["events"]
    run_status = run.get("run_status") or run.get("status") or ""
    quality = run.get("result_quality") or ""
    first_at = events[0]["occurred_at"] if events else run.get("created_at")
    last_at = events[-1]["occurred_at"] if events else run.get("updated_at")
    t0, t1 = _parse_ts(first_at), _parse_ts(last_at)
    total_ms = int((t1 - t0).total_seconds() * 1000) \
        if t0 and t1 and t1 >= t0 else None

    rows = []

    def add(event_type, agent, payload, *, observation_type="span",
            duration_ms=None, created_at=None, parent_id="root",
            tokens_in=0, tokens_out=0):
        rows.append({
            "seq": len(rows) + 1, "event_type": event_type, "agent": agent,
            "payload": payload, "observation_type": observation_type,
            "duration_ms": duration_ms,
            "created_at": created_at or _now(),
            "parent_id": parent_id, "tokens_in": tokens_in,
            "tokens_out": tokens_out})

    add("trace_start", "observability", {
        "name": "codex_run", "engine": "codex",
        "run_status": run_status, "quality": quality,
        # 离线组装：组装时尚未上报 Langfuse，backfill 据此补传
        "langfuse": False, "langfuse_client": False,
        "langfuse_configured": langfuse_on,
        "source": ADAPTER_NODE,
        "gen_ai.operation.name": "invoke_agent",
        "gen_ai.system": "codex_kernel",
        "goal": str(run.get("goal") or "")[:200],
    }, observation_type="trace", created_at=first_at, parent_id=None)

    delta_agg: dict = {}
    claims: list = []
    conclusion_payload: dict = {}
    prev_ts = t0
    for ev in events:
        t = ev["type"]
        if t in SKIP_TYPES:
            delta_agg.setdefault(t, {"count": 0, "chars": 0})
            delta_agg[t]["count"] += 1
            continue
        if t in DELTA_TYPES:
            agg = delta_agg.setdefault(
                t, {"count": 0, "chars": 0, "first_seq": ev["seq"]})
            agg["count"] += 1
            agg["last_seq"] = ev["seq"]
            text = (ev["payload"] or {}).get("text_delta") or ""
            agg["chars"] += len(text) if isinstance(text, str) else 0
            continue
        if t == "conclusion.emitted":
            conclusion_payload = ev["payload"] or {}
            claims = conclusion_payload.get("claims") or []
            if not quality:
                quality = conclusion_payload.get("quality") or ""
        ts = _parse_ts(ev.get("occurred_at"))
        gap_ms = int((ts - prev_ts).total_seconds() * 1000) \
            if ts and prev_ts and ts >= prev_ts else None
        if ts:
            prev_ts = ts
        p = ev["payload"] or {}
        duration = p.get("duration_ms") or p.get("durationMs")
        if duration is None:
            duration = gap_ms
        add(_event_type_name(ev), ev.get("agent_role") or "codex_kernel",
            _trim_payload(ev), observation_type=_observation_type(ev),
            duration_ms=int(duration) if duration is not None else None,
            created_at=ev.get("occurred_at"))

    ledger = bundle.get("ledger") or {}
    for t, agg in sorted(delta_agg.items()):
        payload = {"source_type": t, "aggregated": True, **agg}
        if t == "token_usage":
            payload.update({
                "tokens_input": int(ledger.get("tokens_input") or 0),
                "tokens_output": int(ledger.get("tokens_output") or 0),
                "tokens_total": int(ledger.get("tokens_total") or 0),
                "token_note": "token 为路由层数值，不计真实成本"})
        add(t, "codex_kernel", payload, observation_type="span",
            created_at=last_at,
            tokens_in=int(ledger.get("tokens_input") or 0)
            if t == "token_usage" else 0,
            tokens_out=int(ledger.get("tokens_output") or 0)
            if t == "token_usage" else 0)

    add("trace_end", "observability", {
        "name": "codex_run", "status": run_status, "quality": quality,
        "credits": float(ledger.get("credits") or 0),
        "evidence_count": len(bundle.get("evidence") or []),
        "source_event_count": len(events),
    }, observation_type="trace", duration_ms=total_ms,
        created_at=last_at, parent_id=None)
    return rows, claims, conclusion_payload, total_ms


def _build_scores(bundle: dict, metrics: dict, total_ms,
                  conclusion_payload: dict) -> list:
    run = bundle["run"]
    run_status = run.get("run_status") or run.get("status") or ""
    quality = run.get("result_quality") \
        or conclusion_payload.get("quality") or ""
    ledger = bundle.get("ledger") or {}
    credits = float(ledger.get("credits") or 0)
    evidence_count = len(bundle.get("evidence") or [])
    cited = len(conclusion_payload.get("evidence_ids") or [])
    approvals = bundle.get("approvals") or []
    approved = sum(1 for a in approvals if a.get("status") == "approved")
    rejected = sum(1 for a in approvals if a.get("status") == "rejected")
    auto = sum(1 for a in approvals
               if a.get("decided_by") == "auto_approval_mode")
    events = bundle["events"]
    tool_calls = [e for e in events if e["type"] == "item_completed"
                  and (e["payload"] or {}).get("item_type") == "mcpToolCall"]
    tool_errors = sum(1 for e in tool_calls
                      if (e["payload"] or {}).get("status")
                      in ("failed", "error"))
    critic_events = [e for e in events
                     if e["type"] in ("critic.completed", "critic_rejected")]
    run_map = bundle.get("run_map") or {}

    scores = [
        ("run_success", 1.0 if run_status in ("completed",
                                              "waiting_approval") else 0.0,
         f"run_status={run_status}"),
        ("evidence_count", float(evidence_count), "证据账本条数"),
        ("cited_evidence_count", float(cited), "结论引用证据条数"),
        ("hallucination_rate_approx",
         float(metrics.get("hallucination_rate_approx") or 0),
         "无引用断言占比（近似口径）"),
        ("credits", credits, "delegate credits（成本账本）"),
        ("tool_call_count", float(len(tool_calls)), "MCP 工具调用数"),
        ("tool_error_rate",
         round(tool_errors / len(tool_calls), 4) if tool_calls else 0.0,
         f"{tool_errors}/{len(tool_calls)} 工具失败"),
        ("structured_validation_failure_rate",
         float(metrics.get("structured_validation_failure_rate") or 0),
         "Critic/护栏结构化校验失败率"),
        ("budget_tripped", 1.0 if ledger.get("budget_tripped") else 0.0,
         str(ledger.get("budget_trip_kind") or "")),
        ("event_count", float(len(events)), "事件真源条数"),
    ]
    if quality:
        scores.append(("result_quality_score",
                       1.0 if quality == "verified"
                       else 0.5 if quality == "partial" else 0.0,
                       f"quality={quality}"))
    if total_ms is not None:
        scores.append(("latency_total_ms", float(total_ms),
                       "首末事件时间差"))
    if run_map.get("first_content_s") is not None:
        scores.append(("first_content_ms",
                       float(run_map["first_content_s"]) * 1000,
                       "首内容延迟"))
    if run_map.get("max_silence_s") is not None:
        scores.append(("max_silence_ms",
                       float(run_map["max_silence_s"]) * 1000,
                       "最大静默间隔"))
    if evidence_count:
        scores.append(("credits_per_evidence",
                       round(credits / evidence_count, 4),
                       "credits/证据条"))
    if approved + rejected:
        scores.append(("human_approval",
                       round(approved / (approved + rejected), 4),
                       f"批准 {approved} / 驳回 {rejected}"))
    if auto:
        scores.append(("auto_approval_count", float(auto),
                       "免审批档自动批准数（审计留痕）"))
    if critic_events:
        passed = any(e["type"] == "critic.completed"
                     for e in critic_events) and not any(
                         e["type"] == "critic_rejected"
                         and (e["payload"] or {}).get("action") == "downgrade"
                         for e in critic_events)
        scores.append(("critic_pass", 1.0 if passed else 0.0,
                       "Critic 终检裁决"))
    return scores


# ---------------------------------------------------------------- 消费
def consume_run(run_id: str, force: bool = False) -> dict:
    """消费单个 codex run：本地 trace+scores 双写 + 五指标落状态。

    返回 {run_id, observed, reason?, trace_events, scores, metrics,
    langfuse_status}。失败抛错由调用方计数（consume_pending 隔离）。
    """
    from .. import observability
    from ..services.metrics import compute_metrics_from_events
    ensure_e1_schema()
    bundle = _load_run_bundle(run_id)
    if bundle is None:
        return {"run_id": run_id, "observed": False,
                "reason": "run_not_found"}
    if not _is_codex_bundle(bundle):
        return {"run_id": run_id, "observed": False,
                "reason": "not_codex_run"}
    run = bundle["run"]
    run_status = run.get("run_status") or run.get("status") or ""
    if run_status not in TERMINAL_STATUSES and not force:
        return {"run_id": run_id, "observed": False,
                "reason": "not_terminal", "run_status": run_status}
    events = bundle["events"]
    last_seq = events[-1]["seq"] if events else 0
    state = bundle.get("state") or {}
    if not force and state.get("run_id") \
            and int(state.get("source_last_seq") or 0) >= last_seq \
            and state.get("run_status") == run_status \
            and not state.get("error"):
        return {"run_id": run_id, "observed": True,
                "reason": "already_observed",
                "trace_events": int(state.get("trace_event_count") or 0),
                "scores": int(state.get("score_count") or 0),
                "langfuse_status": state.get("langfuse_status")}

    backfill_evidence_data_time(limit=500, run_id=run_id)
    trace_id = observability.lf_trace_id(run_id)
    langfuse_on = observability.langfuse_enabled()
    rows, claims, conclusion_payload, total_ms = _build_trace(
        bundle, trace_id, langfuse_on)
    metrics_status = "completed" if run_status in (
        "completed", "waiting_approval") else "failed"
    metrics = compute_metrics_from_events(
        [{"event_type": r["event_type"], "payload": r["payload"],
          "duration_ms": r["duration_ms"], "cost_usd": 0.0,
          "cost_note": "credits_only", "tokens_in": r["tokens_in"],
          "tokens_out": r["tokens_out"]} for r in rows],
        claims=claims, run_status=metrics_status)
    ledger = bundle.get("ledger") or {}
    metrics["credits_per_run"] = float(ledger.get("credits") or 0)
    metrics["cost_note"] = ("Codex 成本以 credits 计（成本账本）；"
                            "cost_usd 无真实口径记 0 并标注 credits_only")
    metrics["latency_total_ms"] = total_ms
    scores = _build_scores(bundle, metrics, total_ms, conclusion_payload)
    quality = run.get("result_quality") \
        or conclusion_payload.get("quality") or ""

    prev_lf_status = state.get("langfuse_status") or ""
    if prev_lf_status == "reported":
        lf_status = "reported"
    elif not langfuse_on:
        lf_status = "not_configured_local_only"
    elif run_status not in FINAL_STATUSES:
        lf_status = "pending_terminal"
    else:
        lf_status = "pending_report"

    c = db.conn()
    try:
        c.execute("DELETE FROM trace_events WHERE run_id=? AND node=?",
                  (run_id, ADAPTER_NODE))
        c.execute("DELETE FROM trace_events WHERE run_id=?"
                  " AND event_type='langfuse_backfilled'", (run_id,))
        c.execute("DELETE FROM trace_scores WHERE run_id=? AND source=?",
                  (run_id, SCORE_SOURCE))
        for r in rows:
            c.execute(
                "INSERT INTO trace_events(run_id,seq,event_type,agent,"
                "payload_json,created_at,executor,model,duration_ms,"
                "tokens_in,tokens_out,cost_usd,cost_note,node,trace_id,"
                "parent_id,observation_type)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (run_id, r["seq"], r["event_type"], r["agent"],
                 json.dumps(r["payload"], ensure_ascii=False, default=str),
                 r["created_at"], "codex", "qoder-cli-delegate",
                 r["duration_ms"], r["tokens_in"], r["tokens_out"],
                 0.0, "credits_only", ADAPTER_NODE, trace_id,
                 r["parent_id"], r["observation_type"]))
        for name, value, comment in scores:
            c.execute(
                "INSERT INTO trace_scores(trace_id,run_id,name,value,"
                "comment,created_at,source) VALUES(?,?,?,?,?,?,?)",
                (trace_id, run_id, name, float(value), comment,
                 _now(), SCORE_SOURCE))
        c.execute(
            "INSERT INTO codex_observation_state(run_id,trace_id,engine,"
            "run_status,result_quality,source_last_seq,source_event_count,"
            "trace_event_count,score_count,metrics_json,langfuse_status,"
            "langfuse_trace_url,error,observed_at,updated_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
            " ON CONFLICT(run_id) DO UPDATE SET"
            " trace_id=excluded.trace_id, engine=excluded.engine,"
            " run_status=excluded.run_status,"
            " result_quality=excluded.result_quality,"
            " source_last_seq=excluded.source_last_seq,"
            " source_event_count=excluded.source_event_count,"
            " trace_event_count=excluded.trace_event_count,"
            " score_count=excluded.score_count,"
            " metrics_json=excluded.metrics_json,"
            " langfuse_status=excluded.langfuse_status,"
            " error=NULL, observed_at=excluded.observed_at,"
            " updated_at=excluded.updated_at",
            (run_id, trace_id, "codex", run_status, quality, last_seq,
             len(events), len(rows), len(scores),
             json.dumps(metrics, ensure_ascii=False, default=str),
             lf_status, observability.trace_url(trace_id)
             if langfuse_on else None, None, _now(), _now()))
        c.commit()
    except Exception:
        try:
            c.rollback()
        except Exception:
            pass
        raise
    finally:
        c.close()

    # Langfuse 上报（本地双写之后；失败只标注，不影响本地观测）
    if lf_status == "pending_report":
        try:
            result = observability.backfill_run(run_id)
            lf_status = "reported" if result.get("backfilled") \
                else f"report_skipped:{result.get('reason')}"
        except Exception as exc:  # 上报失败计数留痕，本地为权威
            lf_status = f"report_failed:{type(exc).__name__}"
        c = db.conn()
        try:
            c.execute("UPDATE codex_observation_state"
                      " SET langfuse_status=?, langfuse_trace_url=?,"
                      " updated_at=? WHERE run_id=?",
                      (lf_status, observability.trace_url(trace_id),
                       _now(), run_id))
            c.commit()
        finally:
            c.close()

    # E4 失败归因同链路触发（失败隔离计数，不影响观测结果）
    try:
        from ..observability_attribution import attribute_run_safe
        attribute_run_safe(run_id)
    except Exception:
        pass

    return {"run_id": run_id, "observed": True,
            "trace_id": trace_id, "trace_events": len(rows),
            "scores": len(scores), "metrics": metrics,
            "langfuse_status": lf_status,
            "run_status": run_status, "result_quality": quality}


def _record_error(run_id: str, exc: Exception) -> None:
    try:
        c = db.conn()
        try:
            c.execute(
                "INSERT INTO codex_observation_state(run_id,engine,error,"
                "observed_at,updated_at) VALUES(?,?,?,?,?)"
                " ON CONFLICT(run_id) DO UPDATE SET"
                " error=excluded.error, updated_at=excluded.updated_at",
                (run_id, "codex", f"{type(exc).__name__}: {exc}"[:300],
                 _now(), _now()))
            c.commit()
        finally:
            c.close()
    except Exception:
        pass


def _terminal_codex_runs() -> list:
    """终态 codex run 清单（覆盖率分母口径）。

    codex 判定：codex_run_map.engine='codex'，或事件含
    agent_role='codex_kernel'（历史 run 无映射时不漏计）。
    """
    c = db.conn()
    try:
        rows = c.execute(
            "SELECT r.run_id, r.run_status, r.result_quality,"
            " r.last_event_seq, r.updated_at, m.engine AS map_engine,"
            " s.source_last_seq AS obs_seq, s.run_status AS obs_status,"
            " s.trace_event_count, s.score_count, s.error AS obs_error"
            " FROM runs r"
            " LEFT JOIN codex_run_map m ON m.run_id = r.run_id"
            " LEFT JOIN codex_observation_state s ON s.run_id = r.run_id"
            " WHERE r.run_status IN (?,?,?,?,?)"
            " AND (m.engine = 'codex' OR EXISTS ("
            "   SELECT 1 FROM agent_run_events e WHERE e.run_id = r.run_id"
            "   AND e.agent_role = 'codex_kernel'))"
            " ORDER BY r.updated_at DESC",
            TERMINAL_STATUSES).fetchall()
        return [_row_dict(r) for r in rows]
    finally:
        c.close()


def _is_observed(row: dict) -> bool:
    return bool(row.get("trace_event_count")) \
        and bool(row.get("score_count")) \
        and int(row.get("obs_seq") or 0) >= int(
            row.get("last_event_seq") or 0) \
        and row.get("obs_status") == row.get("run_status") \
        and not row.get("obs_error")


def coverage() -> dict:
    ensure_e1_schema()
    rows = _terminal_codex_runs()
    observed = sum(1 for r in rows if _is_observed(r))
    total = len(rows)
    return {
        "total_terminal_codex_runs": total,
        "observed_runs": observed,
        "unobserved_runs": total - observed,
        "coverage_rate": round(observed / total, 4) if total else None,
        "coverage_label": (f"{observed}/{total}" if total
                           else "暂无终态 codex run"),
        "note": "分母=终态（含 waiting_approval）codex run；"
                "分子=trace+scores 本地双写齐备且事件 seq 已追平",
    }


def consume_pending(limit: int = 50) -> dict:
    """追赶消费未观测/已前进的终态 codex run（单 run 失败隔离）。"""
    ensure_e1_schema()
    with _consume_lock:
        filled = 0
        try:
            filled = backfill_evidence_data_time()
        except Exception:
            pass
        rows = _terminal_codex_runs()
        pending = [r for r in rows if not _is_observed(r)][:int(limit)]
        result = {"scanned": len(rows), "pending": len(pending),
                  "consumed": 0, "failed": 0, "errors": [],
                  "evidence_data_time_filled": filled}
        for row in pending:
            try:
                out = consume_run(row["run_id"])
                if out.get("observed"):
                    result["consumed"] += 1
                else:
                    result["failed"] += 1
                    result["errors"].append(
                        {"run_id": row["run_id"],
                         "reason": out.get("reason")})
            except Exception as exc:  # 观测失败不影响任务与后续消费
                result["failed"] += 1
                result["errors"].append(
                    {"run_id": row["run_id"],
                     "error": f"{type(exc).__name__}: {exc}"[:200]})
                _record_error(row["run_id"], exc)
        result["coverage"] = coverage()
        return result


# ---------------------------------------------------------------- 面板
def _credit_cny_rate():
    raw = os.environ.get("CP_CREDIT_CNY_RATE", "").strip()
    try:
        return float(raw) if raw else None
    except ValueError:
        return None


def panel_data(limit: int = 20) -> dict:
    """管理后台观测面板数据（真实落库聚合，零编造）。"""
    from .. import observability
    from ..services.metrics import aggregate_metrics
    ensure_e1_schema()
    cov = coverage()
    c = db.conn()
    try:
        states = [_row_dict(r) for r in c.execute(
            "SELECT * FROM codex_observation_state"
            " WHERE trace_event_count > 0"
            " ORDER BY observed_at DESC LIMIT 500").fetchall()]
        cost_rows = [_row_dict(r) for r in c.execute(
            "SELECT * FROM v_run_cost WHERE engine='codex'"
            " ORDER BY updated_at DESC LIMIT 500").fetchall()]
        recent = [_row_dict(r) for r in c.execute(
            "SELECT s.run_id, s.run_status, s.result_quality,"
            " s.trace_event_count, s.score_count, s.langfuse_status,"
            " s.langfuse_trace_url, s.observed_at, s.error,"
            " v.credits, v.evidence_count, v.credits_source"
            " FROM codex_observation_state s"
            " LEFT JOIN v_run_cost v ON v.run_id = s.run_id"
            " ORDER BY s.observed_at DESC LIMIT ?",
            (int(limit),)).fetchall()]
        ev_total = c.execute(
            "SELECT COUNT(*) FROM agent_evidence").fetchone()[0]
        ev_with_dt = c.execute(
            "SELECT COUNT(*) FROM agent_evidence"
            " WHERE data_time IS NOT NULL").fetchone()[0]
        try:
            stale_hours = float(os.environ.get(
                "CP_EVIDENCE_STALE_HOURS", "24") or 24)
        except ValueError:
            stale_hours = 24.0
        cutoff = (datetime.now(timezone.utc)
                  - timedelta(hours=stale_hours)).isoformat()
        # data_time 为 ISO 文本，字符串比较即时间比较（全量计数）
        stale = c.execute(
            "SELECT COUNT(*) FROM agent_evidence"
            " WHERE data_time IS NOT NULL AND data_time < ?",
            (cutoff,)).fetchone()[0]
    finally:
        c.close()

    metrics_list = [_loads(s.get("metrics_json"), {}) or {}
                    for s in states]
    metrics_list = [m for m in metrics_list if m.get("success_rate")
                    is not None]
    agg = aggregate_metrics(metrics_list) if metrics_list else {"runs": 0}
    if metrics_list:
        agg["credits_per_run_avg"] = round(
            sum(float(m.get("credits_per_run") or 0)
                for m in metrics_list) / len(metrics_list), 4)

    verified = [r for r in cost_rows
                if r.get("result_quality") == "verified"]
    total_credits = round(sum(float(r.get("credits") or 0)
                              for r in cost_rows), 4)
    verified_credits = round(sum(float(r.get("credits") or 0)
                                 for r in verified), 4)
    rate = _credit_cny_rate()

    lf = observability.status()
    lf_labels = {
        "not_configured_local_only": "未连通（本地观测）",
        "pending_terminal": "待终态上报",
        "pending_report": "待上报",
        "reported": "已上报 Langfuse",
    }
    for r in recent:
        status = r.get("langfuse_status") or ""
        r["langfuse_label"] = lf_labels.get(
            status, "上报异常（本地已落盘）" if status else "—")
        r["run_id_short"] = str(r["run_id"])[:12]
        r["credits"] = float(r.get("credits") or 0)
        r["cost_cny_estimate"] = round(r["credits"] * rate, 4) \
            if rate else None

    return {
        "coverage": cov,
        "five_metrics": agg,
        "cost": {
            "codex_runs": len(cost_rows),
            "total_credits": total_credits,
            "verified_runs": len(verified),
            "credits_per_verified": round(
                verified_credits / len(verified), 4) if verified else None,
            "credit_cny_rate": rate,
            "cost_cny_estimate": round(total_credits * rate, 4)
            if rate else None,
            "cny_note": ("按 CP_CREDIT_CNY_RATE 估算" if rate
                         else "未配置 CP_CREDIT_CNY_RATE，不估算人民币"),
            "token_note": "token 为路由层数值，不计真实成本",
        },
        "evidence_freshness": {
            "total": int(ev_total),
            "with_data_time": int(ev_with_dt),
            "data_time_coverage": round(ev_with_dt / ev_total, 4)
            if ev_total else None,
            "stale_hours": stale_hours,
            "stale_count": int(stale),
            "stale_rate": round(stale / ev_with_dt, 4)
            if ev_with_dt else None,
        },
        "langfuse": lf,
        "poller": poller_status(),
        "recent_runs": recent,
    }


# ---------------------------------------------------------------- 轮询
def poller_status() -> dict:
    return {**_poller_status,
            "enabled": os.environ.get("CP_OBS_POLLER", "1") != "0",
            "interval_s": _poll_interval()}


def _poll_interval() -> float:
    try:
        return max(2.0, float(os.environ.get("CP_OBS_POLL_SECONDS", "15")))
    except ValueError:
        return 15.0


_poller_identity = None


def _poller_loop() -> None:
    from ..config import db_identity
    while not _poller_stop.is_set():
        # DB 身份变化（测试换库/重配）即自停，避免跨库串扰写入
        if _poller_identity is not None \
                and db_identity() != _poller_identity:
            _poller_status["running"] = False
            return
        try:
            result = consume_pending(limit=50)
            _poller_status["last_result"] = {
                "consumed": result["consumed"],
                "failed": result["failed"],
                "coverage": result["coverage"]["coverage_label"]}
        except Exception as exc:  # 轮询失败只计数，下一周期重试
            _poller_status["errors"] += 1
            _poller_status["last_result"] = {
                "error": f"{type(exc).__name__}: {exc}"[:200]}
        _poller_status["cycles"] += 1
        _poller_status["last_cycle_at"] = _now()
        _poller_stop.wait(_poll_interval())


def start_observer() -> dict:
    """启动后台观测轮询（幂等；CP_OBS_POLLER=0 时不启动）。"""
    global _poller_thread
    if os.environ.get("CP_OBS_POLLER", "1") == "0":
        _poller_status["running"] = False
        return poller_status()
    if _poller_thread is not None and _poller_thread.is_alive():
        return poller_status()
    from ..config import db_identity
    global _poller_identity
    _poller_identity = db_identity()
    _poller_stop.clear()
    _poller_thread = threading.Thread(
        target=_poller_loop, name="codex-observability-poller",
        daemon=True)
    _poller_thread.start()
    _poller_status["running"] = True
    return poller_status()


def stop_observer() -> None:
    _poller_stop.set()
    _poller_status["running"] = False
