"""思考能力层：规划质量 / 结构化反思 / 多跳证据链 / 假设管理。

定位：确定性纯计算层（无 DB、无模型调用），供 agent_supervisor 在
规划期与步末反思期调用。证据硬门与审批语义不变：本层只提升计划
质量与反思深度，结论仍须过 Critic 独立来源硬门。

借用决策（记 docs/borrow-list.md「思考能力优化」节）：
- LangGraph reflection 模式（generate→reflect→revise 循环形态）：
  步末反思产出结构化裁决并驱动修正/补查，而非一次性结论。
- Reflexion（Shinn et al., 2023）语言化自我反思：反思输出必须
  可执行（缺什么/走哪条路线/置信度依据），反思记忆以断言登记表
  与假设登记表形态持久化，冲突时修正断言而非重跑全程。
- Plan-and-Execute / ReWOO 的计划自检形态：计划产出后按子问题
  覆盖率自查，未覆盖子问题补步而非带病执行。
以上均为模式借用（论文/框架设计），未复制第三方源码；实现为
确定性规则（离线可测），LLM 规划路径产出的计划同样过本层自检。

路线类型名引用韧性线（线1 agent_routes.ROUTE_KINDS）：
source_switch / tool_switch / query_expand / strategy_switch /
model_role_retry / evidence_repair；每条路线同时映射既有证据
修复动作名（agent_evidence_repair 的 repair_actions 词表），
双名并存供执行线消费。
"""
from __future__ import annotations

import copy
import re
from typing import Any, Optional

from .agent_dto import Plan, PlanStep, SideEffect

# ---------------------------------------------------------------- 路线词表

# 线1 路线种类（agent_routes.ROUTE_KINDS）；导入失败时回退本地词表，
# 保证思考层不因韧性线重构而不可用（测试断言两者一致）。
try:
    from .agent_routes import ROUTE_KIND_LABELS as _ROUTE_LABELS
    from .agent_routes import ROUTE_KINDS as _ROUTE_KINDS
except Exception:  # pragma: no cover - 线1 模块缺失兜底
    _ROUTE_KINDS = ("source_switch", "tool_switch", "query_expand",
                    "strategy_switch", "model_role_retry",
                    "evidence_repair")
    _ROUTE_LABELS = {"source_switch": "换数据源", "tool_switch": "换工具",
                     "query_expand": "换查询策略",
                     "strategy_switch": "换执行策略",
                     "model_role_retry": "换模型角色重试",
                     "evidence_repair": "证据修复"}

_ROUTE_REPAIR_ACTIONS = {
    "source_switch": ["switch_source_retry"],
    "tool_switch": ["switch_source_retry"],
    "query_expand": ["expand_query"],
    "strategy_switch": ["expand_query", "switch_source_retry"],
    "model_role_retry": ["switch_source_retry"],
    "evidence_repair": ["merchant_memory_or_default_cost"],
}

ROUTE_TYPES = {kind: {"label": _ROUTE_LABELS.get(kind, kind),
                      "repair_actions": _ROUTE_REPAIR_ACTIONS[kind]}
               for kind in _ROUTE_KINDS}

# 缺因（agent_evidence_repair GAP_*）→ 首选路线（线1 种类名）
GAP_TO_ROUTE = {
    "source_not_connected": "source_switch",
    "query_too_narrow": "query_expand",
    "extraction_failed": "source_switch",
    "cache_stale": "source_switch",
    "candidate_no_data": "query_expand",
    "cost_missing": "evidence_repair",
    "tool_failure": "tool_switch",
    "model_failure": "model_role_retry",
    "unknown": "strategy_switch",
}

# 工具 → 证据种类（反思 missing_detail 的具体证据种类口径）
TOOL_EVIDENCE_KIND = {
    "selection.analyze": "price_samples",
    "selection.calc_profit": "profit_calc",
    "search_hotspots": "demand_signal",
    "orders.anomaly_scan": "order_anomalies",
    "inventory.low_stock": "stock_levels",
    "inventory.overview": "stock_levels",
    "list_data_sources": "source_inventory",
    "orders.create_anomaly_ticket": "ticket_receipt",
    "support.create_ticket": "ticket_receipt",
}

EVIDENCE_KIND_LABEL = {
    "price_samples": "真实价格样本",
    "profit_calc": "利润测算结果",
    "demand_signal": "需求/热点信号",
    "order_anomalies": "订单异常清单",
    "stock_levels": "库存水位",
    "source_inventory": "数据源清单",
    "ticket_receipt": "工单回执",
    "cost_basis": "商家成本口径",
    "user_params": "用户补充参数",
    "case_precedent": "历史案例先例",
}

# 证据种类缺失 → (缺因, 首选路线, 建议工具)
_KIND_GAP_ROUTE = {
    "price_samples": ("candidate_no_data", "query_expand",
                      ["selection.analyze", "search_hotspots"]),
    "profit_calc": ("cost_missing", "evidence_repair",
                    ["selection.calc_profit"]),
    "cost_basis": ("cost_missing", "evidence_repair", []),
    "demand_signal": ("source_not_connected", "source_switch",
                      ["search_hotspots"]),
    "order_anomalies": ("tool_failure", "tool_switch",
                        ["orders.anomaly_scan"]),
    "stock_levels": ("tool_failure", "tool_switch",
                     ["inventory.low_stock", "inventory.overview"]),
    "source_inventory": ("source_not_connected", "source_switch",
                         ["list_data_sources"]),
    "user_params": ("cost_missing", "evidence_repair", []),
    "ticket_receipt": ("tool_failure", "tool_switch", []),
    "case_precedent": ("candidate_no_data", "query_expand", []),
}

SOURCE_EVIDENCE_KIND = {
    "selection.analyze": "price_samples",
    "selection.calc_profit": "profit_calc",
    "selection.profit_interval": "profit_calc",
    "search_hotspots": "demand_signal",
    "orders.anomaly_scan": "order_anomalies",
    "inventory.low_stock": "stock_levels",
    "inventory.overview": "stock_levels",
    "list_data_sources": "source_inventory",
    "merchant_default_cost": "cost_basis",
    "merchant_cost_config": "cost_basis",
    "user_provided": "user_params",
    "case_precedent": "case_precedent",
}


def evidence_kind_of(source: str) -> str:
    return SOURCE_EVIDENCE_KIND.get(str(source or ""), str(source or ""))


# ---------------------------------------------------------------- 任务理解

_DOMAIN_KEYWORDS = {
    "selection": ("选品", "选一", "选个", "适合卖", "能不能卖", "值得进入",
                  "利润", "毛利", "价格带", "定价", "售价", "进入", "卖吗",
                  "好卖"),
    "listing": ("上架", "文案", "标题", "详情页", "物料", "主图", "卖点"),
    "support": ("客服", "话术", "投诉", "售后", "回复", "工单", "通知客户",
                "客户问", "安抚"),
    "orders": ("订单", "发货", "退款", "异常", "巡检", "超时未发", "退货"),
    "inventory": ("库存", "缺货", "补货", "告急", "补发", "仓储", "断货"),
    "hotspot": ("热点", "热门", "趋势", "爆款", "流行", "什么火", "最近火",
                "用品火", "卖得好", "畅销"),
}

_VAGUE_MARKERS = ("怎么样", "找找原因", "看看这个方向", "生意不太好",
                  "帮我看看", "分析一下", "研究一下", "值不值得")

_SPLIT_RE = re.compile(
    r"[，。；？?;、]+|同时|并且|以及|还要|然后|再帮我|并(?=帮|给|把|拟|写|看|做)")


def domains_of_text(text: str) -> list:
    text = str(text or "")
    return [d for d, kws in _DOMAIN_KEYWORDS.items()
            if any(k in text for k in kws)]


def split_sub_questions(instruction: str) -> list:
    """把用户目标拆为子问题清单：[{text, domains}]。

    先按标点/连接词切分；无域命中的碎片并入前一子问题（或独立
    general 子问题）；全指令命中的域若未被任何子问题覆盖，补一条
    合成子问题，保证覆盖自检的靶子完备。
    """
    text = str(instruction or "").strip()
    if not text:
        return []
    frags = [f.strip() for f in _SPLIT_RE.split(text) if f and f.strip()]
    subs: list = []
    for frag in frags:
        doms = domains_of_text(frag)
        if doms:
            subs.append({"text": frag, "domains": doms})
        elif subs and len(frag) <= 12:
            subs[-1]["text"] += "，" + frag
        else:
            subs.append({"text": frag, "domains": ["general"]})
    if not subs:
        subs = [{"text": text, "domains": domains_of_text(text) or ["general"]}]
    covered = {d for s in subs for d in s["domains"]}
    for d in domains_of_text(text):
        if d not in covered:
            subs.append({"text": text, "domains": [d], "synthetic": True})
    return subs


