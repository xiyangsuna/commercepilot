"""统一 Agent 运行 API（Agent-first P0，方案 §9.1）。

POST /api/agent/tasks 为统一创建入口（202 CreateTaskResponse），旧
/api/taskcenter/tasks 入口保持兼容不改。全部接口走会话鉴权
（AuthMiddleware 注入 request.state.user）+ 所有者授权（非所有者
404，不泄漏存在性）；写接口支持 Idempotency-Key 头或 body
idempotency_key。错误映射中文友好文案，细节只进日志。
"""
import asyncio
import json
import logging
from typing import Optional

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse

from . import agent_coordinator, agent_events, agent_run_store as store
from .agent_dto import (
    ApprovalDecision, ApprovalDecisionRequest, CommandRequest,
    TRIGGER_SOURCES, CreateTaskRequest, CreateTaskResponse, CreateThreadRequest,
    CreateTurnRequest, PlanConfirmRequest, RunStatus, SessionGrantRequest,
    SteerRequest, TaskMessageRequest,
)


def _trigger_source_error(req):
    """D10 触发源登记 enforcement：未登记/表外来源不许建 Run。

    返回 None 表示已登记可继续；否则返回 400 错误响应（友好文案，
    不建 Run、不派发）。
    """
    source = getattr(req, "trigger_source", None)
    if source in TRIGGER_SOURCES:
        return None
    return _err(
        "这次请求没有登记触发来源，已被拦下；请从页面、定时任务或链间交接等已登记入口重新发起。",
        400, "trigger_source_required")

logger = logging.getLogger("commercepilot.agent_runs")
router = APIRouter(tags=["agent-runs"])


def _err(message, status=422, code="agent_run_error"):
    return JSONResponse(status_code=status,
                        content={"error": {"code": code, "message": message}})


def _user(request: Request) -> dict:
    return getattr(request.state, "user", None) or {}


def _owner_id(request: Request) -> str:
    u = _user(request)
    return str(u.get("username") or u.get("id") or "operator")


def _is_admin(request: Request) -> bool:
    u = _user(request)
    return bool(u.get("is_superuser")) or u.get("role") in ("admin", "owner")


def _idem_key(request: Request, body_key=None):
    return request.headers.get("Idempotency-Key") or body_key


def _mark_engine_and_dispatch(owner_id, task_id, run_id, requested, approval_mode=None):
    """固化 per-run engine 后统一派发（coordinator 按映射分流）。"""
    from .codex_kernel import engine_switch
    engine = engine_switch.ensure_run_engine(
        run_id, task_id, owner_id, requested)
    from .codex_kernel import approval_mode as _am
    _am.register_run_mode(run_id, owner_id, approval_mode)
    try:
        agent_coordinator.dispatch_pending()
    except Exception:
        logger.exception("创建后派发失败（Outbox 将由 dispatcher 重投）")
    return engine


def _guard(fn):
    try:
        return fn()
    except store.NotFound:
        return _err("请求的内容不存在或已被删除", 404, "not_found")
    except PermissionError:
        return _err("请求的内容不存在或已被删除", 404, "not_found")
    except store.VersionConflict as e:
        return _err(str(e), 409, "version_conflict")
    except store.InvalidTransition as e:
        return _err(str(e), 409, "invalid_transition")
    except store.FencingError as e:
        return _err(str(e), 409, "fencing_conflict")
    except store.RunTerminalError as e:
        return _err(str(e), 409, "run_terminal")
    except Exception:
        logger.exception("agent runs endpoint failed")
        return _err("Agent 运行服务暂时不可用，请稍后重试", 500, "internal_error")


def _owned_run(request: Request, run_id: str) -> dict:
    run = store.get_run(run_id)
    if run is None:
        raise store.NotFound("运行不存在")
    store.assert_run_owner(run, _user(request))
    return run


def _owned_task(request: Request, task_id: str) -> dict:
    task = store.get_task(task_id)
    if task is None:
        raise store.NotFound("任务不存在")
    store.assert_run_owner({"owner_id": task.get("owner_id")}, _user(request))
    return task


def _allowed_actions(run, approvals=None) -> list:
    st = run["run_status"]
    actions = []
    if st == "running":
        actions += ["pause", "cancel"]
    elif st == "pausing":
        actions += ["resume", "cancel"]
    elif st == "paused":
        actions += ["resume", "cancel"]
    elif st in ("queued", "planning", "waiting_input", "waiting_approval"):
        actions.append("cancel")
    if st in ("planning", "waiting_input", "running") and run.get("plan"):
        actions.append("confirm_plan")
    if st == "waiting_input":
        actions.append("send_message")
    if st in ("queued", "planning", "running", "waiting_input",
              "waiting_approval", "paused", "pausing"):
        actions.append("steer")
    if st in ("failed", "cancelled", "interrupted"):
        actions.append("retry")
    if approvals and any(a["status"] == "pending" for a in approvals):
        actions.append("decide_approval")
    return actions


