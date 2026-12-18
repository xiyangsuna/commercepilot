# Agent-first P1 控制面：checkpoint 语义层。
# 依据 docs/agent-first-platform-technical-proposal.md §7.3 与
# openspec agent-run-protocol「人工控制命令/租约与 fencing」。
#
# 本模块只做语义规范化与恢复判定，持久化经 agent_run_store 的
# save_checkpoint/load_checkpoint。兼容既有 supervisor 写入的
# payload 键（completed_steps/step_cache/pending_action）：读取时双键
# 兼容，写入时双写，避免两条执行线互相看不见已完成步骤。
from __future__ import annotations

from typing import Any, Optional

from . import agent_run_store as store
from .agent_dto import RunStatus, SideEffect

CHECKPOINT_KINDS = {
    "plan_confirmed", "tool_before", "tool_after", "replan",
    "waiting_input", "waiting_approval", "result_verified", "step_done",
}


def _run(run_id: str) -> Optional[dict]:
    return store.get_run(run_id)


def _plan_steps(run: Optional[dict]) -> dict[str, dict]:
    """计划步骤索引：兼容真实 store 的 plan 与任务签名里的 plan_json。"""
    if not run:
        return {}
    plan = run.get("plan") or run.get("plan_json") or {}
    if isinstance(plan, str):
        import json
        try:
            plan = json.loads(plan)
        except Exception:
            plan = {}
    out: dict[str, dict] = {}
    for s in (plan or {}).get("steps") or []:
        if isinstance(s, dict) and s.get("step_id"):
            out[str(s["step_id"])] = s
    return out


def _plan_commit_step_ids(run: Optional[dict]) -> set[str]:
    return {
        sid for sid, s in _plan_steps(run).items()
        if str(s.get("side_effect") or SideEffect.read.value)
        == SideEffect.commit.value
    }


def _summarize_outputs(step_outputs: Any) -> dict[str, Any]:
    """step_outputs 只存摘要：长字符串截断，避免 checkpoint 膨胀。"""
    if not isinstance(step_outputs, dict):
        return {}
    out: dict[str, Any] = {}
    for k, v in step_outputs.items():
        if isinstance(v, str) and len(v) > 500:
            out[str(k)] = v[:500] + "…(truncated)"
        elif isinstance(v, dict):
            out[str(k)] = {
                kk: (vv[:500] + "…(truncated)"
                     if isinstance(vv, str) and len(vv) > 500 else vv)
                for kk, vv in v.items()
            }
        else:
            out[str(k)] = v
    return out


def _normalize_payload(run: Optional[dict], kind: str, state: dict) -> dict:
    state = dict(state or {})
    completed = state.get("completed_step_ids")
    if completed is None:
        completed = state.get("completed_steps") or []
    completed = [str(s) for s in completed if s]
    commit_ids = state.get("commit_step_ids")
    if commit_ids is None:
        commit_ids = state.get("completed_commit_step_ids")
    if commit_ids is None:
        commit_ids = sorted(set(completed) & _plan_commit_step_ids(run))
    else:
        commit_ids = [str(s) for s in commit_ids if s]
    budget_used = state.get("budget_used")
    if budget_used is None and run:
        budget_used = run.get("budget_used") or run.get("budget_used_json") or {}
    payload = {
        "kind": kind,
        "attempt_id": state.get("attempt_id")
        or (run.get("attempt_id") if run else "") or "",
        "plan_version": state.get("plan_version")
        if state.get("plan_version") is not None
        else (run.get("plan_version") if run else 0),
        "completed_step_ids": completed,
        # 双写别名：supervisor 的 _load_checkpoint 读 completed_steps
        "completed_steps": list(completed),
        "commit_step_ids": list(commit_ids),
        "step_outputs": _summarize_outputs(
            state.get("step_outputs") or state.get("step_cache") or {}),
        "step_cache": state.get("step_cache") or {},
        "evidence_ids": [str(e) for e in (state.get("evidence_ids") or [])],
        "budget_used": budget_used or {},
        "resource_versions": dict(state.get("resource_versions") or {}),
    }
    # 透传执行线附加键（pending_action/needs_input 等），语义层不丢数据
    for k, v in state.items():
        if k not in payload:
            payload[k] = v
    return payload


def save_run_checkpoint(run_id: str, kind: str, state: dict) -> str:
    """保存语义化 checkpoint，返回 checkpoint id。

    kind 必须 ∈ CHECKPOINT_KINDS；state 缺失的 attempt_id/plan_version/
    budget_used 由当前 run 补齐，commit_step_ids 由计划 side_effect
    推导（state 显式给出时以 state 为准）。
    """
    if kind not in CHECKPOINT_KINDS:
        raise ValueError(
            f"未知 checkpoint kind: {kind}，允许 {sorted(CHECKPOINT_KINDS)}")
    run = _run(run_id)
    payload = _normalize_payload(run, kind, state or {})
    # 执行线状态保全：语义层写入不得丢 supervisor 的思考层登记
    # （thinking）与问题卡（pending_question）——审批续跑重建
    # ctx 时靠它们延续假设验证状态，丢失会使已验证假设复活为
    # pending 并误压结论置信度（集成验收 S1 实证）。
    try:
        existing = store.load_checkpoint(run_id, kind)
        ep = (existing.get("payload") or existing) \
            if isinstance(existing, dict) else {}
        for key in ("thinking", "pending_question"):
            if key not in payload and ep.get(key):
                payload[key] = ep[key]
    except Exception:
        pass
    return store.save_checkpoint(run_id, kind, payload)


