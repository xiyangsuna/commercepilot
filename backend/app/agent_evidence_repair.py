"""证据不足处置：自动诊断缺因 → 自动修复（有上限）→ 行动卡引导。

用户硬标准：证据不足不直接拒绝。先排查为什么缺、能修的直接修并在
执行流可见；修不了才停，且停必须带完整处置信息（缺什么/为什么缺/
已尝试修复清单/用户下一步带入口）。证据硬门不变：修复不编造数据，
默认成本填充明示来源与「默认·待确认」口径，结论质量相应封顶。

负担原则：排查/补查/重试/填推荐值全自动；只有写动作审批、凭据/
注册、真正不可逆或高风险决策才找用户。需用户动作的事件统一带
touchpoint 标注（类型/是否必需/是否一键可完成），供验收统计人工触点。
"""
from __future__ import annotations

import re
from typing import Any, Optional

MAX_REPAIR_ROUNDS = 3

# 缺因分类（事件 evidence.gap_diagnosed 的 gap.kind）
GAP_SOURCE_NOT_CONNECTED = "source_not_connected"   # 数据源未连接/未配置
GAP_QUERY_TOO_NARROW = "query_too_narrow"           # 查询词太窄
GAP_EXTRACTION_FAILED = "extraction_failed"         # 抽取失败/被限流
GAP_CACHE_STALE = "cache_stale"                     # 缓存过期
GAP_CANDIDATE_NO_DATA = "candidate_no_data"         # 候选本身无数据
GAP_COST_MISSING = "cost_missing"                   # 成本参数未填
GAP_TOOL_FAILURE = "tool_failure"                   # 工具调用失败
GAP_MODEL_FAILURE = "model_failure"                 # 模型调用失败
GAP_UNKNOWN = "unknown"

_GAP_WHY = {
    GAP_SOURCE_NOT_CONNECTED: "真实数据源未连接或密钥/执照未配置，取不到真实样本",
    GAP_QUERY_TOO_NARROW: "查询词过窄，数据源未返回带价样本",
    GAP_EXTRACTION_FAILED: "公开页抽取失败或被限流，样本未取回",
    GAP_CACHE_STALE: "命中缓存已过期，样本时效不足",
    GAP_CANDIDATE_NO_DATA: "该品类在已连接数据源中暂无带价样本",
    GAP_COST_MISSING: "商家成本未填写且无可复用成本口径，利润测算无依据",
    GAP_TOOL_FAILURE: "取证工具调用失败，未产出证据",
    GAP_MODEL_FAILURE: "模型调用失败，规划/分析未产出可用结果",
    GAP_UNKNOWN: "证据缺口原因未明，需补充信息后重跑",
}

_GAP_ACTIONS = {
    GAP_SOURCE_NOT_CONNECTED: ["switch_source_retry",
                               "crawl4ai_public_extract"],
    GAP_QUERY_TOO_NARROW: ["expand_query", "switch_source_retry"],
    GAP_EXTRACTION_FAILED: ["switch_source_retry", "expand_query"],
    GAP_CACHE_STALE: ["refresh_cache_retry", "switch_source_retry"],
    GAP_CANDIDATE_NO_DATA: ["expand_query", "switch_source_retry"],
    GAP_COST_MISSING: ["merchant_memory_or_default_cost"],
    GAP_TOOL_FAILURE: ["switch_source_retry", "expand_query"],
    GAP_MODEL_FAILURE: ["switch_source_retry"],
    GAP_UNKNOWN: ["expand_query", "switch_source_retry"],
}

# 用户侧缺项：自动修复全试过仍缺时才出行动卡找用户
_USER_SIDE_GAPS = {GAP_SOURCE_NOT_CONNECTED, GAP_COST_MISSING,
                   GAP_CANDIDATE_NO_DATA, GAP_QUERY_TOO_NARROW,
                   GAP_UNKNOWN}

