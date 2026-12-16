"""协作式取消令牌树（Codex 工作台后端线）。

语义：每个运行一棵令牌树（run 根令牌 → step 子令牌 → tool/LLM
子令牌）。取消沿树向下传播：在途工具/流式 LLM 在轮询点收到信号后
尽快收场；迟到结果由调用方按 fencing/unknown 语义丢弃，不触发
写动作（与 agent_controls.guard_late_result 配合）。

取消是协作式的：令牌只发信号，不强杀线程；无法中断的在途写动作
由 finalize_cancel 记 unknown 待对账，绝不假装已撤销。
"""
from __future__ import annotations

import threading
from typing import Callable, Optional


class CancelledError(Exception):
    """令牌已取消（调用方应收场并丢弃迟到结果）。"""


class CancelToken:
    """可分叉的取消令牌：父取消 → 全部子令牌取消。"""

    def __init__(self, name: str = "", parent: Optional["CancelToken"] = None):
        self.name = name
        self._parent = parent
        self._event = threading.Event()
        self._lock = threading.Lock()
        self._children: list[CancelToken] = []
        self._callbacks: list[Callable[[str], None]] = []
        self.reason = ""
        if parent is not None:
            parent._adopt(self)

    def _adopt(self, child: "CancelToken") -> None:
        with self._lock:
            self._children.append(child)
            already = self._event.is_set()
            reason = self.reason
        if already:
            child.cancel(reason or "parent_cancelled")

    def child(self, name: str = "") -> "CancelToken":
        return CancelToken(name=name, parent=self)

    def on_cancel(self, fn: Callable[[str], None]) -> None:
        with self._lock:
            self._callbacks.append(fn)
            already = self._event.is_set()
            reason = self.reason
        if already:
            try:
                fn(reason)
            except Exception:
                pass

    def cancel(self, reason: str = "cancelled") -> bool:
        """取消本令牌并传播到全部子令牌；返回是否为首次取消。"""
        with self._lock:
            if self._event.is_set():
                return False
            self.reason = reason or "cancelled"
            self._event.set()
            children = list(self._children)
            callbacks = list(self._callbacks)
        for cb in callbacks:
            try:
                cb(self.reason)
            except Exception:
                pass
        for ch in children:
            ch.cancel(self.reason)
        return True

    def is_cancelled(self) -> bool:
        if self._event.is_set():
            return True
        return bool(self._parent and self._parent.is_cancelled())

    def raise_if_cancelled(self) -> None:
        if self.is_cancelled():
            raise CancelledError(self.reason or "cancelled")

    def wait(self, timeout: Optional[float] = None) -> bool:
        """等待取消信号（True=已取消）。父令牌取消经传播置位本事件。"""
        return self._event.wait(timeout)


# ---------------------------------------------------------------- 运行注册表
_registry: dict[str, CancelToken] = {}
_registry_lock = threading.Lock()


def register_run(run_id: str) -> CancelToken:
    """为运行注册根令牌（重复注册返回既有令牌，不重置已发取消）。"""
    with _registry_lock:
        tok = _registry.get(run_id)
        if tok is None:
            tok = CancelToken(name=f"run:{run_id}")
            _registry[run_id] = tok
    # Qoder 子进程终止钩子：取消信号到达即终止在途 CLI 调用
    def _kill_qoder(_reason, _rid=run_id):
        try:
            from .agents.model_providers import cancel_qoder
            cancel_qoder(_rid)
        except Exception:
            pass
    tok.on_cancel(_kill_qoder)
    return tok


def get_run_token(run_id: str) -> Optional[CancelToken]:
    with _registry_lock:
        return _registry.get(run_id)


def ensure_run_token(run_id: str) -> CancelToken:
    tok = get_run_token(run_id)
    return tok if tok is not None else register_run(run_id)


def cancel_run(run_id: str, reason: str = "cancelled_by_user") -> bool:
    """向运行根令牌发取消信号（无注册令牌时建一个已取消令牌，
    使后续 ensure 拿到的也是取消态，防竞态漏检）。"""
    tok = ensure_run_token(run_id)
    return tok.cancel(reason)


def unregister_run(run_id: str) -> None:
    with _registry_lock:
        _registry.pop(run_id, None)


__all__ = [
    "CancelToken", "CancelledError", "register_run", "get_run_token",
    "ensure_run_token", "cancel_run", "unregister_run",
]
