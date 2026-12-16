"""Supervisor：目标理解/计划/委派/执行编排（方案 §6.3/§6.4）。

职责：LLM 结构化规划（失败有限修复）或确定性规则计划 → 服务端
校验（授权交集/资源受权/审批门/预算）→ 按拓扑委派专家子任务
（step 即子运行，child_run_id=f"{run_id}:{step_id}"，上下文隔离）
→ 工具统一网关取证 → Critic 校验 → 产物 → 受控动作审批 →
checkpoint 恢复。持久化与事件经 agent_run_store / agent_events
契约（底座线实现）；本模块不自建平行存储。
"""
from __future__ import annotations

import json
import re

from .agent_dto import (Plan, PlanStep, ResultQuality, RunStatus, SideEffect,
                        BudgetSpec, can_transition, content_hash_of)

# 测试可注入的底座替身（生产走真实模块导入）
STORE = None
EVENTS = None


def _store():
    if STORE is not None:
        return STORE
    from . import agent_run_store
    return agent_run_store


def _events():
    if EVENTS is not None:
        return EVENTS
    from . import agent_events
    return agent_events


class _PauseRequested(Exception):
    pass


class _CancelRequested(Exception):
    pass


class _BudgetExceeded(Exception):
    pass


# ---------------------------------------------------------------- run 读取

def _as_dict(v) -> dict:
    if isinstance(v, dict):
        return v
    if isinstance(v, str) and v.strip():
        try:
            out = json.loads(v)
            return out if isinstance(out, dict) else {}
        except Exception:
            return {}
    return {}


def _instruction(run: dict) -> str:
    return run.get("instruction") or run.get("goal") or run.get("question") or ""


def _context(run: dict) -> dict:
    snap = _as_dict(run.get("config_snapshot"))
    payload = _as_dict(run.get("payload"))
    return (_as_dict(run.get("context") or run.get("context_json"))
            or _as_dict(snap.get("context")) or _as_dict(payload.get("context")))


def _constraints(run: dict) -> dict:
    snap = _as_dict(run.get("config_snapshot"))
    payload = _as_dict(run.get("payload"))
    c = (_as_dict(run.get("constraints") or run.get("constraints_json"))
         or _as_dict(snap.get("constraints"))
         or _as_dict(payload.get("constraints")))
    return {"allow_external_send": bool(c.get("allow_external_send")),
            "allow_purchase": bool(c.get("allow_purchase")),
            "allow_listing": bool(c.get("allow_listing")),
            "forbidden_actions": c.get("forbidden_actions") or [],
            "llm_only": bool(c.get("llm_only"))}


def _budget(run: dict) -> BudgetSpec:
    b = _as_dict(run.get("budget") or run.get("budget_json"))
    try:
        return BudgetSpec(**{k: v for k, v in b.items()
                             if k in BudgetSpec.model_fields})
    except Exception:
        return BudgetSpec()


def _status(run: dict) -> RunStatus:
    try:
        return RunStatus(run.get("run_status") or run.get("status") or "queued")
    except Exception:
        return RunStatus.queued


def _emit(run_id, etype, payload, step_id=None, agent_role=None):
    _events().emit(run_id, etype, payload, step_id=step_id,
                   agent_role=agent_role)


def _transition(run_id, to: RunStatus, **kw) -> bool:
    """合法迁移才执行；非法迁移返回 False（不硬闯状态机）。"""
    store = _store()
    run = store.get_run(run_id)
    if run is None:
        return False
    cur = _status(run)
    if cur == to:
        return True
    if not can_transition(cur, to):
        # 经中间态补齐常见路径（queued→planning→running 等）
        paths = {(RunStatus.queued, RunStatus.running):
                 [RunStatus.planning, RunStatus.running],
                 (RunStatus.planning, RunStatus.paused):
                 [RunStatus.running, RunStatus.pausing, RunStatus.paused],
                 (RunStatus.running, RunStatus.paused):
                 [RunStatus.pausing, RunStatus.paused],
                 (RunStatus.running, RunStatus.cancelled):
                 [RunStatus.cancelling, RunStatus.cancelled],
                 (RunStatus.waiting_approval, RunStatus.completed):
                 [RunStatus.running, RunStatus.completed],
                 (RunStatus.waiting_input, RunStatus.running):
                 [RunStatus.planning, RunStatus.running],
                 (RunStatus.paused, RunStatus.completed):
                 [RunStatus.running, RunStatus.completed]}
        path = paths.get((cur, to))
        if not path:
            return False
        for mid in path:
            store.transition(run_id, mid.value, **kw)
        return True
    store.transition(run_id, to.value, **kw)
    return True


# ---------------------------------------------------------------- 授权

def _registered_tools() -> set:
    from . import tools_robust
    names = {s["name"] for s in tools_robust.list_specs()}
    try:
        from .agent_loops import LOOP_TOOL_NAMES
        names |= LOOP_TOOL_NAMES
    except Exception:
        pass
    return names


def _agent_whitelist(role: str):
    """Agent 白名单：tools_registry 允许表 ∪ 网关规格 permission_scope。"""
    if role == "Supervisor":
        return None
    allowed = set()
    try:
        from .agents.tools_registry import AGENT_TOOL_ALLOWLIST
        allowed |= set(AGENT_TOOL_ALLOWLIST.get(role) or [])
    except Exception:
        pass
    try:
        from . import tools_robust
        for spec in tools_robust.list_specs():
            if role in (spec.get("permission_scope") or []):
                allowed.add(spec["name"])
    except Exception:
        pass
    return allowed


def _suite_tools(run: dict):
    snap = _as_dict(run.get("config_snapshot"))
    suite_id = (run.get("suite_id") or snap.get("suite_id")
                or _context(run).get("suite_id"))
    if not suite_id:
        return None
    try:
        from .services.task_center import get_suite
        suite = get_suite(suite_id)
        if suite:
            return set(suite.get("tools") or [])
    except Exception:
        pass
    return None


def _user_task_tools(run: dict, authorized_tools=None) -> set:
    if authorized_tools is not None:
        return set(authorized_tools)
    declared = run.get("authorized_tools") or _context(run).get("authorized_tools")
    if declared:
        return set(declared)
    return _registered_tools()


