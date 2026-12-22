"""Qoder commentary 桥接：sink 流式事件 → PG（P1 方案 §1.7）。

Codex 不转发 MCP progress，前端思考区拿不到 Qoder 侧流；delegate
server 内的 Qoder runner sink 每产生一条流式事件即经本桥写入 PG
（不经 Codex 协议通道），与 Codex 事件共用 seq 序列（底座统一分配）。
降级：commentary 捕获失败时至少落 turn_boundary 与工具事件。
"""
from __future__ import annotations

import json
import threading
import time
from typing import Optional


def _emit(run_id: str, etype: str, payload: dict, touch_fn=None) -> None:
    if not run_id:
        return
    try:
        from .. import agent_events
        agent_events.emit(run_id, etype, payload, agent_role="delegate_qoder")
        if touch_fn is not None:
            touch_fn(run_id, payload.get("tool_name"))
    except Exception:
        # 桥接失败不中断委托执行；turn_boundary 兜底在 sink 层重试
        pass


class DelegateSink:
    """qoder_sdk_runner sink 协议实现（与 P0 _DelegateSink 同构）。

    方法面：turn_start/status/text_delta/flush_text/tool_args/tool_call/
    turn_end/sample_end。commentary = 调工具前的意图摘要文本
    （flush_text as_answer=False 的缓冲），落 delegate_commentary。
    """

    def __init__(self, run_id: str, touch_fn=None):
        self.run_id = run_id
        self.touch_fn = touch_fn
        self.text_parts: list[str] = []
        self.tool_calls: list[dict] = []
        self.commentaries: list[str] = []
        self._delta_buf = ""
        self._t0 = time.monotonic()
        self._lock = threading.Lock()
        self._tool_started_at: dict[str, float] = {}
        self._credits_so_far = 0.0

    # ------------------------------------------------------------ sink 面
    def turn_start(self, turn) -> None:
        _emit(self.run_id, "delegate_turn_boundary",
              {"qoder_turn": turn, "phase": "start",
               "credits_so_far": self._credits_so_far}, self.touch_fn)

    def status(self, s, detail="") -> None:
        _emit(self.run_id, "delegate_turn_boundary",
              {"phase": "status", "status": str(s),
               "detail": str(detail)[:200]}, self.touch_fn)

    def text_delta(self, ch) -> None:
        self._delta_buf += str(ch)

    def flush_text(self, as_answer) -> None:
        buf = self._delta_buf
        self._delta_buf = ""
        if buf.strip() and not as_answer:
            text = buf.strip()
            self.commentaries.append(text)
            _emit(self.run_id, "delegate_commentary",
                  {"text": text[:2000], "source_label": "执行引擎"},
                  self.touch_fn)

    def tool_args(self, call_id, name, text) -> None:
        pass

    def tool_call(self, call_id, name, args) -> None:
        self.tool_calls.append({"tool": name, "args": args})
        self._tool_started_at[str(call_id)] = time.monotonic()
        _emit(self.run_id, "delegate_tool_started",
              {"tool_name": name,
               "args_summary": json.dumps(args or {}, ensure_ascii=False,
                                          default=str)[:300]},
              self.touch_fn)

    def tool_completed(self, call_id, name, evidence_refs=None,
                       ok=True) -> None:
        started = self._tool_started_at.pop(str(call_id), None)
        duration = int((time.monotonic() - started) * 1000) if started else None
        _emit(self.run_id, "delegate_tool_completed",
              {"tool_name": name, "evidence_refs": evidence_refs or [],
               "duration_ms": duration, "ok": bool(ok)}, self.touch_fn)

    def turn_end(self, turn, tool_calls, commentary_override=None) -> None:
        if commentary_override:
            text = str(commentary_override)
            self.commentaries.append(text)
            _emit(self.run_id, "delegate_commentary",
                  {"text": text[:2000], "qoder_turn": turn,
                   "source_label": "执行引擎"}, self.touch_fn)
        # 本轮工具调用以 turn 边界兜底落 completed（无逐工具结果回调时）
        _emit(self.run_id, "delegate_turn_boundary",
              {"qoder_turn": turn, "phase": "end",
               "tool_calls": tool_calls,
               "credits_so_far": self._credits_so_far}, self.touch_fn)

    def sample_end(self, text, stop_reason, usage) -> None:
        if text:
            self.text_parts.append(text)

    # ------------------------------------------------------------ 收尾
    def completed(self, total_credits, artifacts, evidence_refs) -> None:
        self._credits_so_far = float(total_credits or 0)
        _emit(self.run_id, "delegate_completed",
              {"total_credits": self._credits_so_far,
               "artifacts": artifacts or [],
               "evidence_refs": evidence_refs or [],
               "commentary_count": len(self.commentaries),
               "tool_call_count": len(self.tool_calls)}, self.touch_fn)

    def guardrail(self, kind: str, detail: str = "") -> None:
        """护栏命中留痕（delegate_guardrail_tripped，与路由层同名事件）。"""
        _emit(self.run_id, "delegate_guardrail_tripped",
              {"kind": kind, "detail": str(detail)[:300],
               "human_summary": "委托护栏已触发，已按已收集证据诚实收尾"},
              self.touch_fn)

    def summary(self) -> dict:
        return {
            "commentary_count": len(self.commentaries),
            "commentaries": [c[:300] for c in self.commentaries[:12]],
            "tool_calls": [{"tool": t["tool"],
                            "args_preview": json.dumps(
                                t.get("args") or {}, ensure_ascii=False,
                                default=str)[:200]}
                           for t in self.tool_calls],
        }
