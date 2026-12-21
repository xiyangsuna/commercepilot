"""模型驱动 Harness 回归（2026-12-18 model-driven-harness）。

覆盖：流式事件映射（commentary/answer 分流、tool.progress 累积口径）、
工具桥写审批门（can_use_tool 提案+Deny、handler 兜底）、意图快速
通道、模型循环端到端（fake SDK 替身，不真连 Qoder）、写提案→审批
→执行闭环、SDK 不可用回退 plan_fallback 即时标注、旧同步入口下线。
"""
import asyncio
import json
import types

import pytest

from app import agent_events, agent_run_store as store
from app import agent_supervisor as sup
from app.agent_dto import CreateTaskRequest
from app.agents import qoder_sdk_runner as runner
from app.agents.mcp_tool_bridge import ModelToolBridge


# ---------------------------------------------------------------- fake SDK
class StreamEvent:
    def __init__(self, event):
        self.event = event
        self.uuid = "u"
        self.session_id = "s"


class TextBlock:
    def __init__(self, text):
        self.text = text


class ToolUseBlock:
    def __init__(self, id, name, input):
        self.id = id
        self.name = name
        self.input = input


class AssistantMessage:
    def __init__(self, content):
        self.content = content


class ResultMessage:
    def __init__(self, result, total_credits=1.25, num_turns=3):
        self.result = result
        self.total_credits = total_credits
        self.num_turns = num_turns
        self.stop_reason = "end_turn"
        self.is_error = False
        self.errors = None