_ENTRY_BY_GAP = {
    GAP_SOURCE_NOT_CONNECTED: {
        "entry_app": "admin", "entry_route": "sources",
        "entry_path": "admin/sources", "entry_label": "数据源与连接器",
        "api_path": "/api/sources", "touchpoint_type": "credential",
        "one_click": False,
        "quick_fill_fields": [
            {"field": "alliance_key", "label": "联盟/数据源密钥",
             "type": "secret", "required": True}]},
    GAP_COST_MISSING: {
        "entry_app": "admin", "entry_route": "costs",
        "entry_path": "admin/costs", "entry_label": "商家成本配置",
        "api_path": "/api/merchant/costs", "touchpoint_type": "user_input",
        "one_click": True,
        "quick_fill_fields": [
            {"field": "cost_cny", "label": "单件成本（元）",
             "type": "number", "required": True},
            {"field": "price_cny", "label": "目标售价（元）",
             "type": "number", "required": False}]},
    GAP_EXTRACTION_FAILED: {
        "entry_app": "admin", "entry_route": "agent-governance",
        "entry_path": "admin/agent-governance?tab=crawl4ai",
        "entry_label": "Crawl4AI 数据源治理",
        "api_path": "/api/admin/agent-governance/crawl4ai",
        "touchpoint_type": "credential", "one_click": False,
        "quick_fill_fields": [
            {"field": "crawl4ai_allowlist", "label": "公开页抽取域名白名单",
             "type": "text", "required": False}]},
}

_DEFAULT_ENTRY = {
    "entry_app": "ops", "entry_route": "agent-workbench",
    "entry_path": "agent-workbench", "entry_label": "Agent 工作台",
    "api_path": "", "touchpoint_type": "user_input", "one_click": True,
    "quick_fill_fields": [
        {"field": "keyword", "label": "品类/产品关键词",
         "type": "text", "required": False},
        {"field": "cost_cny", "label": "单件成本（元）",
         "type": "number", "required": False},
        {"field": "price_cny", "label": "目标售价（元）",
         "type": "number", "required": False}]}


def touchpoint(type_: str, required: bool, one_click: bool,
               label: str = "") -> dict:
    """人工触点标注：验收统计「需用户动作」次数与一键完成率。"""
    return {"type": type_, "required": bool(required),
            "one_click": bool(one_click), "label": label}


def _gap(kind: str, item: str) -> dict:
    return {"kind": kind, "item": item, "why": _GAP_WHY.get(kind, ""),
            "repairable": True,
            "repair_actions": list(_GAP_ACTIONS.get(kind, [])),
            "user_side": kind in _USER_SIDE_GAPS}


def _text_blob(result: dict) -> str:
    parts = [str(result.get("data_status") or ""),
             str(result.get("real_error") or ""),
             str(result.get("selection_status") or "")]
    parts += [str(n) for n in (result.get("data_notes") or [])]
    parts += [str(m) for m in (result.get("missing_items") or [])]
    for s in result.get("source_status") or []:
        if isinstance(s, dict):
            parts.append(str(s.get("status") or ""))
            parts.append(str(s.get("detail") or ""))
            parts.append(str(s.get("error") or ""))
    cache = result.get("cache") or {}
    if isinstance(cache, dict):
        parts.append(str(cache.get("status") or ""))
        parts.append("stale" if cache.get("stale") else "")
    return " ".join(parts)


