"""credits 预算精细化与评估面板数据（Agent-first P2，方案 §10.2/§13.2）。

纯数据函数（不新建路由，路由由底座线/集成时挂载）：

- run_budget_view(run_id)：预留/已结算/剩余，按 provider 与子运行拆分；
  Qoder token 不可得时明确标注（不把 0 当免费，方案 §10.2）。
- budget_alerts(owner_id)：接近上限/超限运行清单。
- eval_panel_data()：golden 集通过率趋势、漂移指标、双执行器对比摘要、
  任务成功率按场景（带样本量 n 与 Wilson 95% 置信区间）；数据来自
  eval 既有存储（eval_runs + baseline.json），缺失时诚实空态。
"""
from __future__ import annotations

import json
from pathlib import Path

from . import db

BACKEND_DIR = Path(__file__).resolve().parent.parent
BASELINE_COMPARE_PATH = (BACKEND_DIR / "evidence" / "agent-first"
                         / "baseline-compare.json")
NEAR_LIMIT_RATIO = 0.8
_TERMINAL = {"completed", "cancelled", "failed"}


def _store():
    from . import agent_run_store
    return agent_run_store


def _loads(v, default=None):
    try:
        return json.loads(v) if v else default
    except Exception:
        return default


def _provider_split(run_ids: list) -> dict:
    """按 provider 聚合 llm_usage 台账（trace_events）。"""
    if not run_ids:
        return {}
    placeholders = ",".join("?" * len(run_ids))
    c = db.conn()
    try:
        rows = c.execute(
            "SELECT run_id, agent, model, tokens_in, tokens_out, cost_usd,"
            f" payload_json FROM trace_events WHERE event_type='llm_usage'"
            f" AND run_id IN ({placeholders})", run_ids).fetchall()
    except Exception:
        return {}
    finally:
        c.close()
    split: dict = {}
    for r in rows:
        payload = _loads(r[6], {}) or {}
        usage = payload.get("usage") or {}
        provider = (payload.get("provider") or usage.get("provider")
                    or "unknown")
        bucket = split.setdefault(provider, {
            "provider": provider, "calls": 0, "credits": 0.0,
            "cost_cny": 0.0, "cost_usd": 0.0,
            "tokens_in": 0, "tokens_out": 0, "tokens_available": True,
            "models": {}})
        bucket["calls"] += 1
        bucket["credits"] = round(
            bucket["credits"] + float(usage.get("qoder_credits") or 0.0), 6)
        bucket["cost_cny"] = round(
            bucket["cost_cny"] + float(payload.get("cost_cny") or 0.0), 6)
        bucket["cost_usd"] = round(
            bucket["cost_usd"] + float(r[5] or 0.0), 6)
        bucket["tokens_in"] += int(r[3] or 0)
        bucket["tokens_out"] += int(r[4] or 0)
        model = r[2] or usage.get("model") or ""
        bucket["models"][model] = bucket["models"].get(model, 0) + 1
        if provider == "qoder" or usage.get("qoder_credits"):
            # Qoder 按 credits 计费、token 不回传：标注不可得，不编造 token
            bucket["tokens_available"] = False
    for bucket in split.values():
        if not bucket["tokens_available"]:
            bucket["tokens_in"] = None
            bucket["tokens_out"] = None
            bucket["tokens_note"] = "Qoder token 不可得（credits 计费）"
    return split


def _child_budget_rows(run_id: str) -> list:
    from .agent_delegation import list_children
    store = _store()
    rows = []
    for child in list_children(run_id):
        delegation = (child.get("config_snapshot") or {}).get("delegation") or {}
        try:
            budget = store.get_budget(child["run_id"])
        except Exception:
            budget = {}
        used = budget.get("used") or child.get("budget_used") or {}
        rows.append({
            "child_run_id": child["run_id"],
            "role": delegation.get("role") or "",
            "step_id": delegation.get("step_id") or "",
            "run_status": child.get("run_status"),
            "budget_slice": delegation.get("budget_slice") or {},
            "credits_reserved": used.get("credits_reserved", 0.0),
            "credits_used": used.get("credits_used", 0.0),
            "steps_used": used.get("steps_used", 0),
            "tool_calls_used": used.get("tool_calls_used", 0),
        })
    return rows


