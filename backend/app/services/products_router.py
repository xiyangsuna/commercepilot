"""商品中心「在售商品」路由（domain-products）。

挂载方式（协调者合并 main.py）：
    from .services.products_router import router as _products_router
    app.include_router(_products_router)
"""
from typing import Optional

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field

from . import products as svc

router = APIRouter(tags=["products"])


class ProductCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = ""
    title: str = ""
    platform: str = "other"
    url: str = ""
    price_cny: Optional[float] = Field(None, ge=0, le=100_000_000)
    cost_cny: Optional[float] = Field(None, ge=0, le=100_000_000)
    category: str = ""
    status: str = "on_sale"
    lifecycle: str = "new"
    stock: Optional[int] = Field(None, ge=0, le=100_000_000)
    image_url: str = ""
    skus: list = Field(default_factory=list)


class SkuCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sku_code: str = ""
    spec: str = ""
    price_cny: Optional[float] = Field(None, ge=0, le=100_000_000)
    cost_cny: Optional[float] = Field(None, ge=0, le=100_000_000)
    stock: Optional[int] = Field(None, ge=0, le=100_000_000)


class SkuUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sku_code: Optional[str] = None
    spec: Optional[str] = None
    price_cny: Optional[float] = Field(None, ge=0, le=100_000_000)
    cost_cny: Optional[float] = Field(None, ge=0, le=100_000_000)
    stock: Optional[int] = Field(None, ge=0, le=100_000_000)


class PriceWatchScanRequest(BaseModel):
    product_ids: list = Field(default_factory=list)
    provided_samples: Optional[list] = None
    use_real: bool = True


class ProposalDecideRequest(BaseModel):
    approver: str = ""
    note: str = ""


class ProductUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Optional[str] = None
    category: Optional[str] = None
    platform: Optional[str] = None
    url: Optional[str] = None
    price_cny: Optional[float] = Field(None, ge=0, le=100_000_000)
    cost_cny: Optional[float] = Field(None, ge=0, le=100_000_000)
    status: Optional[str] = None
    lifecycle: Optional[str] = None
    stock: Optional[int] = Field(None, ge=0, le=100_000_000)
    image_url: Optional[str] = None


class ImportRequest(BaseModel):
    csv_text: str = ""
    default_platform: str = "other"


class FromSelectionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    candidate: Optional[dict] = None
    selection_id: str = ""
    case_id: str = ""
    name: str = ""
    keyword: str = ""
    platform: str = ""
    url: str = ""
    price_cny: Optional[float] = Field(None, ge=0, le=100_000_000)
    cost_cny: Optional[float] = Field(None, ge=0, le=100_000_000)
    category: str = ""
    status: str = "on_sale"
    lifecycle: str = "new"


class BatchStatusRequest(BaseModel):
    product_ids: list = Field(default_factory=list)
    status: str = "on_sale"


class BatchPriceItem(BaseModel):
    # 批量改价是逐条部分成功语义：单条价格不合法只让该条失败，
    # 不能在模型层用 gt/le 把整批请求打成 422。模型层只做类型与
    # 未知字段校验，价格范围由 svc.batch_price 逐条校验并计入 failed。
    model_config = ConfigDict(extra="forbid")
    product_id: str = ""
    id: str = ""
    price_cny: Optional[float] = None
    price: Optional[float] = None


class BatchPriceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    items: list[BatchPriceItem] = Field(default_factory=list, max_length=1000)


class ProductNoteRequest(BaseModel):
    text: str
    author: str = "商家"


class ProductExportRequest(BaseModel):
    platform: str = ""
    status: str = ""
    q: str = ""
    view: str = ""
    channel: str = ""


class FromListingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    material_id: str = ""
    listing_id: str = ""
    name: str = ""
    platform: str = ""
    url: str = ""
    price_cny: Optional[float] = Field(None, ge=0, le=100_000_000)
    cost_cny: Optional[float] = Field(None, ge=0, le=100_000_000)
    category: str = ""
    status: str = "on_sale"
    lifecycle: str = "new"


def _call(fn):
    try:
        return fn()
    except svc.ProductNotFound as e:
        raise HTTPException(status_code=404, detail=str(e))
    except svc.ProductConflict as e:
        raise HTTPException(status_code=409, detail=str(e))
    except svc.ProductError as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.get("/api/products")