def validate_plan(plan, run: dict = None, authorized_tools: set = None,
                  authorized_resource_ids: set = None) -> list:
    """计划服务端校验（方案 §6.3）：返回错误列表，空=通过。

    - DAG 无环/依赖可满足（Plan 模型已校验，此处复检工具存在性）；
    - 工具 ∈ 用户权限∩任务范围∩套件∩Agent 白名单；
    - resource_ids ⊆ 受权资源（用户选择 ∪ 受权查询结果）；
    - commit 步骤必须 approval_required=True；
    - 预算分配总和不超 run 预算。

    plan 可为 Plan 或 dict（路由层传 dict）；authorized_* 缺省时
    从 run 推导（用户/任务工具集与受权资源）。
    """
    errors = []
    run = run or {}
    if isinstance(plan, dict):
        try:
            plan = Plan.model_validate(plan)
        except Exception as e:
            return [f"计划结构不合规：{str(e)[:200]}"]
    if authorized_tools is None:
        authorized_tools = _user_task_tools(run)
    if authorized_resource_ids is None:
        authorized_resource_ids = _authorized_resources(run)
    from .tools_robust import authorize
    registered = _registered_tools()
    suite_tools = _suite_tools(run)
    budget = _budget(run)
    alloc_credits = alloc_steps = alloc_tools = 0.0
    for step in plan.steps:
        inter = authorize(user_tools=set(authorized_tools),
                          suite_tools=suite_tools,
                          agent_tools=_agent_whitelist(step.agent_role))
        for tool in step.allowed_tools:
            if tool not in registered:
                errors.append(f"步骤 {step.step_id} 引用未注册工具 {tool}")
            elif inter is not None and tool not in inter:
                errors.append(
                    f"步骤 {step.step_id} 工具 {tool} 不在授权交集内"
                    f"（角色 {step.agent_role}）")
        for rid in step.resource_ids:
            if str(rid) not in {str(x) for x in authorized_resource_ids}:
                errors.append(
                    f"步骤 {step.step_id} 资源 {rid} 未受权"
                    "（不在用户选择/受权查询结果内，疑似编造）")
        if step.side_effect == SideEffect.commit and not step.approval_required:
            errors.append(f"步骤 {step.step_id} 为 commit 副作用但未声明审批")
        alloc = step.budget_allocation or {}
        alloc_credits += float(alloc.get("credits") or 0)
        alloc_steps += float(alloc.get("steps") or 0)
        alloc_tools += float(alloc.get("tool_calls") or 0)
    if alloc_credits > budget.max_credits:
        errors.append(f"计划 credits 分配 {alloc_credits} 超预算 {budget.max_credits}")
    if alloc_steps > budget.max_steps:
        errors.append(f"计划步数分配 {alloc_steps} 超预算 {budget.max_steps}")
    if alloc_tools > budget.max_tool_calls:
        errors.append(f"计划工具调用分配 {alloc_tools} 超预算 {budget.max_tool_calls}")
    if not plan.steps:
        errors.append("计划无步骤")
    return errors


# ---------------------------------------------------------------- 计划构建

def _alloc(credits=0.5, steps=1, tool_calls=2):
    return {"credits": credits, "steps": steps, "tool_calls": tool_calls}


def _extract_keyword(instruction: str, ctx: dict) -> str:
    sel = ctx.get("selection") or {}
    if sel.get("keyword"):
        return str(sel["keyword"])
    text = instruction or ""
    m = re.search(r"(?:判断|评估|研究|选品[:：]?|分析)\s*([^\s，。,、]{2,12})", text)
    if m:
        return m.group(1).replace("是否适合进入", "").replace("是否", "")
    m = re.search(r"([\u4e00-\u9fa5]{2,8}器|[\u4e00-\u9fa5]{2,8}机)", text)
    return m.group(1) if m else ""


def _cap_allocations(plan: Plan, run: dict) -> Plan:
    """把步骤预算分配等比封顶到 run 预算内（分配是计划口径，硬控在预留）。"""
    budget = _budget(run)
    totals = {"credits": 0.0, "steps": 0.0, "tool_calls": 0.0}
    for s in plan.steps:
        a = s.budget_allocation or {}
        for k in totals:
            totals[k] += float(a.get(k) or 0)
    caps = {"credits": budget.max_credits, "steps": budget.max_steps,
            "tool_calls": budget.max_tool_calls}
    scale = 1.0
    for k, total in totals.items():
        if total > caps[k] and total > 0:
            scale = min(scale, caps[k] / total)
    if scale < 1.0:
        for s in plan.steps:
            a = dict(s.budget_allocation or {})
            for k in totals:
                if a.get(k) is not None:
                    a[k] = round(float(a[k]) * scale, 4)
            s.budget_allocation = a
    return plan



_COST_PATTERNS = (
    ("cost_cny", ("拿货价", "采购价", "进货价", "工厂价", "单件成本", "成本")),
    ("price_cny", ("售价", "定价", "卖价", "零售价")),
)


def _parse_supplemented_params(run: dict) -> dict:
    """从目标指令与用户补充消息解析商家参数（成本/售价）。

    补充消息形成新版本后重规划须吸收新参数（方案 §5.2/§7）；
    解析结果带来源标记 user_provided，不冒充外部真实价格源。
    """
    import re as _re
    texts = [_instruction(run)]
    try:
        task_id = run.get("task_id")
        if task_id:
            for m in _store().list_messages(task_id):
                # 作者口径：用户消息 author 为用户标识（非 agent/system），
                # 不能只认字面 "user"（真实请求里是 owner id）。
                if str(m.get("author") or "user") not in ("agent", "system"):
                    texts.append(str(m.get("text") or ""))
    except Exception:
        pass
    out: dict = {}
    for text in texts:
        if not text:
            continue
        for key, words in _COST_PATTERNS:
            for w in words:
                m = _re.search(w + r"[^0-9]{0,6}([0-9]+(?:\.[0-9]+)?)", text)
                if m:
                    try:
                        out[key] = float(m.group(1))
                        out[key + "_source"] = "user_provided"
                    except ValueError:
                        pass
                    break
    return out