def assess_complexity(instruction: str, context: Optional[dict] = None) -> dict:
    """任务复杂度评估：等级/子问题/域/期望步数区间/是否模糊。"""
    ctx = context or {}
    subs = split_sub_questions(instruction)
    domains = sorted({d for s in subs for d in s["domains"]
                      if d != "general"})
    if ctx.get("domain") and ctx["domain"] not in ("general",):
        d = {"orders": "orders", "inventory": "inventory",
             "selection": "selection"}.get(ctx["domain"])
        if d and d not in domains:
            domains.append(d)
    vague = (not domains) or any(m in str(instruction or "")
                                 for m in _VAGUE_MARKERS) and len(domains) <= 1
    n_sub = len(subs)
    if len(domains) >= 3 or (len(domains) >= 2 and n_sub >= 3):
        level = "cross_domain"
    elif len(domains) == 2 or n_sub >= 3:
        level = "complex"
    elif len(domains) == 1 and n_sub >= 2 or vague:
        level = "standard"
    else:
        level = "simple"
    expected = {"simple": (2, 5), "standard": (3, 7),
                "complex": (5, 9), "cross_domain": (6, 12)}[level]
    if level in ("complex", "cross_domain") and n_sub >= 4:
        # 枚举型多子任务：每个子问题至少一步 + 综合结论步
        expected = (max(expected[0], n_sub + 1),
                    max(expected[1], n_sub + 3))
    return {"level": level, "sub_questions": subs, "domains": domains,
            "sub_question_count": n_sub, "vague": bool(vague),
            "expected_step_range": list(expected)}


# ---------------------------------------------------------------- 计划评估

_STEP_DOMAIN_SIGNALS = {
    "selection": {"tools": {"selection.analyze", "selection.calc_profit"},
                  "roles": {"Selector"},
                  "keywords": ("选品", "利润", "价格", "研究", "go/no-go")},
    "listing": {"tools": {"listing.deliver_draft"},
                "roles": set(),
                "keywords": ("上架", "物料", "文案", "详情")},
    "support": {"tools": {"support.create_ticket", "station.write_draft"},
                "roles": {"Support"},
                "keywords": ("客服", "话术", "工单", "处置草稿", "support")},
    "orders": {"tools": {"orders.anomaly_scan",
                         "orders.create_anomaly_ticket"},
               "roles": {"Orders"},
               "keywords": ("订单", "巡检")},
    "inventory": {"tools": {"inventory.low_stock", "inventory.overview"},
                  "roles": {"Inventory"},
                  "keywords": ("库存",)},
    "hotspot": {"tools": {"search_hotspots"},
                "roles": {"Scout"},
                "keywords": ("热点", "需求")},
    "general": {"tools": set(), "roles": set(), "keywords": ()},
}


def step_domains(step: PlanStep) -> set:
    out = set()
    tools = set(step.allowed_tools or [])
    blob = f"{step.title} {step.expected_output} {step.step_id}"
    for dom, sig in _STEP_DOMAIN_SIGNALS.items():
        if dom == "general":
            continue
        if tools & sig["tools"] or step.agent_role in sig["roles"] or \
                any(k in blob for k in sig["keywords"]):
            out.add(dom)
    if tools:
        out.add("general")
    return out


def _ancestors(plan: Plan, step_id: str) -> set:
    by_id = {s.step_id: s for s in plan.steps}
    seen, stack = set(), list(by_id[step_id].depends_on) \
        if step_id in by_id else []
    while stack:
        cur = stack.pop()
        if cur in seen or cur not in by_id:
            continue
        seen.add(cur)
        stack.extend(by_id[cur].depends_on)
    return seen


def _descendants(plan: Plan, step_id: str) -> set:
    children = {}
    for s in plan.steps:
        for d in s.depends_on:
            children.setdefault(d, []).append(s.step_id)
    seen, stack = set(), list(children.get(step_id, []))
    while stack:
        cur = stack.pop()
        if cur in seen:
            continue
        seen.add(cur)
        stack.extend(children.get(cur, []))
    return seen


def parallel_groups(plan: Plan) -> list:
    """拓扑分层：同层步骤无依赖关系，可并行执行。

    返回 [[step_id,...], ...] 按层序；单步层也保留（执行顺序即层序）。
    """
    by_id = {s.step_id: s for s in plan.steps}
    depth = {}

    def _depth(sid, seen):
        if sid in depth:
            return depth[sid]
        if sid in seen:
            return 0
        seen = seen | {sid}
        deps = by_id[sid].depends_on if sid in by_id else []
        depth[sid] = 0 if not deps else 1 + max(_depth(d, seen) for d in deps)
        return depth[sid]

    for s in plan.steps:
        _depth(s.step_id, set())
    groups: dict = {}
    for s in plan.steps:
        groups.setdefault(depth[s.step_id], []).append(s.step_id)
    return [groups[k] for k in sorted(groups)]


def evaluate_plan(plan: Plan, instruction: str,
                  context: Optional[dict] = None) -> dict:
    """规划质量评估：粒度/依赖语义/并行机会/子问题覆盖自检。

    返回结构化报告；issues 每条 {kind, severity, detail, step_id?}。
    coverage 逐子问题给出 covering_steps，未覆盖即自检失败项。
    """
    cx = assess_complexity(instruction, context)
    issues = []
    n = len(plan.steps)
    lo, hi = cx["expected_step_range"]
    granularity_fit = lo <= n <= hi
    if n < lo:
        issues.append({"kind": "too_coarse", "severity": "high",
                       "detail": f"步数 {n} 低于复杂度 {cx['level']} "
                                 f"期望区间 [{lo},{hi}]，分解过粗"})
    elif n > hi:
        issues.append({"kind": "too_fine", "severity": "medium",
                       "detail": f"步数 {n} 高于复杂度 {cx['level']} "
                                 f"期望区间 [{lo},{hi}]，分解过细"})
    for s in plan.steps:
        if len(s.allowed_tools or []) > 3:
            issues.append({"kind": "coarse_step", "severity": "medium",
                           "step_id": s.step_id,
                           "detail": f"步骤 {s.step_id} 单步挂 "
                                     f"{len(s.allowed_tools)} 个工具，"
                                     "粒度过粗应拆分"})
        if not (s.allowed_tools or []) and not (s.expected_output or ""):
            issues.append({"kind": "empty_step", "severity": "medium",
                           "step_id": s.step_id,
                           "detail": f"步骤 {s.step_id} 无工具无预期产出"})
    evidence_steps = {s.step_id for s in plan.steps if s.allowed_tools}
    for s in plan.steps:
        anc = _ancestors(plan, s.step_id)
        is_conclusion = s.agent_role == "Critic" or \
            s.step_id in ("conclude", "decision", "review")
        if is_conclusion and evidence_steps and \
                not (anc & evidence_steps) and s.step_id not in evidence_steps:
            issues.append({"kind": "conclusion_without_evidence_dep",
                           "severity": "high", "step_id": s.step_id,
                           "detail": f"结论步骤 {s.step_id} 未依赖任何取证"
                                     "步骤，结论可能先于证据"})
        if s.side_effect == SideEffect.commit:
            gate_steps = {x.step_id for x in plan.steps
                          if x.agent_role == "Critic"
                          or x.side_effect == SideEffect.draft}
            if gate_steps and not (anc & gate_steps):
                issues.append({"kind": "commit_without_review",
                               "severity": "high", "step_id": s.step_id,
                               "detail": f"写步骤 {s.step_id} 未依赖审查/草稿"
                                         "步骤，审批前缺少把关"})
        for req in (s.required_evidence or []):
            producers = {x.step_id for x in plan.steps
                         if req in (x.allowed_tools or [])}
            if req not in (s.allowed_tools or []) and \
                    not (anc & producers):
                issues.append({"kind": "required_evidence_unproducible",
                               "severity": "high", "step_id": s.step_id,
                               "detail": f"步骤 {s.step_id} 必需证据 {req} "
                                         "无生产者（自身工具与上游均无）"})
    depended = {d for s in plan.steps for d in s.depends_on}
    terminals = {s.step_id for s in plan.steps
                 if s.agent_role in ("Critic", "Supervisor")
                 or s.side_effect == SideEffect.commit
                 or s.step_id in ("conclude", "decision", "deliver")}
    for s in plan.steps:
        if s.step_id not in depended and s.step_id not in terminals:
            issues.append({"kind": "orphan_step", "severity": "low",
                           "step_id": s.step_id,
                           "detail": f"步骤 {s.step_id} 产出无人消费"})
    # 子问题覆盖自检：多域子问题须每个域都有覆盖步（可由不同步
    # 分别覆盖），任一域缺失即未覆盖——防「话术+文案」只做文案
    # 却报覆盖的假阳性。
    coverage = []
    for sub in cx["sub_questions"]:
        per_domain = {}
        for dom in sub["domains"]:
            if dom == "general":
                per_domain[dom] = [s.step_id for s in plan.steps
                                   if s.allowed_tools]
            else:
                per_domain[dom] = [s.step_id for s in plan.steps
                                   if dom in step_domains(s)]
        covering = sorted({sid for v in per_domain.values() for sid in v})
        covered = all(per_domain[d] for d in sub["domains"])
        coverage.append({"sub_question": sub["text"],
                         "domains": sub["domains"],
                         "covering_steps": covering,
                         "per_domain": per_domain,
                         "covered": covered})
        if not covered:
            _missing_doms = [d for d in sub["domains"]
                             if not per_domain[d]]
            issues.append({"kind": "sub_question_uncovered",
                           "severity": "high",
                           "detail": f"子问题未覆盖：{sub['text']}"
                                     f"（缺域 {'/'.join(_missing_doms)}）"})
    covered_n = sum(1 for c in coverage if c["covered"])
    groups = parallel_groups(plan)
    parallel_opportunities = [g for g in groups if len(g) > 1]
    return {
        "complexity": cx,
        "step_count": n,
        "granularity_fit": granularity_fit,
        "issues": issues,
        "coverage": coverage,
        "coverage_ratio": (covered_n / len(coverage)) if coverage else 1.0,
        "parallel_groups": groups,
        "parallel_opportunities": parallel_opportunities,
        "passed": not any(i["severity"] == "high" for i in issues),
    }


