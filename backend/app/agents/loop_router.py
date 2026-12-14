"""自主循环 Agent 端点（deep2-loop，协调者在 main.py include_router 合并）。

- POST /api/loop/analysis/start   深度分析循环（立即返回 run_id；wait=true 同步等完成）
- POST /api/loop/hotspot/start    热点解读循环
- POST /api/loop/support/start    客服对话循环（只产待审批草稿，永不自动发送）
- GET  /api/loop/runs             循环运行列表（task_kind 过滤）
- GET  /api/loop/runs/{run_id}    轮次/证据/结论（轮询）
- GET  /api/loop/runs/{run_id}/replay  trace 逐轮回放数据

合并指令（协调者）：main.py 增加
  from .agents.loop_router import router as _loop_router
  app.include_router(_loop_router)
路径均为 /api/loop/* 4 段，与既有 /api/analysis/* 不冲突；
/runs 字面段在本模块内先于 /runs/{run_id} 注册。
"""
from typing import Optional

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .loop_engine import (LoopConfig, build_replay, get_loop_run,
                          list_loop_runs, start_loop_task)

router = APIRouter(tags=["autonomous-loop"])


def _err(code, message, status=404):
    return JSONResponse(status_code=status,
                        content={"error": {"code": code, "message": message}})


class LoopOptions(BaseModel):
    max_steps: int = Field(default=12, ge=1, le=50)
    max_cost_cny: Optional[float] = Field(default=None, ge=0)
    mode: str = "auto"          # auto | llm | rule
    wait: bool = False


class AnalysisLoopRequest(LoopOptions):
    question: str
    market: str = "both"
    budget_cny: float = 10000


class HotspotLoopRequest(LoopOptions):
    market: str = "all"
    keyword: str = ""


class SupportLoopRequest(LoopOptions):
    text: str
    order_hint: Optional[str] = None


def _config(req: LoopOptions) -> LoopConfig:
    mode = req.mode if req.mode in ("auto", "llm", "rule") else "auto"
    return LoopConfig(max_steps=req.max_steps, max_cost_cny=req.max_cost_cny,
                      mode=mode)


@router.post("/api/loop/analysis/start")
def loop_analysis_start(req: AnalysisLoopRequest):
    question = req.question.strip()
    if len(question) < 6:
        return _err("validation_error", "问题至少 6 个字", 422)
    market = req.market if req.market in ("domestic", "cross_border", "both") else "both"
    return start_loop_task("analysis",
                           {"question": question, "market": market,
                            "budget_cny": req.budget_cny or 10000},
                           config=_config(req), wait=req.wait)


@router.post("/api/loop/hotspot/start")
def loop_hotspot_start(req: HotspotLoopRequest):
    market = req.market if req.market in ("all", "domestic", "cross_border") else "all"
    return start_loop_task("hotspot",
                           {"market": market, "keyword": req.keyword.strip()},
                           config=_config(req), wait=req.wait)


@router.post("/api/loop/support/start")
def loop_support_start(req: SupportLoopRequest):
    text = req.text.strip()
    if not text:
        return _err("validation_error", "客服消息不能为空", 422)
    return start_loop_task("support",
                           {"text": text, "order_hint": req.order_hint},
                           config=_config(req), wait=req.wait)


@router.get("/api/loop/runs")
def loop_runs(limit: int = 20, task_kind: Optional[str] = None):
    return {"runs": list_loop_runs(limit=limit, task_kind=task_kind)}


@router.get("/api/loop/runs/{run_id}")
def loop_run_detail(run_id: str):
    run = get_loop_run(run_id)
    if run is None:
        return _err("not_found", "循环运行不存在")
    return run


@router.get("/api/loop/runs/{run_id}/replay")
def loop_run_replay(run_id: str):
    replay = build_replay(run_id)
    if replay is None:
        return _err("not_found", "循环运行不存在")
    return replay