def _checkpoint_candidates(run_id: str) -> list[dict]:
    """全部候选 checkpoint（新→旧）。真实 store 无 list 接口时以
    最新一条 + 每 kind 最新一条拼候选集，按 created_at 排序。"""
    lister = getattr(store, "list_checkpoints", None)
    rows: list[dict] = []
    if callable(lister):
        rows = list(lister(run_id) or [])
    else:
        seen: set[str] = set()
        latest = store.load_checkpoint(run_id)
        if latest:
            rows.append(latest)
            seen.add(str(latest.get("id")))
        for kind in sorted(CHECKPOINT_KINDS):
            row = store.load_checkpoint(run_id, kind)
            if row and str(row.get("id")) not in seen:
                rows.append(row)
                seen.add(str(row.get("id")))
    def _key(r: dict):
        return (str(r.get("created_at") or ""), str(r.get("id") or ""))
    rows.sort(key=_key, reverse=True)
    return rows


def _payload_of(row: dict) -> dict:
    p = row.get("payload")
    return p if isinstance(p, dict) else {}


def _consistency(run: dict, payload: dict) -> tuple[bool, str]:
    """attempt/plan_version 一致性：不一致的 checkpoint 不可作恢复点
    （其 commit 步骤仍由 completed_steps 兜底跳过，见下）。"""
    cp_attempt = payload.get("attempt_id") or ""
    run_attempt = run.get("attempt_id") or ""
    if cp_attempt and run_attempt and cp_attempt != run_attempt:
        return False, (f"attempt 不一致（checkpoint={cp_attempt}，"
                       f"run={run_attempt}）")
    cp_plan = payload.get("plan_version")
    run_plan = run.get("plan_version")
    if cp_plan is not None and run_plan not in (None, 0):
        try:
            if int(cp_plan) != int(run_plan):
                return False, (f"plan_version 不一致（checkpoint={cp_plan}，"
                               f"run={run_plan}）")
        except (TypeError, ValueError):
            return False, "plan_version 非数值，无法校验一致性"
    return True, ""


def restore_diagnostics(run_id: str) -> dict:
    """恢复点诊断：restore_point 返回 None 时用它说明原因。"""
    run = _run(run_id)
    if run is None:
        return {"usable": False, "reason": "运行不存在", "checked": []}
    checked = []
    for row in _checkpoint_candidates(run_id):
        ok, why = _consistency(run, _payload_of(row))
        checked.append({"checkpoint_id": row.get("id"),
                        "kind": row.get("kind"), "usable": ok,
                        "reason": why})
        if ok:
            return {"usable": True, "reason": "", "checked": checked,
                    "checkpoint_id": row.get("id")}
    reason = checked[0]["reason"] if checked else "无 checkpoint"
    return {"usable": False, "reason": reason, "checked": checked}


def restore_point(run_id: str) -> Optional[dict]:
    """最新可用恢复点：attempt/plan_version 与当前 run 一致才可用；
    无可用点返回 None（原因见 restore_diagnostics）。"""
    run = _run(run_id)
    if run is None:
        return None
    for row in _checkpoint_candidates(run_id):
        payload = _payload_of(row)
        ok, _why = _consistency(run, payload)
        if not ok:
            continue
        completed = payload.get("completed_step_ids")
        if completed is None:
            completed = payload.get("completed_steps") or []
        return {
            "checkpoint_id": row.get("id"),
            "kind": row.get("kind"),
            "created_at": row.get("created_at"),
            "attempt_id": payload.get("attempt_id") or run.get("attempt_id"),
            "plan_version": payload.get("plan_version")
            if payload.get("plan_version") is not None
            else run.get("plan_version"),
            "completed_step_ids": [str(s) for s in completed if s],
            "commit_step_ids": [str(s) for s in
                                (payload.get("commit_step_ids") or []) if s],
            "step_outputs": payload.get("step_outputs") or {},
            "step_cache": payload.get("step_cache") or {},
            "evidence_ids": list(payload.get("evidence_ids") or []),
            "budget_used": payload.get("budget_used") or {},
            "resource_versions": dict(payload.get("resource_versions") or {}),
            "payload": payload,
        }
    return None


