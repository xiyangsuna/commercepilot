"""连接器路由（协调者挂载到 main.py：app.include_router(connectors_router)）。

端点：
- GET  /api/connectors/status            连接器+国内 MCP+待审批状态
- POST /api/connectors/{platform}/test   发送测试消息
- POST /api/connectors/approvals         创建审批并发送卡片
- GET  /api/connectors/approvals         审批单列表
- POST /api/connectors/callback/{platform}  平台回调（飞书/钉钉/通用）
- GET  /api/connectors/approve/{token}   签名 URL 审批（钉钉/企微按钮）
- GET  /api/connectors/weather?city=     天气查询（Open-Meteo）
"""
from typing import Any, Optional

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from . import approvals, service
from .base import ConnectorError
from .registry import get_connector
from .weather import WeatherUpstreamError, query_weather

router = APIRouter(prefix="/api/connectors", tags=["connectors"])


def _err(code: str, message: str, status: int):
    return JSONResponse(status_code=status,
                        content={"error": {"code": code, "message": message}})


class ApprovalCreateRequest(BaseModel):
    kind: str
    ref_id: str
    title: str
    summary: str
    detail: str = ""
    gate: str = ""
    platforms: Optional[list] = None
    callback_base_url: str = ""


@router.get("/status", summary="连接器状态总览", description="全部连接器与国内 MCP 的配置/连通状态及待审批数（admin）。")
def connectors_status():
    return service.connector_status()


@router.get("/freefall/status", summary="Freefall 连接器状态",
            description="Freefall 桌面电脑操作连接器健康状态（connected/needs_config/unreachable/disabled），未就绪附安装指引。")
def freefall_connector_status():
    from .freefall_connector import freefall_status
    return freefall_status()


@router.post("/{platform}/test", summary="发送连接器测试消息", description="向指定平台（钉钉/飞书/企微等）发送一条测试消息验证配置（admin）。")
def connector_test(platform: str):
    try:
        get_connector(platform)
    except KeyError:
        return _err("not_found", f"未知连接器: {platform}", 404)
    return service.send_test_message(platform)


@router.post("/approvals", summary="创建审批并发送卡片", description="创建审批单并向已配置平台发送审批卡片（admin）。")
def create_approval(req: ApprovalCreateRequest):
    try:
        result = service.request_pipeline_approval(
            req.ref_id, req.gate, req.summary, req.detail,
            req.platforms, req.callback_base_url) \
            if req.kind == "pipeline_gate" else None
        if result is None:
            approval = approvals.create_approval(
                req.kind, req.ref_id, req.title, req.summary,
                detail=req.detail, gate=req.gate)
            approvals.send_approval_cards(
                approval, req.platforms, req.callback_base_url)
            result = {"approval": approval.to_dict()}
        return result
    except ConnectorError as e:
        return _err("connector_error", str(e), 422)


@router.get("/approvals", summary="审批单列表", description="按状态过滤的审批单列表（admin）。")
def list_approvals(status: str = ""):
    return {"items": approvals.list_approvals(status=status)}


@router.post("/callback/{platform}", summary="平台审批回调入口", description="飞书/钉钉/企微等平台的审批回调（自带验签，公开路径）。")
async def connector_callback(platform: str, request: Request):
    try:
        conn = get_connector(platform)
    except KeyError:
        return _err("not_found", f"未知连接器: {platform}", 404)
    try:
        body: Any = await request.json()
    except Exception:
        body = (await request.body()).decode("utf-8", "replace")
    headers = {k.lower(): v for k, v in request.headers.items()}
    # 飞书 url_verification 挑战优先
    if platform == "feishu":
        try:
            challenge = conn.challenge_response(body)
        except ConnectorError as e:
            return _err("unauthorized", str(e), 401)
        if challenge is not None:
            return challenge
    try:
        result = service.handle_callback(platform, headers, body)
    except ConnectorError as e:
        msg = str(e)
        status = 409 if msg.startswith("conflict") else \
            401 if "校验失败" in msg or "token" in msg else 422
        return _err("connector_error", msg, status)
    # 钉钉出站回调期望 {"msgtype":"text",...} 响应；其余平台回 JSON 摘要
    if platform == "dingtalk":
        text = "已处理" if result.get("handled") else "收到（非审批指令，已忽略）"
        return {"msgtype": "text", "text": {"content": f"CommercePilot：{text}"}}
    return result


@router.get("/approve/{token}", summary="签名 URL 审批", description="钉钉/企微按钮的 HMAC 签名 URL 审批入口（公开路径，签名校验）。")
def url_approve(token: str, approver: str = "url-approver"):
    try:
        return service.handle_url_approval(token, approver=approver)
    except ConnectorError as e:
        msg = str(e)
        status = 409 if msg.startswith("conflict") else 401
        return _err("connector_error", msg, status)


@router.get("/weather", summary="城市天气查询", description="Open-Meteo 真实天气（30min 缓存，响应带 data_time）。")
def weather(city: str = "杭州"):
    city = (city or "").strip()
    if not city:
        return _err("validation_error", "city 不能为空", 422)
    try:
        return query_weather(city)
    except WeatherUpstreamError as e:
        return _err("connector_error", str(e), 502)
