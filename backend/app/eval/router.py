"""评估 API（v0.3）：报告 / 趋势 / 运行 / 候选审核队列 / 发布门禁。

协调者接线：app.include_router(eval_router)（本模块不改 main.py）。
"""
from typing import Optional

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from .. import observability
from . import runner

router = APIRouter(tags=["eval"])


class EvalRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    suites: Optional[list[str]] = Field(None, max_length=20)
    modules: Optional[list[str]] = Field(None, max_length=100)  # 精准回归：变更模块 → 子集
    repeats: int = Field(1, ge=1, le=5)


class ReleaseCheckRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    suites: Optional[list[str]] = Field(None, max_length=20)
    modules: Optional[list[str]] = Field(None, max_length=100)


def _resolve_suites(suites, modules):
    if modules:
        selected = runner.select_suites(modules)
        if selected:
            return runner.validate_suites(selected)
    return runner.validate_suites(suites)


def _validation_error(message):
    return JSONResponse(status_code=422, content={
        "error": {"code": "validation_error", "message": str(message)}})


@router.get("/api/eval/report")
def eval_report():
    """最近一次评估报告；无历史时即时运行一次。附基线门禁与检索指标。"""
    latest = observability.latest_eval_run()
    if latest is None:
        latest = runner.run_eval()
    out = dict(latest)
    try:
        chk = runner.compare_baseline(out, runner.load_baseline())
        out["baseline_pass"] = bool(chk.get("passed"))
        out["baseline_diffs"] = chk.get("diffs") or chk.get("differences") or []
    except Exception:
        out["baseline_pass"] = None
    try:
        from ..services.knowledge import evaluate_retrieval
        out["retrieval"] = evaluate_retrieval()
    except Exception:
        out["retrieval"] = None
    return out


@router.get("/api/eval/trends")
def eval_trends(limit: int = 50):
    """评估夜间趋势数据源：历次运行指标序列（漂移告警由自动化层消费）。"""
    runs = observability.list_eval_runs(limit=limit)
    return {"items": list(reversed(runs)), "total": len(runs),
            "baseline": runner.load_baseline()}


@router.post("/api/eval/run")
def eval_run(req: EvalRunRequest):
    try:
        suites = _resolve_suites(req.suites, req.modules)
        return runner.run_eval(suites=suites, repeats=req.repeats)
    except ValueError as e:
        return _validation_error(e)


@router.get("/api/eval/candidates")
def eval_candidates(status: str = ""):
    """AI 用例生成审核队列：失败轨迹自动生成的候选用例（去重打标）。"""
    items = runner.review_queue(status=status or None)
    return {"items": items, "total": len(items)}


@router.post("/api/eval/candidates/{candidate_id}/review")
def eval_candidate_review(candidate_id: str, decision: str = "approved"):
    if decision not in ("approved", "rejected"):
        return JSONResponse(status_code=422, content={
            "error": {"code": "validation_error",
                      "message": "decision 必须是 approved 或 rejected"}})
    found = runner.set_candidate_status(candidate_id, decision)
    if not found:
        return JSONResponse(status_code=404, content={
            "error": {"code": "not_found", "message": "候选用例不存在"}})
    return found


@router.get("/api/eval/ab")
def eval_ab(k: int = 5, b_mode: str = "no_rewrite"):
    """A/B 同口径对比：当前检索配置 vs 对照配置（配对 bootstrap 95% CI）。"""
    from . import ab
    try:
        return ab.ab_compare(k=k, b_mode=b_mode)
    except ValueError as e:
        return JSONResponse(status_code=422, content={
            "error": {"code": "validation_error", "message": str(e)}})


@router.post("/api/eval/release-check")
def eval_release_check(req: ReleaseCheckRequest):
    """发布门禁：运行评估并对比基线，低于门槛拦截并给差异明细。"""
    try:
        suites = _resolve_suites(req.suites, req.modules)
        result = runner.release_check(suites=suites)
    except ValueError as e:
        return _validation_error(e)
    if not result["passed"]:
        return JSONResponse(status_code=409, content=result)
    return result
