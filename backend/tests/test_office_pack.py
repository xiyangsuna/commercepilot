"""deep2-office：办公能力包六项能力 + 注册表 + 连接器测试。

用临时 DB 种子数据验证：报告数字与站内服务一致、生成文件可打开
（docx/pptx 可被对应库重新读入、PDF 头合法）、表格分析零写入且
回填走既有导入路径、纪要待办进队列、问答引用来源、任务走循环
引擎产出进待批准集合、工具/技能注册进现有注册表。
"""
import io

import pytest


def _seed_sales():
    from app.services.sales import import_sales_csv
    csv_text = ("日期,商品名称,品类,销量,金额,退款金额\n"
                "2026-12-10,宠物饮水机,宠物用品,10,1000,50\n"
                "2026-12-11,宠物饮水机,宠物用品,5,500,0\n"
                "2026-12-11,猫抓板,宠物用品,20,400,20\n")
    rep = import_sales_csv(csv_text, source="office_test")
    assert rep["imported"] == 3, rep
    return rep


@pytest.fixture()
def office_client(client):
    from app.main import app
    from app.office_router import router as office_router
    if not any(getattr(r, "path", "").startswith("/api/office") for r in app.routes):
        app.include_router(office_router)
    return client


def test_weekly_report_numbers_match_site(office_client):
    _seed_sales()
    from datetime import datetime, timedelta, timezone
    from app.services.sales import sales_summary
    now = datetime.now(timezone.utc)
    expected = sales_summary((now - timedelta(days=3650)).date().isoformat(),
                             now.date().isoformat())
    r = office_client.post("/api/office/reports", json={"kind": "weekly", "days": 3650})
    assert r.status_code == 200, r.text
    rep = r.json()
    assert rep["metrics"]["sales_total_amount"] == expected["total_amount"] == 1900.0
    assert rep["metrics"]["sales_record_count"] == 3
    assert "销售记录" in rep["markdown"]
    assert rep["mode"] in ("rule_template", "template_with_llm_available")


def test_report_downloads_openable(office_client):
    _seed_sales()
    rep = office_client.post("/api/office/reports", json={"kind": "weekly", "days": 3650}).json()
    md = office_client.get(f"/api/office/reports/{rep['id']}/download?format=md")
    assert md.status_code == 200 and "经营周报" in md.text
    docx_resp = office_client.get(f"/api/office/reports/{rep['id']}/download?format=docx")
    assert docx_resp.status_code == 200 and docx_resp.content[:2] == b"PK"
    from docx import Document
    doc = Document(io.BytesIO(docx_resp.content))
    assert any("经营周报" in p.text for p in doc.paragraphs)
    pdf_resp = office_client.get(f"/api/office/reports/{rep['id']}/download?format=pdf")
    assert pdf_resp.status_code == 200 and pdf_resp.content[:4] == b"%PDF"


def test_selection_and_review_reports(office_client):
    _seed_sales()
    sel = office_client.post("/api/office/reports",
                             json={"kind": "selection", "keyword": "宠物用品"}).json()
    assert sel["kind"] == "selection" and sel["sections"]
    rev = office_client.post("/api/office/reports", json={"kind": "review"}).json()
    assert rev["kind"] == "review" and "复盘" in rev["markdown"]


def test_ppt_outline_then_deck(office_client):
    _seed_sales()
    rep = office_client.post("/api/office/reports", json={"kind": "weekly", "days": 3650}).json()
    out = office_client.post(f"/api/office/reports/{rep['id']}/outline").json()
    assert out["outline"] and out["outline"][0]["title"] == rep["title"]
    deck = office_client.post("/api/office/decks",
                              json={"report_id": rep["id"], "outline": out["outline"]}).json()
    resp = office_client.get(f"/api/office/decks/{deck['id']}/download")
    assert resp.status_code == 200 and resp.content[:2] == b"PK"
    from pptx import Presentation
    prs = Presentation(io.BytesIO(resp.content))
    assert len(prs.slides) == len(out["outline"])


def test_sheet_analysis_no_write_then_backfill(office_client):
    csv_text = ("日期,商品名称,品类,销量,金额,退款金额\n"
                "2026-12-12,宠物饮水机,宠物用品,3,300,0\n"
                "2026-12-12,宠物饮水机,宠物用品,3,300,0\n"
                "2026-12-13,猫抓板,宠物用品,2,-50,0\n")
    r = office_client.post("/api/office/sheets/text",
                           json={"filename": "销售.csv", "csv_text": csv_text})
    assert r.status_code == 200, r.text
    sheet = r.json()
    assert sheet["sheet_kind"] == "sales"
    assert sheet["analysis"]["duplicate_rows"] == 1
    assert sheet["analysis"]["anomaly_count"] >= 1  # 负数金额
    assert sheet["analysis"]["pivots"]
    assert sheet["analysis"]["chart_suggestions"]
    from app.services.sales import sales_summary
    assert sales_summary()["record_count"] == 0  # 分析零写入
    denied = office_client.post(f"/api/office/sheets/{sheet['id']}/backfill",
                                json={"target": "sales", "confirmed": False})
    assert denied.status_code == 400
    ok = office_client.post(f"/api/office/sheets/{sheet['id']}/backfill",
                            json={"target": "sales", "confirmed": True})
    assert ok.status_code == 200, ok.text
    result = ok.json()["result"]
    assert result["imported"] == 2 and result["deduped"] == 1, result
    assert sales_summary()["record_count"] == 2


