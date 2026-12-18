"""替代路线引擎（韧性轮线 1）测试：障碍任务集验证绕行成功率。

覆盖：
- 路线规划：五类路线（换数据源/换工具/换查询/换策略/换角色）
  + 证据修复路线齐全，每条带触发条件/预算/预期收益/成本，
  按收益/成本打分排序，已尝试签名不重复规划；
- 路线执行器：失败自动切换（route.switched/attempted 可见）、
  旧 evidence.repair_* 事件兼容、证据硬门（source+data_time+
  hash）拒绝不合格证据、工具诚实不可用不冒充证据、全局预算
  有界、穷尽发 route.exhausted 并产出带路线尝试的行动卡；
- 障碍集成：选品单路被堵（工具失败）→ 换工具绕行成功；
  市场单路被堵 → 换数据源绕行成功；全路被堵 → 穷尽有界收尾；
  通用任务单工具失败 → 路线补齐独立来源；
- 真实 PG 落库：route.* 事件经 agent_events 落库可重放，
  payload 满足事件契约字段。
"""
import threading
from datetime import datetime, timedelta, timezone

import pytest

from app import agent_supervisor as sup
from app.agent_routes import (
    ROUTE_EVIDENCE_REPAIR, ROUTE_KINDS, ROUTE_MODEL_ROLE_RETRY,
    ROUTE_QUERY_EXPAND, ROUTE_SOURCE_SWITCH, ROUTE_STRATEGY_SWITCH,
    ROUTE_TOOL_SWITCH, Route, RouteContext, RouteExecutor,
    build_exhausted_action_required, make_route_evidence, plan_routes,
    score_route, validate_evidence_gate)


# ---------------------------------------------------------------- 底座替身

class FakeStore:
    def __init__(self):
        self.runs, self.events, self.evidence, self.artifacts = {}, [], [], []
        self.approvals, self.checkpoints, self.tool_execs = {}, {}, {}
        self.budget_used, self.messages, self.steers = {}, [], []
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
               "budget": budget or {"max_steps": 20, "max_wall_seconds": 600,
                                    "max_credits": 5.0, "max_tool_calls": 80},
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

    def claim_tool_execution(self, idem_key, run_id, step_id, tool_name, args_hash):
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
    monkeypatch.setattr(sup, "STORE", store)
    monkeypatch.setattr(sup, "EVENTS", FakeEvents(store))
    monkeypatch.setattr(sup, "_llm_available_reason",
                        lambda run: "测试环境未配置 LLM")
    return store


def _events_for(store, run_id, type_=None):
    rows = [e for e in store.events if e["run_id"] == run_id]
    if type_ is not None:
        rows = [e for e in rows if e["type"] == type_]
    return rows


def _fake_selection_result():
    return {"keyword": "宠物喂食器", "data_status": "real",
            "selection_status": "ok", "data_time": "2026-12-16",
            "candidates": [{"name": "宠物喂食器 Pro", "verdict": "go",
                            "score": 82,
                            "provenance": {"priced_samples": 25,
                                           "price_median": 199.0,
                                           "cost_basis": "demo_estimate"}}]}


def _insufficient_selection(keyword, notes=None, source_status=None):
    return {"keyword": keyword, "data_status": "insufficient_data",
            "selection_status": "insufficient_data", "candidates": [],
            "data_notes": notes or ["带价样本不足"],
            "source_status": source_status or [],
            "missing_items": ["真实商品样本"]}


# ---------------------------------------------------------------- 路线规划

def _ctx(**kw):
    base = {"domain": "selection", "loop_kind": "B", "keyword": "智能宠物喂食器",
            "market": "both",
            "gaps": [{"kind": "query_too_narrow"}, {"kind": "cost_missing"}],
            "failed_tools": ["selection.analyze"], "has_candidates": True}
    base.update(kw)
    return RouteContext(**base)


