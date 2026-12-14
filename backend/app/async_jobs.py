"""长耗时同步入口的软超时异步化（bugsweep F6）。

选品/流水线/深度分析等入口可能抓取多源数据并运行 Agent，同步 HTTP
容易被代理或浏览器超时。统一策略：先入队，短暂等待；完成则直接返回
结果，未完成返回 202 + task_id，前端轮询 /api/jobs/{task_id} 取结果。
"""
import asyncio
import os
import time

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from .task_queue import QueueFullError, get_queue, register_task_function

router = APIRouter(tags=["async-jobs"])


def _wait_seconds() -> float:
    try:
        return max(0.0, min(30.0, float(os.environ.get("SYNC_JOB_WAIT_SECONDS", "8"))))
    except ValueError:
        return 8.0


def _connectors_configured() -> bool:
    return any(os.environ.get(k) for k in (
        "DINGTALK_WEBHOOK_URL", "FEISHU_WEBHOOK_URL",
        "WECOM_WEBHOOK_URL", "GENERIC_WEBHOOK_URL"))


def selection_analyze_job(ctx, keyword, market, budget_cny, weights, use_real,
                          force_refresh=False):
    from .services.selection import analyze
    return analyze(keyword, market, budget_cny, weights, use_real=use_real,
                   force_refresh=force_refresh)


def pipeline_start_job(ctx, category, market, budget_cny):
    from .agents.pipeline_graph import start_pipeline
    return start_pipeline(category, market, budget_cny)


def deep_bundle_job(ctx, keyword, market, budget_cny, weights, use_real, candidate_id):
    from .services import selection_deep as deep
    return deep.deep_bundle(keyword, market, budget_cny, weights,
                            use_real=use_real, candidate_id=candidate_id or None)


def analysis_deep_job(ctx, question, market, template_id):
    from .agents.analysis_graph import run_analysis
    return run_analysis(question, market=market, template_id=template_id)


def analysis_start_job(ctx, question, market):
    from .agents.analysis_graph import run_analysis
    result = run_analysis(question, market)
    try:
        from .services.metrics import compute_run_metrics
        result["metrics"] = compute_run_metrics("analysis", result.get("id"))
    except Exception:
        result["metrics"] = None
    try:
        from .automation import generate_analysis_report
        result["report"] = generate_analysis_report(result.get("id"))
    except Exception:
        result["report"] = None
    try:
        if _connectors_configured():
            from .connectors import push_analysis_report
            result["connector_push"] = push_analysis_report(
                {"conclusion": result.get("conclusion") or result.get("summary") or "",
                 "confidence": result.get("confidence"),
                 "question": question,
                 "evidence": result.get("evidence") or result.get("evidence_chain") or [],
                 "run_id": result.get("id")},
                callback_base_url=os.environ.get("CONNECTOR_CALLBACK_BASE_URL", ""))
    except Exception:
        result["connector_push"] = None
    return result


register_task_function("selection_analyze_job", selection_analyze_job)
register_task_function("pipeline_start_job", pipeline_start_job)
register_task_function("deep_bundle_job", deep_bundle_job)
register_task_function("analysis_deep_job", analysis_deep_job)
register_task_function("analysis_start_job", analysis_start_job)


async def run_job_soft(name: str, args: tuple, meta: dict | None = None):
    """入队并短暂等待：完成返回结果，未完成返回 202 轮询句柄。"""
    queue = get_queue()
    try:
        task_id = await queue.submit_named(name, args, meta=meta or {})
    except QueueFullError as e:
        return JSONResponse(status_code=429, content={
            "error": {"code": "queue_full", "message": str(e)}})
    deadline = time.monotonic() + _wait_seconds()
    while time.monotonic() < deadline:
        status = queue.status(task_id) or {}
        if status.get("status") == "completed":
            result = queue.result(task_id)
            return result if result is not None else {
                "task_id": task_id, "status": "completed"}
        if status.get("status") in ("failed", "interrupted"):
            return JSONResponse(status_code=500, content={
                "error": {"code": "internal_error",
                          "message": status.get("error") or "任务执行失败，请稍后重试"}})
        await asyncio.sleep(0.05)
    status = queue.status(task_id) or {}
    return JSONResponse(status_code=202, content={
        "task_id": task_id,
        "status": status.get("status") or "queued",
        "poll_url": f"/api/jobs/{task_id}",
        "message": "任务已受理，正在后台执行",
    })


@router.get("/api/jobs/{task_id}")
def job_status(task_id: str):
    queue = get_queue()
    status = queue.status(task_id)
    if not status:
        return JSONResponse(status_code=404, content={
            "error": {"code": "not_found", "message": "任务不存在"}})
    out = {"task_id": task_id, "status": status.get("status"),
           "submitted_at": status.get("submitted_at"),
           "started_at": status.get("started_at"),
           "finished_at": status.get("finished_at")}
    if status.get("status") == "completed":
        out["result"] = queue.result(task_id)
    elif status.get("status") in ("failed", "interrupted"):
        out["error"] = {"code": "internal_error",
                        "message": status.get("error") or "任务执行失败，请稍后重试"}
    return out
