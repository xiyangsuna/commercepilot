"""差距补齐聚合路由（deep2-gap，J 线）。

注册（协调者合并到 main.py）：
    from .gap_router import router as _gap_router
    app.include_router(_gap_router)

端点（全部 /api/gap/*）：
  通知：GET /notifications、GET /notifications/unread-count、
        POST /notifications/{id}/read、POST /notifications/read-all
  导出：GET /exports、POST /exports、GET /exports/{id}/download、
        DELETE /exports/{id}
  导入：POST /imports/preview、POST /imports/commit、GET /imports/batches
  设置：GET /settings、PUT /settings（admin）
  令牌：GET /tokens、POST /tokens、DELETE /tokens/{id}（admin）、POST /tokens/verify
  备份：GET /backups、POST /backups、POST /backups/restore（admin+确认）
  日志：GET /activity
  接入：GET /integrations/status（needs_key 状态显形）

权限口径：运营端可读通知/导出/导入/设置/日志；写设置、备份恢复限
admin（处理器内强制，不依赖 ADMIN_ONLY 表；协调者可把 /api/gap/backups
与 PUT /api/gap/settings 追加进 auth.ADMIN_ONLY 做双保险）。
错误体统一 {"error": {code, message}}，message 为友好中文。
"""
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from . import audit, db
from .services import (gap_activity, gap_exports, gap_imports,
                       gap_notifications, gap_settings)

router = APIRouter(tags=["gap"])


def _err(code, message, status):
    return JSONResponse(status_code=status,
                        content={"error": {"code": code, "message": message}})


def _user(request):
    return getattr(request.state, "user", None) or {}


def _actor(request):
    return _user(request).get("username") or "anonymous"


def _is_admin(request):
    from .auth import is_admin_like
    return is_admin_like(_user(request).get("role", ""))


def _guard(fn):
    try:
        return fn()
    except ValueError as e:
        return _err("validation_error", str(e), 422)


# ---- 通知中心 ----

@router.get("/api/gap/notifications")
def notifications(request: Request, unread_only: bool = False,
                  kind: str = "", page: int = 1, page_size: int = 20):
    return gap_notifications.list_notifications(unread_only, kind, page, page_size)


@router.get("/api/gap/notifications/unread-count")
def notifications_unread(request: Request):
    return gap_notifications.unread_count()


@router.post("/api/gap/notifications/read-all")
def notifications_read_all(request: Request):
    return gap_notifications.mark_all_read(actor=_actor(request))


@router.post("/api/gap/notifications/{notification_id}/read")
def notification_read(notification_id: int, request: Request):
    return _guard(lambda: gap_notifications.mark_read(
        notification_id, actor=_actor(request)))


# ---- 导出中心 ----

class ExportRequest(BaseModel):
    kind: str
    filters: dict = {}


@router.get("/api/gap/exports")
def exports_list(request: Request, kind: str = "", limit: int = 50):
    return gap_exports.list_exports(kind, limit)


@router.post("/api/gap/exports")
def exports_create(req: ExportRequest, request: Request):
    return _guard(lambda: gap_exports.create_export(
        req.kind, req.filters, actor=_actor(request)))


@router.get("/api/gap/exports/{job_id}/download")
def exports_download(job_id: str, request: Request):
    try:
        result = gap_exports.download_export(job_id)
    except ValueError as e:
        return _err("not_found", str(e), 404)
    return Response(
        content=result["csv_text"].encode("utf-8-sig"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition":
                 f'attachment; filename="{result["filename"]}"'})


@router.delete("/api/gap/exports/{job_id}")
def exports_delete(job_id: str, request: Request):
    try:
        return gap_exports.delete_export(job_id)
    except ValueError as e:
        return _err("not_found", str(e), 404)


# ---- 导入向导 ----

class ImportPreviewRequest(BaseModel):
    target: str
    csv_text: str
    mapping: dict = {}


class ImportCommitRequest(BaseModel):
    target: str
    csv_text: str
    mapping: dict = {}
    filename: str = ""


@router.post("/api/gap/imports/preview")
def imports_preview(req: ImportPreviewRequest, request: Request):
    return _guard(lambda: gap_imports.preview_import(
        req.target, req.csv_text, req.mapping or None))


@router.post("/api/gap/imports/commit")
def imports_commit(req: ImportCommitRequest, request: Request):
    return _guard(lambda: gap_imports.commit_import(
        req.target, req.csv_text, req.mapping or None,
        filename=req.filename, actor=_actor(request)))


@router.get("/api/gap/imports/batches")
def imports_batches(request: Request, limit: int = 30):
    return gap_imports.list_batches(limit)


# ---- 店铺设置 ----

@router.get("/api/gap/settings")
def settings_get(request: Request):
    return gap_settings.get_settings()


@router.put("/api/gap/settings")
def settings_put(payload: dict, request: Request):
    if not _is_admin(request):
        return _err("forbidden", "店铺设置修改限 admin", 403)
    return _guard(lambda: gap_settings.update_settings(
        payload, actor=_actor(request)))