def _current_step(run):
    ckpt = store.load_checkpoint(run["run_id"], "execution_state")
    if ckpt:
        payload = ckpt.get("payload") or {}
        if payload.get("current_step_id"):
            return payload["current_step_id"]
    plan = run.get("plan") or {}
    steps = plan.get("steps") or []
    done = set()
    if ckpt:
        done = set((ckpt.get("payload") or {}).get("completed_step_ids") or [])
    for s in steps:
        if s.get("step_id") not in done:
            return s.get("step_id")
    return None


def _pending_question(run):
    """结构化澄清问题卡（快照直达，刷新页面可见）。

    新口径下问题卡不阻塞推进（auto_filled=true）：运行中与完成后
    均返回，作为可改入口；旧 waiting_input 运行同口径返回。
    """
    try:
        ckpt = store.load_checkpoint(run["run_id"], "step_done") or {}
        payload = ckpt.get("payload") or ckpt
        q = payload.get("pending_question")
        if q:
            return q
        if run.get("run_status") == "waiting_input":
            needs = payload.get("needs_input")
            if needs:
                if isinstance(needs, str):
                    needs = [needs]
                return {"question": needs[0], "clarifications": needs,
                        "questions": [{"id": "q1", "text": needs[0],
                                       "options": []}],
                        "options": []}
    except Exception:
        pass
    # 检查点被后续 step_done 覆盖时，从事件流恢复最近的问题卡
    try:
        for ev in reversed(agent_events.list_events(
                run["run_id"], 0, 500) or []):
            if ev.get("type") == "input.required":
                return ev.get("payload") or {}
    except Exception:
        pass
    plan = run.get("plan") or {}
    clar = plan.get("clarifications") or []
    if clar:
        return {"question": clar[0], "clarifications": clar,
                "questions": [{"id": "q1", "text": clar[0], "options": []}],
                "options": []}
    return None


def _snapshot(run) -> dict:
    approvals = store.list_approvals(run["run_id"])
    artifacts = store.list_artifacts(run["run_id"])
    evidence_total = store.count_evidence(run["run_id"])
    # 快照自带结论/四段回执：历史运行不依赖事件回放窗口重建回执
    from .agent_events import latest_conclusion_receipt
    _cr = latest_conclusion_receipt(run["run_id"])
    _scope = (run.get("plan") or {}).get("scope") or {}
    return {
        "run_id": run["run_id"],
        "task_id": run["task_id"],
        "thread_id": run.get("thread_id") or run["task_id"],
        "turn_index": int(run.get("turn_index") or 1),
        "parent_run_id": run["parent_run_id"],
        "attempt_id": run["attempt_id"],
        "goal": run["goal"],
        "run_status": run["run_status"],
        "result_quality": run["result_quality"],
        "approval_status": run["approval_status"],
        "execution_status": run["execution_status"],
        "stop_reason": run["stop_reason"],
        "version": run["version"],
        "plan_version": run["plan_version"],
        "plan": run["plan"],
        "budget": store.get_budget(run["run_id"]),
        "budget_used": run["budget_used"],
        "allowed_actions": _allowed_actions(run, approvals),
        "pending_question": _pending_question(run),
        "trigger_source": (run.get("config_snapshot") or {}).get("trigger_source"),
        "execution_mode": _scope.get("execution_mode"),
        "execution_mode_reason": _scope.get("execution_mode_reason"),
        "current_step": _current_step(run),
        "last_event_seq": run["last_event_seq"],
        "owner_id": run["owner_id"],
        "config_snapshot": run["config_snapshot"],
        "artifacts": [
            {"artifact_id": a["artifact_id"], "kind": a["kind"],
             "version": a["version"], "content_hash": a["content_hash"],
             "status": a["status"], "approval_status": a["approval_status"],
             "execution_status": a["execution_status"],
             "business_ref": a["business_ref"],
             "evidence_ids": a["evidence_ids"],
             "created_at": a["created_at"]}
            for a in artifacts],
        "evidence_count": evidence_total,
        "evidence_summary": {
            "total": evidence_total,
            "recent": store.list_evidence(run["run_id"], limit=5,
                                          offset=max(0, evidence_total - 5)),
        },
        "approvals": approvals,
        "conclusion": _cr["conclusion"],
        "receipt": _cr["receipt"],
        "steers": store.list_steers(run["run_id"]),
        "created_at": run["created_at"],
        "updated_at": run["updated_at"],
    }


