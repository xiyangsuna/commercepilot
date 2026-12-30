"""Codex 内核路由：发问/steer/interrupt/审批决定/指标（挂既有鉴权）。

默认 engine=codex（P1 验收后）；engine=model_loop 显式回退既有
派发路径。事件流经既有 agent_run_events + SSE 通道消费，本路由
只负责控制面与指标汇总。
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from . import agent_run_store as store
from .agent_dto import CreateTaskRequest
from .codex_kernel import engine_switch

router = APIRouter(prefix="/api/codex", tags=["codex-kernel"])


class CreateCodexRunRequest(BaseModel):
    instruction: str = Field(min_length=1, max_length=4000)
    engine: Optional[str] = None
    title: Optional[str] = None
    approval_mode: Optional[str] = None
    # 触发源登记（D10）：问 Agent 抽屉传 ask_agent，工作台页面传 page；
    # 缺省按 page 登记（本入口的调用方均为页面内交互）。
    trigger_source: Optional[str] = None


class ApprovalModeRequest(BaseModel):
    mode: str  # per_item|off（session 为前端会话档，不落库）


class SteerRequest(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


class DecideRequest(BaseModel):
    decision: str  # accept|decline|cancel


class McpToggleRequest(BaseModel):
    server: str
    enabled: bool


def _user(request: Request) -> dict:
    return getattr(request.state, "user", None) or {}


def _owner_id(request: Request) -> str:
    u = _user(request)
    return str(u.get("username") or u.get("id") or "owner")


def _is_admin(request: Request) -> bool:
    u = _user(request)
    return bool(u.get("is_superuser")) or u.get("role") in ("admin", "owner")


def _owned_run(request: Request, run_id: str) -> dict:
    run = store.get_run(run_id)
    if run is None:
        raise KeyError(f"运行不存在: {run_id}")
    store.assert_run_owner(run, _user(request))
    return run


def _cost_of(run_id: str):
    try:
        from .codex_kernel import cost_ledger
        return cost_ledger.run_cost(run_id)
    except Exception:
        return None


def _err(message: str, status: int = 422) -> dict:
    from fastapi.responses import JSONResponse
    return JSONResponse(status_code=status,
                        content={"error": {"code": "codex_kernel_error",
                                           "message": message}})


def _metrics(run_id: str) -> dict:
    from . import agent_events
    events = agent_events.list_events(run_id, after_seq=0, limit=5000)
    stamps, seqs = [], []
    types: dict[str, int] = {}
    for e in events:
        seqs.append(e["seq"])
        types[e["type"]] = types.get(e["type"], 0) + 1
        try:
            stamps.append(datetime.fromisoformat(e["occurred_at"]).timestamp())
        except Exception:
            pass
    gaps = [b - a for a, b in zip(stamps, stamps[1:])]
    content_types = {"reasoning_delta", "message_delta", "plan_delta",
                     "plan_updated", "host_heartbeat", "delegate_commentary"}
    first_content = None
    if stamps:
        t0 = stamps[0]
        for e, ts in zip(events, stamps):
            if e["type"] in content_types:
                first_content = round(ts - t0, 3)
                break
    # 审批后首进度：approval_decided → 下一条内容/心跳事件间隔
    ack_to_progress = None
    for i, e in enumerate(events):
        if e["type"] == "approval_decided" and i < len(stamps):
            for e2, ts2 in zip(events[i+1:], stamps[i+1:]):
                if e2["type"] in content_types:
                    ack_to_progress = round(ts2 - stamps[i], 3)
                    break
            break
    return {
        "approval_to_first_progress_s": ack_to_progress,
        "budgets": {"first_content_s_max": 2.0, "max_silence_s_max": 6.0,
                    "approval_ack_s_max": 1.0, "heartbeat_s": 2.0},
        "budget_pass": {
            "first_content": None if first_content is None else first_content <= 2.0,
            "max_silence": None if not gaps else max(gaps) <= 6.0},
        "event_count": len(events),
        "seq_monotonic": seqs == sorted(seqs) and len(seqs) == len(set(seqs)),
        "seq_contiguous": seqs == list(range(1, len(seqs) + 1)) if seqs else True,
        "max_silence_s": round(max(gaps), 3) if gaps else None,
        "first_content_s": first_content,
        "event_types": types,
        "reasoning_delta_count": types.get("reasoning_delta", 0),
        "delegate_commentary_count": types.get("delegate_commentary", 0),
        "heartbeat_count": types.get("host_heartbeat", 0),
    }


@router.post("/runs")
def create_run(req: CreateCodexRunRequest, request: Request):
    try:
        owner = _owner_id(request)
        task_req = CreateTaskRequest(
            instruction=req.instruction, title=req.title, engine=req.engine,
            trigger_source=req.trigger_source or "page")
        task_id, run_id = store.create_task_run(owner, task_req)
        engine = engine_switch.ensure_run_engine(
            run_id, task_id, owner, req.engine)
        from .codex_kernel import approval_mode as _am
        mode = _am.register_run_mode(run_id, owner, req.approval_mode)
        from . import agent_coordinator
        agent_coordinator.dispatch_pending()
        return {"task_id": task_id, "run_id": run_id, "engine": engine,
                "approval_mode": mode, "run_status": "queued"}
    except Exception as e:
        return _err(f"{type(e).__name__}: {e}"[:300])


@router.get("/approval-mode")
def get_approval_mode(request: Request):
    from .codex_kernel import approval_mode as _am
    return {"mode": _am.get_persisted_mode(_owner_id(request))}


@router.put("/approval-mode")
def put_approval_mode(req: ApprovalModeRequest, request: Request):
    try:
        from .codex_kernel import approval_mode as _am
        return {"mode": _am.set_persisted_mode(_owner_id(request), req.mode)}
    except ValueError as e:
        return _err(str(e))


@router.get("/runs/{run_id}")
def run_detail(run_id: str, request: Request):
    try:
        run = _owned_run(request, run_id)
        cmap = engine_switch.get_run_map(run_id) or {}
        approvals = store.list_approvals(run_id)
        evidence = store.list_evidence(run_id, limit=100)
        return {
            "run_id": run_id, "task_id": run.get("task_id"),
            "run_status": run.get("run_status"),
            "result_quality": run.get("result_quality"),
            "approval_status": run.get("approval_status"),
            "stop_reason": run.get("stop_reason"),
            "engine": cmap.get("engine") or "model_loop",
            "codex_thread_id": cmap.get("codex_thread_id"),
            "codex_turn_id": cmap.get("codex_turn_id"),
            "credits": cmap.get("credits"),
            "terminal_state": cmap.get("terminal_state"),
            "metrics": _metrics(run_id),
            "evidence_count": len(evidence),
            "approvals": approvals,
            "budget": store.get_budget(run_id),
            "cost": _cost_of(run_id),
        }
    except KeyError as e:
        return _err(str(e), 404)
    except Exception as e:
        return _err(f"{type(e).__name__}: {e}"[:300])


@router.post("/runs/{run_id}/steer")
def steer_run(run_id: str, req: SteerRequest, request: Request):
    try:
        _owned_run(request, run_id)
        from .codex_kernel.supervisor import get_supervisor
        return get_supervisor().steer(run_id, req.text)
    except KeyError as e:
        return _err(str(e), 404)
    except Exception as e:
        return _err(f"{type(e).__name__}: {e}"[:300])


@router.post("/runs/{run_id}/interrupt")
def interrupt_run(run_id: str, request: Request):
    try:
        _owned_run(request, run_id)
        from .codex_kernel.supervisor import get_supervisor
        return get_supervisor().interrupt(run_id)
    except KeyError as e:
        return _err(str(e), 404)
    except Exception as e:
        return _err(f"{type(e).__name__}: {e}"[:300])


@router.get("/runs/{run_id}/approvals")
def run_approvals(run_id: str, request: Request):
    try:
        _owned_run(request, run_id)
        return {"approvals": store.list_approvals(run_id)}
    except KeyError as e:
        return _err(str(e), 404)
    except Exception as e:
        return _err(f"{type(e).__name__}: {e}"[:300])


@router.post("/approvals/{approval_id}/decide")
def decide_approval(approval_id: str, req: DecideRequest,
                    request: Request):
    try:
        approval = store.get_approval(approval_id)
        if approval is None:
            return _err(f"审批不存在: {approval_id}", 404)
        _owned_run(request, approval["run_id"])
        from .codex_kernel.supervisor import get_supervisor
        bridge = get_supervisor().approvals
        action = approval.get("action") or {}
        if action.get("kind") == "mcp_elicitation":
            result = bridge.decide(approval_id, req.decision,
                                   decided_by=_owner_id(request))
            return result
        # 草稿/写提案发布审批：走既有审批执行语义
        result = bridge.decide_draft(approval_id, req.decision,
                                     decided_by=_owner_id(request))
        try:
            from . import agent_events
            agent_events.emit(approval["run_id"], "approval_decided", {
                "approval_id": approval_id, "decision": req.decision,
                "decided_by": _owner_id(request),
                "artifact_hash": approval.get("artifact_hash") or "",
                "kind": action.get("kind")}, agent_role="codex_kernel")
        except Exception:
            pass
        # 草稿审批决定后推进 run 终态（waiting_approval → completed/failed）
        _advance_after_draft_decision(approval["run_id"], req.decision)
        return {"approval_id": approval_id, "decision": req.decision,
                "result": result}
    except KeyError as e:
        return _err(str(e), 404)
    except ValueError as e:
        return _err(str(e))
    except Exception as e:
        return _err(f"{type(e).__name__}: {e}"[:300])


def _advance_after_draft_decision(run_id: str, decision: str) -> None:
    run = store.get_run(run_id)
    if run is None or run["run_status"] != "waiting_approval":
        return
    pending = [a for a in store.list_approvals(run_id)
               if a.get("status") == "pending"]
    if pending:
        return
    try:
        store.transition(run_id, "running",
                         stop_reason="draft_decided")
        store.transition(run_id, "completed",
                         stop_reason=f"draft_{decision}")
        engine_switch.update_run_map(run_id, status="completed",
                                     terminal_state="completed")
    except Exception:
        pass
    # M1 记忆沉淀：草稿驳回/编辑信号决定后才产生，补一次判定
    # （幂等，失败不影响审批结果）
    try:
        from .codex_kernel import memory_adapter
        memory_adapter.sediment_after_draft_decision(run_id)
    except Exception:
        pass


@router.get("/toolset")
def toolset(request: Request):
    from .codex_kernel import responses_router
    records = responses_router.latest_toolset_records()
    return {"assertion": responses_router.toolset_assertion(records),
            "records": records[-5:]}


@router.get("/supervisor/status")
def supervisor_status(request: Request):
    if not _is_admin(request):
        return _err("需要管理员权限", 403)
    from .codex_kernel.supervisor import get_supervisor
    return get_supervisor().status()


@router.post("/supervisor/kill")
def supervisor_kill(req: McpToggleRequest, request: Request):
    """故障注入：杀 app-server 进程（server 字段填 owner_id）。"""
    if not _is_admin(request):
        return _err("需要管理员权限", 403)
    from .codex_kernel.supervisor import get_supervisor
    killed = get_supervisor().kill_process(req.server)
    return {"owner_id": req.server, "killed": killed}


@router.post("/mcp-toggle")
def mcp_toggle(req: McpToggleRequest, request: Request):
    """逐域开关：启用/停用某 MCP server（六域，DB 持久）。单域关闭
    时该域工具返回诚实 needs_config，delegate 白名单剔除该域工具。"""
    if not _is_admin(request):
        return _err("需要管理员权限", 403)
    from .mcp_servers import base, registry
    if req.server not in registry.SERVERS:
        return _err(f"未知 MCP server: {req.server}", 422)
    base.set_server_enabled(req.server, req.enabled)
    return {"server": req.server, "enabled": req.enabled,
            "toggles": {s: base.server_enabled(s)
                        for s in registry.SERVERS}}


@router.get("/mcp-toggles")
def mcp_toggles(request: Request):
    if not _is_admin(request):
        return _err("需要管理员权限", 403)
    from .mcp_servers import base, registry
    return {"toggles": {s: base.server_enabled(s)
                        for s in registry.SERVERS},
            "approval_bridge_healthy": base.bridge_healthy(),
            "delegate_hang_s": base.delegate_hang_s()}


@router.post("/approval-bridge-toggle")
def approval_bridge_toggle(req: McpToggleRequest, request: Request):
    """故障注入：审批桥健康开关（enabled=false 时写工具降级只落草稿）。"""
    if not _is_admin(request):
        return _err("需要管理员权限", 403)
    from .mcp_servers import base
    base.set_bridge_healthy(req.enabled)
    return {"approval_bridge_healthy": base.bridge_healthy()}


@router.post("/delegate-hang")
def delegate_hang(req: McpToggleRequest, request: Request):
    """故障注入：delegate 挂死模拟（server 字段填挂死秒数）。"""
    if not _is_admin(request):
        return _err("需要管理员权限", 403)
    from .mcp_servers import base
    try:
        seconds = float(req.server)
    except (TypeError, ValueError):
        return _err("server 字段须为挂死秒数", 422)
    base.set_delegate_hang_s(seconds if req.enabled else 0.0)
    return {"delegate_hang_s": base.delegate_hang_s()}


class BudgetConfigRequest(BaseModel):
    credits: Optional[float] = None
    tokens: Optional[int] = None


@router.get("/budget-config")
def budget_config(request: Request):
    """预算缰绳上限查询（env > PG 配置 > 默认，含来源标注）。"""
    if not _is_admin(request):
        return _err("需要管理员权限", 403)
    from .codex_kernel import cost_ledger, moat
    return {"limits": cost_ledger.budget_limits(),
            "moat_switches": moat.switches(),
            "fault_bad_evidence_ref": moat.fault_bad_ref()}


@router.post("/budget-config")
def set_budget_config(req: BudgetConfigRequest, request: Request):
    """预算上限配置（PG 持久，下一 run 生效；验收注入低预算用）。"""
    if not _is_admin(request):
        return _err("需要管理员权限", 403)
    from .codex_kernel import cost_ledger
    if req.credits is not None:
        cost_ledger.set_budget_config("budget_credits", req.credits)
    if req.tokens is not None:
        cost_ledger.set_budget_config("budget_tokens", req.tokens)
    return {"limits": cost_ledger.budget_limits()}


@router.get("/runs/{run_id}/cost")
def run_cost(run_id: str, request: Request):
    """成本账本逐 run 查询（credits/token 分项/预算超限记录）。"""
    try:
        _owned_run(request, run_id)
        from .codex_kernel import cost_ledger
        cost = cost_ledger.run_cost(run_id)
        if cost is None:
            return _err(f"成本账本无记录: {run_id}", 404)
        return {"cost": cost}
    except KeyError as e:
        return _err(str(e), 404)
    except Exception as e:
        return _err(f"{type(e).__name__}: {e}"[:300])


@router.post("/fault-bad-evidence-ref")
def fault_bad_evidence_ref(req: McpToggleRequest, request: Request):
    """故障注入：结论注入不存在的 evidence_ref，验证 Critic 打回。"""
    if not _is_admin(request):
        return _err("需要管理员权限", 403)
    from .codex_kernel import moat
    moat.set_fault_bad_ref(req.enabled)
    return {"fault_bad_evidence_ref": moat.fault_bad_ref()}
