# Agent-first P1 控制面：暂停/恢复/取消/重试、迟到结果守卫与
# 工具幂等硬化。依据方案 §7.4/§8.1 与 agent-run-protocol
# 「人工控制命令」「租约与 fencing」「工具幂等原子占位」。
#
# 语义要点：
# - 暂停在安全边界生效：running→pausing，执行线在边界落 paused；
#   queued/planning 无在途工具轮次，直接落 paused（经状态机合法
#   中间态，与 supervisor 既有路径走法一致）。
# - 取消先停调度：置 cancel_requested 并迁移 cancelling；无在途
#   租约直接收尾，有在途时由执行线在安全边界调 finalize_cancel。
# - 取消后迟到结果只记录不触发写动作（guard_late_result）。
# - 写动作幂等：原子占位 claim，succeeded 返回缓存，running/
#   unknown 不重执行，超时类异常记 unknown 不自动重发。
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable, Optional

from . import agent_checkpoint, agent_events as events
from . import agent_run_store as store
from .agent_dto import RunStatus, content_hash_of

# 测试/集成可注入的协调器替身；None 时惰性导入真实 agent_coordinator。
coordinator = None


def _get_coordinator():
    global coordinator
    if coordinator is not None:
        return coordinator
    from . import agent_coordinator
    return agent_coordinator


def _actor_name(actor: Any) -> str:
    if actor is None:
        return ""
    if isinstance(actor, str):
        return actor
    if isinstance(actor, dict):
        return str(actor.get("username") or actor.get("id")
                   or actor.get("owner_id") or "")
    return str(getattr(actor, "username", "")
               or getattr(actor, "id", "") or "")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _get_run_or_raise(run_id: str) -> dict:
    run = store.get_run(run_id)
    if run is None:
        raise store.NotFound(f"运行不存在: {run_id}")
    return run


def _status(run: dict) -> RunStatus:
    return RunStatus(run.get("run_status") or run.get("status") or "queued")


def _result(run: dict, command: str, **extra: Any) -> dict:
    out = {
        "run_id": run.get("run_id"),
        "task_id": run.get("task_id"),
        "command": command,
        "run_status": run.get("run_status"),
        "result_quality": run.get("result_quality"),
        "approval_status": run.get("approval_status"),
        "execution_status": run.get("execution_status"),
        "version": run.get("version"),
        "attempt_id": run.get("attempt_id"),
        "accepted": True,
    }
    out.update(extra)
    return out


def _dispatch(run: dict) -> None:
    """经协调器派发恢复：优先协调器内部派发口，退化为 outbox+投递。"""
    coord = _get_coordinator()
    dispatch_run = getattr(coord, "_dispatch_run", None)
    if callable(dispatch_run):
        dispatch_run(run)
        return
    store.enqueue_outbox(run["run_id"], run.get("attempt_id") or "",
                         "dispatch",
                         {"run_id": run["run_id"],
                          "attempt_id": run.get("attempt_id") or ""})
    coord.dispatch_pending()


def _set_pause(run_id: str, value: bool) -> None:
    fn = getattr(store, "set_pause_requested", None)
    if callable(fn):
        fn(run_id, value)


def _set_cancel(run_id: str, value: bool) -> None:
    fn = getattr(store, "set_cancel_requested", None)
    if callable(fn):
        fn(run_id, value)


def _lease_active(run: dict) -> bool:
    owner = run.get("lease_owner")
    expires = run.get("lease_expires_at")
    if not owner or not expires:
        return False
    return str(expires) > _now_iso()


