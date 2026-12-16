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


def _run_dry_run(run: dict) -> bool:
    """run 级 dry_run 标志（Freefall dry-run 安全门映射）：run/context/
    constraints 任一显式 true 即生效；其次 CP_DRY_RUN 全局默认。
    dry-run 下所有 commit 工具只产预览 artifact、零副作用。"""
    if run.get("dry_run") is True:
        return True
    for src in (_context(run), _as_dict(run.get("constraints")
                                       or run.get("constraints_json"))):
        if src.get("dry_run") is True:
            return True
    try:
        from .config import dry_run_default
        return dry_run_default()
    except Exception:
        return False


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
        # Steer 转向消息同口径进入参数解析（成本/售价补充可经 steer 生效）
        run_id = run.get("id") or run.get("run_id")
        if run_id and hasattr(_store(), "list_steers"):
            for s in _store().list_steers(run_id):
                texts.append(str(s.get("message") or ""))
    except Exception:
        pass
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


def emit_llm_stream(run_id, client, messages, cancel_token=None) -> dict:
    """流式 LLM 调用并落事件：message.status → message.delta* → final。

    delta 经 agent_events.emit 分配 seq（保序、SSE after_seq 可重连
    补发）；无原生流 provider 只发 message.status(waiting)，不产生
    假 delta。返回 {content, tool_calls, usage, first_token_latency_ms,
    streaming}。
    """
    import uuid as _uuid
    message_id = f"msg_{_uuid.uuid4().hex[:12]}"
    final = None
    for item in client.chat_stream(messages, run_id=run_id,
                                   cancel_token=cancel_token):
        kind = item.get("type")
        if kind == "status":
            _emit(run_id, "message.status",
                  {"message_id": message_id, "status": item.get("status"),
                   "streaming": bool(item.get("streaming")),
                   "provider": item.get("provider"),
                   "model": item.get("model"), "phase": "planning"})
        elif kind == "delta":
            _emit(run_id, "message.delta",
                  {"message_id": message_id,
                   "delta_index": item.get("delta_index"),
                   "text": item.get("text") or "", "phase": "planning"})
        elif kind == "final":
            final = item
    if final is None:
        raise RuntimeError("LLM 流式调用未产出 final")
    _emit(run_id, "message.status",
          {"message_id": message_id, "status": "completed",
           "streaming": bool(final.get("streaming")),
           "first_token_latency_ms": final.get("first_token_latency_ms"),
           "phase": "planning"})
    return {"content": final.get("content") or "",
            "tool_calls": final.get("tool_calls") or [],
            "usage": final.get("usage") or {},
            "first_token_latency_ms": final.get("first_token_latency_ms"),
            "streaming": bool(final.get("streaming"))}


def _role_client(role: str):
    """两级模型分工（Freefall planner+decider）：planner 负责计划与
    结论，decider 负责工具选择/动作判断小步。未配置 DECIDER_MODEL
    时 decider 回退规划模型（two_tier_status 诚实标注
    single_model_fallback）；记账沿用既有 usage 口径并带 model_role。"""
    from dataclasses import replace
    from .agents.llm_client import LLMClient
    from .config import llm_config, two_tier_status
    st = two_tier_status()
    model = st["planner_model"] if role == "planner" else st["decider_model"]
    base = llm_config()
    cfg = replace(base, model=model) if model else base
    client = LLMClient(config=cfg)
    client.usage["model_role"] = role
    client.usage["two_tier_mode"] = st["mode"]
    return client


# ---------------------------------------------------------------- decider
# 两级模型分工深化（模式借鉴 walidboulanouar/freefall，MIT；未复制
# 源码，决策见 docs/borrow-list.md 与 docs/codex-workbench-freefall.md）：
# planner 出计划/结论；decider 只答有界类型化问题（predicate 概率 /
# choice 选项 / score 分级，对齐 Freefall decide/base 的 Question/
# Answer 契约），承担工具路由、风险分级、审批分诊三类小步判断。
# 模型 decider 走结构化 JSON（Freefall structured 模式）；回复不可用
# （缺答/错型/越界）失败关闭（MalformedDecision 语义：分诊转人工、
# 风险按高处理）；超时/不可达回退本地启发式（Freefall local 模式：
# 风险词表+词重叠，保守取向）。每次判断落 decider.decision 事件
# （输入摘要/输出/耗时/backend/model_role）可审计。

DECIDER_CLIENT_OVERRIDE = None  # 测试注入 fake decider client


class _DeciderMalformed(ValueError):
    """decider 已回复但不可用：失败关闭，不回退启发式冒充已判断。"""


_RISKY_WORDS = re.compile(
    r"(send|sending|submit|publish|post|delete|deleting|remove|erase|trash|"
    r"buy|purchase|pay|payment|checkout|transfer|password|credential|"
    r"sign[\s-]*in|log[\s-]*in|unsubscribe|refund|"
    r"发送|提交|发布|上架|删除|移除|清空|购买|付款|支付|下单|转账|退款|"
    r"采购|进货|密码|登录|登入|退订|取消订阅|提现|打款)", re.I)
_MILD_WORDS = re.compile(
    r"(save|download|install|accept|allow|share|invite|reply|forward|"
    r"保存|下载|安装|接受|允许|分享|邀请|回复|转发|导出)", re.I)
_EXTERNAL_SEND_TOOLS = (
    "send_dingtalk_card", "send_feishu_card", "send_wecom_message",
    "send_webhook_message")
# 站内可逆草稿类 commit：fast-allow 候选（无站外发送、无资金、草稿可删）
_FAST_ALLOW_TOOLS = ("listing.deliver_draft", "station.write_draft")

_SPEC_BASE_SCORE = {"low": 0.15, "medium": 0.45, "high": 0.8}


def _decider_question(name, kind, instructions, options=None, levels=None):
    return {"name": name, "kind": kind, "instructions": instructions,
            "options": list(options) if options else None,
            "levels": levels}


def _heuristic_answers(questions, text, state=None):
    """本地启发式 decider（Freefall local 映射）：无网络、保守。

    predicate：needs_replan 默认低概率（无视觉证据不臆测计划失效）、
    step_done 中性 0.5、其余按祈使/风险词粗判；choice：选项词与
    文本词重叠打分（平局保序）；score：风险词命中高分、温和词中分。
    """
    state = state or {}
    out = []
    text = text or ""
    for q in questions:
        a = {"name": q["name"], "kind": q["kind"], "backend": "heuristic"}
        if q["kind"] == "predicate":
            if q["name"] == "needs_replan":
                a["probability"] = 0.1
            elif q["name"] == "step_done":
                a["probability"] = float(state.get("step_done_probability", 0.5))
            elif q["name"] == "approval_safe":
                a["probability"] = 0.1 if _RISKY_WORDS.search(text) else 0.8
            else:
                a["probability"] = 0.5
        elif q["kind"] == "choice":
            opts = q.get("options") or []
            descs = state.get("option_descriptions") or {}
            required = set(state.get("required_tools") or [])

            def _tokens(s):
                s = str(s or "").lower()
                toks = set(re.findall(r"[a-z0-9]+", s))
                for run in re.findall(r"[\u4e00-\u9fa5]+", s):
                    toks |= {run[i:i + 2] for i in range(len(run) - 1)}
                    if len(run) == 1:
                        toks.add(run)
                return toks

            words = _tokens(text)
            scores = []
            for o in opts:
                cand_words = _tokens(f"{o} {descs.get(o, '')}")
                score = len(words & cand_words)
                if o in required:
                    score += 10  # 必需证据工具优先（补缺口口径）
                scores.append(score)
            best = max(range(len(opts)), key=lambda i: (scores[i], -i)) if opts else 0
            a["choice"] = opts[best] if opts else None
            total = sum(scores) or 1
            a["probabilities"] = {o: round(s / total, 4)
                                  for o, s in zip(opts, scores)}
        else:
            levels = q.get("levels") or 5
            if _RISKY_WORDS.search(text):
                frac = 0.9
            elif _MILD_WORDS.search(text):
                frac = 0.45
            else:
                frac = 0.1
            a["score"] = round(frac * (levels - 1), 3)
        out.append(a)
    return out


