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


def expansion_variants(keyword: str, limit: int = 3) -> list:
    """查询扩查变体：去窄修饰词 → 同义词/类目词 → 分段核心词。"""
    kw = (keyword or "").strip()
    if not kw:
        return []
    variants = []

    def _add(v):
        v = (v or "").strip()
        if v and v != kw and v not in variants:
            variants.append(v)

    core = kw
    for mod in _NARROW_MODIFIERS:
        core = core.replace(mod, "")
    _add(core)
    for key, syn in _SYNONYMS.items():
        if key in kw:
            _add(syn)
    segments = [s for s in re.split(r"[\s，,、/·\-—]+", kw) if s]
    for seg in segments:
        _add(seg)
    return variants[:limit]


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
                          missing_items: list) -> dict:
    """行动卡：自动修复全试过仍不足时引导用户（而非直接拒绝）。

    带缺什么/为什么/去哪配（一键入口）/快捷填写字段/有界结论选项；
    touchpoint 标注供人工触点统计。推荐选项置顶（负担原则）。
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
    return {
        "missing": missing,
        "missing_items": missing_items or [],
        "why": primary.get("why") or _GAP_WHY[GAP_UNKNOWN],
        "gap_kind": primary.get("kind") or GAP_UNKNOWN,
        "gaps": gaps or [],
        "repair_attempts": repair_attempts or [],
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
