"""营销中心-活动策划路由（domain-marketing）：活动 CRUD/参考日历/优惠测算/方案/复盘。

挂载方式（协调者合并 main.py）：
    from .services.marketing_router import router as _marketing_router
    app.include_router(_marketing_router)
"""
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from . import marketing as mkt

router = APIRouter(tags=["marketing"])


class CampaignIn(BaseModel):
    name: str = ""
    platform: str = ""
    start_date: str = ""
    end_date: str = ""
    campaign_type: str = "regular"
    target_gmv_cny: Optional[float] = None
    target_orders: Optional[int] = None
    status: str = "preparing"
    note: Optional[str] = None


class CampaignPatch(BaseModel):
    name: Optional[str] = None
    platform: Optional[str] = None
    start_date: Optional[str] = None
    end_date: Optional[str] = None
    campaign_type: Optional[str] = None
    target_gmv_cny: Optional[float] = None
    target_orders: Optional[int] = None
    status: Optional[str] = None
    note: Optional[str] = None


class PromoCalcIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    price_cny: float = Field(gt=0, le=100_000_000)
    quantity: int = Field(1, gt=0, le=100_000_000)
    purchase_cost_cny: Optional[float] = Field(None, ge=0, le=100_000_000)
    platform: str = ""
    category: str = ""
    product_name: str = ""
    shipping_cny: Optional[float] = Field(None, ge=0, le=100_000_000)
    platform_fee_rate: Optional[float] = Field(None, ge=0, le=1)
    ad_rate: Optional[float] = Field(None, ge=0, le=1)
    return_rate: Optional[float] = Field(None, ge=0, le=1)
    return_loss_rate: Optional[float] = Field(None, ge=0, le=1)
    fixed_cost_cny: Optional[float] = Field(None, ge=0, le=1_000_000_000_000)
    margin_floor_rate: Optional[float] = Field(None, ge=0, le=1)
    schemes: list = Field(default_factory=list, max_length=50)


class PlanIn(BaseModel):
    name: str = ""
    campaign_id: Optional[str] = None
    input: dict = {}
    # result 可由前端回传测算结果；缺省时后端按 input 重算，保证快照口径一致。
    result: Optional[dict] = None


def _calc_from_input(inp: dict):
    return mkt.calc_promo(
        price_cny=inp.get("price_cny"), schemes=inp.get("schemes") or [],
        quantity=inp.get("quantity") or 1,
        purchase_cost_cny=inp.get("purchase_cost_cny"),
        platform=inp.get("platform") or "", category=inp.get("category") or "",
        product_name=inp.get("product_name") or "",
        shipping_cny=inp.get("shipping_cny"),
        platform_fee_rate=inp.get("platform_fee_rate"), ad_rate=inp.get("ad_rate"),
        return_rate=inp.get("return_rate"), return_loss_rate=inp.get("return_loss_rate"),
        fixed_cost_cny=inp.get("fixed_cost_cny"),
        margin_floor_rate=inp.get("margin_floor_rate"))


# ---------------------------------------------------------------- 活动
@router.get("/api/marketing/campaigns")
def campaigns_list(status: str = "", platform: str = "", campaign_type: str = "",
                   q: str = "", page: int = 1, page_size: int = 20,
                   sort: str = "start"):
    if sort not in ("start", "created", "end"):
        raise HTTPException(status_code=422, detail="排序参数不合法")
    items = mkt.list_campaigns(status=status, platform=platform,
                               campaign_type=campaign_type, q=q, sort=sort)
    total = len(items)
    page = max(1, int(page or 1))
    page_size = min(100, max(1, int(page_size or 20)))
    total_pages = (total + page_size - 1) // page_size if total else 0
    start = (page - 1) * page_size
    page_items = items[start:start + page_size]
    # deep2-perf：批量效果摘要（同窗口+平台共享订单拉取），替代逐活动全量复盘
    effects = mkt.campaign_effect_summaries(page_items)
    for it in page_items:
        it["effect"] = effects[it["id"]]
    return {"items": page_items, "total": total, "page": page,
            "page_size": page_size, "total_pages": total_pages,
            "status_counts": mkt.campaign_status_counts(),
            "campaign_types": mkt.CAMPAIGN_TYPES,
            "campaign_statuses": mkt.CAMPAIGN_STATUSES,
            "effect_basis": "效果回收列口径：活动日期窗口内真实订单聚合（销售额为实收合计，让利为方案规则估算，毛利为商家成本配置口径）；无订单显示无数据。"}


@router.post("/api/marketing/campaigns")
def campaigns_create(req: CampaignIn):
    try:
        return mkt.create_campaign(
            name=req.name, platform=req.platform, start_date=req.start_date,
            end_date=req.end_date, campaign_type=req.campaign_type,
            target_gmv_cny=req.target_gmv_cny, target_orders=req.target_orders,
            status=req.status, note=req.note)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.get("/api/marketing/campaigns/{campaign_id}")