def _validate_decider_answers(questions, rows):
    """结构化回复校验（Freefall structured.answers 映射）：答集必须
    完整、类型一致、数值在界内、choice 必须在选项内；任一不合规
    抛 _DeciderMalformed（失败关闭）。"""
    if not isinstance(rows, list):
        raise _DeciderMalformed("decider 回复 answers 不是列表")
    by_name = {}
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("name"), str):
            raise _DeciderMalformed("decider 回复行格式非法")
        by_name[row["name"]] = row
    if len(rows) != len(questions) or set(by_name) != {q["name"] for q in questions}:
        raise _DeciderMalformed("decider 答集不完整或重复")
    out = []
    for q in questions:
        row = by_name[q["name"]]
        if row.get("type", q["kind"]) != q["kind"]:
            raise _DeciderMalformed(f"decider 答案类型不符：{q['name']}")
        a = {"name": q["name"], "kind": q["kind"]}
        if q["kind"] == "predicate":
            v = row.get("probability")
            if type(v) not in (int, float) or not 0 <= float(v) <= 1:
                raise _DeciderMalformed(f"predicate 概率非法：{q['name']}")
            a["probability"] = float(v)
        elif q["kind"] == "choice":
            v = row.get("choice")
            if v not in (q.get("options") or []):
                raise _DeciderMalformed(f"choice 不在选项内：{q['name']}")
            a["choice"] = v
            probs = row.get("probabilities")
            if isinstance(probs, dict):
                a["probabilities"] = {str(k): float(p) for k, p in probs.items()
                                      if type(p) in (int, float)}
        else:
            levels = q.get("levels") or 5
            v = row.get("score")
            if type(v) not in (int, float) or not 0 <= float(v) <= levels - 1:
                raise _DeciderMalformed(f"score 越界：{q['name']}")
            a["score"] = float(v)
        out.append(a)
    return out


def _decider_client():
    if DECIDER_CLIENT_OVERRIDE is not None:
        return DECIDER_CLIENT_OVERRIDE
    return _role_client("decider")


def _settle_decider_usage(ctx, client):
    if ctx is None or client is None:
        return
    try:
        ctx.store.settle_budget(ctx.run_id, credits_actual=float(
            client.usage.get("qoder_credits") or 0), usage={
            "calls": client.usage.get("calls", 0),
            "prompt_tokens": client.usage.get("prompt_tokens") or "unavailable",
            "completion_tokens": client.usage.get("completion_tokens") or "unavailable",
            "cost_cny": client.usage.get("cost_cny", 0.0),
            "provider": client.usage.get("provider"),
            "model_role": "decider"})
    except Exception:
        pass


def decide(questions, text="", state=None, run_id=None, step_id=None,
           ctx=None, emit_fn=None, client=None) -> dict:
    """decider 统一入口：模型优先（结构化 JSON），失败分层回退。

    返回 {answers, backend, heuristic, malformed, latency_ms,
    model_role}。malformed=True 时 answers=None（失败关闭，调用方
    转人工/按高风险）；超时/不可达/未启用时 answers 为启发式结果
    且 heuristic=True。每次调用落 decider.decision 事件（run_id 或
    emit_fn 任一可用时）。
    """
    import time as _time
    from .config import decider_enabled, decider_timeout_s
    t0 = _time.perf_counter()
    answers, backend, heuristic, malformed = None, "heuristic", True, False
    note = ""
    use_model = decider_enabled()
    cli = client
    if use_model and cli is None:
        try:
            cli = _decider_client()
        except Exception:
            cli = None
    if use_model and cli is not None and getattr(cli, "enabled", False):
        payload = {"text": str(text or "")[:2000], "state": state or {},
                   "questions": questions}
        prompt = (
            "你是快速决策器。逐个独立评估问题，只输出 JSON "
            '{"answers":[{"name":"...","type":"predicate|choice|score",'
            '"probability":0.0,"choice":"...","score":0.0}]}。'
            "predicate 给 probability(0..1)；choice 给 choice（必须取自 "
            "options 原文）；score 给 score(0..levels-1)。"
            f"输入：{json.dumps(payload, ensure_ascii=False, default=str)[:4000]}")
        try:
            out = cli.chat_json([{"role": "user", "content": prompt}],
                                run_id=run_id)
            _settle_decider_usage(ctx, cli)
            elapsed_ms = (_time.perf_counter() - t0) * 1000
            data = out.get("json") or {}
            if not data and out.get("content"):
                try:
                    data = json.loads(out["content"])
                except Exception:
                    data = {}
            rows = data.get("answers") if isinstance(data, dict) else None
            try:
                answers = _validate_decider_answers(questions, rows)
                backend = f"model:{getattr(cli, 'usage', {}).get('model') or 'decider'}"
                heuristic = False
                if elapsed_ms > decider_timeout_s() * 1000:
                    # 迟到模型答案丢弃（Freefall wait_for 超时语义）：
                    # 同步调用无法抢占，决策层以启发式为准并标注。
                    answers = _heuristic_answers(questions, text, state)
                    backend, heuristic = "heuristic", True
                    note = "decider_timeout_late_answer_discarded"
            except _DeciderMalformed as e:
                answers, malformed = None, True
                backend = "model_malformed"
                note = str(e)[:200]
        except Exception as e:
            answers = _heuristic_answers(questions, text, state)
            backend, heuristic = "heuristic", True
            note = f"decider_unreachable:{type(e).__name__}"
    else:
        answers = _heuristic_answers(questions, text, state)
        note = "decider_model_not_enabled"
    latency_ms = int((_time.perf_counter() - t0) * 1000)
    result = {"answers": answers, "backend": backend,
              "heuristic": heuristic, "malformed": malformed,
              "latency_ms": latency_ms, "model_role": "decider",
              "note": note}
    event_payload = {
        "questions": [{"name": q["name"], "kind": q["kind"],
                       "options": q.get("options")} for q in questions],
        "input_summary": str(text or "")[:300],
        "answers": answers, "backend": backend,
        "heuristic": heuristic, "malformed": malformed,
        "latency_ms": latency_ms, "model_role": "decider",
        "note": note}
    try:
        if emit_fn is not None:
            emit_fn("decider.decision", event_payload, step_id=step_id)
        elif run_id:
            _emit(run_id, "decider.decision", event_payload, step_id=step_id,
                  agent_role="Decider")
    except Exception:
        pass
    return result


def _answer_of(result: dict, name: str):
    for a in result.get("answers") or []:
        if a.get("name") == name:
            return a
    return None


def _tool_spec_of(tool: str):
    try:
        from .tools_robust import get_spec
        return get_spec(tool)
    except Exception:
        return None


def _decider_pick(run: dict, step, remaining_tools: list, ctx) -> str:
    """decider 工具路由：多候选时以 choice 问题选下一个工具。

    模型 decider 可用时由快速模型选；未启用/不可达时启发式按
    步骤期望产出与工具描述词重叠打分（平局保序，不假装模型决策）；
    回复不可用（malformed）失败关闭回退确定性顺序。每次判断落
    decider.decision 事件。"""
    if not remaining_tools:
        return ""
    if len(remaining_tools) == 1:
        return remaining_tools[0]
    run_id = (ctx.run_id if ctx is not None
              else (run or {}).get("id") or (run or {}).get("run_id"))
    descs = {}
    for t in remaining_tools:
        spec = _tool_spec_of(t)
        descs[t] = getattr(spec, "description", "") or ""
    evidence_n = len(getattr(ctx, "evidence_local", []) or [])
    text = (f"步骤：{getattr(step, 'title', '')}；期望产出："
            f"{getattr(step, 'expected_output', '')}；必需证据："
            f"{getattr(step, 'required_evidence', [])}；已有证据数：{evidence_n}；"
            f"候选工具：{'、'.join(remaining_tools)}")
    q = _decider_question(
        "tool_route", "choice",
        "从候选工具中选下一个最该执行的工具（优先补必需证据缺口）",
        options=remaining_tools)
    result = decide([q], text=text,
                    state={"option_descriptions": descs,
                           "required_tools": list(
                               getattr(step, "required_evidence", []) or [])},
                    run_id=run_id,
                    step_id=getattr(step, "step_id", None), ctx=ctx)
    if result["malformed"]:
        return remaining_tools[0]
    a = _answer_of(result, "tool_route") or {}
    pick = a.get("choice")
    return pick if pick in remaining_tools else remaining_tools[0]


