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
    # Agent-first 工具元数据（方案 §8.1）：副作用/风险/审批/幂等策略/来源。
    # side_effect 缺省按 idempotent 推导（写工具=commit，其余=read），
    # 向后兼容既有注册；新工具应显式声明。
    side_effect: str = ""              # read | draft | commit（空=推导）
    risk_level: str = "low"            # low | medium | high
    approval_required: bool = False    # True=执行前须人工批准
    idempotency_policy: str = ""       # atomic | legacy | none（空=推导）
    result_provenance: str = ""        # 结果来源口径（如 orders.anomaly_scan）
    input_schema: dict = None          # 可选 JSON-schema（required/type 轻校验）
    # 替代路线路由元数据（agent_routes 消费）：能力分组/数据源类型/
    # 同能力备选工具/预期证据增益。只加元数据，不改工具实现；
    # 未显式声明时按 _ROUTE_METADATA 名称表推导，向后兼容既有注册。
    capability: str = ""               # 能力分组（如 selection_price）
    source_kind: str = ""              # alliance|public_extract|hotspot|precedent|cache|internal
    fallback_tools: tuple = ()         # 同能力备选工具名（换工具路线）
    evidence_gain: float = 0.0         # 预期证据增益 0..1（路线打分用）

    def __post_init__(self):
        if self.category not in CATEGORIES:
            raise ValueError(f"category 必须是 {sorted(CATEGORIES)}，got {self.category}")
        if not self.side_effect:
            self.side_effect = "commit" if self.idempotent else "read"
        if self.side_effect not in ("read", "draft", "commit"):
            raise ValueError(f"side_effect 必须是 read/draft/commit，got {self.side_effect}")
        if not self.idempotency_policy:
            self.idempotency_policy = "atomic" if self.side_effect == "commit" else "none"
        meta = _ROUTE_METADATA.get(self.name) or {}
        if not self.capability:
            self.capability = meta.get("capability", "")
        if not self.source_kind:
            self.source_kind = meta.get("source_kind", "")
        if not self.fallback_tools:
            self.fallback_tools = tuple(meta.get("fallback_tools") or ())
        if not self.evidence_gain:
            self.evidence_gain = float(meta.get("evidence_gain") or 0.0)


# 工具路由元数据表（替代路线引擎的换工具/换数据源依据）：
# capability 相同即同能力可互换；source_kind 区分数据源路线层级
# （联盟→公开抽取→热点→先例→缓存）；evidence_gain 为路线打分的
# 预期收益先验。注册表（agents/tools_registry）可显式覆盖。
_ROUTE_METADATA = {
    "selection.analyze": {"capability": "selection_price",
                          "source_kind": "alliance",
                          "fallback_tools": ("analyze_selection",
                                             "search_hotspots"),
                          "evidence_gain": 0.9},
    "analyze_selection": {"capability": "selection_price",
                          "source_kind": "alliance",
                          "fallback_tools": ("selection.analyze",),
                          "evidence_gain": 0.85},
    "search_hotspots": {"capability": "demand_trend",
                        "source_kind": "hotspot",
                        "fallback_tools": ("list_data_sources",),
                        "evidence_gain": 0.5},
    "list_data_sources": {"capability": "source_inventory",
                          "source_kind": "internal",
                          "fallback_tools": ("search_hotspots",),
                          "evidence_gain": 0.2},
    "get_brand": {"capability": "brand_evidence",
                  "source_kind": "internal",
                  "fallback_tools": ("list_brands",),
                  "evidence_gain": 0.4},
    "list_brands": {"capability": "brand_evidence",
                    "source_kind": "internal",
                    "fallback_tools": ("get_brand",),
                    "evidence_gain": 0.4},
    "sorftime_call": {"capability": "cross_border_data",
                      "source_kind": "alliance",
                      "fallback_tools": ("selection.analyze",),
                      "evidence_gain": 0.7},
    "selection.calc_profit": {"capability": "profit_calc",
                              "source_kind": "internal",
                              "fallback_tools": ("calc_profit",),
                              "evidence_gain": 0.3},
    "calc_profit": {"capability": "profit_calc",
                    "source_kind": "internal",
                    "fallback_tools": ("selection.calc_profit",),
                    "evidence_gain": 0.3},
    "orders.anomaly_scan": {"capability": "orders_evidence",
                            "source_kind": "internal",
                            "fallback_tools": ("inventory.low_stock",),
                            "evidence_gain": 0.8},
    "inventory.low_stock": {"capability": "inventory_evidence",
                            "source_kind": "internal",
                            "fallback_tools": ("inventory.overview",),
                            "evidence_gain": 0.8},
    "inventory.overview": {"capability": "inventory_evidence",
                           "source_kind": "internal",
                           "fallback_tools": ("inventory.low_stock",),
                           "evidence_gain": 0.7},
    "domestic_price.search": {"capability": "selection_price",
                              "source_kind": "public_extract",
                              "fallback_tools": ("selection.analyze",
                                                 "search_hotspots"),
                              "evidence_gain": 0.8},
    "query_weather": {"capability": "weather", "source_kind": "public_extract",
                      "fallback_tools": (), "evidence_gain": 0.2},
    "query_amap_poi": {"capability": "poi_search", "source_kind": "alliance",
                       "fallback_tools": (), "evidence_gain": 0.3},
    "query_express": {"capability": "express_tracking",
                      "source_kind": "alliance",
                      "fallback_tools": (), "evidence_gain": 0.3},
    "query_connector_status": {"capability": "source_inventory",
                               "source_kind": "internal",
                               "fallback_tools": ("list_data_sources",),
                               "evidence_gain": 0.2},
    "office_data_snapshot": {"capability": "station_snapshot",
                             "source_kind": "internal",
                             "fallback_tools": ("inventory.overview",
                                                "orders.anomaly_scan"),
                             "evidence_gain": 0.6},
}