def classify_selection_gaps(result: dict, missing_items: list, *,
                            tool_ok: bool = True,
                            tool_error: str = "") -> list:
    """选品证据缺口分类：每条缺失项 → 缺因 + 自动修复动作清单。"""
    result = result or {}
    blob = _text_blob(result)
    low = blob.lower()
    candidates = result.get("candidates") or []
    priced = [c for c in candidates
              if (c.get("provenance") or {}).get("priced_samples")
              or (c.get("provenance") or {}).get("priced_count")]
    gaps = []
    for m in missing_items or []:
        item = str(m.get("item") if isinstance(m, dict) else m)
        if "成本" in item:
            gaps.append(_gap(GAP_COST_MISSING, item))
            continue
        # 价格样本类缺口：按数据源状态细分缺因
        if not tool_ok or tool_error:
            err = (tool_error or "").lower()
            if any(k in err for k in ("crawl", "extract", "429", "rate",
                                      "抽取", "限流")):
                gaps.append(_gap(GAP_EXTRACTION_FAILED, item))
            else:
                gaps.append(_gap(GAP_TOOL_FAILURE, item))
            continue
        if any(k in low for k in ("needs_key", "needs_license",
                                  "needs_config", "未配置", "未接入",
                                  "不可得", "密钥", "执照",
                                  "unreachable_fallback")):
            gaps.append(_gap(GAP_SOURCE_NOT_CONNECTED, item))
        elif any(k in low for k in ("crawl", "抽取", "429", "rate_limit",
                                    "限流")):
            gaps.append(_gap(GAP_EXTRACTION_FAILED, item))
        elif "stale" in low or "缓存" in blob or "过期" in blob:
            gaps.append(_gap(GAP_CACHE_STALE, item))
        elif not candidates or not priced:
            gaps.append(_gap(GAP_QUERY_TOO_NARROW, item))
        else:
            gaps.append(_gap(GAP_CANDIDATE_NO_DATA, item))
    if not gaps and missing_items:
        gaps.append(_gap(GAP_UNKNOWN, str(
            (missing_items[0] or {}).get("item") if isinstance(
                missing_items[0], dict) else missing_items[0])))
    # 同类缺因去重（保留首条）
    seen, out = set(), []
    for g in gaps:
        if g["kind"] in seen:
            continue
        seen.add(g["kind"])
        out.append(g)
    return out


def classify_generic_gaps(missing_items: list, failed_tools: list,
                          evidence_sources: list) -> list:
    """通用执行证据缺口分类：工具失败优先，其次候选无数据。"""
    gaps = []
    item = "真实证据"
    if missing_items:
        first = missing_items[0]
        item = str(first.get("item") if isinstance(first, dict) else first)
    if failed_tools:
        gaps.append(_gap(GAP_TOOL_FAILURE, item))
    elif len(evidence_sources or []) < 2:
        gaps.append(_gap(GAP_CANDIDATE_NO_DATA, item))
    return gaps


_NARROW_MODIFIERS = ("智能", "自动", "大容量", "小容量", "迷你", "家用",
                     "新款", "高端", "平价", "便携", "多功能", "静音",
                     "无线", "电动", "升级款", "旗舰", "Pro", "pro",
                     "MAX", "Plus", "plus")

_SYNONYMS = {"喂食器": "宠物喂食器", "猫砂": "猫砂盆", "饮水机": "宠物饮水机"}

# 类目树（子品类 → 上层类目）：查询扩查的类目策略与先粗后细共用。
CATEGORY_TREE = {
    "喂食器": "宠物用品", "喂食机": "宠物用品", "饮水机": "宠物用品",
    "猫砂盆": "宠物清洁", "猫砂": "宠物清洁", "猫爬架": "宠物用品",
    "狗粮": "宠物食品", "猫粮": "宠物食品", "空气炸锅": "厨房小电",
    "扫地机": "清洁电器", "加湿器": "生活电器", "筋膜枪": "个护电器",
    "电动牙刷": "个护电器", "剃须刀": "个护电器", "保温杯": "水杯水壶",
}

# 品牌词/长尾词扩展的通用后缀（搜索策略词，非品牌事实断言）
_BRAND_SUFFIXES = ("品牌", "旗舰店")
_LONGTAIL_SUFFIXES = ("家用", "性价比", "小型")