def products_list(platform: str = "", status: str = "", lifecycle: str = "",
                  keyword: str = "", channel: str = "", q: str = "",
                  view: str = "", page: Optional[int] = None,
                  page_size: Optional[int] = None, sort: str = "created_desc"):
    return svc.list_products(platform, status, lifecycle, keyword,
                             channel=channel, q=q, view=view, page=page,
                             page_size=page_size, sort=sort)


@router.post("/api/products/batch-status")
def products_batch_status(req: BatchStatusRequest):
    return _call(lambda: svc.batch_status(req.product_ids, req.status))


@router.post("/api/products/batch-price")
def products_batch_price(req: BatchPriceRequest):
    return _call(lambda: svc.batch_price([it.model_dump(exclude_none=True) for it in req.items]))


@router.get("/api/products/price-history")
def products_price_history(limit: int = 100, offset: int = 0):
    return svc.price_history_recent(limit, offset)


@router.post("/api/products/export")
def products_export(req: ProductExportRequest):
    return svc.export_products(req.platform, req.status, req.q, req.view,
                               req.channel)


@router.get("/api/products/export/history")
def products_export_history(limit: int = 50):
    return svc.list_product_exports(limit)


@router.get("/api/products/export/{export_id}/download")
def products_export_download(export_id: str):
    try:
        rec = svc.get_product_export(export_id)
    except svc.ProductNotFound as e:
        raise HTTPException(status_code=404, detail=str(e))
    return Response(content=rec["csv_text"], media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition":
                             f'attachment; filename="{rec["filename"]}"'})


@router.post("/api/products")
def products_create(req: ProductCreateRequest):
    return _call(lambda: svc.create_manual(req.model_dump()))


@router.post("/api/products/import")
def products_import(req: ImportRequest):
    return _call(lambda: svc.import_csv(req.csv_text, req.default_platform))


@router.post("/api/products/from-selection")
def products_from_selection(req: FromSelectionRequest):
    return _call(lambda: svc.create_from_selection(req.model_dump()))


@router.post("/api/products/from-listing")
def products_from_listing(req: FromListingRequest):
    return _call(lambda: svc.create_from_listing(req.model_dump()))


@router.get("/api/products/adapters")
def products_adapters():
    return svc.adapters_status()


@router.post("/api/products/price-watch/scan")
def price_watch_scan(req: PriceWatchScanRequest):
    return _call(lambda: svc.scan_price_watch(
        product_ids=req.product_ids or None,
        provided_samples=req.provided_samples, use_real=req.use_real))


@router.get("/api/products/price-watch/proposals")
def price_watch_proposals(status: str = ""):
    return svc.list_proposals(status)


@router.post("/api/products/price-watch/proposals/{proposal_id}/approve")
def price_watch_approve(proposal_id: str, req: ProposalDecideRequest):
    return _call(lambda: svc.decide_proposal(proposal_id, "approve", req.approver, req.note))


@router.post("/api/products/price-watch/proposals/{proposal_id}/reject")
def price_watch_reject(proposal_id: str, req: ProposalDecideRequest):
    return _call(lambda: svc.decide_proposal(proposal_id, "reject", req.approver, req.note))


@router.get("/api/products/{product_id}")
def products_one(product_id: str):
    return _call(lambda: svc.get_product(product_id))


@router.put("/api/products/{product_id}")
def products_update(product_id: str, req: ProductUpdateRequest):
    # 用 model_fields_set 区分「未传」与「显式传 null」（清空拿货价）。
    edits = {k: getattr(req, k) for k in req.model_fields_set}
    return _call(lambda: svc.update_product(product_id, edits, price_source="manual"))


@router.post("/api/products/{product_id}/skus")
def products_sku_create(product_id: str, req: SkuCreateRequest):
    return _call(lambda: svc.add_sku(product_id, req.sku_code, req.spec,
                                     req.price_cny, req.cost_cny, req.stock))


@router.post("/api/products/{product_id}/notes")
def products_add_note(product_id: str, req: ProductNoteRequest):
    return _call(lambda: svc.add_product_note(product_id, req.text, req.author))


@router.put("/api/products/{product_id}/skus/{sku_id}")
def products_sku_update(product_id: str, sku_id: str, req: SkuUpdateRequest):
    edits = {k: getattr(req, k) for k in req.model_fields_set}
    return _call(lambda: svc.update_sku(product_id, sku_id, edits))
