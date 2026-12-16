"""自我更新 API：管理端治理面（/api/admin/self-update/*，ADMIN_ONLY
中间件已覆盖 /api/admin/ 前缀）+ 运营端摘要（/api/self-update/summary）。
"""
from __future__ import annotations

import logging

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from . import integrator, service, store

logger = logging.getLogger("commercepilot.self_update.router")
router = APIRouter(tags=["self-update"])


def _err(message, status=422, code="self_update_error"):
    return JSONResponse(status_code=status,
                        content={"error": {"code": code, "message": message}})


def _actor(request: Request) -> str:
    user = getattr(request.state, "user", None) or {}
    return str(user.get("username") or "admin")


class DecisionBody(BaseModel):
    note: str = ""


class ConfigBody(BaseModel):
    period_days: int | None = None
    auto_integrate: bool | None = None
    auto_min_score: float | None = None
    categories: list[str] | None = None
    sandbox_timeout_s: int | None = None
    max_sandbox_per_run: int | None = None
    proposal_min_score: float | None = None


@router.get("/api/admin/self-update/overview")
def overview():
    runs = store.list_runs(limit=5)
    proposals = store.list_proposals(limit=100)
    by_status: dict[str, int] = {}
    for p in proposals:
        by_status[p["status"]] = by_status.get(p["status"], 0) + 1
    return {"config": store.get_config(), "runs": runs,
            "proposal_counts": by_status,
            "integrations": store.list_integrations(limit=10)}


@router.get("/api/admin/self-update/runs")
def runs(limit: int = 20):
    return {"runs": store.list_runs(limit=limit)}


@router.get("/api/admin/self-update/candidates")
def candidates(run_id: str | None = None, limit: int = 100):
    return {"candidates": store.list_candidates(run_id=run_id, limit=limit)}


@router.get("/api/admin/self-update/proposals")
def proposals(status: str | None = None, limit: int = 100):
    return {"proposals": store.list_proposals(status=status, limit=limit)}


@router.get("/api/admin/self-update/proposals/{proposal_id}")
def proposal_detail(proposal_id: str):
    p = store.get_proposal(proposal_id)
    if not p:
        return _err("提案不存在", 404, "not_found")
    p["candidate"] = store.get_candidate(p["candidate_id"])
    return p


@router.post("/api/admin/self-update/scout/run")
def scout_run(with_sandbox: bool = True):
    return service.run_scout("manual", with_sandbox=with_sandbox)


@router.post("/api/admin/self-update/candidates/{candidate_id}/proposal")
def candidate_proposal(candidate_id: str):
    try:
        return service.create_proposal_from_candidate(candidate_id)
    except ValueError as exc:
        return _err(str(exc))


@router.post("/api/admin/self-update/proposals/{proposal_id}/sandbox")
def proposal_sandbox(proposal_id: str):
    try:
        return service.run_sandbox_for_proposal(proposal_id)
    except ValueError as exc:
        return _err(str(exc))


@router.post("/api/admin/self-update/proposals/{proposal_id}/approve")
def proposal_approve(proposal_id: str, body: DecisionBody, request: Request):
    try:
        return service.approve_proposal(proposal_id, _actor(request), body.note)
    except ValueError as exc:
        return _err(str(exc))


@router.post("/api/admin/self-update/proposals/{proposal_id}/reject")
def proposal_reject(proposal_id: str, body: DecisionBody, request: Request):
    try:
        return service.reject_proposal(proposal_id, _actor(request), body.note)
    except ValueError as exc:
        return _err(str(exc))


@router.post("/api/admin/self-update/proposals/{proposal_id}/integrate")
def proposal_integrate(proposal_id: str, request: Request):
    try:
        return integrator.integrate(proposal_id, _actor(request))
    except ValueError as exc:
        return _err(str(exc))


@router.post("/api/admin/self-update/proposals/{proposal_id}/rollback")
def proposal_rollback(proposal_id: str, request: Request):
    try:
        return integrator.rollback(proposal_id, _actor(request))
    except ValueError as exc:
        return _err(str(exc))


@router.get("/api/admin/self-update/integrations")
def integrations(limit: int = 50):
    return {"integrations": store.list_integrations(limit=limit)}


@router.get("/api/admin/self-update/config")
def get_config():
    return {"config": store.get_config()}


@router.put("/api/admin/self-update/config")
def put_config(body: ConfigBody, request: Request):
    patch = {k: v for k, v in body.model_dump().items() if v is not None}
    return {"config": store.set_config(patch, _actor(request))}


@router.get("/api/self-update/summary")
def summary():
    return service.ops_summary()
