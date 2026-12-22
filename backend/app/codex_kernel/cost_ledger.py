"""成本账本（P1 方案 §1.7/§1.9，P1c）：credits/token 逐 run 入 PG。

- codex_cost_ledger：逐 run 一行（delegate total_credits + tokenUsage
  分项 + 证据条数 + 预算配置快照 + 超限记录），同 run 重复入账以
  最新为准（Critic 重做轮次累计 credits）。
- codex_budget_config：预算上限配置（key/value），解析优先级
  env > PG 配置 > 默认。env 名：CP_CODEX_BUDGET_CREDITS /
  CP_CODEX_BUDGET_TOKENS；PG key：budget_credits / budget_tokens。
- 对照查询：run_cost / compare_runs 与 Harness 轮同题对照（Harness
  credits 取 agent_run_store 预算结算 credits_actual，同口径逐项归因
  在证据层完成，本模块只提供可查数据）。
"""
from __future__ import annotations

import os
from datetime import datetime, timezone

_SCHEMA_READY = False

DEFAULT_BUDGET_CREDITS = 60.0
DEFAULT_BUDGET_TOKENS = 2_000_000


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def ensure_schema() -> None:
    global _SCHEMA_READY
    from .. import db
    if _SCHEMA_READY:
        c = db.conn()
        try:
            c.execute("SELECT 1 FROM codex_cost_ledger LIMIT 0")
            c.execute("SELECT 1 FROM codex_budget_config LIMIT 0")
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
        c.executescript("""
        CREATE TABLE IF NOT EXISTS codex_cost_ledger(
            run_id TEXT PRIMARY KEY, task_id TEXT, owner_id TEXT,
            engine TEXT DEFAULT 'codex',
            credits REAL DEFAULT 0, delegate_calls INTEGER DEFAULT 0,
            tokens_input INTEGER DEFAULT 0, tokens_output INTEGER DEFAULT 0,
            tokens_reasoning INTEGER DEFAULT 0, tokens_total INTEGER DEFAULT 0,
            token_events INTEGER DEFAULT 0,
            evidence_count INTEGER DEFAULT 0,
            budget_credits REAL, budget_tokens INTEGER,
            budget_tripped INTEGER DEFAULT 0, budget_trip_kind TEXT,
            result_quality TEXT, terminal_state TEXT,
            created_at TEXT, updated_at TEXT);
        CREATE TABLE IF NOT EXISTS codex_budget_config(
            key TEXT PRIMARY KEY, value TEXT, updated_at TEXT);
        CREATE INDEX IF NOT EXISTS idx_codex_cost_owner
            ON codex_cost_ledger(owner_id, updated_at);
        """)
        c.commit()
        _SCHEMA_READY = True
    finally:
        c.close()


# ------------------------------------------------------------ 预算配置
def _env_float(name: str):
    raw = os.environ.get(name, "").strip()
    if not raw:
        return None
    try:
        return float(raw)
    except ValueError:
        return None


def _config_value(key: str):
    ensure_schema()
    from .. import db
    c = db.conn()
    try:
        r = c.execute("SELECT value FROM codex_budget_config WHERE key=?",
                      (key,)).fetchone()
        return r[0] if r else None
    finally:
        c.close()


def set_budget_config(key: str, value) -> None:
    ensure_schema()
    from .. import db
    c = db.conn()
    try:
        c.execute(
            "INSERT INTO codex_budget_config(key, value, updated_at)"
            " VALUES(?,?,?) ON CONFLICT(key) DO UPDATE SET"
            " value=excluded.value, updated_at=excluded.updated_at",
            (key, str(value), _now()))
        c.commit()
    finally:
        c.close()


