"""客服闭环路由（企业级 P0-5）：批量导入 / 复制发送 / 确认 / 解决 / SLA。

由协调者在 app.main 中 include_router 接线；approve/reject 端点改造
（调用 services.support.approve_ticket / reject_ticket）见模块终报
接线清单。本路由只挂新增端点，不与 main 现有 approve 路由冲突。
"""
from typing import Optional

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from .. import db
from ..services.support import (
    SupportConflict, SupportNotFound, confirm_sent, get_copy_text,
    import_tickets, resolve_ticket, sla,
)
from .channel_adapter import list_channel_adapters

router = APIRouter(prefix="/api/support", tags=["support-loop"])


def _err(code, message, status):
    return JSONResponse(status_code=status, content={"error": {"code": code, "message": message}})


class ImportPayload(BaseModel):
    text: Optional[str] = None
    records: Optional[list] = None


class ConfirmSentRequest(BaseModel):
    sender: str
    channel: str = "manual_copy"


class ResolveRequest(BaseModel):
    resolver: str


def _public(ticket: dict) -> dict:
    keys = ("id", "text", "category", "priority", "status", "policy_ids",
            "draft", "final_reply", "draft_source", "guardrail_tripped",
            "order_id", "source", "created_at", "first_response_at",
            "first_response_minutes", "resolved_at", "approved_by",
            "approved_at", "sent_at", "sent_by", "send_channel",
            "resolved_by", "is_demo", "status_history")
    return {k: ticket.get(k) for k in keys}


@router.post("/import")
def import_support_tickets(req: ImportPayload):
    try:
        report = import_tickets(req.model_dump())
    except ValueError as e:
        return _err("validation_error", str(e), 422)
    return report


@router.get("/tickets/{tid}/copy-text")
def ticket_copy_text(tid: str, channel: str = ""):
    try:
        from .channel_adapter import get_channel_adapter
        adapter = get_channel_adapter(channel or None)
        return get_copy_text(tid, adapter=adapter)
    except SupportNotFound as e:
        return _err("not_found", str(e), 404)
    except (SupportConflict, ValueError) as e:
        return _err("conflict", str(e), 409)


@router.post("/tickets/{tid}/confirm-sent")
def ticket_confirm_sent(tid: str, req: ConfirmSentRequest):
    try:
        return _public(confirm_sent(tid, req.sender, channel=req.channel))
    except SupportNotFound as e:
        return _err("not_found", str(e), 404)
    except SupportConflict as e:
        return _err("conflict", str(e), 409)


@router.post("/tickets/{tid}/resolve")
def ticket_resolve(tid: str, req: ResolveRequest):
    try:
        return _public(resolve_ticket(tid, req.resolver))
    except SupportNotFound as e:
        return _err("not_found", str(e), 404)
    except SupportConflict as e:
        return _err("conflict", str(e), 409)


@router.get("/sla")
def support_sla():
    return sla(db.list_tickets())


@router.get("/channels")
def support_channels():
    return {"channels": list_channel_adapters()}