def route_metadata_of(name: str) -> dict:
    """工具路由元数据（规格优先，名称表兜底）；路线引擎消费。"""
    spec = ROBUST_TOOLS.get(name)
    if spec is not None:
        return {"capability": spec.capability,
                "source_kind": spec.source_kind,
                "fallback_tools": list(spec.fallback_tools),
                "evidence_gain": spec.evidence_gain}
    meta = _ROUTE_METADATA.get(name) or {}
    return {"capability": meta.get("capability", ""),
            "source_kind": meta.get("source_kind", ""),
            "fallback_tools": list(meta.get("fallback_tools") or ()),
            "evidence_gain": float(meta.get("evidence_gain") or 0.0)}


def same_capability_tools(name: str) -> list:
    """同能力备选工具（换工具路线候选）：fallback_tools 优先，
    其次同 capability 的已注册工具。"""
    meta = route_metadata_of(name)
    out = [t for t in meta["fallback_tools"] if t != name]
    cap = meta.get("capability")
    if cap:
        for other, spec in ROBUST_TOOLS.items():
            if other != name and spec.capability == cap and other not in out:
                out.append(other)
    return out


# ---------------------------------------------------------------- 错误分类
# 结构化工具错误（对标 Codex 的类型化 CodexErrorInfo + 工具输出回喂）：
# 推理层拿到失败时不只看到一句异常文本，而是 error_kind（可行动分类）+
# retryable（同参重试是否有意义）+ suggested_action（下一步动作建议）+
# fallback_tools（同能力替代工具），据此调整参数、换工具或走替代路线。
ERROR_KINDS = (
    "schema_invalid",     # 参数缺失/类型错误：改参重试
    "permission_denied",  # 权限域外：换 Agent 或放弃该工具
    "approval_required",  # 受控写动作未批准：走审批，不要重试执行
    "budget_exceeded",    # 预算不足：收尾或降级
    "outcome_unknown",    # 写动作结果未知：禁止重试，须对账
    "timeout",            # 超时：可重试或换更快路线
    "needs_config",       # 缺用户侧配置（key/白名单/登录态）：换路线或行动卡
    "network",            # 网络/连接失败：退避重试或换源
    "not_found",          # 目标不存在/无数据：换查询或换目标
    "blocked",            # 安全门拒绝（白名单/中断/高风险）：不要绕过
    "tool_exception",     # 工具内部异常：换工具/路线，留痕待修
    "unknown_tool",       # 工具名不存在：从可用工具清单重选
)

