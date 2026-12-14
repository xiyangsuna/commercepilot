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


@router.get("/status")
def connectors_status():
    return service.connector_status()


@router.post("/{platform}/test")
def connector_test(platform: str):
    try:
        get_connector(platform)
    except KeyError:
        return _err("not_found", f"未知连接器: {platform}", 404)
    return service.send_test_message(platform)


@router.post("/approvals")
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


@router.get("/approvals")
def list_approvals(status: str = ""):
    return {"items": approvals.list_approvals(status=status)}


@router.post("/callback/{platform}")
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


@router.get("/approve/{token}")
def url_approve(token: str, approver: str = "url-approver"):
    try:
        return service.handle_url_approval(token, approver=approver)
    except ConnectorError as e:
        msg = str(e)
        status = 409 if msg.startswith("conflict") else 401
        return _err("connector_error", msg, status)


@router.get("/weather")
def weather(city: str = "杭州"):
    city = (city or "").strip()
    if not city:
        return _err("validation_error", "city 不能为空", 422)
    try:
        return query_weather(city)
    except WeatherUpstreamError as e:
        return _err("connector_error", str(e), 502)