def _rule_plan(run: dict) -> Plan:
    instruction = _instruction(run)
    ctx = _context(run)
    constraints = _constraints(run)
    domain = ctx.get("domain") or "general"
    text = instruction
    resource_ids = [str(x) for x in (ctx.get("resource_ids") or [])]
    shop_id = ctx.get("shop_id")
    time_range = ctx.get("time_range") or {"kind": "last_days", "days": 7}

    is_a = domain in ("orders", "inventory") or any(
        k in text for k in ("订单", "库存", "异常", "巡检", "发货", "退款", "缺货"))
    is_b = domain in ("selection",) or any(
        k in text for k in ("选品", "上架", "利润", "进入", "喂食器", "适合卖"))
    clarifications = []
    if is_a and not is_b:
        if not shop_id and not resource_ids and "全店" not in text:
            clarifications.append("请确认巡检店铺范围（shop_id），或回复「全店」按全部店铺巡检")
        steps = [
            PlanStep(step_id="scan_orders", title="订单异常扫描", agent_role="Orders",
                     allowed_tools=["orders.anomaly_scan"],
                     expected_output="异常订单清单（真实资源 ID 与数据时间）",
                     required_evidence=["orders.anomaly_scan"],
                     resource_ids=resource_ids, budget_allocation=_alloc()),
            PlanStep(step_id="scan_inventory", title="库存缺口扫描", agent_role="Inventory",
                     allowed_tools=["inventory.low_stock", "inventory.overview"],
                     expected_output="低库存 SKU 清单", budget_allocation=_alloc()),
            PlanStep(step_id="review", title="风险与约束审查", agent_role="Critic",
                     depends_on=["scan_orders", "scan_inventory"],
                     expected_output="约束校验结论（禁止动作不产生）",
                     budget_allocation=_alloc(credits=0.2, tool_calls=0)),
            PlanStep(step_id="drafts", title="处置草稿生成", agent_role="Support",
                     depends_on=["review"], side_effect=SideEffect.draft,
                     expected_output="anomaly_report/replenishment_suggestion/support_draft",
                     budget_allocation=_alloc(credits=0.3, tool_calls=0)),
            PlanStep(step_id="commit_tickets", title="异常转站内工单（审批后）",
                     agent_role="Support", depends_on=["drafts"],
                     allowed_tools=["orders.create_anomaly_ticket"],
                     side_effect=SideEffect.commit, approval_required=True,
                     expected_output="工单回执（business_ref 深链）",
                     budget_allocation=_alloc(credits=0.2, tool_calls=5)),
        ]
        return Plan(goal=instruction, plan_version=1,
                    success_criteria=["异常清单含真实资源 ID 与数据时间",
                                      "禁止动作（外发/采购）不执行",
                                      "批准后工单回执可核对"],
                    scope={"loop": "A", "domain": "orders", "shop_id": shop_id,
                           "time_range": time_range, "resource_ids": resource_ids},
                    constraints=constraints, clarifications=clarifications,
                    steps=steps)
    if is_b:
        keyword = _extract_keyword(text, ctx)
        if not keyword:
            clarifications.append("请确认要研究的品类/产品关键词（如：宠物喂食器）")
        sel = dict(ctx.get("selection") or {})
        for _k, _v in _parse_supplemented_params(run).items():
            # 补充参数覆盖空默认（ctx 可能带 cost_cny=None 占位，setdefault
            # 会保留 None 使补充失效）；已有真实数值不被解析值覆盖。
            if _k.endswith("_source"):
                sel[_k] = _v
            elif sel.get(_k) is None:
                sel[_k] = _v
        steps = [
            PlanStep(step_id="research", title="选品证据研究", agent_role="Selector",
                     allowed_tools=["selection.analyze"],
                     expected_output="真实价格/候选证据与充分性判定",
                     required_evidence=["selection.analyze"],
                     budget_allocation=_alloc(tool_calls=1)),
            PlanStep(step_id="profit", title="利润测算", agent_role="Selector",
                     depends_on=["research"],
                     allowed_tools=["selection.calc_profit"],
                     expected_output="确定性利润测算（calc_profit）",
                     budget_allocation=_alloc(credits=0.2, tool_calls=1)),
            PlanStep(step_id="decision", title="go/no-go 结论", agent_role="Critic",
                     depends_on=["profit"], expected_output="go/no-go 结论 artifact",
                     budget_allocation=_alloc(credits=0.2, tool_calls=0)),
            PlanStep(step_id="listing_draft", title="上架物料草稿", agent_role="Selector",
                     depends_on=["decision"], side_effect=SideEffect.draft,
                     expected_output="listing_draft（不自动上架）",
                     budget_allocation=_alloc(credits=0.3, tool_calls=0)),
            PlanStep(step_id="deliver", title="审批交付", agent_role="Supervisor",
                     depends_on=["listing_draft"], side_effect=SideEffect.draft,
                     approval_required=True,
                     expected_output="交付回执（草稿交付，未上架）",
                     budget_allocation=_alloc(credits=0.1, tool_calls=0)),
        ]
        return Plan(goal=instruction, plan_version=1,
                    success_criteria=["结论有真实价格/成本证据支撑",
                                      "证据不足时等待补充而非假成功",
                                      "通过后仅生成物料草稿，不自动上架"],
                    scope={"loop": "B", "domain": "selection", "keyword": keyword,
                           "market": sel.get("market") or "both",
                           "selection": sel, "resource_ids": resource_ids},
                    constraints=constraints, clarifications=clarifications,
                    steps=steps)
    steps = [
        PlanStep(step_id="gather", title="只读证据收集", agent_role="Analyst",
                 allowed_tools=["list_data_sources", "search_hotspots"],
                 expected_output="证据清单", budget_allocation=_alloc()),
        PlanStep(step_id="conclude", title="结论汇总", agent_role="Critic",
                 depends_on=["gather"], expected_output="带证据引用的结论",
                 budget_allocation=_alloc(credits=0.3, tool_calls=0)),
    ]
    return Plan(goal=instruction, plan_version=1,
                success_criteria=["结论引用真实证据"],
                scope={"loop": "generic", "domain": domain,
                       "resource_ids": resource_ids},
                constraints=constraints, steps=steps)