_SUGGESTED_ACTIONS = {
    "schema_invalid": "修正参数后重试（按工具参数 schema 补齐必填项/改类型）",
    "permission_denied": "该工具不在当前 Agent 权限域内：改由有权限的 Agent 调用或换同能力工具",
    "approval_required": "写动作须人工批准：提交审批，不要直接重试执行",
    "budget_exceeded": "工具调用预算不足：基于已有证据收尾或请求追加预算",
    "outcome_unknown": "写动作结果未知：禁止自动重试，先对账/人工核对执行结果",
    "timeout": "可同参重试一次；仍超时则换更快的数据源/工具路线",
    "needs_config": "缺用户侧配置：优先切换替代路线（公开源/缓存/先例），无替代时生成配置行动卡",
    "network": "网络类失败：退避后重试或切换数据源",
    "not_found": "目标无数据：扩大/更换查询词或换目标后重试",
    "blocked": "安全门拒绝：不要绕过；调整目标到授权范围或走审批",
    "tool_exception": "工具内部异常：切换同能力替代工具或替代路线，并留痕待修复",
    "unknown_tool": "工具名不存在：从当前可用工具清单中重选工具名",
}

_RETRYABLE_KINDS = {"schema_invalid", "timeout", "network", "not_found"}

_NETWORK_HINTS = ("connectionerror", "connecttimeout", "readtimeout", "urlerror",
                  "gaierror", "name or service not known", "connection refused",
                  "connection reset", "network is unreachable", "timed out",
                  "temporary failure in name resolution", "eof occurred",
                  "remote end closed", "max retries exceeded",
                  # 上游瞬时故障（tool-health-plan §2.1：环境问题→降级非坏工具）：
                  # 429 限流与 5xx 网关类均可退避重试，按 network 分级
                  "429", "too many requests", "rate limit", "rate_limit",
                  "限流", "请求过于频繁", "http 502", "http 503", "http 504",
                  "bad gateway", "service unavailable", "gateway timeout",
                  "upstreamerror", "upstream error", "上游暂时不可用",
                  "服务暂时不可用")
_NEEDS_CONFIG_HINTS = ("needs_config", "needs_key", "未配置", "未就绪",
                       "needs config", "api key", "apikey", "no such file or directory: 'playwright")
_BLOCKED_HINTS = ("browserblocked", "freefallblocked", "不在商家授权白名单",
                  "已被中断", "decider_blocked", "高风险拦截")
_NOT_FOUND_HINTS = ("not found", "不存在", "no such", "404")


def classify_error(error: str, tool: str = "") -> dict:
    """把工具失败文本分类为结构化错误（error_kind/retryable/建议/替代工具）。

    分类顺序：网关前缀码（schema_invalid: 等）→ 异常类型/关键词启发式。
    fallback_tools 取自路由元数据（同能力替代工具），供推理层换工具。
    """
    text = str(error or "")
    low = text.lower()
    kind = ""
    for prefix in ERROR_KINDS:
        if low.startswith(prefix + ":") or low.startswith(prefix + "："):
            kind = prefix
            break
    if not kind:
        if "timeout after" in low or low.startswith("timeout"):
            kind = "timeout"
        elif any(h in low for h in _NEEDS_CONFIG_HINTS):
            kind = "needs_config"
        elif any(h in low for h in _BLOCKED_HINTS):
            kind = "blocked"
        elif any(h in low for h in _NETWORK_HINTS):
            kind = "network"
        elif any(h in low for h in _NOT_FOUND_HINTS):
            kind = "not_found"
        elif "工具未注册" in text or "unknown tool" in low:
            kind = "unknown_tool"
        else:
            kind = "tool_exception"
    fallbacks = []
    if tool:
        try:
            fallbacks = same_capability_tools(tool)
        except Exception:
            fallbacks = []
    return {"error_kind": kind,
            "retryable": kind in _RETRYABLE_KINDS,
            "suggested_action": _SUGGESTED_ACTIONS.get(kind, ""),
            "fallback_tools": fallbacks}


