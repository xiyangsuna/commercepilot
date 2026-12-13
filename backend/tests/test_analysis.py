import json
from app.services import analysis as svc
from app.agents.critic import critique
from app.agents.guardrails import validate_claims
from app.agents.analysis_graph import build_expert_inputs
from tests.fakes import FakeProvider, install_fake, make_product

def test_plan_types():
    p = svc.build_plan("宠物智能喂食器现在入场晚不晚")
    assert p["analysis_type"] == "entry_timing"
    assert p["keyword"] == "宠物智能喂食器"
    assert p["sub_questions"] and p["stop_conditions"]
    assert p["evidence_standards"]["price_band_min_real_samples"] == 20
    assert svc.build_plan("宠物喂食器卖多少钱合适")["analysis_type"] == "pricing"
    assert svc.build_plan("露营灯值得做吗")["analysis_type"] == "feasibility"
    assert svc.build_plan("国内还是跨境做宠物用品")["analysis_type"] == "market_choice"

def test_confidence_components_and_demo_cap():
    ev = [{"id": f"e{i}", "source": f"s{i%3}", "is_demo": i >= 2} for i in range(10)]
    conf = svc.compute_confidence(ev, [], real_product_count=24)
    assert set(conf["components"]) == {"evidence_volume", "source_diversity", "real_ratio",
                                       "sample_adequacy", "challenge_penalty"}
    assert conf["real_ratio"] == 0.2
    assert conf["level"] != "高"  # 演示占比过半封顶
    ev_real = [{"id": f"e{i}", "source": f"s{i%4}", "is_demo": False} for i in range(20)]
    conf2 = svc.compute_confidence(ev_real, [], real_product_count=24)
    assert conf2["score"] > conf["score"] and conf2["level"] == "高"

def test_sensitivity_breakeven():
    s = svc.sensitivity(price=200, cost=80, fee_rate=0.08, ad_rate=0.10, return_rate=0.08, return_loss_rate=0.5)
    # denom=1-0.08-0.10-0.04=0.78; shipping=12; be=(80+12)/0.78=117.95
    assert abs(s["breakeven_price"] - 117.95) < 0.1
    assert len(s["price_series"]) == 6 and len(s["ad_series"]) == 7 and len(s["return_series"]) == 7
    profits = [x["unit_profit"] for x in s["price_series"]]
    assert profits == sorted(profits)  # 售价越高利润越高

def test_competitor_breakdown_numbers():
    products = [make_product(i, price=p) for i, p in enumerate([100, 200, 300, 400])]
    bd = svc.competitor_breakdown(products)
    assert bd["sample_count"] == 4
    assert bd["price_band"]["min"] == 100 and bd["price_band"]["max"] == 400
    assert sum(h["count"] for h in bd["histogram"]) == 4
    assert bd["concentration"]["basis"] == "sales"
    assert bd["voc"]["status"] == "unavailable"
    words = {w["word"] for w in bd["selling_points"]}
    assert "智能" in words and "自动" in words

def test_voc_available():
    products = [make_product(i) for i in range(3)]
    bd = svc.competitor_breakdown(products, reviews=["噪音有点大，晚上吵", "质量不错", "噪音大"])
    assert bd["voc"]["status"] == "available"
    assert bd["voc"]["clusters"][0]["pain_point"] == "噪音"

def test_critic_rules():
    claims = [{"kind": "price_band", "text": "价格带中位 200"}]
    ctx = {"real_product_count": 12, "min_real_products": 20, "platforms": ["taobao"],
           "distinct_shops": 2, "demo_ratio": 0.2, "data_status": "real",
           "candidate": {"provenance": {"cost_basis": "demo_estimate"}}, "breakdown": {"voc": {"status": "unavailable"}}}
    chs = critique(claims, [], ctx)
    types = {c["issue_type"] for c in chs}
    assert "evidence_insufficient" in types
    assert "survivor_bias" in types
    assert "price_band_misread" in types
    assert "caliber_mismatch" in types
    assert all(c["suggested_evidence"] for c in chs)

def test_critic_data_quality_when_fallback():
    ctx = {"real_product_count": 0, "min_real_products": 20, "platforms": [],
           "distinct_shops": 0, "demo_ratio": 0.9, "data_status": "needs_key_fallback",
           "candidate": {}, "breakdown": {"voc": {"status": "unavailable"}}}
    chs = critique([], [], ctx)
    dq = [c for c in chs if c["issue_type"] == "data_quality"]
    assert dq and all(not c["resolvable_by_refetch"] for c in dq)

