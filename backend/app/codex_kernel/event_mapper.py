"""事件映射器：app-server 通知 → agent_run_events（P1 方案 §1.3）。

落库复用 agent_events.emit（seq 由底座事务内单调分配、落库后经
agent_event_bus 扇出 SSE）；映射器只做 type 映射与 payload 结构化，
保留原始通知全量便于回放与契约测试。未知 type 以 unknown_passthrough
落库透传。断线补齐：thread/read 对账，缺口以 gap_recovered 标注；
对账失败由 supervisor 标 interrupted 诚实终态。
"""
from __future__ import annotations

import time
from typing import Optional

from . import tool_result_parser

TYPE_MAP = {
    "turn/started": "turn_started",
    "turn/plan/updated": "plan_updated",
    "item/started": "item_started",
    "item/completed": "item_completed",
    "item/agentMessage/delta": "message_delta",
    "item/reasoning/summaryTextDelta": "reasoning_delta",
    "item/reasoning/summaryPartAdded": "reasoning_delta",
    "item/reasoning/textDelta": "reasoning_delta",
    "item/plan/delta": "plan_delta",
    "item/mcpToolCall/progress": "tool_progress",
    "thread/tokenUsage/updated": "token_usage",
    "turn/diff/updated": "turn_diff",
    "turn/completed": "turn_completed",
    "error": "engine_error",
    "warning": "engine_warning",
    "thread/started": "thread_started",
    "item/commandExecution/outputDelta": "tool_progress",
    "item/fileChange/patchUpdated": "turn_diff",
}

CONTENT_TYPES = {"reasoning_delta", "message_delta", "plan_delta",
                 "plan_updated", "item_started"}

# 已知噪声通知：前端忽略渲染、无回放价值，却落库+SSE 传输并重置
# 心跳计时（2026-12-24 性能基线：unknown_passthrough 2,669 条中
# 以下五类占 2,555 条）。映射层直接丢弃且不 touch 心跳，让等待态
# 心跳按真实静默触发；真正未知方法仍 unknown_passthrough 透传。
NOISE_METHODS = {
    "mcpServer/startupStatus/updated",
    "deprecationNotice",
    "thread/status/changed",
    "account/rateLimits/updated",
    "thread/readState/changed",
    "configWarning",
    "remoteControl/status/changed",
}


def map_type(method: str) -> str:
    return TYPE_MAP.get(method, "unknown_passthrough")


class RunEventState:
    """单 run 映射状态：终态判定与指标所需的最小累积。"""

    def __init__(self, run_id: str):
        self.run_id = run_id
        self.thread_id = ""
        self.turn_id = ""
        self.started_mono = time.monotonic()
        self.first_content_s: Optional[float] = None
        self.message_text = ""
        self.reasoning_deltas = 0
        self.delegate: Optional[dict] = None       # delegate 解析结果 data
        self.delegate_parse_error: Optional[dict] = None
        self.tool_calls: list[dict] = []
        self.turn_status: Optional[str] = None
        self.turn_error: Optional[dict] = None
        self.token_usage: list[dict] = []
        self.seen_item_ids: set[str] = set()
        self.completed_item_ids: set[str] = set()