# ---- API 令牌 ----

class TokenCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=40)
    expires_days: int = Field(90, ge=1, le=365)


class TokenVerifyRequest(BaseModel):
    token: str


@router.get("/api/gap/tokens")
def tokens_list(request: Request):
    if not _is_admin(request):
        return _err("forbidden", "API 令牌管理限 admin", 403)
    return gap_settings.list_tokens(actor=_actor(request), is_admin=True)


@router.post("/api/gap/tokens")
def tokens_create(req: TokenCreateRequest, request: Request):
    if not _is_admin(request):
        return _err("forbidden", "API 令牌管理限 admin", 403)
    return _guard(lambda: gap_settings.create_token(
        req.name, actor=_actor(request), expires_days=req.expires_days))


@router.delete("/api/gap/tokens/{token_id}")
def tokens_revoke(token_id: int, request: Request):
    if not _is_admin(request):
        return _err("forbidden", "API 令牌管理限 admin", 403)
    return _guard(lambda: gap_settings.revoke_token(
        token_id, actor=_actor(request), is_admin=True))


@router.post("/api/gap/tokens/verify")
def tokens_verify(req: TokenVerifyRequest, request: Request):
    return gap_settings.verify_token(req.token)


# ---- 备份与恢复 ----

class RestoreConfirmRequest(BaseModel):
    filename: str
    confirm_filename: str


@router.get("/api/gap/backups")
def backups_list(request: Request):
    if not _is_admin(request):
        return _err("forbidden", "备份管理限 admin", 403)
    items = db.list_backups()
    return {"items": items, "total": len(items),
            "last_backup_at": db.latest_backup_at(),
            "notice": ("暂无备份：点击「立即备份」创建第一份手动备份，"
                       "系统也会每日自动备份。" if not items else None)}


@router.post("/api/gap/backups")
def backups_create(request: Request):
    if not _is_admin(request):
        return _err("forbidden", "备份管理限 admin", 403)
    rec = db.create_backup(kind="manual",
                           note=f"手动备份 by {_actor(request)}（备份中心）")
    audit.record(_actor(request), _user(request).get("role", ""),
                 "backup.create", "backup", rec["filename"],
                 {"kind": "manual", "via": "gap"},
                 ip=request.client.host if request.client else "")
    return rec


@router.post("/api/gap/backups/restore")
def backups_restore(req: RestoreConfirmRequest, request: Request):
    if not _is_admin(request):
        return _err("forbidden", "备份恢复限 admin", 403)
    if req.confirm_filename.strip() != req.filename.strip():
        return _err("validation_error",
                    "确认文件名与目标备份不一致，已取消恢复（数据未改动）", 422)
    try:
        result = db.restore_backup(req.filename)
    except FileNotFoundError as e:
        return _err("not_found", str(e), 404)
    except ValueError as e:
        return _err("validation_error", str(e), 422)
    audit.record(_actor(request), _user(request).get("role", ""),
                 "backup.restore", "backup", req.filename, result,
                 ip=request.client.host if request.client else "")
    return result


# ---- 业务操作日志 ----

@router.get("/api/gap/activity")
def activity(request: Request, target_type: str = "global",
             target_id: str = "", limit: int = 50):
    return _guard(lambda: gap_activity.list_activity(
        target_type, target_id, limit))


# ---- 接入状态显形（needs_key 一键接入） ----

_INTEGRATION_IMPACT = {
    "needs_key": "未配置密钥：相关结论将明示缺失，不使用演示数据冒充",
    "needs_config": "未完成配置：配置后自动启用",
    "needs_license": "需执照/企业认证：未认证前走手动录入与导入",
    "needs_login": "需登录态：走用户授权导入，不绕过平台风控",
    "not_configured": "未配置：配置入口见管理后台",
    "failed": "探针验证不可用：已明示原因，可走导入路线",
    "available": "可用",
    "connected": "已连接",
}


@router.get("/api/gap/integrations/status")
def integrations_status(request: Request):
    from .sources.registry import list_sources
    sources = list_sources()
    items = []
    for s in sources.get("items", sources if isinstance(sources, list) else []):
        status = s.get("status") or s.get("default_status") or ""
        items.append({
            "id": s.get("id"), "name": s.get("name"),
            "platform": s.get("platform"), "status": status,
            "impact": _INTEGRATION_IMPACT.get(status, status),
            "detail": s.get("detail", ""),
            "config_entry": "管理后台 > 数据源与连接器",
            "needs_key": status in ("needs_key", "needs_config",
                                    "needs_license", "needs_login",
                                    "not_configured"),
        })
    needs = [i for i in items if i["needs_key"]]
    return {"items": items, "total": len(items),
            "needs_key_count": len(needs),
            "notice": (f"{len(needs)} 个数据源待接入（needs_key）：在管理后台"
                       "配置后自动启用；未接入期间相关结论明示缺失。"
                       if needs else "全部数据源已接入或可用。")}
