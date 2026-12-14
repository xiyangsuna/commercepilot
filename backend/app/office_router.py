"""办公能力包路由（deep2-office）。

协调者注册（main.py）：
    from .office_router import router as _office_router
    app.include_router(_office_router)
导入时幂等注册办公工具/技能进现有注册表（office_registry.register_all）。
所有异常映射为中文友好文案，技术细节只进日志。
"""
from __future__ import annotations

import logging
from urllib.parse import quote

from fastapi import APIRouter, File, Request, UploadFile
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel

from .services import office_core, office_docs, office_meeting, office_qa
from .services import office_registry, office_tables, office_tasks

logger = logging.getLogger("commercepilot.office")
router = APIRouter(tags=["office-pack"])

try:
    office_registry.register_all()
except Exception:  # 注册失败不拖垮路由，registry 接口会如实反映
    logger.exception("office registry registration failed")


def _err(message: str, status: int = 400, code: str = "office_error"):
    return JSONResponse(status_code=status,
                        content={"error": {"code": code, "message": message}})


def _guard(fn):
    try:
        return fn()
    except ValueError as e:
        return _err(str(e), 400)
    except Exception:
        logger.exception("office endpoint failed")
        return _err("操作暂时失败，请稍后重试；若持续失败，请检查站内数据是否完整。", 500)


class ReportRequest(BaseModel):
    kind: str = "weekly"
    keyword: str = "宠物用品"
    market: str = "both"
    budget_cny: float = 10000
    days: int = 7


class DeckRequest(BaseModel):
    report_id: str
    title: str = ""
    outline: list = []


class SheetTextRequest(BaseModel):
    filename: str = "粘贴表格.csv"
    csv_text: str = ""


class BackfillRequest(BaseModel):
    target: str = ""
    confirmed: bool = False


class MinutesRequest(BaseModel):
    text: str = ""
    title: str = ""


class ConfirmActionsRequest(BaseModel):
    indexes: list | None = None


class QaRequest(BaseModel):
    question: str = ""


class TaskRequest(BaseModel):
    task_kind: str = "organize"
    question: str = ""
    topic: str = ""
    claimed: dict = {}


class DecideRequest(BaseModel):
    approved: bool = False


@router.get("/api/office/overview")
def office_overview():
    def run():
        snap = office_core.data_snapshot(7)
        return {"capabilities": [
                    {"key": "reports", "label": "文档/报告生成", "detail": "经营周报/选品分析/复盘报告，Markdown/Word/PDF 下载"},
                    {"key": "sheets", "label": "表格分析", "detail": "CSV/XLSX 清洗/透视/异常/图表建议，确认后回填"},
                    {"key": "ppt", "label": "PPT 生成", "detail": "大纲确认后生成 .pptx"},
                    {"key": "minutes", "label": "会议纪要", "detail": "决议/待办/负责人提取，待办转行动队列"},
                    {"key": "qa", "label": "办公问答助手", "detail": "知识库+站内数据引用式问答"},
                    {"key": "tasks", "label": "任务执行", "detail": "循环引擎执行整理/文案/核对，产出进待批准集合"}],
                "snapshot_domains": {k: {"ok": v.get("ok"), "source": v.get("source")}
                                     for k, v in snap["domains"].items()},
                "pending_outputs": len(office_tasks.list_outputs("pending")),
                "pending_actions": len(office_meeting.list_actions("pending"))}
    return _guard(run)


@router.get("/api/office/registry")
def office_registry_view():
    return _guard(lambda: office_registry.registry_view())


@router.post("/api/office/reports")
def create_report(req: ReportRequest):
    return _guard(lambda: office_core.generate_report(
        req.kind, keyword=req.keyword, market=req.market,
        budget_cny=req.budget_cny, days=req.days))


@router.get("/api/office/reports")
def list_reports():
    return _guard(lambda: {"items": office_core.list_reports()})


@router.get("/api/office/reports/{report_id}")
def get_report(report_id: str):
    def run():
        rep = office_core.get_report(report_id)
        if rep is None:
            return _err("报告不存在，请重新生成。", 404)
        return rep
    return _guard(run)


@router.get("/api/office/reports/{report_id}/download")
def download_report(report_id: str, format: str = "md"):
    def run():
        rep = office_core.get_report(report_id)
        if rep is None:
            return _err("报告不存在，请重新生成。", 404)
        fmt = (format or "md").lower()
        base = quote(rep["title"][:40])
        if fmt == "md":
            return Response(rep["markdown"].encode("utf-8"),
                            media_type="text/markdown; charset=utf-8",
                            headers={"Content-Disposition": f"attachment; filename*=UTF-8''{base}.md"})
        if fmt == "docx":
            return Response(office_docs.render_docx(rep),
                            media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                            headers={"Content-Disposition": f"attachment; filename*=UTF-8''{base}.docx"})
        if fmt == "pdf":
            return Response(office_docs.render_pdf(rep), media_type="application/pdf",
                            headers={"Content-Disposition": f"attachment; filename*=UTF-8''{base}.pdf"})
        return _err("下载格式不受支持，请选择 Markdown、Word 或 PDF。", 400)
    return _guard(run)


@router.post("/api/office/reports/{report_id}/outline")
def report_outline(report_id: str):
    def run():
        rep = office_core.get_report(report_id)
        if rep is None:
            return _err("报告不存在，请重新生成。", 404)
        return {"report_id": report_id, "title": rep["title"],
                "outline": office_core.build_outline(rep)}
    return _guard(run)


