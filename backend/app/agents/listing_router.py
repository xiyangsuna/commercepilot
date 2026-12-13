"""LLM 状态与上架物料端点（协调者在 main.py include_router 合并）。

- GET  /api/llm/status                              LLM/规则模式明示
- POST /api/listing/materials                       生成物料（无 key → needs_llm）
- GET  /api/listing/materials/{material_id}         读取物料
- PUT  /api/listing/materials/{material_id}         人工编辑保存（护栏复检）
- GET  /api/listing/materials/{material_id}/export  导出（format=md|txt）
- POST /api/listing/materials/from-selection        以选品结果为上下文生成
"""
from fastapi import APIRouter
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel, Field
from typing import Optional

from ..config import llm_status
from .listing import (ProductParams, SelectionContext,
                      create_listing_material, get_listing_material,
                      update_listing_material, export_listing_markdown,
                      export_listing_text, selection_context_from_breakdown)

router = APIRouter(tags=["listing"])


class MaterialCreateRequest(BaseModel):
    params: ProductParams
    context: Optional[SelectionContext] = None


class MaterialFromSelectionRequest(BaseModel):
    params: ProductParams
    breakdown: Optional[dict] = None      # competitor_breakdown 形状
    candidate: Optional[dict] = None
    evidence: list = Field(default_factory=list)
    brand_names: list = Field(default_factory=list)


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
    """成本台账聚合（经营复盘消费）：总量/按 Agent/按模型/明细。"""
    from .llm_client import cost_ledger
    return cost_ledger(limit=limit)


@router.get("/api/llm/costs/{run_id}")
def get_llm_costs_by_run(run_id: str):
    from .llm_client import cost_ledger
    return cost_ledger(run_id=run_id)


@router.post("/api/listing/materials")
def create_material(req: MaterialCreateRequest):
    return create_listing_material(req.params, req.context)


@router.post("/api/listing/materials/from-selection")
def create_material_from_selection(req: MaterialFromSelectionRequest):
    context = selection_context_from_breakdown(
        req.breakdown, evidence=req.evidence,
        brand_names=req.brand_names, candidate=req.candidate)
    return create_listing_material(req.params, context)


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