def _walk_to_paused(run_id: str, actor: str, reason: str = "") -> dict:
    """queued/planning/waiting_* 无在途轮次：经合法中间态直达 paused。

    RUN_TRANSITIONS 无 queued/planning→paused 直边；与 supervisor 的
    路径表一致地走 planning→running→pausing→paused，中间态只作
    状态机过桥，不派发执行。
    """
    run = _get_run_or_raise(run_id)
    st = _status(run)
    if st == RunStatus.queued:
        run = store.transition(run_id, RunStatus.planning)
        st = RunStatus.planning
    if st in (RunStatus.waiting_input, RunStatus.waiting_approval):
        run = store.transition(run_id, RunStatus.planning)
        st = RunStatus.planning
    if st == RunStatus.planning:
        run = store.transition(run_id, RunStatus.running)
        st = RunStatus.running
    if st == RunStatus.running:
        run = store.transition(
            run_id, RunStatus.pausing, event_type="run.paused",
            event_payload={"phase": "immediate", "actor": actor,
                           "reason": reason})
        st = RunStatus.pausing
    if st == RunStatus.pausing:
        run = store.transition(
            run_id, RunStatus.paused, event_type="run.paused",
            event_payload={"phase": "paused", "actor": actor,
                           "reason": reason})
    return run


# ------------------------------------------------------------------ 暂停/恢复
def pause_run(run_id: str, actor: Any, reason: str = "") -> dict:
    """暂停：running→pausing（安全边界落 paused）；无在途轮次的
    queued/planning/waiting_* 直接 paused 语义；已暂停幂等返回。"""
    run = _get_run_or_raise(run_id)
    st = _status(run)
    name = _actor_name(actor)
    if st == RunStatus.paused:
        return _result(run, "pause", effective="paused")
    if st == RunStatus.pausing:
        _set_pause(run_id, True)
        return _result(run, "pause", effective="pausing")
    if st in (RunStatus.cancelled, RunStatus.completed, RunStatus.failed):
        raise store.InvalidTransition(f"当前状态 {st.value} 不能暂停")
    _set_pause(run_id, True)
    if st == RunStatus.running:
        run = store.transition(
            run_id, RunStatus.pausing, event_type="run.paused",
            event_payload={"phase": "requested", "actor": name,
                           "reason": reason})
        return _result(run, "pause", effective="pausing")
    run = _walk_to_paused(run_id, name, reason)
    return _result(run, "pause", effective="paused")


def resume_run(run_id: str, actor: Any) -> dict:
    """恢复：先取 restore_point（不一致时以 commit 跳过集兜底），
    paused→running 后经协调器派发，执行线从 checkpoint 续跑。"""
    run = _get_run_or_raise(run_id)
    st = _status(run)
    name = _actor_name(actor)
    if st == RunStatus.running:
        return _result(run, "resume", effective="running")
    if st not in (RunStatus.paused, RunStatus.pausing):
        raise store.InvalidTransition(f"当前状态 {st.value} 不能恢复")
    point = agent_checkpoint.restore_point(run_id)
    skipped = sorted(agent_checkpoint.completed_steps(run_id))
    _set_pause(run_id, False)
    if st == RunStatus.pausing:
        store.transition(run_id, RunStatus.paused,
                         event_type="run.paused",
                         event_payload={"phase": "paused", "actor": name})
    run = store.transition(
        run_id, RunStatus.running,
        event_payload={"actor": name, "resumed_from_checkpoint":
                       (point or {}).get("checkpoint_id"),
                       "skipped_steps": skipped})
    _dispatch(run)
    run = _get_run_or_raise(run_id)
    return _result(run, "resume", effective="running",
                   restore_point=point, skipped_steps=skipped)


# ------------------------------------------------------------------ 取消
def cancel_run(run_id: str, actor: Any, reason: str = "") -> dict:
    """取消：置 cancel_requested 并迁移 cancelling；无在途租约时
    直接 finalize_cancel 收尾，有在途时等执行线安全边界收尾。"""
    run = _get_run_or_raise(run_id)
    st = _status(run)
    name = _actor_name(actor)
    if st == RunStatus.cancelled:
        return _result(run, "cancel", effective="cancelled")
    if st in (RunStatus.completed, RunStatus.failed):
        raise store.InvalidTransition(f"当前状态 {st.value} 不能取消")
    _set_cancel(run_id, True)
    # 取消信号沿令牌树传播：在途工具/流式 LLM 尽快收场
    try:
        from . import agent_cancel
        agent_cancel.cancel_run(run_id, reason or "cancelled_by_user")
    except Exception:
        pass
    if st != RunStatus.cancelling:
        run = store.transition(
            run_id, RunStatus.cancelling,
            event_payload={"actor": name, "reason": reason})
    if not _lease_active(run):
        return finalize_cancel(run_id, actor=name, reason=reason)
    return _result(_get_run_or_raise(run_id), "cancel",
                   effective="cancelling", pending_finalize=True)