def _llm_plan(run: dict, store) -> Plan:
    """LLM 结构化规划：chat_json 结构化结果 → Plan 校验，失败修复 1 次。"""
    from .agents.llm_client import LLMClient
    client = LLMClient()
    if not client.enabled:
        raise RuntimeError("LLM 未配置")
    run_id = run.get("id") or run.get("run_id")
    tools_catalog = sorted(_registered_tools())
    prompt = (
        "你是 CommercePilot Supervisor 规划器。把经营目标拆成可执行计划，"
        "只输出一个 JSON 对象（不要围栏）："
        '{"goal":"...","success_criteria":["..."],"scope":{"loop":"A|B|generic"},'
        '"clarifications":[],"steps":[{"step_id":"s1","title":"...","agent_role":"Orders",'
        '"depends_on":[],"allowed_tools":["orders.anomaly_scan"],'
        '"expected_output":"...","side_effect":"read","approval_required":false,'
        '"resource_ids":[],"budget_allocation":{"credits":0.5,"steps":1,"tool_calls":2}}]}。'
        f"可用工具：{tools_catalog}。commit 步骤必须 approval_required=true；"
        "resource_ids 只能用上下文给出的 ID；信息不足时 clarifications 非空。\n"
        f"目标：{_instruction(run)}\n上下文：{json.dumps(_context(run), ensure_ascii=False)}\n"
        f"约束：{json.dumps(_constraints(run), ensure_ascii=False)}")
    messages = [{"role": "user", "content": prompt}]
    last_err = ""
    for attempt in range(2):  # 首次 + 有限修复 1 次
        out = client.chat_json(messages, run_id=run_id)
        data = out.get("json") or {}
        try:
            plan = Plan.model_validate(data)
            break
        except Exception as e:
            last_err = str(e)[:300]
            if attempt == 0:
                messages.append({"role": "assistant",
                                 "content": json.dumps(data, ensure_ascii=False)})
                messages.append({"role": "user", "content":
                                 f"计划校验失败：{last_err}。请修复后重新只输出 JSON。"})
                continue
            raise RuntimeError(f"LLM 计划校验失败（修复后仍失败）：{last_err}")
    # 预算结算：Qoder credits 实际值；token 不可得标 unavailable
    try:
        credits = float(client.usage.get("qoder_credits") or 0)
        store.settle_budget(run_id, credits_actual=credits, usage={
            "calls": client.usage.get("calls", 0),
            "prompt_tokens": client.usage.get("prompt_tokens") or "unavailable",
            "completion_tokens": client.usage.get("completion_tokens") or "unavailable",
            "cost_cny": client.usage.get("cost_cny", 0.0),
            "provider": client.usage.get("provider")})
    except Exception:
        pass
    return plan


def _merge_supplemented(plan: Plan, run: dict) -> Plan:
    params = _parse_supplemented_params(run)
    if not params:
        return plan
    scope = dict(plan.scope or {})
    sel = dict(scope.get("selection") or {})
    changed = False
    for k, v in params.items():
        if sel.get(k) != v:
            sel[k] = v
            changed = True
    if changed:
        scope["selection"] = sel
        plan.scope = scope
    return plan


def build_plan(run: dict) -> Plan:
    """构建计划：LLM 优先，失败/无 LLM 时确定性规则计划。

    llm_only 约束下 LLM 失败 → clarifications 等待用户决定（不静默
    用规则结论冒充 LLM 规划）。
    """
    store = _store()
    try:
        plan = _llm_plan(run, store)
        errors = validate_plan(plan, run, _user_task_tools(run),
                               _authorized_resources(run))
        if errors:
            raise RuntimeError("LLM 计划未通过授权校验：" + "；".join(errors[:3]))
        return _merge_supplemented(plan, run)
    except Exception as e:
        if _constraints(run).get("llm_only"):
            plan = _rule_plan(run)
            plan.clarifications = [f"LLM 规划失败（{str(e)[:120]}），"
                                   "已按 llm_only 约束等待你的决定：重试 LLM 或允许规则计划"]
            return plan
        return _merge_supplemented(_cap_allocations(_rule_plan(run), run), run)


def _authorized_resources(run: dict) -> set:
    ctx = _context(run)
    ids = {str(x) for x in (ctx.get("resource_ids") or [])}
    if ctx.get("shop_id"):
        ids.add(str(ctx["shop_id"]))
    # 受权查询结果填充点：执行前查询（订单/库存 ID）在 ctx 动态扩展
    return ids


# ---------------------------------------------------------------- 执行上下文

