"""Agent 丝滑度改造（后端事件管线）专项测试。

覆盖（docs/agent-smoothness-plan.md 后端 1-6 / S1/S3/S4/S5/S6/S12）：
- 事件总线 publish→订阅即时收到、溢出丢弃最旧并标记；
- SSE 无名帧（id+data，type 在 JSON 内）+ 总线即时推送（非 10s 对账）；
- 事件契约新类型字段完备 + item_id 关联补齐；
- 规划里程碑顺序与骨架预览（plan.preview 在 plan.created 之前，
  规则路径不发 preview）；plan.step_added 在 plan.created 之前；
- emit_llm_stream 心跳 4s + phase 真实化；
- 长工具 tool.progress ticker 发出且 seq 不晚于 tool.completed；
- conclusion.delta 逐 claim 且在 conclusion.emitted 之前；
- 网关重试 tool.retry 可见；
- 只读路线并行探针首成胜出（其余 cancelled_superseded）。
"""
import asyncio
import json
import threading
import time

import pytest

from app import agent_coordinator, agent_event_bus, agent_events
from app import agent_run_store as store
from app import agent_supervisor as sup


@pytest.fixture()
def no_dispatch(monkeypatch):
    """派发只登记不真正执行 supervisor（与 test_agent_runs_core 同口径）。"""
    calls = []

    def fake_run_execution(run_id, attempt_id="", fencing_token=None):
        calls.append((run_id, attempt_id))

    monkeypatch.setattr(agent_coordinator, "run_execution",
                        fake_run_execution)
    return calls


def _create_run(client, instruction="检查发货异常生成方案"):
    r = client.post("/api/agent/tasks", json={"trigger_source": "page", "instruction": instruction})
    assert r.status_code == 202, r.text
    return r.json()["run_id"]


def _types(run_id):
    return [e["type"] for e in agent_events.list_events(run_id, limit=500)]


# ---------------------------------------------------------------- 事件总线

def test_event_bus_publish_subscribe_and_overflow():
    async def main():
        agent_event_bus.register_loop(asyncio.get_running_loop())
        q = agent_event_bus.subscribe("run-bus-1")
        try:
            # 跨线程 publish → 订阅队列即时收到
            t0 = time.monotonic()
            threading.Thread(
                target=lambda: agent_event_bus.publish(
                    {"run_id": "run-bus-1", "seq": 1,
                     "type": "tool.completed", "payload": {}}),
                daemon=True).start()
            ev = await asyncio.wait_for(q.get(), timeout=2.0)
            assert ev["seq"] == 1 and ev["type"] == "tool.completed"
            assert time.monotonic() - t0 < 1.0  # 宽松延迟断言（总线即时）
            # 溢出：有界 512，丢弃最旧并置 overflow 标记
            for i in range(2, 602):
                agent_event_bus._deliver(
                    {"run_id": "run-bus-1", "seq": i, "type": "x",
                     "payload": {}})
            assert q.qsize() == 512
            first = q.get_nowait()
            assert first["seq"] == 602 - 512  # 最旧被丢弃，保最新
            assert agent_event_bus.pop_overflow(q) is True
            assert agent_event_bus.pop_overflow(q) is False
        finally:
            agent_event_bus.unsubscribe("run-bus-1", q)
        assert "run-bus-1" not in agent_event_bus._subscribers

    asyncio.run(main())


def test_event_bus_publish_without_loop_is_silent():
    # 无订阅者/无 loop 时 publish 静默跳过（事件已落库可重放）
    agent_event_bus.publish({"run_id": "run-none", "seq": 1, "type": "x"})
    agent_event_bus.publish({})
    agent_event_bus.publish(None)


# ---------------------------------------------------------------- SSE 帧