def test_sorftime_route_arguments_are_object_and_errors_not_evidence():
    """回归（2026-12-17 审计）：Sorftime 路线 arguments 传裸关键词
    字符串会被判 invalid_arguments，且该错误结果曾被当证据入账。
    路线参数须为对象；错误状态值不得冒充证据。"""
    from app.agent_routes import _is_unavailable_value
    routes = plan_routes(_ctx())
    srt = [r for r in routes if r.route_id == "tool.sorftime"]
    assert srt, "Sorftime 路线应被规划"
    args = srt[0].action.get("args") or {}
    assert isinstance(args.get("arguments"), dict), args
    assert _is_unavailable_value({"status": "invalid_arguments"})
    assert _is_unavailable_value({"status": "needs_key"})
    assert not _is_unavailable_value({"status": "ok", "items": [1]})


def test_plan_routes_covers_all_kinds_with_budgets_and_scores():
    routes = plan_routes(_ctx())
    kinds = {r.kind for r in routes}
    assert kinds == set(ROUTE_KINDS), kinds
    for r in routes:
        assert r.max_attempts >= 1 and r.time_budget_s > 0
        assert 0 < r.expected_gain <= 1
        assert r.cost_tool_calls >= 1
        assert r.human_summary
        assert r.score >= 0.08
    scores = [r.score for r in routes]
    assert scores == sorted(scores, reverse=True)
    # 成本填充路线（evidence_repair 作为路线类型）存在且收益高
    cost = next(r for r in routes if r.kind == ROUTE_EVIDENCE_REPAIR)
    assert cost.repair_action == "merchant_memory_or_default_cost"
    # 换数据源含国内（公开抽取链路）与跨境市场路线
    sources = [r for r in routes if r.kind == ROUTE_SOURCE_SWITCH]
    assert any("domestic" in r.route_id for r in sources)
    assert any("cross_border" in r.route_id for r in sources)
    assert any(r.route_id == "source.precedent" for r in sources)
    # 换查询策略覆盖同义词/类目/品牌/长尾
    strategies = {(r.action.get("args") or {}).get("keyword")
                  for r in routes if r.kind == ROUTE_QUERY_EXPAND}
    assert strategies
    # 换策略与换角色路线存在
    assert any(r.kind == ROUTE_STRATEGY_SWITCH for r in routes)
    assert any(r.kind == ROUTE_MODEL_ROLE_RETRY for r in routes)
    assert any(r.kind == ROUTE_TOOL_SWITCH for r in routes)


def test_plan_routes_skips_attempted_signatures_and_scores_trigger_match():
    ctx = _ctx()
    routes = plan_routes(ctx)
    first = routes[0]
    ctx2 = _ctx(attempted_signatures={first.signature})
    routes2 = plan_routes(ctx2)
    assert first.route_id not in {r.route_id for r in routes2}
    # 触发缺因命中的路线得分高于未命中的同收益路线
    hit = Route(route_id="x.hit", kind=ROUTE_SOURCE_SWITCH, title="t",
                action={"type": "tool", "tool": "t", "args": {}},
                trigger_gaps=("query_too_narrow",), expected_gain=0.5)
    miss = Route(route_id="x.miss", kind=ROUTE_SOURCE_SWITCH, title="t",
                 action={"type": "tool", "tool": "t", "args": {}},
                 trigger_gaps=("cache_stale",), expected_gain=0.5)
    assert score_route(hit, ctx) > score_route(miss, ctx)


def test_query_expansion_plan_strategies():
    from app.agent_evidence_repair import (expansion_variants,
                                           query_expansion_plan,
                                           repair_route_plan)
    plan = query_expansion_plan("智能宠物喂食器")
    strategies = {p["strategy"] for p in plan}
    # 同义词「宠物喂食器」与去窄核心词重合时去重（不重复成路）
    assert {"core", "category", "brand", "longtail"} <= strategies
    assert plan[0]["variant"] == "宠物喂食器"
    syn_plan = query_expansion_plan("喂食器")
    assert any(p["strategy"] == "synonym" and p["variant"] == "宠物喂食器"
               for p in syn_plan)
    assert expansion_variants("智能宠物喂食器")[0] == "宠物喂食器"
    routes = repair_route_plan([{"kind": "query_too_narrow"}],
                               keyword="智能宠物喂食器")
    assert routes and all(hasattr(r, "score") for r in routes)