# ---------------------------------------------------------------- 计划改进

def _alloc(credits=0.5, steps=1, tool_calls=2):
    return {"credits": credits, "steps": steps, "tool_calls": tool_calls}


_STEP_TEMPLATES = {
    "scan_orders": dict(title="订单异常扫描", agent_role="Orders",
                        allowed_tools=["orders.anomaly_scan"],
                        expected_output="异常订单清单（真实资源 ID 与数据时间）",
                        required_evidence=["orders.anomaly_scan"]),
    "scan_inventory": dict(title="库存缺口扫描", agent_role="Inventory",
                           allowed_tools=["inventory.low_stock",
                                          "inventory.overview"],
                           expected_output="低库存 SKU 清单"),
    "hotspot_scan": dict(title="热点/需求扫描", agent_role="Analyst",
                         allowed_tools=["search_hotspots"],
                         expected_output="热点需求证据清单",
                         required_evidence=["search_hotspots"]),
    "research": dict(title="选品证据研究", agent_role="Selector",
                     allowed_tools=["selection.analyze"],
                     expected_output="真实价格/候选证据与充分性判定",
                     required_evidence=["selection.analyze"]),
    "profit": dict(title="利润测算", agent_role="Selector",
                   allowed_tools=["selection.calc_profit"],
                   expected_output="确定性利润测算（calc_profit）"),
    "decision": dict(title="go/no-go 结论", agent_role="Critic",
                     allowed_tools=[],
                     expected_output="go/no-go 结论 artifact"),
    "listing_draft": dict(title="上架物料草稿", agent_role="Selector",
                          allowed_tools=[], side_effect=SideEffect.draft,
                          expected_output="listing_draft（不自动上架）"),
    "support_draft": dict(title="客服话术草稿", agent_role="Support",
                          allowed_tools=[], side_effect=SideEffect.draft,
                          expected_output="support_draft 话术草稿"
                                          "（引用上游证据，不对外发送）"),
    "review": dict(title="风险与约束审查", agent_role="Critic",
                   allowed_tools=[],
                   expected_output="约束校验结论（禁止动作不产生）"),
    "conclude": dict(title="结论汇总", agent_role="Critic",
                     allowed_tools=[],
                     expected_output="带证据引用的结论"),
}

_DOMAIN_TEMPLATE_STEPS = {
    "selection": ["research", "profit"],
    "listing": ["listing_draft"],
    "support": ["support_draft"],
    "orders": ["scan_orders"],
    "inventory": ["scan_inventory"],
    "hotspot": ["hotspot_scan"],
}


def _try_add_dep(steps_by_id: dict, step_id: str, dep_id: str) -> bool:
    """加依赖边并防环（dep 的祖先含 step 则拒绝）。"""
    if step_id == dep_id or step_id not in steps_by_id \
            or dep_id not in steps_by_id:
        return False
    step = steps_by_id[step_id]
    if dep_id in step.depends_on:
        return False
    # 防环：dep 不得（传递）依赖 step
    seen, stack = set(), [dep_id]
    while stack:
        cur = stack.pop()
        if cur == step_id:
            return False
        if cur in seen:
            continue
        seen.add(cur)
        stack.extend(steps_by_id[cur].depends_on
                     if cur in steps_by_id else [])
    step.depends_on = list(step.depends_on) + [dep_id]
    return True


def improve_plan(plan: Plan, instruction: str,
                 context: Optional[dict] = None,
                 authorized_tools: Optional[set] = None) -> Plan:
    """规划自检后改进：补覆盖步/修依赖/跨域组合/标注并行与证据链。

    保守原则：只增步与加边，不删步、不改 commit 审批语义；新增步
    工具须在授权集内（authorized_tools 给定时）；改进后仍须经
    supervisor.validate_plan 授权校验，失败由调用方回退原计划。
    """
    report = evaluate_plan(plan, instruction, context)
    cx = report["complexity"]
    steps = [copy.deepcopy(s) for s in plan.steps]
    by_id = {s.step_id: s for s in steps}
    actions = []

    def _add_step(tid: str, depends: list) -> Optional[str]:
        if tid in by_id:
            return tid
        tpl = _STEP_TEMPLATES[tid]
        tools = list(tpl.get("allowed_tools") or [])
        if authorized_tools is not None and tools and \
                not set(tools) <= set(authorized_tools):
            return None
        step = PlanStep(
            step_id=tid, title=tpl["title"], agent_role=tpl["agent_role"],
            depends_on=[d for d in depends if d in by_id],
            allowed_tools=tools,
            expected_output=tpl["expected_output"],
            required_evidence=list(tpl.get("required_evidence") or []),
            side_effect=tpl.get("side_effect", SideEffect.read),
            budget_allocation=_alloc(
                credits=0.3 if tools else 0.2,
                tool_calls=len(tools) or 0))
        steps.append(step)
        by_id[tid] = step
        actions.append(f"add_step:{tid}")
        return tid

    # 1) 覆盖修复：未覆盖子问题按域补模板步（跨域组合在此发生）
    evidence_ids = [s.step_id for s in steps if s.allowed_tools]
    for cov in report["coverage"]:
        if cov["covered"]:
            continue
        for dom in cov["domains"]:
            if dom == "general":
                if not evidence_ids:
                    _add_step("hotspot_scan", [])
                continue
            for tid in _DOMAIN_TEMPLATE_STEPS.get(dom, []):
                deps = []
                if tid == "profit" and "research" in by_id:
                    deps = ["research"]
                elif tid in ("listing_draft", "support_draft"):
                    deps = [d for d in ("decision", "profit", "research",
                                        "review", "scan_orders",
                                        "scan_inventory") if d in by_id]
                _add_step(tid, deps)
    # selection 域补齐 decision（结论步）若缺失且已有 research
    if "research" in by_id and "decision" not in by_id and \
            "selection" in cx["domains"]:
        _add_step("decision",
                  [d for d in ("profit", "research") if d in by_id])
    # listing/support 草稿步依赖结论/研究（证据链拼接：后步引用前步证据）
    for tid in ("listing_draft", "support_draft"):
        if tid in by_id:
            for dep in ("decision", "profit", "research", "review",
                        "scan_orders", "scan_inventory", "hotspot_scan"):
                if dep in by_id and _try_add_dep(by_id, tid, dep):
                    actions.append(f"dep:{tid}->{dep}")
                    break
    # 2) 粒度修复：复杂任务下通用 2 步计划展开为分域取证（并行）
    if not report["granularity_fit"] and len(steps) < \
            cx["expected_step_range"][0]:
        for dom in cx["domains"]:
            for tid in _DOMAIN_TEMPLATE_STEPS.get(dom, []):
                deps = ["research"] if tid == "profit" and \
                    "research" in by_id else []
                _add_step(tid, deps)
        # 选品类复杂任务补需求/热点独立证据步（与价格源互为独立来源）
        if "selection" in cx["domains"]:
            _add_step("hotspot_scan", [])
        # 枚举型多子任务：域模板补齐后仍低于期望下限时，补综合审查
        # 步（对应「复盘总结/综合结论」子问题），依赖全部取证步
        if len(steps) < cx["expected_step_range"][0]:
            _ev = [s.step_id for s in steps if s.allowed_tools]
            _add_step("review", _ev[:4])
        # 模糊任务（无域命中）：诊断型（找原因/生意下滑）展开多域
        # 诊断分支并行取证；探索型（找机会/看看方向）只补热点需求
        # 证据——订单/库存扫描与探索目标无关，空扫描不得冒充结论
        # 依据。两种情形均留澄清问题卡（不阻塞，超时按假设继续）。
        if cx["vague"] and not cx["domains"]:
            _diag = any(m in str(instruction or "") for m in (
                "原因", "生意", "下滑", "不好", "异常", "问题", "下降",
                "怎么了", "亏损", "没单", "没订单"))
            _tids = ("scan_orders", "scan_inventory", "hotspot_scan") \
                if _diag else ("hotspot_scan",)
            for tid in _tids:
                _add_step(tid, [])
    # 3) 依赖语义修复
    evidence_steps = {s.step_id for s in steps if s.allowed_tools}
    for s in list(steps):
        anc = _ancestors(Plan(goal=plan.goal, steps=steps), s.step_id) \
            if steps else set()
        is_conclusion = s.agent_role == "Critic" or \
            s.step_id in ("conclude", "decision", "review")
        if is_conclusion:
            for ev in sorted(evidence_steps):
                if ev != s.step_id and ev not in anc:
                    if _try_add_dep(by_id, s.step_id, ev):
                        actions.append(f"dep:{s.step_id}->{ev}")
        if s.side_effect == SideEffect.commit:
            gate = [x.step_id for x in steps
                    if x.agent_role == "Critic"
                    or x.side_effect == SideEffect.draft]
            anc = _ancestors(Plan(goal=plan.goal, steps=steps), s.step_id)
            if gate and not (anc & set(gate)):
                if _try_add_dep(by_id, s.step_id, gate[-1]):
                    actions.append(f"dep:{s.step_id}->{gate[-1]}")
        for req in (s.required_evidence or []):
            producers = [x.step_id for x in steps
                         if req in (x.allowed_tools or [])
                         and x.step_id != s.step_id]
            if req not in (s.allowed_tools or []) and producers:
                anc = _ancestors(Plan(goal=plan.goal, steps=steps),
                                 s.step_id)
                if not (anc & set(producers)):
                    if _try_add_dep(by_id, s.step_id, producers[0]):
                        actions.append(f"dep:{s.step_id}->{producers[0]}")
    # 4) 组装并复检
    scope = dict(plan.scope or {})
    try:
        new_plan = Plan(goal=plan.goal,
                        success_criteria=list(plan.success_criteria or []),
                        scope=scope, constraints=dict(plan.constraints or {}),
                        unknowns=list(plan.unknowns or []),
                        clarifications=list(plan.clarifications or []),
                        plan_version=plan.plan_version, steps=steps)
    except Exception:
        return plan
    final = evaluate_plan(new_plan, instruction, context)
    scope["thinking"] = {
        "complexity": cx,
        "pre_issues": report["issues"],
        "improvement_actions": actions,
        "coverage_ratio": final["coverage_ratio"],
        "granularity_fit": final["granularity_fit"],
        "parallel_groups": final["parallel_groups"],
        "parallel_opportunities": final["parallel_opportunities"],
        "issues": final["issues"],
        "passed": final["passed"],
    }
    scope["parallel_groups"] = final["parallel_groups"]
    scope["evidence_chain_plan"] = plan_evidence_chain(new_plan)
    # 跨域组合后 loop 标记：含双闭环外步骤时保留原 loop 供闭环执行，
    # 额外步骤由 supervisor 通用补执行（extra_steps 明示）
    canonical = {"A": {"scan_orders", "scan_inventory", "review", "drafts",
                       "commit_tickets"},
                 "B": {"research", "profit", "decision", "listing_draft",
                       "deliver"}}
    loop_kind = scope.get("loop")
    if loop_kind in canonical:
        extra = [s.step_id for s in new_plan.steps
                 if s.step_id not in canonical[loop_kind]]
        if extra:
            scope["extra_steps"] = extra
    # 成功标准补齐子问题（自检靶子可见化）
    criteria = list(new_plan.success_criteria or [])
    for cov in final["coverage"]:
        tag = f"子问题覆盖：{cov['sub_question']}"
        if cov["covered"] and tag not in criteria:
            criteria.append(tag)
    new_plan.success_criteria = criteria
    # 模糊任务留澄清问题卡（可改入口，不阻塞：超时按多域诊断假设继续）
    if cx["vague"] and not new_plan.clarifications:
        new_plan.clarifications = [
            "目标较模糊：请确认想重点看的方向（选品/订单/库存/热点），"
            "未回复将按多域诊断继续（assumed）"]
        actions.append("add_clarification:vague_goal")
        scope["thinking"]["improvement_actions"] = actions
    new_plan.scope = scope
    return new_plan