class _Ctx:
    """步骤执行上下文：事件/预算/checkpoint/暂停取消/证据/产物统一收口。"""

    def __init__(self, run, plan, checkpoint):
        self.store = _store()
        self.run = run
        self.run_id = run.get("id") or run.get("run_id")
        self.plan = plan
        self.constraints = _constraints(run)
        self.authorized_tools = _user_task_tools(run)
        self.authorized_resources = _authorized_resources(run)
        self.completed_steps = list(checkpoint.get("completed_steps") or [])
        self.step_cache = checkpoint.get("step_cache") or {}
        self._current = None
        self._skipping = False
        self.evidence_local = []
        self.artifacts_local = []

    # -- checkpoint --
    def _save_checkpoint(self):
        self.store.save_checkpoint(self.run_id, "step_done", {
            "completed_steps": self.completed_steps,
            "step_cache": self.step_cache,
            "plan_version": self.plan.plan_version})

    def _check_control(self):
        # 以本运行绑定的 store 为准（真实 store 与测试替身同口径）；
        # agent_controls.check_control 的终态语义在此等价实现，避免
        # 跨 store 读取导致误判。
        if self.store.is_cancel_requested(self.run_id):
            raise _CancelRequested()
        run = self.store.get_run(self.run_id) or {}
        if _status(run) in (RunStatus.cancelling, RunStatus.cancelled):
            raise _CancelRequested()
        if self.store.is_pause_requested(self.run_id):
            raise _PauseRequested()
        if _status(run) in (RunStatus.pausing, RunStatus.paused):
            raise _PauseRequested()

    def _reserve(self, credits=0.0, steps=0, tool_calls=0):
        ok = self.store.reserve_budget(self.run_id, credits=credits,
                                       steps=steps, tool_calls=tool_calls)
        if not ok:
            raise _BudgetExceeded()

    # -- 步骤边界 --
    def begin_step(self, step_id):
        self._current = step_id
        step_obj = next((s for s in self.plan.steps if s.step_id == step_id), None)
        # 已完成步骤复用缓存跳过；commit 步骤跨 attempt 永不重跑
        # （agent_checkpoint 硬保证，覆盖 checkpoint completed_steps 之外情形）
        self._skipping = step_id in self.completed_steps
        if not self._skipping and step_obj is not None:
            try:
                from .agent_checkpoint import should_skip_step
                self._skipping = bool(should_skip_step(self.run_id, step_obj))
            except Exception:
                pass
        if self._skipping:
            return
        self._check_control()
        self._reserve(steps=1)
        step = next((s for s in self.plan.steps if s.step_id == step_id), None)
        role = step.agent_role if step else "Supervisor"
        # 真实委派：创建 child run（上下文隔离+预算切片）；失败时回退
        # 事件级子运行语义，不假装已创建真实子运行。
        self._child_run_id = f"{self.run_id}:{step_id}"
        try:
            from .agent_delegation import delegate as _delegate
            _res = _delegate(
                self.run_id, step or step_id, role,
                subtask_input={
                    "sub_goal": step.expected_output if step else step_id,
                    "evidence_ids": [e.get("id") for e in self.evidence_local],
                    "resource_ids": (step.resource_ids if step else []),
                },
                allowed_tools=(step.allowed_tools if step else []))
            if _res.get("ok") and _res.get("child_run_id"):
                self._child_run_id = _res["child_run_id"]
                return
        except Exception:
            pass
        _emit(self.run_id, "agent.delegated",
              {"child_run_id": self._child_run_id, "real_child_run": False,
               "sub_goal": step.expected_output if step else step_id,
               "allowed_tools": step.allowed_tools if step else []},
              step_id=step_id, agent_role=role)
        _emit(self.run_id, "agent.started",
              {"child_run_id": self._child_run_id},
              step_id=step_id, agent_role=role)

    def end_step(self, step_id, summary=""):
        if self._skipping:
            self._skipping = False
            return
        if step_id not in self.completed_steps:
            self.completed_steps.append(step_id)
        self._save_checkpoint()
        _done = False
        try:
            from .agent_delegation import complete_child as _complete_child
            _res = _complete_child(
                getattr(self, "_child_run_id", ""),
                output={"summary": summary},
                evidence_ids=[e.get("id") for e in self.evidence_local])
            _done = bool(_res.get("ok"))
        except Exception:
            _done = False
        if not _done:
            _emit(self.run_id, "agent.completed", {"summary": summary},
                  step_id=step_id)
        self._check_control()

    # -- 工具网关 --
    def call_tool(self, step_id, tool, args, agent="Supervisor", approved=None):
        from .agent_loops import idem_key as _idem
        from .tools_robust import execute_tool
        args = args or {}
        key = _idem(self.run_id, step_id, tool, args)
        cache_key = f"{tool}:{content_hash_of(args)[:12]}"
        if self._skipping:
            cached = (self.step_cache.get(step_id, {}).get("tools") or {}).get(cache_key)
            from .tools_robust import ToolResult
            return ToolResult(ok=True, tool=tool, agent=agent, value=cached,
                              deduped=True, status="succeeded")
        self._reserve(tool_calls=1)
        _emit(self.run_id, "tool.started",
              {"tool": tool, "tool_call_id": key,
               "args_keys": sorted(args.keys())}, step_id=step_id,
              agent_role=agent)
        res = execute_tool(tool, agent=agent, run_id=self.run_id,
                           idempotency_key=key, step_id=step_id,
                           authorized_tools=self.authorized_tools,
                           approved=approved, **args)
        etype = ("tool.completed" if res.ok else
                 "tool.outcome_unknown" if res.status == "unknown" else "tool.failed")
        _emit(self.run_id, etype,
              {"tool": tool, "tool_call_id": key, "status": res.status,
               "summary": (str(res.value)[:200] if res.ok else res.error),
               "deduped": res.deduped, "duration_ms": res.duration_ms},
              step_id=step_id, agent_role=agent)
        cache = self.step_cache.setdefault(step_id, {"tools": {}, "evidence": [],
                                                     "artifacts": []})
        if res.ok:
            try:
                cache["tools"][cache_key] = json.loads(
                    json.dumps(res.value, ensure_ascii=False, default=str))
            except Exception:
                cache["tools"][cache_key] = str(res.value)
        return res

    # -- 证据/产物 --
    def add_evidence(self, step_id, ev: dict) -> str:
        if self._skipping:
            cached = self.step_cache.get(step_id, {}).get("evidence") or []
            return cached[0] if cached else ""
        from .context import sanitize_payload
        clean, hits = sanitize_payload(ev.get("payload") or {})
        ev = {**ev, "payload": clean}
        if hits:
            ev["injection_hits"] = hits
        ev_id = self.store.add_evidence(
            self.run_id, ev,
            event_payload={"source": ev.get("source"),
                           "summary": ev.get("summary")})
        cache = self.step_cache.setdefault(step_id, {"tools": {}, "evidence": [],
                                                     "artifacts": []})
        cache["evidence"].append(ev_id)
        self.evidence_local.append({"id": ev_id, **ev})
        return ev_id

    def create_artifact(self, step_id, kind, content, evidence_ids,
                        business_ref=None) -> dict:
        if self._skipping:
            cached = self.step_cache.get(step_id, {}).get("artifacts") or []
            for a in cached:
                if a.get("kind") == kind:
                    return a
            return {"id": "", "kind": kind}
        # 底座 artifacts.business_ref 为 TEXT 列：dict 序列化为 JSON 串
        bref = business_ref
        if isinstance(bref, dict):
            bref = json.dumps(bref, ensure_ascii=False)
        art = self.store.create_artifact(
            self.run_id, kind, content, evidence_ids, bref,
            event_payload={"kind": kind, "evidence_ids": evidence_ids})
        art = art or {}
        cache = self.step_cache.setdefault(step_id, {"tools": {}, "evidence": [],
                                                     "artifacts": []})
        cache["artifacts"].append(art)
        self.artifacts_local.append(art)
        return art