def test_tool_routing_metadata_registered():
    from app import tools_robust
    spec = tools_robust.get_spec("selection.analyze")
    assert spec.capability == "selection_price"
    assert spec.source_kind == "alliance"
    assert "analyze_selection" in spec.fallback_tools
    assert spec.evidence_gain > 0
    assert "analyze_selection" in tools_robust.same_capability_tools(
        "selection.analyze")
    listed = {s["name"]: s for s in tools_robust.list_specs()}
    assert listed["search_hotspots"]["source_kind"] == "hotspot"
    assert listed["search_hotspots"]["capability"] == "demand_trend"


def test_route_event_contract_fields():
    from app.agent_events import EVENT_CONTRACT_ALL, ROUTE_EVENT_TYPES
    assert ROUTE_EVENT_TYPES == {"route.planned", "route.switched",
                                 "route.attempted", "route.exhausted"}
    for etype in ROUTE_EVENT_TYPES:
        assert etype in EVENT_CONTRACT_ALL
    assert EVENT_CONTRACT_ALL["route.switched"] == [
        "from_route", "to_route", "reason", "human_summary"]
    assert "outcome" in EVENT_CONTRACT_ALL["route.attempted"]
    assert "routes_tried" in EVENT_CONTRACT_ALL["route.exhausted"]


# ---------------------------------------------------------------- 路线执行器

class _Res:
    def __init__(self, ok, value=None, error=""):
        self.ok, self.value, self.error = ok, value, error


def _executor(events, added, sufficient_after, **kw):
    state = {"n": 0}

    def check():
        return state["n"] >= sufficient_after, [{"item": "真实证据"}]

    def add(step_id, ev):
        state["n"] += 1
        added.append(ev)
        return f"ev-{state['n']}"

    return RouteExecutor(
        emit=lambda et, p: events.append((et, p)),
        call_tool=kw.pop("call_tool"), add_evidence=add,
        check_sufficient=check, **kw), state


def _tool_route(rid, tool, gain=0.5):
    return Route(route_id=rid, kind=ROUTE_SOURCE_SWITCH, title=f"路线{rid}",
                 action={"type": "tool", "tool": tool, "args": {},
                         "agent": "Supervisor"},
                 trigger_gaps=("tool_failure",), expected_gain=gain,
                 human_summary=f"切换到{rid}", score=gain)


def test_executor_switches_after_failure_and_stops_when_sufficient():
    events, added = [], []

    def call_tool(step_id, tool, args, agent):
        if tool == "bad_tool":
            return _Res(False, error="boom")
        return _Res(True, {"items": [1], "data_time": "2026-12-16"})

    ex, _ = _executor(events, added, sufficient_after=1, call_tool=call_tool)
    routes = [_tool_route("r1", "bad_tool", 0.9),
              _tool_route("r2", "good_tool", 0.8),
              _tool_route("r3", "good_tool", 0.7)]
    out = ex.run(routes, _ctx(gaps=[{"kind": "tool_failure"}]))
    assert out["sufficient"] and not out["exhausted"]
    assert out["routes_tried"] == ["r1", "r2"]  # 补齐即停，不浪费 r3
    types = [et for et, _ in events]
    assert types[0] == "route.planned"
    switched = [p for et, p in events if et == "route.switched"]
    assert switched[0]["from_route"] == "primary"
    assert switched[0]["to_route"] == "r1"
    assert switched[1]["from_route"] == "r1"
    assert switched[1]["to_route"] == "r2"
    assert all(p["reason"] and p["human_summary"] for p in switched)
    attempted = [p for et, p in events if et == "route.attempted"]
    assert [p["outcome"] for p in attempted] == ["failed", "repaired"]
    # 旧修复事件兼容：repair_attempted 两次、repaired 一次
    assert types.count("evidence.repair_attempted") == 2
    assert types.count("evidence.repaired") == 1
    # 入账证据带硬门三要素
    assert added and validate_evidence_gate(added[0])[0]


