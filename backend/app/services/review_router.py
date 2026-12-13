"""经营复盘 + watchlist 路由（P0-7/P0-8）。

挂载方式（协调者合并 main.py）：
    from .services.review_router import router as _review_router
    app.include_router(_review_router)
"""
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from .. import cases as cases_mod
from . import review as review_svc
from . import sales as sales_svc
from . import watchlist as watchlist_svc

router = APIRouter(tags=["business-review"])


class SalesImportRequest(BaseModel):
    csv_text: str
    source: str = "manual"
    mapping: dict = None


class OutcomeRequest(BaseModel):
    listed: bool
    listed_at: str = None
    product: str = None
    actual_units: float = None
    actual_gross_profit: float = None
    note: str = ""


class WatchlistAddRequest(BaseModel):
    kind: str
    term: str


@router.post("/api/sales/import")
def sales_import(req: SalesImportRequest):
    try:
        return sales_svc.import_sales_csv(req.csv_text, source=req.source,
                                          mapping=req.mapping)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.get("/api/sales/summary")
def sales_summary(date_from: str = "", date_to: str = ""):
    return sales_svc.sales_summary(date_from, date_to)


@router.get("/api/sales/records")
def sales_records(date_from: str = "", date_to: str = "", limit: int = 100):
    return {"items": sales_svc.list_sales(date_from, date_to, limit)}


@router.get("/api/review/cases")
def review_cases(limit: int = 100):
    return {"items": cases_mod.list_cases_with_outcomes(limit)}


@router.post("/api/cases/{case_id}/outcome")
def case_outcome(case_id: str, req: OutcomeRequest):
    try:
        return cases_mod.record_outcome(
            case_id, req.listed, listed_at=req.listed_at,
            product=req.product, actual_units=req.actual_units,
            actual_gross_profit=req.actual_gross_profit, note=req.note)
    except KeyError:
        raise HTTPException(status_code=404,
                            detail=f"case not found: {case_id}")


@router.get("/api/review/report")
def review_report():
    return review_svc.review_report()


@router.get("/api/review/hit-rate")
def review_hit_rate():
    return review_svc.hit_rate()


@router.get("/api/watchlist")
def watchlist_list():
    return watchlist_svc.list_items()


@router.post("/api/watchlist")
def watchlist_add(req: WatchlistAddRequest):
    try:
        return watchlist_svc.add_item(req.kind, req.term)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.delete("/api/watchlist/{item_id}")
def watchlist_remove(item_id: int):
    if not watchlist_svc.remove_item(item_id=item_id):
        raise HTTPException(status_code=404,
                            detail=f"watchlist item not found: {item_id}")
    return {"removed": True, "id": item_id}


@router.get("/api/review/hotspot-daily")
def merchant_hotspot_daily(limit: int = 8):
    """商家化热点日报预览：watchlist 过滤排序 + 一键分析参数。"""
    from .hotspots import top_hotspots
    ranked = watchlist_svc.rank_hotspots(top_hotspots("all", 20), limit=limit)
    return ranked


@router.get("/api/automation/push-status")
def push_status(channel: str = "hotspot_daily"):
    from ..automation import get_last_push_status
    return get_last_push_status(channel)