# ---------------------------------------------------------------- 创建与列表
@router.post("/api/agent/tasks", status_code=202)
def create_task(req: CreateTaskRequest, request: Request):
    err = _trigger_source_error(req)
    if err is not None:
        return err

    def _do():
        req.idempotency_key = _idem_key(request, req.idempotency_key)
        owner = _owner_id(request)
        task_id, run_id = store.create_task_run(owner, req)
        _mark_engine_and_dispatch(owner, task_id, run_id, req.engine, getattr(req, 'approval_mode', None))
        run = store.get_run(run_id)
        return CreateTaskResponse(
            task_id=task_id, run_id=run_id,
            status=RunStatus(run["run_status"]), version=run["version"],
            next_action="wait_for_plan")
    return _guard(_do)


@router.get("/api/agent/runs")
def list_runs(request: Request, run_status: Optional[str] = None,
              limit: int = Query(50, ge=1, le=200)):
    def _do():
        owner = None if _is_admin(request) else _owner_id(request)
        items = store.list_runs(owner, run_status=run_status, limit=limit)
        return {"items": [
            {"run_id": r["run_id"], "task_id": r["task_id"],
             "goal": (r["goal"] or "")[:120],
             "run_status": r["run_status"],
             "result_quality": r["result_quality"],
             "approval_status": r["approval_status"],
             "execution_status": r["execution_status"],
             "version": r["version"], "attempt_id": r["attempt_id"],
             "last_event_seq": r["last_event_seq"],
             "created_at": r["created_at"], "updated_at": r["updated_at"]}
            for r in items], "total": len(items)}
    return _guard(_do)


@router.get("/api/agent/workspace")
def workspace(request: Request):
    return _guard(lambda: store.workspace_summary(
        None if _is_admin(request) else _owner_id(request)))


@router.get("/api/agent/tasks/{task_id}")
def task_detail(task_id: str, request: Request):
    def _do():
        task = _owned_task(request, task_id)
        run = store.get_run(task["active_run_id"]) if task.get("active_run_id") else None
        return {
            "task": task,
            "messages": store.list_messages(task_id),
            "active_run": _snapshot(run) if run else None,
        }
    return _guard(_do)


# ---------------------------------------------------------------- 线程/轮次
@router.get("/api/agent/threads")
def list_threads(request: Request,
                 limit: int = Query(50, ge=1, le=200),
                 offset: int = Query(0, ge=0),
                 q: Optional[str] = None):
    def _do():
        owner = None if _is_admin(request) else _owner_id(request)
        items = store.list_threads(owner, limit=limit, offset=offset, q=q)
        return {"items": items, "total": len(items),
                "limit": limit, "offset": offset}
    return _guard(_do)


@router.post("/api/agent/threads", status_code=202)
def create_thread(req: CreateThreadRequest, request: Request):
    """建线程 + 首轮（与 POST /api/agent/tasks 同口径，响应多 thread 字段）。"""
    err = _trigger_source_error(req)
    if err is not None:
        return err

    def _do():
        req.idempotency_key = _idem_key(request, req.idempotency_key)
        owner = _owner_id(request)
        task_id, run_id = store.create_task_run(owner, req)
        engine = _mark_engine_and_dispatch(owner, task_id, run_id, req.engine, getattr(req, 'approval_mode', None))
        run = store.get_run(run_id)
        return {
            "engine": engine,
            "thread_id": task_id, "task_id": task_id, "run_id": run_id,
            "turn_id": f"{task_id}:turn-1:{run_id}",
            "turn_index": int(run.get("turn_index") or 1),
            "status": run["run_status"], "version": run["version"],
            "next_action": "wait_for_plan",
            "thread": store.thread_summary(task_id),
        }
    return _guard(_do)


@router.get("/api/agent/threads/{thread_id}")
def thread_detail(thread_id: str, request: Request):
    def _do():
        _owned_task(request, thread_id)
        detail = store.get_thread(thread_id)
        if detail is None:
            raise store.NotFound("线程不存在")
        return detail
    return _guard(_do)


