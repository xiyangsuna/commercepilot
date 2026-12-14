"""六阶段深度分析链条端点（deep-analysis-chain 变更，协调者在 main.py include_router 合并）。

- POST /api/analysis/chain/plan        生成计划（任务理解+可编辑子问题，无副作用）
- POST /api/analysis/chain/start       带确认计划执行（立即返回 run_id 后台执行；wait=true 同步等完成）
- GET  /api/analysis/chain/runs        历史 run 列表
- GET  /api/analysis/chain/{run_id}    阶段记录+证据/发现/质疑/结论（轮询）

合并指令（协调者）：main.py 增加
  from .agents.analysis_chain_router import router as _analysis_chain_router
  app.include_router(_analysis_chain_router)
路径为 4 段，与既有 /api/analysis/{aid}（3 段）不冲突，注册顺序不敏感；
/runs 字面段须在 /{run_id} 之前注册（本模块内已按此顺序定义）。
"""
from typing import List, Optional

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .analysis_chain import DECISION_LABELS, get_run, list_runs, make_plan, start_chain

router = APIRouter(tags=["analysis-chain"])


def _err(code, message, status=404):
    return JSONResponse(status_code=status, content={"error": {"code": code, "message": message}})


class PlanRequest(BaseModel):
    question: str
    market: str = "both"
    budget_cny: float = 10000


class SubQuestionIn(BaseModel):
    id: Optional[str] = None
    question: str
    evidence_types: List[str] = Field(default_factory=list)
    evidence_needed: List[str] = Field(default_factory=list)
    tools: List[dict] = Field(default_factory=list)
    evidence_standard: dict = Field(default_factory=dict)


class ChainStartRequest(BaseModel):
    question: str
    market: str = "both"
    budget_cny: float = 10000
    sub_questions: Optional[List[SubQuestionIn]] = None
    decision_type: Optional[str] = None
    wait: bool = False


def _check_market(market):
    return market if market in ("domestic", "cross_border", "both") else "both"


@router.post("/api/analysis/chain/plan")
def chain_plan(req: PlanRequest):
    question = req.question.strip()
    if len(question) < 6:
        return _err("validation_error", "问题至少 6 个字", 422)
    return make_plan(question, _check_market(req.market), req.budget_cny or 10000)


@router.post("/api/analysis/chain/start")
def chain_start(req: ChainStartRequest):
    question = req.question.strip()
    if len(question) < 6:
        return _err("validation_error", "问题至少 6 个字", 422)
    if req.decision_type and req.decision_type not in DECISION_LABELS:
        return _err("validation_error", "decision_type 不合法", 422)
    subs = None
    if req.sub_questions is not None:
        subs = [s.model_dump() for s in req.sub_questions]
        if not subs:
            return _err("validation_error", "确认计划至少保留 1 个子问题", 422)
    return start_chain(question, _check_market(req.market), req.budget_cny or 10000,
                       sub_questions=subs, decision_type=req.decision_type,
                       wait=req.wait)


@router.get("/api/analysis/chain/runs")
def chain_runs(limit: int = 20):
    return list_runs(limit=max(1, min(limit, 100)))


@router.get("/api/analysis/chain/{run_id}")
def chain_one(run_id: str):
    run = get_run(run_id)
    if not run:
        return _err("not_found", "链条运行不存在", 404)
    return run