def _commit_step_ids_any(run_id: str, run: Optional[dict]) -> set[str]:
    """跨 attempt/plan_version 的已完成 commit 步骤并集。

    已确认写动作永不重做是硬约束：即使 checkpoint 因 attempt 或
    plan_version 变化不可作恢复点，其中记录的 commit 步骤仍必须
    跳过（retry 新 attempt、重规划均然）。
    """
    plan_commits = _plan_commit_step_ids(run)
    out: set[str] = set()
    for row in _checkpoint_candidates(run_id):
        payload = _payload_of(row)
        for sid in payload.get("commit_step_ids") or []:
            if sid:
                out.add(str(sid))
        completed = payload.get("completed_step_ids")
        if completed is None:
            completed = payload.get("completed_steps") or []
        out |= {str(s) for s in completed if s} & plan_commits
        # 旧 checkpoint 无 commit_step_ids 且计划已变更时，pending_action
        # 已清空且步骤已完成也视为 commit 已落（supervisor 约定）
        if payload.get("pending_action") is None and "pending_action" in payload:
            out |= {str(s) for s in completed if s} & plan_commits
    return out


def completed_steps(run_id: str) -> set[str]:
    """恢复时已完成步骤集合：最新可用恢复点的完成步骤 ∪ 跨版本
    commit 步骤并集（后者保证已确认写动作不重做）。"""
    run = _run(run_id)
    if run is None:
        return set()
    out = _commit_step_ids_any(run_id, run)
    point = restore_point(run_id)
    if point:
        out |= set(point["completed_step_ids"])
    return out


def _step_id_and_effect(step: Any, run: Optional[dict]) -> tuple[str, str]:
    if isinstance(step, str):
        sid, effect = step, ""
    elif isinstance(step, dict):
        sid = str(step.get("step_id") or "")
        effect = str(step.get("side_effect") or "")
    else:  # PlanStep 等对象
        sid = str(getattr(step, "step_id", "") or "")
        raw = getattr(step, "side_effect", "")
        effect = str(getattr(raw, "value", raw) or "")
    if sid and not effect:
        plan_step = _plan_steps(run).get(sid) or {}
        effect = str(plan_step.get("side_effect") or "")
    return sid, effect


def should_skip_step(run_id: str, step: Any) -> bool:
    """恢复跳过判定：已完成且为 commit 副作用的步骤永不重跑；
    read/draft 步骤允许重做（方案 §7.3 第一阶段允许重做安全只读）。"""
    run = _run(run_id)
    if run is None:
        return False
    sid, effect = _step_id_and_effect(step, run)
    if not sid:
        return False
    if sid in _commit_step_ids_any(run_id, run):
        return True
    if effect == SideEffect.commit.value and sid in completed_steps(run_id):
        return True
    return False


def carry_commit_steps(from_run_id: str, to_run_id: str) -> list[str]:
    """retry 新 run 时把旧 run 已完成 commit 步骤带入新 run 的
    step_done checkpoint，使跳过语义跨 run 保留。返回带入的步骤。"""
    src_run = _run(from_run_id)
    dst_run = _run(to_run_id)
    if dst_run is None:
        return []
    carried = sorted(_commit_step_ids_any(from_run_id, src_run))
    if not carried:
        return []
    save_run_checkpoint(to_run_id, "step_done", {
        "completed_step_ids": carried,
        "commit_step_ids": carried,
        "carried_from_run_id": from_run_id,
        "pending_action": None,
    })
    return carried


def mark_step_completed(run_id: str, step_id: str, *,
                        side_effect: str = "",
                        step_output: Any = None,
                        evidence_ids: Optional[list] = None) -> str:
    """在最新恢复点基础上追加已完成步骤并落 step_done checkpoint。"""
    point = restore_point(run_id) or {}
    completed = list(point.get("completed_step_ids") or [])
    if step_id not in completed:
        completed.append(step_id)
    commits = set(point.get("commit_step_ids") or [])
    run = _run(run_id)
    _sid, effect = _step_id_and_effect(
        {"step_id": step_id, "side_effect": side_effect}, run)
    if effect == SideEffect.commit.value:
        commits.add(step_id)
    outputs = dict(point.get("step_outputs") or {})
    if step_output is not None:
        outputs[step_id] = step_output
    ev = list(point.get("evidence_ids") or [])
    for e in evidence_ids or []:
        if e and str(e) not in ev:
            ev.append(str(e))
    # 保留执行线恢复状态：step_cache/pending_action/approval_id 若被
    # 本检查点覆盖丢失，supervisor 续跑会误判证据不足或重复建审批。
    point_payload = point.get("payload") or {}
    return save_run_checkpoint(run_id, "step_done", {
        "completed_step_ids": completed,
        "commit_step_ids": sorted(commits),
        "step_outputs": outputs,
        "step_cache": point.get("step_cache")
        or point_payload.get("step_cache") or {},
        "pending_action": point_payload.get("pending_action"),
        "approval_id": point_payload.get("approval_id"),
        "evidence_ids": ev,
        "resource_versions": point.get("resource_versions") or {},
    })


__all__ = [
    "CHECKPOINT_KINDS", "save_run_checkpoint", "restore_point",
    "restore_diagnostics", "completed_steps", "should_skip_step",
    "carry_commit_steps", "mark_step_completed",
]