def classify_value_status(value) -> dict:
    """工具「成功返回但值内声明不可用」时的分类（needs_key 等诚实状态）。

    返回 {} 表示值本身是正常结果；返回分类 dict 表示值声明了
    needs_config/错误状态——推理层应按不可用处理而非当证据使用。
    """
    if not isinstance(value, dict):
        return {}
    # 嵌套 error 形态（如 Sorftime {"error": {"code": "needs_key"}}）
    err = value.get("error")
    if isinstance(err, dict):
        code = str(err.get("code") or "").lower()
        if code in ("needs_key", "needs_config"):
            return {"error_kind": "needs_config", "retryable": False,
                    "suggested_action": _SUGGESTED_ACTIONS["needs_config"],
                    "fallback_tools": []}
        if code:
            return {"error_kind": "tool_exception", "retryable": False,
                    "suggested_action": _SUGGESTED_ACTIONS["tool_exception"],
                    "fallback_tools": []}
    status = str(value.get("status") or "").lower()
    if status in ("needs_key", "needs_config", "needs_key_fallback",
                  "unreachable_fallback"):
        kind = "needs_config" if "needs" in status else "network"
        return {"error_kind": kind, "retryable": kind == "network",
                "suggested_action": _SUGGESTED_ACTIONS[kind],
                "fallback_tools": []}
    if value.get("ok") is False and status in ("error", "failed"):
        return {"error_kind": "tool_exception", "retryable": False,
                "suggested_action": _SUGGESTED_ACTIONS["tool_exception"],
                "fallback_tools": []}
    return {}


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
    # 执行状态（方案 §7.2 execution_status）：succeeded/failed/unknown。
    # 写工具超时 → unknown（结果未知，禁止自动重试，须对账/人工核对）。
    status: str = ""
    external_ref: str = ""
    # 结构化错误回喂（失败时填充；ok 且值声明 needs_config 时亦填充）：
    # 推理层据此改参/换工具/换路线，而不是只读一句异常文本。
    error_kind: str = ""
    retryable: bool = False
    suggested_action: str = ""
    fallback_tools: tuple = ()

    def error_detail(self) -> dict:
        """结构化错误详情（回喂推理层/前端/审计的统一形态）。"""
        if self.ok and not self.error_kind:
            return {}
        return {"error_kind": self.error_kind or "tool_exception",
                "error": self.error or self.degradation_reason,
                "retryable": bool(self.retryable),
                "suggested_action": self.suggested_action,
                "fallback_tools": list(self.fallback_tools),
                "status": self.status or ("succeeded" if self.ok else "failed")}

    def to_dict(self):
        return {"ok": self.ok, "tool": self.tool, "agent": self.agent,
                "value": self.value, "degraded": self.degraded,
                "degradation": self.degradation,
                "degradation_reason": self.degradation_reason,
                "retries": self.retries, "duration_ms": self.duration_ms,
                "deduped": self.deduped, "error": self.error,
                "status": self.status or ("succeeded" if self.ok else "failed"),
                "external_ref": self.external_ref,
                "error_kind": self.error_kind, "retryable": bool(self.retryable),
                "suggested_action": self.suggested_action,
                "fallback_tools": list(self.fallback_tools),
                "error_detail": self.error_detail()}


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
        # 懒接入现有工具注册表与双闭环工具
        from .agents.tools_registry import build_robust_specs
        for s in build_robust_specs():
            ROBUST_TOOLS.setdefault(s.name, s)
        try:
            from . import agent_loops  # noqa: F401  (import 即注册闭环工具)
        except Exception:
            pass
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
             "category_label": CATEGORY_LABELS[s.category],
             "side_effect": s.side_effect, "risk_level": s.risk_level,
             "approval_required": s.approval_required,
             "idempotency_policy": s.idempotency_policy,
             "result_provenance": s.result_provenance,
             "capability": s.capability, "source_kind": s.source_kind,
             "fallback_tools": list(s.fallback_tools),
             "evidence_gain": s.evidence_gain}
            for s in ROBUST_TOOLS.values()]