def test_sse_unnamed_frames_replay(client, no_dispatch):
    run_id = _create_run(client)
    agent_events.emit(run_id, "plan.created", {"plan_version": 1})
    agent_events.emit(run_id, "tool.completed", {"tool": "orders.query"})
    resp = client.get(f"/api/agent/runs/{run_id}/events",
                      params={"after_seq": 1, "once": 1})
    assert resp.status_code == 200, resp.text
    assert "event:" not in resp.text  # 无名帧：无 event: 行
    frames = [f for f in resp.text.split("\n\n") if f.strip()]
    assert frames, resp.text
    for frame in frames:
        lines = frame.strip().splitlines()
        assert lines[0].startswith("id: "), frame
        assert lines[1].startswith("data: "), frame
        ev = json.loads(lines[1][6:])
        assert ev["seq"] == int(lines[0][4:])
        assert ev["type"]  # type 在 JSON 内
    types = [json.loads(f.strip().splitlines()[1][6:])["type"]
             for f in frames]
    assert "plan.created" in types and "tool.completed" in types


def test_sse_live_push_via_bus(client, no_dispatch):
    """已连接订阅者在总线推送下即时收到新事件（远小于 10s 对账周期）。"""
    run_id = _create_run(client)
    lines_q = []

    def reader():
        with client.stream("GET", f"/api/agent/runs/{run_id}/events") as resp:
            assert resp.status_code == 200
            for line in resp.iter_lines():
                lines_q.append(line)

    t = threading.Thread(target=reader, daemon=True)
    t.start()
    time.sleep(0.6)  # 等订阅建立并完成重放
    t0 = time.monotonic()
    agent_events.emit(run_id, "tool.completed",
                      {"tool": "orders.query", "tool_call_id": "tc-live"})
    deadline = t0 + 4.0
    arrived = None
    while time.monotonic() < deadline:
        if any('"type": "tool.completed"' in ln for ln in lines_q):
            arrived = time.monotonic()
            break
        time.sleep(0.02)
    assert arrived is not None, f"未收到推送: {lines_q[-5:]}"
    assert arrived - t0 < 2.0  # 总线即时（对账兜底是 10s）
    assert not any(ln.startswith("event:") for ln in lines_q)
    # 终态后流自动关闭
    store.transition(run_id, "planning")
    store.transition(run_id, "running")
    store.transition(run_id, "completed", result_quality="verified")
    t.join(timeout=10)
    assert not t.is_alive(), "终态后 SSE 未关闭"


# ---------------------------------------------------------------- 事件契约

def test_smoothness_event_contracts_and_item_id(client, no_dispatch):
    from app.agent_events import EVENT_CONTRACT_ALL, SMOOTHNESS_EVENT_CONTRACT
    run_id = _create_run(client)
    agent_events.emit(run_id, "plan.phase",
                      {"phase": "model_calling", "label": "模型规划中",
                       "elapsed_s": 1.2,
                       "stage_summary": "已读取 0 条证据，正在调用模型规划"})
    agent_events.emit(run_id, "plan.preview",
                      {"steps": [{"step_id": "s1", "title": "研究",
                                  "agent_role": "Selector"}],
                       "draft": True, "note": "规划草稿，正式计划生成中"})
    agent_events.emit(run_id, "plan.step_added",
                      {"index": 1, "total": 1,
                       "step": {"step_id": "s1", "title": "研究",
                                "agent_role": "Selector"}})
    agent_events.emit(run_id, "conclusion.delta",
                      {"section_index": 1, "claim_text": "产物 report",
                       "evidence_ids": ["ev-1"], "section_kind": "claim",
                       "claim": {"text": "产物 report",
                                 "evidence_ids": ["ev-1"], "level": "high",
                                 "level_basis": ["多源证据支撑"]},
                       "items": []})
    agent_events.emit(run_id, "tool.progress",
                      {"tool": "selection.analyze", "tool_call_id": "tc-1",
                       "phase": "running", "elapsed_s": 2.0,
                       "progress_label": "执行中 · 已用 2s"})
    agent_events.emit(run_id, "tool.retry",
                      {"tool": "selection.analyze", "tool_call_id": "tc-1",
                       "attempt": 2, "reason": "timeout", "backoff_ms": 100})
    agent_events.emit(run_id, "tool.started",
                      {"tool": "selection.analyze", "tool_call_id": "tc-9",
                       "args_summary": "keyword=宠物", "args_keys": ["keyword"]})
    agent_events.emit(run_id, "plan.created",
                      {"rationale": "r", "execution_mode": "rule",
                       "execution_mode_reason": "未配置 LLM"})
    agent_events.emit(run_id, "conclusion.emitted",
                      {"status": "concluded", "verdict": "verified",
                       "execution_mode": "rule", "evidence_ids": ["ev-1"],
                       "missing": [], "quality": "verified",
                       "confidence": {"level": "high",
                                      "basis": ["证据完整"]},
                       "claims": [{"text": "产物 report",
                                   "evidence_ids": ["ev-1"],
                                   "level": "high",
                                   "level_basis": ["多源证据支撑"]}],
                       "receipt": {"conclusion": {"claims": [], "gaps": [],
                                                  "risks": []},
                                   "confidence": {"level": "high",
                                                  "basis": []},
                                   "gaps": [],
                                   "touchpoints": {"input": 0,
                                                   "approval": 0,
                                                   "auto_filled": 0}}})
    evs = {e["type"]: e["payload"]
           for e in agent_events.list_events(run_id, limit=100)}
    for etype, fields in SMOOTHNESS_EVENT_CONTRACT.items():
        assert etype in evs, etype
        for f in fields:
            assert f in evs[etype], f"{etype} 缺字段 {f}"
    # item_id 关联：工具复用 tool_call_id，计划/结论按 run 派生
    assert evs["tool.started"]["item_id"] == "tc-9"
    assert evs["tool.progress"]["item_id"] == "tc-1"
    assert evs["plan.created"]["item_id"] == f"plan_{run_id}"
    assert evs["plan.preview"]["item_id"] == f"plan_{run_id}"
    assert evs["conclusion.emitted"]["item_id"] == f"conclusion_{run_id}"
    assert evs["conclusion.delta"]["item_id"] == f"conclusion_{run_id}"
    for etype in ("tool.started", "plan.created", "conclusion.emitted"):
        for f in EVENT_CONTRACT_ALL[etype]:
            assert f in evs[etype], f"{etype} 缺字段 {f}"