@router.post("/api/office/decks")
def create_deck(req: DeckRequest):
    def run():
        rep = office_core.get_report(req.report_id)
        if rep is None:
            return _err("报告不存在，请先生成报告再做 PPT。", 404)
        outline = req.outline or office_core.build_outline(rep)
        if not outline:
            return _err("大纲为空，请至少保留一页后再生成。", 400)
        return office_core.save_deck(req.report_id, req.title or rep["title"], outline)
    return _guard(run)


@router.get("/api/office/decks/{deck_id}/download")
def download_deck(deck_id: str):
    def run():
        deck = office_core.get_deck(deck_id)
        if deck is None:
            return _err("演示稿不存在，请重新生成。", 404)
        data = office_docs.render_pptx(deck["title"], deck["outline"])
        return Response(data,
                        media_type="application/vnd.openxmlformats-officedocument.presentationml.presentation",
                        headers={"Content-Disposition":
                                 f"attachment; filename*=UTF-8''{quote(deck['title'][:40])}.pptx"})
    return _guard(run)


@router.post("/api/office/sheets")
async def upload_sheet(file: UploadFile = File(...)):
    def run(data: bytes):
        parsed = office_tables.parse_sheet(data, file.filename or "")
        analysis = office_tables.analyze_sheet(parsed["headers"], parsed["rows"])
        return office_tables.save_sheet(file.filename or "未命名表格", parsed, analysis)
    try:
        data = await file.read()
    except Exception:
        logger.exception("sheet upload read failed")
        return _err("文件读取失败，请重新上传。", 400)
    return _guard(lambda: run(data))


@router.post("/api/office/sheets/text")
def sheet_from_text(req: SheetTextRequest):
    def run():
        if not req.csv_text.strip():
            return _err("表格文本为空，请粘贴 CSV 内容后重试。", 400)
        parsed = office_tables.parse_sheet(req.csv_text.encode("utf-8"), req.filename)
        analysis = office_tables.analyze_sheet(parsed["headers"], parsed["rows"])
        return office_tables.save_sheet(req.filename, parsed, analysis)
    return _guard(run)


@router.get("/api/office/sheets/{sheet_id}")
def get_sheet(sheet_id: str):
    def run():
        sheet = office_tables.get_sheet(sheet_id)
        if sheet is None:
            return _err("表格不存在，请重新上传分析。", 404)
        sheet["preview_rows"] = sheet["rows"][:10]
        return sheet
    return _guard(run)


@router.post("/api/office/sheets/{sheet_id}/backfill")
def backfill_sheet(sheet_id: str, req: BackfillRequest):
    def run():
        if not req.confirmed:
            return _err("回填会写入站内数据，请先核对分析结果并勾选确认后再执行。", 400)
        return office_tables.backfill_sheet(sheet_id, req.target)
    return _guard(run)


@router.post("/api/office/minutes")
def create_minutes(req: MinutesRequest):
    return _guard(lambda: office_meeting.extract_minutes(req.text, req.title))


@router.post("/api/office/minutes/upload")
async def upload_minutes(file: UploadFile = File(...), title: str = ""):
    try:
        data = await file.read()
        text = data.decode("utf-8-sig", errors="ignore")
    except Exception:
        logger.exception("minutes upload read failed")
        return _err("文件读取失败，请上传 UTF-8 文本文件。", 400)
    return _guard(lambda: office_meeting.extract_minutes(text, title or (file.filename or "")))


@router.post("/api/office/minutes/{minutes_id}/confirm-actions")
def confirm_actions(minutes_id: str, req: ConfirmActionsRequest):
    return _guard(lambda: office_meeting.confirm_actions(minutes_id, req.indexes))


@router.get("/api/office/actions")
def list_actions(status: str = ""):
    return _guard(lambda: {"items": office_meeting.list_actions(status)})


@router.post("/api/office/actions/{action_id}/done")
def complete_action(action_id: str):
    return _guard(lambda: office_meeting.complete_action(action_id))


@router.post("/api/office/qa")
def office_qa_endpoint(req: QaRequest):
    return _guard(lambda: office_qa.office_qa(req.question))


@router.post("/api/office/tasks")
def run_task(req: TaskRequest):
    return _guard(lambda: office_tasks.run_office_task(
        req.task_kind, req.question,
        {"topic": req.topic, "claimed": req.claimed}))


@router.get("/api/office/outputs")
def list_outputs(status: str = ""):
    return _guard(lambda: {"items": office_tasks.list_outputs(status)})


@router.post("/api/office/outputs/{output_id}/decide")
def decide_output(output_id: str, req: DecideRequest, request: Request):
    actor = getattr(request.state, "username", "") or "商家"
    return _guard(lambda: office_tasks.decide_output(output_id, req.approved, str(actor)))


@router.get("/api/office/outputs/{output_id}/publish-payload")
def publish_payload(output_id: str):
    return _guard(lambda: office_tasks.publish_payload(output_id))


@router.get("/api/office/connectors")
def connectors():
    return _guard(lambda: office_tasks.connectors_status())


@router.get("/api/office/connectors/workbuddy/mcp-template")
def mcp_template():
    return _guard(lambda: office_tasks.workbuddy_mcp_template())


@router.post("/api/office/connectors/{connector_id}/probe")
def probe(connector_id: str):
    return _guard(lambda: office_tasks.probe_connector(connector_id))
