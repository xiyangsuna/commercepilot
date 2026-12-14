"""库存履约 + 客户中心路由。

挂载方式（协调者合并 main.py）：
    from .services.inventory_router import router as _inventory_router
    app.include_router(_inventory_router)

端点：
    GET  /api/inventory                 台账列表（?q=&low_only=）
    POST /api/inventory                 手工建 SKU
    PUT  /api/inventory/{id}            改库存/阈值（写变动日志）
    POST /api/inventory/import          CSV 导入（映射+哈希去重）
    GET  /api/inventory/alerts          低库存清单（今日待办聚合源）
    GET  /api/inventory/shipments       发货记录视图（防御式读订单域）
    POST /api/inventory/deduct-by-order 手动发货扣减（默认不自动扣减）
    GET  /api/inventory/{id}/logs       变动日志
    GET  /api/customers                 客户聚合列表
    GET  /api/customers/{key}           客户详情（订单+工单）

注意路由顺序：/alerts、/shipments 必须在 /{id} 之前声明，避免被
{id} 路径参数吞掉。
"""
from typing import Optional

from fastapi import APIRouter, HTTPException
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, ConfigDict, Field

from . import customers as customers_svc
from . import inventory as inventory_svc

router = APIRouter(tags=["inventory-customers"])


class SkuCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sku_code: str
    product_name: str
    spec: str = ""
    quantity: int = Field(0, ge=0, le=100_000_000)
    alert_threshold: int = Field(0, ge=0, le=100_000_000)
    warehouse: str = ""
    channel: str = ""


class SkuUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    quantity: Optional[int] = Field(None, ge=0, le=100_000_000)
    alert_threshold: Optional[int] = Field(None, ge=0, le=100_000_000)
    product_name: Optional[str] = None
    spec: Optional[str] = None
    warehouse: Optional[str] = None
    channel: Optional[str] = None
    note: str = "手工调整"


class SupplierCreateRequest(BaseModel):
    name: str
    contact: str = ""
    categories: str = ""
    payment_terms: str = ""
    note: str = ""


class SupplierUpdateRequest(BaseModel):
    name: Optional[str] = None
    contact: Optional[str] = None
    categories: Optional[str] = None
    payment_terms: Optional[str] = None
    note: Optional[str] = None


class PurchaseCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sku_id: str
    quantity: int = Field(gt=0, le=100_000_000)
    unit_price: Optional[float] = Field(None, ge=0, le=100_000_000)
    supplier_id: Optional[str] = None
    note: str = ""


class PurchaseUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Optional[str] = None
    supplier_id: Optional[str] = None
    quantity: Optional[int] = Field(None, gt=0, le=100_000_000)
    unit_price: Optional[float] = Field(None, ge=0, le=100_000_000)
    note: Optional[str] = None


class ForecastDraftRequest(BaseModel):
    sku_id: str
    quantity: Optional[int] = None
    supplier_id: Optional[str] = None
    unit_price: Optional[float] = None
    days: int = 30
    lead_time_days: int = 7
    review_days: int = 7


class InventoryImportRequest(BaseModel):
    csv_text: str
    source: str = "csv_import"
    mapping: Optional[dict] = None


class DeductItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sku_code: str = ""
    product_name: str = ""
    quantity: float = Field(1, gt=0, le=100_000_000)
    order_id: str = ""
    shipment_id: str = ""


class DeductRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    order_id: Optional[str] = None
    shipment_id: Optional[str] = None
    items: Optional[list[DeductItem]] = Field(None, max_length=1000)
    dry_run: bool = False


@router.get("/api/inventory")
def inventory_list(q: str = "", low_only: bool = False, channel: str = "",
                   page: int = 1, page_size: int = 20, sort: str = "sku"):
    if sort not in inventory_svc.INVENTORY_SORTS:
        raise HTTPException(status_code=422, detail="排序参数不合法")
    return inventory_svc.list_inventory(query=q, low_only=low_only, channel=channel,
                                        page=page, page_size=page_size, sort=sort)


class BulkThresholdRequest(BaseModel):
    sku_ids: list = []
    threshold: int = 0


@router.post("/api/inventory/bulk-threshold")
def inventory_bulk_threshold(req: BulkThresholdRequest):
    try:
        return inventory_svc.bulk_update_threshold(req.sku_ids, req.threshold)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.get("/api/inventory/{sku_id}/detail")
def inventory_detail(sku_id: str):
    try:
        return inventory_svc.sku_detail(sku_id)
    except inventory_svc.InventoryNotFound as e:
        raise HTTPException(status_code=404, detail=str(e))


class StocktakeCreateRequest(BaseModel):
    sku_ids: Optional[list] = None
    note: str = ""


class StocktakeCountRequest(BaseModel):
    sku_id: str
    counted_qty: int


@router.get("/api/inventory/stocktakes")
def stocktakes_list():
    return inventory_svc.list_stocktakes()