@router.post("/api/agent/threads/{thread_id}/turns", status_code=202)
def create_turn(thread_id: str, req: CreateTurnRequest, request: Request):
    """同线程新轮次：继承上一轮结论/成果引用进入计划上下文。"""
    def _do():
        task = _owned_task(request, thread_id)
        req.idempotency_key = _idem_key(request, req.idempotency_key)
        _tid, run_id, turn_index = store.create_turn(
            task.get("owner_id"), thread_id, req)
        engine = _mark_engine_and_dispatch(
            task.get("owner_id"), thread_id, run_id, req.engine,
            getattr(req, 'approval_mode', None))
        run = store.get_run(run_id)
        return {
            "engine": engine,
            "thread_id": thread_id, "task_id": thread_id,
            "run_id": run_id, "turn_index": turn_index,
            "turn_id": f"{thread_id}:turn-{turn_index}:{run_id}",
            "status": run["run_status"], "version": run["version"],
            "next_action": "wait_for_plan",
            "thread": store.thread_summary(thread_id),
        }
    return _guard(_do)


# ---------------------------------------------------------------- Steer
@router.post("/api/agent/runs/{run_id}/steer", status_code=202)
def steer_run(run_id: str, req: SteerRequest, request: Request):
    """运行中转向：落库 + steer.received，下一步边界注入计划上下文。

    终态运行返回 409 run_terminal；幂等键命中返回既有 steer
    （deduped=true，不重复发事件）。
    """
    def _do():
        run = _owned_run(request, run_id)
        idem = _idem_key(request, req.idempotency_key)
        steer, deduped = store.add_steer(
            run_id, req.message, idem_key=idem,
            author=_owner_id(request))
        if not deduped:
            st = run["run_status"]
            if st == "waiting_input":
                run = store.transition(
                    run_id, RunStatus.planning,
                    event_type="input.received",
                    event_payload={"steer_id": steer["steer_id"],
                                   "via": "steer"})
                agent_coordinator._dispatch_run(run)
            elif st in ("queued", "planning", "running"):
                # 派发兜底：执行线在下一步边界应用（租约防并发重复执行）
                agent_coordinator._dispatch_run(run)
        return {
            "steer_id": steer["steer_id"], "run_id": run_id,
            "thread_id": steer.get("thread_id"),
            "status": steer["status"], "deduped": deduped,
            "received_at": steer["received_at"],
            "applied_at": steer.get("applied_at"),
            "run_status": (store.get_run(run_id) or {}).get("run_status"),
        }
    return _guard(_do)


# ---------------------------------------------------------------- 会话授权
def _tool_side_effect(tool_name: str):
    try:
        from . import tools_robust
        return tools_robust.get_spec(tool_name).side_effect
    except Exception:
        return None


def _grant_audit_event(thread_id, event_type, payload):
    """授权审计事件落线程最近运行的事件流（无运行则跳过，授权行本身留痕）。"""
    detail = store.get_thread(thread_id)
    run_id = (detail or {}).get("thread", {}).get("last_run_id")
    if run_id:
        agent_events.emit(run_id, event_type, payload)


@router.post("/api/agent/threads/{thread_id}/grants", status_code=201)
def create_grant(thread_id: str, req: SessionGrantRequest, request: Request):
    """两级安全会话授权：仅 commit 类工具可授权（read/draft 本就自动放行）。"""
    def _do():
        task = _owned_task(request, thread_id)
        side_effect = _tool_side_effect(req.tool_name)
        if side_effect is None:
            return _err(f"工具 {req.tool_name} 未注册", 422, "unknown_tool")
        if side_effect != "commit":
            return _err(
                f"工具 {req.tool_name} 为 {side_effect} 类，本就自动放行，"
                "无需会话授权", 422, "grant_not_applicable")
        expires_at = req.expires_at
        if req.ttl_seconds:
            from datetime import datetime, timedelta, timezone
            expires_at = (datetime.now(timezone.utc)
                          + timedelta(seconds=req.ttl_seconds)).isoformat()
        grant, deduped = store.create_grant(
            thread_id, req.tool_name, task.get("owner_id"),
            expires_at=expires_at)
        if not deduped:
            _grant_audit_event(thread_id, "session_grant.created", {
                "grant_id": grant["grant_id"], "tool_name": req.tool_name,
                "thread_id": thread_id, "expires_at": expires_at,
                "actor": _owner_id(request)})
        return {**grant, "deduped": deduped}
    return _guard(_do)


@router.get("/api/agent/threads/{thread_id}/grants")
def list_grants(thread_id: str, request: Request):
    def _do():
        _owned_task(request, thread_id)
        items = store.list_grants(thread_id)
        return {"items": items, "total": len(items)}
    return _guard(_do)


@router.delete("/api/agent/threads/{thread_id}/grants/{tool_name}")
def revoke_grant(thread_id: str, tool_name: str, request: Request):
    def _do():
        _owned_task(request, thread_id)
        grant = store.revoke_grant(thread_id, tool_name)
        if grant is None:
            return _err("该工具无生效中的会话授权", 404, "grant_not_found")
        _grant_audit_event(thread_id, "session_grant.revoked", {
            "grant_id": grant["grant_id"], "tool_name": tool_name,
            "thread_id": thread_id, "actor": _owner_id(request)})
        return grant
    return _guard(_do)


