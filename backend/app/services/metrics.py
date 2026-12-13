"""运行指标五项（v0.3 observability-eval 规格）：

成功率 / 幻觉率近似（无引用断言占比）/ 延迟 P50·P95 / 单次成本 /
结构化输出校验失败率。从 trace_events 与分析结果（claims）计算，
纯函数内核 compute_metrics_from_events 可离线单测。
"""
import math

from .. import db


def percentile(values, q):
    """最近秩百分位（与 selection.price_band 同口径）。空集返回 None。"""
    vals = sorted(v for v in values if v is not None)
    if not vals:
        return None
    idx = min(len(vals) - 1, max(0, math.ceil(q * len(vals)) - 1))
    return vals[idx]


def _is_error_event(ev) -> bool:
    et = (ev.get("event_type") or "").lower()
    if "error" in et or et in ("run_failed", "node_failed"):
        return True
    payload = ev.get("payload") or {}
    return bool(payload.get("error")) and et in ("tool_call", "judgment", "decision")


def _is_structured_attempt(ev) -> bool:
    # 只计真实结构化校验尝试：structured_output/validation 事件或带 structured 标记的
    # 载荷；普通 judgment（专家判断）不算校验尝试，避免稀释失败率口径
    payload = ev.get("payload") or {}
    return payload.get("structured") is True or (ev.get("event_type") or "") in (
        "structured_output", "validation", "validation_failed")


def _is_validation_failed(ev) -> bool:
    payload = ev.get("payload") or {}
    if payload.get("validation_failed") or payload.get("structured_valid") is False:
        return True
    return (ev.get("event_type") or "") == "validation_failed"


def hallucination_approx(claims):
    """幻觉率近似 = 无引用断言（speculated 或 evidence_ids 为空）占比。"""
    claims = claims or []
    if not claims:
        return {"rate": 0.0, "uncited": 0, "total_claims": 0,
                "note": "无断言，近似值为 0（非实测幻觉率）"}
    uncited = sum(1 for c in claims
                  if c.get("speculated") or not (c.get("evidence_ids") or []))
    return {"rate": round(uncited / len(claims), 4), "uncited": uncited,
            "total_claims": len(claims),
            "note": "无引用断言占比（近似口径，非人工幻觉标注）"}


def compute_metrics_from_events(events, claims=None, run_status=None):
    """纯函数：由轨迹事件 + 断言计算五项指标。"""
    events = events or []
    total = len(events)
    errors = sum(1 for e in events if _is_error_event(e))
    if run_status in ("completed", "approved"):
        success_rate = 1.0
    elif run_status in ("failed", "error"):
        success_rate = 0.0
    else:
        success_rate = round(1 - errors / total, 4) if total else 0.0
    durations = [e.get("duration_ms") for e in events if e.get("duration_ms") is not None]
    total_cost = round(sum(e.get("cost_usd") or 0.0 for e in events), 6)
    cost_notes = sorted({e.get("cost_note") for e in events if e.get("cost_note")})
    attempts = [e for e in events if _is_structured_attempt(e)]
    failed = sum(1 for e in attempts if _is_validation_failed(e))
    hall = hallucination_approx(claims)
    return {
        "success_rate": success_rate,
        "event_count": total,
        "error_event_count": errors,
        "hallucination_rate_approx": hall["rate"],
        "hallucination_detail": hall,
        "latency_ms": {"p50": percentile(durations, 0.5),
                       "p95": percentile(durations, 0.95),
                       "samples": len(durations),
                       "total_ms": sum(durations) if durations else 0},
        "cost_usd_per_run": total_cost,
        "cost_notes": cost_notes,
        "structured_validation_failure_rate": round(failed / len(attempts), 4) if attempts else 0.0,
        "structured_attempts": len(attempts),
        "structured_failures": failed,
        "tokens": {"in": sum(e.get("tokens_in") or 0 for e in events),
                   "out": sum(e.get("tokens_out") or 0 for e in events)},
    }


def compute_run_metrics(run_kind, run_id):
    """按运行种类取轨迹与结果并计算指标。

    run_kind: "analysis"（trace_events + analysis_runs.claims）|
              "team"（trace_events + runs.status）| "generic"（仅轨迹）。
    """
    events = db.list_trace(run_id)
    claims, status = None, None
    if run_kind == "analysis":
        payload = db.get_analysis(run_id)
        if payload:
            claims = payload.get("claims")
            status = payload.get("status")
    elif run_kind == "team":
        payload = db.get_run(run_id)
        if payload:
            status = payload.get("status")
    metrics = compute_metrics_from_events(events, claims=claims, run_status=status)
    metrics.update({"run_kind": run_kind, "run_id": run_id, "run_status": status,
                    "found": bool(events) or status is not None})
    return metrics


def aggregate_metrics(metrics_list):
    """多运行汇总：成功率均值、延迟样本合并 P50/P95、成本均值等。"""
    items = [m for m in (metrics_list or []) if m]
    if not items:
        return {"runs": 0}
    n = len(items)
    return {
        "runs": n,
        "success_rate": round(sum(m["success_rate"] for m in items) / n, 4),
        "hallucination_rate_approx": round(
            sum(m["hallucination_rate_approx"] for m in items) / n, 4),
        "latency_p50_ms": percentile([m["latency_ms"]["p50"] for m in items], 0.5),
        "latency_p95_ms": percentile([m["latency_ms"]["p95"] for m in items], 0.95),
        "cost_usd_per_run_avg": round(sum(m["cost_usd_per_run"] for m in items) / n, 6),
        "structured_validation_failure_rate": round(
            sum(m["structured_validation_failure_rate"] for m in items) / n, 4),
    }