def query_expansion_plan(keyword: str, limit: int = 8) -> list:
    """类型化查询扩查计划：每条 {variant, strategy, strategy_label,
    expected_gain, gain_label}，供替代路线引擎逐条成路。

    策略顺序：去窄修饰核心词 → 同义词 → 类目树上溯 → 品牌词 →
    长尾词 → 分段核心词。确定性生成，不编造品牌/价格事实。
    """
    kw = (keyword or "").strip()
    if not kw:
        return []
    plan = []

    def _add(variant, strategy, label, gain, gain_label):
        v = (variant or "").strip()
        if v and v != kw and all(p["variant"] != v for p in plan):
            plan.append({"variant": v, "strategy": strategy,
                         "strategy_label": label, "expected_gain": gain,
                         "gain_label": gain_label})

    core = kw
    for mod in _NARROW_MODIFIERS:
        core = core.replace(mod, "")
    _add(core, "core", "去窄修饰核心词", 0.75, "核心词更易命中带价样本")
    for key, syn in _SYNONYMS.items():
        if key in kw:
            _add(syn, "synonym", "同义词", 0.7, "同义词口径可能有样本")
    for key, parent in CATEGORY_TREE.items():
        if key in kw:
            _add(parent, "category", "类目树上溯", 0.55,
                 "上层类目样本更充足，可再细化")
            _add(f"{parent}{key}", "category", "类目词组合", 0.6,
                 "类目+子品类组合更易命中")
            break
    base = core or kw
    for suf in _BRAND_SUFFIXES:
        _add(f"{base}{suf}", "brand", "品牌词", 0.5,
             "品牌渠道页常有带价样本")
    for suf in _LONGTAIL_SUFFIXES:
        _add(f"{base}{suf}", "longtail", "长尾词", 0.45,
             "长尾场景词可能命中细分样本")
    for seg in re.split(r"[\s，,、/·\-—]+", kw):
        _add(seg, "segment", "分段核心词", 0.5, "分段词更易命中")
    return plan[:limit]


def expansion_variants(keyword: str, limit: int = 3) -> list:
    """查询扩查变体（兼容旧调用）：类型化计划的 variant 列表。"""
    return [p["variant"] for p in query_expansion_plan(keyword, limit=limit)]


# ---------------------------------------------------------------- 路线整合
# 证据修复已整合进替代路线引擎（agent_routes）：修复动作是路线
# 类型之一，旧事件 evidence.repair_attempted/repaired 由路线
# 执行器按 repair_action 继续发出（向后兼容）。

def repair_route_plan(gaps: list, *, keyword: str = "", market: str = "both",
                      failed_tools: list = None,
                      attempted_signatures: set = None,
                      user_cost=None, user_price=None,
                      has_candidates: bool = False, **kw) -> list:
    """按缺口诊断规划替代路线（委托 agent_routes.plan_routes）。"""
    from .agent_routes import RouteContext, plan_routes
    ctx = RouteContext(domain=kw.get("domain", "selection"),
                       loop_kind=kw.get("loop_kind", "B"),
                       keyword=keyword, market=market, gaps=gaps or [],
                       failed_tools=list(failed_tools or []),
                       attempted_signatures=set(attempted_signatures or set()),
                       user_cost=user_cost, user_price=user_price,
                       has_candidates=has_candidates)
    return plan_routes(ctx)


def lookup_cost(keyword: str, candidate_name: str = "",
                platforms: Optional[list] = None,
                selection_ctx: Optional[dict] = None) -> Optional[dict]:
    """成本自动填充：商家记忆/商家成本配置（含默认·待确认）。

    返回 {cost_cny, cost_source, pending_confirmation, detail} 或 None。
    cost_source: merchant_memory（商家手动/导入配置）|
    default_pending_confirmation（默认·待确认，结论质量封顶 partial）。
    """
    selection_ctx = selection_ctx or {}
    mem = selection_ctx.get("memory_cost_cny")
    if mem is not None:
        try:
            return {"cost_cny": float(mem), "cost_source": "merchant_memory",
                    "pending_confirmation": False,
                    "detail": {"source": "merchant_memory",
                               "matched_by": "memory_cost_cny"}}
        except (TypeError, ValueError):
            pass
    try:
        from .services import merchant_config
    except Exception:
        return None
    tried = []
    for pf in list(platforms or []) + ["", "taobao", "1688"]:
        pf = pf or ""
        if pf in tried:
            continue
        tried.append(pf)
        try:
            res = merchant_config.resolve(pf, keyword, candidate_name)
        except Exception:
            continue
        cfg = res.get("config") if isinstance(res, dict) else None
        if cfg and cfg.get("purchase_cost_cny") is not None:
            src = cfg.get("source") or "manual"
            pending = src == "default"
            return {"cost_cny": float(cfg["purchase_cost_cny"]),
                    "cost_source": ("default_pending_confirmation" if pending
                                    else "merchant_memory"),
                    "pending_confirmation": pending,
                    "detail": {"source": src,
                               "matched_by": res.get("matched_by"),
                               "config_id": cfg.get("id"),
                               "platform": cfg.get("platform"),
                               "category": cfg.get("category")}}
    return None