# ---------------------------------------------------------------- 运行快照与控制
@router.get("/api/agent/runs/{run_id}")
def run_snapshot(run_id: str, request: Request):
    return _guard(lambda: _snapshot(_owned_run(request, run_id)))


def _validate_plan(plan_dict, run):
    """计划校验：优先 agent_supervisor.validate_plan（懒导入），
    缺失时回落 DTO 已完成的 DAG 校验。返回错误列表（空=通过）。"""
    try:
        from . import agent_supervisor
    except ImportError:
        return []
    validate = getattr(agent_supervisor, "validate_plan", None)
    if validate is None:
        return []
    try:
        out = validate(plan_dict, run)
    except TypeError:
        out = validate(plan_dict)
    except ValueError as e:
        return [str(e)]
    if out is None or out is True:
        return []
    if out is False:
        return ["计划校验未通过"]
    if isinstance(out, dict):
        if out.get("valid") is True or out.get("ok") is True:
            return []
        errs = out.get("errors") or []
        return [str(e) for e in errs] or (["计划校验未通过"] if out.get("valid") is False else [])
    if isinstance(out, (list, tuple)):
        return [str(e) for e in out]
    return []


@router.post("/api/agent/runs/{run_id}/plan/confirm")
def plan_confirm(run_id: str, req: PlanConfirmRequest, request: Request):
    def _do():
        run = _owned_run(request, run_id)
        if req.plan is not None:
            plan_dict = req.plan.model_dump()
            errors = _validate_plan(plan_dict, run)
            if errors:
                # 校验错误落事件流（底座唯一发射），前端可展示原因
                agent_events.emit(run_id, "run.degraded",
                                  {"phase": "plan_validation",
                                   "validation_errors": errors[:10]})
                return _err("计划校验未通过：" + "；".join(errors[:5]),
                            422, "plan_invalid")
            run = store.set_plan(run_id, plan_dict, req.expected_version)
        else:
            if int(req.expected_version) != run["version"]:
                raise store.VersionConflict(
                    f"版本冲突（期望 {req.expected_version}，当前 {run['version']}），"
                    "请刷新后重试")
            if not run.get("plan"):
                return _err("当前运行尚无计划可确认", 422, "plan_missing")
        # D7：plan 确认决策双写 agent_approvals（action=confirm_plan），
        # 原 plan.confirmed 事件与响应形态不变。
        try:
            from . import agent_approvals as _approvals_mod
            _approvals_mod.record_run_decision(
                run_id, "confirm_plan", decision="confirm",
                decided_by=_owner_id(request),
                payload={"plan_version": run.get("plan_version")})
        except Exception:
            pass
        st = run["run_status"]
        if st == "planning":
            run = store.transition(run_id, RunStatus.running,
                                   event_type="plan.confirmed",
                                   event_payload={"plan_version": run["plan_version"]})
            agent_coordinator._dispatch_run(run)
        elif st == "waiting_input":
            run = store.transition(run_id, RunStatus.planning,
                                   event_type="plan.confirmed",
                                   event_payload={"plan_version": run["plan_version"]})
            agent_coordinator._dispatch_run(run)
        elif st == "queued":
            agent_coordinator._dispatch_run(run)
        elif st == "running":
            agent_events.emit(run_id, "plan.confirmed",
                              {"plan_version": run["plan_version"]})
            agent_coordinator._dispatch_run(store.get_run(run_id))
        else:
            raise store.InvalidTransition(f"当前状态 {st} 不能确认计划")
        return _snapshot(store.get_run(run_id))
    return _guard(_do)


@router.post("/api/agent/runs/{run_id}/commands")
def run_command(run_id: str, req: CommandRequest, request: Request):
    def _do():
        _owned_run(request, run_id)
        req.idempotency_key = _idem_key(request, req.idempotency_key)
        return agent_coordinator.handle_command(run_id, req, _user(request))
    return _guard(_do)