def plan_evidence_chain(plan: Plan) -> dict:
    """计划期证据链：每步声明消费哪些上游步的哪类证据、产出哪类。

    多跳推理的显式拼接：后步计划引用前步（depends_on）的证据种类，
    执行期由 supervisor 以真实 evidence_id 填充 consumes_evidence_ids。
    """
    by_id = {s.step_id: s for s in plan.steps}
    chain = {}
    for s in plan.steps:
        produces = sorted({TOOL_EVIDENCE_KIND[t] for t in
                           (s.allowed_tools or [])
                           if t in TOOL_EVIDENCE_KIND})
        consumes_from = list(s.depends_on)
        consumes_kinds = sorted({
            TOOL_EVIDENCE_KIND[t] for d in consumes_from
            for t in (by_id[d].allowed_tools or [])
            if t in TOOL_EVIDENCE_KIND})
        chain[s.step_id] = {"consumes_from_steps": consumes_from,
                            "consumes_kinds": consumes_kinds,
                            "produces_kinds": produces}
    return chain


# ---------------------------------------------------------------- 断言与冲突

def _find_metric(payload: Any, metric: str) -> Any:
    """在证据 payload 中递归查找指标值（dict/list 深度优先）。"""
    if isinstance(payload, dict):
        if metric in payload and isinstance(payload[metric],
                                            (int, float, bool, str)):
            return payload[metric]
        for v in payload.values():
            got = _find_metric(v, metric)
            if got is not None:
                return got
    elif isinstance(payload, list):
        for v in payload:
            got = _find_metric(v, metric)
            if got is not None:
                return got
    return None


class ClaimRegistry:
    """断言登记表：前步结论的可核查登记（Reflexion 反思记忆形态）。

    断言 {claim_id, step_id, metric, value, evidence_ids, status}；
    新证据与断言冲突时产出修正事件并修订断言（保留 history），
    下游结论以修订后断言为准，旧值不得静默沿用。
    """

    def __init__(self, claims: Optional[list] = None):
        self.claims = list(claims or [])

    def register(self, step_id: str, metric: str, value: Any,
                 evidence_ids: Optional[list] = None) -> dict:
        cid = f"claim:{step_id}:{metric}"
        existing = next((c for c in self.claims
                         if c["claim_id"] == cid), None)
        if existing:
            if existing["value"] != value:
                existing.setdefault("history", []).append(
                    {"value": existing["value"],
                     "evidence_ids": existing.get("evidence_ids") or [],
                     "note": "同指标新断言覆盖"})
            existing["value"] = value
            existing["evidence_ids"] = list(evidence_ids or [])
            existing["status"] = "active"
            return existing
        claim = {"claim_id": cid, "step_id": step_id, "metric": metric,
                 "value": value, "evidence_ids": list(evidence_ids or []),
                 "status": "active", "history": []}
        self.claims.append(claim)
        return claim

    def to_list(self) -> list:
        return copy.deepcopy(self.claims)

    @classmethod
    def from_list(cls, rows) -> "ClaimRegistry":
        return cls([dict(r) for r in (rows or []) if isinstance(r, dict)])


def _conflict_severity(metric: str, old: Any, new: Any) -> Optional[str]:
    if isinstance(old, bool) or isinstance(new, bool):
        return "high" if old != new else None
    if isinstance(old, (int, float)) and isinstance(new, (int, float)):
        if metric == "margin_rate" and (old >= 0.15) != (new >= 0.15):
            return "high"  # go/no-go 门槛跨越
        if (old > 0) != (new > 0) and old != 0 and new != 0:
            return "high"  # 符号翻转（盈亏方向）
        base = max(abs(old), 1e-9)
        if abs(new - old) / base > 0.3:
            return "medium"
        return None
    if isinstance(old, str) and isinstance(new, str):
        return "high" if old != new else None
    return None


def detect_conflicts(claims: list, evidence: list,
                     plan: Optional[Plan] = None) -> list:
    """新证据与既有断言的冲突检测 → 修正事件清单。

    每条修正 {claim_id, step_id, metric, old_value, new_value,
    evidence_id, severity, action, affected_step_ids}；affected 为
    断言所在步 + 其全部下游步（计划给定时）。
    """
    corrections = []
    for claim in claims or []:
        if claim.get("status") == "superseded":
            continue
        metric = claim.get("metric")
        for ev in evidence or []:
            if ev.get("is_demo"):
                continue
            if ev.get("id") in (claim.get("evidence_ids") or []):
                continue  # 断言自身依据不构成冲突
            new_val = _find_metric(ev.get("payload") or {}, metric)
            if new_val is None:
                continue
            sev = _conflict_severity(metric, claim.get("value"), new_val)
            if not sev:
                continue
            affected = [claim.get("step_id")]
            if plan is not None and claim.get("step_id"):
                affected += sorted(_descendants(plan, claim["step_id"]))
            corrections.append({
                "claim_id": claim.get("claim_id"),
                "step_id": claim.get("step_id"), "metric": metric,
                "old_value": claim.get("value"), "new_value": new_val,
                "evidence_id": ev.get("id"),
                "evidence_source": ev.get("source"),
                "severity": sev, "action": "revise_claim",
                "affected_step_ids": affected,
                "detail": f"新证据（{ev.get('source')}）与前步断言冲突："
                          f"{metric} 由 {claim.get('value')} 变为 "
                          f"{new_val}，断言已修正，下游结论须以新值为准",
            })
            break  # 每条断言取首个冲突证据
    return corrections


