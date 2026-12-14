"""深度优化 deep-listing：平台标题规则引擎 / 违规词库扩充 / 三版本 /
主图建议 / 质量评分 / 新端点 / 旧接口兼容。

LLM 路径用 mock 传输（与 test_enterprise_llm_listing 同款手法），
规则/评分/主图为确定性计算直接断言数值口径。
"""
import json

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

LLM_ENV_KEYS = ["OPENAI_API_KEY", "DEEPSEEK_API_KEY", "LLM_API_KEY",
                "LLM_BASE_URL", "LLM_MODEL", "OPENAI_MODEL", "DEEPSEEK_MODEL",
                "MUSE_BRIDGE"]


@pytest.fixture()
def no_llm_env(monkeypatch):
    for k in LLM_ENV_KEYS:
        monkeypatch.delenv(k, raising=False)


def _params():
    from app.agents.listing import ProductParams
    return ProductParams(
        product_name="车载座椅缝隙收纳盒", category="车载收纳",
        material="ABS+植绒内衬", specs={"尺寸": "32×12×8cm", "容量": "双格大容量"},
        scenarios=["主驾座椅缝隙", "副驾收纳手机钥匙"],
        core_selling_points=["防滑底座不晃动", "大容量可放两部手机", "缝隙填充防掉落"],
        forbidden_words=["清仓甩卖"], target_platform="taobao", price_cny=49.9)


def _context():
    from app.agents.listing import SelectionContext
    return SelectionContext(
        competitor_keywords=[{"word": "缝隙收纳", "count": 18},
                             {"word": "防掉落", "count": 12}],
        price_band={"min": 29.9, "median": 49.9, "max": 89.9, "count": 24},
        evidence=[{"id": "ev-gap-1", "kind": "note", "title": "座椅缝隙掉物痛点",
                   "is_demo": False}],
        brand_names=["竞品牌"])