@router.post("/api/inventory/stocktakes")
def stocktakes_create(req: StocktakeCreateRequest):
    try:
        return inventory_svc.create_stocktake(req.sku_ids, note=req.note)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.get("/api/inventory/stocktakes/{stocktake_id}")
def stocktakes_detail(stocktake_id: str):
    try:
        return inventory_svc.get_stocktake(stocktake_id)
    except inventory_svc.StocktakeNotFound as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.put("/api/inventory/stocktakes/{stocktake_id}/counted")
def stocktakes_counted(stocktake_id: str, req: StocktakeCountRequest):
    try:
        return inventory_svc.set_stocktake_counted(
            stocktake_id, req.sku_id, req.counted_qty)
    except inventory_svc.StocktakeNotFound as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.post("/api/inventory/stocktakes/{stocktake_id}/complete")
def stocktakes_complete(stocktake_id: str):
    try:
        return inventory_svc.complete_stocktake(stocktake_id)
    except inventory_svc.StocktakeNotFound as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


class TransferCreateRequest(BaseModel):
    sku_id: str
    quantity: int
    to_channel: str = ""
    note: str = ""


@router.get("/api/inventory/transfers")
def transfers_list():
    return inventory_svc.list_transfers()


@router.post("/api/inventory/transfers")
def transfers_create(req: TransferCreateRequest):
    try:
        return inventory_svc.create_transfer(
            req.sku_id, req.quantity, req.to_channel, note=req.note)
    except inventory_svc.InventoryNotFound as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.post("/api/inventory/exports")
def inventory_export(q: str = "", low_only: bool = False, channel: str = ""):
    return inventory_svc.export_inventory_csv(query=q, low_only=low_only,
                                              channel=channel)


@router.get("/api/inventory/exports")
def inventory_exports_list():
    return customers_svc.list_exports(domain="inventory")