def apply_corrections(registry: ClaimRegistry, corrections: list) -> list:
    """把修正落到断言登记表（旧值进 history，状态 revised）。"""
    applied = []
    by_id = {c["claim_id"]: c for c in registry.claims}
    for corr in corrections or []:
        claim = by_id.get(corr.get("claim_id"))
        if not claim:
            continue
        claim.setdefault("history", []).append(
            {"value": claim["value"],
             "evidence_ids": claim.get("evidence_ids") or [],
             "corrected_by": corr.get("evidence_id"),
             "note": corr.get("detail", "")})
        claim["value"] = corr["new_value"]
        claim["evidence_ids"] = [corr["evidence_id"]] \
            if corr.get("evidence_id") else claim.get("evidence_ids") or []
        claim["status"] = "revised"
        applied.append(corr["claim_id"])
    return applied


# ---------------------------------------------------------------- 假设管理

_ASSUMPTION_AFFECTED = {
    "time_range": ("scan_orders", "scan_inventory"),
    "market": ("research", "profit", "decision"),
    "cost_cny": ("profit", "decision", "listing_draft", "deliver"),
    "price_cny": ("profit", "decision", "listing_draft", "deliver"),
    "shop_scope": ("scan_orders", "scan_inventory", "review"),
    "keyword": ("research", "profit", "decision"),
}


class AssumptionRegistry:
    """assumed 自动填充假设登记表：登记→验证/推翻→重规划受影响步。

    条目 {assumption_id, key, label, value, source, status,
    affected_step_ids, verify:{metric, tolerance, evidence_kinds,
    field}, history}；status: pending/verified/refuted/superseded。
    推翻时 verify_all 返回 transition（含 corrected_value 与受影响
    步全集），调用方据此发事件并重规划。
    """

    def __init__(self, entries: Optional[list] = None):
        self.entries = list(entries or [])

    def register(self, key: str, label: str, value: Any = None,
                 source: str = "default", affected_step_ids=None,
                 verify: Optional[dict] = None) -> dict:
        aid = f"assumption:{key}"
        existing = next((e for e in self.entries
                         if e["assumption_id"] == aid), None)
        if existing and existing["status"] in ("refuted", "superseded"):
            return existing  # 已推翻假设不复活（防重规划循环）
        if existing:
            existing.update({"label": label, "value": value,
                             "source": source})
            if affected_step_ids:
                existing["affected_step_ids"] = list(affected_step_ids)
            if verify:
                existing["verify"] = verify
            return existing
        entry = {"assumption_id": aid, "key": key, "label": label,
                 "value": value, "source": source, "status": "pending",
                 # 显式传 [] 表示受影响步不在本计划内，不得回落默认映射
                 "affected_step_ids": list(
                     affected_step_ids if affected_step_ids is not None
                     else _ASSUMPTION_AFFECTED.get(key, ())),
                 "verify": verify or self._default_verify(key),
                 "history": []}
        self.entries.append(entry)
        return entry

    @staticmethod
    def _default_verify(key: str) -> dict:
        if key in ("cost_cny", "price_cny"):
            return {"metric": key, "tolerance": 0.2,
                    "evidence_kinds": ["cost_basis", "price_samples",
                                       "user_params"]}
        if key == "market":
            return {"field": "market", "evidence_kinds": ["price_samples"]}
        if key == "time_range":
            return {"evidence_kinds": ["order_anomalies", "stock_levels"]}
        if key == "shop_scope":
            return {"evidence_kinds": ["order_anomalies", "stock_levels"]}
        return {"evidence_kinds": []}

    def verify_all(self, evidence: list,
                   plan: Optional[Plan] = None) -> list:
        """用当前证据账本验证全部 pending 假设，返回状态跃迁清单。"""
        transitions = []
        for entry in self.entries:
            if entry["status"] != "pending":
                continue
            spec = entry.get("verify") or {}
            verdict, ev_hit, corrected = None, None, None
            for ev in evidence or []:
                if ev.get("is_demo"):
                    continue
                kind = evidence_kind_of(ev.get("source"))
                payload = ev.get("payload") or {}
                metric = spec.get("metric")
                if metric:
                    found = _find_metric(payload, metric)
                    if found is not None and isinstance(
                            found, (int, float)) and isinstance(
                            entry.get("value"), (int, float)):
                        tol = float(spec.get("tolerance") or 0.2)
                        base = max(abs(float(entry["value"])), 1e-9)
                        if abs(float(found) - float(entry["value"])) \
                                / base <= tol:
                            verdict, ev_hit = "verified", ev
                        else:
                            verdict, ev_hit = "refuted", ev
                            corrected = found
                        break
                    if found is not None and entry.get("value") is None:
                        verdict, ev_hit, corrected = "verified", ev, found
                        break
                    continue
                field = spec.get("field")
                if field and isinstance(payload, dict) \
                        and field in payload:
                    if str(payload[field]) == str(entry.get("value")):
                        verdict, ev_hit = "verified", ev
                    else:
                        verdict, ev_hit = "refuted", ev
                        corrected = payload[field]
                    break
                if kind in (spec.get("evidence_kinds") or []):
                    verdict, ev_hit = "verified", ev
                    break
            if not verdict:
                continue
            entry["status"] = verdict
            entry["history"].append(
                {"status": verdict,
                 "evidence_id": (ev_hit or {}).get("id"),
                 "corrected_value": corrected})
            affected = list(entry.get("affected_step_ids") or [])
            if plan is not None:
                extra = set()
                for sid in affected:
                    extra |= _descendants(plan, sid)
                affected = affected + sorted(extra - set(affected))
            transitions.append({
                "assumption_id": entry["assumption_id"],
                "key": entry["key"], "label": entry["label"],
                "from_status": "pending", "to_status": verdict,
                "assumed_value": entry.get("value"),
                "corrected_value": corrected,
                "evidence_id": (ev_hit or {}).get("id"),
                "affected_step_ids": affected,
                "requires_replan": verdict == "refuted" and bool(affected),
            })
        return transitions

    def pending(self) -> list:
        return [e for e in self.entries if e["status"] == "pending"]

    def pending_material(self) -> list:
        """对结论置信度有实质影响的待验证假设。

        范围默认（时间范围/市场等）若其受影响步不在本计划内，
        对本单主张无实质影响：照常在界面明示为已采用默认，
        但不封顶主张等级（否则 verified 终态永不可达）。
        数值型假设（成本/价格，有 metric 验证规格）恒为实质假设。
        """
        out = []
        for e in self.pending():
            spec = e.get("verify") or {}
            if e.get("affected_step_ids") or spec.get("metric"):
                out.append(e)
        return out

    def to_list(self) -> list:
        return copy.deepcopy(self.entries)

    @classmethod
    def from_list(cls, rows) -> "AssumptionRegistry":
        return cls([dict(r) for r in (rows or []) if isinstance(r, dict)])


def build_assumption_registry(plan: Plan) -> AssumptionRegistry:
    """计划期假设登记：scope.assumptions + scope.assumed 统一入表。"""
    reg = AssumptionRegistry()
    scope = plan.scope or {}
    step_ids = {s.step_id for s in plan.steps}
    for a in scope.get("assumptions") or []:
        if isinstance(a, dict) and a.get("key"):
            affected = [s for s in _ASSUMPTION_AFFECTED.get(a["key"], ())
                        if s in step_ids]
            reg.register(a["key"], a.get("label") or a["key"],
                         value=a.get("value"), source="default",
                         affected_step_ids=affected)
    for a in scope.get("assumed") or []:
        if isinstance(a, dict):
            key = a.get("key") or a.get("field") or "clarification"
            reg.register(str(key), str(a.get("label")
                                       or a.get("default_assumption")
                                       or key),
                         value=a.get("value"),
                         source="clarification_auto_fill")
    sel = scope.get("selection") or {}
    if sel.get("cost_cny") is not None and \
            str(sel.get("cost_source") or "").endswith("default"):
        reg.register("cost_cny", "默认成本·待确认", value=sel["cost_cny"],
                     source="memory_fill")
    return reg


# ---------------------------------------------------------------- 结构化反思

