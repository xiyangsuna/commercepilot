"""LLM 状态与上架物料端点（协调者在 main.py include_router 合并）。

- GET  /api/llm/status                              LLM/规则模式明示
- POST /api/listing/materials                       生成物料（无 key → needs_llm；versions 三版本）
- GET  /api/listing/materials/{material_id}         读取物料
- PUT  /api/listing/materials/{material_id}         人工编辑保存（护栏复检）
- GET  /api/listing/materials/{material_id}/export  导出（format=md|txt）
- POST /api/listing/materials/from-selection        以选品结果为上下文生成
- POST /api/listing/rules/check                     平台标题/物料规则检查（命中明细）
- POST /api/listing/materials/{material_id}/versions 为已有物料补生成三版本
- GET  /api/listing/materials/{material_id}/quality  质量评分+规则命中+主图建议
- POST /api/listing/quality/evaluate                未保存草稿的质量评估
"""
from fastapi import APIRouter
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel, Field
from typing import Optional

from ..config import llm_status
from .listing import (ProductParams, SelectionContext, VERSION_ANGLES,
                      analyze_listing_rules, build_main_image_suggestion,
                      create_listing_material, generate_versions_for_material,
                      get_listing_material, score_listing_quality,
                      update_listing_material, export_listing_markdown,
                      export_listing_text, selection_context_from_breakdown)

router = APIRouter(tags=["listing"])


class MaterialCreateRequest(BaseModel):
    params: ProductParams
    context: Optional[SelectionContext] = None
    versions: Optional[list] = None  # ["functional","scenario","value"] 子集


class MaterialFromSelectionRequest(BaseModel):
    params: ProductParams
    breakdown: Optional[dict] = None      # competitor_breakdown 形状
    candidate: Optional[dict] = None
    evidence: list = Field(default_factory=list)
    brand_names: list = Field(default_factory=list)
    versions: Optional[list] = None


class MaterialEditRequest(BaseModel):
    title_cn: Optional[str] = None
    title_en: Optional[str] = None
    selling_points: Optional[list] = None
    detail_sections: Optional[list] = None
    pricing_script: Optional[list] = None
    search_keywords: Optional[list] = None
    target_platform: Optional[str] = None
    brand_names: list = Field(default_factory=list)


def _err(code, message, status=400):
    return {"error": {"code": code, "message": message}}, status


@router.get("/api/llm/status")
def get_llm_status():
    return llm_status()


@router.get("/api/llm/costs")
def get_llm_costs(limit: int = 200):
    limit = min(1000, max(1, int(limit)))
    """成本台账聚合（经营复盘消费）：总量/按 Agent/按模型/明细。"""
    from .llm_client import cost_ledger
    return cost_ledger(limit=limit)


@router.get("/api/llm/costs/{run_id}")
def get_llm_costs_by_run(run_id: str):
    from .. import db
    from .llm_client import cost_ledger
    # run_id 须对应真实运行/分析/任务/轨迹；拼错 id 不再静默返回全零台账。
    exists = bool(db.get_run(run_id) or db.get_analysis(run_id)
                  or db.get_task(run_id) or db.list_trace(run_id))
    if not exists:
        return JSONResponse(status_code=404, content={
            "error": {"code": "not_found", "message": "运行记录不存在"}})
    return cost_ledger(run_id=run_id)


@router.post("/api/listing/materials")
def create_material(req: MaterialCreateRequest):
    return create_listing_material(req.params, req.context, versions=req.versions)


@router.post("/api/listing/materials/from-selection")
def create_material_from_selection(req: MaterialFromSelectionRequest):
    context = selection_context_from_breakdown(
        req.breakdown, evidence=req.evidence,
        brand_names=req.brand_names, candidate=req.candidate)
    return create_listing_material(req.params, context, versions=req.versions)


class RulesCheckRequest(BaseModel):
    title_cn: str = ""
    title_en: str = ""
    platform: str = "taobao"
    keywords: list = Field(default_factory=list)
    brand_names: list = Field(default_factory=list)
    forbidden_words: list = Field(default_factory=list)
    selling_points: list = Field(default_factory=list)
    detail_sections: list = Field(default_factory=list)
    pricing_script: list = Field(default_factory=list)
    search_keywords: list = Field(default_factory=list)