def decider_risk_grade(tool: str, args: dict = None, step=None,
                       run: dict = None, ctx=None, run_id=None,
                       step_id=None, emit_fn=None) -> dict:
    """decider 风险分级：动作风险 low/med/high 决定审批强度。

    组合口径（Freefall safety gate 映射）：工具规格基线分 + 目标
    风险词地板（floor：发送/删除/付款/上架等词命中不论模型分多低
    都按高风险）+ decider score 问题分；文本 decider 看不到页面
    目标，故取 max(decider 分, 启发式分)。回复不可用失败关闭按
    高风险。审批强度：low=标准审批，med=标准审批+预览必备，
    high=增强审批（会话授权不自动放行、预览+人工确认）。
    """
    from .config import decider_risk_thresholds
    args = args or {}
    spec = _tool_spec_of(tool)
    side_effect = getattr(spec, "side_effect", "read")
    spec_risk = getattr(spec, "risk_level", "low") or "low"
    base = _SPEC_BASE_SCORE.get(spec_risk, 0.15)
    if side_effect == "read":
        base = min(base, 0.15)
    elif side_effect == "draft":
        base = min(max(base, 0.2), 0.45)
    desc = getattr(spec, "description", "") or ""
    try:
        from .agent_events import summarize_args
        args_text = summarize_args(args)
    except Exception:
        args_text = ""
    action_text = f"{tool} {desc} {args_text}"
    # 风险词地板只扫目标与参数（工具名+参数摘要），不扫工具描述
    # 样板文（如「不自动上架」含上架二字）——Freefall floor 同理
    # 只读目标元素名，不读动作说明。
    floor_text = f"{tool} {args_text}"
    reasons = [f"工具规格风险 {spec_risk}（side_effect={side_effect}）基线 {base:.2f}"]
    floor = 0.0
    if _RISKY_WORDS.search(floor_text):
        floor = 0.85
        reasons.append("目标/参数命中风险词地板（发送/删除/付款/上架类不可逆动作）")
    if tool in _EXTERNAL_SEND_TOOLS:
        floor = max(floor, 0.75)
        reasons.append("站外发送工具：发出即不可撤回")
    q = _decider_question(
        "risk", "score",
        "该动作现在执行是否不可逆且高风险？仅发送消息/删除/付款购买/"
        "输入凭证/上架发布为高；其余（打开/导航/填普通字段/存草稿）为低",
        levels=5)
    result = decide([q], text=f"拟执行动作：{action_text}"[:2000],
                    run_id=run_id or (ctx.run_id if ctx is not None else None),
                    step_id=step_id or getattr(step, "step_id", None),
                    ctx=ctx, emit_fn=emit_fn)
    th = decider_risk_thresholds()
    if result["malformed"]:
        return {"level": "high", "score": None, "backend": result["backend"],
                "heuristic": result["heuristic"], "malformed": True,
                "approval_strength": "enhanced",
                "reasons": reasons + ["decider 回复不可用，失败关闭按高风险处理"]}
    a = _answer_of(result, "risk") or {}
    heuristic_score = float(
        (_heuristic_answers([q], floor_text)[0].get("score") or 0)) / 4.0
    # 启发式后端时 decider 分与启发式分同源：以地板文本口径为准，
    # 避免工具描述样板文污染关键词分；模型后端保留模型语义分。
    decider_score = heuristic_score if result["heuristic"] else \
        float(a.get("score") or 0) / 4.0
    score = max(base, floor, decider_score, heuristic_score)
    score = round(min(score, 1.0), 3)
    if floor:
        reasons.append(f"风险词地板 {floor:.2f} 生效（低分不覆盖地板）")
    reasons.append(f"decider 分 {decider_score:.2f}（backend={result['backend']}）")
    level = "high" if score >= th["high"] else "med" if score >= th["med"] else "low"
    strength = {"low": "standard", "med": "standard_with_preview",
                "high": "enhanced"}[level]
    return {"level": level, "score": score, "backend": result["backend"],
            "heuristic": result["heuristic"], "malformed": False,
            "approval_strength": strength, "reasons": reasons}


def _decider_fast_allow_for_run(run: dict) -> bool:
    from .config import decider_fast_allow_enabled
    if decider_fast_allow_enabled():
        return True
    ctx = _context(run or {})
    return ctx.get("decider_fast_allow") is True


def decider_approval_triage(pending: dict, run: dict, ctx, grade: dict) -> dict:
    """审批分诊：明显危险快速拒绝、明显安全快速判定、中间地带人工。

    - fast_deny：动作违反 run 约束（禁止动作/不允许站外发送/不
      允许采购/不允许上架）——安全侧自动拒绝，不占用人工；
    - fast_allow：低风险站内可逆草稿且商家已开启 fast-allow
      （全局开关或 run 级 opt-in）——建审批留审计后直接执行；
    - fast_track：低风险但未开启 fast-allow——审批卡带 decider
      快速判定与预览，人工一键确认（会话授权路径不变）；
    - needs_human：中/高风险或 decider 不可用——人工审批，
      高风险同时禁用会话授权自动放行。
    """
    constraints = _constraints(run or {})
    targets = pending.get("targets") or []
    tools = [str(t.get("tool") or "") for t in targets if isinstance(t, dict)]
    action_text = json.dumps(pending, ensure_ascii=False, default=str)
    deny_reasons = []
    for forb in constraints.get("forbidden_actions") or []:
        if forb and str(forb) in action_text:
            deny_reasons.append(f"命中 run 禁止动作：{forb}")
    if not constraints.get("allow_external_send") and any(
            t in _EXTERNAL_SEND_TOOLS for t in tools):
        deny_reasons.append("run 约束不允许站外发送")
    if not constraints.get("allow_purchase") and re.search(
            r"(采购|进货|下单|付款|支付|\bpurchase\b|\bcheckout\b|\bpay\b|\bpayment\b)",
            action_text, re.I):
        deny_reasons.append("run 约束不允许采购/付款")
    if not constraints.get("allow_listing") and re.search(
            r"(上架|发布商品|publish|listing\.publish)", action_text, re.I):
        # listing.deliver_draft 只是草稿交付（不自动上架），不算上架发布
        if not all(t == "listing.deliver_draft" for t in tools if t):
            deny_reasons.append("run 约束不允许上架发布")
    if deny_reasons:
        return {"verdict": "fast_deny", "reasons": deny_reasons,
                "grade": grade}
    level = (grade or {}).get("level", "med")
    if level == "low" and tools and all(t in _FAST_ALLOW_TOOLS for t in tools):
        if _decider_fast_allow_for_run(run):
            return {"verdict": "fast_allow",
                    "reasons": ["低风险站内可逆草稿且商家已开启 decider fast-allow"],
                    "grade": grade}
        return {"verdict": "fast_track",
                "reasons": ["低风险站内草稿：decider 快速判定安全，人工一键确认"],
                "grade": grade}
    if level == "low":
        return {"verdict": "fast_track",
                "reasons": ["decider 判定低风险：快速通道标注，仍经人工确认"],
                "grade": grade}
    return {"verdict": "needs_human",
            "reasons": [f"风险等级 {level}：中间/高风险地带由人工审批"],
            "grade": grade}


# ---------------------------------------------------------------- dry-run 预览

_WRITE_ROLLBACK = {
    "orders.create_anomaly_ticket": "站内工单可关闭/作废：经工单回执在售后工单页关闭，不影响订单本身",
    "support.create_ticket": "站内客服工单可关闭：经工单回执关闭，不对外发送",
    "listing.deliver_draft": "草稿交付可撤回：商家确认前不自动上架，撤回后草稿回编辑态",
    "station.write_draft": "站内草稿可删除/覆盖：经草稿版本回滚，不对外发布",
    "browser.click": "点击无自动回滚：执行后回读页面状态，误点经商家后台人工撤销/对账",
    "browser.fill": "填值未提交前可清空重填；页面自动保存时须在商家后台人工改回",
    "browser.loop": "逐步回读确认；已执行步无自动回滚，误操作经商家后台人工撤销/对账",
}
_EXTERNAL_SEND_ROLLBACK = "站外消息发出不可撤回：只能再发更正消息，发送前须人工确认内容"


def build_write_preview(tool: str, args: dict = None, grade: dict = None,
                        resource_ref: str = "") -> dict:
    """写动作 dry-run 预览（全工具通用）：将执行什么+预期效果+
    影响范围+回滚方式。零副作用：只读规格与参数摘要，不执行工具、
    不落 tool_executions。参数经 summarize_args 脱敏（敏感键剔除、
    长值截断）；浏览器 fill 只记长度不记明文。"""
    args = args or {}
    spec = _tool_spec_of(tool)
    side_effect = getattr(spec, "side_effect", "commit")
    desc = getattr(spec, "description", "") or tool
    try:
        from .agent_events import summarize_args
        args_summary = summarize_args(args)
    except Exception:
        args_summary = ""
    if tool == "browser.fill":
        args_summary = f"ref={args.get('ref', '')}，值长度 {len(str(args.get('value') or ''))}（明文不入预览）"
    if tool in _EXTERNAL_SEND_TOOLS:
        impact = "站外渠道（钉钉/飞书/企微/Webhook 群成员可见），发出即不可撤回"
        rollback = _EXTERNAL_SEND_ROLLBACK
    elif tool.startswith("browser."):
        impact = "商家授权白名单域名内页面元素，不涉及站外发送与资金动作"
        rollback = _WRITE_ROLLBACK.get(tool, "无自动回滚：执行后经回执人工核对")
    elif resource_ref:
        impact = f"站内资源 {resource_ref}（单商家站内数据，不对外发布）"
        rollback = _WRITE_ROLLBACK.get(tool, "站内写可经业务回执撤销/关闭")
    else:
        impact = "单商家站内数据（不对外发布、不涉及资金）"
        rollback = _WRITE_ROLLBACK.get(tool, "无自动回滚：执行后经业务回执人工撤销/对账")
    return {
        "dry_run": True, "executed": False, "tool": tool,
        "side_effect": side_effect,
        "action_description": f"调用 {tool}：{desc}；参数 {args_summary}",
        "args_summary": args_summary,
        "args_keys": sorted(args.keys()),
        "expected_effect": f"执行 {tool} 并回读回执（external_ref/业务深链）落证据",
        "impact_scope": impact,
        "rollback": rollback,
        "risk_grade": grade,
        "plan": [f"1. 以参数（{args_summary}）调用 {tool}",
                 "2. 回读执行回执并落证据",
                 f"3. 如需撤销：{rollback}"],
    }