def _missing_entry(kind: str, required_by: str, cause: str = "") -> dict:
    gap, route, tools = _KIND_GAP_ROUTE.get(
        kind, ("unknown", "strategy_switch", [required_by]))
    label = EVIDENCE_KIND_LABEL.get(kind, kind)
    return {
        "kind": kind, "label": label,
        "required_by": required_by, "gap_kind": gap,
        "route_type": route,
        "route_label": ROUTE_TYPES[route]["label"],
        "repair_action": ROUTE_TYPES[route]["repair_actions"][0],
        "suggested_tools": tools,
        "cause": cause or f"必需证据 {required_by} 未入账",
        "detail": f"缺{label}（{cause or f'必需证据 {required_by} 未入账'}），"
                  f"建议走{ROUTE_TYPES[route]['label']}路线补查",
    }


def _missing_for_required(required: list, evidence: list) -> list:
    present_kinds = {evidence_kind_of(e.get("source"))
                     for e in evidence or [] if not e.get("is_demo")}
    present_sources = {str(e.get("source")) for e in evidence or []}
    missing = []
    for req in required or []:
        kind = TOOL_EVIDENCE_KIND.get(req, req)
        if req in present_sources or kind in present_kinds:
            continue
        missing.append(_missing_entry(kind, req))
    return missing


def _missing_detail(step: Optional[PlanStep], evidence: list) -> list:
    """缺什么：具体证据种类 + 补的路线（线1路线名）+ 建议工具。"""
    return _missing_for_required(
        list(getattr(step, "required_evidence", None) or []), evidence)


# ---------------------------------------------------------------- 统一充分性
# 步末反思与终局判定共用同一充分性口径（thinking-chain「反思与终局
# 统一口径」）：证据种类 + 独立来源数 + 闭环专属项（选品带价样本/
# 成本口径）。反思 missing_detail 必须包含终局会查的全部缺项，
# 补查修复成功后不得被异口径复检推翻。

def _selection_payload_facts(evidence: list) -> dict:
    """从证据账本提取选品充分性事实（与终局同口径的证据侧判定）。"""
    priced = False
    real_data = False
    cost_ok = False
    for e in evidence or []:
        if e.get("is_demo"):
            continue
        payload = e.get("payload") or {}
        if not isinstance(payload, dict):
            payload = {}
        kind = evidence_kind_of(e.get("source"))
        if kind == "price_samples":
            if payload.get("data_status") in ("real", "real_partial"):
                real_data = True
            if (payload.get("priced_count") or payload.get("price_median")
                    or payload.get("price_band")):
                priced = True
            if payload.get("cost_basis") not in (None, "demo_estimate",
                                                 "missing"):
                cost_ok = True
        if kind in ("cost_basis", "user_params"):
            cost_ok = True
    return {"priced": priced, "real_data": real_data, "cost_ok": cost_ok}


def assess_sufficiency(evidence: list, independent_sources: list, *,
                       required_evidence: Optional[list] = None,
                       loop_kind: Optional[str] = None,
                       user_cost=None, user_price=None) -> dict:
    """统一充分性判定：反思与终局共用。

    返回 {sufficient, missing_detail, missing_kinds}。missing_detail
    每项含 kind/label/gap_kind/cause/route_type/route_label/detail，
    供反思三段文案（缺 X，因为 Y，所以查 Z）与终局缺口清单同源生成。
    """
    evidence = list(evidence or [])
    sources = list(independent_sources or [])
    missing = _missing_for_required(list(required_evidence or []),
                                    evidence)
    kinds = {m["kind"] for m in missing}
    if loop_kind == "B":
        facts = _selection_payload_facts(evidence)
        user_priced = user_cost is not None and user_price is not None
        if not facts["priced"] and not user_priced \
                and "price_samples" not in kinds:
            missing.append(_missing_entry(
                "price_samples", "selection.analyze",
                cause="已入账证据无带价样本（priced_count/价格带为空）"
                      if facts["real_data"] else
                      "数据源未返回真实带价样本"))
            kinds.add("price_samples")
        if not facts["cost_ok"] and user_cost is None \
                and "cost_basis" not in kinds:
            missing.append(_missing_entry(
                "cost_basis", "merchant_cost",
                cause="商家成本未填写且无可复用成本口径"))
            kinds.add("cost_basis")
    if len(sources) < 2 and "independent_sources" not in kinds:
        entry = _missing_entry(
            "independent_sources", "evidence_gate",
            cause=f"独立来源仅 {len(sources)} 个，低于硬门槛 2 个")
        entry.update({
            "label": "独立证据来源", "gap_kind": "source_not_connected",
            "route_type": "source_switch",
            "route_label": ROUTE_TYPES["source_switch"]["label"],
            "repair_action": ROUTE_TYPES["source_switch"]
            ["repair_actions"][0],
            "suggested_tools": [],
            "detail": f"缺独立证据来源（当前 {len(sources)} 个，硬门槛 "
                      f"2 个），建议走"
                      f"{ROUTE_TYPES['source_switch']['label']}路线补查",
        })
        missing.append(entry)
    return {"sufficient": not missing and len(sources) >= 2,
            "missing_detail": missing,
            "missing_kinds": [m["kind"] for m in missing]}


def selection_sufficiency_from_result(result: dict, user_cost,
                                      user_price=None) -> tuple:
    """选品结果侧充分性（闭环 B 执行线与终局同口径的唯一实现）。

    返回 (sufficient, missing_items[{item,hint}])。带价判定认真实
    产物键 priced_count/price_cny（priced_samples 仅测试夹具）。
    """
    result = result or {}
    missing = []
    data_status = result.get("data_status") or ""
    candidates = result.get("candidates") or []
    priced = [c for c in candidates
              if (c.get("provenance") or {}).get("priced_samples")
              or (c.get("provenance") or {}).get("priced_count")
              or c.get("priced_count") or c.get("price_cny")]
    user_priced_basis = user_cost is not None and user_price is not None
    if data_status not in ("real", "real_partial") or not candidates:
        if not user_priced_basis:
            missing.append({"item": "真实价格样本",
                            "hint": "连接真实数据源（配置联盟/数据 Key）、上传价格样本文件，或补充售价+成本后继续"})
    elif not priced and not user_priced_basis:
        missing.append({"item": "带价样本",
                        "hint": "价格源未返回带价样本；配置数据源 Key 或补充售价+成本后继续"})
    cost_ok = user_cost is not None
    if candidates and not cost_ok:
        bases = {(c.get("provenance") or {}).get("cost_basis")
                 for c in candidates}
        if bases <= {"demo_estimate", None}:
            missing.append({"item": "商家成本",
                            "hint": "补充单件成本（采购价/工厂价）后继续利润测算"})
    return (not missing), missing


def reflection_note(report: dict, *, evidence_count: int,
                    source_count: int) -> str:
    """反思三段文案契约：sufficient=False 时必含「缺 X，因为 Y，
    所以查 Z」；sufficient 时明示充分依据。"""
    missing = report.get("missing_detail") or []
    conf = report.get("confidence")
    conf_txt = f"，置信度 {conf}" if conf is not None else ""
    base = f"步末证据 {evidence_count} 条，独立来源 {source_count} 个"
    if report.get("sufficient") and not missing:
        return f"证据充分：{base}{conf_txt}，可进入下一步"
    if not missing:
        return f"{base}{conf_txt}"
    labels = "、".join(m["label"] for m in missing)
    causes = "；".join(m.get("cause") or m.get("detail", "")
                       for m in missing)
    routes = "、".join(dict.fromkeys(
        m.get("route_label") or m.get("route_type", "") for m in missing))
    note = f"缺{labels}，因为{causes}，所以查{routes}路线补查"
    corrections = report.get("corrections") or []
    if corrections:
        note += f"；修正断言冲突 {len(corrections)} 条"
    return f"{note}（{base}{conf_txt}）"


def _confidence(evidence: list, missing: list, independent_sources: list,
                pending_assumptions: int, unresolved_conflicts: int):
    """置信度 0-1 + 依据清单（确定性加权，非模型自报）。"""
    basis = []
    score = 0.30
    basis.append("基线 0.30")
    n_src = len(independent_sources or [])
    src_part = min(n_src, 3) / 3 * 0.25
    score += src_part
    basis.append(f"独立来源 {n_src} 个 +{src_part:.2f}")
    req_total = len(missing) + sum(
        1 for e in evidence or [] if not e.get("is_demo"))
    cov = 1.0 if not missing else max(
        0.0, 1.0 - len(missing) / max(req_total, 1))
    score += 0.25 * cov
    basis.append(f"必需证据覆盖 {cov:.0%} +{0.25 * cov:.2f}")
    fresh = any(e.get("fetched_at") for e in evidence or [])
    if fresh:
        score += 0.10
        basis.append("证据带数据时间 +0.10")
    demo_n = sum(1 for e in evidence or [] if e.get("is_demo"))
    if demo_n:
        score -= 0.10
        basis.append(f"含演示证据 {demo_n} 条 -0.10")
    if pending_assumptions:
        pen = min(0.30, 0.10 * pending_assumptions)
        score -= pen
        basis.append(f"待验证假设 {pending_assumptions} 条 -{pen:.2f}")
    if unresolved_conflicts:
        pen = min(0.40, 0.20 * unresolved_conflicts)
        score -= pen
        basis.append(f"未修正冲突 {unresolved_conflicts} 条 -{pen:.2f}")
    return round(max(0.0, min(1.0, score)), 3), basis