# ---------------------------------------------------------------- 事件 SSE
@router.get("/api/agent/runs/{run_id}/events")
async def run_events(run_id: str, request: Request,
                     after_seq: int = Query(0, ge=0),
                     once: int = Query(0)):
    try:
        _owned_run(request, run_id)
    except store.NotFound:
        return _err("请求的内容不存在或已被删除", 404, "not_found")
    except PermissionError:
        return _err("请求的内容不存在或已被删除", 404, "not_found")
    last_id = request.headers.get("Last-Event-ID")
    if last_id is not None:
        try:
            after_seq = max(after_seq, int(last_id))
        except ValueError:
            pass

    def _reset_frame(reason, last_seq, task_id):
        from datetime import datetime, timezone
        ev = {
            "schema_version": 1,
            "event_id": f"evt_reset_{run_id}_{last_seq}",
            "seq": last_seq,
            "task_id": task_id or "",
            "run_id": run_id,
            "attempt_id": "",
            "step_id": None,
            "agent_role": None,
            "type": "stream.reset",
            "occurred_at": datetime.now(timezone.utc).isoformat(),
            "payload": {"reason": reason, "last_event_seq": last_seq},
        }
        # 无名帧（丝滑度 S1）：只发 id+data，type 在 JSON 内，前端
        # 单监听全量接收，命名事件注册表漏登记从结构上消失。
        return f"id: {last_seq}\ndata: {json.dumps(ev, ensure_ascii=False)}\n\n"

    def _frame(ev):
        return (f"id: {ev['seq']}\n"
                f"data: {json.dumps(ev, ensure_ascii=False)}\n\n")

    async def _stream():
        # 事件即时推送（S4）：先订阅总线再 DB 重放，订阅与重放之间
        # 的事件经队列补齐（seq 去重），无竞态缺口；队列 await 5s
        # 超时发心跳注释帧；每 10s DB 对账补拉（防总线溢出/跨进程
        # 遗漏）；终态后补一轮尾事件再关。事件真源仍为
        # agent_run_events，after_seq/Last-Event-ID 语义不变。
        import time as _time

        from . import agent_event_bus
        agent_event_bus.register_loop(asyncio.get_running_loop())
        queue = agent_event_bus.subscribe(run_id)
        cursor = after_seq
        try:
            # 游标校验：超前于服务端（库重置等）或落在已清理区间 →
            # stream.reset，前端收到后重新拉快照并以快照
            # last_event_seq 重连
            run0 = store.get_run(run_id)
            last_seq = run0["last_event_seq"] if run0 else 0
            if cursor > last_seq:
                yield _reset_frame("cursor_ahead", last_seq,
                                   run0["task_id"] if run0 else "")
                cursor = last_seq
            elif cursor > 0:
                nxt = agent_events.list_events(run_id, after_seq=cursor,
                                               limit=1)
                if nxt and nxt[0]["seq"] > cursor + 1:
                    yield _reset_frame("cursor_expired", last_seq,
                                       run0["task_id"] if run0 else "")
                    cursor = nxt[0]["seq"] - 1

            def _drain_db():
                """DB 补拉 cursor 之后事件（保序推进 cursor）。"""
                nonlocal cursor
                frames = []
                while True:
                    events = agent_events.list_events(
                        run_id, after_seq=cursor, limit=200)
                    for ev in events:
                        cursor = ev["seq"]
                        frames.append(_frame(ev))
                    if len(events) < 200:
                        return frames

            for frame in _drain_db():
                yield frame
            if once:
                return
            last_reconcile = _time.monotonic()
            while True:
                run = store.get_run(run_id)
                if run and run["run_status"] in (
                        "completed", "failed", "cancelled"):
                    # 终态后再补一轮尾事件，避免漏掉收尾事件
                    for frame in _drain_db():
                        yield frame
                    return
                timeout = 5.0
                try:
                    ev = await asyncio.wait_for(queue.get(), timeout=timeout)
                except asyncio.TimeoutError:
                    yield ": heartbeat\n\n"
                    ev = None
                if ev is not None:
                    seq = int(ev.get("seq") or 0)
                    if seq == cursor + 1:
                        cursor = seq
                        yield _frame(ev)
                    elif seq > cursor + 1:
                        # 缺口：DB 对账补拉（保序），队列事件随之去重
                        for frame in _drain_db():
                            yield frame
                    # seq <= cursor：重放/对账已覆盖，去重跳过
                now = _time.monotonic()
                if (agent_event_bus.pop_overflow(queue)
                        or now - last_reconcile >= 10.0):
                    last_reconcile = now
                    for frame in _drain_db():
                        yield frame
                if await request.is_disconnected():
                    return
        finally:
            agent_event_bus.unsubscribe(run_id, queue)

    return StreamingResponse(
        _stream(), media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no",
                 "Connection": "keep-alive"})


# ---------------------------------------------------------------- 证据与产物
@router.get("/api/agent/runs/{run_id}/evidence")
def run_evidence(run_id: str, request: Request,
                 limit: int = Query(50, ge=1, le=500),
                 offset: int = Query(0, ge=0)):
    def _do():
        _owned_run(request, run_id)
        total = store.count_evidence(run_id)
        return {"items": store.list_evidence(run_id, limit=limit, offset=offset),
                "total": total, "limit": limit, "offset": offset}
    return _guard(_do)


