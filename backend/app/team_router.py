"""Agent 团队中心路由（domain-team-center）。

挂载方式（协调者合并 main.py）：
    from .team_router import router as _team_center_router
    app.include_router(_team_center_router)

端点（运营端，operator+admin 可用，不在 auth ADMIN_ONLY 内）：
    GET  /api/team/overview                    团队总览
    GET  /api/team/agents/{agent_id}/workbench Agent 工作台
    GET  /api/team/pipelines                   协作流水线
    GET  /api/team/runs/{run_id}/replay        运行回放
    GET  /api/team/resident/{domain}           业务域驻场卡
    POST /api/team/supervisor/today            Supervisor 生成今日待办
    GET  /api/team/supervisor/todos            待办列表（?status=&date=）
    POST /api/team/supervisor/todos/{id}/approve 批准（按类型执行动作）
    POST /api/team/supervisor/todos/{id}/reject  驳回留痕
    GET  /api/team/graph                       协作图结构
    GET  /api/team/channels                    渠道适配器状态与计数

注意：与 main.py 既有 /api/team/run、/api/team/runs、/api/team/runs/{id}
并存不冲突（本路由不重复定义这些路径）。
"""
from typing import Optional

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from .services import team as team_svc

router = APIRouter(tags=["team-center"])


def _err(code, message, status):
    return JSONResponse(status_code=status,
                        content={"error": {"code": code, "message": message}})


def _actor(request: Request, fallback: str = "") -> str:
    user = getattr(request.state, "user", None) or {}
    return user.get("username") or fallback or "operator"


class TodoDecisionRequest(BaseModel):
    approver: str = ""
    note: str = ""


@router.get("/api/team/overview")
def team_overview():
    return team_svc.overview()


@router.get("/api/team/agents/{agent_id}/workbench")
def agent_workbench(agent_id: str):
    try:
        return team_svc.workbench(agent_id)
    except team_svc.TeamNotFound as e:
        return _err("not_found", str(e), 404)


@router.get("/api/team/pipelines")
def team_pipelines():
    return team_svc.pipelines()


@router.get("/api/team/runs/{run_id}/replay")
def run_replay(run_id: str):
    try:
        return team_svc.replay(run_id)
    except team_svc.TeamNotFound as e:
        return _err("not_found", str(e), 404)


@router.get("/api/team/resident/{domain}")
def resident(domain: str):
    try:
        return team_svc.resident(domain)
    except team_svc.TeamNotFound as e:
        return _err("not_found", str(e), 404)


class ProposalIgnoreRequest(BaseModel):
    reason: str = "其他"


@router.post("/api/team/proposals/{proposal_id}/ignore")
def ignore_proposal(proposal_id: str, req: ProposalIgnoreRequest,
                    request: Request):
    try:
        return team_svc.ignore_proposal(proposal_id, req.reason,
                                        _actor(request))
    except team_svc.TeamNotFound as e:
        return _err("not_found", str(e), 404)
    except team_svc.TeamConflict as e:
        return _err("conflict", str(e), 409)


@router.post("/api/team/supervisor/today")
def supervisor_today():
    return team_svc.generate_today()


@router.get("/api/team/supervisor/todos")
def supervisor_todos(status: str = "", date: str = ""):
    return team_svc.list_todos(status=status, todo_date=date)


@router.post("/api/team/supervisor/todos/{todo_id}/approve")
def supervisor_approve(todo_id: str, req: TodoDecisionRequest, request: Request):
    try:
        return team_svc.approve_todo(todo_id, actor=_actor(request, req.approver),
                                     note=req.note)
    except team_svc.TeamNotFound as e:
        return _err("not_found", str(e), 404)
    except team_svc.TeamConflict as e:
        return _err("conflict", str(e), 409)


@router.post("/api/team/supervisor/todos/{todo_id}/reject")
def supervisor_reject(todo_id: str, req: TodoDecisionRequest, request: Request):
    try:
        return team_svc.reject_todo(todo_id, actor=_actor(request, req.approver),
                                    note=req.note)
    except team_svc.TeamNotFound as e:
        return _err("not_found", str(e), 404)
    except team_svc.TeamConflict as e:
        return _err("conflict", str(e), 409)


@router.get("/api/team/graph")
def team_graph():
    return team_svc.graph()


@router.get("/api/team/channels")
def team_channels():
    return team_svc.channels()
