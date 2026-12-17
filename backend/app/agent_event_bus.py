"""进程内事件总线（丝滑度改造 S4：SSE 即时推送，替代 2s DB 轮询网格）。

机制借鉴（按模式重写，未复制源码）：
- openai/codex 的 SQ/EQ 事件通道模式（Apache-2.0）：核心事件经单一
  通道即时投递给订阅者，通道有界、过载有信号，通知面稳定定序；
- OpenAI Agents SDK 的单队列定序模式（MIT）：事件经单一
  asyncio.Queue 顺序投递，流排空才判完成。

设计：
- 事件真源仍为 agent_run_events 表；总线只是 commit 后的即时投递
  通道，DB 对账（SSE 层周期补拉）兜底溢出/跨进程遗漏；
- register_loop(loop)：SSE handler 首次调用时绑定事件循环；
- subscribe(run_id)：返回有界 asyncio.Queue（512）；溢出时丢弃
  最旧事件并置 overflow 标记（pop_overflow 读取后清除），SSE 层
  据此立即 DB 对账；
- publish(event)：线程安全，经 loop.call_soon_threadsafe 投递；
  无 loop（无 SSE 连接/测试直调）时静默跳过——事件已落库，
  后续订阅经 DB 重放补齐，不丢。
"""
from __future__ import annotations

import asyncio
import threading

_MAX_QUEUE = 512

_lock = threading.Lock()
_loop = None
_subscribers: dict = {}   # run_id -> set[asyncio.Queue]
_overflow: dict = {}      # id(queue) -> True（溢出待对账标记）


def register_loop(loop) -> None:
    """绑定事件循环（SSE handler 首次调用时）。loop 已关闭则替换。"""
    global _loop
    with _lock:
        if _loop is None or _loop.is_closed():
            _loop = loop


def subscribe(run_id: str) -> asyncio.Queue:
    """订阅某 run 的事件流，返回有界队列（事件 dict 原样投递）。"""
    q: asyncio.Queue = asyncio.Queue(maxsize=_MAX_QUEUE)
    with _lock:
        _subscribers.setdefault(run_id, set()).add(q)
    return q


def unsubscribe(run_id: str, q: asyncio.Queue) -> None:
    """退订并清理溢出标记（SSE 断开/终态关闭时调用）。"""
    with _lock:
        subs = _subscribers.get(run_id)
        if subs is not None:
            subs.discard(q)
            if not subs:
                _subscribers.pop(run_id, None)
        _overflow.pop(id(q), None)


def pop_overflow(q: asyncio.Queue) -> bool:
    """读取并清除队列溢出标记（True=曾丢弃最旧事件，须 DB 对账）。"""
    with _lock:
        return bool(_overflow.pop(id(q), False))


def _deliver(event: dict) -> None:
    """在事件循环线程内投递：满则丢弃最旧并标记溢出，保最新事件。"""
    run_id = event.get("run_id")
    with _lock:
        queues = list(_subscribers.get(run_id) or ())
    for q in queues:
        if q.full():
            try:
                q.get_nowait()
            except asyncio.QueueEmpty:
                pass
            with _lock:
                _overflow[id(q)] = True
        try:
            q.put_nowait(event)
        except asyncio.QueueFull:  # 极端竞态：标记溢出交对账兜底
            with _lock:
                _overflow[id(q)] = True


def publish(event: dict) -> None:
    """线程安全发布已 commit 的事件；无 loop 时静默跳过（DB 可重放）。"""
    if not event or not event.get("run_id"):
        return
    with _lock:
        loop = _loop
        has_subs = bool(_subscribers.get(event["run_id"]))
    if loop is None or loop.is_closed() or not has_subs:
        return
    try:
        loop.call_soon_threadsafe(_deliver, event)
    except RuntimeError:
        # loop 正在关闭：事件已落库，订阅者重连经 DB 重放补齐
        pass