# ---------------------------------------------------------------- 规划里程碑

class _FakeLLMClient:
    enabled = True

    def __init__(self, plan_dict):
        self._plan_dict = plan_dict
        self.usage = {}

    def chat_stream(self, messages, run_id=None, cancel_token=None):
        yield {"type": "final", "content": json.dumps(self._plan_dict),
               "tool_calls": [], "streaming": False,
               "first_token_latency_ms": 10}

    def _parse_json_text(self, text):
        return json.loads(text)


def test_plan_milestones_and_preview_llm_path(client, no_dispatch,
                                              monkeypatch):
    run_id = _create_run(client, "宠物喂食器选品建议")
    run = store.get_run(run_id)
    plan_dict = sup._rule_plan(run).model_dump(mode="json")
    monkeypatch.setattr(sup, "_role_client",
                        lambda role: _FakeLLMClient(plan_dict))
    plan = sup.build_plan(run)
    assert plan.steps
    evs = agent_events.list_events(run_id, limit=200)
    phases = [e["payload"]["phase"] for e in evs
              if e["type"] == "plan.phase"]
    assert phases == ["context_ready", "model_calling",
                      "response_received", "validating", "plan_ready"], phases
    for e in evs:
        if e["type"] == "plan.phase":
            assert e["payload"]["label"] and "elapsed_s" in e["payload"]
            assert e["payload"]["item_id"] == f"plan_{run_id}"
    types = [e["type"] for e in evs]
    preview = next(e for e in evs if e["type"] == "plan.preview")
    assert preview["payload"]["draft"] is True
    assert "规划草稿" in preview["payload"]["note"]
    assert preview["payload"]["steps"]
    for s in preview["payload"]["steps"]:
        assert s["step_id"] and s["title"] and s["agent_role"]
    # 预览在 model_calling 之前上屏（LLM 调用发出前）
    mc_seq = next(e["seq"] for e in evs
                  if e["type"] == "plan.phase"
                  and e["payload"]["phase"] == "model_calling")
    assert preview["seq"] < mc_seq
    assert types.index("plan.preview") < types.index("plan.phase") + 10