def test_sheet_xlsx_upload(office_client):
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.append(["SKU", "商品", "库存"])
    ws.append(["A1", "饮水机", 5])
    ws.append(["A2", "猫抓板", 0])
    buf = io.BytesIO()
    wb.save(buf)
    r = office_client.post("/api/office/sheets",
                           files={"file": ("库存.xlsx", buf.getvalue(),
                                           "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})
    assert r.status_code == 200, r.text
    assert r.json()["sheet_kind"] == "inventory"
    assert r.json()["analysis"]["total_rows"] == 2


def test_minutes_extract_and_actions_queue(office_client):
    text = ("会议决定：下周一上新宠物饮水机。\n"
            "张三负责整理商品素材，周四前完成。\n"
            "李四跟进供应商报价，12月20日前提交。\n"
            "风险：物流时效待确认。")
    r = office_client.post("/api/office/minutes", json={"text": text, "title": "周会"})
    assert r.status_code == 200, r.text
    minutes = r.json()
    assert minutes["decisions"] and len(minutes["actions"]) == 2
    assert minutes["actions"][0]["owner"] == "张三"
    assert "周四" in minutes["actions"][0]["due"]
    assert minutes["mode"] == "rule"
    conf = office_client.post(f"/api/office/minutes/{minutes['id']}/confirm-actions", json={})
    assert conf.status_code == 200 and conf.json()["count"] == 2
    actions = office_client.get("/api/office/actions?status=pending").json()["items"]
    assert len(actions) == 2
    done = office_client.post(f"/api/office/actions/{actions[0]['id']}/done")
    assert done.json()["status"] == "done"


def test_office_qa_citations_and_honest_empty(office_client):
    r = office_client.post("/api/office/qa", json={"question": "退款售后怎么回复"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["citations"], body
    assert body["grounded"] is True
    empty = office_client.post("/api/office/qa", json={"question": "火星基地怎么建"}).json()
    assert empty["grounded"] is False and "未找到" in empty["answer"]


def test_office_task_loop_and_approval(office_client):
    _seed_sales()
    r = office_client.post("/api/office/tasks",
                           json={"task_kind": "data_check", "question": "核对销售金额",
                                 "claimed": {"sales_amount": 1900}})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["run"]["run_id"] and body["output"]["status"] == "pending"
    assert "核对" in body["output"]["content"]
    pending = office_client.get("/api/office/outputs?status=pending").json()["items"]
    assert any(o["id"] == body["output"]["id"] for o in pending)
    early = office_client.get(f"/api/office/outputs/{body['output']['id']}/publish-payload")
    assert early.status_code == 400
    decided = office_client.post(f"/api/office/outputs/{body['output']['id']}/decide",
                                 json={"approved": True})
    assert decided.json()["status"] == "approved"
    payload = office_client.get(f"/api/office/outputs/{body['output']['id']}/publish-payload")
    assert payload.status_code == 200 and payload.json()["format"] == "markdown"


def test_registry_tools_and_skills(office_client):
    view = office_client.get("/api/office/registry").json()
    assert set(view["office_tools_in_registry"]) == {
        "office_generate_report", "office_qa", "office_extract_minutes",
        "office_analyze_sheet", "office_data_snapshot"}
    skill_names = {s["name"] for s in view["office_skills"]}
    assert {"office-weekly-report", "office-sheet-analysis",
            "office-meeting-minutes", "office-qa"} <= skill_names
    from app.agents.tools_registry import build_openai_tool_schemas
    schema_names = {s["function"]["name"] for s in build_openai_tool_schemas()}
    assert "office_generate_report" in schema_names


def test_connectors_needs_config(office_client):
    body = office_client.get("/api/office/connectors").json()
    ids = {c["id"]: c for c in body["connectors"]}
    assert ids["qwen_bailian"]["status"] == "needs_config"
    assert ids["doubao_ark"]["status"] == "needs_config"
    assert ids["workbuddy_open"]["channel"] == "official_open_api_mcp"
    probe = office_client.post("/api/office/connectors/qwen_bailian/probe").json()
    assert probe["ok"] is False and probe["status"] == "needs_config"
    tmpl = office_client.get("/api/office/connectors/workbuddy/mcp-template").json()
    assert "mcpServers" in tmpl


def test_friendly_errors(office_client):
    bad = office_client.post("/api/office/reports", json={"kind": "nope"})
    assert bad.status_code == 400
    assert "Traceback" not in bad.text
    empty_qa = office_client.post("/api/office/qa", json={"question": ""})
    assert empty_qa.status_code == 400
