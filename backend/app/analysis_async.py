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


FAILURE_MESSAGE = "分析执行失败，请稍后重试；如持续出现，请联系管理员。"


def _save_failed_analysis(aid: str, question: str, market: str):
    existing = db.get_analysis(aid) or {}
    created = existing.get("created_at") or _now()
    payload = {
        **existing,
        "id": aid,
        "question": existing.get("question") or question,
        "market": existing.get("market") or market,
        "status": "failed",
        "created_at": created,
        "error": {"code": "internal_error", "message": FAILURE_MESSAGE},
        "failure_reason": FAILURE_MESSAGE,
    }
    db.save_analysis(aid, payload["question"], payload["market"], "failed",
                     existing.get("parent_id"), payload, created, _now())
    return payload


def run_analysis_job(ctx, aid: str, question: str, market: str):
    """命名任务：Arq 模式由 worker 执行，兜底模式本地队列执行同一函数。"""
    from .agents.analysis_graph import run_analysis
    try:
        return run_analysis(question, market, analysis_id=aid)
    except Exception:
        import logging
        logging.getLogger("commercepilot.analysis_async").exception(
            "异步分析执行失败 analysis_id=%s", aid)
        _save_failed_analysis(aid, question, market)
        raise RuntimeError(FAILURE_MESSAGE) from None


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


def reconcile_analysis_status(analysis_id: str):
    """队列已终态而分析占位仍 queued/running 时，回写分析终态。

    覆盖旧版本遗留记录、Arq worker 异常及任务层先落终态的竞态，避免前端永久轮询。
    """
    payload = db.get_analysis(analysis_id)
    qs = get_queue().status(analysis_id)
    if not payload:
        return None, qs
    queue_status = (qs or {}).get("status")
    if queue_status in ("failed", "interrupted") and payload.get("status") in ("queued", "running"):
        created = payload.get("created_at") or _now()
        payload = {**payload, "status": queue_status}
        if queue_status == "failed":
            payload["error"] = {"code": "internal_error", "message": FAILURE_MESSAGE}
            payload["failure_reason"] = FAILURE_MESSAGE
        else:
            payload["interrupted_reason"] = "进程重启，任务中断，可重跑"
        db.save_analysis(analysis_id, payload.get("question", ""), payload.get("market", "both"),
                         queue_status, payload.get("parent_id"), payload, created, _now())
    return payload, qs


def analysis_status(analysis_id: str):
    q = get_queue()
    payload, qs = reconcile_analysis_status(analysis_id)
    if not payload and not qs:
        return None
    status = (payload or {}).get("status") or (qs or {}).get("status")
    return {"analysis_id": analysis_id,
            "status": status,
            "queue": qs,
            "queue_stats": q.stats(),
            "result_ready": bool(payload and payload.get("status") == "completed"),
            "terminal": status in ("completed", "failed", "interrupted", "rejected_queue_full")}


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