def test_plan_milestones_rule_path_no_preview(client, no_dispatch,
                                              monkeypatch):
    class _Disabled:
        enabled = False
        usage = {}

    monkeypatch.setattr(sup, "_role_client", lambda role: _Disabled())
    run_id = _create_run(client, "宠物喂食器选品建议")
    run = store.get_run(run_id)
    plan = sup.build_plan(run)
    assert (plan.scope or {}).get("execution_mode") == "rule"
    evs = agent_events.list_events(run_id, limit=200)
    phases = [e["payload"]["phase"] for e in evs
              if e["type"] == "plan.phase"]
    assert phases == ["context_ready", "plan_ready"], phases
    assert "plan.preview" not in [e["type"] for e in evs]


def test_plan_step_added_before_plan_created(client, no_dispatch):
    run_id = _create_run(client, "宠物喂食器选品建议")
    store.transition(run_id, "planning")
    run = store.get_run(run_id)
    plan = sup._rule_plan(run)
    sup._emit_plan_steps(run_id, plan)
    store.set_plan(run_id, plan.model_dump(mode="json"),
                   expected_version=int(run["version"]))
    evs = agent_events.list_events(run_id, limit=200)
    added = [e for e in evs if e["type"] == "plan.step_added"]
    created = next(e for e in evs if e["type"] == "plan.created")
    assert len(added) == len(plan.steps)
    assert all(e["seq"] < created["seq"] for e in added)
    assert [e["payload"]["index"] for e in added] == list(
        range(1, len(plan.steps) + 1))
    assert all(e["payload"]["total"] == len(plan.steps) for e in added)
    assert created["payload"]["item_id"] == f"plan_{run_id}"


# ---------------------------------------------------------------- LLM 心跳

def test_emit_llm_stream_heartbeat_phase(client, no_dispatch):
    run_id = _create_run(client)

    class _SlowClient:
        def chat_stream(self, messages, run_id=None, cancel_token=None):
            time.sleep(4.3)
            yield {"type": "final", "content": "{}", "tool_calls": [],
                   "streaming": False, "first_token_latency_ms": None}

    out = sup.emit_llm_stream(run_id, _SlowClient(), [],
                              phase="concluding")
    assert out["content"] == "{}"
    evs = [e for e in agent_events.list_events(run_id, limit=100)
           if e["type"] == "message.status"]
    waiting = [e for e in evs if e["payload"].get("status") == "waiting"]
    assert waiting, "4s 心跳未发出"
    assert all(e["payload"]["phase"] == "concluding" for e in waiting)
    assert all(e["payload"]["note"] == "生成结论中" for e in waiting)
    assert waiting[0]["payload"]["elapsed_s"] >= 4.0
    completed = [e for e in evs if e["payload"].get("status") == "completed"]
    assert completed and completed[-1]["payload"]["phase"] == "concluding"


# ---------------------------------------------------------------- 工具进度

def test_tool_progress_ticker_before_completed(client, no_dispatch):
    from app import tools_robust
    from app.tools_robust import ToolSpec

    def _slow(**kw):
        time.sleep(2.6)
        return {"items": [1]}

    def _fast(**kw):
        return {"items": [1]}

    tools_robust.register_tool(ToolSpec(
        name="smooth.slow_probe", fn=_slow, timeout_s=15, max_retries=0,
        side_effect="read"))
    tools_robust.register_tool(ToolSpec(
        name="smooth.fast_probe", fn=_fast, timeout_s=15, max_retries=0,
        side_effect="read"))
    run_id = _create_run(client)
    run = store.get_run(run_id)
    plan = sup._rule_plan(run)
    ctx = sup._Ctx(run, plan, {})
    ctx.authorized_tools = None  # 测试工具不在默认授权集，放行集合限制

    res = ctx.call_tool("gather", "smooth.slow_probe", {}, agent="Supervisor")
    assert res.ok
    evs = agent_events.list_events(run_id, limit=200)
    progress = [e for e in evs if e["type"] == "tool.progress"]
    completed = [e for e in evs if e["type"] == "tool.completed"]
    assert progress, "长工具未发 tool.progress"
    assert completed
    assert all(e["seq"] < completed[-1]["seq"] for e in progress)
    p = progress[0]["payload"]
    assert p["phase"] == "running" and p["elapsed_s"] >= 2.0
    assert p["progress_label"].startswith("执行中 · 已用")
    assert p["item_id"] == p["tool_call_id"]

    # 短工具（<2s）不发 progress
    ctx.call_tool("gather", "smooth.fast_probe", {}, agent="Supervisor")
    evs2 = agent_events.list_events(run_id, limit=300)
    fast_progress = [e for e in evs2 if e["type"] == "tool.progress"
                     and e["payload"].get("tool") == "smooth.fast_probe"]
    assert fast_progress == []