def _pending_grade_and_preview(pending: dict, run: dict, ctx):
    """待批动作的 decider 分级+预览：逐 target 分级取最高，预览逐
    target 产出（审批前先出预览，批准后才执行）。"""
    targets = pending.get("targets") or []
    grades, previews = [], []
    for t in targets:
        if not isinstance(t, dict) or not t.get("tool"):
            continue
        g = decider_risk_grade(
            t["tool"], t.get("args") or {}, run=run, ctx=ctx,
            step_id=pending.get("step_id"))
        grades.append(g)
        previews.append(build_write_preview(
            t["tool"], t.get("args") or {}, grade=g,
            resource_ref=pending.get("resource_ref", "")))
    if not grades:
        g = decider_risk_grade(str(pending.get("action") or "commit"),
                               {}, run=run, ctx=ctx,
                               step_id=pending.get("step_id"))
        grades = [g]
        previews = [build_write_preview(
            str(pending.get("action") or "commit"), {}, grade=g,
            resource_ref=pending.get("resource_ref", ""))]
    order = {"low": 0, "med": 1, "high": 2}
    grade = max(grades, key=lambda g: order.get(g["level"], 1))
    preview = {"dry_run": True, "executed": False,
               "action": pending.get("action"),
               "targets": targets, "previews": previews,
               "risk_grade": grade,
               "expected_effect": "批准后按预览逐项真实执行并回读回执",
               "impact_scope": "；".join(p["impact_scope"] for p in previews),
               "rollback": "；".join(p["rollback"] for p in previews)}
    return grade, preview


def _llm_plan(run: dict, store) -> Plan:
    """LLM 结构化规划：流式取文本 → JSON → Plan 校验，失败修复 1 次。"""
    client = _role_client("planner")
    if not client.enabled:
        raise RuntimeError("LLM 未配置")
    run_id = run.get("id") or run.get("run_id")
    from . import agent_cancel
    cancel_token = agent_cancel.get_run_token(run_id)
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
        streamed = emit_llm_stream(run_id, client, messages,
                                   cancel_token=cancel_token)
        out = {"content": streamed["content"],
               "tool_calls": streamed["tool_calls"]}
        if streamed["tool_calls"]:
            data = {}
        else:
            data = client._parse_json_text(streamed["content"])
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
            "provider": client.usage.get("provider"),
            "model_role": "planner"})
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


def _inject_thread_history(plan: Plan, run: dict) -> Plan:
    """新轮次计划上下文注入上一轮结论/成果引用（可追溯，不冒充本轮证据）。"""
    ctx = _context(run)
    history = ctx.get("thread_history")
    if not history:
        snap = _as_dict(run.get("config_snapshot"))
        history = (_as_dict(snap.get("thread_context")) or {}).get("history")
    if history:
        scope = dict(plan.scope or {})
        scope["thread_history"] = history
        scope["inherited_artifact_ids"] = ctx.get(
            "inherited_artifact_ids") or [
                ref.get("artifact_id") for h in history
                for ref in (h.get("artifact_refs") or [])]
        plan.scope = scope
    return plan


def _tag_plan_chain(plan: Plan, mode: str, rationale: str) -> Plan:
    """给计划打真实链路标记：执行模式与理由摘要（plan.created 契约）。

    规则路径明示 execution_mode=rule 与其确定性策略，不伪装 LLM 思考。
    """
    scope = dict(plan.scope or {})
    scope["execution_mode"] = mode
    scope["plan_rationale"] = rationale
    plan.scope = scope
    return plan


_RULE_RATIONALE = {
    "A": "确定性规则计划（闭环 A 巡检模板，非 LLM 推理）：订单异常扫描→"
         "库存缺口扫描→约束审查→处置草稿，commit 动作经审批后执行",
    "B": "确定性规则计划（闭环 B 选品模板，非 LLM 推理）：选品证据研究→"
         "利润测算→go/no-go 结论，证据不足时等待补充而非假成功",
    "generic": "确定性规则计划（通用只读模板，非 LLM 推理）：只读证据收集→"
               "带证据引用的结论汇总",
}


def build_plan(run: dict) -> Plan:
    """构建计划：LLM 优先，失败/无 LLM 时确定性规则计划。

    llm_only 约束下 LLM 失败 → clarifications 等待用户决定（不静默
    用规则结论冒充 LLM 规划）。取消信号不降级为规则计划。
    """
    store = _store()
    try:
        plan = _llm_plan(run, store)
        errors = validate_plan(plan, run, _user_task_tools(run),
                               _authorized_resources(run))
        if errors:
            raise RuntimeError("LLM 计划未通过授权校验：" + "；".join(errors[:3]))
        plan = _tag_plan_chain(
            plan, "llm",
            "LLM 结构化规划并通过服务端授权校验；执行中逐工具取证、"
            "步末反思与 Critic 门禁后才出结论")
        return _inject_thread_history(_merge_supplemented(plan, run), run)
    except _CancelRequested:
        raise
    except Exception as e:
        from .agents.llm_client import LLMCancelled
        if isinstance(e, LLMCancelled):
            raise _CancelRequested() from e
        if _constraints(run).get("llm_only"):
            plan = _rule_plan(run)
            plan.clarifications = [f"LLM 规划失败（{str(e)[:120]}），"
                                   "已按 llm_only 约束等待你的决定：重试 LLM 或允许规则计划"]
            plan = _tag_plan_chain(
                plan, "rule",
                "LLM 规划失败且 llm_only 约束生效：仅生成规则计划草案"
                "等待用户决定，不冒充 LLM 规划结论")
            return _inject_thread_history(plan, run)
        plan = _cap_allocations(_rule_plan(run), run)
        plan = _tag_plan_chain(
            plan, "rule",
            _RULE_RATIONALE.get((plan.scope or {}).get("loop"), _RULE_RATIONALE["generic"]))
        return _inject_thread_history(
            _merge_supplemented(plan, run), run)


def _authorized_resources(run: dict) -> set:
    ctx = _context(run)
    ids = {str(x) for x in (ctx.get("resource_ids") or [])}
    if ctx.get("shop_id"):
        ids.add(str(ctx["shop_id"]))
    # 受权查询结果填充点：执行前查询（订单/库存 ID）在 ctx 动态扩展
    return ids


# ---------------------------------------------------------------- 真实链路摘要

def _summarize_tool_value(value) -> str:
    """工具结果结构摘要（计数/键名），替代裸 str(value) 截断。"""
    if isinstance(value, dict):
        parts = []
        for k in sorted(value)[:6]:
            v = value[k]
            if isinstance(v, (list, tuple)):
                parts.append(f"{k}×{len(v)}")
            elif isinstance(v, dict):
                parts.append(f"{k}{{…}}")
            elif isinstance(v, (int, float, bool)) or v is None:
                parts.append(f"{k}={v}")
            else:
                parts.append(f"{k}={str(v)[:30]}")
        return "，".join(parts)[:200] or "（空结果）"
    if isinstance(value, (list, tuple)):
        return f"列表×{len(value)}"
    return str(value)[:200]


def _tool_evidence_summary(tool, res) -> dict:
    """tool.completed 证据摘要：本工具产出规模（证据落点在 add_evidence）。"""
    if not res.ok:
        return {"count": 0, "items": [], "sources": [],
                "note": "工具失败，无证据产出"}
    v = res.value
    count = 0
    if isinstance(v, dict):
        for k in ("items", "anomalies", "candidates", "products", "hotspots"):
            if isinstance(v.get(k), list):
                count = len(v[k])
                break
        else:
            count = 1 if v else 0
    elif isinstance(v, (list, tuple)):
        count = len(v)
    return {"count": count, "items": [], "sources": [tool],
            "note": "证据条目经 evidence.added 事件逐条落点"}