def build_action_required(gaps: list, repair_attempts: list,
                          missing_items: list,
                          route_attempts: list = None) -> dict:
    """行动卡：自动修复/替代路线全试过仍不足时引导用户（而非直接拒绝）。

    带缺什么/为什么/去哪配（一键入口）/快捷填写字段/有界结论选项；
    touchpoint 标注供人工触点统计。推荐选项置顶（负担原则）。
    route_attempts 给定时并入已尝试清单（路线穷尽口径）。
    """
    primary = (gaps or [{}])[0]
    entry = dict(_ENTRY_BY_GAP.get(primary.get("kind"), _DEFAULT_ENTRY))
    missing = [str(m.get("item") if isinstance(m, dict) else m)
               for m in (missing_items or [])]
    options = [
        {"value": "bounded_conclusion",
         "label": "按现有证据给有界结论（证据不足+缺什么）",
         "recommended": True, "action": "bounded_conclusion"},
        {"value": "configure_and_retry",
         "label": f"去{entry['entry_label']}补齐后重跑",
         "recommended": False, "action": "configure_and_retry"},
        {"value": "quick_fill",
         "label": "在此快捷填写缺失参数后继续",
         "recommended": False, "action": "quick_fill"},
    ]
    _trace = build_exhaustion_trace(repair_attempts, route_attempts)
    _attempted = attempted_route_labels(_trace)
    return {
        "missing": missing,
        "missing_items": missing_items or [],
        "why": primary.get("why") or _GAP_WHY[GAP_UNKNOWN],
        "gap_kind": primary.get("kind") or GAP_UNKNOWN,
        "gaps": gaps or [],
        "repair_attempts": (list(repair_attempts or [])
                            + list(route_attempts or [])),
        "route_attempts": route_attempts or [],
        "routes_exhausted": bool(route_attempts),
        # 行动卡三要素（evidence-gate）：为什么自动手段补不了（已
        # 尝试路线清单）/ 去哪补（entry_*）/ 补完续跑入口
        "attempted_routes": _attempted,
        "exhaustion_trace": _trace,
        "why_auto_cannot": ("自动手段已逐项尝试仍未补齐："
                            + ("；".join(_attempted) if _attempted
                               else "无可自动执行的补查路线")),
        "resume_entry": {"route": "agent-workbench",
                         "action": "rerun_after_fix",
                         "label": "补齐后回到工作台重跑本任务",
                         "entry_path": entry["entry_path"]},
        "entry_app": entry["entry_app"],
        "entry_route": entry["entry_route"],
        "entry_path": entry["entry_path"],
        "entry_label": entry["entry_label"],
        "api_path": entry["api_path"],
        "quick_fill_fields": entry["quick_fill_fields"],
        "options": options,
        "recommended_value": "bounded_conclusion",
        "allow_other": True,
        "touchpoint": touchpoint(entry["touchpoint_type"], True,
                                 entry["one_click"],
                                 entry["entry_label"]),
    }


# ---------------------------------------------------------------- 穷尽 9 项
# 终态前穷尽自动手段 9 项（degraded-step-execution）：每项尝试结果
# 写入缺口清单（已尝试路线）。means 键与既有 repair_action / 路线
# 种类映射；未尝试项必须给出未尝试原因（缺口类型不适用等），不虚报。

EXHAUSTION_MEANS = [
    ("expand_query", "扩词补查"),
    ("switch_source", "换数据源"),
    ("public_extract", "公开网页抽取"),
    ("cache_refresh", "缓存刷新重试"),
    ("cost_autofill", "成本自动填充"),
    ("interval_estimation", "假设区间测算"),
    ("decompose_probe", "子任务分解探路"),
    ("model_role_retry", "模型角色重试"),
    ("budget_reserve", "预算预留"),
]