# ---------------------------------------------------------------- 通用执行

def _topo_steps(plan: Plan) -> list:
    done, out, remaining = set(), [], list(plan.steps)
    while remaining:
        progressed = False
        for s in list(remaining):
            if all(d in done for d in s.depends_on):
                out.append(s)
                done.add(s.step_id)
                remaining.remove(s)
                progressed = True
        if not progressed:
            break
    return out


def _execute_generic(run, plan, ctx) -> dict:
    evidence_ids = []
    pending = None
    # 规划时先例检索：命中案例入证据（source=case_precedent）
    try:
        from .cases import precedent_evidence
        for pev in precedent_evidence(_instruction(run),
                                      (plan.scope or {}).get("keyword", ""),
                                      exclude_run_id=ctx.run_id):
            evidence_ids.append(ctx.add_evidence("gather", {
                "source": "case_precedent", "domain": "case",
                "resource_ref": f"case:{pev.get('case_id')}",
                "fetched_at": None, "content_hash": content_hash_of(pev),
                "is_demo": False, "quality_scope": "历史案例先例（须交叉验证）",
                "summary": pev["title"], "payload": pev}))
    except Exception:
        pass
    for step in _topo_steps(plan):
        if step.side_effect == SideEffect.commit:
            pending = {"step_id": step.step_id, "artifact_id": None,
                       "action": "generic_commit", "risk_level": "medium",
                       "resource_ref": ",".join(step.resource_ids),
                       "resource_version": content_hash_of(step.step_id)[:16],
                       "targets": [{"tool": t} for t in step.allowed_tools]}
            continue
        ctx.begin_step(step.step_id)
        for tool in step.allowed_tools:
            res = ctx.call_tool(step.step_id, tool, {}, agent=step.agent_role)
            if res.ok:
                evidence_ids.append(ctx.add_evidence(step.step_id, {
                    "source": tool, "domain": (plan.scope or {}).get("domain", ""),
                    "resource_ref": ",".join(step.resource_ids),
                    "fetched_at": None,
                    "content_hash": content_hash_of(res.value),
                    "is_demo": bool(isinstance(res.value, dict)
                                    and res.value.get("is_demo")),
                    "quality_scope": "只读研究证据",
                    "summary": str(res.value)[:200],
                    "payload": res.value if isinstance(res.value, (dict, list)) else {"value": res.value}}))
        ctx.end_step(step.step_id, step.expected_output)
    art = ctx.create_artifact("conclude", "research_report",
                              {"goal": plan.goal,
                               "evidence_count": len(evidence_ids)},
                              evidence_ids)
    return {"result_quality": "verified" if evidence_ids else "insufficient_evidence",
            "missing_items": [] if evidence_ids else
            [{"item": "证据", "hint": "只读工具未返回证据，检查数据源连接"}],
            "pending_approval": pending, "artifacts": [art],
            "stop_reason": None if evidence_ids else "insufficient_evidence"}


def _execute_generic_commit(run, plan, ctx, action) -> dict:
    receipts = []
    for t in action.get("targets") or []:
        res = ctx.call_tool(action["step_id"], t["tool"], {},
                            agent="Supervisor", approved=True)
        receipts.append({"tool": t["tool"], "status": res.status,
                         "error": res.error or None})
    art = ctx.create_artifact(action["step_id"], "action_receipt",
                              {"receipts": receipts}, [])
    return {"receipts": receipts, "artifact": art, "result_quality": "partial"}


# ---------------------------------------------------------------- Critic

def _run_critic(run, plan, ctx, result) -> dict:
    """Critic 校验：覆盖率门禁 + 约束复核；emit critic.completed。"""
    from .context import assemble_context, coverage_gate
    claims = []
    for art in result.get("artifacts") or []:
        claims.append({"text": f"产物 {art.get('kind')}",
                       "evidence_ids": art.get("evidence_ids") or
                       [e["id"] for e in ctx.evidence_local]})
    evidence_for_ctx = [{"id": e["id"], "kind": e.get("domain"),
                         "title": e.get("summary", ""), "value": "",
                         "is_demo": e.get("is_demo")} for e in ctx.evidence_local]
    assembled = assemble_context(_instruction(run), evidence_for_ctx,
                                 state={"rounds": len(ctx.completed_steps)})
    gate = coverage_gate(claims, assembled)
    challenges = []
    constraints = _constraints(run)
    if not constraints["allow_external_send"]:
        for art in result.get("artifacts") or []:
            content = art.get("content") or {}
            if isinstance(content, dict) and content.get("external_send"):
                challenges.append("产物含对外发送动作，违反 allow_external_send=False")
    passed = gate["passed"] and not challenges
    quality = result.get("result_quality") or "partial"
    if not gate["passed"] and quality == "verified":
        quality = "partial"
    _emit(ctx.run_id, "critic.completed",
          {"passed": passed, "citation_coverage": gate["citation_coverage"],
           "challenges": challenges, "result_quality": quality})
    return {"passed": passed, "quality": quality, "gate": gate,
            "challenges": challenges}


# ---------------------------------------------------------------- 主入口

def _load_checkpoint(store, run_id) -> dict:
    try:
        cp = store.load_checkpoint(run_id, kind="step_done")
    except TypeError:
        cp = store.load_checkpoint(run_id)
    if isinstance(cp, dict):
        return cp.get("payload") or cp
    return {}


def _approval_decision(store, run, checkpoint) -> str:
    """审批结论：approved/rejected/pending（多来源防御读取）。"""
    status = (run.get("approval_status") or "").lower()
    if status in ("approved", "rejected"):
        return status
    decision = (checkpoint.get("approval_decision") or "").lower()
    if decision in ("approved", "rejected"):
        return decision
    approval_id = checkpoint.get("approval_id")
    if approval_id:
        for getter in ("list_approvals", "get_approval"):
            fn = getattr(store, getter, None)
            if fn is None:
                continue
            try:
                rows = fn(run.get("id") or run.get("run_id")) if getter == "list_approvals" \
                    else [fn(approval_id)]
                for row in rows or []:
                    if row and (row.get("id") == approval_id
                                or row.get("approval_id") == approval_id):
                        st = (row.get("status") or "").lower()
                        if st in ("approved", "rejected"):
                            return st
            except Exception:
                pass
    return "pending"