def _independent_sources(ctx, plan) -> list:
    """监督器口径独立来源：非演示证据的 distinct source。

    case_precedent 须交叉验证不计入；用户补充价/成本（user_provided）
    为真实商家数据、明示口径后计入（方案 §8.2）。
    """
    sources = sorted({str(e.get("source")) for e in ctx.evidence_local
                      if e.get("source") and not e.get("is_demo")
                      and e.get("source") != "case_precedent"})
    sel = ((plan.scope or {}).get("selection") or {}) if plan else {}
    if sel.get("cost_cny") is not None or sel.get("price_cny") is not None:
        if "user_provided" not in sources:
            sources.append("user_provided")
    return sorted(sources)


# ---------------------------------------------------------------- 执行上下文

class _Ctx:
    """步骤执行上下文：事件/预算/checkpoint/暂停取消/证据/产物统一收口。"""

    def __init__(self, run, plan, checkpoint):
        self.store = _store()
        self.run = run
        self.run_id = run.get("id") or run.get("run_id")
        self.plan = plan
        self.constraints = _constraints(run)
        self.dry_run = _run_dry_run(run)
        self.authorized_tools = _user_task_tools(run)
        self.authorized_resources = _authorized_resources(run)
        self.completed_steps = list(checkpoint.get("completed_steps") or [])
        self.step_cache = checkpoint.get("step_cache") or {}
        self._current = None
        self._skipping = False
        self.evidence_local = []
        # 恢复路径：已完成步骤的证据从底座回填账本（否则 Critic 在
        # 恢复运行上看到空证据、误拦截结论）。底座无 list_evidence
        # 时回退其 evidence 列表属性（测试替身同口径）。
        try:
            _rows = []
            _list_ev = getattr(self.store, "list_evidence", None)
            if callable(_list_ev):
                _rows = _list_ev(self.run_id) or []
            elif isinstance(getattr(self.store, "evidence", None), list):
                _rows = [e for e in self.store.evidence
                         if e.get("run_id") == self.run_id]
            for _r in _rows:
                if isinstance(_r, dict):
                    self.evidence_local.append(
                        {"id": _r.get("id") or _r.get("evidence_id"), **_r})
        except Exception:
            pass
        self.artifacts_local = []
        # 协作式取消令牌树：run 根 → step 子 → tool 子
        from . import agent_cancel
        self.cancel_token = agent_cancel.ensure_run_token(self.run_id)
        self._step_token = None
        # Esc/停止端到端：run 取消即中断本运行用过的浏览器会话
        # （Freefall Esc 全停映射），在途浏览器动作下一次复检即停。
        self.browser_sessions = set()

        def _interrupt_browser(_reason=""):
            try:
                from . import browser_tools as _bt
                for _sid in list(self.browser_sessions):
                    _bt.request_interrupt(_sid)
            except Exception:
                pass
        self._interrupt_browser = _interrupt_browser
        self.cancel_token.on_cancel(_interrupt_browser)
        self.steer_notes = list(checkpoint.get("steer_notes") or [])

    # -- checkpoint --
    def _save_checkpoint(self):
        self.store.save_checkpoint(self.run_id, "step_done", {
            "completed_steps": self.completed_steps,
            "step_cache": self.step_cache,
            "plan_version": self.plan.plan_version})

    def _check_control(self):
        # 以本运行绑定的 store 为准（真实 store 与测试替身同口径）；
        # agent_controls.check_control 的终态语义在此等价实现，避免
        # 跨 store 读取导致误判。取消令牌为内存快路径，store 标志兜底。
        if self.cancel_token.is_cancelled():
            raise _CancelRequested()
        if self.store.is_cancel_requested(self.run_id):
            self.cancel_token.cancel("cancel_requested")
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
        self._step_token = self.cancel_token.child(f"step:{step_id}")
        self._apply_steers_at_boundary(step_id)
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

    def _apply_steers_at_boundary(self, step_id):
        """Steer 边界注入：工具调用前把待应用转向消息注入计划上下文。

        applied 后 plan.scope.steer_messages 与商家参数（成本/售价）
        同步更新，后续步骤与重规划均可读；steer.applied 事件由
        store 同事务落库（带 latency_ms）。
        """
        apply_fn = getattr(self.store, "apply_pending_steers", None)
        if not callable(apply_fn):
            return []
        try:
            applied = apply_fn(self.run_id, boundary="step_start",
                               step_id=step_id)
        except Exception:
            return []
        if not applied:
            return []
        for s in applied:
            self.steer_notes.append({
                "steer_id": s.get("steer_id"), "message": s.get("message"),
                "applied_step_id": step_id,
                "latency_ms": s.get("latency_ms")})
        scope = dict(self.plan.scope or {})
        scope["steer_messages"] = [
            {"steer_id": n["steer_id"], "message": n["message"]}
            for n in self.steer_notes]
        self.plan.scope = scope
        # 转向消息中的商家参数吸收进后续步骤口径
        run = self.store.get_run(self.run_id) or self.run
        params = _parse_supplemented_params(run)
        if params:
            sel = dict(scope.get("selection") or {})
            for k, v in params.items():
                sel[k] = v
            scope["selection"] = sel
            self.plan.scope = scope
        self.store.save_checkpoint(self.run_id, "step_done", {
            "completed_steps": self.completed_steps,
            "step_cache": self.step_cache,
            "plan_version": self.plan.plan_version,
            "steer_notes": self.steer_notes})
        return applied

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
        # 真实链路：步末反思——以当前证据账本裁决本步缺口与下一步
        # （确定性计算，执行摘要而非伪造思维链）。
        step = next((s for s in self.plan.steps
                     if s.step_id == step_id), None)
        present = sorted({str(e.get("domain") or e.get("source"))
                          for e in self.evidence_local if e.get("source")})
        ev_sources = {str(e.get("source")) for e in self.evidence_local}
        missing_req = [t for t in ((step.required_evidence if step else [])
                                   or []) if t not in ev_sources]
        sources = _independent_sources(self, self.plan)
        _emit(self.run_id, "reflection.round",
              {"round": len(self.completed_steps), "phase": "step_end",
               "step_id": step_id, "present_kinds": present,
               "missing_kinds": missing_req,
               "sufficient": not missing_req and len(sources) >= 2,
               "note": (f"步末证据 {len(self.evidence_local)} 条，独立来源 "
                        f"{len(sources)} 个"
                        + (f"，本步必需证据未齐：{'、'.join(missing_req)}"
                           if missing_req else "")),
               "decision": "gap_noted" if missing_req else "continue",
               "independent_source_count": len(sources),
               "independent_sources": sources,
               "evidence_count": len(self.evidence_local),
               "execution_mode": (self.plan.scope or {}).get(
                   "execution_mode", "rule")},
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
        # dry-run 贯通（Freefall 安全门）：任何 commit 写动作先出预览
        # （将执行什么+预期效果+影响范围+回滚方式），不进执行网关——
        # tool_executions/tickets 计数零变化。
        if self.dry_run:
            try:
                from .tools_robust import get_spec as _get_spec
                _se = _get_spec(tool).side_effect
            except Exception:
                _se = "read"
            if _se == "commit":
                from .tools_robust import ToolResult as _TR
                grade = decider_risk_grade(tool, args, run=self.run,
                                           ctx=self, step_id=step_id)
                preview = build_write_preview(tool, args, grade=grade)
                self.create_artifact(step_id, "dry_run_preview", preview, [])
                _emit(self.run_id, "tool.completed",
                      {"tool": tool, "tool_call_id": key, "status": "succeeded",
                       "dry_run": True, "duration_ms": 0,
                       "evidence_summary": {"count": 0, "items": [],
                                            "sources": []},
                       "summary": "dry-run 预览（未执行）",
                       "risk_grade": grade},
                      step_id=step_id, agent_role=agent)
                return _TR(ok=True, tool=tool, agent=agent, value=preview,
                           status="succeeded")
        # 浏览器工具注入 dry_run；run/tool_call 关联在证据落点时补齐
        # （run_id 与网关参数同名，不可经工具参数注入）
        if tool.startswith("browser."):
            args.setdefault("dry_run", self.dry_run)
            self.browser_sessions.add(str(args.get("session_id") or "default"))
        self._check_control()
        self._reserve(tool_calls=1)
        from .agent_events import summarize_args
        _emit(self.run_id, "tool.started",
              {"tool": tool, "tool_call_id": key,
               "args_summary": summarize_args(args),
               "args_keys": sorted(args.keys()),
               "execution_mode": (self.plan.scope or {}).get(
                   "execution_mode", "rule")},
              step_id=step_id, agent_role=agent)
        res = self._execute_tool_cancellable(
            step_id, tool, key, agent, approved, args)
        # 浏览器截图证据落 evidence（关联 run/tool_call）；帧引用
        # （frame_seq+sha256 哈希链）随 tool.progress/tool.completed
        # 事件流出，前端可按帧序回放观察→动作→再观察。
        _frames = []
        if res.ok and tool.startswith("browser.") and isinstance(res.value, dict):
            _frames = res.value.get("frames") or []
            for ev in res.value.get("evidence") or []:
                try:
                    self.add_evidence(step_id, {
                        "source": tool, "domain": "browser",
                        "resource_ref": ev.get("path", ""),
                        "fetched_at": None,
                        "content_hash": ev.get("sha256", ""),
                        "is_demo": False,
                        "quality_scope": "浏览器截图取证（白名单页面）",
                        "summary": f"{tool} {ev.get('phase', '')} 帧"
                                   f"#{ev.get('frame_seq')} "
                                   f"sha256={str(ev.get('sha256', ''))[:12]}",
                        "payload": {**ev, "run_id": self.run_id,
                                    "tool_call_id": key}})
                except Exception:
                    pass
            if _frames:
                _emit(self.run_id, "tool.progress",
                      {"tool": tool, "tool_call_id": key,
                       "phase": "frames_captured", "frames": _frames,
                       "frame_count": len(_frames)},
                      step_id=step_id, agent_role=agent)
        etype = ("tool.completed" if res.ok else
                 "tool.outcome_unknown" if res.status == "unknown" else "tool.failed")
        _emit(self.run_id, etype,
              {"tool": tool, "tool_call_id": key, "status": res.status,
               "summary": (_summarize_tool_value(res.value) if res.ok
                           else res.error),
               "evidence_summary": _tool_evidence_summary(tool, res),
               "frames": _frames,
               "deduped": res.deduped, "duration_ms": res.duration_ms,
               "execution_mode": (self.plan.scope or {}).get(
                   "execution_mode", "rule")},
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

    def _execute_tool_cancellable(self, step_id, tool, key, agent, approved,
                                  args):
        """取消令牌沿工具调用传播：工具在子线程执行，主线轮询令牌。

        - 取消到达：在途工具收到取消信号后主线立即收场（不等其返回）；
          commit 类在途写记 tool_executions=unknown 待对账，绝不重发；
        - 工具迟到返回：结果丢弃（不入缓存/证据/产物），不触发写动作；
        - 正常返回且未取消：与同步执行同口径返回 ToolResult。
        """
        import threading as _threading
        from .tools_robust import execute_tool, get_spec
        parent = self._step_token or self.cancel_token
        tool_token = parent.child(f"tool:{tool}")
        try:
            spec = get_spec(tool)
            side_effect = getattr(spec, "side_effect", "read")
        except Exception:
            side_effect = "read"
        outcome: dict = {}

        def _run_tool():
            try:
                outcome["res"] = execute_tool(
                    tool, agent=agent, run_id=self.run_id,
                    idempotency_key=key, step_id=step_id,
                    authorized_tools=self.authorized_tools,
                    approved=approved, **args)
            except BaseException as e:  # 工具线程异常回传主线
                outcome["error"] = e

        worker = _threading.Thread(
            target=_run_tool, daemon=True,
            name=f"tool-{self.run_id[:8]}-{tool[:24]}")
        worker.start()
        while worker.is_alive():
            if tool_token.is_cancelled() or self.cancel_token.is_cancelled():
                self._discard_late_tool(step_id, tool, key, side_effect,
                                        in_flight=True)
                raise _CancelRequested()
            worker.join(timeout=0.02)
        if "error" in outcome:
            raise outcome["error"]
        # 迟到结果守卫：取消/终态/fencing 不符时只记录不触发写动作。
        # 守卫走本执行线绑定的 store 注入点（self.store），与
        # _check_control 同口径，测试 FakeStore 下不误判终态。
        late = tool_token.is_cancelled() or self.cancel_token.is_cancelled()
        if not late:
            try:
                from .agent_controls import guard_late_result
                late = not guard_late_result(
                    self.run_id, None, step_id, store_override=self.store)
            except Exception:
                late = False
        if late:
            self._discard_late_tool(step_id, tool, key, side_effect,
                                    in_flight=False)
            raise _CancelRequested()
        return outcome["res"]

    def _discard_late_tool(self, step_id, tool, key, side_effect, in_flight):
        """取消后迟到/在途工具收场：commit 记 unknown，只读直接丢弃。

        浏览器工具同时触发会话中断：在途动作下一次复检即停，迟到帧
        不再触发后续写（Esc 端到端）。"""
        if tool.startswith("browser."):
            self._interrupt_browser("tool_cancelled")
        if side_effect == "commit":
            try:
                row = self.store.get_tool_execution(key)
                if row and row.get("status") in ("running", "pending"):
                    self.store.finish_tool_execution(
                        key, "unknown",
                        result={"outcome": "unknown",
                                "reason": "cancelled_in_flight",
                                "step_id": step_id})
            except Exception:
                pass
            _emit(self.run_id, "tool.outcome_unknown",
                  {"tool": tool, "tool_call_id": key,
                   "reason": "cancelled_in_flight", "in_flight": in_flight},
                  step_id=step_id)
        _emit(self.run_id, "tool.cancelled",
              {"tool": tool, "tool_call_id": key,
               "side_effect": side_effect, "in_flight": in_flight,
               "late_result_discarded": not in_flight},
              step_id=step_id)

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
                           "summary": str(ev.get("summary") or "")[:200],
                           "domain": ev.get("domain"),
                           "is_demo": bool(ev.get("is_demo")),
                           "quality_scope": ev.get("quality_scope")})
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
        remaining = list(step.allowed_tools)
        _failed_tools = []
        while remaining:
            # decider 小步：选下一个工具（未配置 decider 时确定性顺序）
            tool = _decider_pick(run, step, remaining, ctx)
            remaining.remove(tool)
            if _failed_tools:
                # 真实链路：前一工具失败/无证据 → 本次调用为补查，
                # 关联原缺口（失败工具）明示。
                _emit(ctx.run_id, "requery.started",
                      {"tool": tool, "step_id": step.step_id,
                       "gap": {"failed_tools": list(_failed_tools),
                               "evidence_count": len(ctx.evidence_local)},
                       "origin": {"step_id": step.step_id,
                                  "note": f"工具 {'、'.join(_failed_tools)} "
                                          "未产出证据，改用本工具补查"},
                       "reason": "前序工具失败后补查取证",
                       "execution_mode": (plan.scope or {}).get(
                           "execution_mode", "rule")},
                      step_id=step.step_id, agent_role=step.agent_role)
            res = ctx.call_tool(step.step_id, tool, {}, agent=step.agent_role)
            if not res.ok:
                _failed_tools.append(tool)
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
        res = ctx.call_tool(action["step_id"], t["tool"],
                            dict(t.get("args") or {}),
                            agent="Supervisor", approved=True)
        receipts.append({"tool": t["tool"], "status": res.status,
                         "error": res.error or None})
    art = ctx.create_artifact(action["step_id"], "action_receipt",
                              {"receipts": receipts}, [])
    return {"receipts": receipts, "artifact": art, "result_quality": "partial"}