def budget_limits() -> dict:
    """当前预算上限：{credits, tokens, source}。env > PG > 默认。"""
    credits = _env_float("CP_CODEX_BUDGET_CREDITS")
    src_c = "env"
    if credits is None:
        raw = _config_value("budget_credits")
        if raw is not None:
            try:
                credits = float(raw)
                src_c = "pg_config"
            except (TypeError, ValueError):
                credits = None
    if credits is None:
        credits = DEFAULT_BUDGET_CREDITS
        src_c = "default"
    tokens = _env_float("CP_CODEX_BUDGET_TOKENS")
    src_t = "env"
    if tokens is None:
        raw = _config_value("budget_tokens")
        if raw is not None:
            try:
                tokens = float(raw)
                src_t = "pg_config"
            except (TypeError, ValueError):
                tokens = None
    if tokens is None:
        tokens = float(DEFAULT_BUDGET_TOKENS)
        src_t = "default"
    return {"credits": float(credits), "tokens": int(tokens),
            "credits_source": src_c, "tokens_source": src_t}


# ------------------------------------------------------------ token 分项
def token_totals(token_usage_events: list[dict]) -> dict:
    """tokenUsage 事件序列 → 分项累计（取末次累计口径 + 事件数）。

    Codex thread/tokenUsage/updated 的 tokenUsage 含 total/last 两档
    （0.179 schema）；累计口径取 total，缺失时按 last 逐项求和兜底。
    Qoder 路线下 token 为路由层数值（不计真实成本，账本标注口径）。
    """
    totals = {"input": 0, "output": 0, "reasoning": 0, "total": 0}
    last_sum = {"input": 0, "output": 0, "reasoning": 0, "total": 0}
    seen_total = False
    for usage in token_usage_events or []:
        if not isinstance(usage, dict):
            continue
        total = usage.get("total") or usage.get("totalTokenUsage") or {}
        last = usage.get("last") or usage.get("lastTokenUsage") or {}
        if isinstance(total, dict) and total:
            seen_total = True
            totals["input"] = int(total.get("inputTokens")
                                  or total.get("input_tokens") or 0)
            totals["output"] = int(total.get("outputTokens")
                                   or total.get("output_tokens") or 0)
            details = total.get("outputTokensDetails") or {}
            totals["reasoning"] = int(
                total.get("reasoningTokens")
                or (details.get("reasoningTokens")
                    if isinstance(details, dict) else 0) or 0)
            totals["total"] = int(total.get("totalTokens")
                                  or total.get("total_tokens") or 0)
        if isinstance(last, dict) and last:
            last_sum["input"] += int(last.get("inputTokens") or 0)
            last_sum["output"] += int(last.get("outputTokens") or 0)
            details = last.get("outputTokensDetails") or {}
            last_sum["reasoning"] += int(
                last.get("reasoningTokens")
                or (details.get("reasoningTokens")
                    if isinstance(details, dict) else 0) or 0)
            last_sum["total"] += int(last.get("totalTokens") or 0)
    picked = totals if seen_total else last_sum
    if not picked["total"]:
        picked["total"] = picked["input"] + picked["output"]
    picked["events"] = len(token_usage_events or [])
    return picked