def test_executor_exhaustion_emits_event_and_bounded_card():
    events, added = [], []
    ex, _ = _executor(events, added, sufficient_after=99,
                      call_tool=lambda *a: _Res(False, error="down"),
                      max_total_attempts=2)
    routes = [_tool_route(f"r{i}", "bad_tool", 0.9 - i * 0.1)
              for i in range(4)]
    ctx = _ctx(gaps=[{"kind": "source_not_connected"}])
    out = ex.run(routes, ctx)
    assert out["exhausted"] and out["attempts_total"] == 2  # 全局预算有界
    exhausted = [p for et, p in events if et == "route.exhausted"]
    assert exhausted and exhausted[0]["attempts_total"] == 2
    card = build_exhausted_action_required(
        [{"kind": "source_not_connected", "why": "源未连接"}],
        out, [{"item": "真实价格样本"}])
    assert card["routes_exhausted"] is True
    assert len(card["route_attempts"]) == 2
    assert card["recommended_value"] == "bounded_conclusion"
    assert card["repair_attempts"]


def test_executor_evidence_gate_and_unavailable_honesty():
    events, added = [], []

    def call_tool(step_id, tool, args, agent):
        if tool == "needs_key_tool":
            return _Res(True, {"status": "needs_key"})
        return _Res(True, {"items": []})

    def bad_evidence(route, res):
        return {"source": "x", "summary": "缺 hash 与时间"}  # 硬门不合格

    ex, _ = _executor(events, added, sufficient_after=99,
                      call_tool=call_tool, on_tool_result=bad_evidence)
    out = ex.run([_tool_route("r1", "needs_key_tool", 0.9),
                  _tool_route("r2", "other_tool", 0.8)], _ctx())
    outcomes = [a["outcome"] for a in out["attempts"]]
    assert outcomes == ["unavailable", "evidence_rejected"]
    assert added == []  # 不合格证据绝不入账
    ok, reason = validate_evidence_gate(
        make_route_evidence("t", {"a": 1}))
    assert ok, reason


# ------------------------------------------------ 抽取路线 outcome 真实性
# 审计 §6.3 第 3 项：公开网页抽取须真实执行并产出带价条目才记
# evidence_added；验证码墙记 extraction_failed 入缺口清单，不虚报。

def _captcha_selection(keyword):
    return _insufficient_selection(
        keyword, notes=["crawl4ai-web 公开路线受限（captcha_wall），不绕过站点规则"],
        source_status=[{"source": "crawl4ai-web", "status": "captcha_wall",
                        "items": 0, "detail": "页面疑似验证码/人机验证墙"}])


def test_extraction_captcha_wall_records_extraction_failed():
    events, added = [], []
    ex, _ = _executor(
        events, added, sufficient_after=99,
        call_tool=lambda *a: _Res(True, _captcha_selection("宠物喂食器")))
    out = ex.run([_tool_route("source.market_domestic", "selection.analyze", 0.9)],
                 _ctx(gaps=[{"kind": "extraction_failed"}]))
    assert [a["outcome"] for a in out["attempts"]] == ["extraction_failed"]
    assert added == []  # 抽取失败载荷绝不包装成证据入账
    assert out["evidence_ids"] == []
    attempted = [p for et, p in events if et == "route.attempted"]
    assert attempted[0]["outcome"] == "extraction_failed"
    assert "抽取失败" in attempted[0]["human_summary"]
    assert "缺口清单" in attempted[0]["human_summary"]
    assert not [p for et, p in events if et == "evidence.repaired"]
    # 缺口清单（行动卡已尝试路线）如实记 extraction_failed
    card = build_exhausted_action_required(
        [{"kind": "extraction_failed", "why": "公开页抽取失败"}],
        out, [{"item": "真实价格样本"}])
    assert card["route_attempts"][0]["outcome"] == "extraction_failed"