def _complete(run_id, quality, stop_reason=None, extra=None):
    payload = {"result_quality": quality}
    if stop_reason:
        payload["stop_reason"] = stop_reason
    if extra:
        payload.update(extra)
    try:
        _transition(run_id, RunStatus.completed,
                    result_quality=quality, stop_reason=stop_reason,
                    event_payload=extra or {})
    except TypeError:
        _transition(run_id, RunStatus.completed, **payload)



def _write_model_snapshot(store, run: dict) -> None:
    """执行期把实际模型配置写入运行快照（管理端运行引用与差异标注依据）。

    快照固定后管理端改配置只影响新运行（方案 §5.3/§10.1）。
    """
    try:
        run_id = run.get("id") or run.get("run_id")
        snap = _as_dict(run.get("config_snapshot") or run.get("config_snapshot_json"))
        if snap.get("model"):
            return
        from .agents.llm_client import LLMClient
        client = LLMClient()
        info = {}
        try:
            info = client.effective_config() or {}
        except Exception:
            info = {}
        provider = info.get("provider") or getattr(client, "provider", None) or ""
        model = info.get("model") or getattr(client, "model", None) or ""
        mode = "llm" if getattr(client, "enabled", False) else "rule"
        snap.update({
            "provider": provider, "model": model,
            "config_version": info.get("config_version"),
            "context_window": info.get("context_window"),
            "reasoning_effort": info.get("reasoning_effort"),
            "tool_protocol": info.get("tool_protocol") or "prompt_json",
            "execution_mode": mode,
        })
        from . import db as _db
        import json as _json
        c = _db.conn()
        c.execute("UPDATE runs SET config_snapshot_json=? WHERE run_id=?",
                  (_json.dumps(snap, ensure_ascii=False), run_id))
        c.commit()
    except Exception:
        pass

def execute_run(run_id: str) -> None:
    """协调器入口：规划→执行→Critic→审批/完成（可重入恢复）。"""
    store = _store()
    run = store.get_run(run_id)
    if run is None:
        return
    if _status(run) in (RunStatus.completed, RunStatus.cancelled,
                        RunStatus.failed):
        return
    checkpoint = _load_checkpoint(store, run_id)
    _write_model_snapshot(store, run)

    # 审批恢复：有待执行动作时按审批结论推进
    pending_action = checkpoint.get("pending_action")
    if pending_action:
        decision = _approval_decision(store, run, checkpoint)
        if decision == "pending":
            return  # 仍在等待审批
        plan_data = _as_dict(run.get("plan") or run.get("plan_json"))
        plan = Plan.model_validate(plan_data) if plan_data else _rule_plan(run)
        ctx = _Ctx(run, plan, checkpoint)
        if decision == "rejected":
            _complete(run_id, ResultQuality.partial.value,
                      stop_reason="approval_rejected")
            return
        _transition(run_id, RunStatus.running)
        try:
            loop_kind = (plan.scope or {}).get("loop")
            if loop_kind == "A":
                from .agent_loops import execute_anomaly_commit
                out = execute_anomaly_commit(run, plan, ctx, pending_action)
            elif loop_kind == "B":
                from .agent_loops import execute_selection_commit
                out = execute_selection_commit(run, plan, ctx, pending_action)
            else:
                out = _execute_generic_commit(run, plan, ctx, pending_action)
            _emit(run_id, "action.receipt",
                  {"receipts": out.get("receipts")})
            checkpoint["pending_action"] = None
            store.save_checkpoint(run_id, "step_done", {
                "completed_steps": ctx.completed_steps,
                "step_cache": ctx.step_cache, "pending_action": None})
            _complete(run_id, out.get("result_quality") or "verified")
        except _PauseRequested:
            _transition(run_id, RunStatus.paused)
        except _CancelRequested:
            _transition(run_id, RunStatus.cancelled)
        except _BudgetExceeded:
            _complete(run_id, ResultQuality.partial.value,
                      stop_reason="budget_exceeded")
        return

    # 规划阶段
    plan_data = _as_dict(run.get("plan") or run.get("plan_json"))
    if plan_data:
        try:
            plan = Plan.model_validate(plan_data)
        except Exception:
            plan = None
    else:
        plan = None
    if plan is None:
        _transition(run_id, RunStatus.planning)
        plan = build_plan(run)
        errors = validate_plan(plan, run, _user_task_tools(run),
                               _authorized_resources(run))
        fresh_run = store.get_run(run_id) or run
        store.set_plan(run_id, plan.model_dump(mode="json"),
                       expected_version=int(fresh_run.get("version") or 1),
                       event_payload={
                           "steps": [s.step_id for s in plan.steps],
                           "validation_errors": errors})
        if errors and not plan.clarifications:
            _transition(run_id, RunStatus.failed,
                        stop_reason="plan_validation_failed",
                        event_payload={"errors": errors})
            return
        if plan.clarifications:
            _transition(run_id, RunStatus.waiting_input)
            _emit(run_id, "input.required",
                  {"clarifications": plan.clarifications})
            return
    # 补充信息恢复：checkpoint 标 needs_input 时先重规划吸收新上下文
    if checkpoint.get("needs_input"):
        _emit(run_id, "input.received", {"reason": "用户补充条件后恢复"})
        try:
            plan = replan(run_id, "input.received")
            run = store.get_run(run_id) or run
            checkpoint = _load_checkpoint(store, run_id)
            if plan.clarifications:
                return
        except Exception:
            pass
    # 只读/草稿计划自动确认（commit 步骤仍由审批门单独把关）
    _emit(run_id, "plan.confirmed",
          {"plan_version": plan.plan_version, "auto": True,
           "commit_steps": [s.step_id for s in plan.steps
                            if s.side_effect == SideEffect.commit]})
    _transition(run_id, RunStatus.running,
                event_payload={"plan_version": plan.plan_version})

    ctx = _Ctx(run, plan, checkpoint)
    try:
        loop_kind = (plan.scope or {}).get("loop")
        if loop_kind == "A":
            from .agent_loops import run_anomaly_inspection
            result = run_anomaly_inspection(run, plan, ctx)
        elif loop_kind == "B":
            from .agent_loops import run_selection_research
            result = run_selection_research(run, plan, ctx)
        else:
            result = _execute_generic(run, plan, ctx)
    except _PauseRequested:
        _transition(run_id, RunStatus.paused,
                    event_payload={"completed_steps": ctx.completed_steps})
        return
    except _CancelRequested:
        _transition(run_id, RunStatus.cancelled,
                    event_payload={"completed_steps": ctx.completed_steps,
                                   "note": "迟到结果仅记录，不再调度新动作"})
        return
    except _BudgetExceeded:
        _complete(run_id, ResultQuality.partial.value,
                  stop_reason="budget_exceeded",
                  extra={"completed_steps": ctx.completed_steps})
        return
    except Exception as e:
        _transition(run_id, RunStatus.failed,
                    stop_reason=f"{type(e).__name__}: {str(e)[:200]}",
                    event_payload={"error": f"{type(e).__name__}: {str(e)[:200]}"})
        return

    critic = _run_critic(run, plan, ctx, result)
    quality = critic["quality"]

    if result.get("needs_input"):
        store.save_checkpoint(run_id, "step_done", {
            "completed_steps": ctx.completed_steps,
            "step_cache": ctx.step_cache, "pending_action": None,
            "needs_input": result["needs_input"]})
        _transition(run_id, RunStatus.waiting_input)
        _emit(run_id, "input.required",
              {"clarifications": result["needs_input"],
               "missing_items": result.get("missing_items")})
        return

    pending = result.get("pending_approval")
    if pending:
        approval = store.create_approval(
            run_id, pending["step_id"], pending.get("artifact_id"),
            {"action": pending["action"], "targets": pending.get("targets") or []},
            pending.get("risk_level", "medium"),
            pending.get("resource_ref", ""), pending.get("resource_version", ""))
        approval_id = (approval or {}).get("id") or (approval or {}).get("approval_id")
        store.save_checkpoint(run_id, "step_done", {
            "completed_steps": ctx.completed_steps,
            "step_cache": ctx.step_cache,
            "pending_action": pending, "approval_id": approval_id})
        _transition(run_id, RunStatus.waiting_approval)
        return

    # 案例沉淀（Critic 通过才写长期记忆）
    if critic["passed"] and quality in ("verified", "partial"):
        try:
            from .cases import save_case_from_run
            save_case_from_run(run_id, _instruction(run),
                               keyword=(plan.scope or {}).get("keyword", ""),
                               conclusion=f"loop={(plan.scope or {}).get('loop')} "
                                          f"quality={quality}",
                               verdict=quality)
        except Exception:
            pass
    _complete(run_id, quality, stop_reason=result.get("stop_reason"),
              extra={"missing_items": result.get("missing_items") or []})