@router.get("/api/agent/runs/{run_id}/artifacts")
def run_artifacts(run_id: str, request: Request):
    def _do():
        _owned_run(request, run_id)
        items = store.list_artifacts(run_id)
        return {"items": items, "total": len(items)}
    return _guard(_do)


@router.get("/api/agent/runs/{run_id}/collaboration")
def run_collaboration(run_id: str, request: Request):
    """协作图：规划图（计划）与实际图（委派事件）分开返回（方案 §6.4）。"""
    def _do():
        _owned_run(request, run_id)
        from .agent_delegation import collaboration_graph, planned_graph
        return {"planned": planned_graph(run_id),
                "actual": collaboration_graph(run_id)}
    return _guard(_do)


@router.get("/api/agent/runs/{run_id}/budget-view")
def run_budget_view(run_id: str, request: Request):
    def _do():
        _owned_run(request, run_id)
        from .agent_budget_panel import run_budget_view as _view
        return _view(run_id)
    return _guard(_do)


# ---------------------------------------------------------------- 消息
def _post_message(task_id: str, req: TaskMessageRequest, request: Request):
    def _do():
        task = _owned_task(request, task_id)
        run_id = task.get("active_run_id")
        idem = _idem_key(request, req.idempotency_key)
        if idem and run_id:
            prev = store.load_checkpoint(run_id, f"message:{idem}")
            if prev:
                return prev["payload"].get("result") or {}
        # 终态运行收到补充消息：开启同线程新一轮 run 续跑（多轮续跑），
        # 而不是把消息挂在已终结运行上无声丢弃。
        if run_id:
            run0 = store.get_run(run_id)
            if run0 and run0["run_status"] in (
                    "completed", "failed", "cancelled"):
                goal = run0.get("goal") or task.get("instruction") or ""
                turn_req = CreateTurnRequest(
                    instruction=f"{goal}\n补充：{req.text}",
                    idempotency_key=idem)
                _tid, new_run_id, turn_index = store.create_turn(
                    task.get("owner_id"), task_id, turn_req)
                try:
                    agent_coordinator.dispatch_pending()
                except Exception:
                    logger.exception("补充消息新轮次派发失败"
                                     "（Outbox 将由 dispatcher 重投）")
                msgs = store.list_messages(task_id) or []
                result = {"message": msgs[-1] if msgs else
                          {"text": req.text},
                          "run_id": new_run_id,
                          "run_status": (store.get_run(new_run_id) or {})
                          .get("run_status"),
                          "turn_index": turn_index}
                if idem:
                    store.save_checkpoint(
                        new_run_id, f"message:{idem}", {"result": result})
                return result
        msg = store.add_message(task_id, run_id, _owner_id(request),
                                req.text, req.attachment_ids)
        run_status = None
        if run_id:
            run = store.get_run(run_id)
            if run and run["run_status"] == "waiting_input":
                # D7/D9：waiting_input 答复双写 approvals（action=
                # input_reply，agent_messages 保留原流水），往返计数
                # 同步落账；达上限仍缺项的降级收尾由 supervisor 在
                # 续跑时按计数判定（input.gave_up 事件）。
                try:
                    from . import agent_approvals as _approvals_mod
                    _approvals_mod.record_input_reply(
                        run_id, decided_by=_owner_id(request),
                        message_id=msg.get("id") or "", text=req.text)
                except Exception:
                    pass
                run = store.transition(run_id, RunStatus.planning,
                                       event_type="input.received",
                                       event_payload={"message_id": msg["id"]})
                agent_coordinator._dispatch_run(run)
            elif run and run["run_status"] in ("planning", "running"):
                # 补充条件触发重规划：重新派发，supervisor 读新消息后
                # set_plan 发 plan.revised（新增 commit 步骤时门控回 planning）
                agent_coordinator._dispatch_run(run)
            run_status = (store.get_run(run_id) or {}).get("run_status")
        result = {"message": msg, "run_id": run_id, "run_status": run_status}
        if idem and run_id:
            store.save_checkpoint(run_id, f"message:{idem}", {"result": result})
        return result
    return _guard(_do)


@router.post("/api/agent/tasks/{task_id}/messages")
def post_message_agent(task_id: str, req: TaskMessageRequest, request: Request):
    return _post_message(task_id, req, request)


@router.post("/api/taskcenter/tasks/{task_id}/messages")
def post_message_taskcenter(task_id: str, req: TaskMessageRequest,
                            request: Request):
    return _post_message(task_id, req, request)


