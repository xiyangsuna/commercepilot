"""选品深化路由（deep-selection）：价格分布/多关键词对比/敏感度/历史联动。

挂载方式（协调者合并 main.py）：
    from .services.selection_deep_router import router as _selection_deep_router
    app.include_router(_selection_deep_router)
"""
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from . import selection_deep as deep

router = APIRouter(tags=["selection-deep"])


class WeightsIn(BaseModel):
    demand: float = 0.25
    competition: float = 0.20
    margin: float = 0.25
    trend: float = 0.15
    risk: float = 0.15


class DistributionRequest(BaseModel):
    keyword: str = ""
    market: str = "both"
    budget_cny: float = 10000
    weights: Optional[WeightsIn] = None
    use_real: bool = True
    bucket_count: int = 8
    products: Optional[list] = None  # 提供时按给定真实样本直接算分布（口径标注 provided）


class CompareRequest(BaseModel):
    keywords: list
    market: str = "both"
    budget_cny: float = 10000
    weights: Optional[WeightsIn] = None
    use_real: bool = True


class SensitivityRequest(BaseModel):
    # 直接参数模式（前端利润面板 what-if）
    price_cny: Optional[float] = None
    cost_cny: Optional[float] = None
    shipping_cny: float = 0
    platform_fee_rate: float = 0
    ad_rate: float = 0
    return_rate: float = 0
    return_loss_rate: float = 0
    fixed_cost_cny: float = 10000
    scores: Optional[dict] = None
    weights: Optional[WeightsIn] = None
    confidence: Optional[float] = None
    go_eligible: bool = True
    # 候选模式：给 keyword（+可选 candidate_id）时从 analyze 候选与商家配置取参
    keyword: str = ""
    candidate_id: str = ""
    market: str = "both"
    budget_cny: float = 10000
    use_real: bool = True


class BundleRequest(BaseModel):
    keyword: str
    market: str = "both"
    budget_cny: float = 10000
    weights: Optional[WeightsIn] = None
    use_real: bool = True
    candidate_id: str = ""


def _weights(req):
    return req.weights.model_dump() if getattr(req, "weights", None) else None


def _check_market(market):
    if market not in ("cross_border", "domestic", "both"):
        raise HTTPException(status_code=422, detail="market 必须是 cross_border/domestic/both")


@router.post("/api/selection/deep/distribution")
def deep_distribution(req: DistributionRequest):
    _check_market(req.market)
    if req.bucket_count < 1 or req.bucket_count > 24:
        raise HTTPException(status_code=422, detail="bucket_count 必须在 1-24 之间")
    if req.products is not None:
        result = deep.price_distribution(req.products, req.bucket_count)
        result["keyword"] = req.keyword
        result["source"] = "provided_products"
        return result
    if len((req.keyword or "").strip()) < 2:
        raise HTTPException(status_code=422, detail="keyword 至少 2 个字（或提供 products）")
    result = deep.distribution_for_keyword(
        req.keyword.strip(), req.market, req.budget_cny, _weights(req),
        use_real=req.use_real, bucket_count=req.bucket_count)
    result["source"] = "analyze_real_products"
    return result


@router.post("/api/selection/deep/compare")
def deep_compare(req: CompareRequest):
    try:
        return deep.compare_keywords(req.keywords, req.market, req.budget_cny,
                                     _weights(req), use_real=req.use_real)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.post("/api/selection/deep/sensitivity")
def deep_sensitivity(req: SensitivityRequest):
    _check_market(req.market)
    if (req.keyword or "").strip():
        from .selection import analyze
        result = analyze(req.keyword.strip(), req.market, req.budget_cny,
                         _weights(req), use_real=req.use_real)
        candidates = result.get("candidates") or []
        target = None
        if req.candidate_id:
            target = next((c for c in candidates if c.get("id") == req.candidate_id), None)
            if target is None:
                raise HTTPException(status_code=404, detail="候选不存在（candidate_id 未命中本次分析）")
        else:
            go_candidates = [c for c in candidates if c.get("verdict") == "go"]
            target = deep._best_candidate(go_candidates or candidates)
        out = deep.sensitivity_for_candidate(target, budget_cny=req.budget_cny,
                                             weights=_weights(req))
        out["mode"] = "candidate"
        out["keyword"] = req.keyword.strip()
        out["selection_status"] = result.get("selection_status")
        return out
    try:
        out = deep.sensitivity_analysis(
            price=req.price_cny, cost=req.cost_cny, shipping=req.shipping_cny,
            fee_rate=req.platform_fee_rate, ad_rate=req.ad_rate,
            return_rate=req.return_rate, return_loss_rate=req.return_loss_rate,
            fixed=req.fixed_cost_cny, scores=req.scores, weights=_weights(req),
            confidence=req.confidence, go_eligible=req.go_eligible)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    out["mode"] = "params"
    return out


@router.get("/api/selection/deep/history")
def deep_history(keyword: str = ""):
    try:
        return deep.history_linkage(keyword)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.post("/api/selection/deep/bundle")
async def deep_bundle(req: BundleRequest):
    _check_market(req.market)
    if len((req.keyword or "").strip()) < 2:
        raise HTTPException(status_code=422, detail="keyword 至少 2 个字")
    from ..async_jobs import run_job_soft
    return await run_job_soft("deep_bundle_job",
        (req.keyword.strip(), req.market, req.budget_cny, _weights(req),
         req.use_real, req.candidate_id or None),
        meta={"kind": "deep_bundle", "keyword": req.keyword.strip()})