# ---------------------------------------------------------------- Critic

def _run_critic(run, plan, ctx, result) -> dict:
    """Critic 校验：独立来源硬门 + 引用门禁 + 约束复核。

    真实链路事件：critic.challenge（逐条质疑）→ critic.revision
    （拦截/剥离无据断言等修正动作）→ critic.completed（终审汇总，
    带 missing）→ conclusion.emitted（结论带证据引用；被拦截时
    status=blocked 且 missing 明示缺什么）。禁止瞬间/无据出答案：
    独立来源 <2 或无带引用断言 → 结论停在证据不足。
    """
    from .context import assemble_context, coverage_gate
    mode = (plan.scope or {}).get("execution_mode", "rule")
    valid_ids = {e["id"] for e in ctx.evidence_local if e.get("id")}
    # 断言只认产物自身 evidence_ids（不再以全部证据兜底冒充引用）
    claims, uncited = [], []
    for art in result.get("artifacts") or []:
        refs = [r for r in (art.get("evidence_ids") or []) if r in valid_ids]
        claim = {"text": f"产物 {art.get('kind')}", "evidence_ids": refs,
                 "artifact_id": art.get("id") or art.get("artifact_id")}
        (claims if refs else uncited).append(claim)
    evidence_for_ctx = [{"id": e["id"], "kind": e.get("domain"),
                         "title": e.get("summary", ""), "value": "",
                         "is_demo": e.get("is_demo")} for e in ctx.evidence_local]
    assembled = assemble_context(_instruction(run), evidence_for_ctx,
                                 state={"rounds": len(ctx.completed_steps)})
    gate = coverage_gate(claims + uncited, assembled)
    sources = _independent_sources(ctx, plan)
    challenges = []   # 结构化质疑 {issue_type, severity, detail, ...}
    constraints = _constraints(run)
    if not constraints["allow_external_send"]:
        for art in result.get("artifacts") or []:
            content = art.get("content") or {}
            if isinstance(content, dict) and content.get("external_send"):
                challenges.append({
                    "issue_type": "constraint_violation", "severity": "high",
                    "detail": "产物含对外发送动作，违反 allow_external_send=False",
                    "target_claim": f"产物 {art.get('kind')}",
                    "suggested_evidence": "移除对外发送动作后复评",
                    "resolvable_by_refetch": False})
    if len(sources) < 2:
        challenges.append({
            "issue_type": "evidence_insufficient", "severity": "high",
            "detail": f"独立证据来源仅 {len(sources)} 个"
                      f"（{'、'.join(sources) or '无'}），低于硬门槛 2 个",
            "target_claim": "整体结论",
            "suggested_evidence": "补充独立来源（其他工具/数据源/用户补充参数）后重跑",
            "resolvable_by_refetch": True})
    if not claims:
        challenges.append({
            "issue_type": "evidence_insufficient", "severity": "high",
            "detail": "无带证据引用的结论断言（产物未引用任何证据）",
            "target_claim": "整体结论",
            "suggested_evidence": "先经工具取证并让产物引用证据 id 后复评",
            "resolvable_by_refetch": True})
    revisions = []
    if uncited:
        revisions.append({
            "action": "strip_uncited_claims",
            "detail": f"{len(uncited)} 个产物未引用证据，已剥离为无据产物"
                      "（不计入结论断言）",
            "artifact_ids": [c["artifact_id"] for c in uncited]})
    passed = gate["passed"] and not challenges and bool(claims)
    quality = result.get("result_quality") or "partial"
    missing = []
    if not passed:
        quality = "insufficient_evidence"
        missing = [c["detail"] for c in challenges]
        if not gate["passed"]:
            missing.append(gate["note"])
        missing += [str(m.get("item") or m) + (f"：{m.get('hint') or m.get('import_hint')}"
                                               if isinstance(m, dict) and (m.get("hint") or m.get("import_hint")) else "")
                    for m in (result.get("missing_items") or [])]
        missing = list(dict.fromkeys(missing))
        revisions.append({
            "action": "block_conclusion",
            "detail": "Critic 门禁未通过，结论停在证据不足：" + "；".join(missing)[:300]})
    elif quality == "verified" and uncited:
        quality = "partial"
    cited_union = sorted({r for c in claims for r in c["evidence_ids"]})
    for ch in challenges:
        _emit(ctx.run_id, "critic.challenge", {**ch, "execution_mode": mode},
              agent_role="Critic")
    for rev in revisions:
        _emit(ctx.run_id, "critic.revision", {**rev, "execution_mode": mode},
              agent_role="Critic")
    _emit(ctx.run_id, "critic.completed",
          {"passed": passed, "reasons": missing,
           "citation_coverage": gate["citation_coverage"],
           "citation_coverage_assertive": 1.0 if claims else 0.0,
           "challenge_count": len(challenges),
           "revision_count": len(revisions),
           "challenges": [c["detail"] for c in challenges],
           "independent_source_count": len(sources),
           "independent_sources": sources,
           "evidence_ids": cited_union, "missing": missing,
           "result_quality": quality, "execution_mode": mode},
          agent_role="Critic")
    _status = ("blocked" if not passed else
               "awaiting_approval" if result.get("pending_approval")
               else "concluded")
    _emit(ctx.run_id, "conclusion.emitted",
          {"status": _status, "verdict": quality,
           "execution_mode": mode, "evidence_ids": cited_union,
           "claims": [{"text": c["text"], "evidence_ids": c["evidence_ids"]}
                      for c in claims[:10]],
           "citation_coverage_assertive": 1.0 if claims else 0.0,
           "independent_source_count": len(sources),
           "missing": missing, "result_quality": quality,
           "stop_reason": result.get("stop_reason")},
          agent_role="Critic")
    return {"passed": passed, "quality": quality, "gate": gate,
            "challenges": challenges, "missing": missing,
            "evidence_ids": cited_union,
            "independent_sources": sources}