def test_extraction_priced_items_record_evidence_added():
    events, added = [], []
    ex, _ = _executor(
        events, added, sufficient_after=99,
        call_tool=lambda *a: _Res(True, _fake_selection_result()))
    out = ex.run([_tool_route("source.market_domestic", "selection.analyze", 0.9)],
                 _ctx(gaps=[{"kind": "extraction_failed"}]))
    assert [a["outcome"] for a in out["attempts"]] == ["evidence_added"]
    assert added and validate_evidence_gate(added[0])[0]


def test_extraction_wall_with_priced_from_other_source_still_counts():
    """抽取源被墙但同链路其他源产出带价条目：带价条目真实存在，
    记 evidence_added（墙不掩盖真实收益，收益不掩盖墙的留痕）。"""
    events, added = [], []
    value = _fake_selection_result()
    value["source_status"] = [
        {"source": "crawl4ai-web", "status": "captcha_wall", "items": 0},
        {"source": "gh-suning-price", "status": "ok", "items": 3}]
    ex, _ = _executor(events, added, sufficient_after=99,
                      call_tool=lambda *a: _Res(True, value))
    out = ex.run([_tool_route("source.market_domestic", "selection.analyze", 0.9)],
                 _ctx(gaps=[{"kind": "extraction_failed"}]))
    assert [a["outcome"] for a in out["attempts"]] == ["evidence_added"]
    assert added


def test_selection_no_priced_no_wall_records_not_found():
    events, added = [], []
    ex, _ = _executor(
        events, added, sufficient_after=99,
        call_tool=lambda *a: _Res(True, _insufficient_selection("宠物喂食器")))
    out = ex.run([_tool_route("source.market_domestic", "selection.analyze", 0.9)],
                 _ctx(gaps=[{"kind": "query_too_narrow"}]))
    assert [a["outcome"] for a in out["attempts"]] == ["not_found"]
    assert added == []


def test_decompose_captcha_wall_records_extraction_failed():
    events, added = [], []
    ex, _ = _executor(
        events, added, sufficient_after=99,
        call_tool=lambda *a: _Res(True, _captcha_selection("喂食器")))
    route = Route(route_id="strategy.decompose", kind=ROUTE_STRATEGY_SWITCH,
                  title="子任务分解探路",
                  action={"type": "decompose", "subterms": ["喂食器"],
                          "market": "domestic", "agent": "Selector"},
                  trigger_gaps=("query_too_narrow",), expected_gain=0.6,
                  human_summary="子词探路", score=0.6)
    out = ex.run([route], _ctx(gaps=[{"kind": "query_too_narrow"}]))
    assert [a["outcome"] for a in out["attempts"]] == ["extraction_failed"]
    assert added == []


def test_extraction_failure_detection_units():
    from app.agent_routes import _extraction_failure_reason, _priced_evidence_count
    assert _extraction_failure_reason(_captcha_selection("x")) == \
        "crawl4ai-web:captcha_wall"
    assert _extraction_failure_reason(
        {"error": "crawl4ai-web: 页面疑似验证码/人机验证墙"}) == "captcha_wall"
    assert _extraction_failure_reason(
        {"source_status": [{"source": "s", "status": "login_wall"}]}) == \
        "s:login_wall"
    assert _extraction_failure_reason(_fake_selection_result()) == ""
    assert _extraction_failure_reason(None) == ""
    assert _priced_evidence_count(_fake_selection_result()) == 1
    assert _priced_evidence_count({"priced_count": 7}) == 7
    assert _priced_evidence_count({"items": [{"price_cny": 9.9}, {}]}) == 1
    assert _priced_evidence_count(_insufficient_selection("x")) == 0
    assert _priced_evidence_count(None) == 0


# ---------------------------------------------------------------- 障碍集成

