"""计划前置校验服务（批 7 D15 前置抽取）。

`agent_supervisor.validate_plan` 的授权交集 / 审批门 / 预算三校验
的唯一实现落点：Supervisor 与 LangGraph 图代码共用本模块同一份
实现，不许再各自复制校验口径。

- 授权交集：步骤工具 ∈ 用户权限 ∩ 任务范围 ∩ 套件 ∩ Agent 白名单，
  且必须为已注册工具；resource_ids ⊆ 受权资源；
- 审批门：commit 步骤必须 approval_required=True；
- 预算：步骤预算分配总和不超 run 预算（三维 credits/steps/tool_calls）。

本模块只依赖 agent_dto 与工具注册表（懒导入），不依赖
agent_supervisor，避免循环导入。agent_supervisor 从本模块导入
validate_plan 并 re-export，既有导入路径不变。
"""
from __future__ import annotations

import json

from ..agent_dto import BudgetSpec, Plan, SideEffect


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


def _context(run: dict) -> dict:
    snap = _as_dict(run.get("config_snapshot"))
    payload = _as_dict(run.get("payload"))
    return (_as_dict(run.get("context") or run.get("context_json"))
            or _as_dict(snap.get("context")) or _as_dict(payload.get("context")))


def _budget(run: dict) -> BudgetSpec:
    b = _as_dict(run.get("budget") or run.get("budget_json"))
    try:
        return BudgetSpec(**{k: v for k, v in b.items()
                             if k in BudgetSpec.model_fields})
    except Exception:
        return BudgetSpec()


def _authorized_resources(run: dict) -> set:
    ctx = _context(run)
    ids = {str(x) for x in (ctx.get("resource_ids") or [])}
    if ctx.get("shop_id"):
        ids.add(str(ctx["shop_id"]))
    # 受权查询结果填充点：执行前查询（订单/库存 ID）在 ctx 动态扩展
    return ids


def _registered_tools() -> set:
    from .. import tools_robust
    names = {s["name"] for s in tools_robust.list_specs()}
    try:
        from ..agent_loops import LOOP_TOOL_NAMES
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
        from .tools_registry import AGENT_TOOL_ALLOWLIST
        allowed |= set(AGENT_TOOL_ALLOWLIST.get(role) or [])
    except Exception:
        pass
    try:
        from .. import tools_robust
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
        from ..services.task_center import get_suite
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
    from ..tools_robust import authorize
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


__all__ = ["validate_plan"]
