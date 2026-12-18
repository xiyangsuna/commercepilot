"""专家真实委派（Agent-first P2，方案 §6.4）。

Supervisor 选 1–3 个必要专家，每个专家有真实 child run（runs 表
parent_run_id 指向父运行）、隔离的子上下文、共享预算池切片与结构化
证据交接。协作图由实际 agent.delegated/agent.started/agent.completed/
agent.handoff 事件生成，与规划图（planned_graph）分离。

底座说明：agent_run_store 暂无专用子运行创建函数，本模块经 db.conn
做最小 runs 插入（列与 create_task_run 一致），待底座线收编为
store.create_child_run 后替换 _insert_child_run 即可，事件/预算/证据
均走底座既有 API（agent_events.emit、store.reserve_budget/
settle_budget/add_evidence/transition）。
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

from . import db
from .agent_dto import RunStatus

# 子上下文白名单：只传子目标、相关证据 id 与必要资源，不传全历史
_CHILD_INPUT_KEYS = (
    "sub_goal", "goal", "expected_output", "required_evidence",
    "evidence_ids", "resource_ids", "resources", "scope",
    "shop_id", "time_range", "keyword", "market",
)
_SCOPE_KEYS = ("shop_id", "time_range", "domain", "keyword", "market",
               "resource_ids")
_MAX_EXPERTS = 3

# 无计划时的确定性领域→专家映射（select_experts 兜底依据）
_DOMAIN_RULES = (
    (("订单", "发货", "异常巡检", "履约"), "Orders", "指令涉及订单/发货域"),
    (("库存", "缺货", "补货", "仓储"), "Inventory", "指令涉及库存域"),
    (("选品", "利润", "上架", "竞品", "定价"), "Selector", "指令涉及选品/利润域"),
    (("客服", "回复", "售后", "退款", "工单"), "Support", "指令涉及客服域"),
    (("热点", "趋势", "舆情"), "Trend", "指令涉及热点/趋势域"),
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _dumps(v) -> str:
    return json.dumps(v, ensure_ascii=False, default=str)


def _store():
    from . import agent_run_store
    return agent_run_store


def _events():
    from . import agent_events
    return agent_events


def _normalize_slice(budget_slice) -> dict:
    if isinstance(budget_slice, (int, float)):
        return {"credits": float(budget_slice), "steps": 1, "tool_calls": 4}
    b = dict(budget_slice or {})
    return {"credits": float(b.get("credits") or 0.0),
            "steps": int(b.get("steps") or 1),
            "tool_calls": int(b.get("tool_calls") or 4)}


def _step_field(step, name, default=None):
    if step is None:
        return default
    if isinstance(step, dict):
        return step.get(name, default)
    return getattr(step, name, default)


def build_child_input(step, role: str, subtask_input: dict) -> dict:
    """构造隔离子上下文：仅子目标 + 相关证据 id + 必要资源。

    subtask_input 中的历史消息、其他专家输出、父运行全量上下文等
    非白名单字段一律不进入子输入（上下文隔离，方案 §6.4）。
    """
    src = dict(subtask_input or {})
    child = {}
    for key in _CHILD_INPUT_KEYS:
        if key in src and src[key] not in (None, "", [], {}):
            child[key] = src[key]
    if isinstance(child.get("scope"), dict):
        child["scope"] = {k: v for k, v in child["scope"].items()
                          if k in _SCOPE_KEYS}
    step_id = _step_field(step, "step_id") or src.get("step_id") or ""
    sub_goal = (child.get("sub_goal") or child.get("goal")
                or _step_field(step, "expected_output")
                or _step_field(step, "title") or step_id)
    child["sub_goal"] = str(sub_goal)
    child["step_id"] = step_id
    child["role"] = role
    child.setdefault("evidence_ids", list(src.get("evidence_ids") or []))
    resource_ids = (child.get("resource_ids") or child.get("resources")
                    or _step_field(step, "resource_ids") or [])
    child["resource_ids"] = list(resource_ids)
    child.pop("resources", None)
    child.pop("goal", None)
    required = child.get("required_evidence") or _step_field(
        step, "required_evidence") or []
    child["required_evidence"] = list(required)
    return child


def _insert_child_run(parent: dict, role: str, step_id: str,
                      child_input: dict, allowed_tools: list,
                      budget_slice: dict) -> str:
    """最小 runs 插入创建子运行（待底座线收编为 store.create_child_run）。"""
    store = _store()
    store.ensure_schema()
    child_run_id = f"run_{uuid.uuid4().hex[:16]}"
    now = _now()
    config_snapshot = {
        "delegation": {
            "parent_run_id": parent["run_id"], "role": role,
            "step_id": step_id, "allowed_tools": list(allowed_tools),
            "budget_slice": budget_slice, "child_input": child_input,
        },
        "context": {"domain": (child_input.get("scope") or {}).get("domain", ""),
                    "resource_ids": child_input.get("resource_ids", [])},
    }
    budget = {"max_steps": max(1, budget_slice["steps"]),
              "max_wall_seconds": 300,
              "max_credits": budget_slice["credits"],
              "max_tool_calls": max(1, budget_slice["tool_calls"])}
    used = {"credits_reserved": 0.0, "credits_used": 0.0,
            "steps_reserved": 0, "steps_used": 0,
            "tool_calls_reserved": 0, "tool_calls_used": 0}
    c = db.conn()
    try:
        c.execute(
            "INSERT INTO runs(run_id, thread_id, goal, status, payload_json,"
            " created_at, task_id, parent_run_id, attempt_id, version,"
            " plan_version, plan_json, run_status, result_quality,"
            " approval_status, execution_status, stop_reason, owner_id,"
            " config_snapshot_json, budget_json, budget_used_json,"
            " fencing_token, cancel_requested, pause_requested,"
            " last_event_seq, updated_at, create_idem_key)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (child_run_id, parent.get("task_id"), child_input["sub_goal"],
             "queued", _dumps(child_input), now, parent.get("task_id"),
             parent["run_id"], "attempt_1", 1, 0, None, "queued",
             "not_applicable", "not_required", "not_requested", None,
             parent.get("owner_id"), _dumps(config_snapshot),
             _dumps(budget), _dumps(used), 0, 0, 0, 0, now, None))
        c.commit()
    finally:
        c.close()
    return child_run_id


def list_children(run_id: str) -> list:
    """父运行的真实子运行列表（runs.parent_run_id）。"""
    _store().ensure_schema()
    c = db.conn()
    try:
        rows = c.execute(
            "SELECT run_id FROM runs WHERE parent_run_id=?"
            " ORDER BY created_at ASC", (run_id,)).fetchall()
        ids = [r[0] for r in rows]
    finally:
        c.close()
    store = _store()
    return [r for r in (store.get_run(i) for i in ids) if r]


def get_child_input(child_run_id: str) -> dict:
    """子运行的隔离输入（config_snapshot.delegation.child_input）。"""
    run = _store().get_run(child_run_id)
    if run is None:
        return {}
    delegation = (run.get("config_snapshot") or {}).get("delegation") or {}
    return dict(delegation.get("child_input") or {})


def delegate(run_id: str, step, role: str, subtask_input: dict = None,
             allowed_tools: list = None, budget_slice=None) -> dict:
    """真实委派：创建 child run、从父预算池预留切片、发 delegated/started。

    step 可为 PlanStep、dict 或 step_id 字符串。预算预留失败时不创建
    子运行并返回 ok=False（不假装已委派）。
    """
    store = _store()
    parent = store.get_run(run_id)
    if parent is None:
        return {"ok": False, "error": "parent_not_found",
                "detail": f"父运行不存在: {run_id}"}
    step_id = _step_field(step, "step_id") or (
        step if isinstance(step, str) else "") or ""
    tools = list(allowed_tools if allowed_tools is not None
                 else (_step_field(step, "allowed_tools") or []))
    slice_ = _normalize_slice(budget_slice)
    child_input = build_child_input(step, role, subtask_input or {})
    reserved = store.reserve_budget(
        run_id, credits=slice_["credits"], steps=slice_["steps"],
        tool_calls=slice_["tool_calls"])
    if not reserved:
        return {"ok": False, "error": "budget_exceeded",
                "detail": "父运行预算池不足以预留子运行切片",
                "parent_run_id": run_id, "role": role, "step_id": step_id,
                "budget_slice": slice_}
    child_run_id = _insert_child_run(parent, role, step_id, child_input,
                                     tools, slice_)
    # 子运行 queued→planning→running（真实状态迁移，事件同事务）
    store.transition(child_run_id, RunStatus.planning)
    store.transition(child_run_id, RunStatus.running)
    events = _events()
    events.emit(run_id, "agent.delegated",
                {"child_run_id": child_run_id, "role": role,
                 "step_id": step_id, "sub_goal": child_input["sub_goal"],
                 "allowed_tools": tools,
                 "evidence_ids": child_input["evidence_ids"],
                 "resource_ids": child_input["resource_ids"],
                 "budget_slice": slice_},
                step_id=step_id or None, agent_role=role)
    events.emit(run_id, "agent.started",
                {"child_run_id": child_run_id, "role": role,
                 "step_id": step_id},
                step_id=step_id or None, agent_role=role)
    return {"ok": True, "child_run_id": child_run_id,
            "parent_run_id": run_id, "role": role, "step_id": step_id,
            "child_input": child_input, "allowed_tools": tools,
            "budget_slice": slice_}


def complete_child(child_run_id: str, output: dict = None,
                   evidence_ids: list = None) -> dict:
    """子运行完成：发 agent.completed，证据合并回父运行证据池并结算预算。"""
    store = _store()
    child = store.get_run(child_run_id)
    if child is None:
        return {"ok": False, "error": "child_not_found",
                "detail": f"子运行不存在: {child_run_id}"}
    parent_run_id = child.get("parent_run_id")
    output = dict(output or {})
    delegation = (child.get("config_snapshot") or {}).get("delegation") or {}
    role = delegation.get("role") or ""
    step_id = delegation.get("step_id") or ""
    wanted = list(evidence_ids or output.get("evidence_ids") or [])
    child_evidence = {e["evidence_id"]: e
                      for e in store.list_evidence(child_run_id, limit=500)}
    if not wanted:
        wanted = list(child_evidence.keys())
    merged_ids = []
    if parent_run_id:
        for eid in wanted:
            origin = child_evidence.get(eid) or {}
            merged_id = f"ev_merge_{child_run_id[-8:]}_{str(eid)[-24:]}"
            store.add_evidence(parent_run_id, {
                "evidence_id": merged_id,
                "source": f"child_run:{child_run_id}",
                "domain": origin.get("domain") or "",
                "resource_ref": origin.get("resource_ref") or "",
                "summary": (origin.get("summary")
                            or str(output.get("summary") or "")[:200]),
                "payload": {"origin_evidence_id": eid,
                            "child_run_id": child_run_id, "role": role,
                            "step_id": step_id,
                            # 保留原始来源供独立来源计数归并（防子运行数虚增）
                            "origin_source": origin.get("source") or "",
                            "origin": origin.get("payload") or {}},
                "step_id": step_id or None,
            })
            merged_ids.append(merged_id)
    quality = output.get("result_quality") or (
        "verified" if merged_ids else "partial")
    try:
        store.transition(child_run_id, RunStatus.completed,
                         result_quality=quality,
                         stop_reason=output.get("stop_reason"))
    except Exception:
        pass  # 子运行已终态时不重复迁移，合并/结算仍继续
    credits_actual = float(output.get("credits_used")
                           or (child.get("budget_used") or {}).get("credits_used")
                           or 0.0)
    usage = {"steps": int(output.get("steps_used") or 1),
             "tool_calls": int(output.get("tool_calls_used") or 0)}
    if parent_run_id:
        store.settle_budget(parent_run_id, credits_actual=credits_actual,
                            usage=usage)
    store.settle_budget(child_run_id, credits_actual=credits_actual,
                        usage=usage)
    summary = str(output.get("summary") or "")[:300]
    if parent_run_id:
        _events().emit(parent_run_id, "agent.completed",
                       {"child_run_id": child_run_id, "role": role,
                        "step_id": step_id, "summary": summary,
                        "evidence_ids": wanted,
                        "merged_evidence_ids": merged_ids,
                        "result_quality": quality,
                        "credits_used": credits_actual},
                       step_id=step_id or None, agent_role=role or None)
    return {"ok": True, "child_run_id": child_run_id,
            "parent_run_id": parent_run_id, "role": role,
            "step_id": step_id, "merged_evidence_ids": merged_ids,
            "evidence_ids": wanted, "result_quality": quality,
            "credits_used": credits_actual, "summary": summary}


def handoff(from_child: str, to_child: str, evidence_ids: list = None,
            reason: str = "") -> dict:
    """专家间结构化交接：发 agent.handoff，证据复制进目标子运行。"""
    store = _store()
    src = store.get_run(from_child)
    dst = store.get_run(to_child)
    if src is None or dst is None:
        return {"ok": False, "error": "child_not_found",
                "detail": "handoff 源/目标子运行不存在"}
    parent_run_id = src.get("parent_run_id") or dst.get("parent_run_id")
    evidence_ids = list(evidence_ids or [])
    copied = []
    src_evidence = {e["evidence_id"]: e
                    for e in store.list_evidence(from_child, limit=500)}
    for eid in evidence_ids:
        origin = src_evidence.get(eid) or {}
        copied_id = f"ev_handoff_{to_child[-8:]}_{str(eid)[-24:]}"
        store.add_evidence(to_child, {
            "evidence_id": copied_id, "source": "handoff",
            "domain": origin.get("domain") or "",
            "resource_ref": origin.get("resource_ref") or "",
            "summary": origin.get("summary") or "",
            "payload": {"origin_evidence_id": eid, "from_child": from_child,
                        "to_child": to_child, "reason": reason,
                        "origin": origin.get("payload") or {}},
        })
        copied.append(copied_id)
    event = None
    if parent_run_id:
        event = _events().emit(
            parent_run_id, "agent.handoff",
            {"from_child": from_child, "to_child": to_child,
             "evidence_ids": evidence_ids, "copied_evidence_ids": copied,
             "reason": reason},
            agent_role=((dst.get("config_snapshot") or {})
                        .get("delegation") or {}).get("role"))
    return {"ok": True, "parent_run_id": parent_run_id,
            "from_child": from_child, "to_child": to_child,
            "evidence_ids": evidence_ids, "copied_evidence_ids": copied,
            "reason": reason,
            "event_seq": (event or {}).get("seq")}


def collaboration_graph(run_id: str) -> dict:
    """实际协作图：由 delegated/started/completed/handoff 事件生成。

    与规划图分离（方案 §6.4）；同时兼容 Supervisor 线的步骤子运行
    事件（child_run_id=f"{run_id}:{step_id}"，标注 real_child_run=False）。
    """
    store = _store()
    run = store.get_run(run_id)
    if run is None:
        return {"run_id": run_id, "nodes": [], "edges": [],
                "source": "actual_events", "error": "run_not_found"}
    children = {c["run_id"]: c for c in list_children(run_id)}
    nodes = {run_id: {"id": run_id, "kind": "supervisor",
                      "role": "Supervisor", "status": run.get("run_status")}}
    edges = []
    seen_edges = set()

    def _edge(frm, to, etype, **extra):
        key = (frm, to, etype)
        if key in seen_edges:
            return
        seen_edges.add(key)
        edges.append({"from": frm, "to": to, "type": etype, **extra})

    def _child_node(child_id, role=None, step_id=None):
        if child_id not in nodes:
            real = children.get(child_id)
            delegation = ((real or {}).get("config_snapshot") or {}).get(
                "delegation") or {}
            nodes[child_id] = {
                "id": child_id, "kind": "expert",
                "role": role or delegation.get("role") or "",
                "step_id": step_id or delegation.get("step_id") or "",
                "status": (real or {}).get("run_status") or "delegated",
                "real_child_run": real is not None,
                "evidence_ids": [],
            }
        return nodes[child_id]

    for child_id, child in children.items():
        _child_node(child_id)
        _edge(run_id, child_id, "delegated")
    for ev in _events().list_events(run_id, after_seq=0, limit=1000):
        payload = ev.get("payload") or {}
        etype = ev.get("type")
        if etype == "agent.delegated":
            cid = payload.get("child_run_id")
            if cid:
                node = _child_node(cid, ev.get("agent_role"),
                                   payload.get("step_id") or ev.get("step_id"))
                node["sub_goal"] = payload.get("sub_goal") or node.get("sub_goal", "")
                node["allowed_tools"] = payload.get("allowed_tools") or []
                _edge(run_id, cid, "delegated",
                      step_id=payload.get("step_id") or ev.get("step_id"))
        elif etype == "agent.started":
            cid = payload.get("child_run_id")
            if cid:
                node = _child_node(cid, ev.get("agent_role"),
                                   payload.get("step_id") or ev.get("step_id"))
                if node["status"] in ("delegated", "queued", "planning"):
                    node["status"] = "running"
        elif etype == "agent.completed":
            cid = payload.get("child_run_id")
            if not cid and ev.get("step_id"):
                cid = f"{run_id}:{ev['step_id']}"
            if cid and cid in nodes:
                nodes[cid]["status"] = "completed"
                nodes[cid]["evidence_ids"] = (
                    payload.get("merged_evidence_ids")
                    or payload.get("evidence_ids") or [])
                nodes[cid]["summary"] = payload.get("summary") or ""
        elif etype == "agent.handoff":
            frm, to = payload.get("from_child"), payload.get("to_child")
            if frm and to:
                _child_node(frm)
                _child_node(to)
                _edge(frm, to, "handoff",
                      evidence_ids=payload.get("evidence_ids") or [],
                      reason=payload.get("reason") or "")
    return {"run_id": run_id, "nodes": list(nodes.values()),
            "edges": edges, "source": "actual_events"}


def planned_graph(run_id: str) -> dict:
    """规划图：由当前计划版本生成（与实际协作图分离展示）。"""
    run = _store().get_run(run_id)
    if run is None:
        return {"run_id": run_id, "nodes": [], "edges": [],
                "source": "plan", "error": "run_not_found"}
    plan = run.get("plan") or {}
    steps = plan.get("steps") or []
    nodes = [{"id": run_id, "kind": "supervisor", "role": "Supervisor"}]
    edges = []
    for step in steps:
        sid = step.get("step_id")
        nodes.append({"id": sid, "kind": "step",
                      "role": step.get("agent_role") or "",
                      "title": step.get("title") or "",
                      "side_effect": step.get("side_effect") or "read",
                      "approval_required": bool(step.get("approval_required"))})
        deps = step.get("depends_on") or []
        if not deps:
            edges.append({"from": run_id, "to": sid,
                          "type": "planned_delegation"})
        for dep in deps:
            edges.append({"from": dep, "to": sid, "type": "depends_on"})
    return {"run_id": run_id, "plan_version": plan.get("plan_version"),
            "nodes": nodes, "edges": edges, "source": "plan"}


def select_experts(plan, run: dict = None) -> list:
    """按任务选 1–3 个必要专家（确定性规则，简单任务单角色）。

    依据（按序）：
    1. 有计划时以计划步骤的 agent_role 为准（Supervisor 是协调者不计
       专家；Critic 为审查角色单列不占专家名额但在结果中标注）；
       专家按负责步骤数降序、首次出现序排序，截断至 3 个，
       超额专家的步骤并入最相关保留专家并在 reason 中说明。
    2. 无计划/无步骤时按指令领域关键词映射（_DOMAIN_RULES）；
       只命中一个领域 → 单专家；无命中 → Analyst 单角色兜底。
    返回 [{role, step_ids, reason}]。
    """
    steps = []
    if plan is not None:
        raw = plan.get("steps") if isinstance(plan, dict) else getattr(
            plan, "steps", [])
        steps = list(raw or [])
    if steps:
        role_steps: dict = {}
        order: list = []
        for idx, step in enumerate(steps):
            role = _step_field(step, "agent_role") or "Analyst"
            if role == "Supervisor":
                continue
            sid = _step_field(step, "step_id") or f"step_{idx}"
            if role not in role_steps:
                role_steps[role] = {"role": role, "step_ids": [],
                                    "first_idx": idx}
                order.append(role)
            role_steps[role]["step_ids"].append(sid)
        ranked = sorted(order,
                        key=lambda r: (-len(role_steps[r]["step_ids"]),
                                       role_steps[r]["first_idx"]))
        experts = ranked[:_MAX_EXPERTS]
        dropped = ranked[_MAX_EXPERTS:]
        out = []
        for role in experts:
            reason = (f"计划中负责 {len(role_steps[role]['step_ids'])} 个步骤"
                      f"（{', '.join(role_steps[role]['step_ids'])}）")
            if dropped and role == experts[-1]:
                reason += (f"；专家上限 {_MAX_EXPERTS}，"
                           f"{'/'.join(dropped)} 的步骤并入本专家串行处理")
            out.append({"role": role,
                        "step_ids": list(role_steps[role]["step_ids"]),
                        "reason": reason})
        if dropped:
            extra_steps = [sid for r in dropped
                           for sid in role_steps[r]["step_ids"]]
            out[-1]["step_ids"].extend(extra_steps)
            out[-1]["merged_roles"] = dropped
        if len(out) == 1:
            out[0]["reason"] += "；单领域任务，单专家完成（不强制多专家轮流发言）"
        return out
    instruction = ""
    if run:
        instruction = str(run.get("goal") or run.get("instruction") or "")
        payload = run.get("payload") or {}
        if isinstance(payload, dict):
            instruction = instruction or str(payload.get("instruction") or "")
    matched = []
    for keywords, role, basis in _DOMAIN_RULES:
        hits = [k for k in keywords if k in instruction]
        if hits:
            matched.append({"role": role, "step_ids": [],
                            "reason": f"{basis}（命中：{'/'.join(hits)}）"})
    if not matched:
        return [{"role": "Analyst", "step_ids": [],
                 "reason": "未命中特定领域关键词，单 Analyst 角色兜底"}]
    matched = matched[:_MAX_EXPERTS]
    if len(matched) == 1:
        matched[0]["reason"] += "；简单任务单角色完成"
    return matched