def _inflight_unknown_writes(run_id: str,
                             in_flight: Optional[list]) -> list[dict]:
    """收集在途写动作并把无回执者记 unknown（不自动重发）。"""
    candidates: list[dict] = list(in_flight or [])
    point = agent_checkpoint.restore_point(run_id)
    payload = (point or {}).get("payload") or {}
    for item in payload.get("in_flight_tool_executions") or []:
        if isinstance(item, dict):
            candidates.append(item)
    unknown: list[dict] = []
    seen: set[str] = set()
    for item in candidates:
        key = item.get("idem_key") or item.get("idempotency_key")
        if not key or key in seen:
            continue
        seen.add(key)
        row = store.get_tool_execution(key)
        status = (row or {}).get("status") or item.get("status") or "running"
        if status in ("running", "pending"):
            store.finish_tool_execution(
                key, "unknown",
                result={"outcome": "unknown",
                        "reason": "cancelled_in_flight",
                        "step_id": item.get("step_id")})
            unknown.append({"idem_key": key,
                            "step_id": item.get("step_id"),
                            "tool_name": item.get("tool_name")})
        elif status == "unknown":
            unknown.append({"idem_key": key,
                            "step_id": item.get("step_id"),
                            "tool_name": item.get("tool_name")})
    return unknown


def finalize_cancel(run_id: str, actor: Any = "", reason: str = "",
                    in_flight: Optional[list] = None,
                    fencing_token: Optional[int] = None) -> dict:
    """执行线在安全边界调用的取消收尾：记录在途 unknown 写动作、
    释放租约、迁移 cancelled 并 emit run.cancelled。幂等。"""
    run = _get_run_or_raise(run_id)
    st = _status(run)
    if st == RunStatus.cancelled:
        return _result(run, "cancel", effective="cancelled")
    if st in (RunStatus.completed, RunStatus.failed):
        raise store.InvalidTransition(f"当前状态 {st.value} 不能取消收尾")
    _set_cancel(run_id, True)
    try:
        from . import agent_cancel
        agent_cancel.cancel_run(run_id, reason or "cancelled_by_user")
    except Exception:
        pass
    if st != RunStatus.cancelling:
        run = store.transition(run_id, RunStatus.cancelling,
                               event_payload={"actor": _actor_name(actor),
                                              "reason": reason})
    unknown = _inflight_unknown_writes(run_id, in_flight)
    token = fencing_token
    if token is None:
        token = run.get("fencing_token") or 0
    run = store.transition(
        run_id, RunStatus.cancelled,
        stop_reason=reason or "cancelled_by_user",
        execution_status="unknown" if unknown else None,
        event_type="run.cancelled",
        event_payload={"actor": _actor_name(actor), "reason": reason,
                       "unknown_writes": unknown})
    try:
        store.release_lease(run_id, token)
    except Exception:
        pass
    return _result(_get_run_or_raise(run_id), "cancel",
                   effective="cancelled", unknown_writes=unknown)


# ------------------------------------------------------------------ 重试
def retry_run(run_id: str, actor: Any) -> dict:
    """重试：failed/cancelled → 新 attempt（新 run 承载，终态无出边）
    并带入已完成 commit 步骤跳过语义后派发；interrupted → 同 run
    新 attempt 回 queued。"""
    run = _get_run_or_raise(run_id)
    st = _status(run)
    name = _actor_name(actor)
    if st == RunStatus.interrupted:
        attempt_id = store.new_attempt(run_id)
        _set_cancel(run_id, False)
        _set_pause(run_id, False)
        skipped = sorted(agent_checkpoint.completed_steps(run_id))
        run = store.transition(run_id, RunStatus.queued,
                               event_payload={"attempt_id": attempt_id,
                                              "actor": name,
                                              "skipped_steps": skipped})
        _dispatch(run)
        return _result(_get_run_or_raise(run_id), "retry",
                       skipped_steps=skipped)
    if st in (RunStatus.failed, RunStatus.cancelled):
        new_run = store.create_retry_run(run_id)
        carried = agent_checkpoint.carry_commit_steps(
            run_id, new_run["run_id"])
        _dispatch(new_run)
        return _result(_get_run_or_raise(new_run["run_id"]), "retry",
                       previous_run_id=run_id, skipped_steps=carried)
    raise store.InvalidTransition(f"当前状态 {st.value} 不能重试")


