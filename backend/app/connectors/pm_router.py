"""PM 连接器路由（deep2-pm）。

协调者合并（main.py）：
    from .connectors.pm_router import router as _pm_router
    app.include_router(_pm_router)
另需在 auth.ADMIN_ONLY 增加 /api/pm/configs 写操作 admin-only，并把
/api/pm/webhook/ 加入 PUBLIC_PREFIXES（自带平台验签/握手）。

端点：
- GET  /api/pm/platforms                 平台目录（借用决策/同步方式）
- GET  /api/pm/configs                   逐平台配置（脱敏）
- PUT  /api/pm/configs/{platform}        保存配置（token 加密落库）
- POST /api/pm/configs/{platform}/test   连接测试
- GET  /api/pm/{platform}/projects       项目/看板列表
- GET  /api/pm/{platform}/tasks          任务列表
- GET  /api/pm/action-queue              站内行动队列（待办/提案/待批准）
- POST /api/pm/tasks/create-from-action  行动项一键建外部任务（幂等）
- GET  /api/pm/links                     同步链接
- POST /api/pm/links/{id}/sync           手动回同步
- POST /api/pm/links/{id}/station-status 站内状态变更（冲突演练/人工标记）
- POST /api/pm/links/{id}/comment        评论回写（Agent 摘要）
- POST /api/pm/{platform}/poll           轮询回同步全部链接
- POST /api/pm/webhook/{platform}        平台回调（Asana 握手/Monday challenge）
- GET  /api/pm/sync-logs                 同步记录（重试/中文失败原因）
"""
import json
import os
from typing import Any, Optional

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from . import pm_base
from .pm_base import PmError
from .pm_registry import get_pm_adapter, pm_platform_catalog

router = APIRouter(prefix="/api/pm", tags=["pm-connectors"])


def _err(code: str, message: str, status: int):
    return JSONResponse(status_code=status,
                        content={"error": {"code": code, "message": message}})


def _require_admin(request: Request):
    user = getattr(request.state, "user", None) or {}
    if user and user.get("role") not in ("admin", "owner"):
        return _err("forbidden", "项目平台配置仅管理员可操作", 403)
    return None


def _adapter_or_404(platform: str):
    try:
        return get_pm_adapter(platform)
    except KeyError:
        return None


class ConfigSaveRequest(BaseModel):
    values: dict = {}
    default_project_id: str = ""
    default_project_name: str = ""
    sync_enabled: bool = True
    webhook_enabled: bool = True
    poll_enabled: bool = True
    conflict_policy: str = "external_wins"


class CreateFromActionRequest(BaseModel):
    platform: str
    project_id: str = ""
    action: dict


class CommentRequest(BaseModel):
    text: str


class StationStatusRequest(BaseModel):
    station_status: str


@router.get("/platforms")
def platforms():
    return {"items": pm_platform_catalog(), "total": len(pm_platform_catalog())}


@router.get("/configs")
def configs():
    items = []
    for item in pm_platform_catalog():
        adapter = get_pm_adapter(item["id"])
        items.append(pm_base.public_config(item["id"], adapter))
    return {"items": items,
            "configured_count": sum(1 for i in items if i["status"] != "needs_config"),
            "total": len(items)}


@router.put("/configs/{platform}")
def save_config(platform: str, req: ConfigSaveRequest, request: Request):
    denied = _require_admin(request)
    if denied:
        return denied
    adapter = _adapter_or_404(platform)
    if adapter is None:
        return _err("not_found", f"未知 PM 平台: {platform}", 404)
    values = dict(req.values or {})
    values.update({
        "default_project_id": req.default_project_id,
        "default_project_name": req.default_project_name,
        "sync_enabled": req.sync_enabled,
        "webhook_enabled": req.webhook_enabled,
        "poll_enabled": req.poll_enabled,
        "conflict_policy": req.conflict_policy if req.conflict_policy in
        ("external_wins", "station_wins") else "external_wins",
    })
    pm_base.save_config(platform, values, adapter.secret_keys())
    pm_base.log_sync(platform, "config_save", True, "配置已保存（密钥脱敏存储）")
    return pm_base.public_config(platform, adapter)


@router.post("/configs/{platform}/test")
def test_config(platform: str, request: Request):
    denied = _require_admin(request)
    if denied:
        return denied
    adapter = _adapter_or_404(platform)
    if adapter is None:
        return _err("not_found", f"未知 PM 平台: {platform}", 404)
    cfg = pm_base.get_config(platform)
    result = adapter.connect_test(cfg)
    pm_base.log_sync(platform, "connect_test", result.ok, result.detail,
                     result.error, attempts=result.attempts, target=result.target)
    return result.to_dict()


@router.get("/{platform}/projects")
def projects(platform: str):
    adapter = _adapter_or_404(platform)
    if adapter is None:
        return _err("not_found", f"未知 PM 平台: {platform}", 404)
    cfg = pm_base.get_config(platform)
    result = adapter.list_projects(cfg)
    pm_base.log_sync(platform, "list_projects", result.ok, result.detail,
                     result.error, attempts=result.attempts, target=result.target)
    return result.to_dict()