def run_budget_view(run_id: str) -> dict:
    """单运行预算视图：预留/已结算/剩余 + provider 与子运行拆分。"""
    store = _store()
    run = store.get_run(run_id)
    if run is None:
        return {"run_id": run_id, "available": False,
                "error": "run_not_found", "detail": f"运行不存在: {run_id}"}
    budget = store.get_budget(run_id)
    used = budget.get("used") or {}
    children = _child_budget_rows(run_id)
    run_ids = [run_id] + [c["child_run_id"] for c in children]
    by_provider = _provider_split(run_ids)
    tokens_available = all(b.get("tokens_available", True)
                           for b in by_provider.values()) if by_provider else None
    max_credits = float((budget.get("budget") or {}).get("max_credits") or 0)
    consumed = float(used.get("credits_used") or 0) + float(
        used.get("credits_reserved") or 0)
    return {
        "run_id": run_id, "available": True,
        "run_status": run.get("run_status"),
        "budget": budget.get("budget") or {},
        "reserved": {
            "credits": used.get("credits_reserved", 0.0),
            "steps": used.get("steps_reserved", 0),
            "tool_calls": used.get("tool_calls_reserved", 0)},
        "settled": {
            "credits": used.get("credits_used", 0.0),
            "steps": used.get("steps_used", 0),
            "tool_calls": used.get("tool_calls_used", 0)},
        "remaining": budget.get("remaining") or {},
        "exhausted": bool(budget.get("exhausted")),
        "credits_ratio": (round(consumed / max_credits, 4)
                          if max_credits else None),
        "by_provider": by_provider,
        "by_child_run": children,
        "children_total": {
            "credits_used": round(sum(
                float(c["credits_used"] or 0) for c in children), 6),
            "credits_reserved": round(sum(
                float(c["credits_reserved"] or 0) for c in children), 6),
            "count": len(children)},
        "tokens_available": tokens_available,
        "tokens_note": (None if tokens_available else
                        "含 Qoder 调用：token 不可得，以 credits 计量"),
    }


def budget_alerts(owner_id: str, threshold: float = NEAR_LIMIT_RATIO,
                  limit: int = 50) -> list:
    """接近上限（≥threshold）/超限的运行清单（终态运行不告警）。"""
    store = _store()
    alerts = []
    for run in store.list_runs(owner_id, limit=200):
        if run.get("run_status") in _TERMINAL:
            continue
        try:
            budget = store.get_budget(run["run_id"])
        except Exception:
            continue
        max_credits = float((budget.get("budget") or {}).get("max_credits") or 0)
        if not max_credits:
            continue
        used = budget.get("used") or {}
        consumed = float(used.get("credits_used") or 0) + float(
            used.get("credits_reserved") or 0)
        ratio = consumed / max_credits
        if ratio < threshold and not budget.get("exhausted"):
            continue
        alerts.append({
            "run_id": run["run_id"], "task_id": run.get("task_id"),
            "run_status": run.get("run_status"),
            "level": "exceeded" if ratio >= 1.0 or budget.get("exhausted")
                     else "near_limit",
            "credits_ratio": round(ratio, 4),
            "credits_used": used.get("credits_used", 0.0),
            "credits_reserved": used.get("credits_reserved", 0.0),
            "max_credits": max_credits,
            "remaining": budget.get("remaining") or {},
            "goal": (run.get("goal") or "")[:80],
        })
    alerts.sort(key=lambda a: -a["credits_ratio"])
    return alerts[:limit]


def _eval_run_rows(limit: int = 20) -> list:
    try:
        from . import observability
        observability.ensure_observability_schema()
        c = db.conn()
        try:
            rows = c.execute(
                "SELECT id, created_at, suites_json, metrics_json,"
                " report_json FROM eval_runs ORDER BY created_at DESC"
                " LIMIT ?", (int(limit),)).fetchall()
        finally:
            c.close()
    except Exception:
        return []
    out = []
    for r in rows:
        out.append({"run_id": r[0], "created_at": r[1],
                    "suites": _loads(r[2], []),
                    "metrics": _loads(r[3], {}) or {},
                    "report": _loads(r[4], {}) or {}})
    return out


