"""执行韧性治理聚合（agent-resilience 轮，协调者集成）。

管理端只读聚合 agent_run_events 的 route.* / tool.* 事件产出韧性
指标与绕路审计；路线策略经 agent_admin 治理配置（route_policy）
落库版本化，RouteExecutor 构造时读取生效策略（只影响新运行）。
口径见 docs/agent-resilience.md §5-6：比率带分母，样本不足为 None。
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone

from . import agent_admin, db

ROUTE_KIND_LABELS = {
    "source_switch": "换数据源", "tool_switch": "换工具",
    "query_expand": "换查询策略", "strategy_switch": "换执行策略",
    "model_role_retry": "换模型角色重试", "evidence_repair": "证据修复",
}
SUCCESS_OUTCOMES = ("repaired", "evidence_added", "succeeded", "success")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _loads(v, default=None):
    if isinstance(v, (dict, list)):
        return v
    try:
        return json.loads(v or "")
    except Exception:
        return default


def default_policy() -> dict:
    from . import agent_routes
    return {
        "enabled": True,
        "max_total_attempts": agent_routes.DEFAULT_MAX_TOTAL_ATTEMPTS,
        "deadline_s": agent_routes.DEFAULT_DEADLINE_S,
        "default_route_time_budget_s": 30,
        "min_route_score": agent_routes.MIN_ROUTE_SCORE,
        "max_planned_routes": 14,
        "source_priority": [],
        "tool_weights": {},
        "exhausted_policy": "conclude_insufficient",
    }


def effective_policy() -> dict:
    """生效路线策略：治理配置落库值覆盖契约默认。"""
    base = default_policy()
    cfg = agent_admin.gov_config_get("route_policy", None)
    val = cfg.get("value") if isinstance(cfg, dict) else None
    if isinstance(val, dict):
        merged = {**base, **{k: v for k, v in val.items() if k in base}}
        merged["source"] = "db"
        merged["note"] = f"治理配置 v{cfg.get('version')}，只影响新运行"
        return merged
    base["source"] = "default"
    base["note"] = "契约默认（agent_routes 常量），未落库治理配置"
    return base


def executor_kwargs() -> dict:
    """RouteExecutor 构造参数（策略生效面）。"""
    p = effective_policy()
    if not p.get("enabled", True):
        return {"max_total_attempts": 0, "deadline_s": 0.0}
    return {"max_total_attempts": int(p["max_total_attempts"]),
            "deadline_s": float(p["deadline_s"])}


def _events(types, limit=2000):
    if not agent_admin._table_exists("agent_run_events"):
        return []
    ph = ",".join("?" * len(types))
    rows = agent_admin._rows(
        f"SELECT id, run_id, seq, type, step_id, payload_json, occurred_at"
        f" FROM agent_run_events WHERE type IN ({ph})"
        f" ORDER BY occurred_at DESC LIMIT ?", (*types, limit))
    out = []
    for r in rows:
        d = dict(r)
        d["payload"] = _loads(d.get("payload_json"), {}) or {}
        out.append(d)
    return out


def _obstacle() -> dict | None:
    path = os.path.join(os.path.dirname(__file__), "..", "evidence",
                        "agent-resilience", "obstacle-matrix.json")
    try:
        data = json.load(open(path, encoding="utf-8"))
    except Exception:
        return None
    s = data.get("metrics") or data.get("summary") or {}
    total = s.get("total_tasks") or s.get("total") or 0
    passed = s.get("passed") or s.get("task_completed") or 0
    return {"available": True, "total": total, "passed": passed,
            "pass_rate": (passed / total) if total else None,
            "note": "障碍任务集验收（backend/evidence/agent-resilience）"}


def metrics() -> dict:
    route_ev = _events(("route.attempted", "route.switched",
                        "route.exhausted", "route.planned"))
    attempted = [e for e in route_ev if e["type"] == "route.attempted"]
    succeeded = [e for e in attempted
                 if str(e["payload"].get("outcome") or "") in SUCCESS_OUTCOMES]
    runs_with_detour = len({e["run_id"] for e in attempted})
    gap_dist: dict = {}
    kind_dist: dict = {}
    for e in route_ev:
        p = e["payload"]
        for g in (p.get("gap_kinds") or ([p["gap_kind"]] if p.get("gap_kind") else [])):
            gap_dist[g] = gap_dist.get(g, 0) + 1
        k = p.get("route_kind") or p.get("kind")
        if k:
            kind_dist[k] = kind_dist.get(k, 0) + 1
    # 路线数/运行：route.planned 的 routes 计数与 attempted distinct
    planned_runs = {e["run_id"] for e in route_ev if e["type"] == "route.planned"}
    routes_by_run: dict = {}
    for e in attempted:
        routes_by_run.setdefault(e["run_id"], set()).add(
            e["payload"].get("route_id") or e["id"])
    total_routes = sum(len(v) for v in routes_by_run.values())
    runs_measured = len(routes_by_run)
    # 工具指标：tool.completed 首选命中与参数一次成功（事件口径）
    tool_ev = _events(("tool.completed", "tool.started"))
    completed = [e for e in tool_ev if e["type"] == "tool.completed"]
    tool_calls = len(completed)
    first_hit = sum(1 for e in completed
                    if str(e["payload"].get("status") or "") == "succeeded"
                    and not e["payload"].get("param_repaired"))
    param_ok = sum(1 for e in completed
                   if not e["payload"].get("param_repaired")
                   and not e["payload"].get("param_error"))
    return {
        "available": bool(route_ev or tool_ev),
        "generated_at": _now(),
        "detour_success_rate": (len(succeeded) / len(attempted)) if attempted else None,
        "detour_attempts": len(attempted),
        "detour_succeeded": len(succeeded),
        "detour_failed": len(attempted) - len(succeeded),
        "runs_with_detour": runs_with_detour,
        "tool_hit_rate": (first_hit / tool_calls) if tool_calls else None,
        "tool_calls": tool_calls,
        "tool_first_hit": first_hit,
        "param_first_try_rate": (param_ok / tool_calls) if tool_calls else None,
        "param_first_try_ok": param_ok,
        "avg_routes_per_run": (total_routes / runs_measured) if runs_measured else None,
        "runs_measured": runs_measured,
        "total_routes": total_routes,
        "route_switches": sum(1 for e in route_ev if e["type"] == "route.switched"),
        "obstacle": _obstacle(),
        "gap_distribution": gap_dist,
        "kind_distribution": kind_dist,
        "basis": "agent_run_events route.*/tool.* 事件聚合（近 2000 条）",
        "note": "比率带分母计数；样本不足为 null，不编造百分比",
    }


def _switch_items():
    ev = _events(("route.switched", "route.attempted", "route.planned"))
    planned = {}
    for e in ev:
        if e["type"] == "route.planned":
            for r in (e["payload"].get("routes") or []):
                if isinstance(r, dict) and r.get("route_id"):
                    planned[(e["run_id"], r["route_id"])] = r
    outcomes = {}
    for e in ev:
        if e["type"] == "route.attempted":
            rid = e["payload"].get("route_id")
            outcomes.setdefault((e["run_id"], rid), []).append(e)
    items = []
    for e in ev:
        if e["type"] != "route.switched":
            continue
        p = e["payload"]
        rid = p.get("route_id") or p.get("to_route") or ""
        cand = planned.get((e["run_id"], rid), {})
        att = outcomes.get((e["run_id"], rid), [])
        outcome = (str(att[-1]["payload"].get("outcome") or "pending")
                   if att else "pending")
        kind = p.get("route_kind") or p.get("kind") or cand.get("kind") or ""
        gain = p.get("expected_gain", cand.get("expected_gain"))
        items.append({
            "switch_id": str(e["id"]),
            "run_id": e["run_id"],
            "step_id": e.get("step_id"),
            "at": e.get("occurred_at"),
            "route_id": rid,
            "route_kind": kind,
            "kind_label": ROUTE_KIND_LABELS.get(kind, kind),
            "route_title": cand.get("title") or p.get("to_route") or rid,
            "from_route": p.get("from_route") or "",
            "to_route": p.get("to_route") or rid,
            "reason": p.get("reason") or "",
            "gap_kinds": p.get("gap_kinds") or [],
            "human_summary": p.get("human_summary") or "",
            "expected_gain": gain,
            "gain_label": (f"预期增益 {gain}" if gain is not None else ""),
            "score": p.get("score", cand.get("score")),
            "outcome": outcome,
            "attempts": len(att),
            "candidates": [
                {"route_id": r.get("route_id"), "title": r.get("title") or "",
                 "kind_label": ROUTE_KIND_LABELS.get(r.get("kind") or "", r.get("kind") or ""),
                 "score": r.get("score"),
                 "gain_label": (f"预期增益 {r.get('expected_gain')}"
                                if r.get("expected_gain") is not None else "")}
                for r in (planned.get((e["run_id"], "__all__")) or [])
            ] or [
                {"route_id": r.get("route_id"), "title": r.get("title") or "",
                 "kind_label": ROUTE_KIND_LABELS.get(r.get("kind") or "", r.get("kind") or ""),
                 "score": r.get("score"), "gain_label": ""}
                for (run_id, _), r in planned.items() if run_id == e["run_id"]
            ],
            "evidence_ids": [eid for a in att
                             for eid in (a["payload"].get("evidence_ids") or [])],
            "cost_tool_calls": (cand.get("cost") or {}).get("tool_calls")
            if isinstance(cand.get("cost"), dict) else None,
            "cost_credits": (cand.get("cost") or {}).get("credits")
            if isinstance(cand.get("cost"), dict) else None,
        })
    return items


def route_switches(page=1, page_size=20, run_id="", q="") -> dict:
    items = _switch_items()
    if run_id:
        items = [i for i in items if i["run_id"] == run_id]
    if q:
        items = [i for i in items if q in (i["reason"] + i["route_title"]
                                           + i["human_summary"])]
    total = len(items)
    start = max(0, (page - 1) * page_size)
    return {"available": True, "items": items[start:start + page_size],
            "total": total, "page": page, "page_size": page_size,
            "note": "绕路决策审计（route.switched 事件聚合）",
            "generated_at": _now()}


def route_switch_detail(switch_id: str):
    for item in _switch_items():
        if item["switch_id"] == str(switch_id):
            run = None
            if agent_admin._table_exists("runs"):
                rows = agent_admin._rows(
                    "SELECT run_id, status, created_at FROM runs WHERE run_id=?",
                    (item["run_id"],))
                if rows:
                    r = dict(rows[0])
                    run = {"run_id": r.get("run_id"), "status": r.get("status"),
                           "created_at": r.get("created_at")}
            return {"item": item, "run": run,
                    "note": "单次绕路详情（候选集/收益/证据引用）",
                    "generated_at": _now()}
    return None


def policy_response() -> dict:
    cfg = agent_admin.gov_config_get("route_policy", None)
    meta = {"value": cfg.get("value") or default_policy(),
            "version": cfg.get("version", 0),
            "updated_by": cfg.get("updated_by"),
            "updated_at": cfg.get("updated_at"),
            "source": cfg.get("source", "default")}
    sources = []
    try:
        from .agents import tools_registry
        seen = {}
        for spec in tools_registry.build_robust_specs():
            kind = getattr(spec, "source_kind", "") or ""
            if kind and kind not in seen:
                seen[kind] = {"id": kind, "name": kind, "status": "registered"}
        sources = list(seen.values())
    except Exception:
        sources = []
    tools = []
    try:
        from . import tools_robust
        for t in (tools_robust.list_specs() or []):
            tools.append({"name": t.get("name") or "",
                          "category": t.get("capability") or t.get("category") or ""})
    except Exception:
        tools = []
    return {"config": meta, "effective": effective_policy(),
            "source_catalog": sources, "tool_catalog": tools,
            "applies_to": "new_runs_only",
            "note": "路线策略只影响新运行；在途运行固定启动快照",
            "generated_at": _now()}


def save_policy(value: dict, actor: str) -> dict:
    base = default_policy()
    clean = {k: value.get(k, base[k]) for k in base if k in value or True}
    clean = {k: (value.get(k) if k in value else base[k]) for k in base}
    if clean["exhausted_policy"] not in ("conclude_insufficient", "ask_user"):
        raise agent_admin.GovernanceValidationError("exhausted_policy 非法")
    clean["max_total_attempts"] = max(0, min(50, int(clean["max_total_attempts"])))
    clean["deadline_s"] = max(0.0, min(1800.0, float(clean["deadline_s"])))
    clean["min_route_score"] = max(0.0, min(1.0, float(clean["min_route_score"])))
    result = agent_admin.gov_config_set("route_policy", clean, actor)
    return {**policy_response(), "saved": result}