def campaigns_detail(campaign_id: str):
    camp = mkt.get_campaign(campaign_id, with_plans=True)
    if camp is None:
        raise HTTPException(status_code=404, detail="活动不存在或已被删除")
    camp["effect_review"] = mkt.campaign_effect_review(campaign_id)
    return camp


@router.get("/api/marketing/campaigns/{campaign_id}/effect-review")
def campaigns_effect_review(campaign_id: str):
    data = mkt.campaign_effect_review(campaign_id)
    if data is None:
        raise HTTPException(status_code=404, detail="活动不存在或已被删除")
    return data


@router.put("/api/marketing/campaigns/{campaign_id}")
def campaigns_update(campaign_id: str, req: CampaignPatch):
    try:
        camp = mkt.update_campaign(campaign_id, **req.model_dump(exclude_unset=True))
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    if camp is None:
        raise HTTPException(status_code=404, detail="活动不存在或已被删除")
    return camp


@router.delete("/api/marketing/campaigns/{campaign_id}")
def campaigns_delete(campaign_id: str):
    if not mkt.delete_campaign(campaign_id):
        raise HTTPException(status_code=404, detail="活动不存在或已被删除")
    return {"deleted": True, "id": campaign_id}


@router.get("/api/marketing/campaigns/{campaign_id}/review-data")
def campaigns_review_data(campaign_id: str):
    data = mkt.campaign_review_data(campaign_id)
    if data is None:
        raise HTTPException(status_code=404, detail="活动不存在或已被删除")
    return data


@router.get("/api/marketing/reference-calendar")
def reference_calendar():
    return mkt.reference_calendar()


# ---------------------------------------------------------------- 优惠测算与方案
@router.post("/api/marketing/promo/calc")
def promo_calc(req: PromoCalcIn):
    try:
        return _calc_from_input(req.model_dump())
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.post("/api/marketing/promo/plans")
def plans_create(req: PlanIn):
    try:
        result = req.result if req.result is not None else _calc_from_input(req.input)
        return mkt.save_plan(req.name, req.input, result, campaign_id=req.campaign_id)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.get("/api/marketing/promo/plans")
def plans_list(campaign_id: str = ""):
    items = mkt.list_plans(campaign_id=campaign_id)
    return {"items": items, "total": len(items)}


@router.get("/api/marketing/promo/plans/{plan_id}")
def plans_detail(plan_id: str):
    plan = mkt.get_plan(plan_id)
    if plan is None:
        raise HTTPException(status_code=404, detail="方案不存在或已被删除")
    return plan


@router.delete("/api/marketing/promo/plans/{plan_id}")
def plans_delete(plan_id: str):
    if not mkt.delete_plan(plan_id):
        raise HTTPException(status_code=404, detail="方案不存在或已被删除")
    return {"deleted": True, "id": plan_id}


# ---------------------------------------------------------------- 定价引擎
class PricingIn(BaseModel):
    target_margin_rate: float
    purchase_cost_cny: Optional[float] = None
    platform: str = ""
    category: str = ""
    product_name: str = ""
    shipping_cny: Optional[float] = Field(None, ge=0, le=100_000_000)
    platform_fee_rate: Optional[float] = Field(None, ge=0, le=1)
    ad_rate: Optional[float] = Field(None, ge=0, le=1)
    return_rate: Optional[float] = Field(None, ge=0, le=1)
    return_loss_rate: Optional[float] = Field(None, ge=0, le=1)
    channels: list = []
    keyword: str = ""
    products: Optional[list] = None
    market: str = "both"


@router.post("/api/marketing/pricing/suggest")
def pricing_suggest(req: PricingIn):
    try:
        return mkt.suggest_pricing(
            target_margin_rate=req.target_margin_rate,
            purchase_cost_cny=req.purchase_cost_cny, platform=req.platform,
            category=req.category, product_name=req.product_name,
            shipping_cny=req.shipping_cny, platform_fee_rate=req.platform_fee_rate,
            ad_rate=req.ad_rate, return_rate=req.return_rate,
            return_loss_rate=req.return_loss_rate, channels=req.channels,
            keyword=req.keyword, products=req.products, market=req.market)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


# ---------------------------------------------------------------- 广告诊断
class AdsImportIn(BaseModel):
    csv_text: str = ""
    default_platform: str = ""
    default_category: str = ""


@router.post("/api/marketing/ads/import")
def ads_import(req: AdsImportIn):
    if not req.csv_text.strip():
        raise HTTPException(status_code=422, detail="csv_text 不能为空")
    return mkt.import_ads_csv(req.csv_text, default_platform=req.default_platform,
                              default_category=req.default_category)


@router.get("/api/marketing/ads/rows")
def ads_rows(platform: str = "", category: str = ""):
    items = mkt.list_ads_rows(platform=platform, category=category)
    return {"items": items, "total": len(items)}


@router.get("/api/marketing/ads/diagnosis")
def ads_diagnosis(platform: str = "", category: str = ""):
    return mkt.ads_diagnosis(platform=platform, category=category)
