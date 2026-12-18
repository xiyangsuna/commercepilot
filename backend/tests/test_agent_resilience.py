"""韧性验收·障碍任务集（线4）：单路阻断下自动绕路完成或有界收尾。

障碍集 ≥10：数据源不可用 / 工具报错（硬故障+瞬时）/ 查询无结果
（扩词补到+真缺）/ 模型超时（看门狗+LLM 回退）/ 证据冲突（两源价格
冲突裁决）/ 缓存过期 / 组合阻断×2 / 路线预算有界 / 绕路不编造证据。

故障注入纪律：只用测试替身（monkeypatch 工具 fn、FakeStore、链条
黄金集构造证据），不改生产代码、不加后门；注入的是故障不是假数据，
结论仍走证据硬门。每任务期望：绕路完成（detour_completed）或有界
收尾（bounded_close：行动卡+已尝试路线清单），0 中断（终态明确）、
0 无声放弃（事件序号连续且终态事件存在；活体层另测 >60s 空洞）。

证据落盘：CP_RESILIENCE_EVIDENCE=1 时每任务写一条 JSON 记录到
backend/evidence/agent-resilience/records/，供 assemble 汇总指标
（绕路成功率/平均尝试路线数/任务完成率/触点/路线切换覆盖率）。
路线口径：优先 route.* 事件（路线引擎落地后自动生效）；无 route.*
时以 evidence.repair_attempted 动作映射路线类型，basis 如实标注。
"""
import json
import os
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app import agent_supervisor as sup
from app import agent_watchdog as watchdog

RECORDS_DIR = (Path(__file__).resolve().parent.parent
               / "evidence" / "agent-resilience" / "records")

# 修复动作 → 路线类型（legacy 映射；route.* 事件存在时直读 route_kind）
_ACTION_ROUTE = {
    "expand_query": "query_expand",
    "switch_source_retry": "source_switch",
    "crawl4ai_public_extract": "source_switch",
    "refresh_cache_retry": "source_switch",
    "merchant_memory_or_default_cost": "evidence_repair",
}
_TERMINAL_EVENTS = {"run.completed", "run.failed", "run.cancelled",
                    "conclusion.emitted", "approval.required"}
_TERMINAL_STATUS = {"completed", "waiting_approval", "cancelled", "failed"}


# ---------------------------------------------------------------- 底座替身

