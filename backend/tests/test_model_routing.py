"""统一模型路由层回归（2026-12-18 追加需求：模型可自选）。

覆盖：能力矩阵三档分流、角色选择解析（角色覆盖→全局默认→场景
default→env）、PAT 定版门控、网关适配器（function calling 流式/
staged/JSON 协议）、切换到第二模型跑同一问题的事件结构一致性、
模型选择 API。真实 provider 探活状态做分流断言，不伪造流式数据：
网关采样用 LLMClient 注入传输替身（既有测试注入点）。
"""
import json

import pytest

from app import agent_events, agent_run_store as store
from app import agent_supervisor as sup
from app.agent_dto import CreateTaskRequest
from app.agents import model_providers as mp
from app.agents import model_router
from app.agents import qoder_sdk_runner as runner
from app.agents.llm_client import LLMClient
from app.config import LLMConfig


@pytest.fixture
def mp_store():
    orig = mp.load_store()
    yield
    mp.save_store(orig)


def _types(run_id):
    return [e["type"] for e in agent_events.list_events(
        run_id, after_seq=0, limit=1000)]


def _payloads(run_id, etype):
    return [e.get("payload") or {} for e in agent_events.list_events(
        run_id, after_seq=0, limit=1000) if e["type"] == etype]


# ---------------------------------------------------------------- 能力矩阵
def test_capability_matrix_tiers(monkeypatch):
    # qoder 定版（2026-12-30 紧急修复）：无论 SDK 是否可用都只走
    # gateway/CLI 传输（SDK catalog 在无头 PAT 模式下未初始化会假可用）
    cap = model_router.capability_for("qoder", "Auto",
                                      sdk_available=True)
    assert cap == {"stream_mode": "staged", "tool_protocol": "prompt_json",
                   "transport": "gateway"}
    cap = model_router.capability_for("qoder", "Auto",
                                      sdk_available=False)
    assert cap["stream_mode"] == "staged"
    assert cap["tool_protocol"] == "prompt_json"
    cap = model_router.capability_for("deepseek", "deepseek-flash")
    assert cap["stream_mode"] == "stream_full"
    assert cap["tool_protocol"] == "function_calling"
    cap = model_router.capability_for("claude_code", "claude-sonnet-5-5")
    assert cap["stream_mode"] == "staged"
    # 流式但无原生工具 → stream_text + JSON 协议（标注回退）
    monkeypatch.setitem(mp.PRESET_BY_ID, "fakeprov", {
        "protocol": "custom",
        "models": [{"id": "m1", "tools": False, "streaming": True},
                   {"id": "m2", "tools": True, "streaming": False}]})
    cap = model_router.capability_for("fakeprov", "m1")
    assert cap["stream_mode"] == "stream_text"
    assert cap["tool_protocol"] == "prompt_json"
    cap = model_router.capability_for("fakeprov", "m2")
    assert cap["stream_mode"] == "staged"
    assert cap["tool_protocol"] == "function_calling"


# ---------------------------------------------------------------- 选择解析
def test_selection_resolution_chain(mp_store, monkeypatch):
    mp.save_role_route("default", "deepseek", "deepseek-flash")
    sel = model_router.resolve_selection("planner")
    assert sel["provider"] == "deepseek"
    assert sel["source"] == "role:default"
    # 无 key 平台 needs_config 诚实呈现，不可运行
    assert sel["needs_config"] is True and sel["runnable"] is False
    assert sel["stream_mode"] == "stream_full"
    # 角色覆盖优先于全局默认
    mp.save_role_route("executor_decider", "openai", "gpt-4o-mini")
    sel = model_router.resolve_selection("executor_decider")
    assert sel["provider"] == "openai"
    assert sel["source"] == "role:executor_decider"
    assert model_router.resolve_selection("planner")["provider"] == "deepseek"
    # 清除角色默认 → 回退场景 default 路由
    mp.save_role_route("default", "")
    mp.save_role_route("executor_decider", "")
    mp.save_routes({"default": {"provider": "deepseek",
                                "model": "deepseek-flash"}})
    sel = model_router.resolve_selection("executor_decider")
    assert sel["provider"] == "deepseek"
    assert sel["source"] == "scene:default"


def test_selection_qoder_pat_gate(mp_store, monkeypatch):
    mp.save_role_route("default", "qoder", "Ultimate")
    monkeypatch.setattr(runner, "sdk_status", lambda: {
        "available": False, "pat_configured": False,
        "reason": "未配置 PAT（QODER_PERSONAL_ACCESS_TOKEN）"})
    sel = model_router.resolve_selection("executor_decider")
    assert sel["provider"] == "qoder"
    assert sel["needs_config"] is True and sel["runnable"] is False
    assert "未配置 PAT" in sel["reason"]
    assert sel["stream_mode"] == "staged"


