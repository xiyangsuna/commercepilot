"""ERP/CRM webhook 集成示例（FDE 存量系统对接）。

入站：POST /api/integrations/erp/order-event
    接收模拟 ERP 订单/库存事件 → 映射为客服工单（经既有分流与护栏，
    状态 pending_approval，人工批准后才发送，与主系统审批语义一致）。
出站：push_conclusion(url, payload)
    把分析结论以 webhook 推送回 ERP/CRM，带指数退避重试；
    POST /api/integrations/erp/push-conclusion 为其 HTTP 触发口（演示/联调）。
探活：GET /api/integrations/erp/health

契约要点：
- event_type 白名单校验，未知事件 422 拒绝，不静默吞。
- event_id 幂等：同一 event_id 重发返回原工单（duplicate=true），
  避免 ERP 重试造成重复工单。当前为进程内幂等表（演示级）；
  生产对接应落库（event_id 唯一键）——见 docs/fde/deploy-manual.md 集成节。
- 可选共享密钥：env ERP_WEBHOOK_SECRET 非空时校验请求头 X-ERP-Secret，
  不符返回 401；未配置则不校验（本地联调默认）。
"""
import os
import time
from typing import Optional

import httpx
from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field, field_validator

from ..services.support import make_ticket

router = APIRouter(prefix="/api/integrations/erp", tags=["integrations-erp"])

SUPPORTED_EVENTS = (
    "order.created",
    "order.shipped",
    "order.return_requested",
    "order.cancelled",
    "inventory.low",
)

# 事件 → 工单文案模板（文案含分流关键词，复用 support.classify 的五类分流）
_EVENT_TEXT = {
    "order.created": "订单 {order_id} 已创建，客户咨询订单状态与发货时间。",
    "order.shipped": "订单 {order_id} 已发货，客户查询包裹物流到哪了。",
    "order.return_requested": "订单 {order_id} 客户申请退货退款，请处理。",
    "order.cancelled": "订单 {order_id} 已取消，客户投诉取消原因并要求说明。",
    "inventory.low": "SKU {sku} 库存告警（剩余 {quantity}），咨询是否补货与在售价格。",
}

# 进程内幂等表：event_id -> ticket_id（演示级，见模块 docstring）
_seen_events: dict[str, str] = {}


class OrderEvent(BaseModel):
    event_id: Optional[str] = None
    event_type: str
    order_id: str = Field(min_length=1)
    sku: Optional[str] = None
    quantity: Optional[int] = Field(default=None, ge=0)
    amount_cny: Optional[float] = Field(default=None, ge=0)
    customer_message: Optional[str] = None
    occurred_at: Optional[str] = None

    @field_validator("event_type")
    @classmethod
    def _event_type_whitelist(cls, v: str) -> str:
        if v not in SUPPORTED_EVENTS:
            raise ValueError(f"event_type 必须是 {list(SUPPORTED_EVENTS)} 之一")
        return v


class ConclusionPush(BaseModel):
    url: Optional[str] = None
    payload: dict


def _check_secret(x_erp_secret: Optional[str]) -> None:
    expected = os.environ.get("ERP_WEBHOOK_SECRET", "")
    if expected and x_erp_secret != expected:
        raise HTTPException(status_code=401, detail="ERP webhook 密钥校验失败")


def _event_to_ticket_text(ev: OrderEvent) -> str:
    if ev.customer_message:
        return f"[ERP {ev.event_type}] 订单 {ev.order_id}：{ev.customer_message}"
    tpl = _EVENT_TEXT[ev.event_type]
    return "[ERP " + ev.event_type + "] " + tpl.format(
        order_id=ev.order_id, sku=ev.sku or "-", quantity=ev.quantity if ev.quantity is not None else "-"
    )


@router.get("/health")
def erp_health():
    return {
        "status": "ok",
        "integration": "erp_webhook",
        "supported_events": list(SUPPORTED_EVENTS),
        "secret_configured": bool(os.environ.get("ERP_WEBHOOK_SECRET")),
        "conclusion_webhook_configured": bool(os.environ.get("ERP_CONCLUSION_WEBHOOK_URL")),
    }


@router.post("/order-event")
def receive_order_event(ev: OrderEvent, x_erp_secret: Optional[str] = Header(default=None)):
    _check_secret(x_erp_secret)
    if ev.event_id and ev.event_id in _seen_events:
        return {
            "accepted": True,
            "duplicate": True,
            "event_type": ev.event_type,
            "order_id": ev.order_id,
            "ticket_id": _seen_events[ev.event_id],
        }
    ticket = make_ticket(_event_to_ticket_text(ev), order_hint=ev.order_id,
                         source="erp_webhook")
    if ev.event_id:
        _seen_events[ev.event_id] = ticket["id"]
    actions = ["support_ticket_created"]
    if ev.event_type == "inventory.low":
        actions.append("selection_watch")  # 库存告警同时提示选品侧关注补货/替代品
    return {
        "accepted": True,
        "duplicate": False,
        "event_type": ev.event_type,
        "order_id": ev.order_id,
        "ticket_id": ticket["id"],
        "category": ticket["category"],
        "status": ticket["status"],  # pending_approval：人工批准后才发送
        "actions": actions,
    }


def push_conclusion(url: str, payload: dict, *, max_retries: int = 3,
                    timeout: float = 5.0, client: Optional[httpx.Client] = None,
                    sleep=time.sleep) -> dict:
    """把分析结论推送到 ERP/CRM webhook，5xx 与传输错误指数退避重试。

    返回 {ok, status_code, attempts, error}；4xx 视为契约错误不重试。
    client/sleep 可注入以便契约测试（MockTransport / 免等待）。
    """
    own_client = client is None
    client = client or httpx.Client(timeout=timeout)
    last_status: Optional[int] = None
    last_error: Optional[str] = None
    try:
        for attempt in range(1, max_retries + 1):
            try:
                resp = client.post(url, json=payload)
                last_status = resp.status_code
                if resp.status_code < 300:
                    return {"ok": True, "status_code": last_status, "attempts": attempt, "error": None}
                if resp.status_code < 500:
                    return {"ok": False, "status_code": last_status, "attempts": attempt,
                            "error": f"对方返回 {resp.status_code}（契约错误，不重试）"}
                last_error = f"对方返回 {resp.status_code}"
            except httpx.TransportError as e:
                last_error = f"传输错误: {e.__class__.__name__}"
            if attempt < max_retries:
                sleep(min(0.5 * (2 ** (attempt - 1)), 4.0))
        return {"ok": False, "status_code": last_status, "attempts": max_retries, "error": last_error}
    finally:
        if own_client:
            client.close()


@router.post("/push-conclusion")
def push_conclusion_endpoint(req: ConclusionPush, x_erp_secret: Optional[str] = Header(default=None)):
    _check_secret(x_erp_secret)
    url = req.url or os.environ.get("ERP_CONCLUSION_WEBHOOK_URL", "")
    if not url:
        raise HTTPException(status_code=422, detail="缺少目标 url（请求体 url 或 env ERP_CONCLUSION_WEBHOOK_URL）")
    return push_conclusion(url, req.payload)