@router.get("/{platform}/tasks")
def tasks(platform: str, project_id: str = ""):
    adapter = _adapter_or_404(platform)
    if adapter is None:
        return _err("not_found", f"未知 PM 平台: {platform}", 404)
    cfg = pm_base.get_config(platform)
    return adapter.list_tasks(cfg, project_id).to_dict()


@router.get("/action-queue")
def action_queue():
    """站内行动队列：待批准集合（调价/客服草稿/提案/活动）+ 三类行动项入口。"""
    items = []
    try:
        from ..services.approvals_router import collect_approvals
        data = collect_approvals()
        kind_map = {"price_watch": "selection_todo",
                    "support_drafts": "support_followup",
                    "proposals": "proposal", "campaigns": "review_action"}
        for group in data.get("groups") or []:
            for it in group.get("items") or []:
                items.append({
                    "id": f"{group['class']}:{it['id']}",
                    "kind": kind_map.get(group["class"], "approval"),
                    "kind_label": group.get("class_label") or "",
                    "title": it.get("title") or "",
                    "detail": it.get("detail") or "",
                    "agent": it.get("agent") or "",
                    "created_at": it.get("created_at") or "",
                    "expired": bool(it.get("expired")),
                })
    except Exception:
        pass
    return {"items": items, "total": len(items),
            "kinds": pm_base.ACTION_KINDS}


@router.post("/tasks/create-from-action")
def create_from_action(req: CreateFromActionRequest):
    if _adapter_or_404(req.platform) is None:
        return _err("not_found", f"未知 PM 平台: {req.platform}", 404)
    if not str((req.action or {}).get("title") or "").strip():
        return _err("validation_error", "行动项标题不能为空", 422)
    return pm_base.create_from_action(req.platform, req.action, req.project_id)


@router.get("/links")
def links(platform: str = ""):
    items = pm_base.list_links(platform)
    return {"items": items, "total": len(items)}


@router.post("/links/{link_id}/sync")
def sync_link(link_id: str):
    result = pm_base.sync_link(link_id, via="manual")
    if not result.get("ok") and result.get("detail") == "同步链接不存在":
        return _err("not_found", "同步链接不存在", 404)
    return result


@router.post("/links/{link_id}/station-status")
def station_status(link_id: str, req: StationStatusRequest):
    if req.station_status not in pm_base.STATION_LABELS:
        return _err("validation_error", "station_status 必须是 todo/doing/done/cancelled", 422)
    link = pm_base.set_station_status(link_id, req.station_status)
    if not link:
        return _err("not_found", "同步链接不存在", 404)
    return {"ok": True, "link": link}


@router.post("/links/{link_id}/comment")
def comment(link_id: str, req: CommentRequest):
    if not req.text.strip():
        return _err("validation_error", "评论内容不能为空", 422)
    result = pm_base.post_comment(link_id, req.text.strip())
    if not result.get("ok") and result.get("detail") == "同步链接不存在":
        return _err("not_found", "同步链接不存在", 404)
    return result


@router.post("/{platform}/poll")
def poll(platform: str):
    if _adapter_or_404(platform) is None:
        return _err("not_found", f"未知 PM 平台: {platform}", 404)
    return pm_base.poll_platform(platform)


@router.get("/sync-logs")
def sync_logs(platform: str = "", limit: int = 100):
    items = pm_base.list_sync_logs(platform, limit)
    return {"items": items, "total": len(items)}


@router.post("/webhook/{platform}")
async def webhook(platform: str, request: Request):
    adapter = _adapter_or_404(platform)
    if adapter is None:
        return _err("not_found", f"未知 PM 平台: {platform}", 404)
    raw = await request.body()
    try:
        body: Any = json.loads(raw.decode("utf-8")) if raw else {}
    except Exception:
        body = {}
    headers = {k.lower(): v for k, v in request.headers.items()}
    # Asana 握手：回显 X-Hook-Secret
    if platform == "asana" and headers.get("x-hook-secret"):
        return JSONResponse(content={"ok": True},
                            headers={"X-Hook-Secret": headers["x-hook-secret"]})
    # Monday challenge
    if platform == "monday" and isinstance(body, dict) and body.get("challenge"):
        return {"challenge": body["challenge"]}
    # Asana 验签（配置了 webhook_secret 时）
    if platform == "asana":
        cfg = pm_base.get_config(platform)
        secret = str(cfg.get("webhook_secret") or "")
        if secret and not adapter.verify_webhook_signature(
                secret, headers.get("x-hook-signature", ""), raw):
            return _err("unauthorized", "Asana Webhook 签名校验失败", 401)
    # 飞书 url_verification
    if isinstance(body, dict) and body.get("type") == "url_verification":
        return {"challenge": body.get("challenge", "")}
    return pm_base.handle_pm_callback(platform, headers, body)


@router.get("/webhook/{platform}")
def webhook_verify(platform: str):
    """Trello 等平台注册 Webhook 时的 HEAD/GET 可达性校验。"""
    if _adapter_or_404(platform) is None:
        return _err("not_found", f"未知 PM 平台: {platform}", 404)
    return {"ok": True, "platform": platform}