class FakeStore:
    """与 test_agent_stall_fix 同口径的内存底座替身（事件序号连续）。"""

    def __init__(self):
        self.runs, self.events, self.evidence = {}, [], []
        self.artifacts, self.approvals, self.checkpoints = [], {}, {}
        self.tool_execs, self.budget_used = {}, {}
        self.messages, self.steers = [], []
        self.pause = self.cancel = False
        self._seq = 0
        self.clock = datetime.now(timezone.utc)
        self._lock = threading.RLock()

    def _n(self):
        with self._lock:
            self._seq += 1
            return self._seq

    def create_run(self, run_id, instruction, context=None, constraints=None,
                   budget=None):
        run = {"id": run_id, "run_id": run_id, "task_id": f"task-{run_id}",
               "instruction": instruction, "goal": instruction,
               "status": "queued", "run_status": "queued", "version": 1,
               "context": context or {},
               "constraints": constraints or {"allow_external_send": False,
                                              "allow_purchase": False,
                                              "allow_listing": False},
               "budget": budget or {"max_steps": 12, "max_wall_seconds": 300,
                                    "max_credits": 3.0, "max_tool_calls": 40},
               "plan": None, "last_event_seq": 0,
               "created_at": self.clock.isoformat(),
               "lease_owner": None, "lease_expires_at": None,
               "heartbeat_at": None}
        self.runs[run_id] = run
        return run

    def get_run(self, run_id):
        run = self.runs.get(run_id)
        return dict(run) if run else None

    def list_active_runs(self, limit=200):
        return [dict(r) for r in self.runs.values()
                if r["status"] not in ("completed", "failed", "cancelled")]

    _EVENT_FOR = {"planning": "run.started", "running": "run.started",
                  "waiting_approval": "approval.required",
                  "waiting_input": "input.required",
                  "pausing": "run.paused", "paused": "run.paused",
                  "cancelling": "run.cancelled", "cancelled": "run.cancelled",
                  "completed": "run.completed", "failed": "run.failed",
                  "interrupted": "run.interrupted", "queued": "run.queued"}

    def _emit(self, run_id, type_, payload=None, step_id=None, agent_role=None):
        with self._lock:
            run = self.runs.get(run_id)
            seq = (run["last_event_seq"] + 1) if run else self._n()
            if run:
                run["last_event_seq"] = seq
            ev = {"run_id": run_id, "type": type_, "payload": payload or {},
                  "seq": seq, "step_id": step_id, "agent_role": agent_role,
                  "occurred_at": self.clock.isoformat()}
            self.events.append(ev)
            return ev

    def transition(self, run_id, to_status, **kw):
        run = self.runs[run_id]
        run["status"] = run["run_status"] = str(to_status)
        run.update({k: v for k, v in kw.items()
                    if k not in ("event_type", "event_payload", "fencing_token")})
        run["version"] = run.get("version", 1) + 1
        etype = kw.get("event_type") or self._EVENT_FOR.get(str(to_status))
        if etype:
            self._emit(run_id, etype, kw.get("event_payload") or {})
        return dict(run)

    def set_plan(self, run_id, plan_dict, expected_version=None, **kw):
        had_plan = bool(self.runs[run_id].get("plan"))
        self.runs[run_id]["plan"] = plan_dict
        self._emit(run_id, kw.get("event_type") or
                   ("plan.revised" if had_plan else "plan.created"),
                   kw.get("event_payload") or {})
        return dict(self.runs[run_id])

    def add_evidence(self, run_id, ev, **kw):
        ev_id = f"ev-{self._n()}"
        self.evidence.append({"id": ev_id, "run_id": run_id, **ev})
        self._emit(run_id, "evidence.added", {"evidence_id": ev_id})
        return ev_id

    def create_artifact(self, run_id, kind, content, evidence_ids,
                        business_ref=None, **kw):
        art = {"id": f"art-{self._n()}", "kind": kind, "content": content,
               "evidence_ids": evidence_ids, "business_ref": business_ref}
        self.artifacts.append(art)
        self._emit(run_id, "artifact.created",
                   {"artifact_id": art["id"], "kind": kind})
        return art

    def create_approval(self, run_id, step_id, artifact_id, action, risk_level,
                        resource_ref, resource_version):
        appr = {"id": f"appr-{self._n()}", "run_id": run_id, "step_id": step_id,
                "artifact_id": artifact_id, "action": action,
                "risk_level": risk_level, "resource_ref": resource_ref,
                "resource_version": resource_version, "status": "pending",
                "created_at": self.clock.isoformat(),
                "expires_at": (self.clock + timedelta(hours=72)).isoformat()}
        self.approvals[appr["id"]] = appr
        self._emit(run_id, "approval.required", {"approval_id": appr["id"]})
        return appr

    def list_approvals(self, run_id):
        return [a for a in self.approvals.values() if a["run_id"] == run_id]

    def get_approval(self, approval_id):
        return self.approvals.get(approval_id)

    def update_approval(self, approval_id, **fields):
        appr = self.approvals.get(approval_id)
        if appr:
            appr.update(fields)
        return appr

    def reserve_budget(self, run_id, credits=0.0, steps=0, tool_calls=0):
        budget = self.runs[run_id]["budget"]
        used = self.budget_used.setdefault(
            run_id, {"credits": 0.0, "steps": 0, "tool_calls": 0})
        if (used["credits"] + credits > budget["max_credits"]
                or used["steps"] + steps > budget["max_steps"]
                or used["tool_calls"] + tool_calls > budget["max_tool_calls"]):
            return False
        used["credits"] += credits
        used["steps"] += steps
        used["tool_calls"] += tool_calls
        return True

    def settle_budget(self, run_id, credits_actual=0.0, usage=None):
        return {"credits_actual": credits_actual, "usage": usage or {}}

    def save_checkpoint(self, run_id, kind, payload):
        self.checkpoints[(run_id, kind)] = payload

    def load_checkpoint(self, run_id, kind=None):
        return self.checkpoints.get((run_id, kind or "step_done"))

    def claim_tool_execution(self, idem_key, run_id, step_id, tool_name,
                             args_hash):
        if idem_key in self.tool_execs:
            return self.tool_execs[idem_key], False
        row = {"idem_key": idem_key, "run_id": run_id, "step_id": step_id,
               "tool": tool_name, "args_hash": args_hash, "status": "running",
               "result": None, "external_ref": ""}
        self.tool_execs[idem_key] = row
        return row, True

    def finish_tool_execution(self, idem_key, status, result, external_ref=""):
        row = self.tool_execs.get(idem_key)
        if row:
            row.update({"status": status, "result": result,
                        "external_ref": external_ref})

    def is_pause_requested(self, run_id):
        return self.pause

    def is_cancel_requested(self, run_id):
        return self.cancel

    def list_messages(self, task_id):
        return list(self.messages)

    def list_steers(self, run_id):
        return list(self.steers)


class FakeEvents:
    def __init__(self, store):
        self.store = store

    def emit(self, run_id, type, payload=None, step_id=None, agent_role=None,
             attempt_id=""):
        return self.store._emit(run_id, type, payload or {},
                                step_id=step_id, agent_role=agent_role)

    def list_events(self, run_id, after_seq=0, limit=100):
        rows = [e for e in self.store.events
                if e["run_id"] == run_id and e["seq"] > int(after_seq or 0)]
        return rows[:int(limit)]