def _mock_client(content):
    from app.agents.llm_client import LLMClient
    from app.config import LLMConfig
    cfg = LLMConfig(provider="custom", base_url="https://mock.local/v1",
                    api_key="sk-mock", model="mock-model")

    def transport(messages, tools, max_tokens):
        return {"choices": [{"message": {"content": content},
                             "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 200}}

    return LLMClient(cfg, transport=transport, sleep_fn=lambda s: None)


def _draft(title, points=None):
    return {
        "title_cn": title,
        "title_en": "Car Seat Gap Organizer Storage Box",
        "selling_points": points or [
            {"text": "防滑底座，刹车转弯不晃动", "evidence_ids": ["product-params"]},
            {"text": "双格大容量，可放两部手机", "evidence_ids": ["product-params"]},
            {"text": "填充座椅缝隙，防小物掉落", "evidence_ids": ["ev-gap-1"]},
            {"text": "植绒内衬，取放不刮花手机", "evidence_ids": ["product-params"]}],
        "detail_sections": [
            {"section": "首屏卖点", "content": "缝隙填充，手机钥匙随手放，刹车不滑落，告别弯腰捡物。"},
            {"section": "功能参数", "content": "ABS 外壳加植绒内衬，尺寸 32×12×8cm，双格分区收纳。"},
            {"section": "使用场景", "content": "主驾副驾座椅缝隙通用，通勤、自驾、接送娃都适用。"},
            {"section": "售后保障", "content": "按店铺退换政策处理，破损补发。"},
            {"section": "常见问题", "content": "如何安装：直接塞入座椅缝隙即可，无需工具。"}],
        "pricing_script": ["到手价 49.9 元，处于同类价格带中位"],
        "search_keywords": ["座椅缝隙收纳盒", "车载收纳盒", "缝隙填充条", "汽车收纳",
                            "主驾收纳", "防掉落收纳", "车内储物盒", "座椅储物盒"],
    }


# ---------- 平台标题规则引擎 ----------

def test_title_weight_taobao_30_hanzi():
    from app.agents.listing import check_title_rules
    ok = check_title_rules("车载座椅缝隙收纳盒防滑大容量填充防掉落", "taobao")
    assert ok["metrics"]["weight"] == 38  # 19 汉字 ×2
    assert not [h for h in ok["hits"] if h["rule"] == "title_too_long"]
    long_title = "车载座椅缝隙收纳盒" * 4  # 36 汉字 → 权重 72
    bad = check_title_rules(long_title, "taobao")
    hits = [h for h in bad["hits"] if h["rule"] == "title_too_long"]
    assert hits and hits[0]["severity"] == "error"
    assert hits[0]["position"][0] == 30  # 第 31 个汉字起超限
    assert "30 汉字" in hits[0]["suggestion"]
    # 同一标题在拼多多（汉字计 1，36≤60）不超限
    pdd = check_title_rules(long_title, "pinduoduo")
    assert not [h for h in pdd["hits"] if h["rule"] == "title_too_long"]


def test_title_rules_symbols_platform_words_contact():
    from app.agents.listing import check_title_rules
    out = check_title_rules("★收纳盒【热卖】拼多多同款 电话13800138000", "taobao")
    rules = {(h["rule"], h["word"]) for h in out["hits"]}
    assert ("forbidden_symbol", "★") in rules
    assert ("forbidden_symbol", "【") in rules
    assert ("other_platform_word", "拼多多") in rules
    contact = [h for h in out["hits"] if h["rule"] == "contact_info"]
    assert contact and contact[0]["word"] == "13800138000"
    assert contact[0]["position"][0] == len("★收纳盒【热卖】拼多多同款 电话")
    assert all(h["suggestion"] for h in out["hits"])


def test_title_keyword_stuffing_and_density():
    from app.agents.listing import check_title_rules
    out = check_title_rules("收纳盒收纳收纳车载收纳缝隙收纳", "taobao",
                            keywords=["收纳"])
    stuffing = [h for h in out["hits"] if h["rule"] == "keyword_stuffing"]
    assert stuffing and stuffing[0]["word"] == "收纳" and stuffing[0]["occurrences"] >= 4
    density = [h for h in out["hits"] if h["rule"] == "keyword_density"]
    assert density and out["metrics"]["keyword_density"]["收纳"] > 0.25
    clean = check_title_rules("车载座椅缝隙收纳盒 防滑大容量", "taobao",
                              keywords=["收纳盒"])
    assert not [h for h in clean["hits"] if h["severity"] == "error"]


def test_title_too_short_and_empty():
    from app.agents.listing import check_title_rules
    short = check_title_rules("收纳盒", "taobao")
    assert [h for h in short["hits"] if h["rule"] == "title_too_short"]
    empty = check_title_rules("", "douyin")
    assert empty["hits"][0]["rule"] == "title_empty"
    assert empty["hits"][0]["severity"] == "error"


# ---------- 违规词库扩充与旧接口兼容 ----------

def test_check_listing_text_legacy_compat():
    from app.agents.listing import check_listing_text
    legacy = check_listing_text("加微信私下交易，全网第一")
    types = {h["type"] for h in legacy}
    assert types == {"absolute_claim"}  # 旧口径不扫平台违禁词
    extended = check_listing_text("加微信私下交易，全网第一", platform="taobao")
    ext_types = {h["type"] for h in extended}
    assert {"absolute_claim", "platform_forbidden"} <= ext_types
    wx = [h for h in extended if h["word"] == "加微信"][0]
    assert wx["position"] == [0, 3] and wx["severity"] == "error"


def test_extreme_words_and_bare_zui():
    from app.agents.listing import check_listing_text
    hits = check_listing_text("最高级材质，独家设计，最适合自驾", platform="taobao")
    by_word = {h["word"]: h for h in hits}
    assert by_word["最高级"]["type"] == "extreme_word"
    assert "高级" in by_word["最高级"]["suggestion"]
    assert by_word["独家"]["type"] == "extreme_word"
    assert by_word["最"]["severity"] == "warning"  # 裸「最」
    # 最近/最后不命中裸「最」
    assert check_listing_text("最近上新，最后有惊喜", platform="taobao") == []
    # 复合词覆盖处不重复命中裸「最」
    hits2 = check_listing_text("最好用", platform="taobao")
    assert [h["word"] for h in hits2] == ["最好用"]


def test_guardrails_remove_platform_forbidden_and_rewrite_extreme():
    from app.agents.listing import apply_listing_guardrails
    listing = {"status": "draft", "target_platform": "taobao",
               "keyword": "车载座椅缝隙收纳盒",
               "title_cn": "最高级收纳盒", "title_en": "",
               "selling_points": [{"text": "加微信私下交易更便宜，刷单好评返现",
                                   "evidence_ids": ["product-params"]}],
               "detail_sections": [], "pricing_script": [], "search_keywords": []}
    out = apply_listing_guardrails(listing, platform="taobao")
    assert out["title_cn"] == "高级收纳盒"
    point = out["selling_points"][0]["text"]
    assert "微信" not in point and "刷单" not in point and "返现" not in point
    assert out["status"] == "needs_review"
    actions = {(h["word"], h["action"]) for h in out["rule_hits"]}
    assert ("最高级", "rewritten") in actions
    assert ("加微信", "removed") in actions
    assert out["quality_score"]["compliance"] < 100
    assert out["main_image_suggestion"]["main_title"]["text"]


def test_guardrails_clean_draft_stays_draft():
    from app.agents.listing import apply_listing_guardrails
    listing = {"status": "draft", "target_platform": "taobao",
               **_draft("车载座椅缝隙收纳盒 防滑大容量填充防掉落")}
    listing["selling_points"] = [
        {**p, "speculated": False} for p in listing["selling_points"]]
    out = apply_listing_guardrails(listing, platform="taobao")
    assert out["guardrail_flags"] == []
    assert out["status"] == "draft"
    assert out["quality_score"]["overall"] >= 80


# ---------- 多版本生成 ----------

def _versions_payload():
    return json.dumps({"versions": [
        {"angle": "functional", **_draft("车载座椅缝隙收纳盒 ABS防滑双格大容量")},
        {"angle": "scenario", **_draft("主驾缝隙收纳盒 通勤自驾手机钥匙随手放")},
        {"angle": "value", **_draft("座椅缝隙收纳盒 双格大容量到手价49.9")},
    ]}, ensure_ascii=False)


def test_generate_three_versions_mock():
    from app.agents.listing import generate_listing_materials
    out = generate_listing_materials(_params(), _context(),
                                     client=_mock_client(_versions_payload()),
                                     versions=["functional", "scenario", "value"])
    assert out["status"] in ("draft", "needs_review")
    versions = out["versions"]
    assert [v["angle"] for v in versions] == ["functional", "scenario", "value"]
    assert [v["angle_label"] for v in versions] == ["功能型", "场景型", "性价比型"]
    assert out["title_cn"] == versions[0]["title_cn"]  # 顶层镜像第一版
    titles = {v["title_cn"] for v in versions}
    assert len(titles) == 3
    for v in versions:
        assert v["quality_score"]["overall"] >= 70
        assert v["main_image_suggestion"]["selling_point_strip"]
        assert "rule_hits" in v and "title_metrics" in v


def test_generate_versions_drops_invalid_angle():
    from app.agents.listing import generate_listing_materials
    payload = json.dumps({"versions": [
        {"angle": "functional", **_draft("车载座椅缝隙收纳盒 ABS防滑双格大容量")},
        {"angle": "scenario", "title_cn": ""},
    ]}, ensure_ascii=False)
    out = generate_listing_materials(_params(), _context(),
                                     client=_mock_client(payload),
                                     versions=["functional", "scenario", "value"])
    assert [v["angle"] for v in out["versions"]] == ["functional"]
    assert set(out["versions_dropped"]) == {"scenario", "value"}


def test_generate_versions_needs_llm(no_llm_env):
    from app.agents.listing import generate_listing_materials
    out = generate_listing_materials(_params(), _context(),
                                     versions=["functional", "scenario", "value"])
    assert out["status"] in ("draft", "needs_review")
    assert out["generation_mode"] == "rule_template"
    assert [v["angle"] for v in out["versions"]] == ["functional", "scenario", "value"]
    assert out["title_cn"] and out["selling_points"]
    # 规则模板为可编辑草稿，完整度应显著高于空物料
    assert out["quality_score"]["completeness"] >= 50
    mi = out["main_image_suggestion"]
    # 规则模板已生成卖点，主图建议来源为 selling_points（不再回退商家参数）
    assert mi["source"] == "selling_points"
    assert mi["main_title"]["text"] == "车载座椅缝隙收纳盒"
    assert len(mi["selling_point_strip"]) == 3


def test_single_generation_unchanged_shape():
    from app.agents.listing import generate_listing_materials
    content = json.dumps(_draft("车载座椅缝隙收纳盒 防滑大容量填充防掉落"),
                         ensure_ascii=False)
    out = generate_listing_materials(_params(), _context(),
                                     client=_mock_client(content))
    assert out["status"] == "draft" and out["guardrail_flags"] == []
    assert "versions" not in out
    assert out["quality_score"]["evidence_coverage"] == 100


# ---------- 主图建议与质量评分 ----------

def test_main_image_suggestion_layers_and_evidence():
    from app.agents.listing import build_main_image_suggestion
    listing = {"product_params": _params().model_dump(),
               "selling_points": [
                   {"text": "防滑底座，刹车转弯不晃动不移位", "evidence_ids": ["product-params"]},
                   {"text": "双格大容量，可放两部手机", "evidence_ids": ["product-params"]},
                   {"text": "填充座椅缝隙，防小物掉落", "evidence_ids": ["ev-gap-1"]},
                   {"text": "植绒内衬，取放不刮花", "evidence_ids": ["product-params"]}]}
    mi = build_main_image_suggestion(listing)
    assert mi["main_title"]["text"] == "车载座椅缝隙收纳盒"
    assert mi["subtitle"]["text"].startswith("防滑底座")
    assert mi["badge"]["text"] == "到手价 ¥49.9"
    assert len(mi["selling_point_strip"]) == 3
    assert all(len(s["text"]) <= 10 for s in mi["selling_point_strip"])
    assert "ev-gap-1" in mi["evidence_ids"]
    assert mi["source"] == "selling_points"


def test_quality_score_dimensions_and_fixes():
    from app.agents.listing import score_listing_quality
    full = {"target_platform": "taobao", **_draft("车载座椅缝隙收纳盒 防滑大容量填充防掉落")}
    full["selling_points"] = [{**p, "speculated": False} for p in full["selling_points"]]
    q = score_listing_quality(full, "taobao")
    assert q["completeness"] >= 90 and q["compliance"] == 100
    assert q["evidence_coverage"] == 100 and q["overall"] >= 90

    weak = {"target_platform": "taobao", "title_cn": "★全网第一收纳盒加微信",
            "title_en": "", "selling_points": [
                {"text": "好用", "evidence_ids": [], "speculated": True},
                {"text": "防滑底座不晃动", "evidence_ids": ["product-params"],
                 "speculated": False}],
            "detail_sections": [], "pricing_script": [], "search_keywords": []}
    qw = score_listing_quality(weak, "taobao")
    assert qw["evidence_coverage"] == 50
    assert qw["compliance"] < 70 and qw["completeness"] < 50
    dims = {i["dimension"] for i in qw["issues"]}
    assert dims == {"completeness", "compliance", "evidence_coverage"}
    assert all(i["fix"] for i in qw["issues"])

    empty = score_listing_quality({"target_platform": "taobao"}, "taobao")
    assert empty["evidence_coverage"] == 0 and empty["overall"] < 40


# ---------- 路由端点 ----------

def _client():
    from app.agents.listing_router import router
    app = FastAPI()
    app.include_router(router)
    return TestClient(app)


def test_router_rules_check():
    c = _client()
    r = c.post("/api/listing/rules/check", json={
        "title_cn": "★车载收纳盒收纳收纳收纳 拼多多同款加微信13800138000",
        "platform": "taobao", "keywords": ["收纳"]})
    assert r.status_code == 200
    body = r.json()
    rules = {h["rule"] for h in body["rule_hits"]}
    assert {"forbidden_symbol", "other_platform_word", "platform_forbidden",
            "contact_info"} <= rules
    assert body["summary"]["error"] >= 3
    assert body["title_metrics"]["platform"] == "taobao"
    hit = [h for h in body["rule_hits"] if h["rule"] == "platform_forbidden"][0]
    assert hit["position"][1] - hit["position"][0] == len(hit["word"])


def test_router_quality_evaluate_and_material_quality(client):
    from app.agents.listing import create_listing_material
    content = json.dumps(_draft("车载座椅缝隙收纳盒 防滑大容量填充防掉落"),
                         ensure_ascii=False)
    created = create_listing_material(_params(), _context(),
                                      client=_mock_client(content))
    mid = created["material_id"]
    c = _client()
    r = c.get(f"/api/listing/materials/{mid}/quality")
    assert r.status_code == 200
    body = r.json()
    assert body["material_id"] == mid
    assert body["quality_score"]["overall"] >= 80
    assert body["main_image_suggestion"]["badge"]["text"] == "到手价 ¥49.9"
    assert c.get("/api/listing/materials/mat-nope/quality").status_code == 404

    r2 = c.post("/api/listing/quality/evaluate", json={
        "listing": {"title_cn": "收纳盒", "target_platform": "taobao"},
        "platform": "taobao"})
    assert r2.status_code == 200
    assert r2.json()["quality_score"]["completeness"] < 50
    assert r2.json()["rule_hits"]


def test_router_versions_endpoint(client, no_llm_env):
    from app.agents.listing import create_listing_material
    content = json.dumps(_draft("车载座椅缝隙收纳盒 防滑大容量填充防掉落"),
                         ensure_ascii=False)
    created = create_listing_material(_params(), _context(),
                                      client=_mock_client(content))
    mid = created["material_id"]
    c = _client()
    # 无 LLM：规则模板补版本，原物料顶层草稿保留
    r = c.post(f"/api/listing/materials/{mid}/versions",
               json={"angles": ["functional", "scenario", "value"]})
    assert r.status_code == 200
    body = r.json()
    assert body["versions_status"] == "rule_template"
    assert body["title_cn"] == created["title_cn"]
    assert [v["angle"] for v in body["versions"]] == ["functional", "scenario", "value"]
    # 非法角度与不存在物料
    assert c.post(f"/api/listing/materials/{mid}/versions",
                  json={"angles": ["bogus"]}).status_code == 400
    assert c.post("/api/listing/materials/mat-nope/versions",
                  json={"angles": ["functional"]}).status_code == 404


def test_router_create_with_versions(client, no_llm_env):
    c = _client()
    r = c.post("/api/listing/materials", json={
        "params": _params().model_dump(),
        "versions": ["functional", "scenario", "value"]})
    assert r.status_code == 200
    body = r.json()
    # 无 LLM key：规则模板版本明示，不冒充 LLM 成稿
    assert body["status"] in ("draft", "needs_review")
    assert body["generation_mode"] == "rule_template"
    assert [v["angle"] for v in body["versions"]] == ["functional", "scenario", "value"]


def test_export_includes_deep_sections(client):
    from app.agents.listing import (create_listing_material,
                                    export_listing_markdown, export_listing_text)
    created = create_listing_material(
        _params(), _context(), client=_mock_client(_versions_payload()),
        versions=["functional", "scenario", "value"])
    md = export_listing_markdown(created)
    assert "## 主图建议" in md and "## 质量评分" in md and "## 版本概览" in md
    assert "功能型" in md and "性价比型" in md
    txt = export_listing_text(created)
    assert "【主图建议】" in txt and "到手价 ¥49.9" in txt
