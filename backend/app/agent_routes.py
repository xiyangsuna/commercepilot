"""替代路线引擎：任务任一步失败/证据不足/工具不可用时自动绕行。

用户硬标准（韧性轮）：Agent 必须真正把任务执行到底——一条路不通
自动找替代路线（换数据源/换工具/换查询策略/换执行策略/换模型
角色），路线切换在执行流可见；全部路线穷尽才有界收尾（有界结论
+ 行动卡，复用 evidence.action_required）。证据硬门不变：替代
路线产出的证据同样必须带 source + data_time + content_hash，
缺一即拒绝入账；写动作审批不变（路线只调度只读取证与参数填充，
commit 工具不进入路线动作）。

借用模式（见 docs/borrow-list.md「替代路线引擎借用决策」）：
- LangGraph（langchain-ai/langgraph，MIT）条件边 + 重试环 +
  recursion_limit 有界终止：移植为「状态（缺口/失败）→ 条件选路
  → 尝试 → 回到判定」的确定性环与全局尝试预算；本项目运行底座
  （run store/事件流/审批）与 LangGraph 图运行时重复，故移植
  模式而非引入第二套运行时（项目其它图已用 LangGraph）。
- Semantic Router（aurelio-labs/semantic-router，MIT）Route
  打分 + 阈值选路：移植为确定性收益/成本打分与最低分阈值；
  路线触发是结构化缺口分类而非自由文本意图，embedding 路由
  只会引入模型依赖，故不引入其运行时。
未复制上述项目源码；模式借鉴在此署名。
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from .agent_dto import content_hash_of
from .agent_evidence_repair import (
    GAP_CACHE_STALE, GAP_COST_MISSING, GAP_EXTRACTION_FAILED,
    GAP_MODEL_FAILURE, GAP_QUERY_TOO_NARROW, GAP_SOURCE_NOT_CONNECTED,
    GAP_TOOL_FAILURE, build_action_required, query_expansion_plan,
)

# ---------------------------------------------------------------- 路线类型
ROUTE_SOURCE_SWITCH = "source_switch"        # 换数据源
ROUTE_TOOL_SWITCH = "tool_switch"            # 换工具（同能力）
ROUTE_QUERY_EXPAND = "query_expand"          # 换查询策略
ROUTE_STRATEGY_SWITCH = "strategy_switch"    # 换执行策略
ROUTE_MODEL_ROLE_RETRY = "model_role_retry"  # 换模型角色重试
ROUTE_EVIDENCE_REPAIR = "evidence_repair"    # 证据修复（成本填充等）

ROUTE_KINDS = (ROUTE_SOURCE_SWITCH, ROUTE_TOOL_SWITCH, ROUTE_QUERY_EXPAND,
               ROUTE_STRATEGY_SWITCH, ROUTE_MODEL_ROLE_RETRY,
               ROUTE_EVIDENCE_REPAIR)

ROUTE_KIND_LABELS = {
    ROUTE_SOURCE_SWITCH: "换数据源",
    ROUTE_TOOL_SWITCH: "换工具",
    ROUTE_QUERY_EXPAND: "换查询策略",
    ROUTE_STRATEGY_SWITCH: "换执行策略",
    ROUTE_MODEL_ROLE_RETRY: "换模型角色重试",
    ROUTE_EVIDENCE_REPAIR: "证据修复",
}

# 旧修复动作 → 路线类型（evidence_repair 成为路线引擎的一种路线，
# 旧事件 evidence.repair_attempted/repaired 继续按 repair_action 发出）
REPAIR_ACTION_ROUTE_KIND = {
    "switch_source_retry": ROUTE_SOURCE_SWITCH,
    "crawl4ai_public_extract": ROUTE_SOURCE_SWITCH,
    "expand_query": ROUTE_QUERY_EXPAND,
    "refresh_cache_retry": ROUTE_SOURCE_SWITCH,
    "merchant_memory_or_default_cost": ROUTE_EVIDENCE_REPAIR,
}

# 路线最低分阈值（Semantic Router 阈值模式）：低于此分的路线不
# 进入尝试队列，避免为凑数调用低收益工具浪费预算。
MIN_ROUTE_SCORE = 0.08

DEFAULT_MAX_TOTAL_ATTEMPTS = 8
DEFAULT_DEADLINE_S = 180.0

# 预算预留（degraded-step-execution）：修复轮与路线尝试合计子预算
# ≤总预算 60%，为结论步（利润测算/判定/Critic/回执）预留额度；
# 预算将尽时停止新补查、优先产出降级结论，结论步不得被截断。
REPAIR_ROUTE_BUDGET_RATIO = 0.6


def repair_route_budget_cap(total_tool_calls: int,
                            already_spent: int = 0) -> int:
    """修复+路线可用的剩余工具调用子预算（总预算 60% 封顶）。"""
    cap = int(float(total_tool_calls or 0) * REPAIR_ROUTE_BUDGET_RATIO)
    return max(0, cap - int(already_spent or 0))


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class Route:
    """一条替代路线：触发条件/预算/预期收益/成本/动作全声明。"""

    route_id: str
    kind: str
    title: str
    action: dict                       # {type, tool, args, agent, ...}
    trigger_gaps: tuple = ()           # 触发缺因（evidence_repair GAP_*）
    trigger_failures: tuple = ()       # 触发失败工具名（任一命中）
    max_attempts: int = 1              # 本路线尝试预算（次数）
    time_budget_s: float = 30.0        # 本路线时间预算（秒）
    expected_gain: float = 0.5         # 预期证据增益 0..1
    gain_label: str = ""
    cost_tool_calls: int = 1
    cost_credits: float = 0.0
    repair_action: str = "switch_source_retry"  # 旧修复事件动作名
    human_summary: str = ""
    score: float = 0.0

    @property
    def signature(self) -> str:
        a = self.action or {}
        args = a.get("args") or {}
        arg_sig = ",".join(f"{k}={args[k]}" for k in sorted(args))
        return f"{a.get('type')}:{a.get('tool') or ''}:{arg_sig}"

    def to_dict(self) -> dict:
        return {
            "route_id": self.route_id, "kind": self.kind,
            "kind_label": ROUTE_KIND_LABELS.get(self.kind, self.kind),
            "title": self.title, "action": self.action,
            "trigger_gaps": list(self.trigger_gaps),
            "trigger_failures": list(self.trigger_failures),
            "max_attempts": self.max_attempts,
            "time_budget_s": self.time_budget_s,
            "expected_gain": self.expected_gain,
            "gain_label": self.gain_label,
            "cost": {"tool_calls": self.cost_tool_calls,
                     "credits": self.cost_credits},
            "repair_action": self.repair_action,
            "human_summary": self.human_summary,
            "score": round(self.score, 4),
        }


@dataclass
class RouteContext:
    """路线规划输入：当前失败/缺口状态的快照（不含执行副作用）。"""

    domain: str = "general"
    loop_kind: str = "generic"          # A | B | generic
    keyword: str = ""
    market: str = "both"
    gaps: list = field(default_factory=list)          # classify_* 输出
    missing_items: list = field(default_factory=list)
    failed_tools: list = field(default_factory=list)
    attempted_tools: set = field(default_factory=set)
    attempted_signatures: set = field(default_factory=set)
    sources: list = field(default_factory=list)       # 已有独立来源
    evidence_count: int = 0
    user_cost: Optional[float] = None
    user_price: Optional[float] = None
    has_candidates: bool = False
    selection_ctx: dict = field(default_factory=dict)
    step_id: str = "route"
    agent_role: str = "Supervisor"

    @property
    def gap_kinds(self) -> set:
        return {g.get("kind") for g in self.gaps or [] if isinstance(g, dict)}


# ---------------------------------------------------------------- 打分选路

def score_route(route: Route, ctx: RouteContext) -> float:
    """确定性收益/成本打分（Semantic Router 打分模式移植）。

    score = expected_gain × 触发匹配加权 ÷ 成本因子；触发缺因
    命中加权最高，失败工具命中次之，无触发声明的通用路线保底。
    """
    match = 0.55
    if route.trigger_gaps and (set(route.trigger_gaps) & ctx.gap_kinds):
        match = 1.0
    elif route.trigger_failures and (
            set(route.trigger_failures) & set(ctx.failed_tools or [])):
        match = 0.9
    elif not route.trigger_gaps and not route.trigger_failures:
        match = 0.7
    cost_factor = 1.0 + 0.25 * max(route.cost_tool_calls - 1, 0) \
        + 0.5 * max(route.cost_credits, 0.0)
    return round(route.expected_gain * match / cost_factor, 4)


def _tool_route(route_id, kind, title, tool, args, *, agent="Supervisor",
                trigger_gaps=(), trigger_failures=(), gain=0.5,
                gain_label="", repair_action="switch_source_retry",
                human="", max_attempts=1, time_budget_s=30.0,
                cost_tool_calls=1, cost_credits=0.0) -> Route:
    return Route(route_id=route_id, kind=kind, title=title,
                 action={"type": "tool", "tool": tool, "args": dict(args),
                         "agent": agent},
                 trigger_gaps=tuple(trigger_gaps),
                 trigger_failures=tuple(trigger_failures),
                 max_attempts=max_attempts, time_budget_s=time_budget_s,
                 expected_gain=gain, gain_label=gain_label,
                 cost_tool_calls=cost_tool_calls, cost_credits=cost_credits,
                 repair_action=repair_action, human_summary=human)


def plan_routes(ctx: RouteContext, *, max_routes: int = 18,
                min_score: float = MIN_ROUTE_SCORE) -> list:
    """按当前缺口/失败状态规划替代路线（条件边选路模式）。

    路线集覆盖：换数据源（联盟市场切换→公开抽取链路→热点→先例
    案例→缓存刷新）、换工具（同能力工具）、换查询策略（同义词/
    类目树/品牌词/长尾词）、换执行策略（子任务分解/先粗后细）、
    换模型角色重试、证据修复（成本填充）。已尝试签名相同的路线
    不再重复规划；结果按 score 降序（平局按 route_id 确定性）。
    """
    kw = (ctx.keyword or "").strip()
    market = ctx.market or "both"
    gaps = ctx.gap_kinds
    routes: list = []

    def add(route: Route):
        if route.signature in (ctx.attempted_signatures or set()):
            return
        routes.append(route)

    # ---- 证据修复路线：成本填充（repair 成为路线类型之一）
    if GAP_COST_MISSING in gaps or (ctx.has_candidates
                                    and ctx.user_cost is None):
        add(Route(
            route_id="repair.cost_fill", kind=ROUTE_EVIDENCE_REPAIR,
            title="成本自动填充（商家记忆/成本配置）",
            action={"type": "cost_fill", "keyword": kw},
            trigger_gaps=(GAP_COST_MISSING,), expected_gain=0.85,
            gain_label="补齐成本后利润测算可继续",
            repair_action="merchant_memory_or_default_cost",
            human_summary="成本缺失，先查商家记忆与成本配置自动填充"))

    if kw:
        # ---- 换数据源：市场切换（联盟源→公开抽取链路在 domestic）
        for mkt, label, gain in (("domestic", "国内源（公开抽取链路）", 0.8),
                                 ("cross_border", "跨境源", 0.65)):
            if mkt == market:
                continue
            add(_tool_route(
                f"source.market_{mkt}", ROUTE_SOURCE_SWITCH,
                f"切换数据源市场：{label}", "selection.analyze",
                {"keyword": kw, "market": mkt}, agent="Selector",
                trigger_gaps=(GAP_SOURCE_NOT_CONNECTED,
                              GAP_EXTRACTION_FAILED, GAP_CACHE_STALE,
                              GAP_TOOL_FAILURE, GAP_QUERY_TOO_NARROW,
                              "candidate_no_data"),
                trigger_failures=("selection.analyze",),
                gain=gain, gain_label=f"{label}可能有带价样本",
                # domestic 链路含公开网页抽取（Crawl4AI）：按抽取
                # 路线记 outcome（带价条目才记 evidence_added）
                repair_action=("crawl4ai_public_extract"
                               if mkt == "domestic"
                               else "switch_source_retry"),
                human=f"原数据源未补到带价样本，切换到{label}重试"))
        # ---- 换数据源：热点/需求源
        add(_tool_route(
            "source.hotspots", ROUTE_SOURCE_SWITCH, "切换热点/需求数据源",
            "search_hotspots", {"market": "all", "limit": 5}, agent="Scout",
            trigger_gaps=(GAP_SOURCE_NOT_CONNECTED, GAP_QUERY_TOO_NARROW,
                          GAP_TOOL_FAILURE),
            trigger_failures=("selection.analyze",),
            gain=0.45, gain_label="补需求侧独立证据",
            human="价格源未补齐，切换热点源补需求证据"))
        # ---- 换数据源：先例案例
        add(Route(
            route_id="source.precedent", kind=ROUTE_SOURCE_SWITCH,
            title="检索历史先例案例",
            action={"type": "precedent", "keyword": kw},
            trigger_gaps=(GAP_SOURCE_NOT_CONNECTED, GAP_QUERY_TOO_NARROW),
            expected_gain=0.4, gain_label="历史案例可交叉验证方向",
            repair_action="switch_source_retry",
            human_summary="外部源不足，检索历史先例案例交叉验证"))
        # ---- 换工具：同能力选品工具
        add(_tool_route(
            "tool.analyze_selection", ROUTE_TOOL_SWITCH,
            "换同能力选品工具 analyze_selection", "analyze_selection",
            {"keyword": kw, "market": market}, agent="Selector",
            trigger_gaps=(GAP_TOOL_FAILURE, GAP_EXTRACTION_FAILED),
            trigger_failures=("selection.analyze",),
            gain=0.7, gain_label="同能力另一工具实现可能成功",
            human="选品工具未产出证据，换同能力的另一工具重试"))
        # ---- 换工具：品牌证据工具
        add(_tool_route(
            "tool.brands", ROUTE_TOOL_SWITCH, "换品牌证据工具",
            "list_brands", {"market": "all"}, agent="Brand",
            trigger_gaps=(GAP_QUERY_TOO_NARROW,),
            gain=0.35, gain_label="品牌格局可佐证品类需求",
            human="补品牌格局证据佐证品类判断"))
        # ---- 换工具：跨境数据工具（无 key 时诚实 unavailable）
        add(_tool_route(
            "tool.sorftime", ROUTE_TOOL_SWITCH, "换跨境数据工具 Sorftime",
            "sorftime_call", {"tool_name": "product_search",
                              # arguments 须为参数对象：传裸关键词字符串会
                              # 被 sorftime_call_tool 判 invalid_arguments
                              "arguments": {"keyword": kw}},
            agent="Scout",
            trigger_gaps=(GAP_SOURCE_NOT_CONNECTED,),
            gain=0.55, gain_label="跨境源可能有同类带价数据",
            human="尝试跨境数据工具补同类价格证据"))
        # ---- 换查询策略：同义词/类目树/品牌词/长尾词
        for i, item in enumerate(query_expansion_plan(kw, limit=6)):
            variant = item["variant"]
            strategy = item["strategy"]
            add(_tool_route(
                f"query.{strategy}.{i}", ROUTE_QUERY_EXPAND,
                f"换查询策略（{item['strategy_label']}）：{variant}",
                "selection.analyze",
                {"keyword": variant, "market": market}, agent="Selector",
                trigger_gaps=(GAP_QUERY_TOO_NARROW, GAP_EXTRACTION_FAILED,
                              GAP_SOURCE_NOT_CONNECTED),
                gain=item.get("expected_gain", 0.6),
                gain_label=item.get("gain_label", ""),
                repair_action="expand_query",
                human=f"原查询词未命中样本，改用{item['strategy_label']}"
                      f"「{variant}」补查"))
        # ---- 换执行策略：子任务分解（子词并行探路，顺序执行保预算）
        subterms = [s for s in _decompose_terms(kw) if s != kw][:3]
        if subterms:
            add(Route(
                route_id="strategy.decompose", kind=ROUTE_STRATEGY_SWITCH,
                title="子任务分解探路（子品类词逐个探查）",
                action={"type": "decompose", "subterms": subterms,
                        "market": market, "agent": "Selector"},
                trigger_gaps=(GAP_QUERY_TOO_NARROW,),
                expected_gain=0.6, gain_label="子词更易命中带价样本",
                cost_tool_calls=len(subterms),
                repair_action="expand_query",
                human_summary="整词未命中，分解为子品类词逐个探路"))
        # ---- 换执行策略：先粗后细（类目词先行）
        coarse = _coarse_term(kw)
        if coarse and coarse != kw:
            add(_tool_route(
                "strategy.coarse_to_fine", ROUTE_STRATEGY_SWITCH,
                f"先粗后细：先查类目词「{coarse}」", "selection.analyze",
                {"keyword": coarse, "market": market}, agent="Selector",
                trigger_gaps=(GAP_QUERY_TOO_NARROW,),
                gain=0.55, gain_label="粗粒度类目更易有样本再细化",
                repair_action="expand_query",
                human=f"细词未命中，先按类目词「{coarse}」粗查再细化"))
        # ---- 换模型角色重试：Scout 角色重跑（不同工具权限面/市场）
        add(_tool_route(
            "model_role.scout_retry", ROUTE_MODEL_ROLE_RETRY,
            "换模型角色重试（Scout 角色跨市场重跑）", "selection.analyze",
            {"keyword": kw,
             "market": "cross_border" if market != "cross_border"
             else "domestic"},
            agent="Scout",
            trigger_gaps=(GAP_MODEL_FAILURE, GAP_TOOL_FAILURE),
            trigger_failures=("selection.analyze",),
            gain=0.5, gain_label="换角色与市场重跑可能绕过原失败",
            human="原角色执行未产出，换 Scout 角色跨市场重跑"))
    else:
        # ---- 无品类词的通用绕行：换数据源补独立来源
        add(_tool_route(
            "source.hotspots", ROUTE_SOURCE_SWITCH, "切换热点数据源",
            "search_hotspots", {"market": "all", "limit": 5},
            agent="Scout", trigger_gaps=(GAP_TOOL_FAILURE,),
            gain=0.5, gain_label="补独立证据来源",
            human="已有来源不足，切换热点源补查"))
        add(_tool_route(
            "source.inventory", ROUTE_SOURCE_SWITCH, "盘点数据源连接状态",
            "list_data_sources", {}, agent="Scout",
            trigger_gaps=(GAP_SOURCE_NOT_CONNECTED, GAP_TOOL_FAILURE),
            gain=0.25, gain_label="确认哪些数据源真实可用",
            human="先盘点数据源连接状态，定位可用源"))
        add(Route(
            route_id="model_role.replan", kind=ROUTE_MODEL_ROLE_RETRY,
            title="换模型角色重新规划工具选择",
            action={"type": "replan"},
            trigger_gaps=(GAP_MODEL_FAILURE, GAP_TOOL_FAILURE),
            trigger_failures=tuple(ctx.failed_tools or ()),
            expected_gain=0.55, gain_label="重规划可能选出未试工具",
            repair_action="switch_source_retry",
            human_summary="原工具选择未产出证据，换角色重新规划补查"))

    # ---- 缓存刷新路线（缓存过期时优先）
    if GAP_CACHE_STALE in gaps and kw:
        add(_tool_route(
            "source.cache_refresh", ROUTE_SOURCE_SWITCH, "刷新缓存重试",
            "selection.analyze", {"keyword": kw, "market": market},
            agent="Selector", trigger_gaps=(GAP_CACHE_STALE,),
            gain=0.75, gain_label="刷新后样本时效恢复",
            repair_action="refresh_cache_retry",
            human="缓存已过期，刷新后重新取证"))

    for r in routes:
        r.score = score_route(r, ctx)
    routes = [r for r in routes if r.score >= min_score]
    routes.sort(key=lambda r: (-r.score, r.route_id))
    return routes[:max_routes]


def _decompose_terms(keyword: str) -> list:
    """子任务分解：整词拆为子品类词（去修饰后的分段核心词）。"""
    import re
    kw = (keyword or "").strip()
    if not kw:
        return []
    terms = []
    for seg in re.split(r"[\s，,、/·\-—]+", kw):
        seg = seg.strip()
        if seg and seg != kw and seg not in terms:
            terms.append(seg)
    # 中文复合词：宠物喂食器 → 喂食器/宠物用品 子词探路
    for suffix in ("喂食器", "饮水机", "猫砂盆", "喂食机"):
        if kw.endswith(suffix) and kw != suffix and suffix not in terms:
            terms.append(suffix)
    return terms


def _coarse_term(keyword: str) -> str:
    """先粗后细的粗粒度类目词（类目树上溯一层）。"""
    from .agent_evidence_repair import CATEGORY_TREE
    kw = (keyword or "").strip()
    for key, parent in CATEGORY_TREE.items():
        if key in kw:
            return parent
    return ""


# ---------------------------------------------------------------- 证据硬门

def validate_evidence_gate(ev: dict) -> tuple:
    """替代路线证据硬门：source + data_time + content_hash 缺一拒绝。"""
    if not isinstance(ev, dict):
        return False, "证据不是对象"
    if not str(ev.get("source") or "").strip():
        return False, "证据缺 source"
    if not str(ev.get("content_hash") or "").strip():
        return False, "证据缺 content_hash"
    if not (ev.get("data_time") or ev.get("fetched_at")):
        return False, "证据缺 data_time"
    return True, ""


def make_route_evidence(tool: str, value: Any, *, domain: str = "",
                        resource_ref: str = "", summary: str = "",
                        quality_scope: str = "替代路线补查证据",
                        is_demo: Optional[bool] = None,
                        payload: Any = None) -> dict:
    """构造带硬门三要素的路线证据（source/data_time/content_hash）。"""
    fetched = _now_iso()
    data_time = fetched
    if isinstance(value, dict):
        data_time = (value.get("data_time") or value.get("data_as_of")
                     or fetched)
        if is_demo is None:
            is_demo = bool(value.get("is_demo")) or value.get(
                "data_status") in ("demo_only", "insufficient_data")
    return {
        "source": tool, "domain": domain, "resource_ref": resource_ref,
        "fetched_at": fetched, "data_time": data_time,
        "content_hash": content_hash_of(
            value if isinstance(value, (dict, list)) else {"value": value}),
        "is_demo": bool(is_demo), "quality_scope": quality_scope,
        "summary": summary or str(value)[:200],
        "payload": payload if payload is not None else (
            value if isinstance(value, (dict, list)) else {"value": value}),
    }


def _is_unavailable_value(value: Any) -> bool:
    """工具诚实不可用（needs_key/needs_config 等）：不算失败重试。"""
    if not isinstance(value, dict):
        return False
    status = str(value.get("status") or value.get("data_status") or "")
    # invalid_arguments 等错误状态同样不得冒充证据入账（2026-12-17
    # 审计：Sorftime 路线参数错误结果被记 evidence_added）
    return status in ("needs_key", "needs_config", "needs_license",
                      "unavailable", "not_configured",
                      "invalid_arguments", "error", "failed")


# 抽取路线 outcome 真实性（审计 §6.3 第 3 项）：公开网页抽取
# （Crawl4AI 经 selection.analyze 国内链路）须真实执行并产出
# 带价条目才记 evidence_added；验证码墙/登录墙/robots 拦截记
# extraction_failed 并写入缺口清单（已尝试路线），不得把抽取
# 失败的载荷包装成证据虚报收益。
_EXTRACTION_WALL_CODES = ("captcha_wall", "login_wall", "robots_disallowed")
_SELECTION_TOOLS = ("selection.analyze", "analyze_selection")


def _extraction_failure_reason(value: Any) -> str:
    """抽取失败检出：source_status 墙类 reason_code 或错误文本标记。"""
    if not isinstance(value, dict):
        return ""
    for st in value.get("source_status") or []:
        if isinstance(st, dict) and st.get("status") in _EXTRACTION_WALL_CODES:
            return f"{st.get('source') or 'crawl4ai-web'}:{st['status']}"
    blob = " ".join(str(value.get(k) or "")
                    for k in ("error", "real_error"))
    low = blob.lower()
    if "captcha" in low or "验证码" in blob or "人机验证" in blob:
        return "captcha_wall"
    if "login_wall" in low or "登录墙" in blob:
        return "login_wall"
    if "robots_disallowed" in low:
        return "robots_disallowed"
    return ""


def _priced_evidence_count(value: Any) -> int:
    """选品结果中的带价条目数（priced_count/候选带价样本/items 带价）。"""
    if not isinstance(value, dict):
        return 0
    pc = value.get("priced_count")
    if isinstance(pc, (int, float)) and pc > 0:
        return int(pc)
    n = 0
    for c in value.get("candidates") or []:
        if not isinstance(c, dict):
            continue
        prov = c.get("provenance") or {}
        if prov.get("priced_samples") or prov.get("priced_count") \
                or c.get("price_cny"):
            n += 1
    if n:
        return n
    for it in value.get("items") or []:
        if isinstance(it, dict) and it.get("price_cny") is not None:
            n += 1
    return n


# ---------------------------------------------------------------- 路线执行器

class RouteExecutor:
    """按收益排序尝试替代路线，直到充分或穷尽（有界）。

    回调注入（与 supervisor 的 ctx 解耦，便于单测与复用）：
    - emit(etype, payload)：事件出口（route.* 与旧 evidence.*）
    - call_tool(step_id, tool, args, agent) -> ToolResult 形状
    - add_evidence(step_id, ev) -> evidence_id
    - check_sufficient() -> (bool, missing_items)
    - on_tool_result(route, res) -> evidence dict | None（可更新
      调用方状态，如选品 result；返回 None 表示只记尝试不入账）
    - cost_lookup(route) -> found dict | None
    - precedent_fn(route) -> list[evidence dict]
    - replan_fn(route) -> evidence dict | None
    fatal_exceptions：暂停/取消/预算异常原样上抛，不吞。
    """

    def __init__(self, *, emit: Callable, call_tool: Callable,
                 add_evidence: Callable, check_sufficient: Callable,
                 on_tool_result: Optional[Callable] = None,
                 cost_lookup: Optional[Callable] = None,
                 precedent_fn: Optional[Callable] = None,
                 replan_fn: Optional[Callable] = None,
                 step_id: str = "route", agent_role: str = "Supervisor",
                 max_total_attempts: int = DEFAULT_MAX_TOTAL_ATTEMPTS,
                 deadline_s: float = DEFAULT_DEADLINE_S,
                 fatal_exceptions: tuple = (),
                 legacy_repair_events: bool = True,
                 tool_call_budget: Optional[int] = None):
        self.emit = emit
        self.call_tool = call_tool
        self.add_evidence = add_evidence
        self.check_sufficient = check_sufficient
        self.on_tool_result = on_tool_result
        self.cost_lookup = cost_lookup
        self.precedent_fn = precedent_fn
        self.replan_fn = replan_fn
        self.step_id = step_id
        self.agent_role = agent_role
        self.max_total_attempts = max_total_attempts
        self.deadline_s = deadline_s
        self.fatal_exceptions = tuple(fatal_exceptions or ())
        self.legacy_repair_events = legacy_repair_events
        # 预算预留：路线工具调用子预算（修复+路线合计 ≤总预算 60%
        # 由调用方折算传入）；触顶即停新补查，保结论步额度。
        self.tool_call_budget = tool_call_budget
        self.tool_calls_used = 0
        self.budget_reserve_reached = False

    def _budget_allows(self, route: Route, extra: int = 0) -> bool:
        if self.tool_call_budget is None:
            return True
        if self.tool_calls_used + extra + max(route.cost_tool_calls, 1) \
                > self.tool_call_budget:
            self.budget_reserve_reached = True
            return False
        return True

    # -- 内部：单次尝试（探针 + 提交两段式）
    # 探针段只做只读取证（call_tool/precedent 读取），不落证据、
    # 不调 on_tool_result/cost_lookup（调用方状态变更）；提交段在
    # 主线程串行执行 on_tool_result/cost_lookup + 证据硬门 +
    # add_evidence。并行路线据此安全并发探针、串行提交，首成
    # 胜出后其余探针结果作废（outcome=cancelled_superseded）。
    def _probe_once(self, route: Route, attempt_no: int,
                    ctx: RouteContext):
        action = route.action or {}
        atype = action.get("type") or "tool"
        gap_kind = (route.trigger_gaps[0] if route.trigger_gaps
                    else (ctx.gaps[0].get("kind") if ctx.gaps else "unknown"))
        attempt = {"route_id": route.route_id, "route_kind": route.kind,
                   "gap_kind": gap_kind, "action": route.repair_action,
                   "attempt": attempt_no, "outcome": "failed",
                   "tool": action.get("tool") or "",
                   "keyword": (action.get("args") or {}).get("keyword")
                   or action.get("keyword") or "",
                   "market": (action.get("args") or {}).get("market") or "",
                   "evidence_ids": []}
        probe = {"tool_results": [], "evidence_dicts": [],
                 "deferred": None}
        try:
            if atype == "tool":
                _args = dict(action.get("args") or {})
                # 路线尝试独立幂等键：同 step/tool/args 的刷新/重试路线
                # 不得被首查幂等去重吞掉（O12 缓存刷新真 bug 修复）
                _args["_route_attempt"] = f"{route.route_id}:{attempt_no}"
                self.tool_calls_used += 1
                res = self.call_tool(self.step_id, action["tool"],
                                     _args,
                                     action.get("agent") or self.agent_role)
                if res is not None and getattr(res, "ok", False):
                    value = getattr(res, "value", None)
                    if _is_unavailable_value(value):
                        attempt["outcome"] = "unavailable"
                        attempt["note"] = "工具诚实不可用（未配置），不冒充证据"
                    elif action["tool"] in _SELECTION_TOOLS \
                            and _priced_evidence_count(value) == 0:
                        # 抽取/选品路线无带价条目：不入账证据、不记
                        # evidence_added（审计 §6.3 第 3 项）；墙类
                        # 拦截记 extraction_failed 入缺口清单
                        reason = _extraction_failure_reason(value)
                        if reason:
                            attempt["outcome"] = "extraction_failed"
                            attempt["error"] = (
                                f"公开页抽取失败（{reason}），"
                                "未产出带价条目")
                            attempt["note"] = (
                                "抽取路线真实执行但被墙拦截，记 "
                                "extraction_failed，不虚报证据收益")
                        else:
                            attempt["outcome"] = "not_found"
                            attempt["note"] = (
                                "选品补查未产出带价条目，"
                                "不记 evidence_added")
                    else:
                        probe["tool_results"].append(
                            (action["tool"], res,
                             f"route:{route.route_id}"))
                elif res is not None:
                    attempt["error"] = str(getattr(res, "error", "") or "")[:160]
            elif atype == "cost_fill":
                probe["deferred"] = "cost_fill"
            elif atype == "precedent":
                evs = self.precedent_fn(route) if self.precedent_fn else []
                probe["evidence_dicts"] = list(evs or [])
                if not probe["evidence_dicts"]:
                    attempt["outcome"] = "not_found"
            elif atype == "decompose":
                wall_reason = ""
                for sub in (action.get("subterms") or [])[:3]:
                    self.tool_calls_used += 1
                    res = self.call_tool(
                        self.step_id, "selection.analyze",
                        {"keyword": sub,
                         "market": action.get("market") or "both"},
                        action.get("agent") or "Selector")
                    if res is not None and getattr(res, "ok", False) \
                            and not _is_unavailable_value(
                                getattr(res, "value", None)):
                        value = getattr(res, "value", None)
                        if _priced_evidence_count(value) == 0:
                            # 子词抽取无带价条目不入账；墙类拦截留因
                            wall_reason = wall_reason or \
                                _extraction_failure_reason(value)
                            continue
                        probe["tool_results"].append(
                            ("selection.analyze", res, f"selection:{sub}"))
                if not probe["tool_results"]:
                    if wall_reason:
                        attempt["outcome"] = "extraction_failed"
                        attempt["error"] = (
                            f"子词抽取失败（{wall_reason}），"
                            "未产出带价条目")
                        attempt["note"] = (
                            "抽取路线真实执行但被墙拦截，记 "
                            "extraction_failed，不虚报证据收益")
                    else:
                        attempt["outcome"] = "failed"
            elif atype == "replan":
                ev = self.replan_fn(route) if self.replan_fn else None
                if isinstance(ev, dict):
                    probe["evidence_dicts"] = [ev]
                elif ev:
                    probe["evidence_dicts"] = list(ev)
                else:
                    attempt["outcome"] = "not_found"
            else:
                attempt["outcome"] = "unsupported_action"
        except self.fatal_exceptions:
            raise
        except Exception as e:  # 单路线异常不拖垮整轮绕行
            attempt["outcome"] = "failed"
            attempt["error"] = f"{type(e).__name__}: {str(e)[:160]}"
            return attempt, {"tool_results": [], "evidence_dicts": [],
                             "deferred": None}
        return attempt, probe

    def _commit_attempt(self, route: Route, attempt: dict, probe: dict,
                        ctx: RouteContext) -> dict:
        """提交段（主线程串行）：状态变更回调 + 证据硬门 + 落账。"""
        evidence_dicts = list(probe.get("evidence_dicts") or [])
        if probe.get("deferred") == "cost_fill":
            found = self.cost_lookup(route) if self.cost_lookup else None
            if found:
                attempt["cost_cny"] = found.get("cost_cny")
                attempt["cost_source"] = found.get("cost_source")
                attempt["pending_confirmation"] = bool(
                    found.get("pending_confirmation"))
                pending = attempt["pending_confirmation"]
                evidence_dicts = [make_route_evidence(
                    "merchant_default_cost" if pending
                    else "merchant_cost_config", found,
                    domain=ctx.domain,
                    resource_ref=f"cost:{ctx.keyword}",
                    summary=f"成本自动填充 ¥{found.get('cost_cny')}"
                            f"（{'默认·待确认' if pending else '商家成本配置'}）",
                    quality_scope="默认成本·待确认" if pending
                    else "商家成本配置", is_demo=False)]
            else:
                attempt["outcome"] = "not_found"
        for tool, res, ref in probe.get("tool_results") or []:
            ev = None
            if self.on_tool_result is not None:
                ev = self.on_tool_result(route, res)
            if ev is None:
                ev = make_route_evidence(
                    tool, getattr(res, "value", None),
                    domain=ctx.domain, resource_ref=ref,
                    quality_scope=f"替代路线：{route.title}")
            evidence_dicts.extend(
                [ev] if isinstance(ev, dict) else list(ev or []))
        for ev in evidence_dicts:
            ok, reason = validate_evidence_gate(ev)
            if not ok:
                attempt["outcome"] = "evidence_rejected"
                attempt["note"] = f"证据硬门拒绝：{reason}"
                continue
            ev_id = self.add_evidence(self.step_id, ev)
            attempt["evidence_ids"].append(ev_id)
        if attempt["evidence_ids"] and attempt["outcome"] == "failed":
            attempt["outcome"] = "evidence_added"
        return attempt

    def _attempt_once(self, route: Route, attempt_no: int,
                      ctx: RouteContext) -> dict:
        attempt, probe = self._probe_once(route, attempt_no, ctx)
        return self._commit_attempt(route, attempt, probe, ctx)

    def _parallel_eligible(self, route: Route) -> bool:
        """只读路线可并行探针：tool 类须 side_effect=read（未知工具
        不并行）；replan 等含决策状态变更的路线保持串行。"""
        atype = (route.action or {}).get("type") or "tool"
        if atype in ("precedent", "cost_fill", "decompose"):
            return True
        if atype == "tool":
            tool = (route.action or {}).get("tool") or ""
            try:
                from .tools_robust import get_spec
                return get_spec(tool).side_effect == "read"
            except Exception:
                return False
        return False

    def run(self, routes: list, ctx: RouteContext) -> dict:
        """执行路线队列：切换可见、预算有界、穷尽才停。

        独立只读路线先并行探针（ThreadPoolExecutor，首成胜出：
        先补齐证据者提交，其余探针结果作废记
        outcome=cancelled_superseded）；非只读/未入批路线随后串行
        尝试。路线预算（max_total_attempts/deadline）与证据硬门
        不变：探针计数计入 total，提交段仍逐条过 validate_evidence_gate。
        """
        started = time.monotonic()
        attempts: list = []
        routes_tried: list = []
        evidence_ids: list = []
        sufficient, missing = self.check_sufficient()
        self.emit("route.planned", {
            "routes": [r.to_dict() for r in routes],
            "route_count": len(routes),
            "max_total_attempts": self.max_total_attempts,
            "human_summary": (f"已规划 {len(routes)} 条替代路线，"
                              "按预期收益排序逐条尝试"),
            "gap_kinds": sorted(ctx.gap_kinds),
            "failed_tools": list(ctx.failed_tools or [])})
        current_label = "primary"
        total = 0
        attempts_done: dict = {}

        def _emit_switched(route, from_label):
            reason = (f"缺口 {','.join(sorted(ctx.gap_kinds)) or '证据不足'}"
                      f" 未补齐，切换到「{route.title}」")
            self.emit("route.switched", {
                "from_route": from_label, "to_route": route.route_id,
                "route_kind": route.kind,
                "kind_label": ROUTE_KIND_LABELS.get(route.kind, route.kind),
                "reason": reason, "human_summary": route.human_summary
                or f"切换到替代路线：{route.title}",
                "expected_gain": route.expected_gain,
                "gain_label": route.gain_label,
                "cost": {"tool_calls": route.cost_tool_calls,
                         "credits": route.cost_credits},
                "score": round(route.score, 4)})

        def _emit_repair_attempted(route, total_no):
            if not self.legacy_repair_events:
                return
            self.emit("evidence.repair_attempted", {
                "gap_kind": (route.trigger_gaps[0]
                             if route.trigger_gaps else "unknown"),
                "action": route.repair_action, "attempt": total_no,
                "max_attempts": self.max_total_attempts,
                "tool": (route.action or {}).get("tool") or "",
                "route_id": route.route_id,
                "route_kind": route.kind,
                "keyword": (route.action.get("args") or {}).get(
                    "keyword") or "",
                "market": (route.action.get("args") or {}).get(
                    "market") or "",
                "note": route.human_summary or route.title})

        def _emit_attempt_events(route, attempt, sufficient_now):
            self.emit("route.attempted", {
                "route_id": route.route_id, "route_kind": route.kind,
                "attempt": attempt["attempt"],
                "outcome": attempt["outcome"],
                "tool": attempt.get("tool") or "",
                "evidence_ids": attempt.get("evidence_ids") or [],
                "error": attempt.get("error") or "",
                "human_summary": _attempt_summary(route, attempt,
                                                  sufficient_now)})
            if self.legacy_repair_events and attempt["outcome"] in (
                    "repaired", "evidence_added"):
                self.emit("evidence.repaired", {
                    "gap_kind": attempt["gap_kind"],
                    "action": route.repair_action,
                    "attempt": attempt["attempt"],
                    "tool": attempt.get("tool") or "",
                    "route_id": route.route_id,
                    "evidence_id": (attempt["evidence_ids"][0]
                                    if attempt["evidence_ids"] else None),
                    "cost_cny": attempt.get("cost_cny"),
                    "cost_source": attempt.get("cost_source"),
                    "pending_confirmation": attempt.get(
                        "pending_confirmation"),
                    "note": _attempt_summary(route, attempt, sufficient_now)})

        # ---- 并行探针阶段：独立只读路线并发取证，首成胜出
        eligible = ([r for r in routes if self._parallel_eligible(r)]
                    if not sufficient else [])
        if len(eligible) >= 2:
            batch = []
            batch_cost = 0
            for route in eligible:
                if total >= self.max_total_attempts:
                    break
                if time.monotonic() - started > self.deadline_s:
                    break
                # 并行批次按累计成本预留预算，避免整批探针超子预算
                if not self._budget_allows(route, extra=batch_cost):
                    break
                batch_cost += max(route.cost_tool_calls, 1)
                total += 1
                attempts_done[route.route_id] = 1
                batch.append((route, total))
            if len(batch) >= 2:
                for route, tno in batch:
                    _emit_switched(route, current_label)
                    current_label = route.route_id
                    routes_tried.append(route.route_id)
                    _emit_repair_attempted(route, tno)
                from concurrent.futures import (
                    ThreadPoolExecutor, as_completed)
                fatal = None
                with ThreadPoolExecutor(
                        max_workers=min(4, len(batch))) as ex:
                    futs = {ex.submit(self._probe_once, route, tno, ctx):
                            (route, tno) for route, tno in batch}
                    for fut in as_completed(futs):
                        route, tno = futs[fut]
                        try:
                            attempt, probe = fut.result()
                        except self.fatal_exceptions as e:
                            fatal = e
                            for f in futs:
                                f.cancel()
                            continue
                        if fatal is not None or sufficient:
                            # 首成胜出：其余探针结果作废（线程不可
                            # 强杀，取消未启动者、丢弃已完成者证据）
                            attempt["outcome"] = "cancelled_superseded"
                            attempt["note"] = (
                                "已有路线补齐证据或执行被中断，"
                                "本路线探针结果作废")
                            attempts.append(attempt)
                            _emit_attempt_events(route, attempt, sufficient)
                            continue
                        attempt = self._commit_attempt(
                            route, attempt, probe, ctx)
                        evidence_ids.extend(
                            attempt.get("evidence_ids") or [])
                        sufficient, missing = self.check_sufficient()
                        if sufficient and attempt["outcome"] in (
                                "evidence_added", "failed",
                                "extraction_failed"):
                            attempt["outcome"] = "repaired"
                        attempts.append(attempt)
                        _emit_attempt_events(route, attempt, sufficient)
                if fatal is not None:
                    raise fatal

        # ---- 串行阶段：非并行路线与并行未用满尝试的路线
        for route in routes:
            if sufficient:
                break
            if total >= self.max_total_attempts:
                break
            if time.monotonic() - started > self.deadline_s:
                break
            if not self._budget_allows(route):
                # 子预算触顶：停止新补查，预留额度给结论步
                break
            remaining_attempts = (max(route.max_attempts, 1)
                                  - attempts_done.get(route.route_id, 0))
            if remaining_attempts <= 0:
                continue
            if route.route_id not in routes_tried:
                _emit_switched(route, current_label)
                routes_tried.append(route.route_id)
            current_label = route.route_id
            route_started = time.monotonic()
            for _ in range(remaining_attempts):
                if total >= self.max_total_attempts:
                    break
                if time.monotonic() - route_started > route.time_budget_s \
                        and total > 0:
                    break
                total += 1
                attempts_done[route.route_id] = (
                    attempts_done.get(route.route_id, 0) + 1)
                _emit_repair_attempted(route, total)
                attempt = self._attempt_once(route, total, ctx)
                evidence_ids.extend(attempt.get("evidence_ids") or [])
                sufficient, missing = self.check_sufficient()
                if sufficient and attempt["outcome"] in (
                        "evidence_added", "failed",
                        "extraction_failed"):
                    attempt["outcome"] = "repaired"
                attempts.append(attempt)
                _emit_attempt_events(route, attempt, sufficient)
                if sufficient:
                    break
        exhausted = not sufficient
        if exhausted:
            self.emit("route.exhausted", {
                "attempts_total": total, "routes_tried": routes_tried,
                "missing_items": missing or [],
                "budget_reserve_reached": self.budget_reserve_reached,
                "tool_calls_used": self.tool_calls_used,
                "tool_call_budget": self.tool_call_budget,
                "human_summary": (
                    "修复/路线子预算已达上限（总预算 60%），停止新补查，"
                    "预留额度产出降级结论"
                    if self.budget_reserve_reached else
                    f"替代路线已穷尽（尝试 {total} 次、"
                    f"{len(routes_tried)} 条路线），按现有证据有界收尾")})
        attempts.sort(key=lambda a: a.get("attempt") or 0)
        return {"sufficient": sufficient, "exhausted": exhausted,
                "attempts": attempts, "routes_tried": routes_tried,
                "evidence_ids": evidence_ids,
                "missing_items": missing or [],
                "attempts_total": total,
                "budget_reserve_reached": self.budget_reserve_reached,
                "tool_calls_used": self.tool_calls_used,
                "elapsed_s": round(time.monotonic() - started, 3)}


def _attempt_summary(route: Route, attempt: dict, sufficient: bool) -> str:
    outcome = attempt.get("outcome")
    if outcome == "cancelled_superseded":
        return f"路线「{route.title}」并行探针已被先补齐的路线取代，结果作废"
    if outcome == "repaired" or sufficient:
        return f"路线「{route.title}」已补齐证据，继续原任务"
    if outcome == "evidence_added":
        return f"路线「{route.title}」补到新证据，继续尝试下一条路线"
    if outcome == "unavailable":
        return f"路线「{route.title}」工具未配置不可用，继续下一条路线"
    if outcome == "not_found":
        return f"路线「{route.title}」未找到可用数据，继续下一条路线"
    if outcome == "evidence_rejected":
        return f"路线「{route.title}」证据未过硬门已拒绝，继续下一条路线"
    if outcome == "extraction_failed":
        return (f"路线「{route.title}」公开页抽取失败（验证码墙/限流），"
                "已记入缺口清单，继续下一条路线")
    return f"路线「{route.title}」未补到证据，继续下一条路线"


def build_exhausted_action_required(gaps: list, route_outcome: dict,
                                    missing_items: list) -> dict:
    """路线穷尽后的行动卡：复用 evidence.action_required 结构，
    repair_attempts 含全部路线尝试（缺什么/为什么/已尝试/下一步）。"""
    attempts = []
    for a in (route_outcome or {}).get("attempts") or []:
        attempts.append({
            "gap_kind": a.get("gap_kind"), "action": a.get("action"),
            "attempt": a.get("attempt"), "tool": a.get("tool"),
            "keyword": a.get("keyword"), "market": a.get("market"),
            "route_id": a.get("route_id"), "route_kind": a.get("route_kind"),
            "outcome": a.get("outcome")})
    card = build_action_required(gaps, attempts, missing_items)
    card["route_attempts"] = attempts
    card["routes_tried"] = (route_outcome or {}).get("routes_tried") or []
    card["routes_exhausted"] = bool((route_outcome or {}).get("exhausted"))
    return card