# ------------------------------------------------------------------ 执行线守卫
def guard_late_result(run_id: str, fencing_token: Optional[int] = None,
                      step_id: Optional[str] = None,
                      store_override: Any = None) -> bool:
    """迟到结果守卫：运行已 cancelling/cancelled/终态、已请求取消
    或 fencing 不符时返回 False——调用方只记录，不触发写动作。

    store_override：调用方注入的 store（如 supervisor 的 STORE 注入点，
    测试 FakeStore 同口径）；缺省走真实底座。守卫判定必须与执行线
    绑定的 store 一致，否则测试替身下会误判终态。
    """
    _store = store_override if store_override is not None else store
    run = _store.get_run(run_id)
    if run is None:
        return False
    st = _status(run)
    if st in (RunStatus.cancelling, RunStatus.cancelled,
              RunStatus.completed, RunStatus.failed):
        return False
    if run.get("cancel_requested"):
        return False
    is_cancel = getattr(_store, "is_cancel_requested", None)
    if callable(is_cancel) and is_cancel(run_id):
        return False
    if fencing_token is not None:
        if int(fencing_token) != int(run.get("fencing_token") or 0):
            return False
    return True


def check_control(run_id: str) -> str:
    """执行线每步调用：返回 continue / pause / cancel。"""
    run = store.get_run(run_id)
    if run is None:
        return "cancel"
    st = _status(run)
    if st in (RunStatus.cancelling, RunStatus.cancelled,
              RunStatus.completed, RunStatus.failed):
        return "cancel"
    if run.get("cancel_requested") or store.is_cancel_requested(run_id):
        return "cancel"
    if st in (RunStatus.pausing, RunStatus.paused):
        return "pause"
    if run.get("pause_requested") or store.is_pause_requested(run_id):
        return "pause"
    return "continue"


def apply_control_boundary(run_id: str,
                           fencing_token: Optional[int] = None,
                           in_flight: Optional[list] = None) -> str:
    """执行线安全边界落地控制：pause→落 paused，cancel→收尾
    cancelled；返回实际动作 continue/paused/cancelled。"""
    action = check_control(run_id)
    run = store.get_run(run_id)
    if run is None:
        return "cancelled"
    st = _status(run)
    if action == "pause":
        if st == RunStatus.pausing:
            store.transition(run_id, RunStatus.paused,
                             fencing_token=fencing_token,
                             event_type="run.paused",
                             event_payload={"phase": "paused"})
        elif st == RunStatus.running:
            store.transition(run_id, RunStatus.pausing,
                             fencing_token=fencing_token,
                             event_type="run.paused",
                             event_payload={"phase": "requested"})
            store.transition(run_id, RunStatus.paused,
                             fencing_token=fencing_token,
                             event_type="run.paused",
                             event_payload={"phase": "paused"})
        return "paused"
    if action == "cancel":
        if st != RunStatus.cancelled:
            finalize_cancel(run_id, in_flight=in_flight,
                            fencing_token=fencing_token)
        return "cancelled"
    return "continue"


# ------------------------------------------------------------------ 幂等硬化
def args_hash_of(args: Any) -> str:
    return content_hash_of(args or {})[:16]


def idempotency_key_for(run_id: str, step_id: str, tool_name: str,
                        args: Any, artifact_hash: str = "") -> str:
    """稳定幂等键：与 agent_loops.idem_key 同格式，并绑定审批后
    artifact hash（内容变化产生新键，防跨版本误去重）。"""
    key = f"{run_id}:{step_id}:{tool_name}:{args_hash_of(args)}"
    if artifact_hash:
        key += f":{str(artifact_hash)[:16]}"
    return key


