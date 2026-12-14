"""连接器平面管理与回调路由（deep2-notify，协调者挂载到 main.py）。

端点：
- GET    /api/notify/platforms                 平台目录+状态+脱敏配置+借用决策
- PUT    /api/notify/platforms/{id}/config     保存配置（密钥加密存服务端）
- POST   /api/notify/platforms/{id}/test       一键连接测试（发测试消息）
- GET    /api/notify/rules                     推送规则
- PUT    /api/notify/rules                     保存推送规则
- GET    /api/notify/deliveries                投递运行记录
- POST   /api/notify/deliveries/{id}/retry     手动重试一条
- POST   /api/notify/retries/run               驱动重试队列（可挂调度）
- POST   /api/notify/events/{kind}             事件总线发布（日报/告警/报告/任务完成）
- GET    /api/notify/inbound                   入站回调日志
- POST   /api/notify/callback/{platform}       平台回调（签名在适配器内校验）
- GET    /api/notify/callback/{platform}       回调地址校验（WhatsApp/企微应用）

管理端点 admin-only（端点内校验兜底，与 model_providers_router 同口径）；
回调端点公开但强制平台签名校验，验签失败 401。

协调者合并片段（main.py）：
    from .connectors.notify_router import router as _notify_router
    app.include_router(_notify_router)
"""
from typing import Optional

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel

from . import notify_dispatch, notify_store
from .base import ConnectorError
from .connector_base import EVENT_KINDS, OutboundMessage

router = APIRouter(prefix="/api/notify", tags=["notify"])


def _err(code: str, message: str, status: int = 400):
    return JSONResponse(status_code=status,
                        content={"error": {"code": code, "message": message}})


def _require_admin(request: Request):
    from ..auth import auth_enabled, is_admin_like
    if not auth_enabled():
        return None
    user = getattr(request.state, "user", None) or {}
    if not is_admin_like(user.get("role", "")):
        return _err("forbidden", "连接器配置仅限 admin 角色，请用管理员账号登录后重试", 403)
    return None


class ConfigRequest(BaseModel):
    config: dict = {}
    enabled: Optional[bool] = None


class RulesRequest(BaseModel):
    rules: dict


class EventRequest(BaseModel):
    title: str
    body: str = ""
    fields: list = []
    link_url: str = ""
    severity: str = "info"
    platforms: Optional[list] = None


@router.get("/platforms")
def list_platforms(request: Request):
    denied = _require_admin(request)
    if denied:
        return denied
    return notify_dispatch.all_platform_status()


@router.put("/platforms/{platform_id}/config")
def save_config(platform_id: str, req: ConfigRequest, request: Request):
    denied = _require_admin(request)
    if denied:
        return denied
    try:
        adapter = notify_dispatch.get_adapter(platform_id)
    except KeyError:
        return _err("not_found", f"未知平台: {platform_id}", 404)
    allowed = {f.key for f in adapter.config_fields()}
    config = {k: v for k, v in (req.config or {}).items() if k in allowed}
    notify_store.save_platform_config(platform_id, config, enabled=req.enabled)
    return notify_dispatch.platform_status(platform_id)


@router.post("/platforms/{platform_id}/test")
def test_platform(platform_id: str, request: Request):
    denied = _require_admin(request)
    if denied:
        return denied
    try:
        return notify_dispatch.send_test(platform_id)
    except KeyError:
        return _err("not_found", f"未知平台: {platform_id}", 404)


@router.get("/rules")
def get_rules(request: Request):
    denied = _require_admin(request)
    if denied:
        return denied
    return {"rules": notify_store.get_rules(),
            "event_kinds": list(EVENT_KINDS)}


@router.put("/rules")
def put_rules(req: RulesRequest, request: Request):
    denied = _require_admin(request)
    if denied:
        return denied
    return {"rules": notify_store.save_rules(req.rules)}


@router.get("/deliveries")
def list_deliveries(request: Request, platform: str = "", status: str = "",
                    limit: int = 50):
    denied = _require_admin(request)
    if denied:
        return denied
    return {"items": notify_store.list_deliveries(platform, status, limit),
            "counts": notify_store.delivery_counts()}


@router.post("/deliveries/{delivery_id}/retry")
def retry_delivery(delivery_id: str, request: Request):
    denied = _require_admin(request)
    if denied:
        return denied
    try:
        return notify_dispatch.retry_delivery(delivery_id)
    except ConnectorError as e:
        return _err("not_found", str(e), 404)


@router.post("/retries/run")
def run_retries(request: Request):
    denied = _require_admin(request)
    if denied:
        return denied
    return notify_dispatch.run_due_retries()


@router.post("/events/{kind}")
def publish_event(kind: str, req: EventRequest, request: Request):
    denied = _require_admin(request)
    if denied:
        return denied
    if kind not in EVENT_KINDS:
        return _err("bad_request", f"未知事件类型: {kind}", 422)
    fields = [(str(f[0]), str(f[1])) for f in (req.fields or [])
              if isinstance(f, (list, tuple)) and len(f) == 2]
    msg = OutboundMessage(title=req.title, body=req.body, fields=fields,
                          link_url=req.link_url, kind=kind,
                          severity=req.severity or "info")
    return notify_dispatch.publish_event(kind, msg, platforms=req.platforms)


@router.get("/inbound")
def list_inbound(request: Request, limit: int = 50):
    denied = _require_admin(request)
    if denied:
        return denied
    return {"items": notify_store.list_inbound(limit)}


@router.get("/callback/{platform_id}")
async def callback_verify(platform_id: str, request: Request):
    """回调地址校验（GET）：WhatsApp hub.challenge / 企业微信 echostr。"""
    try:
        adapter, cfg, _enabled, _src = notify_dispatch.resolve(platform_id)
    except KeyError:
        return _err("not_found", f"未知平台: {platform_id}", 404)
    params = dict(request.query_params)
    if platform_id == "whatsapp":
        challenge = adapter.verify_challenge(cfg, params)
        if challenge is None:
            return _err("unauthorized", "WhatsApp 回调校验失败", 401)
        return PlainTextResponse(challenge)
    headers = {f"query_{k}": v for k, v in params.items()}
    try:
        result = notify_dispatch.handle_inbound(platform_id, headers, b"")
    except ConnectorError as e:
        return _err("unauthorized", str(e), 401)
    resp = result.get("response")
    if isinstance(resp, str):
        return PlainTextResponse(resp)
    return resp or {"ok": True}


@router.post("/callback/{platform_id}")
async def callback(platform_id: str, request: Request):
    try:
        notify_dispatch.get_adapter(platform_id)
    except KeyError:
        return _err("not_found", f"未知平台: {platform_id}", 404)
    raw = await request.body()
    headers = {k.lower(): v for k, v in request.headers.items()}
    for k, v in request.query_params.items():
        headers[f"query_{k}"] = v
    try:
        result = notify_dispatch.handle_inbound(platform_id, headers, raw)
    except ConnectorError as e:
        msg = str(e)
        status = 409 if msg.startswith("conflict") else \
            401 if "校验失败" in msg or "验签" in msg else 422
        return _err("connector_error", msg, status)
    resp = result.get("response")
    status = result.get("response_status") or 200
    if isinstance(resp, str):
        return PlainTextResponse(resp, status_code=status)
    if isinstance(resp, dict):
        return JSONResponse(status_code=status, content=resp)
    return {"handled": result["handled"], "event": result["event"]}