@router.post("/api/listing/rules/check")
def check_rules(req: RulesCheckRequest):
    """平台规则检查：标题结构规则 + 全字段词库扫描，返回命中明细与标题度量。"""
    listing = {
        "title_cn": req.title_cn, "title_en": req.title_en,
        "target_platform": req.platform,
        "selling_points": [{"text": s.get("text", "")} if isinstance(s, dict)
                           else {"text": str(s)} for s in req.selling_points],
        "detail_sections": req.detail_sections,
        "pricing_script": req.pricing_script,
        "search_keywords": req.search_keywords,
    }
    return analyze_listing_rules(listing, req.platform,
                                 brand_names=req.brand_names,
                                 forbidden_words=req.forbidden_words,
                                 keywords=req.keywords)


class VersionsRequest(BaseModel):
    angles: list = Field(default_factory=lambda: list(VERSION_ANGLES))


@router.post("/api/listing/materials/{material_id}/versions")
def create_versions(material_id: str, req: VersionsRequest):
    angles = [a for a in req.angles if a in VERSION_ANGLES]
    if not angles:
        body, status = _err("invalid_angles",
                            f"angles 须为 {list(VERSION_ANGLES)} 的非空子集")
        return JSONResponse(body, status_code=status)
    updated = generate_versions_for_material(material_id, angles)
    if updated is None:
        body, status = _err("not_found", "物料不存在", 404)
        return JSONResponse(body, status_code=status)
    return updated


class QualityEvaluateRequest(BaseModel):
    listing: dict = Field(default_factory=dict)
    platform: Optional[str] = None
    brand_names: list = Field(default_factory=list)
    forbidden_words: list = Field(default_factory=list)


def _quality_payload(listing: dict, platform=None, brand_names=None,
                     forbidden_words=None) -> dict:
    analysis = analyze_listing_rules(listing, platform, brand_names, forbidden_words)
    return {
        "platform": analysis["platform"],
        "platform_label": analysis["platform_label"],
        "quality_score": score_listing_quality(listing, platform,
                                               brand_names=brand_names,
                                               forbidden_words=forbidden_words),
        "rule_hits": analysis["rule_hits"],
        "title_metrics": analysis["title_metrics"],
        "summary": analysis["summary"],
        "main_image_suggestion": build_main_image_suggestion(listing),
    }


@router.post("/api/listing/quality/evaluate")
def evaluate_quality(req: QualityEvaluateRequest):
    """对未保存草稿做质量评估：评分 + 规则命中 + 主图建议（确定性计算）。"""
    return _quality_payload(req.listing, req.platform, req.brand_names,
                            req.forbidden_words)


@router.get("/api/listing/materials/{material_id}/quality")
def get_quality(material_id: str):
    material = get_listing_material(material_id)
    if material is None:
        body, status = _err("not_found", "物料不存在", 404)
        return JSONResponse(body, status_code=status)
    stored_context = material.get("selection_context") or {}
    payload = _quality_payload(material, material.get("target_platform"),
                               brand_names=stored_context.get("brand_names") or [])
    payload["material_id"] = material_id
    return payload


@router.get("/api/listing/materials/{material_id}")
def get_material(material_id: str):
    material = get_listing_material(material_id)
    if material is None:
        body, status = _err("not_found", "物料不存在", 404)
        return JSONResponse(body, status_code=status)
    return material


@router.put("/api/listing/materials/{material_id}")
def edit_material(material_id: str, req: MaterialEditRequest):
    edits = {k: v for k, v in req.model_dump().items() if v is not None}
    updated = update_listing_material(material_id, edits)
    if updated is None:
        body, status = _err("not_found", "物料不存在", 404)
        return JSONResponse(body, status_code=status)
    return updated


@router.get("/api/listing/materials/{material_id}/export")
def export_material(material_id: str, format: str = "md"):
    material = get_listing_material(material_id)
    if material is None:
        body, status = _err("not_found", "物料不存在", 404)
        return JSONResponse(body, status_code=status)
    if format == "txt":
        return PlainTextResponse(export_listing_text(material))
    return PlainTextResponse(export_listing_markdown(material),
                             media_type="text/markdown; charset=utf-8")
