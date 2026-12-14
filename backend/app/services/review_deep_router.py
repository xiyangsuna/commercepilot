"""热点+复盘深度优化路由（模块 D）。

挂载方式（协调者合并 main.py）：
    from .services.review_deep_router import router as _review_deep_router
    app.include_router(_review_deep_router)
"""
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from . import reports as reports_svc
from . import review as review_svc
from . import sales as sales_svc
from . import watchlist as watchlist_svc

router = APIRouter(tags=["deep-review"])


class TopicsRequest(BaseModel):
    topic: str
    category: str = ""
    brands: list = []
    heat: float = None
    velocity: float = None
    use_llm: bool = True


class SeedRequest(BaseModel):
    topic: str
    keyword: str = ""
    market: str = "domestic"
    source: str = "web"
    explanation: str = ""


class CardActionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: str = Field(min_length=1, max_length=40)
    topic: str = Field(min_length=1, max_length=200)
    keyword: str = Field("", max_length=200)
    market: str = Field("domestic", max_length=20)
    kind: str = Field("keyword", max_length=20)
    term: str = Field("", max_length=200)
    source: str = Field("card", max_length=40)


class PredictionRequest(BaseModel):
    product: str
    price: float
    units: float
    return_rate: float
    ad_rate: float
    unit_cost: float
    category: str = ""
    case_id: str = ""
    shipping: float = 0.0
    fee_rate: float = 0.0
    return_loss_rate: float = 0.5


class AdSpendRequest(BaseModel):
    product: str
    spend: float
    category: str = ""
    period_from: str = ""
    period_to: str = ""


class AttributionRequest(BaseModel):
    predicted: dict
    actual: dict


class ConclusionRequest(BaseModel):
    title: str
    body: str
    approved: bool
    approved_by: str = ""
    category: str = ""
    evidence: dict = {}


def _ranked(limit: int):
    from .hotspots import top_hotspots
    return watchlist_svc.rank_hotspots(top_hotspots("all", 30), limit=limit)


# ---------------- 热点深化 ----------------

@router.get("/api/hotspots/deep/explained")
def hotspots_explained(limit: int = Query(10, ge=1, le=100)):
    """带命中解释的商家化热点（为什么推给你）。"""
    return _ranked(limit)


@router.post("/api/hotspots/deep/topics")
def hotspot_topics(req: TopicsRequest):
    item = {"topic": req.topic, "category": req.category,
            "brands": req.brands, "heat": req.heat, "velocity": req.velocity}
    return watchlist_svc.content_topics(item, use_llm=req.use_llm)


@router.post("/api/hotspots/deep/seed")
def hotspot_seed(req: SeedRequest):
    """热点一键带入选品：记录事件并返回选品参数。"""
    try:
        return watchlist_svc.record_seed_event(
            req.topic, req.keyword, req.market, source=req.source,
            explanation=req.explanation)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.get("/api/hotspots/deep/seed-events")
def hotspot_seed_events(limit: int = Query(50, ge=1, le=200)):
    return {"items": watchlist_svc.list_seed_events(limit)}


@router.get("/api/hotspots/deep/card-payload")
def hotspot_card_payload(topic: str = "", base_url: str = ""):
    """日报卡片 payload（飞书+钉钉，含三操作按钮）。"""
    ranked = _ranked(20)["items"]
    item = next((i for i in ranked
                 if topic and topic in (i.get("topic") or "")), None)
    if item is None:
        item = ranked[0] if ranked else {"topic": topic or "热点",
                                          "category": "", "heat": 0,
                                          "velocity": 0}
    return reports_svc.build_hotspot_card_payloads(item, base_url=base_url)


@router.post("/api/hotspots/deep/card-action")
def hotspot_card_action_post(req: CardActionRequest):
    """卡片动作分发（飞书回调 value / mock 点击共用）。"""
    try:
        return watchlist_svc.dispatch_card_action(
            req.action, req.topic, keyword=req.keyword, market=req.market,
            kind=req.kind, term=req.term, source=req.source)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.get("/api/hotspots/deep/card-action")
def hotspot_card_action_get(action: str = Query(..., min_length=1, max_length=40), topic: str = Query(..., min_length=1, max_length=200), keyword: str = "",
                            market: str = "domestic", kind: str = "keyword",
                            term: str = ""):
    """钉钉 actionURL 回调入口（GET）。"""
    try:
        return watchlist_svc.dispatch_card_action(
            action, topic, keyword=keyword, market=market, kind=kind,
            term=term, source="dingtalk_card")
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.get("/api/hotspots/deep/action-events")
def hotspot_action_events(limit: int = Query(50, ge=1, le=200)):
    return {"items": watchlist_svc.list_action_events(limit)}


# ---------------- 复盘深化 ----------------

@router.post("/api/review/deep/predictions")
def prediction_create(req: PredictionRequest):
    try:
        return review_svc.record_prediction(
            req.product, req.price, req.units, req.return_rate, req.ad_rate,
            req.unit_cost, category=req.category, case_id=req.case_id,
            shipping=req.shipping, fee_rate=req.fee_rate,
            return_loss_rate=req.return_loss_rate)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.get("/api/review/deep/predictions")
def prediction_list(limit: int = 100):
    return {"items": review_svc.list_predictions(limit)}


@router.post("/api/review/deep/ad-spend")
def ad_spend_create(req: AdSpendRequest):
    try:
        return sales_svc.record_ad_spend(
            req.product, req.spend, category=req.category,
            period_from=req.period_from, period_to=req.period_to)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.post("/api/review/deep/attribution")
def attribution_compute(req: AttributionRequest):
    """显式参数四因素归因（确定性公式）。"""
    return review_svc.profit_attribution(req.predicted, req.actual)


@router.get("/api/review/deep/attribution")
def attribution_by_product(product: str, date_from: str = "",
                           date_to: str = ""):
    """按商品归因：预测登记 vs 销售聚合实际值。"""
    return review_svc.attribution_for_product(product, date_from, date_to)


@router.get("/api/review/deep/category-review")
def category_review():
    return review_svc.category_review()


@router.get("/api/review/deep/conclusions/draft")
def conclusions_draft():
    return {"items": review_svc.draft_conclusions(),
            "note": "草稿未经批准不会写入 playbook"}


@router.post("/api/review/deep/conclusions/approve")
def conclusions_approve(req: ConclusionRequest):
    try:
        return review_svc.approve_conclusion(
            req.title, req.body, req.approved, approved_by=req.approved_by,
            category=req.category, evidence=req.evidence)
    except Exception as e:
        raise HTTPException(status_code=422, detail=f"结论沉淀失败: {e}")


@router.get("/api/review/deep/conclusions")
def conclusions_list(limit: int = 50):
    return {"items": review_svc.list_conclusions(limit)}


@router.get("/api/review/deep/playbook-refs")
def playbook_refs(keyword: str, limit: int = 5):
    """选品侧引用通路：按关键词检索已沉淀 playbook。"""
    return review_svc.playbook_references_for(keyword, limit)


@router.get("/api/review/deep/weekly")
def weekly_report(days: int = 7):
    return reports_svc.weekly_review_report(days)


@router.post("/api/review/deep/weekly/push")
def weekly_push(days: int = 7):
    return reports_svc.push_weekly_review(days)
