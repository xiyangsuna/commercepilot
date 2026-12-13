"""工具健壮层（v0.3，书 Ch4 工具规范 + JD 工具健壮性要求）。

每工具声明：超时 timeout_s、退避重试 max_retries、写工具幂等键
（idempotent=True 表示写工具：以幂等键去重，重复调用不重复执行）、
权限域 permission_scope（允许调用的 Agent 白名单）、类别 category
（感知 perception / 执行 execution / 协作 collaboration）。

执行包装器：线程超时 → 指数退避重试 → 降级（缓存 → 演示，明示）；
每次调用写审计事件 trace_events（event_type=tool_audit，含耗时/重试
次数/降级标记）；权限域外调用被拒并写审计事件。
"""
import asyncio
import hashlib
import json
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from . import db

CATEGORY_PERCEPTION = "perception"      # 感知：读外部世界（搜索/查询）
CATEGORY_EXECUTION = "execution"        # 执行：计算/写动作
CATEGORY_COLLABORATION = "collaboration"  # 协作：委派/交接
CATEGORIES = {CATEGORY_PERCEPTION, CATEGORY_EXECUTION, CATEGORY_COLLABORATION}
CATEGORY_LABELS = {CATEGORY_PERCEPTION: "感知", CATEGORY_EXECUTION: "执行",
                   CATEGORY_COLLABORATION: "协作"}


def _now():
    return datetime.now(timezone.utc).isoformat()


@dataclass
class ToolSpec:
    name: str
    fn: Callable
    description: str = ""
    timeout_s: float = 10.0
    max_retries: int = 2
    idempotent: bool = False          # True=写工具：要求幂等键去重
    permission_scope: tuple = ()      # 允许的 Agent 白名单；空=不限
    category: str = CATEGORY_PERCEPTION
    backoff_base_s: float = 0.1       # 退避基数（测试可调小）
    demo_fallback: Any = None         # 降级演示值或 callable(**kwargs)

    def __post_init__(self):
        if self.category not in CATEGORIES:
            raise ValueError(f"category 必须是 {sorted(CATEGORIES)}，got {self.category}")


@dataclass
class ToolResult:
    ok: bool
    tool: str
    agent: str
    value: Any = None
    degraded: bool = False
    degradation: str = ""             # "" | "cache" | "demo" | "failed"
    degradation_reason: str = ""
    retries: int = 0
    duration_ms: int = 0
    deduped: bool = False
    error: str = ""

    def to_dict(self):
        return {"ok": self.ok, "tool": self.tool, "agent": self.agent,
                "value": self.value, "degraded": self.degraded,
                "degradation": self.degradation,
                "degradation_reason": self.degradation_reason,
                "retries": self.retries, "duration_ms": self.duration_ms,
                "deduped": self.deduped, "error": self.error}


class PermissionDenied(Exception):
    def __init__(self, tool, agent):
        super().__init__(f"Agent {agent} 无权调用工具 {tool}（权限域外）")
        self.tool = tool
        self.agent = agent


ROBUST_TOOLS: dict = {}
_MEMORY_IDEMPOTENCY: dict = {}


def register_tool(spec: ToolSpec) -> ToolSpec:
    ROBUST_TOOLS[spec.name] = spec
    return spec


def get_spec(name: str) -> ToolSpec:
    if name not in ROBUST_TOOLS:
        # 懒接入现有工具注册表
        from .agents.tools_registry import build_robust_specs
        for s in build_robust_specs():
            ROBUST_TOOLS.setdefault(s.name, s)
    if name not in ROBUST_TOOLS:
        raise KeyError(f"工具未注册: {name}")
    return ROBUST_TOOLS[name]


def list_specs() -> list:
    from .agents.tools_registry import build_robust_specs
    for s in build_robust_specs():
        ROBUST_TOOLS.setdefault(s.name, s)
    return [{"name": s.name, "description": s.description,
             "timeout_s": s.timeout_s, "max_retries": s.max_retries,
             "idempotent": s.idempotent,
             "permission_scope": list(s.permission_scope),
             "category": s.category,
             "category_label": CATEGORY_LABELS[s.category]}
            for s in ROBUST_TOOLS.values()]


