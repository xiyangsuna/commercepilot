"""异步分析入口（v0.3）：分析启动走 task_queue，状态可查，队列满 429。

router 由协调者接线：POST /api/analysis/async、GET /api/analysis/async/{id}/status。
同步入口 POST /api/analysis/start 保留兼容。
"""
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from . import db
from .task_queue import QueueFullError, get_queue, register_task_function


def _now():
    return datetime.now(timezone.utc).isoformat()


def run_analysis_job(ctx, aid: str, question: str, market: str):
    """命名任务：Arq 模式由 worker 执行，兜底模式本地队列执行同一函数。"""
    from .agents.analysis_graph import run_analysis
    return run_analysis(question, market, analysis_id=aid)


register_task_function("run_analysis_job", run_analysis_job)


async def submit_analysis(question: str, market: str = "both") -> dict:
    """入队分析：先落 queued 占位行，再提交队列；队列满抛 QueueFullError。"""
    aid = f"ana-{uuid.uuid4().hex[:10]}"
    created = _now()
    db.save_analysis(aid, question, market, "queued", None,
                     {"id": aid, "question": question, "market": market,
                      "status": "queued", "created_at": created}, created, created)

    try:
        tid = await get_queue().submit_named(
            "run_analysis_job", (aid, question, market), task_id=aid,
            meta={"question": question, "market": market})
    except QueueFullError:
        db.save_analysis(aid, question, market, "rejected_queue_full", None,
                         {"id": aid, "question": question, "market": market,
                          "status": "rejected_queue_full", "created_at": created},
                         created, _now())
        raise
    return {"analysis_id": aid, "task_id": tid, "status": "queued"}


def analysis_status(analysis_id: str):
    q = get_queue()
    qs = q.status(analysis_id)
    payload = db.get_analysis(analysis_id)
    if not payload and not qs:
        return None
    return {"analysis_id": analysis_id,
            "status": (payload or {}).get("status") or (qs or {}).get("status"),
            "queue": qs,
            "queue_stats": q.stats(),
            "result_ready": bool(payload and payload.get("status") == "completed")}


router = APIRouter(tags=["analysis-async"])


class AsyncAnalysisRequest(BaseModel):
    question: str
    market: str = "both"


@router.post("/api/analysis/async", status_code=202)
async def analysis_async_start(req: AsyncAnalysisRequest):
    if not req.question or not req.question.strip():
        return JSONResponse(status_code=422, content={"error": {"code": "validation_error", "message": "question 不能为空"}})
    if req.market not in ("cross_border", "domestic", "both"):
        return JSONResponse(status_code=422, content={"error": {"code": "validation_error", "message": "market 必须是 cross_border/domestic/both"}})
    try:
        return await submit_analysis(req.question.strip(), req.market)
    except QueueFullError as e:
        return JSONResponse(status_code=429,
                            content={"error": {"code": "queue_full", "message": str(e)}})


@router.get("/api/analysis/async/{aid}/status")
def analysis_async_status(aid: str):
    st = analysis_status(aid)
    if not st:
        return JSONResponse(status_code=404, content={"error": {"code": "not_found", "message": "分析不存在"}})
    return st
