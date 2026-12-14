"""版本中心路由（deep2-versioning）：/api/versioning/*。

接口层强制 admin/owner（operator 403），全部写动作经服务层写审计
（versioning.*）；错误体中文友好，零异常外抛。

协调者合并片段（main.py）：
    from .versioning_router import router as _versioning_router
    app.include_router(_versioning_router)
auth ADMIN_ONLY 增补（纵深防御，路由已自强制）：
    ("GET", re.compile(r"^/api/versioning/")),
    ("POST", re.compile(r"^/api/versioning/")),
    ("PUT", re.compile(r"^/api/versioning/")),
待批准集合并入（approvals_router）：CLASS_LABELS 增
"version_publish": "版本发布"；collect_approvals 并入
versioning.pending_version_approvals()；batch-decide 增分支调用
versioning.decide_approval(item_id, decision, actor)。
"""
from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from .services import versioning
from .services.versioning import VersioningError

router = APIRouter(tags=["versioning"])


def _err(code, message, status):
    return JSONResponse(status_code=status,
                        content={"error": {"code": code, "message": message}})


def _actor(request: Request) -> dict:
    user = getattr(request.state, "user", None) or {}
    return {"username": user.get("username") or "admin",
            "role": user.get("role") or ""}


def _require_admin(request: Request):
    user = getattr(request.state, "user", None) or {}
    if user.get("role") not in ("admin", "owner"):
        return _err("forbidden", "版本中心仅管理员可用", 403)
    return None


def _guard(fn):
    try:
        return fn()
    except VersioningError as exc:
        return _err(exc.code, exc.message, exc.status)
    except Exception:
        return _err("internal_error", "版本中心服务暂时不可用，请稍后重试", 500)


class CreateVersionRequest(BaseModel):
    content: dict | None = None
    note: str = ""


class UpdateDraftRequest(BaseModel):
    content: dict | None = None
    note: str | None = None


class RollbackRequest(BaseModel):
    target_version: int
    note: str = ""


class DecideRequest(BaseModel):
    decision: str
    note: str = ""


@router.get("/api/versioning/types")
def versioning_types(request: Request):
    if (deny := _require_admin(request)):
        return deny
    return {"types": versioning.asset_types()}


@router.get("/api/versioning/assets")
def versioning_assets(request: Request, type: str = "", q: str = ""):
    if (deny := _require_admin(request)):
        return deny
    return _guard(lambda: versioning.list_assets(type, q))


@router.post("/api/versioning/sync")
def versioning_sync(request: Request):
    if (deny := _require_admin(request)):
        return deny
    actor = _actor(request)
    return _guard(lambda: versioning.sync_assets(actor["username"]))


@router.get("/api/versioning/assets/{asset_type}/{asset_id}")
def versioning_asset_detail(asset_type: str, asset_id: str, request: Request):
    if (deny := _require_admin(request)):
        return deny
    return _guard(lambda: versioning.asset_detail(asset_type, asset_id))


@router.post("/api/versioning/assets/{asset_type}/{asset_id}/versions")
def versioning_create_version(asset_type: str, asset_id: str,
                              req: CreateVersionRequest, request: Request):
    if (deny := _require_admin(request)):
        return deny
    actor = _actor(request)
    return _guard(lambda: {"version": versioning.create_version(
        asset_type, asset_id, req.content, req.note, actor["username"])})


@router.put("/api/versioning/versions/{version_id}")
def versioning_update_draft(version_id: str, req: UpdateDraftRequest,
                            request: Request):
    if (deny := _require_admin(request)):
        return deny
    actor = _actor(request)
    return _guard(lambda: {"version": versioning.update_draft(
        version_id, req.content, req.note, actor["username"])})


@router.post("/api/versioning/versions/{version_id}/submit")
def versioning_submit(version_id: str, request: Request):
    if (deny := _require_admin(request)):
        return deny
    actor = _actor(request)
    return _guard(lambda: versioning.submit_version(version_id,
                                                    actor["username"]))


@router.post("/api/versioning/assets/{asset_type}/{asset_id}/rollback")
def versioning_rollback(asset_type: str, asset_id: str,
                        req: RollbackRequest, request: Request):
    if (deny := _require_admin(request)):
        return deny
    actor = _actor(request)
    return _guard(lambda: versioning.rollback(
        asset_type, asset_id, req.target_version, actor["username"], req.note))


@router.get("/api/versioning/diff")
def versioning_diff(request: Request, asset_type: str, asset_id: str,
                    from_version: int, to_version: int):
    if (deny := _require_admin(request)):
        return deny
    return _guard(lambda: versioning.diff_versions(
        asset_type, asset_id, from_version, to_version))


@router.get("/api/versioning/approvals")
def versioning_approvals(request: Request, status: str = "pending"):
    if (deny := _require_admin(request)):
        return deny
    return _guard(lambda: versioning.list_approvals(status))


@router.post("/api/versioning/approvals/{approval_id}/decide")
def versioning_decide(approval_id: str, req: DecideRequest, request: Request):
    if (deny := _require_admin(request)):
        return deny
    actor = _actor(request)
    return _guard(lambda: versioning.decide_approval(
        approval_id, req.decision, actor["username"], req.note))


@router.get("/api/versioning/runs/{run_id}/versions")
def versioning_run_versions(run_id: str, request: Request):
    if (deny := _require_admin(request)):
        return deny
    return _guard(lambda: versioning.run_versions(run_id))