_ACTION_TO_MEANS = {
    "expand_query": "expand_query",
    "switch_source_retry": "switch_source",
    "crawl4ai_public_extract": "public_extract",
    "refresh_cache_retry": "cache_refresh",
    "merchant_memory_or_default_cost": "cost_autofill",
    "assumption_interval_estimation": "interval_estimation",
    "decompose_probe": "decompose_probe",
    "model_role_retry": "model_role_retry",
    "budget_reserve": "budget_reserve",
}

_ROUTE_KIND_TO_MEANS = {
    "query_expand": "expand_query",
    "source_switch": "switch_source",
    "tool_switch": "switch_source",
    "strategy_switch": "decompose_probe",
    "model_role_retry": "model_role_retry",
    "evidence_repair": "cost_autofill",
}

_MEANS_NOT_ATTEMPTED_REASON = {
    "expand_query": "查询扩查未触发（缺口非查询过窄或已无可用变体）",
    "switch_source": "换数据源未触发（无可切换的已连接数据源）",
    "public_extract": "公开网页抽取未触发（无抽取目标或抽取路线未入队）",
    "cache_refresh": "缓存刷新未触发（缺口非缓存过期）",
    "cost_autofill": "成本自动填充未触发（成本口径已齐或无候选可填充）",
    "interval_estimation": "假设区间测算未触发（本闭环无利润测算步）",
    "decompose_probe": "子任务分解未触发（关键词不可分解或未入队）",
    "model_role_retry": "模型角色重试未触发（无模型失败缺口）",
    "budget_reserve": "预算预留生效中（修复/路线子预算未触顶，结论步额度完整）",
}


def _means_of_attempt(attempt: dict) -> Optional[str]:
    action = str(attempt.get("action") or "")
    if action in _ACTION_TO_MEANS:
        return _ACTION_TO_MEANS[action]
    route_kind = str(attempt.get("route_kind") or "")
    if route_kind in _ROUTE_KIND_TO_MEANS:
        return _ROUTE_KIND_TO_MEANS[route_kind]
    route_id = str(attempt.get("route_id") or "")
    if route_id.startswith("strategy.decompose"):
        return "decompose_probe"
    if route_id.startswith("model_role"):
        return "model_role_retry"
    if route_id.startswith("source.market_domestic"):
        return "public_extract"
    if route_id.startswith("source.cache_refresh"):
        return "cache_refresh"
    if route_id.startswith("source."):
        return "switch_source"
    if route_id.startswith("query."):
        return "expand_query"
    return None


def build_exhaustion_trace(repair_attempts: list = None,
                           route_attempts: list = None, *,
                           budget_reserve_reached: bool = False) -> list:
    """穷尽 9 项手段逐项留痕：[{means,label,attempted,outcome,detail}]。

    outcome 取最后一次尝试结果（repaired/evidence_added/failed/
    extraction_failed/not_found/unavailable/stopped_for_conclusion）；
    未尝试项 outcome=not_attempted 并带原因。预算预留项：触顶记
    stopped_for_conclusion（已保结论步），未触顶记 reserve_intact。
    """
    attempts = list(repair_attempts or []) + list(route_attempts or [])
    by_means: dict = {}
    for a in attempts:
        if not isinstance(a, dict):
            continue
        means = _means_of_attempt(a)
        if means:
            by_means.setdefault(means, []).append(a)
    trace = []
    for means, label in EXHAUSTION_MEANS:
        rows = by_means.get(means) or []
        if means == "budget_reserve":
            if budget_reserve_reached or rows:
                trace.append({
                    "means": means, "label": label, "attempted": True,
                    "outcome": "stopped_for_conclusion",
                    "detail": "修复/路线子预算已达总预算 60% 上限，"
                              "停止新补查并预留额度产出降级结论"})
            else:
                trace.append({
                    "means": means, "label": label, "attempted": False,
                    "outcome": "reserve_intact",
                    "detail": _MEANS_NOT_ATTEMPTED_REASON[means]})
            continue
        if rows:
            last = rows[-1]
            outcomes = [str(r.get("outcome") or "failed") for r in rows]
            success = next((o for o in outcomes
                            if o in ("repaired", "evidence_added")), None)
            trace.append({
                "means": means, "label": label, "attempted": True,
                "outcome": success or outcomes[-1],
                "detail": (f"尝试 {len(rows)} 次，结果："
                           + "、".join(outcomes))})
        else:
            trace.append({
                "means": means, "label": label, "attempted": False,
                "outcome": "not_attempted",
                "detail": _MEANS_NOT_ATTEMPTED_REASON[means]})
    return trace


