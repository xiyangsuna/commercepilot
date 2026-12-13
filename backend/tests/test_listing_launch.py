from app.agents.listing import check_listing_text, apply_listing_guardrails, generate_listing
from app.agents.launch import recommend_platforms, build_launch_plan, PLATFORM_COMPARISON

def test_guardrail_absolute_claim():
    flags = check_listing_text("全网第一的宠物喂食器，100%好用")
    types = {f["type"] for f in flags}
    assert "absolute_claim" in types
    assert any("热销款" in f["suggestion"] for f in flags)

def test_guardrail_efficacy_and_brand():
    flags = check_listing_text("可治愈宠物疾病，媲美宠乐派 PawJoy", brand_names=["宠乐派 PawJoy"])
    types = {f["type"] for f in flags}
    assert "unproven_efficacy" in types and "brand_infringement" in types

def test_apply_guardrails_rewrites_and_marks():
    listing = {"title_cn": "全网第一喂食器", "title_en": "Feeder",
               "selling_points": [{"text": "顶级静音", "evidence_ids": ["ev-1"]}],
               "pricing_script": ["全网最低价"]}
    out = apply_listing_guardrails(listing)
    assert "全网第一" not in out["title_cn"]
    assert out["status"] == "needs_review"
    assert len(out["guardrail_flags"]) >= 3

def test_generate_listing_bilingual_with_evidence():
    breakdown = {"selling_points": [{"word": "智能", "count": 9}, {"word": "自动", "count": 7}],
                 "price_band": {"median": 259, "count": 24}}
    evidence = [{"id": "ev-prod-1", "kind": "product"}, {"id": "ev-pb-3", "kind": "playbook"}]
    listing = generate_listing("宠物喂食器", candidate={"price_cny": 259}, breakdown=breakdown,
                               evidence=evidence, playbooks=[{"id": 3, "steps": ["先测三档价格"]}])
    assert "宠物喂食器" in listing["title_cn"]
    assert "Pet Feeder" in listing["title_en"]
    assert all(sp["evidence_ids"] for sp in listing["selling_points"])
    assert listing["status"] == "draft"  # 未审批不定稿
    assert check_listing_text(listing["title_cn"]) == []

def test_launch_recommend_low_budget_domestic():
    rec = recommend_platforms("座椅收纳小件", budget_cny=2000, market="domestic")
    assert rec["recommended"]["platform"] in ("拼多多", "淘宝")
    assert rec["recommended"]["reasons"]
    assert len(rec["comparison"]) == 5
    assert "公开规则整理" in rec["comparison_source"]

def test_launch_recommend_cross_border():
    rec = recommend_platforms("品牌宠物用品", budget_cny=30000, market="cross_border")
    assert rec["recommended"]["platform"] in ("Shopify", "速卖通")

def test_build_launch_plan():
    plan = build_launch_plan("宠物喂食器", "domestic", 10000,
                             candidate={"price_cny": 259}, sensitivity={"breakeven_price": 180.5})
    assert len(plan["sku_plan"]) == 3
    assert plan["sku_plan"][0]["price_cny"] < plan["sku_plan"][2]["price_cny"]
    assert len(plan["calendar_30d"]) == 4
    assert len(plan["support_templates"]) == 5
    assert "用户本人" in plan["registration_note"]
    assert "180.5" in plan["pricing_strategy"]["strategy"][0]
