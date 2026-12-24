"""事件回放映射测试：P0 qoder-*.jsonl 真实通知回放 → PG 事件。

断言：type 映射符合 §1.3 表、seq 单调无缺口、reasoning_delta 落库、
未知 type 以 unknown_passthrough 透传、断线补齐 gap_recovered。
"""
import json
import os

from app import agent_events, agent_run_store as store
from app.agent_dto import CreateTaskRequest
from app.codex_kernel.event_mapper import EventMapper, RunEventState, map_type

# P0 回放证据随仓 vendored（原 spike 目录不在仓库内，CI 无此文件）
_SPIKE_EVIDENCE = os.path.join(os.path.dirname(__file__), "fixtures")


def _make_run():
    _task_id, run_id = store.create_task_run(
        "owner1", CreateTaskRequest(instruction="猫砂现在值不值得做"))
    return run_id


def _load_notifications(name):
    path = os.path.join(_SPIKE_EVIDENCE, name)
    out = []
    for line in open(path, encoding="utf-8"):
        row = json.loads(line)
        msg = row.get("msg") or {}
        if msg.get("method") and msg.get("id") is None:
            out.append((msg["method"], msg.get("params") or {}))
    return out


def test_type_map_table():
    assert map_type("turn/started") == "turn_started"
    assert map_type("turn/plan/updated") == "plan_updated"
    assert map_type("item/agentMessage/delta") == "message_delta"
    assert map_type("item/reasoning/summaryTextDelta") == "reasoning_delta"
    assert map_type("item/mcpToolCall/progress") == "tool_progress"
    assert map_type("thread/tokenUsage/updated") == "token_usage"
    assert map_type("turn/completed") == "turn_completed"
    assert map_type("some/future/method") == "unknown_passthrough"


def test_replay_p0_selection_events():
    run_id = _make_run()
    mapper = EventMapper()
    state = RunEventState(run_id)
    notifs = _load_notifications("qoder-selection.jsonl")
    assert notifs, "P0 证据缺失"
    for method, params in notifs:
        if method == "host/heartbeat":
            continue  # P0 合成心跳非 app-server 通知
        mapper.handle(state, method, params)
    events = agent_events.list_events(run_id, after_seq=0, limit=5000)
    seqs = [e["seq"] for e in events]
    assert seqs == list(range(1, len(seqs) + 1)), "seq 必须单调无缺口"
    types = {e["type"] for e in events}
    assert "reasoning_delta" in types
    assert "turn_completed" in types
    assert state.reasoning_deltas > 0
    assert state.delegate is not None, "delegate 结果应被映射器吸收"
    assert state.delegate.get("credits")
    assert state.turn_status == "completed"


def test_unknown_passthrough_and_gap_recovered():
    run_id = _make_run()
    mapper = EventMapper()
    state = RunEventState(run_id)
    state.turn_id = "turn_x"
    mapper.handle(state, "item/started",
                  {"item": {"id": "i1", "type": "mcpToolCall",
                            "tool": "analyze_selection"}})
    mapper.handle(state, "item/completed",
                  {"item": {"id": "i1", "type": "mcpToolCall",
                            "tool": "analyze_selection",
                            "status": "completed"}})
    mapper.handle(state, "future/unknown/method", {"foo": "bar"})
    result = mapper.reconcile(state, {"thread": {"turns": [{
        "id": "turn_x", "status": "completed",
        "items": [{"id": "i1", "type": "mcpToolCall",
                   "tool": "analyze_selection"},
                  {"id": "i2", "type": "agentMessage"}]}]}})
    assert result["recovered"] == 1
    events = agent_events.list_events(run_id, after_seq=0, limit=100)
    types = [e["type"] for e in events]
    assert "unknown_passthrough" in types
    assert "gap_recovered" in types
    gap = next(e for e in events if e["type"] == "gap_recovered")
    assert gap["payload"]["source"] == "thread/read"


def test_known_noise_methods_dropped_not_persisted():
    run_id = _make_run()
    mapper = EventMapper()
    state = RunEventState(run_id)
    for method in ("deprecationNotice", "account/rateLimits/updated",
                   "mcpServer/startupStatus/updated",
                   "thread/status/changed"):
        assert mapper.handle(state, method, {"x": 1}) == {}
    mapper.handle(state, "future/unknown/method", {"foo": "bar"})
    events = agent_events.list_events(run_id, after_seq=0, limit=100)
    types = [e["type"] for e in events]
    # 噪声不落库；真正未知方法仍透传（seq 无缺口由底座保证）
    assert types.count("unknown_passthrough") == 1


def test_reconcile_failure_raises():
    run_id = _make_run()
    mapper = EventMapper()
    state = RunEventState(run_id)
    try:
        mapper.reconcile(state, {"thread": {"turns": []}})
        raise AssertionError("应抛 ValueError")
    except ValueError:
        pass