# ---------------------------------------------------------------- 结论分节

def _critic_ctx(run_id, run, plan, evidence):
    ctx = sup._Ctx(run, plan, {})
    ctx.evidence_local = evidence
    return ctx


def test_conclusion_delta_per_claim_before_emitted(client, no_dispatch):
    run_id = _create_run(client)
    run = store.get_run(run_id)
    plan = sup._rule_plan(run)
    evidence = [
        {"id": "ev-1", "source": "selection.analyze", "domain": "selection",
         "summary": "价格证据", "is_demo": False},
        {"id": "ev-2", "source": "search_hotspots", "domain": "demand",
         "summary": "需求证据", "is_demo": False},
    ]
    ctx = _critic_ctx(run_id, run, plan, evidence)
    result = {"artifacts": [
        {"kind": "report", "id": "a1", "evidence_ids": ["ev-1", "ev-2"]},
        {"kind": "draft", "id": "a2", "evidence_ids": ["ev-1"]}],
        "result_quality": "verified"}
    out = sup._run_critic(run, plan, ctx, result)
    assert out["passed"]
    evs = agent_events.list_events(run_id, limit=200)
    types = [e["type"] for e in evs]
    deltas = [e for e in evs if e["type"] == "conclusion.delta"]
    # 回执四段：claim 逐节 + gap 节 + risk 节（无缺口/风险时为空节）
    assert [d["payload"]["section_kind"] for d in deltas] == [
        "claim", "claim", "gap", "risk"]
    assert [d["payload"]["section_index"] for d in deltas] == [1, 2, 3, 4]
    assert deltas[0]["payload"]["evidence_ids"] == ["ev-1", "ev-2"]
    assert deltas[0]["payload"]["claim"]["level"] in ("high", "medium",
                                                      "low")
    # gap/risk 节恒发：items 为结构化清单（本例计划必需证据未齐，
    # gap 节如实列项；risk 节为风险标注清单）
    assert isinstance(deltas[2]["payload"]["items"], list)
    assert all("attempted_routes" in g
               for g in deltas[2]["payload"]["items"])
    assert isinstance(deltas[3]["payload"]["items"], list)
    emitted_seq = next(e["seq"] for e in evs
                       if e["type"] == "conclusion.emitted")
    completed_seq = next(e["seq"] for e in evs
                         if e["type"] == "critic.completed")
    assert all(d["seq"] < completed_seq < emitted_seq for d in deltas)
    assert types.index("conclusion.delta") < types.index("conclusion.emitted")


def test_conclusion_delta_missing_when_blocked(client, no_dispatch):
    run_id = _create_run(client)
    run = store.get_run(run_id)
    plan = sup._rule_plan(run)
    evidence = [{"id": "ev-1", "source": "selection.analyze",
                 "domain": "selection", "summary": "价格证据",
                 "is_demo": False}]
    ctx = _critic_ctx(run_id, run, plan, evidence)
    result = {"artifacts": [
        {"kind": "report", "id": "a1", "evidence_ids": ["ev-1"]}],
        "result_quality": "partial"}
    out = sup._run_critic(run, plan, ctx, result)
    # 证据不足清零（2026-12-17）：独立来源 <2 不再一票否决——
    # 有带引用断言时降级 partial，结论节与缺口节都逐节呈现。
    assert out["passed"] and out["downgraded"]
    assert out["quality"] == "partial"
    evs = agent_events.list_events(run_id, limit=200)
    deltas = [e for e in evs if e["type"] == "conclusion.delta"]
    # 分节契约 claim|gap|risk：缺口节 items 逐项含已尝试路线
    assert [d["payload"]["section_kind"] for d in deltas] == [
        "claim", "gap", "risk"]
    gap_items = deltas[1]["payload"]["items"]
    assert gap_items and all("attempted_routes" in g for g in gap_items)
    assert deltas[1]["payload"]["missing"]
    emitted_seq = next(e["seq"] for e in evs
                       if e["type"] == "conclusion.emitted")
    assert all(d["seq"] < emitted_seq for d in deltas)