def test_guardrail_downgrades_uncited():
    claims = [{"text": "有证据断言", "evidence_ids": ["ev-1"]},
              {"text": "无证据断言", "evidence_ids": []},
              {"text": "假引用断言", "evidence_ids": ["ev-fake"]}]
    res = validate_claims(claims, ["ev-1"])
    assert res["downgraded"] == 2
    assert res["claims"][0]["speculated"] is False
    assert res["claims"][1]["label"] == "推测（无证据）"
    assert res["cited_evidence_ids"] == ["ev-1"]

def test_context_isolation():
    secret = "RAW_SECRET_EXCERPT_TEXT"
    evidence = [
        {"id": "ev-hot-hs-1", "kind": "hotspot", "title": "宠物热点", "value": 2.0, "source": "s",
         "platform": "domestic", "url": "https://example.com", "fetched_at": None, "is_demo": True,
         "excerpt": secret},
        {"id": "ev-prod-1", "kind": "product", "title": secret + " 商品标题原文", "value": 199,
         "source": "fake", "platform": "taobao", "url": "https://example.com", "fetched_at": None, "is_demo": False},
    ]
    products = [make_product(0)]
    hotspots = [{"id": "hs-1", "topic": "宠物热点", "velocity": 2.0, "corroboration_score": 0.6}]
    bd = svc.competitor_breakdown(products)
    candidate = {"name": "自动喂食器", "scores": {"demand": 80}, "total_score": 75,
                 "verdict": "go", "profit": {"margin_rate": 0.3}, "provenance": {}}
    inputs = build_expert_inputs(products, hotspots, bd, candidate, evidence)
    # Brand/Selector 输入不含 Trend 原始证据全文与商品标题原文，只含结构化结论+证据引用
    assert secret not in json.dumps(inputs["Brand"], ensure_ascii=False)
    assert secret not in json.dumps(inputs["Selector"], ensure_ascii=False)
    assert secret not in json.dumps(inputs["Trend"], ensure_ascii=False)
    assert inputs["Brand"]["evidence_ids"] == ["ev-prod-1"]
    assert inputs["Trend"]["hotspots"][0]["evidence_ids"] == ["ev-hot-hs-1"]

def test_analysis_full_run_with_replan(client, monkeypatch):
    install_fake(monkeypatch, FakeProvider(mode="replan"))
    r = client.post("/api/analysis/start", json={"question": "宠物智能喂食器现在入场晚不晚", "market": "domestic"})
    assert r.status_code == 200
    d = r.json()
    assert d["plan"]["analysis_type"] == "entry_timing"
    assert d["rounds"] >= 1 and d["rounds"] <= 2  # 样本不足触发补查且不超上限
    assert len(d["products"]) >= 20
    assert d["confidence"]["components"]["sample_adequacy"]["value"] == 1.0
    assert d["sensitivity"]["breakeven_price"] is not None
    assert d["breakdown"]["voc"]["status"] == "unavailable"
    assert all("evidence_ids" in c for c in d["claims"])
    # 轨迹：首事件 plan，含 replan 与 critic_challenge
    tr = client.get(f"/api/analysis/{d['id']}/trace").json()
    types = [e["event_type"] for e in tr["events"]]
    assert types[0] == "plan"
    assert "replan" in types and "critic_challenge" in types and "decision" in types
    seqs = [e["seq"] for e in tr["events"]]
    assert seqs == sorted(seqs)
    # 可观测字段
    assert all(e["executor"] == "rule" and e["cost_note"] == "rule_zero" for e in tr["events"])
    # GET 单条
    assert client.get(f"/api/analysis/{d['id']}").json()["id"] == d["id"]

def test_analysis_fallback_low_confidence(client, monkeypatch):
    install_fake(monkeypatch, FakeProvider(mode="needs_key"))
    r = client.post("/api/analysis/start", json={"question": "露营灯值得做吗", "market": "domestic"})
    d = r.json()
    assert d["fallback_demo"] is True and d["data_status"] == "needs_key_fallback"
    assert d["confidence"]["level"] in ("中", "低")
    assert any(c["issue_type"] == "data_quality" for c in d["critic"]["unresolved"])
    assert d["rounds"] == 0  # 真实源不可用时不做无意义补查

def test_analysis_followup_reuses_evidence(client, monkeypatch):
    install_fake(monkeypatch, FakeProvider(mode="rich"))
    d1 = client.post("/api/analysis/start", json={"question": "宠物喂食器值得做吗", "market": "domestic"}).json()
    d2 = client.post(f"/api/analysis/{d1['id']}/followup", json={"question": "那定价多少合适"}).json()
    assert d2["parent_id"] == d1["id"]
    assert len(d2["evidence"]) >= len(d1["evidence"]) - 2  # 复用证据池
    assert client.post("/api/analysis/nope/followup", json={"question": "x"}).status_code == 404
    assert client.get("/api/analysis/nope").status_code == 404
