"""深度分析增强测试（deep-analysis 变更）：证据链/敏感度图表/模板/导出/路由。"""
import re
import zlib

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.agents.analysis_deep_router import router as deep_router
from app.agents.analysis_graph import (
    apply_template, build_evidence_chain, build_report_html, build_report_markdown,
    build_report_pdf, build_sensitivity_chart, get_template, list_templates,
)
from tests.fakes import FakeProvider, install_fake

CLAIMS = [
    {"kind": "price_band", "agent": "Brand", "text": "价格带中位 200", "evidence_ids": ["ev-1", "ev-2"]},
    {"kind": "trend", "agent": "Trend", "text": "无证据推测", "evidence_ids": [], "speculated": True},
]
EVIDENCE = [
    {"id": "ev-1", "kind": "product", "title": "商品A", "source": "shopme", "platform": "taobao",
     "url": "https://example.com/a", "fetched_at": "2026-12-13T00:00:00Z", "is_demo": False},
    {"id": "ev-2", "kind": "product", "title": "商品B", "source": "shopme", "platform": "taobao",
     "url": "", "fetched_at": None, "is_demo": True},
    {"id": "ev-3", "kind": "hotspot", "title": "未引用热点", "source": "热点池", "platform": "domestic",
     "url": "", "fetched_at": None, "is_demo": True},
]


def _result():
    return {
        "id": "ana-test", "question": "车载香氛价格战打得有多凶", "market": "domestic", "rounds": 1,
        "created_at": "2026-12-13T00:00:00Z", "data_status": "real", "keyword": "车载香氛",
        "conclusion": "结论：判定 watch，置信度 0.8（高）",
        "confidence": {"score": 0.8, "level": "高", "real_ratio": 0.66,
                       "components": {"real_ratio": {"value": 0.66, "weight": 0.25, "detail": "真实 2/3"}}},
        "claims": CLAIMS, "evidence": EVIDENCE,
        "candidate": {"price_cny": 100, "cost_cny": 60},
        "risk": {"return_risk": {"estimated_rate": 0.08}},
        "critic": {"challenges": [{"severity": "high", "issue_type": "evidence_insufficient",
                                   "target_claim": "价格带", "detail": "样本不足", "resolved": False,
                                   "suggested_evidence": "补真实样本"}]},
        "next_actions": ["补样本后复评"], "limitations": ["样本偏少"],
    }


# ---- 证据链 ----

def test_evidence_chain_structure_and_contribution():
    chain = build_evidence_chain(CLAIMS, EVIDENCE, "结论X", {"score": 0.8, "level": "高"})
    assert chain["conclusion"]["text"] == "结论X"
    c1, c2 = chain["claims"]
    assert c1["support_level"] == "partial"  # 一真一演示
    assert [e["confidence_contribution"] for e in c1["evidence"]] == [0.8, 0.2]
    assert c1["evidence"][0]["tool"] == "domestic_price.search"
    assert c1["evidence"][0]["source"] == "shopme"
    assert c2["speculated"] is True and c2["support_level"] == "speculated"
    assert {"from": "claim-1", "to": "ev-1", "relation": "cites"} in chain["edges"]
    s = chain["summary"]
    assert s["coverage"] == 0.5 and s["orphan_evidence_ids"] == ["ev-3"]
    assert s["source_counts"] == {"shopme": 2, "热点池": 1}


def test_evidence_chain_supported_when_all_real():
    claims = [{"kind": "price_band", "agent": "Brand", "text": "x", "evidence_ids": ["ev-1"]}]
    chain = build_evidence_chain(claims, EVIDENCE, "", None)
    assert chain["claims"][0]["support_level"] == "supported"
    assert chain["claims"][0]["evidence"][0]["confidence_contribution"] == 1.0


# ---- 敏感度图表 ----

def test_sensitivity_chart_flip_points():
    # 售价100/成本60：利润垫薄，退货率与成本扫描应出现翻转
    chart = build_sensitivity_chart({"price_cny": 100, "cost_cny": 60},
                                    {"return_risk": {"estimated_rate": 0.08}}, {"score": 0.8})
    assert chart is not None
    assert set(chart["variables"]) == {"price", "cost", "return_rate"}
    assert len(chart["variables"]["price"]["points"]) == 15
    assert len(chart["variables"]["return_rate"]["points"]) == 21
    ret = chart["variables"]["return_rate"]
    assert ret["points"][0]["unit_profit"] > ret["points"][-1]["unit_profit"]
    assert ret["flip_points"], "退货率扫描应出现判定翻转"
    assert ret["flip_zone"] is not None and ret["flip_zone"]["x_max"] == 0.4
    assert "翻转" in ret["flip_summary"]
    price = chart["variables"]["price"]
    profits = [p["unit_profit"] for p in price["points"]]
    assert profits == sorted(profits)
    assert chart["breakeven_price"] is not None
    assert "利润口径代理" in chart["verdict_basis"]


def test_sensitivity_chart_none_without_candidate():
    assert build_sensitivity_chart(None) is None
    assert build_sensitivity_chart({"price_cny": None, "cost_cny": 10}) is None


# ---- 模板库 ----

