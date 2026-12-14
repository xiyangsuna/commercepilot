"""交易中心订单管理路由（domain-orders）。

挂载方式（协调者合并 main.py）：
    from .services.orders_router import router as _orders_router
    app.include_router(_orders_router)
"""
from typing import Optional

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field

from . import orders as orders_svc

router = APIRouter(tags=["orders"])


class OrderImportRequest(BaseModel):
    csv_text: str
    platform: str = ""
    filename: str = ""
    mask_buyer: bool = True


class OrderCreateRequest(BaseModel):
    order_no: str
    platform: str = "manual"
    product_name: str
    sku: str = ""
    quantity: float = 1
    amount: float = 0
    buyer_nick: str = ""
    ordered_at: str = ""
    status: str = "pending_ship"
    province: str = ""
    city: str = ""
    settlement_amount: float = None
    settlement_status: str = ""
    goods_amount: float = None
    freight_amount: float = None
    discount_amount: float = None
    mask_buyer: bool = True


class OrderStatusRequest(BaseModel):
    status: str
    note: str = ""


class OrderShipRequest(BaseModel):
    carrier: str
    tracking_no: str
    shipped_at: str = ""


class AnomalyScanRequest(BaseModel):
    overdue_hours: float = 48
    refund_window_days: int = 7
    refund_spike_ratio: float = 1.5


class AnomalyTicketRequest(BaseModel):
    anomaly_type: str = ""
    note: str = ""


class ReasonCreateRequest(BaseModel):
    label: str
    code: str = ""


class ReasonUpdateRequest(BaseModel):
    label: str = None
    active: bool = None


class OrderReasonRequest(BaseModel):
    reason_code: str


class BatchShipRequest(BaseModel):
    order_ids: list = Field(default_factory=list)
    carrier: str = ""
    tracking_no: str = ""
    tracking_map: dict = Field(default_factory=dict)
    shipped_at: str = ""


class BatchArchiveRequest(BaseModel):
    order_ids: list = Field(default_factory=list)
    archived: bool = True


class OrderNoteRequest(BaseModel):
    text: str
    author: str = "商家"


class OrderExportRequest(BaseModel):
    platform: str = ""
    status: str = ""
    q: str = ""
    view: str = ""
    date_from: str = ""
    date_to: str = ""


@router.post("/api/orders/import")
def orders_import(req: OrderImportRequest):
    if not req.csv_text.strip():
        raise HTTPException(status_code=422, detail="导入内容不能为空")
    try:
        return orders_svc.import_orders_csv(
            req.csv_text, platform=req.platform, filename=req.filename,
            mask_buyer=req.mask_buyer)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.get("/api/orders/adapters")
def orders_adapters():
    return orders_svc.adapters_status()


@router.post("/api/orders/anomaly-scan")
def orders_anomaly_scan(req: AnomalyScanRequest = AnomalyScanRequest()):
    return orders_svc.anomaly_scan(req.overdue_hours, req.refund_window_days,
                                   req.refund_spike_ratio)


@router.get("/api/orders/reason-dictionary")
def orders_reason_dictionary(include_inactive: bool = False):
    return orders_svc.list_reason_dictionary(include_inactive)