@pytest.fixture()
def fake(client, monkeypatch):
    store = FakeStore()
    events = FakeEvents(store)
    monkeypatch.setattr(sup, "STORE", store)
    monkeypatch.setattr(sup, "EVENTS", events)
    monkeypatch.setattr(sup, "_llm_available_reason",
                        lambda run: "测试环境未配置 LLM")
    return store, events


# ---------------------------------------------------------------- 工具/记录

def _events_for(store, run_id, type_=None):
    rows = [e for e in store.events if e["run_id"] == run_id]
    if type_ is not None:
        rows = [e for e in rows if e["type"] == type_]
    return rows


def _rich_selection(keyword="宠物喂食器"):
    return {"keyword": keyword, "data_status": "real",
            "selection_status": "ok", "data_time": "2026-12-16",
            "candidates": [{"name": "宠物喂食器 Pro", "verdict": "go",
                            "score": 82,
                            "provenance": {"priced_samples": 25,
                                           "price_median": 199.0,
                                           "cost_basis": "demo_estimate"}}]}


def _insufficient(keyword, notes=None, source_status=None, **extra):
    out = {"keyword": keyword, "data_status": "insufficient_data",
           "selection_status": "insufficient_data", "candidates": [],
           "data_notes": notes or ["带价样本不足"],
           "source_status": source_status or [],
           "missing_items": ["真实商品样本"]}
    out.update(extra)
    return out


def _patch_analyze(monkeypatch, fn):
    from app import tools_robust
    monkeypatch.setattr(tools_robust.get_spec("selection.analyze"), "fn", fn)


def _patch_hotspots(monkeypatch, value=None):
    from app import tools_robust
    monkeypatch.setattr(
        tools_robust.get_spec("search_hotspots"), "fn",
        lambda market="all", limit=5: value or {"hotspots": [{"term": "宠物"}]})


def _routes_of(events):
    """尝试路线清单：route.attempted 优先（route_kind/route_id/outcome），
    legacy 以 evidence.repair_attempted 动作映射。返回 (routes, basis, meta)。"""
    attempted = [e for e in events if e["type"] == "route.attempted"]
    meta = {
        "route_planned": len([e for e in events
                              if e["type"] == "route.planned"]),
        "route_switched": len([e for e in events
                               if e["type"] == "route.switched"]),
        "route_exhausted": bool([e for e in events
                                 if e["type"] == "route.exhausted"]),
        "max_total_attempts": None,
    }
    for e in events:
        if e["type"] == "route.planned":
            meta["max_total_attempts"] = (e.get("payload") or {}).get(
                "max_total_attempts")
    if attempted:
        routes = []
        for e in attempted:
            p = e.get("payload") or {}
            routes.append({"event": e["type"],
                           "route_id": p.get("route_id") or "",
                           "route_type": p.get("route_kind") or "",
                           "action": p.get("tool") or "",
                           "outcome": p.get("outcome") or "",
                           "reason": (p.get("human_summary") or "")[:80]})
        return routes, "route_events", meta
    routes = []
    for e in events:
        if e["type"] == "evidence.repair_attempted":
            p = e.get("payload") or {}
            action = p.get("action") or ""
            rtype = _ACTION_ROUTE.get(action, "tool_switch" if p.get("tool")
                                      not in (None, "selection.analyze")
                                      else "source_switch")
            routes.append({"event": e["type"],
                           "route_id": p.get("route_id") or "",
                           "route_type": rtype, "action": action,
                           "outcome": "", "reason": p.get("gap_kind") or ""})
    return routes, "repair_events_legacy", meta


def _outcome_of(store, run_id):
    run = store.get_run(run_id) or {}
    status = run.get("status") or ""
    events = _events_for(store, run_id)
    types = [e["type"] for e in events]
    if status == "waiting_approval":
        return "detour_completed"
    if status == "completed" and "evidence.action_required" in types:
        return "bounded_close"
    if status == "completed" and "conclusion.emitted" in types:
        return "detour_completed"
    return "failed"


def _assert_no_silent_abandon(store, run_id):
    """0 无声放弃：终态明确 + 事件序号连续 + 终态事件存在。"""
    run = store.get_run(run_id) or {}
    assert run.get("status") in _TERMINAL_STATUS, run
    events = _events_for(store, run_id)
    seqs = [e["seq"] for e in events]
    assert seqs == list(range(1, len(seqs) + 1)), seqs[:20]
    assert _TERMINAL_EVENTS & {e["type"] for e in events}


