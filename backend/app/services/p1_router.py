"""P1 经营闭环路由（domain-p1）：评价管理+经营告警+结论事后验证。

挂载方式（协调者合并 main.py）：
    from .services.p1_router import router as _p1_router
    app.include_router(_p1_router)

端点：
    POST /api/reviews/import                    评价 CSV 导入
    GET  /api/reviews                           评价列表+情感/归因分布
    PUT  /api/reviews/{id}                      改处理状态/归因/情感
    POST /api/reviews/{id}/improve-suggestion   差评物料修补建议
    GET  /api/reviews/improvements              修补待办记录列表
    POST /api/alerts/scan                       告警扫描（五规则）
    GET  /api/alerts                            告警列表+汇总
    PUT  /api/alerts/{id}/ack                   确认/关闭
    POST /api/alerts/{id}/to-todo               转今日待办
    POST /api/hypotheses                        手工登记假设
    POST /api/hypotheses/sync-conclusions       自动登记结论/预测
    GET  /api/hypotheses                        假设列表+状态汇总
    PUT  /api/hypotheses/{id}/expectations      补充预期指标
    POST /api/hypotheses/{id}/verify            对账验证
    GET  /api/reports/objects                   报表对象库
"""
from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from . import alerts as alerts_svc
from . import hypotheses as hypo_svc
from . import reviews as reviews_svc

router = APIRouter(tags=["p1-operations-loop"])


class ReviewImportRequest(BaseModel):
    csv_text: str = ""
    default_platform: str = "other"
    mapping: Optional[dict] = None


class ReviewUpdateRequest(BaseModel):
    status: Optional[str] = None
    attribution: Optional[str] = None
    sentiment: Optional[str] = None


class ImproveRequest(BaseModel):
    create_todo: bool = False


class AckRequest(BaseModel):
    action: str = "ack"  # ack 确认 / close 关闭


class HypothesisCreateRequest(BaseModel):
    product: str = ""
    conclusion: str = ""
    expected_margin_rate: Optional[float] = None
    expected_units: Optional[float] = None
    verify_deadline: str = ""
    source_type: str = "manual"
    source_id: str = ""


class ExpectationsRequest(BaseModel):
    expected_margin_rate: Optional[float] = None
    expected_units: Optional[float] = None
    verify_deadline: Optional[str] = None


def _call(fn, not_found=(), bad_request=()):
    try:
        return fn()
    except not_found as e:
        raise HTTPException(status_code=404, detail=str(e))
    except bad_request as e:
        raise HTTPException(status_code=422, detail=str(e))


# ---------------------------------------------------------------- 评价管理
@router.post("/api/reviews/import")
def reviews_import(req: ReviewImportRequest):
    return _call(
        lambda: reviews_svc.import_reviews_csv(
            req.csv_text, req.default_platform, req.mapping),
        bad_request=(reviews_svc.ReviewError,))


@router.get("/api/reviews")
def reviews_list(platform: str = "", sentiment: str = "", attribution: str = "",
                 status: str = "", keyword: str = "", limit: int = 200):
    return reviews_svc.list_reviews(platform, sentiment, attribution, status,
                                    keyword, limit)


@router.get("/api/reviews/improvements")
def reviews_improvements(limit: int = 100):
    return reviews_svc.list_improvements(limit)


@router.put("/api/reviews/{review_id}")
def reviews_update(review_id: int, req: ReviewUpdateRequest):
    return _call(
        lambda: reviews_svc.update_review(
            review_id, req.status, req.attribution, req.sentiment),
        not_found=(reviews_svc.ReviewNotFound,),
        bad_request=(reviews_svc.ReviewError,))


@router.post("/api/reviews/{review_id}/improve-suggestion")
def reviews_improve(review_id: int, req: ImproveRequest):
    return _call(
        lambda: reviews_svc.improve_suggestion(review_id, req.create_todo),
        not_found=(reviews_svc.ReviewNotFound,),
        bad_request=(reviews_svc.ReviewError,))


# ---------------------------------------------------------------- 经营告警
@router.post("/api/alerts/scan")
def alerts_scan():
    return alerts_svc.scan_alerts()


@router.get("/api/alerts")
def alerts_list(status: str = "", level: str = "", domain: str = "",
                limit: int = 200):
    return alerts_svc.list_alerts(status, level, domain, limit)


@router.put("/api/alerts/{alert_id}/ack")
def alerts_ack(alert_id: int, req: AckRequest):
    return _call(lambda: alerts_svc.ack_alert(alert_id, req.action),
                 not_found=(alerts_svc.AlertNotFound,),
                 bad_request=(alerts_svc.AlertError,))


@router.post("/api/alerts/{alert_id}/to-todo")
def alerts_to_todo(alert_id: int):
    return _call(lambda: alerts_svc.alert_to_todo(alert_id),
                 not_found=(alerts_svc.AlertNotFound,),
                 bad_request=(alerts_svc.AlertError,))


# ---------------------------------------------------------------- 结论事后验证
@router.post("/api/hypotheses")
def hypotheses_create(req: HypothesisCreateRequest):
    return _call(
        lambda: hypo_svc.create_hypothesis(
            req.product, req.conclusion, req.expected_margin_rate,
            req.expected_units, req.verify_deadline, req.source_type,
            req.source_id),
        bad_request=(hypo_svc.HypothesisError,))


@router.post("/api/hypotheses/sync-conclusions")
def hypotheses_sync():
    return hypo_svc.sync_conclusions()


@router.get("/api/hypotheses")
def hypotheses_list(status: str = "", limit: int = 200):
    return hypo_svc.list_hypotheses(status, limit)


@router.put("/api/hypotheses/{hypothesis_id}/expectations")
def hypotheses_expectations(hypothesis_id: int, req: ExpectationsRequest):
    return _call(
        lambda: hypo_svc.update_expectations(
            hypothesis_id, req.expected_margin_rate, req.expected_units,
            req.verify_deadline),
        not_found=(hypo_svc.HypothesisNotFound,),
        bad_request=(hypo_svc.HypothesisError,))


@router.post("/api/hypotheses/{hypothesis_id}/verify")
def hypotheses_verify(hypothesis_id: int):
    return _call(lambda: hypo_svc.verify_hypothesis(hypothesis_id),
                 not_found=(hypo_svc.HypothesisNotFound,),
                 bad_request=(hypo_svc.HypothesisError,))


@router.get("/api/reports/objects")
def reports_objects(limit: int = 100):
    return hypo_svc.report_objects(limit)
