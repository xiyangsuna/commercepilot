"""深度分析增强端点（deep-analysis 变更，协调者在 main.py include_router 合并）。

- GET  /api/analysis/deep/templates                        模板库列表
- GET  /api/analysis/deep/templates/{template_id}          模板详情（含骨架）
- POST /api/analysis/deep/templates/{template_id}/apply    模板一键填充
- POST /api/analysis/deep/start                            带模板启动深度分析
- GET  /api/analysis/deep/{aid}/evidence-chain             结构化证据链
- GET  /api/analysis/deep/{aid}/sensitivity-chart          三变量敏感度图表数据
- GET  /api/analysis/deep/{aid}/export?format=md|html|pdf  报告导出

旧分析记录缺新字段时现场重算（纯函数），口径与新运行一致。
合并指令（协调者）：main.py 增加
  from .agents.analysis_deep_router import router as _analysis_deep_router
  app.include_router(_analysis_deep_router)
路径段数与既有 /api/analysis/{aid} 不冲突，注册顺序不敏感。
"""
from fastapi import APIRouter
from fastapi.responses import JSONResponse, PlainTextResponse, Response
from pydantic import BaseModel, Field
from typing import Optional
from urllib.parse import quote

from .. import db
from .analysis_graph import (apply_template, build_evidence_chain, build_report_html,
                             build_report_markdown, build_report_pdf,
                             build_sensitivity_chart, get_template, list_templates,
                             run_analysis)

router = APIRouter(tags=["analysis-deep"])


def _err(code, message, status=404):
    return JSONResponse(status_code=status, content={"error": {"code": code, "message": message}})


class TemplateApplyRequest(BaseModel):
    keyword: str = ""
    market: str = "both"


class DeepStartRequest(BaseModel):
    question: str
    market: str = "both"
    template_id: Optional[str] = None


@router.get("/api/analysis/deep/templates")
def deep_templates():
    return {"templates": list_templates(), "total": len(list_templates())}


@router.get("/api/analysis/deep/templates/{template_id}")
def deep_template_one(template_id: str):
    tpl = get_template(template_id)
    if not tpl:
        return _err("not_found", "模板不存在", 404)
    applied = apply_template(template_id, "{keyword}")
    return {"id": tpl["id"], "name": tpl["name"], "description": tpl["description"],
            "analysis_type": tpl["analysis_type"], "default_questions": tpl["default_questions"],
            "plan_skeleton": applied["plan_skeleton"], "evidence_checklist": tpl["evidence_checklist"]}


@router.post("/api/analysis/deep/templates/{template_id}/apply")
def deep_template_apply(template_id: str, req: TemplateApplyRequest):
    applied = apply_template(template_id, req.keyword, req.market)
    if not applied:
        return _err("not_found", "模板不存在", 404)
    return applied


@router.post("/api/analysis/deep/start")
async def deep_start(req: DeepStartRequest):
    question = req.question.strip()
    if len(question) < 6:
        return _err("validation_error", "问题至少 6 个字", 422)
    if req.template_id and not get_template(req.template_id):
        return _err("not_found", "模板不存在", 404)
    market = req.market if req.market in ("domestic", "cross_border", "both") else "both"
    from ..async_jobs import run_job_soft
    return await run_job_soft("analysis_deep_job",
        (question, market, req.template_id), meta={"kind": "analysis_deep"})


def _load(aid):
    payload = db.get_analysis(aid)
    if not payload:
        return None
    return payload


@router.get("/api/analysis/deep/{aid}/evidence-chain")
def deep_evidence_chain(aid: str):
    payload = _load(aid)
    if not payload:
        return _err("not_found", "分析不存在", 404)
    chain = payload.get("evidence_chain") or build_evidence_chain(
        payload.get("claims", []), payload.get("evidence", []),
        payload.get("conclusion", ""), payload.get("confidence"))
    return {"analysis_id": aid, "evidence_chain": chain}


@router.get("/api/analysis/deep/{aid}/sensitivity-chart")
def deep_sensitivity_chart(aid: str):
    payload = _load(aid)
    if not payload:
        return _err("not_found", "分析不存在", 404)
    chart = payload.get("sensitivity_chart")
    if chart is None:
        chart = build_sensitivity_chart(payload.get("candidate"), payload.get("risk"),
                                        payload.get("confidence"))
    return {"analysis_id": aid, "sensitivity_chart": chart,
            "available": chart is not None,
            "note": None if chart else "无选品候选，敏感度数据不可得"}


@router.get("/api/analysis/deep/{aid}/export")
def deep_export(aid: str, format: str = "md"):
    payload = _load(aid)
    if not payload:
        return _err("not_found", "分析不存在", 404)
    fmt = format.lower()
    base_name = f"analysis-{aid}"
    if fmt == "md":
        return PlainTextResponse(build_report_markdown(payload), media_type="text/markdown; charset=utf-8",
                                 headers={"Content-Disposition": f"attachment; filename=\"{base_name}.md\""})
    if fmt == "html":
        return Response(build_report_html(payload), media_type="text/html; charset=utf-8",
                        headers={"Content-Disposition": f"attachment; filename=\"{base_name}.html\""})
    if fmt == "pdf":
        pdf = build_report_pdf(payload)
        return Response(pdf, media_type="application/pdf",
                        headers={"Content-Disposition": f"attachment; filename=\"{base_name}.pdf\"",
                                 "X-PDF-Caliber": quote("纯文本排版PDF：内置CJK字体引用STSong-Light，未嵌入字体文件")})
    return _err("validation_error", "format 仅支持 md|html|pdf", 422)