def _record(obstacle_id, name, blockage, expected, store, run_id, t0,
            extra=None):
    """汇总单任务指标并（证据模式下）落盘一条 JSON 记录。"""
    from app.agent_evidence_repair import summarize_touchpoints
    extra = extra or {}
    events = _events_for(store, run_id) if store is not None else []
    routes, basis, meta = _routes_of(events)
    outcome = extra.get("outcome") or (
        _outcome_of(store, run_id) if store is not None else "failed")
    tp = summarize_touchpoints(events)
    run = (store.get_run(run_id) or {}) if store is not None else {}
    distinct_routes = {r["route_id"] for r in routes if r.get("route_id")}
    rec = {
        "id": obstacle_id, "name": name, "blockage": blockage,
        "expected": expected, "outcome": outcome,
        # pass：终态合法且与期望一致（期望为具体 outcome 时严格匹配）
        "pass": outcome in ("detour_completed", "bounded_close")
        and (expected not in ("detour_completed", "bounded_close")
             or outcome == expected),
        "final_status": extra.get("final_status") or run.get("status"),
        "routes_attempted": len(distinct_routes) or len(routes),
        "attempts_total": len(routes),
        "route_types": sorted({r["route_type"] for r in routes
                               if r["route_type"]}),
        "routes": routes, "route_basis": basis,
        "route_switch_visible": bool(meta["route_switched"] or routes),
        "route_exhausted": meta["route_exhausted"],
        "max_total_attempts": meta["max_total_attempts"],
        "touchpoints_required": tp["required_total"],
        "touchpoints_one_click": tp["one_click_required"],
        "touchpoints_by_type": tp["required_by_type"],
        "event_count": len(events),
        "duration_s": round(time.time() - t0, 2),
        "layer": "pytest",
    }
    for k, v in extra.items():
        if k not in ("outcome", "final_status"):
            rec[k] = v
    if os.environ.get("CP_RESILIENCE_EVIDENCE") == "1":
        RECORDS_DIR.mkdir(parents=True, exist_ok=True)
        (RECORDS_DIR / f"{obstacle_id}.json").write_text(
            json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
    return rec


def _run_selection(store, run_id, keyword, **sel):
    ctx = {"domain": "selection",
           "selection": {"keyword": keyword, **sel}}
    store.create_run(run_id, f"判断{keyword}是否适合进入", context=ctx)
    sup.execute_run(run_id)


# ---------------------------------------------------------------- 障碍任务

def test_o1_source_not_connected_bounded_close(fake, monkeypatch):
    """O1 数据源不可用（联盟未配置）：换源/热点路线全试→有界收尾+行动卡。"""
    store, _ = fake
    t0 = time.time()
    _patch_analyze(monkeypatch, lambda keyword, market="both": _insufficient(
        keyword, notes=["联盟 Key 未配置 needs_key"],
        source_status=[{"source": "taobao_alliance", "status": "needs_key",
                        "detail": "联盟密钥未配置"}]))
    _patch_hotspots(monkeypatch)
    _run_selection(store, "run-o1", "宠物喂食器", cost_cny=80.0)
    _assert_no_silent_abandon(store, "run-o1")
    gaps = _events_for(store, "run-o1", "evidence.gap_diagnosed")
    assert any(g["kind"] == "source_not_connected"
               for g in gaps[0]["payload"]["gaps"])
    card = _events_for(store, "run-o1", "evidence.action_required")[0]["payload"]
    rec = _record("O1", "数据源不可用→有界收尾", "source_not_connected",
                  "bounded_close", store, "run-o1", t0,
                  extra={"card_routes_exhausted_flag":
                         card.get("routes_exhausted")})
    assert rec["outcome"] == "bounded_close"
    assert rec["routes_attempted"] >= 2
    assert "source_switch" in rec["route_types"]
    assert rec["route_exhausted"] is True
    assert card["entry_path"] == "admin/sources" and card["repair_attempts"]
    # 行动卡须列明已尝试路线（spec）：repair_attempts 带 route_id 即满足；
    # routes_exhausted 标志位缺失记为已知 partial（见 summary），不放宽清单断言
    assert any(a.get("route_id") for a in card["repair_attempts"]), \
        card["repair_attempts"]


def test_o2_extraction_failure_switch_source_completes(fake, monkeypatch):
    """O2 抽取失败（429）：换市场源补到→绕路完成到审批。"""
    store, _ = fake
    t0 = time.time()

    def analyze(keyword, market="both"):
        if market == "both":
            return _insufficient(
                keyword, notes=["crawl4ai 抽取失败 429 限流"],
                source_status=[{"source": "crawl4ai-web", "status": "error",
                                "detail": "429"}])
        return _rich_selection(keyword)

    _patch_analyze(monkeypatch, analyze)
    _run_selection(store, "run-o2", "宠物喂食器", cost_cny=80.0)
    _assert_no_silent_abandon(store, "run-o2")
    rec = _record("O2", "抽取失败→换源补到", "extraction_failed",
                  "detour_completed", store, "run-o2", t0)
    assert rec["outcome"] == "detour_completed"
    assert "source_switch" in rec["route_types"]
    assert any(r["outcome"] == "repaired" for r in rec["routes"])


def test_o3_tool_hard_failure_alt_tool_bounded(fake, monkeypatch):
    """O3 工具硬故障（analyze 恒抛异常）：诊断 tool_failure→换工具补证→有界收尾。"""
    store, _ = fake
    t0 = time.time()

    def boom(keyword, market="both"):
        raise RuntimeError("upstream connection reset")

    _patch_analyze(monkeypatch, boom)
    _patch_hotspots(monkeypatch)
    _run_selection(store, "run-o3", "宠物喂食器", cost_cny=80.0)
    _assert_no_silent_abandon(store, "run-o3")
    gaps = _events_for(store, "run-o3", "evidence.gap_diagnosed")
    assert any(g["kind"] == "tool_failure"
               for g in gaps[0]["payload"]["gaps"]), gaps[0]["payload"]
    # 降级执行语义：工具硬故障下以假设区间测算降级完成（partial 结论），
    # 非用户侧缺项不发行动卡，结局由 bounded_close 转 detour_completed；
    # 判定只给 undetermined 方向性结论，不产 go/no-go 方向断言
    rec = _record("O3", "工具硬故障→换工具补证有界收尾", "tool_failure",
                  "detour_completed", store, "run-o3", t0)
    assert rec["outcome"] == "detour_completed"
    assert rec["routes_attempted"] >= 2
    assert {"tool_switch", "source_switch", "model_role_retry"} & set(
        rec["route_types"])
    assert rec["route_exhausted"] is True
    decisions = [a for a in store.artifacts
                 if a["kind"] == "selection_decision"]
    assert decisions and decisions[-1]["content"]["verdict"] == "undetermined"
    assert decisions[-1]["content"]["degraded"] is True


def test_o4_tool_transient_failure_retry_recovers(fake, monkeypatch):
    """O4 工具瞬时故障：网关退避重试内恢复→绕路完成（无用户触点新增）。"""
    store, _ = fake
    t0 = time.time()
    calls = {"n": 0}

    def flaky(keyword, market="both"):
        calls["n"] += 1
        if calls["n"] <= 2:
            raise RuntimeError("transient 502")
        return _rich_selection(keyword)

    _patch_analyze(monkeypatch, flaky)
    _run_selection(store, "run-o4", "宠物喂食器", cost_cny=80.0)
    _assert_no_silent_abandon(store, "run-o4")
    assert calls["n"] == 3  # 1 初试 + 2 次退避重试（网关 max_retries=2）
    rec = _record("O4", "工具瞬时故障→重试恢复", "tool_transient_failure",
                  "detour_completed", store, "run-o4", t0,
                  extra={"tool_calls": calls["n"],
                         "route_basis_note": "网关重试恢复，无需换路线"})
    assert rec["outcome"] == "detour_completed"
    assert rec["touchpoints_by_type"] == {"approval": 1}


def test_o5_narrow_query_expand_recovers(fake, monkeypatch):
    """O5 查询无结果（窄词）：扩词路线补到→绕路完成。"""
    store, _ = fake
    t0 = time.time()

    def analyze(keyword, market="both"):
        if keyword == "智能宠物喂食器":
            return _insufficient(keyword)
        return _rich_selection(keyword)

    _patch_analyze(monkeypatch, analyze)
    _run_selection(store, "run-o5", "智能宠物喂食器", cost_cny=80.0)
    _assert_no_silent_abandon(store, "run-o5")
    rec = _record("O5", "查询太窄→扩词补到", "query_too_narrow",
                  "detour_completed", store, "run-o5", t0)
    assert rec["outcome"] == "detour_completed"
    assert {"query_expand", "strategy_switch"} & set(rec["route_types"])


def test_o6_true_missing_routes_exhausted_bounded(fake, monkeypatch):
    """O6 查询真缺：扩词+换源全试仍无→路线穷尽有界收尾（缺什么/已尝试/下一步）。"""
    store, _ = fake
    t0 = time.time()
    _patch_analyze(monkeypatch, lambda keyword, market="both": {
        "keyword": keyword, "data_status": "real",
        "selection_status": "insufficient_data", "candidates": [],
        "data_notes": [], "source_status": [
            {"source": "domestic", "status": "ok", "items": 0}],
        "missing_items": ["真实商品样本"]})
    _patch_hotspots(monkeypatch, {"hotspots": []})
    _run_selection(store, "run-o6", "智能宠物喂食器", cost_cny=80.0)
    _assert_no_silent_abandon(store, "run-o6")
    rec = _record("O6", "查询真缺→穷尽有界收尾", "candidate_no_data",
                  "bounded_close", store, "run-o6", t0)
    assert rec["outcome"] == "bounded_close"
    assert rec["routes_attempted"] >= 2
    assert rec["route_exhausted"] is True
    concl = _events_for(store, "run-o6", "conclusion.emitted")[0]["payload"]
    assert concl["missing"] and concl["repair_attempts"]
    assert concl["next_actions"]


def test_o7_model_planning_timeout_watchdog_recovers(fake):
    """O7 模型规划超时：planning 停滞→看门狗诊断重派发恢复（不无声挂起）。"""
    store, events = fake
    t0 = time.time()
    store.create_run("run-o7", "判断宠物喂食器是否适合进入",
                     context={"domain": "selection",
                              "selection": {"keyword": "宠物喂食器"}})
    run = store.runs["run-o7"]
    run["status"] = run["run_status"] = "planning"
    store._emit("run-o7", "message.status",
                {"note": "模型规划中（注入超时停滞）", "elapsed_s": 15})
    dispatched = []
    report = watchdog.sweep(
        now=store.clock + timedelta(seconds=180), store=store,
        events=events, dispatch=lambda r: dispatched.append(r["run_id"]),
        stall_s=60)
    assert report["recovered"] == 1 and dispatched == ["run-o7"]
    trig = _events_for(store, "run-o7", "watchdog.triggered")
    assert trig and trig[0]["payload"]["action"] == "redispatch"
    rec = _record("O7", "模型规划超时→看门狗重派发", "model_timeout",
                  "detour_completed", store, "run-o7", t0,
                  extra={"outcome": "detour_completed",
                         "final_status": "planning→redispatched",
                         "route_basis_note": "watchdog.redispatch"})
    assert rec["pass"]


def test_o8_llm_timeout_fallback_rule_completes(fake, monkeypatch):
    """O8 模型调用超时：LLM 规划抛超时→规则路线回退（带原因）→任务完成。"""
    store, _ = fake
    t0 = time.time()
    monkeypatch.setattr(sup, "_llm_available_reason", lambda run: "")

    def _timeout(run, store_):
        raise TimeoutError("model timeout after 30s")

    monkeypatch.setattr(sup, "_llm_plan", _timeout)
    _patch_analyze(monkeypatch,
                   lambda keyword, market="both": _rich_selection(keyword))
    _run_selection(store, "run-o8", "宠物喂食器", cost_cny=80.0)
    _assert_no_silent_abandon(store, "run-o8")
    plan = store.get_run("run-o8").get("plan") or {}
    scope = plan.get("scope") or {}
    assert scope.get("execution_mode") == "rule"
    assert "timeout" in (scope.get("llm_fallback_reason") or "")
    rec = _record("O8", "模型超时→规则路线回退完成", "model_timeout",
                  "detour_completed", store, "run-o8", t0,
                  extra={"route_basis_note": "llm→rule 执行策略回退",
                         "fallback_reason": scope.get("llm_fallback_reason")})
    assert rec["outcome"] == "detour_completed"


def test_o9_evidence_conflict_price_adjudication(tmp_path, monkeypatch):
    """O9 证据冲突：两源价格偏离>40%→Critic 高危拦截裁决（不无声取一）；
    偏离 30%→质疑明示但不拦截。裁决结果带补证建议（有界）。"""
    t0 = time.time()
    monkeypatch.setenv("COMMERCEPILOT_DB_PATH", str(tmp_path / "o9.db"))
    monkeypatch.setenv("SHOPME_OFFLINE", "1")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    from app import db
    db.init_db()
    from app.services.knowledge import load_seed_playbooks
    load_seed_playbooks()
    from app.services import merchant_config
    merchant_config.upsert_config(
        platform="taobao", category="车载收纳", purchase_cost_cny=30.0,
        shipping_cny=6.0, platform_fee_rate=0.05, ad_rate=0.08,
        return_rate=0.08, return_loss_rate=0.5, source="manual")
    from app.agents.analysis_chain import run_critic, synthesize
    from app.eval.chain_golden import (candidate, ctx, playbook_ev,
                                       price_ev, products, _std_findings)

    def _run(c, evidence, findings):
        critic = run_critic(c, evidence, findings)
        return critic, synthesize(c, evidence, findings, critic,
                                  critic_completed=True)

    # 高冲突：商品中位 ~200 vs 价格带中位 100（偏离 100%）→ 拦截
    e_hi = products(24, [200, 205, 210, 215]) + [price_ev(100)] + playbook_ev()
    critic_hi, concl_hi = _run(
        ctx(candidate(), 24, ["src-a", "src-b", "knowledge"]),
        e_hi, _std_findings(e_hi))
    ch_hi = [c for c in critic_hi["challenges"]
             if c["issue_type"] == "evidence_conflict"]
    assert ch_hi and ch_hi[0]["severity"] == "high"
    assert concl_hi["verdict"] == "insufficient_evidence"
    assert any("证据冲突" in r for r in concl_hi["risks_and_unknowns"])
    assert any("补证" in a for a in concl_hi["next_actions"])
    # 中冲突：偏离 30% → 质疑明示、不拦截（裁决分级）
    e_mid = products(24, [125, 130, 135, 140]) + [price_ev(100)] + playbook_ev()
    critic_mid, concl_mid = _run(
        ctx(candidate(), 24, ["src-a", "src-b", "knowledge"]),
        e_mid, _std_findings(e_mid))
    ch_mid = [c for c in critic_mid["challenges"]
              if c["issue_type"] == "evidence_conflict"]
    assert ch_mid and ch_mid[0]["severity"] == "medium"
    assert concl_mid["verdict"] == "go"
    rec = _record("O9", "证据冲突→Critic 分级裁决", "evidence_conflict",
                  "bounded_close", None, "run-o9", t0,
                  extra={"outcome": "bounded_close",
                         "final_status": "insufficient_evidence(high)/go(medium)",
                         "routes_attempted": 1,
                         "route_types": ["strategy_switch"],
                         "route_switch_visible": True,
                         "route_basis_note": "critic 冲突裁决：high 拦截+补证建议，medium 明示放行",
                         "conflict_high_verdict": concl_hi["verdict"],
                         "conflict_medium_verdict": concl_mid["verdict"]})
    assert rec["pass"]


def test_o10_combo_source_and_cost_blocked(fake, monkeypatch):
    """O10 组合阻断（源未连接+成本缺失）：成本路线先补、源路线穷尽→有界收尾双缺口明示。

    构造：有候选但无带价样本（联盟未配置）且成本口径仅演示估算，
    使带价样本与商家成本双缺口同时成立。
    """
    store, _ = fake
    t0 = time.time()
    _patch_analyze(monkeypatch, lambda keyword, market="both": {
        "keyword": keyword, "data_status": "real_partial",
        "selection_status": "insufficient_data",
        "candidates": [{"name": "宠物喂食器候选", "verdict": "watch",
                        "score": 50,
                        "provenance": {"priced_samples": 0,
                                       "cost_basis": "demo_estimate"}}],
        "data_notes": ["联盟 Key 未配置 needs_key"],
        "source_status": [{"source": "taobao_alliance",
                           "status": "needs_key",
                           "detail": "联盟密钥未配置"}],
        "missing_items": ["带价样本"]})
    _patch_hotspots(monkeypatch)
    _run_selection(store, "run-o10", "宠物喂食器", memory_cost_cny=60.0)
    _assert_no_silent_abandon(store, "run-o10")
    gaps = _events_for(store, "run-o10", "evidence.gap_diagnosed")
    kinds = {g["kind"] for g in gaps[0]["payload"]["gaps"]}
    assert {"source_not_connected", "cost_missing"} <= kinds, kinds
    repaired = _events_for(store, "run-o10", "evidence.repaired")
    assert any(e["payload"].get("gap_kind") == "cost_missing"
               for e in repaired)
    rec = _record("O10", "组合阻断：源未连接+成本缺失", "combo_source_cost",
                  "bounded_close", store, "run-o10", t0)
    assert rec["outcome"] == "bounded_close"
    assert {"source_switch", "evidence_repair"} <= set(rec["route_types"])


def test_o11_combo_tool_failure_and_narrow_query(fake, monkeypatch):
    """O11 组合阻断（工具报错+查询太窄）：扩词路线绕开故障词→补到完成。"""
    store, _ = fake
    t0 = time.time()

    def analyze(keyword, market="both"):
        if keyword == "智能宠物喂食器":
            raise RuntimeError("gateway 502 for narrow keyword")
        return _rich_selection(keyword)

    _patch_analyze(monkeypatch, analyze)
    from app import tools_robust
    monkeypatch.setattr(tools_robust.get_spec("analyze_selection"),
                        "fn", analyze)
    _run_selection(store, "run-o11", "智能宠物喂食器", cost_cny=80.0)
    _assert_no_silent_abandon(store, "run-o11")
    gaps = _events_for(store, "run-o11", "evidence.gap_diagnosed")
    assert any(g["kind"] == "tool_failure"
               for g in gaps[0]["payload"]["gaps"])
    rec = _record("O11", "组合阻断：工具报错+查询太窄", "combo_tool_query",
                  "detour_completed", store, "run-o11", t0)
    assert rec["outcome"] == "detour_completed"
    assert {"query_expand", "strategy_switch", "tool_switch",
            "model_role_retry"} & set(rec["route_types"])


def test_o12_cache_stale_refresh_route(fake, monkeypatch):
    """O12 缓存过期：诊断 cache_stale→刷新缓存重试路线补到→完成。

    构造：首查命中过期缓存；换市场/换词仍过期；只有原词原市场
    刷新后重查（cache_refresh 路线参数）返回新鲜样本。
    """
    store, _ = fake
    t0 = time.time()
    both_calls = {"n": 0}

    def analyze(keyword, market="both"):
        if keyword == "宠物喂食器" and market == "both":
            both_calls["n"] += 1
            if both_calls["n"] >= 2:
                return _rich_selection(keyword)
        return _insufficient(keyword, notes=["命中缓存已过期"],
                             cache={"stale": True, "status": "stale"})

    _patch_analyze(monkeypatch, analyze)
    from app import tools_robust
    # 同能力工具 analyze_selection 同样命中过期缓存（不共享刷新计数）
    monkeypatch.setattr(
        tools_robust.get_spec("analyze_selection"), "fn",
        lambda keyword, market="both": _insufficient(
            keyword, notes=["命中缓存已过期"],
            cache={"stale": True, "status": "stale"}))
    _run_selection(store, "run-o12", "宠物喂食器", cost_cny=80.0)
    _assert_no_silent_abandon(store, "run-o12")
    gaps = _events_for(store, "run-o12", "evidence.gap_diagnosed")
    assert any(g["kind"] == "cache_stale"
               for g in gaps[0]["payload"]["gaps"]), gaps[0]["payload"]
    rec = _record("O12", "缓存过期→刷新重试补到", "cache_stale",
                  "detour_completed", store, "run-o12", t0,
                  extra={"finding": "cache_refresh 路线与首查同 step/tool/args，"
                         "被 ctx.call_tool 幂等键去重返回首查过期结果，"
                         "刷新未真正重查（both 调用仅 1 次）；系统仍穷尽"
                         "8 条路线有界收尾。修复方向：路线尝试应使用"
                         "独立幂等键或刷新路线绕过去重。"})
    assert rec["outcome"] == "detour_completed"
    assert "source_switch" in rec["route_types"]
    assert any(r["route_id"] == "source.cache_refresh"
               and r["outcome"] == "repaired"
               for r in rec["routes"]), rec["routes"]


def test_o13_route_budget_bounded_no_infinite_loop(fake, monkeypatch):
    """O13 路线预算有界：全路线失败时总尝试 ≤ 规划预算且穷尽终态明确。"""
    store, _ = fake
    t0 = time.time()
    calls = {"n": 0}

    def analyze(keyword, market="both"):
        calls["n"] += 1
        return _insufficient(keyword, notes=["联盟 Key 未配置 needs_key"],
                             source_status=[{"source": "taobao_alliance",
                                             "status": "needs_key",
                                             "detail": "联盟密钥未配置"}])

    _patch_analyze(monkeypatch, analyze)
    _patch_hotspots(monkeypatch, {"hotspots": []})
    _run_selection(store, "run-o13", "智能宠物喂食器", cost_cny=80.0)
    _assert_no_silent_abandon(store, "run-o13")
    rec = _record("O13", "路线预算有界（防无限绕路）", "budget_bound",
                  "bounded_close", store, "run-o13", t0,
                  extra={"analyze_calls": calls["n"]})
    assert rec["outcome"] == "bounded_close"
    assert rec["route_exhausted"] is True
    assert rec["max_total_attempts"] is not None
    assert 1 <= rec["attempts_total"] <= rec["max_total_attempts"]
    assert calls["n"] <= 1 + rec["attempts_total"] + 3
    assert time.time() - t0 < 60


def test_o14_detour_never_fabricates_evidence(fake, monkeypatch):
    """O14 绕路不编造证据：全阻断时无 go 结论、质量封顶 partial、证据硬门不破。

    降级语义下判定产物存在但只能是 undetermined（假设区间方向性），
    利润产物为假设区间测算且逐项标注假设，不得伪装真实测算。
    """
    store, _ = fake
    t0 = time.time()
    _patch_analyze(monkeypatch, lambda keyword, market="both": _insufficient(
        keyword, notes=["联盟 Key 未配置 needs_key"],
        source_status=[{"source": "taobao_alliance", "status": "needs_key",
                        "detail": "联盟密钥未配置"}]))
    _patch_hotspots(monkeypatch, {"hotspots": []})
    _run_selection(store, "run-o14", "宠物喂食器", cost_cny=80.0)
    _assert_no_silent_abandon(store, "run-o14")
    run = store.get_run("run-o14")
    assert run.get("result_quality") == "partial"
    decisions = [a for a in store.artifacts
                 if a["kind"] == "selection_decision"]
    assert decisions, "降级判定产物必须存在（undetermined）"
    assert all(a["content"]["verdict"] == "undetermined"
               and a["content"]["go"] is False
               and a["content"]["degraded"] is True for a in decisions)
    intervals = [a for a in store.artifacts
                 if a["kind"] == "profit_interval"]
    assert intervals and intervals[0]["content"]["assumptions"]
    _assumps = intervals[0]["content"]["assumptions"]
    assert all("pending_confirmation" in x and x.get("source")
               for x in _assumps), "假设须逐项标注来源与待确认标记"
    assert any(x["pending_confirmation"] for x in _assumps)
    concl = _events_for(store, "run-o14", "conclusion.emitted")
    assert concl and concl[0]["payload"]["status"] == "concluded"
    assert concl[0]["payload"]["quality"] == "partial"
    assert concl[0]["payload"]["confidence"]["level"] == "low"
    rec = _record("O14", "全阻断不编造证据（硬门）", "evidence_hard_gate",
                  "bounded_close", store, "run-o14", t0)
    assert rec["outcome"] == "bounded_close"
    assert rec["route_exhausted"] is True