# ---------------------------------------------------------------- 主张分级
# 置信度三级确定性分级（evidence-gate）：高=必需证据齐备∧独立来源
# ≥2∧无待验证假设∧无未修正冲突∧关键数字有 API 直连源或交叉核验；
# 中=必需证据齐备但含待验证假设/关键数字仅网页抽取·待核验/单源
# 样本<3；低=必需证据有缺项，数字只给区间并逐项标注假设来源。

_LEVEL_VALUE = {"high": 3, "medium": 2, "low": 1}


def grade_claim(*, required_complete: bool = True,
                independent_source_count: int = 0,
                pending_assumptions: int = 0,
                unresolved_conflicts: int = 0,
                cost_pending: bool = False,
                extraction_only: bool = False,
                cited_sample_count: int = 0) -> dict:
    """单条主张置信度等级 + 判定依据清单（确定性规则，非模型自报）。"""
    basis: list = []
    if not required_complete:
        basis.append("必需证据有缺项，数字只给区间并标注假设来源")
        return {"level": "low", "level_basis": basis}
    basis.append("必需证据齐备")
    capped = False
    if independent_source_count >= 2:
        basis.append(f"独立来源 {independent_source_count} 个（≥2）")
    else:
        basis.append(f"独立来源仅 {independent_source_count} 个（<2）")
        capped = True
    if pending_assumptions:
        basis.append(f"含待验证假设 {pending_assumptions} 条")
        capped = True
    if unresolved_conflicts:
        basis.append(f"含未修正冲突 {unresolved_conflicts} 条")
        capped = True
    if cost_pending:
        basis.append("使用默认成本·待确认参数，封顶中")
        capped = True
    if extraction_only:
        basis.append("关键数字仅有网页抽取·待核验样本，封顶中")
        capped = True
    if 0 < cited_sample_count < 3:
        basis.append(f"引用样本 {cited_sample_count} 个（单源样本<3）")
        capped = True
    if not capped:
        basis.append("无待验证假设、无未修正冲突，关键数字有直连源"
                     "或交叉核验样本")
    return {"level": "medium" if capped else "high",
            "level_basis": basis}


def overall_confidence(graded_claims: list, *,
                       independent_source_count: int = 0,
                       citation_coverage: float = 1.0,
                       pending_assumptions: int = 0,
                       missing_count: int = 0) -> dict:
    """整单置信度：主张加权（关键主张 weight 更高）+ 依据清单。"""
    claims = list(graded_claims or [])
    basis = [f"独立来源 {independent_source_count} 个",
             f"引用覆盖率 {citation_coverage:.0%}",
             (f"必需证据缺项 {missing_count} 项" if missing_count
              else "必需证据齐备"),
             f"待验证假设 {pending_assumptions} 条"]
    if not claims:
        basis.append("无带引用断言，不产方向判断")
        return {"level": "low", "basis": basis}
    total_w = sum(float(c.get("weight") or 1) for c in claims)
    score = sum(float(c.get("weight") or 1)
                * _LEVEL_VALUE.get(c.get("level"), 1)
                for c in claims) / max(total_w, 1e-9)
    dist = {lv: sum(1 for c in claims if c.get("level") == lv)
            for lv in ("high", "medium", "low")}
    basis.append(f"主张等级分布 高{dist['high']}/中{dist['medium']}"
                 f"/低{dist['low']}（加权分 {score:.2f}）")
    if score >= 2.5 and dist["low"] == 0:
        level = "high"
    elif score >= 1.5:
        level = "medium"
    else:
        level = "low"
    return {"level": level, "basis": basis}


def reflect_step(step: Optional[PlanStep], evidence: list, *,
                 claims: Optional[list] = None,
                 assumptions: Optional[AssumptionRegistry] = None,
                 independent_sources: Optional[list] = None,
                 plan: Optional[Plan] = None,
                 completed_steps: Optional[list] = None) -> dict:
    """步末结构化反思：缺什么/哪条路线补/置信度/冲突纠错/假设验证。

    返回报告（supervisor 以此组装 reflection.round 事件并驱动
    correction / assumption 事件与重规划决策）。sufficient 口径与
    旧反思一致（必需证据齐 + 独立来源 ≥2），硬门不变。
    """
    evidence = list(evidence or [])
    sources = list(independent_sources or [])
    # 统一充分性口径：与终局判定共用 assess_sufficiency（证据种类+
    # 独立来源+闭环专属项），missing_detail 含终局会查的全部缺项。
    _scope = (plan.scope or {}) if plan is not None else {}
    _sel = _scope.get("selection") or {}
    _assess = assess_sufficiency(
        evidence, sources,
        required_evidence=list(
            getattr(step, "required_evidence", None) or []),
        loop_kind=_scope.get("loop"),
        user_cost=_sel.get("cost_cny"), user_price=_sel.get("price_cny"))
    missing = _assess["missing_detail"]
    sufficient = _assess["sufficient"]
    corrections = detect_conflicts(claims or [], evidence, plan)
    transitions = assumptions.verify_all(evidence, plan) \
        if assumptions is not None else []
    refuted = [t for t in transitions if t["to_status"] == "refuted"]
    pending_n = len(assumptions.pending()) if assumptions else 0
    confidence, basis = _confidence(
        evidence, missing, sources, pending_n, 0)
    # 冲突在本轮即修正（apply 由调用方落表），置信度按修正后口径：
    # 修正完成不扣分，但依据中明示修正条数
    if corrections:
        basis.append(f"本轮修正冲突 {len(corrections)} 条（断言已修订）")
    completed = set(completed_steps or [])
    replan_steps = []
    for t in refuted:
        for sid in t["affected_step_ids"]:
            if sid not in completed or \
                    (plan is not None and
                     (_descendants(plan, sid) - completed)):
                if sid not in replan_steps:
                    replan_steps.append(sid)
    if replan_steps:
        decision = "replan"
    elif corrections:
        decision = "corrected_continue"
    elif missing:
        decision = "requery"
    elif sufficient:
        decision = "continue"
    else:
        decision = "requery"
    routes = []
    for m in missing:
        if m["route_type"] not in routes:
            routes.append(m["route_type"])
    return {
        "sufficient": sufficient,
        "missing_detail": missing,
        "missing_kinds": [m["kind"] for m in missing],
        "routes": routes,
        "confidence": confidence,
        "confidence_basis": basis,
        "corrections": corrections,
        "assumption_transitions": transitions,
        "replan_steps": replan_steps,
        "decision": decision,
        "independent_source_count": len(sources),
        "independent_sources": sources,
        "evidence_count": len(evidence),
    }


def legacy_reflect(step: Optional[PlanStep], evidence: list,
                   independent_sources: Optional[list] = None) -> dict:
    """基线反思（优化前口径复刻）：仅判必需证据齐否，无冲突/假设处理。

    供 thinking-metrics 基线对比：与旧 end_step 反思同口径
    （missing_req + 独立来源 ≥2 → sufficient）。
    """
    ev_sources = {str(e.get("source")) for e in evidence or []}
    missing_req = [t for t in (getattr(step, "required_evidence", None)
                               or []) if t not in ev_sources]
    sources = list(independent_sources or [])
    return {"sufficient": not missing_req and len(sources) >= 2,
            "missing_kinds": missing_req, "corrections": [],
            "assumption_transitions": [], "replan_steps": [],
            "decision": "gap_noted" if missing_req else "continue",
            "confidence": None}


# ---------------------------------------------------------------- 测量任务集

# 真实任务集：含跨域组合与模糊任务；conflict/assumption 场景为
# 反思纠错率与假设处理率的注入夹具（确定性）。
THINKING_TASKS = [
    {"id": "T1-selection-simple",
     "instruction": "宠物喂食器适合卖吗，帮我看看利润",
     "context": {"domain": "selection",
                 "selection": {"cost_cny": 80, "price_cny": 199}}},
    {"id": "T2-anomaly-simple",
     "instruction": "巡检一下全店订单和库存异常",
     "context": {"domain": "orders"}},
    {"id": "T3-cross-selection-support-listing",
     "instruction": "帮我选一款宠物喂食器，并给它写客服话术和上架文案",
     "context": {"domain": "selection"}},
    {"id": "T4-cross-orders-selection",
     "instruction": "看看最近订单异常，同时分析宠物饮水机能不能卖",
     "context": {}},
    {"id": "T5-vague-direction",
     "instruction": "帮我看看这个方向怎么样",
     "context": {}},
    {"id": "T6-vague-diagnosis",
     "instruction": "最近生意不太好，帮我找找原因",
     "context": {}},
    {"id": "T7-selection-complex",
     "instruction": "研究猫粮的价格带和利润，判断要不要进入，并准备上架物料",
     "context": {"domain": "selection"}},
    {"id": "T8-support-inventory",
     "instruction": "有客户投诉发货慢，帮我拟客服回复话术，并看看库存够不够补发",
     "context": {}},
    {"id": "T9-hotspot-selection",
     "instruction": "看看最近什么宠物用品火，选一个分析利润",
     "context": {}},
    {"id": "T10-triple-cross",
     "instruction": "库存告急的商品看看订单影响，并拟客服通知话术",
     "context": {}},
]