def authorize(user_tools=None, suite_tools=None, agent_tools=None):
    """授权交集（方案 §6.3/§8.1）：用户权限 ∩ 任务范围 ∩ 套件 ∩ Agent 白名单。

    任一维度为 None 表示该维度不限；返回交集 set（全不限时返回 None
    表示不做集合限制，仍受 permission_scope 约束）。
    """
    dims = [set(d) for d in (user_tools, suite_tools, agent_tools) if d is not None]
    if not dims:
        return None
    out = dims[0]
    for d in dims[1:]:
        out = out & d
    return out


def _validate_args_schema(spec: ToolSpec, kwargs: dict):
    """轻量 schema 校验：required 必填 + 基础类型。返回错误串或 None。"""
    schema = spec.input_schema
    if not schema:
        return None
    props = schema.get("properties") or {}
    for req in schema.get("required") or []:
        if req not in kwargs or kwargs[req] is None:
            return f"缺少必填参数 {req}"
    type_map = {"string": str, "number": (int, float), "integer": int,
                "boolean": bool, "object": dict, "array": list}
    for k, v in kwargs.items():
        want = (props.get(k) or {}).get("type")
        if want in type_map and v is not None:
            if want == "integer" and isinstance(v, bool):
                return f"参数 {k} 类型应为 integer"
            if not isinstance(v, type_map[want]):
                return f"参数 {k} 类型应为 {want}"
    return None


def _claim_execution(idem_key, run_id, step_id, tool_name, args_hash):
    """tool_executions 原子占位（经 agent_run_store 契约）。

    返回 (row, created) 或 None（store 不可用/无 run_id 时回退旧去重）。
    row 含 status/result/external_ref（底座线实现）。
    """
    if not run_id:
        return None
    try:
        from . import agent_run_store as _store
    except Exception:
        return None
    try:
        return _store.claim_tool_execution(idem_key, run_id, step_id or "",
                                           tool_name, args_hash)
    except Exception:
        return None


def _finish_execution(idem_key, status, result, external_ref=""):
    try:
        from . import agent_run_store as _store
        _store.finish_tool_execution(idem_key, status, result, external_ref)
    except Exception:
        pass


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


def _emit_tool_retry(run_id, tool, tool_call_id, attempt, reason,
                     backoff_ms, step_id=None, agent=None):
    """网关重试事件（tool.retry）：run 上下文缺失时静默跳过。"""
    if not run_id:
        return
    try:
        from . import agent_events
        agent_events.emit(
            run_id, "tool.retry",
            {"tool": tool, "tool_call_id": tool_call_id or "",
             "attempt": attempt, "reason": str(reason or "")[:160],
             "backoff_ms": int(backoff_ms)},
            step_id=step_id, agent_role=agent)
    except Exception:
        pass


def _run_with_timeout(fn, kwargs, timeout_s):
    ex = ThreadPoolExecutor(max_workers=1)
    fut = ex.submit(fn, **kwargs)
    try:
        return fut.result(timeout=timeout_s)
    finally:
        ex.shutdown(wait=False)  # 超时线程不阻塞包装器（线程自生自灭）