# ---------------------------------------------------------------- 网关适配器
class _StubBridge:
    def __init__(self):
        self.calls = []
        self.budget_exhausted = False
        self.control_request = None
        self._registry_to_visible = {}

    def registry_name(self, name):
        n = str(name or "")
        for pre in ("mcp__cp__", "cp__"):
            if n.startswith(pre):
                n = n[len(pre):]
        return n or None

    def openai_tool_defs(self):
        return [{"type": "function", "function": {
            "name": "search_hotspots", "description": "查热点",
            "parameters": {"type": "object", "properties": {}}}}]

    def tool_catalog_text(self):
        return "- search_hotspots(market)：查热点"

    def execute_tool_call(self, name, args, call_id=None):
        self.calls.append((name, args, call_id))
        return ("[工具结果] search_hotspots 成功。evidence_id=ev_x", False)


class _RecordingSink:
    def __init__(self):
        self.events = []
        self.final_text = ""

    def turn_start(self, turn):
        self.events.append(("turn_start", turn))

    def status(self, status, detail=""):
        self.events.append(("status", status))

    def text_delta(self, text):
        self.events.append(("text_delta", text))

    def flush_text(self, as_answer, override=None):
        self.events.append(("flush_text", as_answer, override))

    def tool_args(self, call_id, name, args_text):
        self.events.append(("tool_args", call_id, name, args_text))

    def tool_call(self, call_id, name, args):
        self.events.append(("tool_call", call_id, name, args))

    def turn_end(self, turn, tool_calls, commentary_override=None):
        self.events.append(("turn_end", turn, tool_calls,
                            commentary_override))

    def sample_end(self, final_text, finish_reason="", usage=None):
        self.final_text = final_text
        self.events.append(("sample_end", final_text))


def _stream_client():
    def stream_transport(messages, tools, max_tokens):
        if any(m.get("role") == "tool" for m in messages):
            yield {"choices": [{"delta": {"content": "结论：值得做"}}]}
            yield {"choices": [], "usage": {"prompt_tokens": 20,
                                            "completion_tokens": 8}}
            return
        yield {"choices": [{"delta": {"content": "先查热点"}}]}
        yield {"choices": [{"delta": {"tool_calls": [
            {"index": 0, "id": "call_1", "function": {
                "name": "search_hotspots", "arguments": "{\"market\":"}}]}}]}
        yield {"choices": [{"delta": {"tool_calls": [
            {"index": 0, "function": {"arguments": "\"all\"}"}}]}}]}

    cfg = LLMConfig(provider="deepseek", model="deepseek-flash",
                    litellm_model="deepseek/deepseek-flash",
                    api_key="test-key", fallbacks=[])
    return LLMClient(config=cfg, stream_transport=stream_transport)


def test_gateway_adapter_stream_full():
    bridge = _StubBridge()
    sink = _RecordingSink()
    sel = {"provider": "deepseek", "model": "deepseek-flash",
           "model_label": "deepseek/deepseek-flash",
           "stream_mode": "stream_full",
           "tool_protocol": "function_calling", "transport": "gateway",
           "source": "role:default", "route": {}}
    adapter = model_router.GatewayAdapter(sel, client=_stream_client())
    out = adapter.run(system_prompt="sys", prompt="看看热点", bridge=bridge,
                      sink=sink, control_check=lambda: None)
    assert out["final_text"] == "结论：值得做"
    assert bridge.calls == [("search_hotspots", {"market": "all"},
                             "call_1")]
    args_events = [e for e in sink.events if e[0] == "tool_args"]
    assert args_events[0][3] == ""  # 占位卡
    assert args_events[-1][3] == "{\"market\":\"all\"}"  # 累积全文
    assert any(e[0] == "flush_text" and e[1] is False
               for e in sink.events)
    assert out["usage"].get("prompt_tokens") == 20