def test_templates_apply_and_missing():
    templates = list_templates()
    assert [t["id"] for t in templates] == ["category_entry", "competitor_compare", "price_war"]
    applied = apply_template("price_war", "车载香氛")
    assert "车载香氛" in applied["question"] and "价格战" in applied["question"]
    assert applied["plan_skeleton"] and applied["plan_skeleton"][0]["id"] == "tpl-1"
    assert applied["evidence_checklist"]
    assert apply_template("nope", "x") is None
    assert get_template("category_entry")["analysis_type"] == "entry_timing"


# ---- 报告导出 ----

def test_report_markdown_sections():
    md = build_report_markdown(_result())
    for section in ("## 结论", "## 证据链", "## 敏感度分析", "## Critic 质疑", "## 下一步行动", "## 数据口径与局限"):
        assert section in md
    assert "置信贡献 80.0%" in md
    assert "翻转" in md
    assert "补样本后复评" in md


def test_report_html_printable():
    html = build_report_html(_result())
    assert html.startswith("<!DOCTYPE html>")
    assert "@media print" in html and "@page" in html
    assert "证据链" in html and "Critic 质疑" in html


def test_report_pdf_real_and_extractable():
    pdf = build_report_pdf(_result())
    assert pdf.startswith(b"%PDF-1.4")
    assert b"STSong-Light" in pdf and b"UniGB-UCS2-H" in pdf
    assert pdf.rstrip().endswith(b"%%EOF")
    assert pdf.count(b"/Type /Page") >= 1
    # 文本可提取：解压内容流后应含 UTF-16BE 编码的中文标题
    streams = re.findall(rb"stream\n(.*?)endstream", pdf, re.S)
    decoded = b"".join(zlib.decompress(s) for s in streams)
    assert "深度分析报告".encode("utf-16-be").hex().upper().encode() in decoded
    assert "纯文本排版".encode("utf-16-be").hex().upper().encode() in decoded


# ---- 路由 ----

@pytest.fixture()
def deep_client(client):
    """复用 conftest 的 client 环境（同 tmp DB），另挂 deep router 的独立 app。"""
    app = FastAPI()
    app.include_router(deep_router)
    with TestClient(app) as c:
        yield c


def test_router_templates(deep_client):
    r = deep_client.get("/api/analysis/deep/templates")
    assert r.status_code == 200 and r.json()["total"] == 3
    r = deep_client.post("/api/analysis/deep/templates/competitor_compare/apply",
                         json={"keyword": "宠物喂食器"})
    assert r.status_code == 200 and "宠物喂食器" in r.json()["question"]
    assert deep_client.get("/api/analysis/deep/templates/nope").status_code == 404
    assert deep_client.post("/api/analysis/deep/templates/nope/apply", json={}).status_code == 404


def test_router_export_and_recompute(deep_client, client, monkeypatch):
    install_fake(monkeypatch, FakeProvider(mode="rich"))
    d = client.post("/api/analysis/start", json={"question": "宠物智能喂食器现在入场晚不晚", "market": "domestic"}).json()
    aid = d["id"]
    # 新运行结果直接含证据链与敏感度图表
    assert d["evidence_chain"]["summary"]["claim_count"] >= 1
    assert d["sensitivity_chart"] is not None
    chain = deep_client.get(f"/api/analysis/deep/{aid}/evidence-chain").json()
    assert chain["evidence_chain"]["edges"]
    chart = deep_client.get(f"/api/analysis/deep/{aid}/sensitivity-chart").json()
    assert chart["available"] is True
    md = deep_client.get(f"/api/analysis/deep/{aid}/export", params={"format": "md"})
    assert md.status_code == 200 and "text/markdown" in md.headers["content-type"]
    assert "## 证据链" in md.text
    html = deep_client.get(f"/api/analysis/deep/{aid}/export", params={"format": "html"})
    assert "text/html" in html.headers["content-type"]
    pdf = deep_client.get(f"/api/analysis/deep/{aid}/export", params={"format": "pdf"})
    assert pdf.headers["content-type"] == "application/pdf"
    assert pdf.content.startswith(b"%PDF-")
    assert deep_client.get("/api/analysis/deep/nope/export").status_code == 404
    assert deep_client.get(f"/api/analysis/deep/{aid}/export", params={"format": "docx"}).status_code == 422


def test_router_deep_start_with_template(deep_client, monkeypatch):
    install_fake(monkeypatch, FakeProvider(mode="rich"))
    r = deep_client.post("/api/analysis/deep/start",
                         json={"question": "车载香氛现在价格战打得有多凶", "market": "domestic",
                               "template_id": "price_war"})
    assert r.status_code == 200
    d = r.json()
    assert d["template_id"] == "price_war"
    assert d["plan"]["template_id"] == "price_war"
    assert d["plan"]["sub_questions"][0]["id"].startswith("tpl-")
    assert d["plan"]["evidence_checklist"]
    assert d["evidence_chain"]["summary"]["coverage"] > 0
    assert deep_client.post("/api/analysis/deep/start",
                            json={"question": "车载香氛价格战如何", "template_id": "nope"}).status_code == 404