# ------------------------------------------------------------ 入账/查询
def record_run_cost(run_id: str, *, task_id: str = "", owner_id: str = "",
                    credits: float = 0.0, delegate_calls: int = 0,
                    token_usage_events: list[dict] | None = None,
                    evidence_count: int = 0, budget_tripped: bool = False,
                    budget_trip_kind: str = "", result_quality: str = "",
                    terminal_state: str = "") -> dict:
    ensure_schema()
    limits = budget_limits()
    tok = token_totals(token_usage_events or [])
    from .. import db
    c = db.conn()
    try:
        c.execute(
            "INSERT INTO codex_cost_ledger(run_id, task_id, owner_id,"
            " credits, delegate_calls, tokens_input, tokens_output,"
            " tokens_reasoning, tokens_total, token_events,"
            " evidence_count, budget_credits, budget_tokens,"
            " budget_tripped, budget_trip_kind, result_quality,"
            " terminal_state, created_at, updated_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
            " ON CONFLICT(run_id) DO UPDATE SET"
            # credits/调用数单调不减：草稿拒绝重规划的第二程执行
            # （新 ctx）不得把第一程已入账 credits 覆盖为 0
            " credits=CASE WHEN excluded.credits >"
            " codex_cost_ledger.credits THEN excluded.credits"
            " ELSE codex_cost_ledger.credits END,"
            " delegate_calls=CASE WHEN excluded.delegate_calls >"
            " codex_cost_ledger.delegate_calls"
            " THEN excluded.delegate_calls"
            " ELSE codex_cost_ledger.delegate_calls END,"
            " tokens_input=excluded.tokens_input,"
            " tokens_output=excluded.tokens_output,"
            " tokens_reasoning=excluded.tokens_reasoning,"
            " tokens_total=excluded.tokens_total,"
            " token_events=excluded.token_events,"
            " evidence_count=excluded.evidence_count,"
            " budget_tripped=excluded.budget_tripped,"
            " budget_trip_kind=excluded.budget_trip_kind,"
            " result_quality=excluded.result_quality,"
            " terminal_state=excluded.terminal_state,"
            " updated_at=excluded.updated_at",
            (run_id, task_id, owner_id, float(credits or 0),
             int(delegate_calls or 0), tok["input"], tok["output"],
             tok["reasoning"], tok["total"], tok["events"],
             int(evidence_count or 0), limits["credits"],
             limits["tokens"], 1 if budget_tripped else 0,
             budget_trip_kind or "", result_quality or "",
             terminal_state or "", _now(), _now()))
        c.commit()
    finally:
        c.close()
    return run_cost(run_id) or {}


def run_cost(run_id: str) -> dict | None:
    ensure_schema()
    from .. import db
    c = db.conn()
    try:
        r = c.execute("SELECT * FROM codex_cost_ledger WHERE run_id=?",
                      (run_id,)).fetchone()
        return {k: r[k] for k in r.keys()} if r else None
    finally:
        c.close()


def compare_runs(pairs: list[dict]) -> list[dict]:
    """同题对照：[{task_id, codex_run_id, harness_run_id}] → 逐项行。

    codex 侧取成本账本（credits/token/证据）；Harness 侧取
    agent_run_store 预算结算（credits_actual）+ 证据条数。证据深度
    对齐口径由调用方归因（credits_per_evidence 辅助）。
    """
    from .. import agent_run_store as store
    rows = []
    for p in pairs or []:
        cx = run_cost(p.get("codex_run_id") or "") or {}
        h_run = store.get_run(p.get("harness_run_id") or "") or {}
        h_budget = {}
        try:
            h_budget = store.get_budget(p.get("harness_run_id") or "") or {}
        except Exception:
            h_budget = {}
        h_evidence = 0
        try:
            h_evidence = len(store.list_evidence(
                p.get("harness_run_id") or "", limit=500))
        except Exception:
            pass
        cx_credits = float(cx.get("credits") or 0)
        h_credits = float(h_budget.get("credits_actual")
                          or h_budget.get("credits") or 0)
        cx_ev = int(cx.get("evidence_count") or 0)
        rows.append({
            "task_id": p.get("task_id"),
            "codex_run_id": p.get("codex_run_id"),
            "harness_run_id": p.get("harness_run_id"),
            "codex_credits": cx_credits,
            "harness_credits": h_credits,
            "codex_evidence": cx_ev,
            "harness_evidence": h_evidence,
            "codex_credits_per_evidence": (
                round(cx_credits / cx_ev, 4) if cx_ev else None),
            "harness_credits_per_evidence": (
                round(h_credits / h_evidence, 4) if h_evidence else None),
            "codex_quality": cx.get("result_quality") or "",
            "harness_quality": h_run.get("result_quality") or "",
            "codex_tokens_total": int(cx.get("tokens_total") or 0),
            "budget_tripped": bool(cx.get("budget_tripped")),
        })
    return rows
