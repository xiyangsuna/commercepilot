"""真实店铺最小闭环管理 API（admin-only，审计留痕）。

只写 CommercePilot 内部登记表；不写链动小铺外部状态、不代操作。
"""
from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from . import audit

router = APIRouter(tags=["real-store-loop"])


def _err(code, message, status):
    return JSONResponse(status_code=status,
                        content={"error": {"code": code,
                                           "message": message}})


def _require_admin(request: Request):
    from .auth import auth_enabled, is_admin_like
    if not auth_enabled():
        return None
    user = getattr(request.state, "user", None) or {}
    if not is_admin_like(user.get("role", "")):
        return _err("forbidden", "真实闭环仅限 admin 角色", 403)
    return None


def _actor(request: Request) -> str:
    user = getattr(request.state, "user", None) or {}
    return user.get("username") or "admin"


def _audit(request, action, target_id, detail):
    user = getattr(request.state, "user", None) or {}
    audit.record(_actor(request), user.get("role") or "admin", action,
                 "real_store_loop", target_id, detail,
                 ip=request.client.host if request.client else "")


class RegisterReq(BaseModel):
    surface: str
    task_type: str
    title: str
    draft_text: str
    baseline_snapshot: str = ""
    product: str = ""
    run_id: str | None = None
    baseline_minutes: float | None = None
    credits: float | None = None
    model_id: str = ""
    prompt_version: str = ""
    input_snapshot: dict | None = None
    prediction: dict | None = None
    baseline_date: str = ""
    baseline_source: str = ""
    baseline_method: str = ""


class ApproveReq(BaseModel):
    final_text: str
    manual_grade: str | None = None
    review_seconds: float | None = None
    baseline_minutes: float | None = None
    credits: float | None = None
    decision_reason: str = ""
    edit_seconds: float | None = None
    publish_seconds: float | None = None


class UseReq(BaseModel):
    used_location: str
    used_at: str | None = None
    platform: str = ""
    external_id: str = ""
    external_url: str = ""


class SkipReq(BaseModel):
    reason: str


class BackfillReq(BaseModel):
    outcome: dict | None = None
    note: str = ""
    truth: dict | None = None
    truth_source: str = ""
    severe_escape: bool = False
    rollback_minutes: float | None = None


@router.get("/api/real-store/dashboard")
def dashboard(request: Request):
    if (deny := _require_admin(request)):
        return deny
    from . import real_store_loop as rs
    return rs.dashboard()


@router.get("/api/real-store/tasks")
def tasks(request: Request, status: str = ""):
    if (deny := _require_admin(request)):
        return deny
    from . import real_store_loop as rs
    return {"tasks": rs.list_tasks(status=status.strip() or None)}


@router.post("/api/real-store/tasks")
def register(req: RegisterReq, request: Request):
    if (deny := _require_admin(request)):
        return deny
    from . import real_store_loop as rs
    try:
        t = rs.register_task(owner_id=_actor(request), **req.model_dump())
    except ValueError as e:
        return _err("invalid", str(e), 400)
    _audit(request, "register", t["task_id"],
           {"surface": t["surface"], "task_type": t["task_type"]})
    return t


@router.post("/api/real-store/tasks/{task_id}/approve")
def approve(task_id: str, req: ApproveReq, request: Request):
    if (deny := _require_admin(request)):
        return deny
    from . import real_store_loop as rs
    try:
        t = rs.approve_task(task_id, actor=_actor(request),
                            **req.model_dump())
    except KeyError:
        return _err("not_found", "任务不存在", 404)
    except ValueError as e:
        return _err("invalid", str(e), 400)
    _audit(request, "approve", task_id, {"grade": t["grade"]})
    return t


@router.post("/api/real-store/tasks/{task_id}/use")
def use(task_id: str, req: UseReq, request: Request):
    if (deny := _require_admin(request)):
        return deny
    from . import real_store_loop as rs
    try:
        t = rs.register_use(task_id, **req.model_dump())
    except KeyError:
        return _err("not_found", "任务不存在", 404)
    except ValueError as e:
        return _err("invalid", str(e), 400)
    _audit(request, "register_use", task_id,
           {"used_location": t["used_location"]})
    return t


@router.post("/api/real-store/tasks/{task_id}/backfill")
def backfill(task_id: str, req: BackfillReq, request: Request):
    if (deny := _require_admin(request)):
        return deny
    from . import real_store_loop as rs
    try:
        t = rs.backfill_outcome(task_id, **req.model_dump())
    except KeyError:
        return _err("not_found", "任务不存在", 404)
    except ValueError as e:
        return _err("invalid", str(e), 400)
    _audit(request, "backfill", task_id, {"note": req.note[:120]})
    return t


@router.post("/api/real-store/tasks/{task_id}/skip")
def skip(task_id: str, req: SkipReq, request: Request):
    if (deny := _require_admin(request)):
        return deny
    from . import real_store_loop as rs
    try:
        t = rs.skip_task(task_id, reason=req.reason)
    except KeyError:
        return _err("not_found", "任务不存在", 404)
    except ValueError as e:
        return _err("invalid", str(e), 400)
    _audit(request, "skip", task_id, {"reason": req.reason[:120]})
    return t