def execute_tool(name_or_spec, agent: str = "Supervisor", run_id: str = None,
                 idempotency_key: str = None, use_cache_fallback: bool = True,
                 authorized_tools=None, approved=None, budget_check=None,
                 step_id: str = None, **kwargs) -> ToolResult:
    """统一工具网关：schema 校验 → 授权交集 → 预算回调 → 审批检查 →
    原子幂等占位 → 执行 → 结果校验/落账。

    Agent-first 语义（方案 §8.1）：
    - authorized_tools 非 None 时工具须在交集内（见 authorize()）；
    - commit 且 approval_required 的工具：approved 不为 True 时拒绝
      （approved=None 保留旧调用方兼容：仅显式声明 approval_required
      的新工具受此门禁，旧写工具沿用幂等去重路径）；
    - 带 run_id 的 commit 工具经 tool_executions 原子占位：已
      succeeded 返回缓存结果，已 running/unknown 不重复执行；
    - 写工具（commit）超时 → status=unknown 且不重试；只读工具按
      既有退避重试与降级策略。
    """
    spec = name_or_spec if isinstance(name_or_spec, ToolSpec) else get_spec(name_or_spec)
    t0 = time.time()
    base_payload = {"tool": spec.name, "agent": agent, "category": spec.category,
                    "side_effect": spec.side_effect,
                    "kwargs_keys": sorted(kwargs.keys())}
    is_commit = spec.side_effect == "commit"

    def _fail(error, outcome="failed", status="failed"):
        _audit(run_id, agent, {**base_payload, "outcome": outcome, "retries": 0,
                               "degraded": False, "reason": error},
               duration_ms=int((time.time() - t0) * 1000))
        cls = classify_error(error, spec.name)
        return ToolResult(ok=False, tool=spec.name, agent=agent, error=error,
                          status=status,
                          duration_ms=int((time.time() - t0) * 1000),
                          error_kind=cls["error_kind"],
                          retryable=cls["retryable"],
                          suggested_action=cls["suggested_action"],
                          fallback_tools=tuple(cls["fallback_tools"]))

    # 0) schema 校验
    schema_err = _validate_args_schema(spec, kwargs)
    if schema_err:
        return _fail(f"schema_invalid: {schema_err}", outcome="schema_invalid")

    # 1) 权限域校验（Agent 白名单）+ 授权交集（用户/任务/套件）
    if spec.permission_scope and agent not in spec.permission_scope:
        return _fail(f"permission_denied: {agent} 无权调用 {spec.name}（不在权限域，"
                     f"允许：{'、'.join(spec.permission_scope) or '无'}）",
                     outcome="permission_denied")
    if authorized_tools is not None and spec.name not in set(authorized_tools):
        return _fail(f"permission_denied: {spec.name} 不在授权交集内",
                     outcome="permission_denied")

    # 2) 预算检查回调（调用方预留失败时返回 False）
    if budget_check is not None:
        try:
            budget_ok = bool(budget_check(spec.name))
        except Exception as e:
            budget_ok = False
            return _fail(f"budget_exceeded: 预算检查异常 {type(e).__name__}: {e}",
                         outcome="budget_exceeded")
        if not budget_ok:
            return _fail("budget_exceeded: 工具调用预算不足", outcome="budget_exceeded")

    # 3) 审批检查：显式声明 approval_required 的工具未批准一律拒绝；
    #    commit 工具在新调用方传 approved=False 时同样拒绝。
    if (spec.approval_required and approved is not True) or \
            (is_commit and approved is False):
        return _fail(f"approval_required: {spec.name} 为受控写动作，须人工批准后执行",
                     outcome="approval_required")

    # 4) 幂等：优先 tool_executions 原子占位（有 run_id 且 store 可用），
    #    否则旧内存+DB 去重（兼容既有调用方与测试）。
    args_hash = _args_key(spec.name, kwargs)
    idem_key = None
    claimed = False
    if idempotency_key:
        idem_key = idempotency_key
    elif (is_commit or spec.idempotent) and spec.idempotency_policy != "none":
        # 派生键去重仅适用于内容幂等工具；policy=none 的状态动作
        # （如浏览器点击）无显式键时每次真实执行，不跨运行吞动作
        idem_key = f"{spec.name}:{args_hash}"
    if idem_key and spec.idempotency_policy == "atomic":
        claim = _claim_execution(idem_key, run_id, step_id, spec.name, args_hash)
        if claim is not None:
            row, created = claim
            row = row or {}
            st = row.get("status")
            if not created and st == "succeeded":
                value = row.get("result")
                _audit(run_id, agent, {**base_payload, "outcome": "deduped",
                                       "retries": 0, "degraded": False,
                                       "idempotency_key": idem_key},
                       duration_ms=int((time.time() - t0) * 1000))
                return ToolResult(ok=True, tool=spec.name, agent=agent, value=value,
                                  deduped=True, status="succeeded",
                                  external_ref=row.get("external_ref") or "",
                                  duration_ms=int((time.time() - t0) * 1000))
            if not created and st in ("running", "unknown", "pending"):
                # 在途/结果未知：绝不重复执行（方案 §7.4/§8.1）
                return _fail(f"outcome_unknown: {spec.name} 已有在途/未知执行"
                             f"（status={st}），不重复执行，须对账",
                             outcome="outcome_unknown", status="unknown")
            claimed = True
    if idem_key and not claimed:
        if idem_key in _MEMORY_IDEMPOTENCY:
            value = _MEMORY_IDEMPOTENCY[idem_key]
            _audit(run_id, agent, {**base_payload, "outcome": "deduped", "retries": 0,
                                   "degraded": False, "idempotency_key": idem_key},
                   duration_ms=int((time.time() - t0) * 1000))
            return ToolResult(ok=True, tool=spec.name, agent=agent, value=value,
                              deduped=True, status="succeeded",
                              duration_ms=int((time.time() - t0) * 1000))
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
                              deduped=True, status="succeeded",
                              duration_ms=int((time.time() - t0) * 1000))

    # 5) 执行：commit 不重试（超时→unknown）；read/draft 按退避重试
    cache_key = f"{spec.name}:{args_hash}"
    retries = 0
    last_error = ""
    timed_out = False
    attempts = 1 if is_commit else spec.max_retries + 1
    for attempt in range(attempts):
        try:
            value = _run_with_timeout(spec.fn, kwargs, spec.timeout_s)
            duration = int((time.time() - t0) * 1000)
            external_ref = ""
            if isinstance(value, dict):
                external_ref = str(value.get("external_ref") or value.get("id") or "")
            if idem_key:
                _MEMORY_IDEMPOTENCY[idem_key] = value
                try:
                    db.save_idempotent_result(idem_key, spec.name, value, _now())
                except Exception:
                    pass
                if claimed:
                    _finish_execution(idem_key, "succeeded", value, external_ref)
            try:
                db.cache_tool_result(cache_key, spec.name, value, _now())
            except Exception:
                pass
            _audit(run_id, agent, {**base_payload, "outcome": "ok", "retries": retries,
                                   "degraded": False, "idempotency_key": idem_key},
                   duration_ms=duration)
            # 值内诚实不可用（needs_key 等）：ok 保持 True（工具没崩），
            # 但结构化标出 error_kind，推理层据此换路线而非当证据用。
            vcls = classify_value_status(value)
            return ToolResult(ok=True, tool=spec.name, agent=agent, value=value,
                              retries=retries, duration_ms=duration,
                              status="succeeded", external_ref=external_ref,
                              error_kind=vcls.get("error_kind", ""),
                              retryable=bool(vcls.get("retryable")),
                              suggested_action=vcls.get("suggested_action", ""),
                              fallback_tools=tuple(
                                  vcls.get("fallback_tools") or
                                  (same_capability_tools(spec.name)
                                   if vcls else ())))
        except FutureTimeout:
            last_error = f"timeout after {spec.timeout_s}s"
            timed_out = True
            if is_commit:
                break
        except Exception as e:
            last_error = f"{type(e).__name__}: {e}"
        retries = attempt + 1 if attempt < attempts - 1 else attempt
        if attempt < attempts - 1:
            _backoff_s = spec.backoff_base_s * (2 ** attempt)
            # 重试可见（丝滑度 S12）：网关退避重试发 tool.retry，
            # 工具卡原地显示 attempt/原因/退避；emit 失败不阻断重试。
            _emit_tool_retry(run_id, spec.name, idempotency_key or "",
                             attempt + 2, last_error,
                             int(_backoff_s * 1000), step_id=step_id,
                             agent=agent)
            time.sleep(_backoff_s)

    duration = int((time.time() - t0) * 1000)
    # 6) commit 超时 → unknown：不降级、不重试、落账待对账
    if is_commit and timed_out:
        if claimed:
            _finish_execution(idem_key, "unknown", None, "")
        _audit(run_id, agent, {**base_payload, "outcome": "outcome_unknown",
                               "retries": retries, "degraded": False,
                               "reason": last_error},
               duration_ms=duration)
        cls = classify_error("outcome_unknown: 写动作结果未知", spec.name)
        return ToolResult(ok=False, tool=spec.name, agent=agent,
                          error=f"outcome_unknown: {last_error}（写动作结果未知，不自动重试）",
                          retries=retries, duration_ms=duration, status="unknown",
                          error_kind=cls["error_kind"], retryable=False,
                          suggested_action=cls["suggested_action"],
                          fallback_tools=tuple(cls["fallback_tools"]))
    if claimed:
        _finish_execution(idem_key, "failed", None, "")

    # 7) 只读降级：缓存 → 演示（均明示）；commit 失败不降级为假成功
    if not is_commit and use_cache_fallback:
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
            cls = classify_error(last_error, spec.name)
            return ToolResult(ok=True, tool=spec.name, agent=agent, value=cached["result"],
                              degraded=True, degradation="cache",
                              degradation_reason=reason, retries=retries,
                              duration_ms=duration, error=last_error,
                              status="succeeded",
                              error_kind=cls["error_kind"],
                              retryable=cls["retryable"],
                              suggested_action=cls["suggested_action"],
                              fallback_tools=tuple(cls["fallback_tools"]))
    if not is_commit and spec.demo_fallback is not None:
        value = spec.demo_fallback(**kwargs) if callable(spec.demo_fallback) else spec.demo_fallback
        reason = f"工具失败（{last_error}），降级为演示数据（is_demo 明示）"
        if isinstance(value, dict):
            value = {**value, "is_demo": True, "degradation_reason": reason}
        _audit(run_id, agent, {**base_payload, "outcome": "degraded_demo",
                               "retries": retries, "degraded": True,
                               "degradation": "demo", "reason": reason},
               duration_ms=duration)
        cls = classify_error(last_error, spec.name)
        return ToolResult(ok=True, tool=spec.name, agent=agent, value=value,
                          degraded=True, degradation="demo",
                          degradation_reason=reason, retries=retries,
                          duration_ms=duration, error=last_error,
                          status="succeeded",
                          error_kind=cls["error_kind"],
                          retryable=cls["retryable"],
                          suggested_action=cls["suggested_action"],
                          fallback_tools=tuple(cls["fallback_tools"]))
    _audit(run_id, agent, {**base_payload, "outcome": "failed", "retries": retries,
                           "degraded": True, "degradation": "failed", "reason": last_error},
           duration_ms=duration)
    cls = classify_error(last_error, spec.name)
    return ToolResult(ok=False, tool=spec.name, agent=agent, degraded=True,
                      degradation="failed", degradation_reason=last_error,
                      retries=retries, duration_ms=duration, error=last_error,
                      status="failed",
                      error_kind=cls["error_kind"],
                      retryable=cls["retryable"],
                      suggested_action=cls["suggested_action"],
                      fallback_tools=tuple(cls["fallback_tools"]))