class EventMapper:
    def __init__(self, emit_fn=None, touch_fn=None):
        self._emit_fn = emit_fn
        self._touch_fn = touch_fn

    def _emit(self, run_id: str, etype: str, payload: dict) -> dict:
        if self._emit_fn is not None:
            ev = self._emit_fn(run_id, etype, payload)
        else:
            from .. import agent_events
            ev = agent_events.emit(run_id, etype, payload,
                                   agent_role="codex_kernel")
        if self._touch_fn is not None:
            tool = payload.get("tool") or payload.get("active_tool")
            self._touch_fn(run_id, tool)
        return ev

    def handle(self, state: RunEventState, method: str,
               params: dict) -> dict:
        """映射一条通知并落库，返回事件 dict。"""
        params = params or {}
        if method in NOISE_METHODS:
            return {}
        etype = map_type(method)
        payload: dict = {"codex_method": method, "codex_params": params}
        turn = params.get("turn") or {}
        item = params.get("item") or {}
        if turn.get("id"):
            payload["turn_id"] = turn["id"]
            state.turn_id = turn["id"]
        if params.get("turnId"):
            payload["turn_id"] = params["turnId"]
        if params.get("threadId"):
            payload["thread_id"] = params["threadId"]
            state.thread_id = params["threadId"]
        if item:
            payload["item_type"] = item.get("type")
            payload["item_id"] = item.get("id")
            if item.get("id"):
                state.seen_item_ids.add(str(item["id"]))
            if item.get("tool"):
                payload["tool"] = item["tool"]
            if item.get("server"):
                payload["server"] = item["server"]
        delta = params.get("delta")
        if isinstance(delta, str):
            payload["text_delta"] = delta
        if etype == "reasoning_delta":
            state.reasoning_deltas += 1
            payload.setdefault("text_delta", delta or "")
        if etype == "message_delta" and isinstance(delta, str):
            state.message_text += delta
        if etype == "plan_updated":
            payload["plan"] = params.get("plan") or turn.get("plan") or []
            payload["explanation"] = params.get("explanation")
        if etype == "token_usage":
            usage = params.get("tokenUsage") or params.get("usage") or {}
            payload["token_usage"] = usage
            state.token_usage.append(usage)
        if etype in ("engine_error", "engine_warning"):
            payload["message"] = (params.get("message")
                                  or (params.get("error") or {}).get("message")
                                  or "引擎报告异常，请稍后重试")
            payload["human_summary"] = "引擎异常已记录，可重试本轮任务"
        if method == "item/completed" and item:
            if item.get("id"):
                state.completed_item_ids.add(str(item["id"]))
            if item.get("type") == "agentMessage" and item.get("text"):
                payload["text"] = item["text"]
                if not state.message_text:
                    state.message_text = item["text"]
            if item.get("type") == "mcpToolCall":
                payload["tool"] = item.get("tool")
                payload["status"] = item.get("status")
                payload["duration_ms"] = item.get("durationMs")
                state.tool_calls.append({
                    "tool": item.get("tool"), "server": item.get("server"),
                    "status": item.get("status"),
                    "duration_ms": item.get("durationMs")})
                if item.get("tool") == "delegate_qoder":
                    self._absorb_delegate(state, item, payload)
        if method == "turn/completed":
            state.turn_status = turn.get("status")
            state.turn_error = turn.get("error")
            payload["turn_status"] = state.turn_status
            payload["turn_error"] = state.turn_error
        if state.first_content_s is None and etype in CONTENT_TYPES:
            if etype != "item_started" or (item.get("type") not in
                                           ("userMessage", None)):
                state.first_content_s = round(
                    time.monotonic() - state.started_mono, 3)
        return self._emit(state.run_id, etype, payload)

    def _absorb_delegate(self, state: RunEventState, item: dict,
                         payload: dict) -> None:
        result = item.get("result")
        parsed = tool_result_parser.parse_delegate_output(result)
        if parsed.ok:
            state.delegate = parsed.data
            payload["delegate_status"] = (parsed.data or {}).get("status")
            payload["delegate_credits"] = (parsed.data or {}).get("credits")
            payload["delegate_evidence_count"] = len(
                (parsed.data or {}).get("evidence") or [])
        else:
            state.delegate_parse_error = {
                "error_kind": parsed.error_kind, "error": parsed.error,
                "raw_excerpt": parsed.raw_excerpt[:500]}
            payload["delegate_parse_error"] = state.delegate_parse_error

    # ------------------------------------------------------------ 断线补齐
    def reconcile(self, state: RunEventState, thread_snapshot: dict) -> dict:
        """thread/read 快照与已落事件对账：补齐缺失 item 终态。

        返回 {recovered: n, turn_status}；补齐事件以 gap_recovered 标注
        来源=thread/read 快照。快照无该 turn 或解析失败时抛 ValueError，
        调用方标 interrupted。
        """
        thread = (thread_snapshot or {}).get("thread") or thread_snapshot or {}
        turns = thread.get("turns") or []
        target = None
        for t in turns:
            if state.turn_id and t.get("id") == state.turn_id:
                target = t
                break
        if target is None and turns:
            target = turns[-1]
        if target is None:
            raise ValueError("thread/read 快照无 turn 数据")
        recovered = 0
        for item in target.get("items") or []:
            iid = str(item.get("id") or "")
            if iid and iid not in state.completed_item_ids:
                self._emit(state.run_id, "gap_recovered", {
                    "source": "thread/read", "item_id": iid,
                    "item_type": item.get("type"),
                    "tool": item.get("tool"),
                    "note": "断线补齐：item 终态由 thread/read 快照恢复"})
                state.completed_item_ids.add(iid)
                recovered += 1
                if item.get("type") == "mcpToolCall" and \
                        item.get("tool") == "delegate_qoder" and \
                        state.delegate is None:
                    self._absorb_delegate(state, item, {})
        status = target.get("status")
        if status:
            state.turn_status = status
        return {"recovered": recovered, "turn_status": status}