# ---------------------------------------------------------------- 审批决策
_VALIDATION_CODES = {409: "version_conflict", 412: "resource_changed",
                     410: "approval_expired", 404: "not_found",
                     403: "forbidden"}


@router.post("/api/agent/approvals/{approval_id}/decision")
def approval_decision(approval_id: str, req: ApprovalDecisionRequest,
                      request: Request):
    """审批决策改调 P1 审批引擎（agent_approvals）：

    validate_decision 收口状态码（artifact 漂移 409「内容已变化，
    需要重新确认」、资源版本变化 412、过期 410、重复决策 409）；
    approve→approve_and_execute（guarded_write 站内写 + action.receipt
    + commit 完成点清 pending_action）；reject→reject_action；
    edit→edit_action。引擎成功后运行回 running 并派发续跑——
    pending_action 已清且 commit 步骤已落完成点，supervisor 续跑
    跳过该步骤，不重复执行同一动作。
    """
    def _do():
        from . import agent_approvals
        approval = store.get_approval(approval_id)
        if approval is None:
            raise store.NotFound("审批不存在")
        run = _owned_run(request, approval["run_id"])
        run_id = run["run_id"]
        idem = _idem_key(request, req.idempotency_key)
        if idem:
            prev = store.load_checkpoint(run_id, f"approval-decision:{idem}")
            if prev:
                return prev["payload"].get("result") or {}
        # 以 JSON 形态传决策请求（decision 为纯字符串值，供引擎校验口径）
        decision_req = req.model_dump(mode="json")
        ok, status, message = agent_approvals.validate_decision(
            approval, decision_req)
        if not ok:
            return _err(message, status,
                        _VALIDATION_CODES.get(status, "approval_error"))
        actor = _user(request)
        result = None
        if req.decision == ApprovalDecision.approve:
            out = agent_approvals.approve_and_execute(
                approval_id, actor, decision_req)
            http_status = int(out.get("http_status") or 200)
            if not out.get("ok") and http_status >= 400:
                return _err(out.get("message") or "审批执行失败",
                            http_status,
                            _VALIDATION_CODES.get(http_status,
                                                  "approval_error"))
            run = store.get_run(run_id)
            if out.get("ok") and run and run["run_status"] == "waiting_approval":
                run = store.transition(
                    run_id, RunStatus.running, approval_status="approved",
                    event_type="approval.decided",
                    event_payload={"approval_id": approval_id,
                                   "decision": "approve",
                                   "execution_status": out.get("execution_status")})
                agent_coordinator._dispatch_run(run)
            elif run and run["run_status"] != "waiting_approval":
                store.update_run_meta(run_id, approval_status="approved")
            result = {
                "approval": store.get_approval(approval_id),
                "run_id": run_id,
                "run_status": (store.get_run(run_id) or {}).get("run_status"),
                "approval_status": "approved",
                "execution_status": out.get("execution_status"),
                "executed": out.get("executed"),
                "receipts": out.get("receipts") or [],
                "business_ref": out.get("business_ref"),
                "message": out.get("message") or "",
            }
            if out.get("execution_status") == "unknown":
                if idem:
                    store.save_checkpoint(run_id, f"approval-decision:{idem}",
                                          {"result": result})
                return JSONResponse(status_code=202, content=result)
        elif req.decision == ApprovalDecision.reject:
            out = agent_approvals.reject_action(approval_id, actor,
                                                reason=req.reason)
            if not out.get("ok"):
                hs = int(out.get("http_status") or 409)
                return _err(out.get("message") or "审批决策失败", hs,
                            _VALIDATION_CODES.get(hs, "approval_error"))
            result = {
                "approval": out.get("approval"),
                "run_id": run_id,
                "run_status": out.get("run_status"),
                "approval_status": "rejected",
                "replanning": out.get("replanning"),
            }
        else:  # edit
            if req.edited_content is None:
                return _err("编辑决策需要提供 edited_content", 422,
                            "edited_content_missing")
            out = agent_approvals.edit_action(
                approval_id, actor, req.edited_content, reason=req.reason)
            if not out.get("ok"):
                hs = int(out.get("http_status") or 409)
                return _err(out.get("message") or "审批编辑失败", hs,
                            _VALIDATION_CODES.get(hs, "approval_error"))
            result = {
                "approval": out.get("approval"),
                "superseded_approval_id": out.get("superseded_approval_id"),
                "artifact": out.get("artifact"),
                "run_id": run_id,
                "run_status": out.get("run_status"),
                "approval_status": "pending",
            }
        if idem:
            store.save_checkpoint(run_id, f"approval-decision:{idem}",
                                  {"result": result})
        return result
    return _guard(_do)