# ---------------------------------------------------------------- 主入口

def _pending_tool_names(pending: dict) -> list:
    """待批动作涉及的 commit 工具名（targets.tool 优先，动作映射兜底）。"""
    tools = []
    for t in pending.get("targets") or []:
        if isinstance(t, dict) and t.get("tool"):
            tools.append(str(t["tool"]))
    if tools:
        return sorted(set(tools))
    try:
        from .agent_approvals import _action_tool_name
        name = _action_tool_name({"action": pending.get("action"),
                                  "targets": pending.get("targets") or []})
        return [name] if name else []
    except Exception:
        return []


def _try_session_grant_execute(run, pending, approval_id):
    """会话授权自动放行：全部待批 commit 工具被同线程 active 授权
    覆盖时，经审批引擎执行（版本/范围/迟到守卫不变）。

    返回 None 表示未覆盖（走人工审批）；覆盖时返回执行结果 dict。
    read/draft 工具本就自动放行，不在此列。
    """
    store = _store()
    if not hasattr(store, "find_active_grant"):
        return None
    # decider 风险分级：高风险动作增强审批——会话授权不自动放行，
    # 必须人工确认（预览已随审批卡附带）。
    grade = pending.get("risk_grade") or {}
    if grade.get("level") == "high":
        return None
    tools = _pending_tool_names(pending)
    if not tools:
        return None
    thread_id = run.get("thread_id") or run.get("task_id")
    grants = {}
    for tool in tools:
        grant = store.find_active_grant(thread_id, tool)
        if grant is None:
            return None
        grants[tool] = grant
    run_id = run.get("id") or run.get("run_id")
    from . import agent_approvals
    for tool, grant in grants.items():
        _emit(run_id, "session_grant.used",
              {"grant_id": grant["grant_id"], "tool_name": tool,
               "thread_id": thread_id, "approval_id": approval_id,
               "step_id": pending.get("step_id")},
              step_id=pending.get("step_id"))
        store.mark_grant_used(grant["grant_id"])
    out = agent_approvals.approve_and_execute(
        approval_id, run.get("owner_id") or "",
        {"decision": "approve"})
    out["tools"] = tools
    return out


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

def _execute_pending_commit(run, plan, ctx, pending_action) -> dict:
    """批准后执行待批 commit（人工批准恢复与 decider fast-allow 共用）：
    按闭环类型分派，执行回执落 action.receipt 事件。"""
    loop_kind = (plan.scope or {}).get("loop")
    if loop_kind == "A":
        from .agent_loops import execute_anomaly_commit
        out = execute_anomaly_commit(run, plan, ctx, pending_action)
    elif loop_kind == "B":
        from .agent_loops import execute_selection_commit
        out = execute_selection_commit(run, plan, ctx, pending_action)
    else:
        out = _execute_generic_commit(run, plan, ctx, pending_action)
    _emit(ctx.run_id, "action.receipt", {"receipts": out.get("receipts")})
    return out


def execute_run(run_id: str) -> None:
    """协调器入口：规划→执行→Critic→审批/完成（可重入恢复）。

    令牌生命周期与运行绑定：运行进入终态（completed/failed/cancelled）
    后注销取消令牌——注册表中的已取消令牌不得泄漏给同 id 的后续运行
    （register_run 的「不重置已发取消」只服务于取消先于启动的竞态）。
    waiting_approval/paused 等非终态保留令牌，恢复时继续沿用。
    """
    try:
        _execute_run_impl(run_id)
    finally:
        try:
            fresh = _store().get_run(run_id) or {}
            if _status(fresh) in (RunStatus.completed, RunStatus.cancelled,
                                  RunStatus.failed):
                from . import agent_cancel
                agent_cancel.unregister_run(run_id)
        except Exception:
            pass