@router.post("/api/inventory")
def inventory_create(req: SkuCreateRequest):
    try:
        return inventory_svc.create_sku(
            req.sku_code, req.product_name, spec=req.spec,
            quantity=req.quantity, alert_threshold=req.alert_threshold,
            warehouse=req.warehouse, channel=req.channel)
    except inventory_svc.InventoryConflict as e:
        raise HTTPException(status_code=409, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.post("/api/inventory/import")
def inventory_import(req: InventoryImportRequest):
    try:
        return inventory_svc.import_inventory_csv(
            req.csv_text, source=req.source, mapping=req.mapping)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.get("/api/inventory/alerts")
def inventory_alerts():
    return inventory_svc.alerts()


@router.get("/api/inventory/shipments")
def inventory_shipments(limit: int = 500):
    return inventory_svc.shipments_view(limit)


@router.post("/api/inventory/deduct-by-order")
def inventory_deduct(req: DeductRequest):
    items = [it.model_dump() for it in req.items] if req.items else None
    return inventory_svc.deduct_by_order(
        order_id=req.order_id, shipment_id=req.shipment_id, items=items,
        dry_run=req.dry_run)


@router.get("/api/inventory/forecast")
def inventory_forecast(days: int = 30, lead_time_days: int = 7, review_days: int = 7):
    return inventory_svc.forecast(days=days, lead_time_days=lead_time_days,
                                  review_days=review_days)


@router.post("/api/inventory/forecast/purchase-draft")
def inventory_forecast_draft(req: ForecastDraftRequest):
    try:
        return inventory_svc.create_purchase_draft_from_forecast(
            req.sku_id, quantity=req.quantity, supplier_id=req.supplier_id,
            unit_price=req.unit_price, days=req.days,
            lead_time_days=req.lead_time_days, review_days=req.review_days)
    except (inventory_svc.InventoryNotFound, inventory_svc.SupplierNotFound) as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.get("/api/inventory/suppliers")
def suppliers_list():
    return inventory_svc.list_suppliers()


@router.post("/api/inventory/suppliers")
def suppliers_create(req: SupplierCreateRequest):
    try:
        return inventory_svc.create_supplier(
            req.name, contact=req.contact, categories=req.categories,
            payment_terms=req.payment_terms, note=req.note)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.put("/api/inventory/suppliers/{supplier_id}")
def suppliers_update(supplier_id: str, req: SupplierUpdateRequest):
    try:
        return inventory_svc.update_supplier(
            supplier_id, name=req.name, contact=req.contact,
            categories=req.categories, payment_terms=req.payment_terms,
            note=req.note)
    except inventory_svc.SupplierNotFound as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.delete("/api/inventory/suppliers/{supplier_id}")
def suppliers_delete(supplier_id: str):
    try:
        return inventory_svc.delete_supplier(supplier_id)
    except inventory_svc.SupplierNotFound as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.get("/api/inventory/purchases")
def purchases_list(status: str = ""):
    return inventory_svc.list_purchases(status=status)


@router.post("/api/inventory/purchases")
def purchases_create(req: PurchaseCreateRequest):
    try:
        return inventory_svc.create_purchase(
            req.sku_id, req.quantity, unit_price=req.unit_price,
            supplier_id=req.supplier_id, note=req.note)
    except (inventory_svc.InventoryNotFound, inventory_svc.SupplierNotFound) as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.put("/api/inventory/purchases/{purchase_id}")
def purchases_update(purchase_id: str, req: PurchaseUpdateRequest):
    try:
        return inventory_svc.update_purchase(
            purchase_id, status=req.status, supplier_id=req.supplier_id,
            quantity=req.quantity, unit_price=req.unit_price, note=req.note)
    except (inventory_svc.PurchaseNotFound, inventory_svc.SupplierNotFound,
            inventory_svc.InventoryNotFound) as e:
        raise HTTPException(status_code=404, detail=str(e))
    except inventory_svc.InventoryConflict as e:
        raise HTTPException(status_code=409, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.post("/api/inventory/purchases/{purchase_id}/receive")
def purchases_receive(purchase_id: str):
    try:
        return inventory_svc.update_purchase(purchase_id, status="received")
    except inventory_svc.PurchaseNotFound as e:
        raise HTTPException(status_code=404, detail=str(e))
    except inventory_svc.InventoryConflict as e:
        raise HTTPException(status_code=409, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.put("/api/inventory/{sku_id}")
def inventory_update(sku_id: str, req: SkuUpdateRequest):
    try:
        return inventory_svc.update_sku(
            sku_id, quantity=req.quantity, alert_threshold=req.alert_threshold,
            product_name=req.product_name, spec=req.spec,
            warehouse=req.warehouse, channel=req.channel,
            note=req.note or "手工调整")
    except inventory_svc.InventoryNotFound as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.get("/api/inventory/{sku_id}/logs")
def inventory_logs(sku_id: str, limit: int = 100):
    try:
        return inventory_svc.list_logs(sku_id, limit)
    except inventory_svc.InventoryNotFound as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.get("/api/customers")
def customers_list(q: str = "", include_demo: bool = False, page: int = 1,
                   page_size: int = 20, sort: str = "recent", risk: str = "",
                   segment: str = ""):
    if sort not in customers_svc.CUSTOMER_SORTS:
        raise HTTPException(status_code=422, detail="排序参数不合法")
    if segment and segment not in customers_svc.SEGMENTS:
        raise HTTPException(status_code=422, detail="人群筛选参数不合法")
    return customers_svc.list_customers(
        query=q, include_demo=include_demo, page=page, page_size=page_size,
        sort=sort, risk=risk, segment=segment)


@router.get("/api/customers/unlinked-consultations")
def customers_unlinked(page: int = 1, page_size: int = 20,
                       include_demo: bool = False):
    return customers_svc.unlinked_consultations(
        page=page, page_size=page_size, include_demo=include_demo)


@router.post("/api/customers/exports")
def customers_export(q: str = "", segment: str = "", risk: str = ""):
    return customers_svc.export_customers_csv(query=q, segment=segment, risk=risk)


@router.get("/api/customers/exports")
def customers_exports_list():
    return customers_svc.list_exports(domain="customers")


@router.get("/api/customers/{key}")
def customers_detail(key: str, include_demo: bool = False):
    try:
        return customers_svc.customer_detail(key, include_demo=include_demo)
    except customers_svc.CustomerNotFound as e:
        raise HTTPException(status_code=404, detail=str(e))


class TagRequest(BaseModel):
    tag: str = ""


class NoteRequest(BaseModel):
    text: str = ""
    author: str = "商家"


@router.post("/api/customers/{key}/tags")
def customers_tag_add(key: str, req: TagRequest):
    try:
        return customers_svc.add_customer_tag(key, req.tag)
    except customers_svc.CustomerNotFound as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.delete("/api/customers/{key}/tags")
def customers_tag_remove(key: str, tag: str = ""):
    try:
        return customers_svc.remove_customer_tag(key, tag)
    except customers_svc.CustomerNotFound as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.post("/api/customers/{key}/notes")
def customers_note_add(key: str, req: NoteRequest):
    try:
        return customers_svc.add_customer_note(key, req.text, author=req.author)
    except customers_svc.CustomerNotFound as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.get("/api/exports/{export_id}/download")
def exports_download(export_id: str):
    rec = customers_svc.get_export(export_id)
    if rec is None:
        raise HTTPException(status_code=404, detail="导出记录不存在或已被删除")
    from urllib.parse import quote
    ascii_name = "export.csv"
    return PlainTextResponse(
        rec["content"] or "", media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition":
                 f"attachment; filename=\"{ascii_name}\"; "
                 f"filename*=UTF-8''{quote(rec['filename'] or ascii_name)}"})