def test_gateway_adapter_staged_and_prompt_json():
    bridge = _StubBridge()
    sink = _RecordingSink()

    class _StagedClient:
        usage = {"cost_cny": 0.01}

        def __init__(self):
            self.n = 0

        def chat(self, messages, tools=None, **kw):
            self.n += 1
            if self.n == 1:
                return {"content": "", "tool_calls": [
                    {"id": "c1", "name": "search_hotspots",
                     "arguments": {"market": "all"}}]}
            return {"content": "结论：值得做", "tool_calls": []}

    sel = {"provider": "muse_bridge", "model": "m",
           "model_label": "muse_bridge/m", "stream_mode": "staged",
           "tool_protocol": "function_calling", "transport": "gateway",
           "source": "env", "route": {}}
    adapter = model_router.GatewayAdapter(sel, client=_StagedClient())
    out = adapter.run(system_prompt="sys", prompt="看看热点", bridge=bridge,
                      sink=sink, control_check=lambda: None)
    assert out["final_text"] == "结论：值得做"
    assert bridge.calls and bridge.calls[0][0] == "search_hotspots"
    assert any(e[0] == "status" and e[1] == "sampling"
               for e in sink.events)
    # staged：整段文本单次下发，不伪造 token delta
    deltas = [e for e in sink.events if e[0] == "text_delta"]
    assert deltas == [("text_delta", "结论：值得做")]

    # prompt_json：文本流 + 轮末 JSON 解析，commentary 去 JSON 化
    bridge2 = _StubBridge()
    sink2 = _RecordingSink()

    def stream_transport(messages, tools, max_tokens):
        if any("工具观察" in str(m.get("content") or "")
               for m in messages):
            yield "结论：值得做"
            return
        yield ("先查一下热点{\"tool_calls\":[{\"name\":\"search_hotspots\","
               "\"arguments\":{\"market\":\"all\"}}]}")

    cfg = LLMConfig(provider="fakeprov", model="m1",
                    litellm_model="fakeprov/m1", api_key="k", fallbacks=[])
    client = LLMClient(config=cfg, stream_transport=stream_transport)
    sel2 = {"provider": "fakeprov", "model": "m1",
            "model_label": "fakeprov/m1", "stream_mode": "stream_text",
            "tool_protocol": "prompt_json", "transport": "gateway",
            "source": "env", "route": {}}
    adapter2 = model_router.GatewayAdapter(sel2, client=client)
    out2 = adapter2.run(system_prompt="sys", prompt="看看热点",
                        bridge=bridge2, sink=sink2,
                        control_check=lambda: None)
    assert out2["final_text"] == "结论：值得做"
    assert bridge2.calls[0][0] == "search_hotspots"
    turn_ends = [e for e in sink2.events if e[0] == "turn_end"]
    assert turn_ends and turn_ends[0][3] == "先查一下热点"