def test_obstacle_tool_failure_detours_via_tool_switch(fake, monkeypatch):
    """障碍：selection.analyze 工具故障 → 换同能力工具绕行成功。"""
    from app import tools_robust

    def boom(keyword, market="both"):
        raise RuntimeError("upstream down")

    monkeypatch.setattr(tools_robust.get_spec("selection.analyze"),
                        "fn", boom)
    monkeypatch.setattr(
        tools_robust.get_spec("analyze_selection"), "fn",
        lambda keyword, market="both": _fake_selection_result())
    monkeypatch.setattr(
        tools_robust.get_spec("search_hotspots"), "fn",
        lambda market="all", limit=5: {"hotspots": [{"term": "宠物"}]})
    fake.create_run("run-route-tool", "判断宠物喂食器是否适合进入",
                    context={"domain": "selection",
                             "selection": {"keyword": "宠物喂食器",
                                           "cost_cny": 80.0}})
    sup.execute_run("run-route-tool")
    run = fake.get_run("run-route-tool")
    assert run["status"] == "waiting_approval", run
    switched = _events_for(fake, "run-route-tool", "route.switched")
    assert switched, "路线切换必须可见"
    assert any(p["payload"]["to_route"] == "tool.analyze_selection"
               for p in switched)
    attempted = _events_for(fake, "run-route-tool", "route.attempted")
    assert any(p["payload"]["outcome"] == "repaired" for p in attempted)
    # 降级路径先产 undetermined 判定，绕路补齐后全量重跑产新判定，
    # 取最新一份断言绕路标记
    decision = [a for a in fake.artifacts
                if a["kind"] == "selection_decision"][-1]
    assert decision["content"]["basis"]["via_route_detour"] is True
    assert not _events_for(fake, "run-route-tool", "route.exhausted")


def test_obstacle_market_blocked_detours_via_source_switch(fake, monkeypatch):
    """障碍：both/domestic 市场无样本 → 换跨境数据源绕行成功。"""
    from app import tools_robust

    def analyze(keyword, market="both"):
        if market == "cross_border":
            return _fake_selection_result()
        return _insufficient_selection(keyword)

    monkeypatch.setattr(tools_robust.get_spec("selection.analyze"),
                        "fn", analyze)
    monkeypatch.setattr(
        tools_robust.get_spec("search_hotspots"), "fn",
        lambda market="all", limit=5: {"hotspots": [{"term": "宠物"}]})
    fake.create_run("run-route-src", "判断宠物喂食器是否适合进入",
                    context={"domain": "selection",
                             "selection": {"keyword": "宠物喂食器",
                                           "cost_cny": 80.0}})
    sup.execute_run("run-route-src")
    run = fake.get_run("run-route-src")
    assert run["status"] == "waiting_approval", run
    switched = _events_for(fake, "run-route-src", "route.switched")
    assert any("cross_border" in p["payload"]["to_route"] for p in switched)
    # 旧修复事件仍在（向后兼容）
    assert _events_for(fake, "run-route-src", "evidence.repair_attempted")


def test_obstacle_all_routes_blocked_exhausts_with_action_card(fake,
                                                               monkeypatch):
    """障碍：全部路线被堵 → route.exhausted + 行动卡有界收尾。"""
    from app import tools_robust

    def analyze(keyword, market="both"):
        return _insufficient_selection(
            keyword, notes=["联盟 Key 未配置 needs_key"],
            source_status=[{"source": "taobao_alliance",
                            "status": "needs_key", "detail": "未配置"}])

    monkeypatch.setattr(tools_robust.get_spec("selection.analyze"),
                        "fn", analyze)
    monkeypatch.setattr(tools_robust.get_spec("analyze_selection"),
                        "fn", analyze)
    monkeypatch.setattr(
        tools_robust.get_spec("search_hotspots"), "fn",
        lambda market="all", limit=5: {"hotspots": [{"term": "宠物"}]})
    fake.create_run("run-route-x", "判断宠物喂食器是否适合进入",
                    context={"domain": "selection",
                             "selection": {"keyword": "宠物喂食器",
                                           "cost_cny": 80.0}})
    sup.execute_run("run-route-x")
    run = fake.get_run("run-route-x")
    assert run["status"] == "completed", run
    # degraded-step-execution 规格：手段穷尽后以 partial 收尾
    # （profit 步假设区间降级产物 + 缺口清单），不再整单拒绝
    assert run.get("result_quality") == "partial"
    exhausted = _events_for(fake, "run-route-x", "route.exhausted")
    assert exhausted, "穷尽必须发 route.exhausted"
    assert exhausted[0]["payload"]["attempts_total"] >= 3
    assert exhausted[0]["payload"]["routes_tried"]
    cards = _events_for(fake, "run-route-x", "evidence.action_required")
    assert len(cards) == 1
    card = cards[0]["payload"]
    assert card["recommended_value"] == "bounded_conclusion"
    # 行动卡已尝试清单含路线尝试（route_id 可见）
    assert any(a.get("route_id") for a in card["repair_attempts"])
    concl = _events_for(fake, "run-route-x", "conclusion.emitted")
    # 降级结论真实产出（concluded/partial），不再以 blocked 整单拒绝
    assert concl and concl[0]["payload"]["status"] == "concluded"
    assert concl[0]["payload"]["verdict"] == "partial"