def _wilson(successes: int, n: int):
    try:
        from .eval.runner import wilson_interval
        return wilson_interval(successes, n)
    except Exception:
        return [None, None]


def _success_by_scenario(report: dict) -> dict:
    out = {}
    for suite, metrics in (report.get("suite_metrics") or {}).items():
        n = int(metrics.get("cases") or 0)
        hit_rate = metrics.get("hit_rate")
        successes = int(round(hit_rate * n)) if (hit_rate is not None and n) else 0
        out[suite] = {
            "n": n, "successes": successes, "hit_rate": hit_rate,
            "hit_rate_ci95": _wilson(successes, n),
            "violation_rate": metrics.get("violation_rate"),
            "citation_coverage": metrics.get("citation_coverage"),
        }
    return out


def _drift(latest_metrics: dict, previous_metrics: dict,
           baseline: dict) -> dict:
    keys = ("hit_rate", "spearman", "citation_coverage", "gold_agreement",
            "violation_rate", "calibration_error",
            "hallucination_rate_approx")
    base_metrics = (baseline or {}).get("metrics") or {}
    drift = {}
    for key in keys:
        current = latest_metrics.get(key)
        if current is None:
            continue
        entry = {"current": current}
        if previous_metrics.get(key) is not None:
            entry["delta_vs_previous"] = round(
                current - previous_metrics[key], 4)
        if base_metrics.get(key) is not None:
            entry["baseline"] = base_metrics[key]
            entry["delta_vs_baseline"] = round(current - base_metrics[key], 4)
        drift[key] = entry
    return drift


def _dual_executor_summary(latest_report: dict) -> dict:
    comparison = (latest_report or {}).get("executor_comparison")
    if comparison:
        return {"available": True, "source": "latest_eval_report",
                **comparison}
    if BASELINE_COMPARE_PATH.exists():
        try:
            data = json.loads(BASELINE_COMPARE_PATH.read_text(encoding="utf-8"))
            return {"available": True, "source": "baseline-compare.json",
                    "generated_at": data.get("generated_at"),
                    "arms": data.get("arms") or {},
                    "dual_executor": data.get("dual_executor") or {}}
        except Exception as exc:
            return {"available": False,
                    "note": f"基线对照文件读取失败: {exc}"}
    return {"available": False,
            "note": "尚无双执行器同集对比结果（运行 "
                    "backend/scripts/agent_baseline_compare.py 生成）"}


def eval_panel_data() -> dict:
    """评估面板数据：趋势/漂移/双执行器摘要/分场景成功率（诚实空态）。"""
    rows = _eval_run_rows(limit=20)
    if not rows:
        return {"available": False, "trend": [], "drift": {},
                "success_by_scenario": {},
                "dual_executor": _dual_executor_summary({}),
                "note": "尚无评估运行记录（eval_runs 为空），先运行评估生成数据"}
    trend = []
    for row in reversed(rows):
        suite_metrics = (row["report"].get("suite_metrics") or {})
        n = sum(int(m.get("cases") or 0) for m in suite_metrics.values())
        hit_rate = row["metrics"].get("hit_rate")
        successes = int(round(hit_rate * n)) if (hit_rate is not None and n) else 0
        trend.append({
            "run_id": row["run_id"], "created_at": row["created_at"],
            "executor": row["report"].get("executor") or "rule",
            "n": n, "hit_rate": hit_rate,
            "hit_rate_ci95": _wilson(successes, n),
            "violation_rate": row["metrics"].get("violation_rate"),
            "gold_agreement": row["metrics"].get("gold_agreement"),
        })
    latest = rows[0]
    previous = rows[1] if len(rows) > 1 else {"metrics": {}}
    try:
        from .eval.runner import load_baseline
        baseline = load_baseline()
    except Exception:
        baseline = None
    return {
        "available": True,
        "latest_run_id": latest["run_id"],
        "latest_created_at": latest["created_at"],
        "latest_executor": latest["report"].get("executor") or "rule",
        "trend": trend,
        "drift": _drift(latest["metrics"], previous["metrics"], baseline),
        "success_by_scenario": _success_by_scenario(latest["report"]),
        "dual_executor": _dual_executor_summary(latest["report"]),
        "significance": latest["report"].get("significance") or {
            "note": "最近一次评估未带显著性标注（旧版报告）"},
    }