class FakeClient:
    """脚本化 fake SDK client：按 turns 产出流式事件并真实驱动桥。"""

    def __init__(self, turns, credits=1.25):
        self.turns = turns
        self.credits = credits
        self.bridge = None
        self.prompt = ""
        self.denials = []
        self.observations = []

    def bind_bridge(self, bridge):
        self.bridge = bridge

    async def connect(self, prompt=None):
        return None

    async def disconnect(self):
        return None

    async def interrupt(self):
        return None

    async def set_mcp_servers(self, servers):
        return None

    async def query(self, prompt, session_id="default", **kw):
        self.prompt = prompt

    async def receive_response(self):
        bridge = self.bridge
        if "意图识别器" in (self.prompt or ""):
            goal = self.prompt.split("【用户问题】")[-1]
            if "能做什么" in goal or "介绍" in goal:
                payload = {"intent": "capability", "confidence": 0.95,
                           "rationale": "询问能力范围",
                           "route": "fast_path"}
            elif "快递" in goal or "客服" in goal or "怎么回" in goal:
                payload = {"intent": "support", "confidence": 0.9,
                           "rationale": "客服回复问题",
                           "route": "full_loop"}
            elif "热点" in goal:
                payload = {"intent": "hotspot", "confidence": 0.9,
                           "rationale": "热点趋势判断",
                           "route": "full_loop"}
            else:
                payload = {"intent": "selection", "confidence": 0.8,
                           "rationale": "业务决策问题",
                           "route": "full_loop"}
            text = json.dumps(payload, ensure_ascii=False)
            yield StreamEvent({"type": "message_start"})
            yield StreamEvent({"type": "content_block_start", "index": 0,
                               "content_block": {"type": "text"}})
            yield StreamEvent({"type": "content_block_delta", "index": 0,
                               "delta": {"type": "text_delta",
                                         "text": text}})
            yield StreamEvent({"type": "content_block_stop", "index": 0})
            yield StreamEvent({"type": "message_stop"})
            yield AssistantMessage([TextBlock(text)])
            yield ResultMessage(text, total_credits=0.05, num_turns=1)
            return
        tools = {t.name: t for t in bridge.sdk_tools()}
        n = 0
        final_text = ""
        for turn in self.turns:
            yield StreamEvent({"type": "message_start"})
            text_chunks = turn.get("text") or []
            blocks = []
            if text_chunks:
                yield StreamEvent({"type": "content_block_start",
                                   "index": 0,
                                   "content_block": {"type": "text"}})
                for ch in text_chunks:
                    yield StreamEvent({
                        "type": "content_block_delta", "index": 0,
                        "delta": {"type": "text_delta", "text": ch}})
                yield StreamEvent({"type": "content_block_stop",
                                   "index": 0})
                blocks.append(TextBlock("".join(text_chunks)))
            tool_blocks = []
            for i, tu in enumerate(turn.get("tools") or []):
                n += 1
                tid = f"toolu_{n}"
                reg = bridge.registry_name(tu["name"])
                vis = bridge._registry_to_visible.get(reg, tu["name"])
                yield StreamEvent({
                    "type": "content_block_start", "index": 1 + i,
                    "content_block": {"type": "tool_use", "id": tid,
                                      "name": f"mcp__cp__{vis}"}})
                raw = json.dumps(tu.get("args") or {}, ensure_ascii=False)
                half = max(1, len(raw) // 2)
                for part in (raw[:half], raw[half:]):
                    yield StreamEvent({
                        "type": "content_block_delta", "index": 1 + i,
                        "delta": {"type": "input_json_delta",
                                  "partial_json": part}})
                yield StreamEvent({"type": "content_block_stop",
                                   "index": 1 + i})
                tool_blocks.append((tid, vis, tu.get("args") or {}))
                blocks.append(ToolUseBlock(tid, f"mcp__cp__{vis}",
                                           tu.get("args") or {}))
            if "final" in turn:
                final = turn["final"]
                final_text = final(bridge) if callable(final) else final
                yield StreamEvent({"type": "content_block_start",
                                   "index": 0,
                                   "content_block": {"type": "text"}})
                yield StreamEvent({
                    "type": "content_block_delta", "index": 0,
                    "delta": {"type": "text_delta", "text": final_text}})
                yield StreamEvent({"type": "content_block_stop",
                                   "index": 0})
                blocks = [TextBlock(final_text)]
            yield StreamEvent({"type": "message_stop"})
            yield AssistantMessage(blocks)
            for tid, vis, args in tool_blocks:
                perm = await bridge.can_use_tool(
                    f"mcp__cp__{vis}", args, None)
                if getattr(perm, "behavior", "") == "deny":
                    self.denials.append(perm.message)
                    continue
                obs = await tools[vis].handler(args)
                self.observations.append(obs)
        yield ResultMessage(final_text, total_credits=self.credits,
                            num_turns=len(self.turns))


_QODER_SELECTION = {
    "provider": "qoder", "model": "Ultimate",
    "model_label": "qoder/Ultimate", "configured": True,
    "needs_config": False, "runnable": True, "reason": "",
    "source": "role:default", "role": "executor_decider",
    "stream_mode": "stream_full", "tool_protocol": "mcp",
    "transport": "qoder_sdk", "route": {"provider": "qoder",
                                        "model": "Ultimate",
                                        "configured": True}}


def _install_fake(monkeypatch, turns, credits=1.25):
    instances = []

    def factory():
        fake = FakeClient(turns, credits=credits)
        instances.append(fake)
        return fake

    monkeypatch.setattr(sup, "MODEL_LOOP_CLIENT_FACTORY", factory)
    monkeypatch.setattr(runner, "sdk_status",
                        lambda: {"available": True, "reason": "",
                                 "pat_configured": True})
    from app.agents import model_router
    monkeypatch.setattr(model_router, "resolve_selection",
                        lambda role="executor_decider":
                        dict(_QODER_SELECTION))
    return instances


def _create(instruction, owner="harness-tester"):
    _task_id, run_id = store.create_task_run(
        owner, CreateTaskRequest(instruction=instruction))
    return run_id


def _events(run_id):
    return agent_events.list_events(run_id, after_seq=0, limit=1000)


def _types(run_id):
    return [e["type"] for e in _events(run_id)]


def _payloads(run_id, etype):
    return [e.get("payload") or {} for e in _events(run_id)
            if e["type"] == etype]


# ---------------------------------------------------------------- 映射单测
def test_mapper_commentary_answer_and_progress(monkeypatch):
    emitted = []
    monkeypatch.setattr(
        sup, "_emit",
        lambda run_id, t, p, step_id=None, agent_role=None:
        emitted.append((t, p)))
    sink = sup.LoopEventSink(
        "r1", lambda: "model_loop",
        {"model_label": "qoder/Ultimate", "stream_mode": "stream_full"})
    mapper = runner.EventMapper(sink, bridge=None, run_id="r1")
    mapper.feed_stream_event({"type": "message_start"})
    mapper.feed_stream_event({"type": "content_block_start", "index": 0,
                              "content_block": {"type": "text"}})
    mapper.feed_stream_event({"type": "content_block_delta", "index": 0,
                              "delta": {"type": "text_delta",
                                        "text": "先查热点"}})
    mapper.feed_stream_event({"type": "content_block_stop", "index": 0})
    mapper.feed_stream_event({"type": "content_block_start", "index": 1,
                              "content_block": {"type": "tool_use",
                                                "id": "toolu_1",
                                                "name": "search_hotspots"}})
    mapper.feed_stream_event({"type": "content_block_delta", "index": 1,
                              "delta": {"type": "input_json_delta",
                                        "partial_json": "{\"market\":"}})
    mapper.feed_stream_event({"type": "content_block_delta", "index": 1,
                              "delta": {"type": "input_json_delta",
                                        "partial_json": "\"all\"}"}})
    mapper.feed_stream_event({"type": "message_stop"})
    mapper.feed_assistant_blocks([{"type": "tool_use", "id": "toolu_1",
                                   "name": "search_hotspots",
                                   "input": {"market": "all"}}])
    mapper.feed_stream_event({"type": "message_start"})
    mapper.feed_stream_event({"type": "content_block_start", "index": 0,
                              "content_block": {"type": "text"}})
    mapper.feed_stream_event({"type": "content_block_delta", "index": 0,
                              "delta": {"type": "text_delta",
                                        "text": "结论：值得做"}})
    mapper.feed_stream_event({"type": "message_stop"})
    mapper.feed_result({"total_credits": 0.5, "num_turns": 2,
                        "result": "结论：值得做", "stop_reason": "end_turn"})
    by_type = {}
    for t, p in emitted:
        by_type.setdefault(t, []).append(p)
    assert by_type["reasoning.delta"][0]["delta_text"] == "先查热点"
    assert by_type["reasoning.completed"][0]["text"] == "先查热点"
    commentary = [p for p in by_type["message.delta"]
                  if p["phase"] == "commentary"]
    answer = [p for p in by_type["message.delta"] if p["phase"] == "answer"]
    assert commentary and answer
    assert commentary[0]["item_id"] != answer[0]["item_id"]
    progress = by_type["tool.progress"]
    assert progress[-1]["partial_args_text"] == "{\"market\":\"all\"}"
    assert progress[-1]["decider_source"] == "model"
    assert progress[-1]["tool"] == "search_hotspots"
    assert by_type["plan.round"][0]["decider_source"] == "model"
    assert mapper.summary()["final_text"] == "结论：值得做"
    assert mapper.summary()["credits"] == 0.5


# ---------------------------------------------------------------- 桥单测
class _FakeCtx:
    def __init__(self):
        self.run_id = "run_fake"
        self.plan = types.SimpleNamespace(scope={})
        self.authorized_tools = None
        self.evidence_local = []
        self.artifacts = []
        self.events = []
        self.tool_calls = []

    def create_artifact(self, step_id, kind, content, evidence_ids,
                        business_ref=None):
        art = {"id": f"art_{len(self.artifacts)}", "kind": kind,
               "content": content, "evidence_ids": evidence_ids}
        self.artifacts.append(art)
        return art

    def emit_event(self, etype, payload=None, step_id=None,
                   agent_role=None):
        self.events.append((etype, payload))

    def call_tool(self, *a, **kw):
        self.tool_calls.append((a, kw))
        raise AssertionError("写工具不得经网关执行")


def test_bridge_name_normalization_and_write_gate():
    ctx = _FakeCtx()
    bridge = ModelToolBridge(ctx, step_provider=lambda: "s1")
    assert bridge.registry_name(
        "mcp__cp__cp__selection_analyze") == "selection.analyze"
    assert bridge.registry_name("search_hotspots") == "search_hotspots"
    assert bridge.registry_name("mcp__cp__update_plan") == "update_plan"
    assert bridge.registry_name("bash") is None
    assert bridge.is_write_tool("support.create_ticket")
    assert not bridge.is_write_tool("search_hotspots")
    # can_use_tool：写工具生成提案并 Deny，网关零调用
    perm = asyncio.run(bridge.can_use_tool(
        "mcp__cp__support_create_ticket",
        {"text": "快递三天没到"}, None))
    assert perm.behavior == "deny"
    assert "待人工审批" in perm.message
    assert len(bridge.proposals) == 1
    assert bridge.proposals[0]["tool"] == "support.create_ticket"
    assert ctx.artifacts and ctx.artifacts[0]["kind"] == "write_proposal"
    assert ctx.tool_calls == []
    # 读工具放行；未知工具拒绝
    perm = asyncio.run(bridge.can_use_tool("search_hotspots", {}, None))
    assert perm.behavior == "allow"
    perm = asyncio.run(bridge.can_use_tool("bash", {}, None))
    assert perm.behavior == "deny"
    # handler 兜底：写工具 handler 被调用也只提案
    tools = {t.name: t for t in bridge.sdk_tools()}
    obs = asyncio.run(tools["support_create_ticket"].handler(
        {"text": "x"}))
    assert "待人工审批" in obs["content"][0]["text"]
    assert len(bridge.proposals) == 2
    assert ctx.tool_calls == []


def test_fast_intent_classification():
    assert sup._classify_fast_intent("你好，你能做什么")
    assert sup._classify_fast_intent("你好")
    assert sup._classify_fast_intent("介绍一下你自己")
    assert not sup._classify_fast_intent("猫砂现在值不值得做")
    assert not sup._classify_fast_intent("帮我查一下订单异常")
    assert not sup._classify_fast_intent("你好，帮我看看选品")


def test_claims_from_model_text_citations():
    claims = sup._claims_from_model_text(
        "结论：值得做 [ev_aaa]。\n\n风险：价格波动 [ev_bbb]。",
        ["ev_aaa", "ev_bbb"])
    assert claims[0]["evidence_ids"] == ["ev_aaa"]
    assert claims[1]["evidence_ids"] == ["ev_bbb"]
    claims = sup._claims_from_model_text("无引用段落", ["ev_aaa"])
    assert claims[0]["evidence_ids"] == ["ev_aaa"]


# ---------------------------------------------------------------- 端到端
def test_model_loop_end_to_end(client, monkeypatch):
    def final(bridge):
        evs = [e["id"] for e in bridge.ctx.evidence_local if e.get("id")]
        cites = " ".join(f"[{e}]" for e in evs)
        return (f"结论：热点需求真实存在，值得跟进。依据 {cites}。\n\n"
                "缺口：无。")
    _install_fake(monkeypatch, [
        {"text": ["先查热点", "看需求热度"],
         "tools": [
             {"name": "update_plan", "args": {"steps": [
                 {"step_id": "m1", "title": "查热点需求",
                  "status": "in_progress"},
                 {"step_id": "m2", "title": "交叉验证数据源",
                  "status": "pending"}]}},
             {"name": "search_hotspots",
              "args": {"market": "all", "limit": 3}}]},
        {"text": ["再盘点数据源交叉验证"],
         "tools": [
             {"name": "update_plan", "args": {"steps": [
                 {"step_id": "m1", "title": "查热点需求",
                  "status": "completed"},
                 {"step_id": "m2", "title": "交叉验证数据源",
                  "status": "in_progress"}]}},
             {"name": "list_data_sources", "args": {}}]},
        {"final": final},
    ])
    run_id = _create("看看热点趋势并给出判断")
    sup.execute_run(run_id)
    run = store.get_run(run_id)
    assert run["run_status"] == "completed", run
    types = _types(run_id)
    assert types.count("reasoning.delta") > 0
    assert types.count("message.delta") > 0
    started = _payloads(run_id, "run.started")
    assert any(p.get("execution_mode") == "model_loop" for p in started)
    assert any(p.get("model") == "qoder/Ultimate"
               and p.get("stream_mode") == "stream_full" for p in started)
    # 三段顺序：意图识别在任何 tool.started 之前；拆解 plan.updated
    #（含 pending 子问题）在首个 tool.started 之前
    intents = _payloads(run_id, "intent.identified")
    assert intents and intents[0]["intent"] == "hotspot"
    assert intents[0]["route"] == "full_loop"
    assert intents[0]["source"] == "model"
    evs = _events(run_id)
    idx_intent = next(i for i, e in enumerate(evs)
                      if e["type"] == "intent.identified")
    idx_tool = next(i for i, e in enumerate(evs)
                    if e["type"] == "tool.started")
    assert idx_intent < idx_tool
    decomp = [e for e in evs[:idx_tool] if e["type"] == "plan.updated"
              and any(s.get("title") == "交叉验证数据源"
                      and s.get("status") == "pending"
                      for s in (e.get("payload") or {}).get("steps") or [])]
    assert decomp, "拆解初始清单（pending）须在首个工具执行前下发"
    snap = run.get("config_snapshot") or {}
    if isinstance(snap, str):
        snap = json.loads(snap)
    assert snap.get("execution_mode") == "model_loop"
    tool_started = _payloads(run_id, "tool.started")
    assert tool_started and all(
        p.get("decider_source") == "model" for p in tool_started)
    progress = _payloads(run_id, "tool.progress")
    assert progress and progress[-1]["partial_args_text"]
    plan_updates = _payloads(run_id, "plan.updated")
    statuses = {s["status"] for p in plan_updates for s in p["steps"]}
    assert "in_progress" in statuses and "completed" in statuses
    versions = [p["plan_version"] for p in plan_updates]
    assert versions == sorted(versions)
    conclusions = _payloads(run_id, "conclusion.emitted")
    assert conclusions
    claims = conclusions[-1]["claims"]
    assert any("值得跟进" in c["text"] for c in claims)
    assert not any(c["text"].startswith("产物 ") for c in claims)
    assert conclusions[-1]["execution_mode"] == "model_loop"
    budget = store.get_budget(run_id)
    assert budget["used"]["credits_used"] > 0


def test_model_loop_write_approval_flow(client, monkeypatch):
    _install_fake(monkeypatch, [
        {"text": ["先分流工单，再写回复草稿"],
         "tools": [
             {"name": "triage_ticket",
              "args": {"text": "客户说快递三天没到"}},
             {"name": "save_draft", "args": {
                 "kind": "support_draft", "title": "快递延迟回复",
                 "content": "亲，非常抱歉让您久等了，我们已加急核查物流，"
                            "今天内给您确切答复。"}}]},
        {"text": ["草稿已备好，建工单跟进需审批"],
         "tools": [{"name": "support.create_ticket",
                    "args": {"text": "快递三天没到"}}]},
        {"final": "已生成回复草稿（未发送）；建工单动作已生成待审批"
                  "提案，批准后执行。\n\n缺口：无。"},
    ])
    run_id = _create("客户说快递三天没到怎么回")
    sup.execute_run(run_id)
    run = store.get_run(run_id)
    assert run["run_status"] == "waiting_approval", run
    approvals = [a for a in store.list_approvals(run_id)
                 if a.get("status") == "pending"]
    assert approvals, store.list_approvals(run_id)
    arts = store.list_artifacts(run_id) \
        if hasattr(store, "list_artifacts") else []
    kinds = [a.get("kind") for a in arts]
    assert "support_draft" in kinds and "write_proposal" in kinds
    # 批准后执行写动作并完成
    approval = approvals[0]
    r = client.post(
        f"/api/agent/approvals/{approval['id']}/decision",
        json={"decision": "approve",
              "expected_artifact_version":
                  approval.get("artifact_version"),
              "expected_artifact_hash": approval.get("artifact_hash")})
    assert r.status_code == 200, r.text
    sup.execute_run(run_id)
    run = store.get_run(run_id)
    assert run["run_status"] == "completed", run
    assert "action.receipt" in _types(run_id)


def test_fast_path_capability_answer(client, monkeypatch):
    _install_fake(monkeypatch, [
        {"final": "你好！我是 CommercePilot 运营 Agent，能帮你做选品"
                  "决策、上架物料、客服处理、热点日报和经营复盘。"},
    ], credits=0.3)
    run_id = _create("你好，你能做什么")
    sup.execute_run(run_id)
    run = store.get_run(run_id)
    assert run["run_status"] == "completed", run
    assert run.get("result_quality") == "verified"
    conclusions = _payloads(run_id, "conclusion.emitted")
    assert conclusions[-1]["execution_mode"] == "fast_path"
    assert conclusions[-1]["claim_kind"] == "capability"
    assert conclusions[-1]["evidence_ids"] == []
    assert any("选品" in c["text"] for c in conclusions[-1]["claims"])
    tool_started = _payloads(run_id, "tool.started")
    assert tool_started == []
    intents = _payloads(run_id, "intent.identified")
    assert intents and intents[0]["route"] == "fast_path"
    assert intents[0]["intent"] == "capability"
    types = _types(run_id)
    assert types.index("intent.identified") < types.index("message.delta")


def test_plan_fallback_when_sdk_unavailable(client, monkeypatch):
    monkeypatch.setattr(
        runner, "sdk_status",
        lambda: {"available": False, "reason": "qoder-agent-sdk 导入失败：模拟"})
    from app import config as _cfg
    monkeypatch.setattr(_cfg, "llm_config",
                        lambda: types.SimpleNamespace(provider="qoder"))
    run_id = _create("看看热点趋势")
    sup.execute_run(run_id)
    run = store.get_run(run_id)
    assert run["run_status"] == "completed", run
    assert "harness.fallback" in _types(run_id)
    snap = run.get("config_snapshot") or {}
    if isinstance(snap, str):
        snap = json.loads(snap)
    assert snap.get("execution_mode") == "plan_fallback"
    conclusions = _payloads(run_id, "conclusion.emitted")
    assert conclusions and \
        conclusions[-1]["execution_mode"] == "plan_fallback"
    # 回退路径不伪造流式增量
    assert "reasoning.delta" not in _types(run_id)
    intents = _payloads(run_id, "intent.identified")
    assert intents and intents[0]["source"] == "rule"
    assert intents[0]["route"] == "full_loop"


def test_team_run_endpoint_removed(client):
    r = client.post("/api/team/run", json={"goal": "x"})
    assert r.status_code in (404, 405)
    assert client.get("/api/team/runs").status_code == 200


# ------------------------------------------------- 验收修复回归（2026-12-18）
def test_mapper_real_sdk_order_message_stop_before_tool(monkeypatch):
    """真实 SDK 事件序：message_stop 先于 tool_use block 到达时，
    调工具前文本仍须进 reasoning 通道（不得误判 answer）。"""
    emitted = []
    monkeypatch.setattr(
        sup, "_emit",
        lambda run_id, t, p, step_id=None, agent_role=None:
        emitted.append((t, p)))
    sink = sup.LoopEventSink(
        "r2", lambda: "model_loop",
        {"model_label": "qoder/Ultimate", "stream_mode": "stream_full"})
    mapper = runner.EventMapper(sink, bridge=None, run_id="r2")
    mapper.feed_stream_event({"type": "message_start"})
    mapper.feed_stream_event({"type": "content_block_start", "index": 0,
                              "content_block": {"type": "text"}})
    for ch in ("先查", "猫砂价格"):
        mapper.feed_stream_event({"type": "content_block_delta",
                                  "index": 0,
                                  "delta": {"type": "text_delta",
                                            "text": ch}})
    mapper.feed_stream_event({"type": "content_block_stop", "index": 0})
    mapper.feed_stream_event({"type": "message_stop"})
    # message_stop 不决断：此时不得已把文本发成 answer
    assert [t for t, _ in emitted] == ["message.status"]
    # 真实 SDK 把文本段先落一条纯文本 AssistantMessage，工具段随后
    mapper.feed_assistant_blocks([{"type": "text",
                                   "text": "先查猫砂价格"}])
    assert [t for t, _ in emitted] == ["message.status"]
    mapper.feed_stream_event({"type": "content_block_start", "index": 1,
                              "content_block": {"type": "tool_use",
                                                "id": "toolu_9",
                                                "name": "search_hotspots"}})
    mapper.feed_stream_event({"type": "content_block_delta", "index": 1,
                              "delta": {"type": "input_json_delta",
                                        "partial_json": "{}"}})
    mapper.feed_stream_event({"type": "content_block_stop", "index": 1})
    mapper.feed_assistant_blocks([
        {"type": "text", "text": "先查猫砂价格"},
        {"type": "tool_use", "id": "toolu_9",
         "name": "search_hotspots", "input": {}}])
    # 终局轮：无工具调用文本走 answer
    mapper.feed_stream_event({"type": "message_start"})
    mapper.feed_stream_event({"type": "content_block_start", "index": 0,
                              "content_block": {"type": "text"}})
    mapper.feed_stream_event({"type": "content_block_delta", "index": 0,
                              "delta": {"type": "text_delta",
                                        "text": "结论：值得做"}})
    mapper.feed_stream_event({"type": "content_block_stop", "index": 0})
    mapper.feed_stream_event({"type": "message_stop"})
    mapper.feed_assistant_blocks([{"type": "text",
                                   "text": "结论：值得做"}])
    mapper.feed_result({"total_credits": 0.5, "num_turns": 2,
                        "result": "结论：值得做",
                        "stop_reason": "end_turn"})
    by_type = {}
    for t, p in emitted:
        by_type.setdefault(t, []).append(p)
    assert [p["delta_text"] for p in by_type["reasoning.delta"]] == \
        ["先查", "猫砂价格"]
    assert by_type["reasoning.completed"][0]["text"] == "先查猫砂价格"
    assert by_type["reasoning.completed"][0]["round"] == 1
    answers = [p for p in by_type["message.delta"]
               if p["phase"] == "answer"]
    assert "".join(p["delta_text"] for p in answers) == "结论：值得做"
    assert all("先查" not in p["delta_text"] for p in answers)
    types_seq = [t for t, _ in emitted]
    assert types_seq.index("reasoning.delta") < \
        types_seq.index("tool.progress")
    assert by_type["plan.round"][0]["decider_source"] == "model"


def test_borrowed_session_reuses_one_connection():
    """借出会话：多轮采样共用同一连接，close 才断开。"""
    counters = {"factory": 0, "connect": 0, "disconnect": 0}

    class CountingClient:
        async def connect(self, prompt=None):
            counters["connect"] += 1

        async def disconnect(self):
            counters["disconnect"] += 1

        async def interrupt(self):
            return None

        async def set_mcp_servers(self, servers):
            return None

        async def query(self, prompt, session_id="default", **kw):
            self.prompt = prompt

        async def receive_response(self):
            yield StreamEvent({"type": "message_start"})
            yield StreamEvent({"type": "content_block_start", "index": 0,
                               "content_block": {"type": "text"}})
            yield StreamEvent({"type": "content_block_delta", "index": 0,
                               "delta": {"type": "text_delta",
                                         "text": "ok"}})
            yield StreamEvent({"type": "content_block_stop", "index": 0})
            yield StreamEvent({"type": "message_stop"})
            yield AssistantMessage([TextBlock("ok")])
            yield ResultMessage("ok", total_credits=0.1, num_turns=1)

    def factory():
        counters["factory"] += 1
        return CountingClient()

    session = runner.BorrowedSession(client_factory=factory,
                                     run_id="borrow1")
    sink = sup._CollectingSink()
    session.run_query(bridge=None, prompt="意图轮", sink=sink)
    session.run_query(bridge=None, prompt="主循环轮", sink=sink)
    assert counters == {"factory": 1, "connect": 1, "disconnect": 0}
    session.close()
    assert counters["disconnect"] == 1


def test_intent_and_loop_share_one_client(client, monkeypatch):
    """端到端：意图采样与主循环共用同一借出会话（工厂只造一个）。"""
    instances = _install_fake(monkeypatch, [
        {"text": ["先查热点"],
         "tools": [{"name": "search_hotspots",
                    "args": {"market": "all", "limit": 3}}]},
        {"final": "结论：热点真实，值得跟进。\n\n缺口：无。"},
    ])
    run_id = _create("看看热点趋势并给出判断")
    sup.execute_run(run_id)
    run = store.get_run(run_id)
    assert run["run_status"] == "completed", run
    assert len(instances) == 1, "意图与主循环须共用同一借出会话"
    intents = _payloads(run_id, "intent.identified")
    assert intents and intents[0]["source"] == "model"
    assert _types(run_id).count("reasoning.delta") > 0


def test_intent_phase_preview_and_heartbeat(client, monkeypatch):
    """意图采样期：plan.phase/preview 先行上屏，4s 心跳带真实等待。"""
    monkeypatch.setattr(sup, "_HEARTBEAT_INTERVAL_S", 0.05)

    class SlowIntentClient(FakeClient):
        async def receive_response(self):
            if "意图识别器" in (self.prompt or ""):
                await asyncio.sleep(0.45)
            async for msg in super().receive_response():
                yield msg

    instances = []

    def factory():
        fake = SlowIntentClient([
            {"final": "结论：已判断。\n\n缺口：无。"}])
        instances.append(fake)
        return fake

    monkeypatch.setattr(sup, "MODEL_LOOP_CLIENT_FACTORY", factory)
    monkeypatch.setattr(runner, "sdk_status",
                        lambda: {"available": True, "reason": "",
                                 "pat_configured": True})
    from app.agents import model_router
    monkeypatch.setattr(model_router, "resolve_selection",
                        lambda role="executor_decider":
                        dict(_QODER_SELECTION))
    run_id = _create("猫砂现在值不值得做")
    sup.execute_run(run_id)
    run = store.get_run(run_id)
    assert run["run_status"] == "completed", run
    evs = _events(run_id)
    types = [e["type"] for e in evs]
    idx_intent = types.index("intent.identified")
    assert types.index("plan.phase") < idx_intent
    assert types.index("plan.preview") < idx_intent
    preview = _payloads(run_id, "plan.preview")[0]
    assert preview["draft"] is True and preview["steps"]
    beats = [e for e in evs[:idx_intent]
             if e["type"] == "message.status"
             and (e.get("payload") or {}).get("phase") == "intent"]
    assert beats, "意图采样期须有 message.status 心跳"
    assert "已等待" in beats[0]["payload"]["note"]
    assert beats[0]["payload"]["elapsed_s"] >= 0
    # 全程最大静默（occurred_at 间隔）≤6s
    from datetime import datetime
    stamps = [datetime.fromisoformat(e["occurred_at"]) for e in evs]
    gaps = [(b - a).total_seconds()
            for a, b in zip(stamps, stamps[1:])]
    assert max(gaps) <= 6.0, max(gaps)


def test_slow_tool_stream_not_cancelled_by_polling():
    """回归：轮询等待不得取消异步生成器（慢工具 >1s 时流不断）。"""
    class SlowClient:
        async def connect(self, prompt=None):
            return None

        async def disconnect(self):
            return None

        async def interrupt(self):
            return None

        async def set_mcp_servers(self, servers):
            return None

        async def query(self, prompt, session_id="default", **kw):
            return None

        async def receive_response(self):
            yield StreamEvent({"type": "message_start"})
            await asyncio.sleep(1.6)
            yield StreamEvent({"type": "content_block_start", "index": 0,
                               "content_block": {"type": "text"}})
            yield StreamEvent({"type": "content_block_delta", "index": 0,
                               "delta": {"type": "text_delta",
                                         "text": "慢结论"}})
            yield StreamEvent({"type": "content_block_stop", "index": 0})
            yield StreamEvent({"type": "message_stop"})
            yield AssistantMessage([TextBlock("慢结论")])
            yield ResultMessage("慢结论", total_credits=0.1, num_turns=1)

    sink = sup._CollectingSink()
    summary = runner.run_model_session(
        bridge=None, prompt="x", sink=sink,
        client_factory=lambda: SlowClient(), run_id="slow1")
    assert summary["final_text"] == "慢结论"
    assert sink.text == "慢结论"


# ---------------------------------------------------------------- 桥可见性回归
def test_meta_tools_unwrapped_in_can_use_tool():
    """mcp_list/mcp_get 放行；mcp_call 解包内层工具裁决（读放行、
    写提案+Deny、未知 Deny）；意图桥禁桥内工具。"""
    ctx = _FakeCtx()
    bridge = ModelToolBridge(ctx, step_provider=lambda: "s1")
    for meta in ("mcp_list", "mcp_get"):
        perm = asyncio.run(bridge.can_use_tool(
            meta, {"keyword": "update_plan"}, None))
        assert perm.behavior == "allow", meta
    perm = asyncio.run(bridge.can_use_tool(
        "mcp_call",
        {"toolName": "mcp__cp__search_hotspots",
         "arguments": {"market": "all"}}, None))
    assert perm.behavior == "allow"
    perm = asyncio.run(bridge.can_use_tool(
        "mcp_call",
        {"toolName": "mcp__cp__update_plan",
         "arguments": {"steps": []}}, None))
    assert perm.behavior == "allow"
    perm = asyncio.run(bridge.can_use_tool(
        "mcp_call",
        {"toolName": "mcp__cp__support_create_ticket",
         "arguments": {"text": "快递三天没到"}}, None))
    assert perm.behavior == "deny"
    assert "待人工审批" in perm.message
    assert len(bridge.proposals) == 1
    assert bridge.proposals[0]["tool"] == "support.create_ticket"
    assert bridge.proposals[0]["args"] == {"text": "快递三天没到"}
    perm = asyncio.run(bridge.can_use_tool(
        "mcp_call", {"toolName": "mcp__cp__bash", "arguments": {}},
        None))
    assert perm.behavior == "deny"
    # 意图桥：桥内工具与业务工具一律不放行
    intent_bridge = ModelToolBridge(
        ctx, step_provider=lambda: "s1", tool_filter=set(),
        allow_bridge_tools=False)
    perm = asyncio.run(intent_bridge.can_use_tool(
        "mcp_call",
        {"toolName": "mcp__cp__update_plan",
         "arguments": {"steps": []}}, None))
    assert perm.behavior == "deny"
    perm = asyncio.run(intent_bridge.can_use_tool(
        "mcp_call",
        {"toolName": "mcp__cp__search_hotspots", "arguments": {}},
        None))
    assert perm.behavior == "deny"
    obs, is_err = intent_bridge.execute_tool_call("update_plan", {})
    assert is_err


def test_mapper_translates_mcp_call_and_suppresses_discovery():
    """mcp_call 映射为注册表工具名+内层参数；mcp_list 不下发。"""
    ctx = _FakeCtx()
    bridge = ModelToolBridge(ctx, step_provider=lambda: "s1")
    sink = sup._CollectingSink()
    mapper = runner.EventMapper(sink, bridge=bridge, run_id="r-meta")
    mapper.feed_stream_event({"type": "message_start"})
    mapper.feed_stream_event({
        "type": "content_block_start", "index": 0,
        "content_block": {"type": "tool_use", "id": "fc_list",
                          "name": "mcp_list"}})
    mapper.feed_assistant_blocks([{
        "type": "tool_use", "id": "fc_list", "name": "mcp_list",
        "input": {"includeDescription": True}}])
    assert sink.calls == []
    mapper.feed_stream_event({"type": "message_start"})
    mapper.feed_stream_event({
        "type": "content_block_start", "index": 0,
        "content_block": {"type": "tool_use", "id": "fc_call",
                          "name": "mcp_call"}})
    mapper.feed_stream_event({
        "type": "content_block_delta", "index": 0,
        "delta": {"type": "input_json_delta",
                  "partial_json": "{\"toolName\": "
                                  "\"mcp__cp__search_hotspots\", "
                                  "\"arguments\": {\"market\": \"all\"}}"}})
    mapper.feed_assistant_blocks([{
        "type": "tool_use", "id": "fc_call", "name": "mcp_call",
        "input": {"toolName": "mcp__cp__search_hotspots",
                  "arguments": {"market": "all"}}}])
    assert len(sink.calls) == 1
    assert sink.calls[0]["name"] == "search_hotspots"
    assert sink.calls[0]["arguments"] == {"market": "all"}
    assert mapper.tool_uses[0]["tool"] == "search_hotspots"
    assert mapper.tool_uses[0]["args"] == {"market": "all"}
    # handler 关联：register_tool_use 以内层参数登记
    assert bridge._pending_uses


def test_slot_server_registered_at_connect_options(monkeypatch):
    """槽位连接 options 必须带 mcp_servers 目录（连接时注册）；
    槽位 handler 委托当前绑定桥执行。"""
    from app.agents import mcp_tool_bridge as bridge_mod
    monkeypatch.setattr(runner, "_pat", lambda: "test-pat")
    holder = {"bridge": None}
    cfg = bridge_mod.build_slot_server_config(holder)
    assert isinstance(cfg, dict) and cfg.get("type") == "sdk"
    assert cfg.get("instance") is not None
    options = runner._build_options(lambda *a: None,
                                    mcp_servers={"cp": cfg})
    assert options.mcp_servers["cp"]["type"] == "sdk"
    assert options.tools == [] and options.allowed_tools == []
    defs = bridge_mod.catalog_tool_defs()
    names = {d[1] for d in defs}
    assert {"update_plan", "save_draft", "search_hotspots"} <= names
    # handler 委托：未绑定时报错，绑定后经桥执行 update_plan
    handlers = bridge_mod.slot_tool_handlers(holder)
    obs = asyncio.run(handlers["update_plan"]({"steps": []}))
    assert obs["is_error"]
    ctx = _FakeCtx()
    bridge = ModelToolBridge(ctx, step_provider=lambda: "s1")
    holder["bridge"] = bridge
    obs = asyncio.run(handlers["update_plan"](
        {"steps": [{"title": "查热点", "status": "in_progress"}]}))
    assert not obs["is_error"]
    assert bridge.plan_state[0]["title"] == "查热点"


def test_query_async_slot_skips_runtime_set_and_checks_errors():
    """槽位路径不调运行期 set_mcp_servers；工厂路径校验 errors。"""
    calls = {"set": 0}

    class SlotClient:
        async def set_mcp_servers(self, servers):
            calls["set"] += 1
            return {"added": [], "removed": [], "errors": {}}

        async def query(self, prompt, session_id="default", **kw):
            self.prompt = prompt

        async def receive_response(self):
            yield AssistantMessage([TextBlock("ok")])
            yield ResultMessage("ok", total_credits=0.1, num_turns=1)

    slot = runner._Slot.__new__(runner._Slot)
    slot.client = SlotClient()
    slot.holder = {"bridge": None}
    slot.mcp_tool_count = 46
    session = runner.BorrowedSession(run_id="slot1")
    session.slot = slot
    session.client = slot.client
    session._acquired = True
    sink = sup._CollectingSink()
    ctx = _FakeCtx()
    bridge = ModelToolBridge(ctx, step_provider=lambda: "s1")
    out = session.run_query(bridge=bridge, prompt="x", sink=sink)
    assert out["final_text"] == "ok"
    assert calls["set"] == 0, "槽位已在连接时注册，禁止运行期再设"
    session.slot = None
    session.client = None
    session._acquired = False
    # 注册为空 → 不可用回退而非零工具空跑
    slot.mcp_tool_count = 0
    session2 = runner.BorrowedSession(run_id="slot2")
    session2.slot = slot
    session2.client = slot.client
    session2._acquired = True
    with pytest.raises(runner.QoderSDKUnavailable):
        session2.run_query(bridge=bridge, prompt="x", sink=sink)


def test_factory_path_set_mcp_servers_shape_and_error_gate():
    seen = {}

    class FactoryClient:
        async def connect(self, prompt=None):
            return None

        async def disconnect(self):
            return None

        async def interrupt(self):
            return None

        async def set_mcp_servers(self, servers):
            seen.update(servers)
            return {"added": ["cp"], "removed": [], "errors": {}}

        async def query(self, prompt, session_id="default", **kw):
            self.prompt = prompt

        async def receive_response(self):
            yield AssistantMessage([TextBlock("ok")])
            yield ResultMessage("ok", total_credits=0.1, num_turns=1)

    ctx = _FakeCtx()
    bridge = ModelToolBridge(ctx, step_provider=lambda: "s1")
    sink = sup._CollectingSink()
    out = runner.run_model_session(
        bridge=bridge, prompt="x", sink=sink,
        client_factory=lambda: FactoryClient(), run_id="fac1")
    assert out["final_text"] == "ok"
    assert set(seen) == {"cp"}
    assert seen["cp"]["type"] == "sdk" and seen["cp"]["instance"]

    class ErrorClient(FactoryClient):
        async def set_mcp_servers(self, servers):
            return {"added": [], "removed": [],
                    "errors": {"cp": "boom"}}

    with pytest.raises(runner.QoderSDKUnavailable):
        runner.run_model_session(
            bridge=bridge, prompt="x", sink=sink,
            client_factory=lambda: ErrorClient(), run_id="fac2")


def test_intent_parse_tolerates_model_variants():
    """意图解析容忍代码块/字段别名/中文类别/百分数/散文兜底。"""
    out = sup._parse_intent_json(
        "```json\n{\"intent\": \"support\", \"confidence\": 0.9, "
        "\"rationale\": \"客服回复\", \"route\": \"full_loop\"}\n```")
    assert out["intent"] == "support" and out["source"] == "model"
    out = sup._parse_intent_json(
        "{\"category\": \"客服处理\", \"score\": \"90%\", "
        "\"reason\": \"催物流\"}")
    assert out["intent"] == "support"
    assert out["confidence"] == 0.9 and out["route"] == "full_loop"
    out = sup._parse_intent_json(
        "判断如下：{\"类别\": \"选品\", \"置信度\": 80, "
        "\"理由\": \"品类决策\"} 以上。")
    assert out["intent"] == "selection" and out["confidence"] == 0.8
    out = sup._parse_intent_json(
        "intent: support, confidence: 0.7, rationale: \"怎么回复客户\"")
    assert out["intent"] == "support" and out["confidence"] == 0.7
    assert sup._parse_intent_json("完全无关的文本") is None
    # 规则回退亦能命中客服案（模型不可用时的诚实兜底）
    rule = sup._rule_intent("客户说快递三天没到怎么回")
    assert rule["intent"] == "support" and rule["source"] == "rule"


def test_pending_approval_not_swallowed_by_budget_gap(client, monkeypatch):
    """预算超限缺口不得吞掉待审批建单：草稿+提案齐备且结论带
    引用时，终态须 waiting_approval 而非 partial 直接完成。"""
    _install_fake(monkeypatch, [
        {"text": ["先分流工单，再写回复草稿"],
         "tools": [
             {"name": "triage_ticket",
              "args": {"text": "客户说快递三天没到"}},
             {"name": "save_draft", "args": {
                 "kind": "support_draft", "title": "快递延迟回复",
                 "content": "亲，非常抱歉让您久等了，我们已加急核查"
                            "物流，今天内给您确切答复。"}}]},
        {"text": ["草稿已备好，建工单跟进需审批"],
         "tools": [{"name": "support.create_ticket",
                    "args": {"text": "快递三天没到"}}]},
        {"final": lambda bridge: (
            "已生成回复草稿（未发送）；建工单动作已生成待审批提案，"
            "批准后执行。依据 ["
            + (bridge.tool_calls[0]["evidence_id"] or "ev_none")
            + "]。\n\n缺口：无。")},
    ], credits=50.0)
    run_id = _create("客户说快递三天没到怎么回")
    sup.execute_run(run_id)
    run = store.get_run(run_id)
    assert run["run_status"] == "waiting_approval", run
    approvals = [a for a in store.list_approvals(run_id)
                 if a.get("status") == "pending"]
    assert approvals, store.list_approvals(run_id)
    arts = store.list_artifacts(run_id) \
        if hasattr(store, "list_artifacts") else []
    kinds = [a.get("kind") for a in arts]
    assert "support_draft" in kinds and "write_proposal" in kinds