def _task_run(task: dict) -> dict:
    return {"id": f"eval-{task['id']}", "instruction": task["instruction"],
            "context": dict(task.get("context") or {}),
            "constraints": {"allow_external_send": False,
                            "allow_purchase": False,
                            "allow_listing": False},
            "budget": {"max_steps": 12, "max_wall_seconds": 300,
                       "max_credits": 3.0, "max_tool_calls": 40}}


def _conflict_scenario(task: dict):
    """每任务的冲突注入夹具：前步断言 + 冲突新证据 + 假设场景。"""
    domains = assess_complexity(task["instruction"],
                                task.get("context"))["domains"]
    if "selection" in domains or not domains:
        claim = {"claim_id": "claim:profit:unit_profit",
                 "step_id": "profit", "metric": "unit_profit",
                 "value": 42.0, "evidence_ids": ["ev-old"],
                 "status": "active", "history": []}
        evidence = [
            {"id": "ev-old", "source": "selection.calc_profit",
             "domain": "selection", "is_demo": False,
             "fetched_at": "2026-12-16T10:00:00Z",
             "payload": {"unit_profit": 42.0, "margin_rate": 0.21}},
            {"id": "ev-new", "source": "selection.analyze",
             "domain": "selection", "is_demo": False,
             "fetched_at": "2026-12-16T11:00:00Z",
             "payload": {"candidates": [
                 {"name": "竞品降价", "unit_profit": -8.5,
                  "margin_rate": -0.04, "cost_cny": 55.0}]}},
        ]
        assumption = ("cost_cny", "默认成本·待确认", 30.0)
    elif "inventory" in domains or "orders" in domains:
        claim = {"claim_id": "claim:scan_inventory:in_stock",
                 "step_id": "scan_inventory", "metric": "in_stock",
                 "value": True, "evidence_ids": ["ev-old"],
                 "status": "active", "history": []}
        evidence = [
            {"id": "ev-old", "source": "inventory.overview",
             "domain": "inventory", "is_demo": False,
             "fetched_at": "2026-12-16T10:00:00Z",
             "payload": {"in_stock": True}},
            {"id": "ev-new", "source": "inventory.low_stock",
             "domain": "inventory", "is_demo": False,
             "fetched_at": "2026-12-16T11:00:00Z",
             "payload": {"in_stock": False, "low_stock_count": 6,
                         "cost_cny": 55.0}},
        ]
        assumption = ("cost_cny", "默认成本·待确认", 30.0)
    else:
        claim = {"claim_id": "claim:gather:anomaly_count",
                 "step_id": "gather", "metric": "anomaly_count",
                 "value": 3, "evidence_ids": ["ev-old"],
                 "status": "active", "history": []}
        evidence = [
            {"id": "ev-old", "source": "orders.anomaly_scan",
             "domain": "orders", "is_demo": False,
             "fetched_at": "2026-12-16T10:00:00Z",
             "payload": {"anomaly_count": 3}},
            {"id": "ev-new", "source": "orders.anomaly_scan",
             "domain": "orders", "is_demo": False,
             "fetched_at": "2026-12-16T11:00:00Z",
             "payload": {"anomaly_count": 17, "cost_cny": 55.0}},
        ]
        assumption = ("cost_cny", "默认成本·待确认", 30.0)
    return claim, evidence, assumption


def evaluate_thinking(tasks: Optional[list] = None) -> dict:
    """基线（开关关）vs 优化（开关开）对比测量。

    基线 = 当前生产规则计划（supervisor._rule_plan）+ 旧反思口径；
    优化 = improve_plan + 结构化反思/冲突纠错/假设登记表。
    规划成功 = 授权校验一次通过 且 子问题全覆盖 且 粒度适配。
    """
    from . import agent_supervisor as sup

    tasks = tasks or THINKING_TASKS
    rows = []
    for task in tasks:
        run = _task_run(task)
        base_plan = sup._rule_plan(run)
        auth_tools = sup._user_task_tools(run)
        auth_res = sup._authorized_resources(run)
        base_auth = not sup.validate_plan(base_plan, run, auth_tools,
                                          auth_res)
        base_rep = evaluate_plan(base_plan, task["instruction"],
                                 task.get("context"))
        imp_plan = improve_plan(base_plan, task["instruction"],
                                task.get("context"),
                                authorized_tools=auth_tools)
        imp_plan = sup._cap_allocations(imp_plan, run)
        imp_auth = not sup.validate_plan(imp_plan, run, auth_tools,
                                         auth_res)
        imp_rep = evaluate_plan(imp_plan, task["instruction"],
                                task.get("context"))

        def _success(auth, rep):
            return bool(auth and rep["coverage_ratio"] >= 1.0
                        and rep["granularity_fit"])

        # 反思纠错注入
        claim, evidence, (akey, alabel, aval) = _conflict_scenario(task)
        step = next((s for s in imp_plan.steps
                     if s.step_id == claim["step_id"]), None) \
            or (imp_plan.steps[0] if imp_plan.steps else None)
        sources = sorted({str(e["source"]) for e in evidence})
        legacy = legacy_reflect(step, evidence, sources)
        base_corrected = bool(legacy["corrections"])
        reg = ClaimRegistry([copy.deepcopy(claim)])
        areg = AssumptionRegistry()
        areg.register(akey, alabel, value=aval, source="memory_fill",
                      affected_step_ids=[claim["step_id"]])
        refl = reflect_step(step, evidence, claims=reg.to_list(),
                            assumptions=areg,
                            independent_sources=sources,
                            plan=imp_plan,
                            completed_steps=[claim["step_id"]])
        applied = apply_corrections(reg, refl["corrections"])
        imp_corrected = bool(applied)
        imp_assumption = any(
            t["to_status"] == "refuted" and t["requires_replan"]
            for t in refl["assumption_transitions"])
        rows.append({
            "task_id": task["id"],
            "complexity": base_rep["complexity"]["level"],
            "domains": base_rep["complexity"]["domains"],
            "baseline": {
                "auth_first_pass": base_auth,
                "coverage_ratio": round(base_rep["coverage_ratio"], 3),
                "granularity_fit": base_rep["granularity_fit"],
                "planning_success": _success(base_auth, base_rep),
                "step_count": base_rep["step_count"],
                "parallel_opportunities":
                    len(base_rep["parallel_opportunities"]),
                "reflection_corrected": base_corrected,
                "assumption_handled": False,
            },
            "improved": {
                "auth_first_pass": imp_auth,
                "coverage_ratio": round(imp_rep["coverage_ratio"], 3),
                "granularity_fit": imp_rep["granularity_fit"],
                "planning_success": _success(imp_auth, imp_rep),
                "step_count": imp_rep["step_count"],
                "parallel_opportunities":
                    len(imp_rep["parallel_opportunities"]),
                "reflection_corrected": imp_corrected,
                "assumption_handled": imp_assumption,
                "confidence": refl["confidence"],
                "replan_steps": refl["replan_steps"],
            },
        })

    def _rate(key, field):
        return round(sum(1 for r in rows if r[key][field]) / len(rows), 3) \
            if rows else 0.0

    def _avg(key, field):
        return round(sum(r[key][field] for r in rows) / len(rows), 3) \
            if rows else 0.0

    summary = {}
    for key in ("baseline", "improved"):
        summary[key] = {
            "planning_success_rate": _rate(key, "planning_success"),
            "auth_first_pass_rate": _rate(key, "auth_first_pass"),
            "coverage_rate": _avg(key, "coverage_ratio"),
            "granularity_fit_rate": _rate(key, "granularity_fit"),
            "reflection_correction_rate": _rate(key,
                                                "reflection_corrected"),
            "assumption_handling_rate": _rate(key, "assumption_handled"),
            "avg_parallel_opportunities": _avg(key,
                                               "parallel_opportunities"),
            "avg_step_count": _avg(key, "step_count"),
        }
    return {"task_count": len(rows), "tasks": rows, "summary": summary,
            "method": "基线=生产规则计划(_rule_plan)+旧反思口径"
                      "(legacy_reflect)；优化=improve_plan+结构化反思"
                      "(冲突纠错/假设登记表)。规划成功=授权一次通过"
                      "∧子问题全覆盖∧粒度适配。开关对比（git-less）。"}