@router.post("/api/orders/reason-dictionary")
def orders_reason_create(req: ReasonCreateRequest):
    try:
        return orders_svc.add_reason(req.label, req.code)
    except orders_svc.OrderConflict as e:
        raise HTTPException(status_code=409, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.put("/api/orders/reason-dictionary/{code}")
def orders_reason_update(code: str, req: ReasonUpdateRequest):
    try:
        return orders_svc.update_reason(code, label=req.label, active=req.active)
    except orders_svc.OrderNotFound as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.get("/api/orders/reason-stats")
def orders_reason_stats():
    return orders_svc.reason_stats()


@router.get("/api/orders/shipments")
def orders_shipments(limit: int = 200):
    """发货记录（库存履约域读取口径）。"""
    items = orders_svc.list_shipments(limit)
    return {"items": items, "total": len(items)}


@router.post("/api/orders/batch-ship")
def orders_batch_ship(req: BatchShipRequest):
    try:
        return orders_svc.batch_ship_orders(
            req.order_ids, req.carrier, req.tracking_no,
            req.tracking_map, req.shipped_at)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.post("/api/orders/batch-archive")
def orders_batch_archive(req: BatchArchiveRequest):
    try:
        return orders_svc.batch_archive_orders(req.order_ids, req.archived)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.post("/api/orders/export")
def orders_export(req: OrderExportRequest):
    return orders_svc.export_orders(req.platform, req.status, req.q,
                                    req.view, req.date_from, req.date_to)


@router.get("/api/orders/export/history")
def orders_export_history(limit: int = 50):
    return orders_svc.list_order_exports(limit)


@router.get("/api/orders/export/{export_id}/download")
def orders_export_download(export_id: str):
    try:
        rec = orders_svc.get_order_export(export_id)
    except orders_svc.OrderNotFound as e:
        raise HTTPException(status_code=404, detail=str(e))
    return Response(content=rec["csv_text"], media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition":
                             f'attachment; filename="{rec["filename"]}"'})


@router.get("/api/orders")
def orders_list(platform: str = "", status: str = "", date_from: str = "",
                date_to: str = "", keyword: str = "",
                limit: int = 200, offset: int = 0,
                q: str = "", view: str = "",
                page: Optional[int] = None, page_size: Optional[int] = None,
                sort: str = "ordered_desc"):
    try:
        return orders_svc.list_orders(platform, status, date_from, date_to,
                                      keyword, limit, offset, q=q, view=view,
                                      page=page, page_size=page_size, sort=sort)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.post("/api/orders")
def orders_create(req: OrderCreateRequest):
    try:
        return orders_svc.create_order(req.model_dump())
    except orders_svc.OrderConflict as e:
        raise HTTPException(status_code=409, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.get("/api/orders/{order_id}")
def orders_detail(order_id: int):
    try:
        return orders_svc.get_order(order_id)
    except orders_svc.OrderNotFound as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.put("/api/orders/{order_id}/status")
def orders_status(order_id: int, req: OrderStatusRequest):
    try:
        return orders_svc.change_status(order_id, req.status,
                                        source="manual", note=req.note)
    except orders_svc.OrderNotFound as e:
        raise HTTPException(status_code=404, detail=str(e))
    except orders_svc.InvalidTransition as e:
        raise HTTPException(status_code=409, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.put("/api/orders/{order_id}/reason")
def orders_tag_reason(order_id: int, req: OrderReasonRequest):
    try:
        return orders_svc.tag_order_reason(order_id, req.reason_code)
    except orders_svc.OrderNotFound as e:
        raise HTTPException(status_code=404, detail=str(e))
    except orders_svc.OrderConflict as e:
        raise HTTPException(status_code=409, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.post("/api/orders/{order_id}/anomaly-ticket")
def orders_anomaly_ticket(order_id: int, req: AnomalyTicketRequest):
    try:
        return orders_svc.create_anomaly_ticket(order_id, req.anomaly_type,
                                                req.note)
    except orders_svc.OrderNotFound as e:
        raise HTTPException(status_code=404, detail=str(e))
    except orders_svc.OrderConflict as e:
        raise HTTPException(status_code=409, detail=str(e))


@router.post("/api/orders/{order_id}/notes")
def orders_add_note(order_id: int, req: OrderNoteRequest):
    try:
        return orders_svc.add_order_note(order_id, req.text, req.author)
    except orders_svc.OrderNotFound as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.post("/api/orders/{order_id}/ship")
def orders_ship(order_id: int, req: OrderShipRequest):
    try:
        return orders_svc.ship_order(order_id, req.carrier, req.tracking_no,
                                     req.shipped_at)
    except orders_svc.OrderNotFound as e:
        raise HTTPException(status_code=404, detail=str(e))
    except orders_svc.OrderConflict as e:
        raise HTTPException(status_code=409, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