def attempted_route_labels(trace: list) -> list:
    """缺口清单「已尝试路线」人话清单（仅真实尝试过的手段）。"""
    out = []
    for t in trace or []:
        if t.get("attempted"):
            out.append(f"{t['label']}：{t['outcome']}")
    return out


def build_gap_items(missing_items: list, gaps: list = None,
                    exhaustion_trace: list = None,
                    action_required: Optional[dict] = None) -> list:
    """结论缺口节条目：[{item, cause, attempted_routes, entry}]。

    cause 取缺因分类 why（无分类时用缺项 hint）；attempted_routes
    为穷尽手段中真实尝试过的人话清单；entry 仅用户侧缺项给出补齐
    入口（行动卡 entry_path），非用户侧为空串（自动手段已穷尽）。
    """
    gaps = gaps or []
    routes = attempted_route_labels(exhaustion_trace or [])
    items = []
    seen = set()
    for m in missing_items or []:
        if isinstance(m, dict):
            item = str(m.get("item") or "")
            hint = str(m.get("hint") or m.get("import_hint") or "")
        else:
            item, hint = str(m), ""
        if not item or item in seen:
            continue
        seen.add(item)
        gap = next((g for g in gaps
                    if isinstance(g, dict)
                    and (g.get("item") == item
                         or item in str(g.get("item") or ""))), None)
        cause = (gap.get("why") if gap else "") or hint or \
            "证据缺项，自动手段未能补齐"
        user_side = bool(gap.get("user_side")) if gap else False
        entry = ""
        if user_side:
            entry = (action_required or {}).get("entry_path") or \
                (_ENTRY_BY_GAP.get(gap.get("kind"), _DEFAULT_ENTRY)
                 ["entry_path"] if gap else "")
        items.append({"item": item, "cause": cause,
                      "attempted_routes": routes, "entry": entry,
                      "user_side": user_side})
    return items


def repair_summary(gaps: list, repair_attempts: list,
                   action_required: Optional[dict]) -> dict:
    """结论事件附带的处置摘要：缺什么/为什么缺/已尝试修复/下一步。"""
    next_steps = []
    if action_required:
        next_steps.append(
            f"去{action_required.get('entry_label')}"
            f"（{action_required.get('entry_path')}）补齐后重跑")
        next_steps.append("或按现有证据接受有界结论（证据不足+缺什么）")
    return {
        "gap_diagnosis": gaps or [],
        "repair_attempts": repair_attempts or [],
        "next_actions": next_steps,
        "action_required": action_required,
    }



def summarize_touchpoints(events: list) -> dict:
    """人工触点统计：按事件 touchpoint 标注汇总（审批按 approval_id 去重）。

    验收口径：required_total 为真正需要用户动作的触点数；
    one_click_required 为其中一键可完成的；optional_total 为
    自动填充/可选改值等非必需触点（不计入用户负担）。
    """
    required_by_type: dict = {}
    required_total = 0
    one_click_required = 0
    optional_total = 0
    seen_approvals = set()
    for ev in events or []:
        payload = (ev or {}).get("payload") or {}
        tp = payload.get("touchpoint")
        if not isinstance(tp, dict) or not tp.get("type"):
            continue
        if tp.get("type") == "approval":
            aid = tp.get("approval_id") or payload.get("approval_id")
            if aid and aid in seen_approvals:
                continue
            if aid:
                seen_approvals.add(aid)
        if tp.get("required"):
            required_total += 1
            required_by_type[tp["type"]] = (
                required_by_type.get(tp["type"], 0) + 1)
            if tp.get("one_click"):
                one_click_required += 1
        else:
            optional_total += 1
    return {"required_total": required_total,
            "required_by_type": required_by_type,
            "one_click_required": one_click_required,
            "optional_total": optional_total}