def replan(run_id: str, reason: str, affected_step_ids=None) -> Plan:
    """版本化重规划：只重规划受影响步骤，emit plan.revised（含 diff）。"""
    store = _store()
    run = store.get_run(run_id)
    if run is None:
        raise KeyError(f"run not found: {run_id}")
    checkpoint = _load_checkpoint(store, run_id)
    completed = set(checkpoint.get("completed_steps") or [])
    old_data = _as_dict(run.get("plan") or run.get("plan_json"))
    old_plan = Plan.model_validate(old_data) if old_data else _rule_plan(run)
    fresh = build_plan(run)
    affected = set(affected_step_ids or
                   [s.step_id for s in old_plan.steps
                    if s.step_id not in completed])
    # 补充参数（成本/售价）变化时，研究结论口径已变：研究及下游步骤
    # 必须重跑（否则复用旧的证据不足缓存，补充永远无法推进，§7）。
    _old_sel = (old_plan.scope or {}).get("selection") or {}
    _new_sel = (fresh.scope or {}).get("selection") or {}
    if any(_old_sel.get(k) != _new_sel.get(k)
           for k in ("cost_cny", "price_cny")):
        affected |= {s.step_id for s in old_plan.steps
                     if s.step_id in ("research", "profit", "materials",
                                      "deliver")}
    fresh_by_id = {s.step_id: s for s in fresh.steps}
    new_steps, added, rerun = [], [], []
    for s in old_plan.steps:
        if s.step_id in completed and s.step_id not in affected:
            new_steps.append(s)  # 已完成且未受影响：保留（skipped）
        elif s.step_id in fresh_by_id:
            new_steps.append(fresh_by_id[s.step_id])
            rerun.append(s.step_id)
        else:
            new_steps.append(s)
            rerun.append(s.step_id)
    for s in fresh.steps:
        if s.step_id not in {x.step_id for x in new_steps}:
            new_steps.append(s)
            added.append(s.step_id)
    new_plan = Plan(goal=fresh.goal, success_criteria=fresh.success_criteria,
                    scope=fresh.scope, constraints=fresh.constraints,
                    unknowns=fresh.unknowns,
                    clarifications=fresh.clarifications,
                    plan_version=old_plan.plan_version + 1, steps=new_steps)
    errors = validate_plan(new_plan, run, _user_task_tools(run),
                           _authorized_resources(run))
    if errors:
        raise ValueError("重规划未通过校验：" + "；".join(errors[:3]))
    fresh_run = store.get_run(run_id) or run
    store.set_plan(run_id, new_plan.model_dump(mode="json"),
                   expected_version=int(fresh_run.get("version") or 1),
                   event_payload={"reason": reason,
                                  "diff": {"added": added,
                                           "skipped": sorted(completed - affected),
                                           "rerun": rerun}})
    # 受影响步骤从已完成集合移除（重跑），未受影响保留
    new_completed = [s for s in checkpoint.get("completed_steps") or []
                     if s not in affected]
    _cache = {k: v for k, v in (checkpoint.get("step_cache") or {}).items()
              if k not in affected}
    store.save_checkpoint(run_id, "step_done", {
        "completed_steps": new_completed,
        "step_cache": _cache,
        "pending_action": None})
    if new_plan.clarifications:
        _transition(run_id, RunStatus.waiting_input)
        _emit(run_id, "input.required",
              {"clarifications": new_plan.clarifications})
    return new_plan