def test_obstacle_generic_tool_failure_route_completes_sources(fake,
                                                               monkeypatch):
    """障碍：通用任务热点工具失败 → 路线补齐第二独立来源。"""
    from app import tools_robust

    def boom(market="all", limit=5):
        raise RuntimeError("hotspot down")

    monkeypatch.setattr(tools_robust.get_spec("search_hotspots"),
                        "fn", boom)
    fake.create_run("run-route-gen", "汇总当前经营情况并给出结论",
                    context={"domain": "general"})
    sup.execute_run("run-route-gen")
    run = fake.get_run("run-route-gen")
    assert run["status"] == "completed", run
    switched = _events_for(fake, "run-route-gen", "route.switched")
    assert switched, "通用路径路线切换必须可见"
    attempted = _events_for(fake, "run-route-gen", "route.attempted")
    assert any(p["payload"]["outcome"] in ("repaired", "evidence_added")
               for p in attempted)
    sources = {e.get("source") for e in fake.evidence}
    assert len(sources - {"case_precedent"}) >= 2, sources


# ---------------------------------------------------------------- 真实 PG

def test_route_events_persist_in_real_db(client):
    """真实库（PG 模式下为 cp-postgres）：route.* 事件落库可重放，
    payload 满足契约字段（from/to/reason/human_summary 等）。"""
    from app import agent_events, agent_run_store as store
    from app.agent_dto import CreateTaskRequest
    from app.agent_events import EVENT_CONTRACT_ALL
    req = CreateTaskRequest(instruction="路线事件落库验证",
                            context={"domain": "general"})
    _task_id, run_id = store.create_task_run("admin", req)
    events, added = [], []

    def call_tool(step_id, tool, args, agent):
        if tool == "bad_tool":
            return _Res(False, error="down")
        return _Res(True, {"items": [1], "data_time": "2026-12-16"})

    state = {"n": 0}

    def add(step_id, ev):
        state["n"] += 1
        return store.add_evidence(run_id, ev)

    ex = RouteExecutor(
        emit=lambda et, p: agent_events.emit(run_id, et, p,
                                             step_id="route",
                                             agent_role="Supervisor"),
        call_tool=call_tool, add_evidence=add,
        check_sufficient=lambda: (state["n"] >= 1, []),
        step_id="route")
    out = ex.run([_tool_route("r1", "bad_tool", 0.9),
                  _tool_route("r2", "good_tool", 0.8)], _ctx())
    assert out["sufficient"]
    rows = agent_events.list_events(run_id, limit=100)
    by_type = {}
    for row in rows:
        by_type.setdefault(row["type"], []).append(row)
    for etype in ("route.planned", "route.switched", "route.attempted"):
        assert etype in by_type, etype
        for field in EVENT_CONTRACT_ALL[etype]:
            assert field in by_type[etype][0]["payload"], (etype, field)
    ev_rows = store.list_evidence(run_id) \
        if hasattr(store, "list_evidence") else []
    if ev_rows:
        assert all(e.get("source") and e.get("content_hash")
                   for e in ev_rows)