def _is_timeout_like(exc: BaseException) -> bool:
    if isinstance(exc, TimeoutError):
        return True
    if getattr(exc, "outcome_unknown", False):
        return True
    return "timeout" in type(exc).__name__.lower()


def _normalize_fn_result(raw: Any) -> tuple[str, Any, Optional[str]]:
    """把 fn 返回规范化为 (status, result, external_ref)。"""
    if isinstance(raw, dict):
        if raw.get("outcome_unknown") or raw.get("status") == "unknown":
            return "unknown", raw, raw.get("external_ref")
        ref = (raw.get("external_ref") or raw.get("business_ref")
               or raw.get("ticket_id") or raw.get("id"))
        return "succeeded", raw, (str(ref) if ref is not None else None)
    ok = getattr(raw, "ok", None)
    if ok is not None:  # ToolResult 等鸭子类型
        status = str(getattr(raw, "status", "") or "")
        if status == "unknown":
            return "unknown", {"value": getattr(raw, "value", None)}, None
        if ok:
            value = getattr(raw, "value", None)
            ref = None
            if isinstance(value, dict):
                ref = value.get("ticket_id") or value.get("external_ref")
            return "succeeded", value, (str(ref) if ref else None)
        return "failed", {"error": getattr(raw, "error", None)}, None
    return "succeeded", raw, None


def guarded_write(idem_key: str, fn: Callable[[], Any], run_id: str,
                  step_id: str, tool_name: str, args_hash: str) -> dict:
    """原子占位的写执行：claim 成功才执行 fn。

    - 已 succeeded：返回缓存结果，不重执行；
    - running/pending/unknown/failed：返回既有状态，不重执行
      （unknown 须先查外部状态或人工核对，failed 保留待处理）；
    - fn 抛超时类异常：记 unknown；其余异常：记 failed。
    """
    row, created = store.claim_tool_execution(
        idem_key, run_id, step_id, tool_name, args_hash)
    if not created:
        status = (row or {}).get("status") or "running"
        return {"status": status, "executed": False, "deduped": True,
                "result": (row or {}).get("result"),
                "external_ref": (row or {}).get("external_ref"),
                "idem_key": idem_key}
    try:
        raw = fn()
    except Exception as exc:  # noqa: BLE001 - 网关统一收口
        if _is_timeout_like(exc):
            store.finish_tool_execution(
                idem_key, "unknown",
                result={"outcome": "unknown",
                        "error": f"{type(exc).__name__}: {exc}"})
            events.emit(run_id, "tool.outcome_unknown",
                        {"idem_key": idem_key, "tool": tool_name,
                         "error": f"{type(exc).__name__}: {exc}"},
                        step_id=step_id)
            return {"status": "unknown", "executed": True, "deduped": False,
                    "result": None, "external_ref": None,
                    "error": f"{type(exc).__name__}: {exc}",
                    "idem_key": idem_key}
        store.finish_tool_execution(
            idem_key, "failed",
            result={"error": f"{type(exc).__name__}: {exc}"})
        return {"status": "failed", "executed": True, "deduped": False,
                "result": None, "external_ref": None,
                "error": f"{type(exc).__name__}: {exc}",
                "idem_key": idem_key}
    status, result, external_ref = _normalize_fn_result(raw)
    store.finish_tool_execution(idem_key, status, result=result,
                                external_ref=external_ref)
    if status == "unknown":
        events.emit(run_id, "tool.outcome_unknown",
                    {"idem_key": idem_key, "tool": tool_name},
                    step_id=step_id)
    return {"status": status, "executed": True, "deduped": False,
            "result": result, "external_ref": external_ref,
            "idem_key": idem_key}


__all__ = [
    "pause_run", "resume_run", "cancel_run", "finalize_cancel",
    "retry_run", "guard_late_result", "check_control",
    "apply_control_boundary", "idempotency_key_for", "args_hash_of",
    "guarded_write",
]