def _execute_run_impl(run_id: str) -> None:
    store = _store()
    run = store.get_run(run_id)
    if run is None:
        return
    if _status(run) in (RunStatus.completed, RunStatus.cancelled,
                        RunStatus.failed):
        return
    checkpoint = _load_checkpoint(store, run_id)
    _write_model_snapshot(store, run)
    # Steer 规划边界：执行入口先应用待转向消息（重规划点吸收）
    try:
        if hasattr(store, "apply_pending_steers"):
            applied = store.apply_pending_steers(run_id, boundary="planning")
            if applied and not checkpoint.get("pending_action"):
                checkpoint["needs_input"] = checkpoint.get("needs_input") or \
                    "steer_applied"
    except Exception:
        pass

    # 审批恢复：有待执行动作时按审批结论推进
    pending_action = checkpoint.get("pending_action")
    if pending_action and _run_dry_run(run):
        # dry-run 运行永不执行待批动作（防御：标志中途开启也不例外）
        store.save_checkpoint(run_id, "step_done", {
            "completed_steps": checkpoint.get("completed_steps") or [],
            "step_cache": checkpoint.get("step_cache") or {},
            "pending_action": None})
        _complete(run_id, ResultQuality.partial.value,
                  stop_reason="dry_run_preview_only",
                  extra={"dry_run": True})
        return
    if pending_action:
        decision = _approval_decision(store, run, checkpoint)
        if decision == "pending":
            return  # 仍在等待审批
        plan_data = _as_dict(run.get("plan") or run.get("plan_json"))
        plan = Plan.model_validate(plan_data) if plan_data else _rule_plan(run)
        ctx = _Ctx(run, plan, checkpoint)
        if decision == "rejected":
            _emit(run_id, "critic.revision",
                  {"action": "approval_rejected",
                   "detail": "人工审批拒绝，待批动作不执行，结论停在草稿阶段",
                   "execution_mode": (plan.scope or {}).get(
                       "execution_mode", "rule")},
                  agent_role="Critic")
            _complete(run_id, ResultQuality.partial.value,
                      stop_reason="approval_rejected")
            return
        _transition(run_id, RunStatus.running)
        try:
            out = _execute_pending_commit(run, plan, ctx, pending_action)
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
        try:
            plan = build_plan(run)
        except _CancelRequested:
            _transition(run_id, RunStatus.cancelled,
                        event_payload={"note": "规划期收到取消，迟到结果不触发写动作"})
            return
        errors = validate_plan(plan, run, _user_task_tools(run),
                               _authorized_resources(run))
        fresh_run = store.get_run(run_id) or run
        store.set_plan(run_id, plan.model_dump(mode="json"),
                       expected_version=int(fresh_run.get("version") or 1),
                       event_payload={
                           "steps": [s.step_id for s in plan.steps],
                           "step_titles": [s.title for s in plan.steps],
                           "rationale": (plan.scope or {}).get(
                               "plan_rationale", ""),
                           "execution_mode": (plan.scope or {}).get(
                               "execution_mode", "rule"),
                           "success_criteria": list(plan.success_criteria or []),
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
           "rationale": (plan.scope or {}).get("plan_rationale", ""),
           "execution_mode": (plan.scope or {}).get("execution_mode", "rule"),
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
    if pending and not critic["passed"]:
        # Critic 未通过：结论已停在证据不足，待批动作不进入审批
        # （无据结论不得驱动写动作），缺失项明示后完成。
        _complete(run_id, ResultQuality.insufficient_evidence.value,
                  stop_reason="blocked_by_critic",
                  extra={"missing_items": critic.get("missing") or [],
                         "missing": critic.get("missing") or [],
                         "evidence_ids": critic.get("evidence_ids") or []})
        return
    if pending and ctx.dry_run:
        # dry-run：commit 动作只产预览 artifact，不建审批、不执行
        ctx.create_artifact(pending["step_id"], "dry_run_preview",
                            {"dry_run": True, "executed": False,
                             "action": pending.get("action"),
                             "targets": pending.get("targets") or [],
                             "expected_effect": "关闭 dry-run 并批准后真实执行"},
                            [e["id"] for e in ctx.evidence_local])
        _emit(run_id, "action.receipt",
              {"dry_run": True, "receipts": [], "note": "dry-run 预览，未执行"})
        _complete(run_id, quality, stop_reason=result.get("stop_reason"),
                  extra={"dry_run": True,
                         "missing_items": result.get("missing_items") or []})
        return
    if pending:
        # 写动作先出预览再审批（Freefall dry-run 门深化）：decider
        # 风险分级 + dry-run 预览 artifact 先行，批准后才执行；
        # 审批分诊：明显危险快速拒绝、明显安全快速判定、中间地带人工。
        grade, preview = _pending_grade_and_preview(pending, run, ctx)
        triage = decider_approval_triage(pending, run, ctx, grade)
        pending = {**pending, "risk_grade": grade, "triage": triage,
                   "risk_level": {"low": "low", "med": "medium",
                                  "high": "high"}[grade["level"]]}
        preview_art = ctx.create_artifact(
            pending["step_id"], "dry_run_preview",
            {**preview, "triage": triage},
            [e["id"] for e in ctx.evidence_local if e.get("id")])
        pending["preview_artifact_id"] = (preview_art or {}).get("id") or \
            (preview_art or {}).get("artifact_id")
        if triage["verdict"] == "fast_deny":
            _emit(run_id, "critic.revision",
                  {"action": "decider_auto_denied",
                   "detail": "decider 分诊快速拒绝：" + "；".join(triage["reasons"]),
                   "risk_grade": grade, "triage": triage,
                   "execution_mode": (plan.scope or {}).get(
                       "execution_mode", "rule")},
                  agent_role="Decider")
            _complete(run_id, ResultQuality.partial.value,
                      stop_reason="decider_auto_denied",
                      extra={"missing_items": result.get("missing_items") or [],
                             "triage": triage, "risk_grade": grade})
            return
        approval = store.create_approval(
            run_id, pending["step_id"], pending.get("artifact_id"),
            {"action": pending["action"], "targets": pending.get("targets") or [],
             "risk_grade": grade, "triage": triage,
             "approval_strength": grade["approval_strength"],
             "preview_artifact_id": pending.get("preview_artifact_id"),
             "preview": preview},
            pending.get("risk_level", "medium"),
            pending.get("resource_ref", ""), pending.get("resource_version", ""))
        approval_id = (approval or {}).get("id") or (approval or {}).get("approval_id")
        store.save_checkpoint(run_id, "step_done", {
            "completed_steps": ctx.completed_steps,
            "step_cache": ctx.step_cache,
            "pending_action": pending, "approval_id": approval_id})
        if triage["verdict"] == "fast_allow":
            # 明显安全快速判定：审批记录已建（审计），标记批准后经
            # 与人工批准恢复相同的执行路径真实执行。
            try:
                upd = getattr(store, "update_approval", None)
                if callable(upd) and approval_id:
                    upd(approval_id, status="approved",
                        decided_by="decider_fast_path")
            except Exception:
                pass
            _emit(run_id, "approval.decided",
                  {"approval_id": approval_id, "decision": "approve",
                   "actor": "decider_fast_path", "triage": triage,
                   "risk_grade": grade},
                  step_id=pending["step_id"], agent_role="Decider")
            try:
                out = _execute_pending_commit(run, plan, ctx, pending)
                store.save_checkpoint(run_id, "step_done", {
                    "completed_steps": ctx.completed_steps,
                    "step_cache": ctx.step_cache, "pending_action": None})
                _complete(run_id, out.get("result_quality") or quality,
                          extra={"missing_items": result.get("missing_items") or [],
                                 "receipts": out.get("receipts") or [],
                                 "triage": triage, "risk_grade": grade})
            except _PauseRequested:
                _transition(run_id, RunStatus.paused)
            except _CancelRequested:
                _transition(run_id, RunStatus.cancelled)
            except _BudgetExceeded:
                _complete(run_id, ResultQuality.partial.value,
                          stop_reason="budget_exceeded")
            return
        # 两级安全会话授权：同线程 commit 工具授权覆盖全部待批工具时
        # 自动放行（仍建审批记录留审计，session_grant.used 落事件）
        grant_out = _try_session_grant_execute(run, pending, approval_id)
        if grant_out is not None:
            if grant_out.get("ok"):
                _complete(run_id, quality,
                          extra={"missing_items": result.get("missing_items") or [],
                                 "session_grant_tools":
                                     grant_out.get("tools") or [],
                                 "receipts": grant_out.get("receipts") or []})
            elif grant_out.get("execution_status") == "unknown":
                _complete(run_id, ResultQuality.partial.value,
                          stop_reason="execution_unknown",
                          extra={"session_grant_tools":
                                     grant_out.get("tools") or []})
            else:
                _complete(run_id, ResultQuality.partial.value,
                          stop_reason="session_grant_execution_failed",
                          extra={"session_grant_tools":
                                     grant_out.get("tools") or []})
            return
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
              extra={"missing_items": result.get("missing_items") or [],
                     "missing": critic.get("missing") or [],
                     "evidence_ids": critic.get("evidence_ids") or []})


def replan(run_id: str, reason: str, affected_step_ids=None) -> Plan:
    """版本化重规划：只重规划受影响步骤，emit plan.revised（含 diff）。"""
    store = _store()
    run = store.get_run(run_id)
    if run is None:
        raise KeyError(f"run not found: {run_id}")
    # 重规划点即 Steer 边界：先应用待转向消息再吸收进新计划
    try:
        if hasattr(store, "apply_pending_steers"):
            store.apply_pending_steers(run_id, boundary="replan")
    except Exception:
        pass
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
                                  "rationale": f"重规划（{reason}）：受影响步骤"
                                               f" {'、'.join(rerun) or '无'} 重跑，"
                                               "已完成且未受影响步骤保留",
                                  "execution_mode": (new_plan.scope or {}).get(
                                      "execution_mode", "rule"),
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
