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


# ------------------------------------------------------------ 统一取消查询（批 7 D6）
# 语义真源 = CancelToken 树；store 的 cancel_requested/pause_requested
# 标志只是令牌状态的持久化镜像。执行侧只许经本节函数读取消/暂停
# 状态，不许各路径自查令牌或自查标志位。

def _store_or_default(store):
    if store is not None:
        return store
    from . import agent_run_store
    return agent_run_store


def is_cancel_requested(run_id: str, store=None, token=None) -> bool:
    """统一取消查询：令牌优先，store 标志镜像兜底。

    store 可注入（supervisor 的 STORE 替身、loop hooks 的 store）；
    token 可传执行线已持有的根令牌，缺省查进程内注册表。
    """
    tok = token if token is not None else get_run_token(run_id)
    if tok is not None and tok.is_cancelled():
        return True
    st = _store_or_default(store)
    try:
        fn = getattr(st, "is_cancel_requested", None)
        if callable(fn) and fn(run_id):
            return True
    except Exception:
        pass
    try:
        run = st.get_run(run_id) or {}
        if run.get("cancel_requested"):
            return True
        if str(run.get("run_status") or run.get("status") or "") in (
                "cancelling", "cancelled"):
            return True
    except Exception:
        pass
    return False


def is_pause_requested(run_id: str, store=None) -> bool:
    """统一暂停查询：store 镜像标志（暂停无令牌语义，沿用镜像口径）。"""
    st = _store_or_default(store)
    try:
        fn = getattr(st, "is_pause_requested", None)
        if callable(fn) and fn(run_id):
            return True
    except Exception:
        pass
    try:
        run = st.get_run(run_id) or {}
        if run.get("pause_requested"):
            return True
        if str(run.get("run_status") or run.get("status") or "") in (
                "pausing", "paused"):
            return True
    except Exception:
        pass
    return False


def control_state(run_id: str, store=None, token=None) -> str:
    """执行线统一控制查询：返回 "cancel" / "pause" / "continue"。"""
    if is_cancel_requested(run_id, store=store, token=token):
        return "cancel"
    if is_pause_requested(run_id, store=store):
        return "pause"
    return "continue"


def request_cancel(run_id: str, reason: str = "cancelled_by_user",
                   store=None) -> bool:
    """取消命令的唯一写入口：先发令牌信号，再单向写 store 镜像标志。

    cancel_requested 的直写收敛于此（与 agent_controls 的命令路径）：
    其他模块不许直接写该标志。返回令牌是否首次取消。
    """
    first = cancel_run(run_id, reason)
    st = _store_or_default(store)
    try:
        fn = getattr(st, "set_cancel_requested", None)
        if callable(fn):
            fn(run_id, True)
    except Exception:
        pass
    return first


__all__ = [
    "CancelToken", "CancelledError", "register_run", "get_run_token",
    "ensure_run_token", "cancel_run", "unregister_run",
    "is_cancel_requested", "is_pause_requested", "control_state",
    "request_cancel",
]