def _args_key(tool: str, kwargs: dict) -> str:
    raw = json.dumps({"tool": tool, "kwargs": kwargs}, ensure_ascii=False,
                     sort_keys=True, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def _audit(run_id, agent, payload, duration_ms=None):
    """审计事件写 trace_events（event_type=tool_audit）。审计失败不阻断主流程，
    但会在返回值中标记（不静默吞掉：写入 payload 自身供上层感知）。"""
    rid = run_id or "tool-audit"
    try:
        seq = db.next_trace_seq(rid)
        db.add_trace(rid, seq, "tool_audit", agent, payload, _now(),
                     node="tools_robust", duration_ms=duration_ms)
        return seq
    except Exception as e:  # pragma: no cover - DB 不可用时
        payload["audit_error"] = f"{type(e).__name__}: {e}"
        return None


def _run_with_timeout(fn, kwargs, timeout_s):
    ex = ThreadPoolExecutor(max_workers=1)
    fut = ex.submit(fn, **kwargs)
    try:
        return fut.result(timeout=timeout_s)
    finally:
        ex.shutdown(wait=False)  # 超时线程不阻塞包装器（线程自生自灭）


def execute_tool(name_or_spec, agent: str = "Supervisor", run_id: str = None,
                 idempotency_key: str = None, use_cache_fallback: bool = True,
                 **kwargs) -> ToolResult:
    """同步执行包装器：权限校验 → 幂等去重 → 超时/退避重试 → 降级。"""
    spec = name_or_spec if isinstance(name_or_spec, ToolSpec) else get_spec(name_or_spec)
    t0 = time.time()
    base_payload = {"tool": spec.name, "agent": agent, "category": spec.category,
                    "kwargs_keys": sorted(kwargs.keys())}

    # 1) 权限域校验
    if spec.permission_scope and agent not in spec.permission_scope:
        payload = {**base_payload, "outcome": "permission_denied", "retries": 0,
                   "degraded": False, "reason": f"{agent} 不在权限域 {list(spec.permission_scope)}"}
        _audit(run_id, agent, payload, duration_ms=int((time.time() - t0) * 1000))
        return ToolResult(ok=False, tool=spec.name, agent=agent,
                          error=f"permission_denied: {agent} 无权调用 {spec.name}",
                          duration_ms=int((time.time() - t0) * 1000))

    # 2) 写工具幂等去重（内存 + DB）
    idem_key = None
    if spec.idempotent:
        idem_key = idempotency_key or f"{spec.name}:{_args_key(spec.name, kwargs)}"
        if idem_key in _MEMORY_IDEMPOTENCY:
            value = _MEMORY_IDEMPOTENCY[idem_key]
            _audit(run_id, agent, {**base_payload, "outcome": "deduped", "retries": 0,
                                   "degraded": False, "idempotency_key": idem_key},
                   duration_ms=int((time.time() - t0) * 1000))
            return ToolResult(ok=True, tool=spec.name, agent=agent, value=value,
                              deduped=True, duration_ms=int((time.time() - t0) * 1000))
        try:
            stored = db.get_idempotent_result(idem_key)
        except Exception:
            stored = None
        if stored is not None:
            _MEMORY_IDEMPOTENCY[idem_key] = stored
            _audit(run_id, agent, {**base_payload, "outcome": "deduped", "retries": 0,
                                   "degraded": False, "idempotency_key": idem_key},
                   duration_ms=int((time.time() - t0) * 1000))
            return ToolResult(ok=True, tool=spec.name, agent=agent, value=stored,
                              deduped=True, duration_ms=int((time.time() - t0) * 1000))

    # 3) 超时 + 指数退避重试
    cache_key = f"{spec.name}:{_args_key(spec.name, kwargs)}"
    retries = 0
    last_error = ""
    attempts = spec.max_retries + 1
    for attempt in range(attempts):
        try:
            value = _run_with_timeout(spec.fn, kwargs, spec.timeout_s)
            duration = int((time.time() - t0) * 1000)
            if idem_key:
                _MEMORY_IDEMPOTENCY[idem_key] = value
                try:
                    db.save_idempotent_result(idem_key, spec.name, value, _now())
                except Exception:
                    pass
            try:
                db.cache_tool_result(cache_key, spec.name, value, _now())
            except Exception:
                pass
            _audit(run_id, agent, {**base_payload, "outcome": "ok", "retries": retries,
                                   "degraded": False, "idempotency_key": idem_key},
                   duration_ms=duration)
            return ToolResult(ok=True, tool=spec.name, agent=agent, value=value,
                              retries=retries, duration_ms=duration)
        except FutureTimeout:
            last_error = f"timeout after {spec.timeout_s}s"
        except Exception as e:
            last_error = f"{type(e).__name__}: {e}"
        retries = attempt + 1 if attempt < attempts - 1 else attempt
        if attempt < attempts - 1:
            time.sleep(spec.backoff_base_s * (2 ** attempt))

    # 4) 降级：缓存 → 演示（均明示）
    duration = int((time.time() - t0) * 1000)
    if use_cache_fallback:
        try:
            cached = db.get_cached_tool_result(cache_key)
        except Exception:
            cached = None
        if cached is not None:
            reason = f"工具失败（{last_error}），降级为缓存结果（cached_at={cached['created_at']}）"
            _audit(run_id, agent, {**base_payload, "outcome": "degraded_cache",
                                   "retries": retries, "degraded": True,
                                   "degradation": "cache", "reason": reason},
                   duration_ms=duration)
            return ToolResult(ok=True, tool=spec.name, agent=agent, value=cached["result"],
                              degraded=True, degradation="cache",
                              degradation_reason=reason, retries=retries,
                              duration_ms=duration, error=last_error)
    if spec.demo_fallback is not None:
        value = spec.demo_fallback(**kwargs) if callable(spec.demo_fallback) else spec.demo_fallback
        reason = f"工具失败（{last_error}），降级为演示数据（is_demo 明示）"
        if isinstance(value, dict):
            value = {**value, "is_demo": True, "degradation_reason": reason}
        _audit(run_id, agent, {**base_payload, "outcome": "degraded_demo",
                               "retries": retries, "degraded": True,
                               "degradation": "demo", "reason": reason},
               duration_ms=duration)
        return ToolResult(ok=True, tool=spec.name, agent=agent, value=value,
                          degraded=True, degradation="demo",
                          degradation_reason=reason, retries=retries,
                          duration_ms=duration, error=last_error)
    _audit(run_id, agent, {**base_payload, "outcome": "failed", "retries": retries,
                           "degraded": True, "degradation": "failed", "reason": last_error},
           duration_ms=duration)
    return ToolResult(ok=False, tool=spec.name, agent=agent, degraded=True,
                      degradation="failed", degradation_reason=last_error,
                      retries=retries, duration_ms=duration, error=last_error)


async def execute_tool_async(name_or_spec, agent: str = "Supervisor",
                             run_id: str = None, idempotency_key: str = None,
                             **kwargs) -> ToolResult:
    """异步版：asyncio 超时 + 退避（内部复用同步包装器的语义，线程池隔离）。"""
    spec = name_or_spec if isinstance(name_or_spec, ToolSpec) else get_spec(name_or_spec)
    total_timeout = spec.timeout_s * (spec.max_retries + 1) + spec.backoff_base_s * (2 ** spec.max_retries) + 5
    try:
        return await asyncio.wait_for(
            asyncio.to_thread(execute_tool, spec, agent, run_id, idempotency_key, True, **kwargs),
            timeout=total_timeout)
    except asyncio.TimeoutError:
        _audit(run_id, agent, {"tool": spec.name, "agent": agent, "outcome": "failed",
                               "retries": spec.max_retries, "degraded": True,
                               "degradation": "failed", "reason": "async outer timeout"})
        return ToolResult(ok=False, tool=spec.name, agent=agent, degraded=True,
                          degradation="failed", degradation_reason="async outer timeout",
                          retries=spec.max_retries, error="async outer timeout")