# ---------------------------------------------------------------- 工具重试

def test_tool_retry_event_visible(client, no_dispatch):
    from app import tools_robust
    from app.tools_robust import ToolSpec

    calls = {"n": 0}

    def _flaky(**kw):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("upstream down")
        return {"items": [1]}

    tools_robust.register_tool(ToolSpec(
        name="smooth.flaky_probe", fn=_flaky, timeout_s=5, max_retries=2,
        backoff_base_s=0.01, side_effect="read"))
    run_id = _create_run(client)
    res = tools_robust.execute_tool(
        "smooth.flaky_probe", agent="Supervisor", run_id=run_id,
        idempotency_key="tc-retry-1", step_id="gather")
    assert res.ok and res.retries == 1
    evs = [e for e in agent_events.list_events(run_id, limit=100)
           if e["type"] == "tool.retry"]
    assert len(evs) == 1
    p = evs[0]["payload"]
    assert p["tool"] == "smooth.flaky_probe"
    assert p["tool_call_id"] == "tc-retry-1" and p["item_id"] == "tc-retry-1"
    assert p["attempt"] == 2 and "upstream down" in p["reason"]
    assert p["backoff_ms"] >= 10


# ---------------------------------------------------------------- 路线并行

def test_routes_parallel_first_wins(client, no_dispatch):
    from app import tools_robust
    from app.agent_routes import (ROUTE_SOURCE_SWITCH, Route, RouteContext,
                                  RouteExecutor)
    from app.tools_robust import ToolSpec

    tools_robust.register_tool(ToolSpec(
        name="smooth.route_fast", fn=lambda **kw: {}, timeout_s=5,
        max_retries=0, side_effect="read"))
    tools_robust.register_tool(ToolSpec(
        name="smooth.route_slow", fn=lambda **kw: {}, timeout_s=5,
        max_retries=0, side_effect="read"))

    class _Res:
        def __init__(self, ok, value=None, error=""):
            self.ok, self.value, self.error = ok, value, error

    events, added = [], []

    def call_tool(step_id, tool, args, agent):
        time.sleep(0.05 if tool == "smooth.route_fast" else 0.7)
        return _Res(True, {"items": [1], "data_time": "2026-12-16"})

    def add_evidence(step_id, ev):
        added.append(ev)
        return f"ev-{len(added)}"

    ex = RouteExecutor(
        emit=lambda et, p: events.append((et, p)),
        call_tool=call_tool, add_evidence=add_evidence,
        check_sufficient=lambda: (len(added) >= 1, []),
        step_id="route")

    def _route(rid, tool):
        return Route(route_id=rid, kind=ROUTE_SOURCE_SWITCH,
                     title=f"路线{rid}",
                     action={"type": "tool", "tool": tool, "args": {},
                             "agent": "Supervisor"},
                     trigger_gaps=("tool_failure",), expected_gain=0.5,
                     human_summary=f"切换到{rid}", score=0.5)

    ctx = RouteContext(domain="general", loop_kind="generic",
                       gaps=[{"kind": "tool_failure"}])
    t0 = time.monotonic()
    out = ex.run([_route("r1", "smooth.route_slow"),
                  _route("r2", "smooth.route_fast"),
                  _route("r3", "smooth.route_slow")], ctx)
    elapsed = time.monotonic() - t0
    assert out["sufficient"]
    assert elapsed < 1.2, f"并行探针应显著快于串行 1.45s: {elapsed:.2f}"
    outcomes = {a["route_id"]: a["outcome"] for a in out["attempts"]}
    assert outcomes["r2"] == "repaired"  # 首成胜出（最快完成者提交）
    assert outcomes["r1"] == "cancelled_superseded"
    assert outcomes["r3"] == "cancelled_superseded"
    assert out["attempts_total"] == 3  # 探针计入路线预算
    assert len(added) == 1  # 只有胜出路线证据落账（硬门不变）
    attempted = [p for et, p in events if et == "route.attempted"]
    assert len(attempted) == 3
    assert sum(1 for p in attempted
               if p["outcome"] == "cancelled_superseded") == 2