async def execute_tool_async(name_or_spec, agent: str = "Supervisor",
                             run_id: str = None, idempotency_key: str = None,
                             authorized_tools=None, approved=None,
                             budget_check=None, step_id: str = None,
                             **kwargs) -> ToolResult:
    """异步版：asyncio 超时 + 退避（内部复用同步包装器的语义，线程池隔离）。"""
    spec = name_or_spec if isinstance(name_or_spec, ToolSpec) else get_spec(name_or_spec)
    total_timeout = spec.timeout_s * (spec.max_retries + 1) + spec.backoff_base_s * (2 ** spec.max_retries) + 5
    try:
        return await asyncio.wait_for(
            asyncio.to_thread(execute_tool, spec, agent, run_id, idempotency_key, True,
                              authorized_tools, approved, budget_check, step_id, **kwargs),
            timeout=total_timeout)
    except asyncio.TimeoutError:
        _audit(run_id, agent, {"tool": spec.name, "agent": agent, "outcome": "failed",
                               "retries": spec.max_retries, "degraded": True,
                               "degradation": "failed", "reason": "async outer timeout"})
        return ToolResult(ok=False, tool=spec.name, agent=agent, degraded=True,
                          degradation="failed", degradation_reason="async outer timeout",
                          retries=spec.max_retries, error="async outer timeout")