# ---------------------------------------------------------------- 切换验收
def _gateway_fake_client():
    def transport(messages, tools, max_tokens):
        sys_text = " ".join(str(m.get("content") or "")
                            for m in messages if m.get("role") == "system")
        if "意图识别器" in sys_text:
            content = json.dumps(
                {"intent": "hotspot", "confidence": 0.9,
                 "rationale": "热点趋势判断", "route": "full_loop"},
                ensure_ascii=False)
        else:
            content = "结论：值得做"
        return {"choices": [{"message": {"content": content,
                                         "tool_calls": []},
                             "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5}}

    def stream_transport(messages, tools, max_tokens):
        if any(m.get("role") == "tool" for m in messages):
            yield {"choices": [{"delta": {
                "content": "结论：热点需求真实存在，值得跟进。\n\n缺口：无。"}}]}
            yield {"choices": [], "usage": {"prompt_tokens": 30,
                                            "completion_tokens": 12}}
            return
        yield {"choices": [{"delta": {
            "content": "拆解：先查热点需求，再交叉验证数据源。"}}]}
        yield {"choices": [{"delta": {"tool_calls": [
            {"index": 0, "id": "call_plan", "function": {
                "name": "update_plan",
                "arguments": json.dumps({"steps": [
                    {"step_id": "m1", "title": "查热点需求",
                     "status": "in_progress"},
                    {"step_id": "m2", "title": "交叉验证数据源",
                     "status": "pending"}]}, ensure_ascii=False)}}]}}]}
        yield {"choices": [{"delta": {"tool_calls": [
            {"index": 1, "id": "call_hot", "function": {
                "name": "search_hotspots",
                "arguments": "{\"market\": \"all\", \"limit\": 3}"}}]}}]}

    cfg = LLMConfig(provider="deepseek", model="deepseek-flash",
                    litellm_model="deepseek/deepseek-flash",
                    api_key="test-key", fallbacks=[])
    return LLMClient(config=cfg, transport=transport,
                     stream_transport=stream_transport)


def test_switch_to_gateway_model_event_structure(client, monkeypatch):
    """切换到第二模型（DeepSeek 网关）跑同一问题：事件结构与 Qoder
    路径一致（三段顺序、decider_source、结论口径）。"""
    sel = {"provider": "deepseek", "model": "deepseek-flash",
           "model_label": "deepseek/deepseek-flash", "configured": True,
           "needs_config": False, "runnable": True, "reason": "",
           "source": "role:default", "role": "executor_decider",
           "stream_mode": "stream_full",
           "tool_protocol": "function_calling", "transport": "gateway",
           "route": {"provider": "deepseek", "model": "deepseek-flash",
                     "configured": True}}
    monkeypatch.setattr(model_router, "resolve_selection",
                        lambda role="executor_decider": dict(sel))
    monkeypatch.setattr(sup, "MODEL_GATEWAY_CLIENT_FACTORY",
                        _gateway_fake_client)
    _task_id, run_id = store.create_task_run(
        "routing-tester", CreateTaskRequest(
            instruction="看看热点趋势并给出判断"))
    sup.execute_run(run_id)
    run = store.get_run(run_id)
    assert run["run_status"] == "completed", run
    evs = agent_events.list_events(run_id, after_seq=0, limit=1000)
    types = [e["type"] for e in evs]
    # 关键事件子序列顺序与 Qoder 路径一致
    order = ["run.started", "intent.identified", "plan.updated",
             "tool.started", "conclusion.emitted"]
    idxs = [types.index(t) for t in order]
    assert idxs == sorted(idxs), types
    started = _payloads(run_id, "run.started")
    assert any(p.get("model") == "deepseek/deepseek-flash"
               and p.get("stream_mode") == "stream_full"
               and p.get("execution_mode") == "model_loop"
               for p in started)
    intents = _payloads(run_id, "intent.identified")
    assert intents[0]["intent"] == "hotspot"
    assert intents[0]["source"] == "model"
    idx_tool = types.index("tool.started")
    decomp = [e for e in evs[:idx_tool] if e["type"] == "plan.updated"
              and any(s.get("title") == "交叉验证数据源"
                      and s.get("status") == "pending"
                      for s in (e.get("payload") or {}).get("steps") or [])]
    assert decomp
    tool_started = _payloads(run_id, "tool.started")
    assert tool_started and all(
        p.get("decider_source") == "model" for p in tool_started)
    conclusions = _payloads(run_id, "conclusion.emitted")
    assert conclusions[-1]["execution_mode"] == "model_loop"
    assert conclusions[-1]["model"] == "deepseek/deepseek-flash"
    assert conclusions[-1]["stream_mode"] == "stream_full"
    snap = run.get("config_snapshot") or {}
    if isinstance(snap, str):
        snap = json.loads(snap)
    assert snap.get("model") == "deepseek/deepseek-flash"
    assert snap.get("stream_mode") == "stream_full"
    budget = store.get_budget(run_id)
    assert budget["used"]["credits_used"] > 0


# ---------------------------------------------------------------- API
def test_model_selection_api(client, mp_store):
    r = client.get("/api/admin/model-providers/selection")
    assert r.status_code == 200, r.text
    data = r.json()
    deepseek = next(p for p in data["providers"]
                    if p["provider"] == "deepseek")
    assert deepseek["models"][0]["stream_mode"] == "stream_full"
    assert "executor_decider" in data["roles"]
    # PUT /routes 持久化 role_routes 并回读
    r = client.put("/api/admin/model-providers/routes", json={
        "role_routes": {"default": {"provider": "deepseek",
                                    "model": "deepseek-flash"},
                        "planner": {"provider": "openai",
                                    "model": "gpt-4o-mini"}}})
    assert r.status_code == 200, r.text
    assert r.json()["role_routes"]["default"]["provider"] == "deepseek"
    r = client.get("/api/admin/model-providers/routes")
    assert r.json()["role_routes"]["planner"]["provider"] == "openai"
    assert r.json()["role_effective"]["planner"]["provider"] == "openai"
    # presets/status 下发 role_routes 与档位
    r = client.get("/api/admin/model-providers/presets")
    body = r.json()
    assert body["role_routes"]["default"]["provider"] == "deepseek"
    ds = next(i for i in body["items"] if i["id"] == "deepseek")
    assert ds["models"][0]["stream_mode"] == "stream_full"
    r = client.get("/api/admin/model-providers/status")
    assert r.json()["roles"]["default"]["provider"] == "deepseek"
    # PUT /selection 角色覆盖
    r = client.put("/api/admin/model-providers/selection", json={
        "scope": "role", "role": "conclusion", "provider": "deepseek",
        "model": "deepseek-flash"})
    assert r.status_code == 200, r.text
    assert r.json()["effective"]["conclusion"]["provider"] == "deepseek"
    # 无 key 平台 needs_config 明示
    r = client.get("/api/admin/model-providers/selection")
    ds = next(p for p in r.json()["providers"]
              if p["provider"] == "deepseek")
    assert ds["needs_config"] is True
