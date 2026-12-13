"""自动化 API router（由协调者在 main.py 接线 include_router）。"""
from datetime import datetime, timezone

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from . import automation, db

router = APIRouter(tags=["automation"])


def _err(code, message, status):
    return JSONResponse(status_code=status, content={"error": {"code": code, "message": message}})


@router.get("/api/automation/logs")
def automation_logs(limit: int = 100, task: str = ""):
    items = db.list_automation_logs(limit=limit, task=task)
    return {"items": items, "total": len(items),
            "enabled": automation.automation_enabled(),
            "tasks": list(automation.TASKS),
            "task_enabled": {t: automation.task_enabled(t) for t in automation.TASKS},
            "intervals": {t: automation.task_interval(t) for t in automation.TASKS}}


@router.get("/api/automation/reports")
def automation_reports(kind: str = "analysis", limit: int = 50):
    items = db.list_reports(kind=kind, limit=limit)
    return {"items": [{k: v for k, v in r.items() if k != "markdown"} for r in items],
            "total": len(items)}


@router.get("/api/automation/reports/{rid}/export")
def export_report(rid: str):
    for r in db.list_reports(kind="", limit=500):
        if r["id"] == rid:
            return {"report_id": rid, "kind": r["kind"], "format": "markdown",
                    "markdown": r["markdown"], "payload": r["payload"]}
    return _err("not_found", "报告不存在", 404)


@router.post("/api/automation/report/{aid}")
def generate_report(aid: str):
    try:
        return automation.generate_analysis_report(aid)
    except ValueError as e:
        return _err("not_found", str(e), 404)


@router.get("/api/automation/proposals")
def automation_proposals(status: str = ""):
    items = db.list_proposals(status=status)
    return {"items": items, "total": len(items)}


class DecideRequest(BaseModel):
    decision: str            # approved | rejected
    decided_by: str = "human"


@router.post("/api/automation/proposals/{pid}/decide")
def decide_proposal(pid: str, req: DecideRequest, request: Request):
    if req.decision not in ("approved", "rejected"):
        return _err("validation_error", "decision 必须是 approved 或 rejected", 422)
    p = db.get_proposal(pid)
    if not p:
        return _err("not_found", "提案不存在", 404)
    if p["status"] != "pending":
        return _err("conflict", f"提案已{ p['status'] }，不可重复决策", 409)
    now = datetime.now(timezone.utc).isoformat()
    # 决策人绑定登录态（独立 router 测试无会话时回退请求体）
    user = getattr(request.state, "user", None) or {}
    decided_by = user.get("username") or req.decided_by
    if not db.decide_proposal(pid, req.decision, decided_by, now):
        return _err("conflict", "提案状态已变更", 409)
    return db.get_proposal(pid)


@router.post("/api/automation/run/{task}")
def run_automation_task(task: str):
    if task not in automation.TASKS:
        return _err("validation_error", f"task 必须是 {list(automation.TASKS)} 之一", 422)
    return automation.run_once(task)
