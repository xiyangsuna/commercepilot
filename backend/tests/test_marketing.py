"""营销中心-活动策划域测试（domain-marketing 变更）。

覆盖：活动 CRUD 全链路与非法拒绝、参考日历口径、优惠测算三方案
手算校验、默认成本明示、成本缺失拒绝、叠加组合与门槛未达、保本
销量变化、方案保存挂钩、复盘无订单空态与有订单聚合。全离线。
"""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.services import marketing as mkt
from app.services.marketing_router import router as mkt_router

BASE_INPUT = {
    "price_cny": 100.0, "quantity": 1, "purchase_cost_cny": 40.0,
    "shipping_cny": 6.0, "platform_fee_rate": 0.05, "ad_rate": 0.08,
    "return_rate": 0.08, "return_loss_rate": 0.5,
}
THREE_SCHEMES = [
    {"type": "full_reduction", "threshold_cny": 100, "amount_cny": 20, "stackable": True},
    {"type": "discount", "rate": 0.8, "stackable": True},
    {"type": "coupon", "face_cny": 15, "threshold_cny": 100, "stackable": True},
]


@pytest.fixture()
def mkt_env(tmp_path, monkeypatch):
    monkeypatch.setenv("COMMERCEPILOT_DB_PATH", str(tmp_path / "mkt.db"))
    from app import db
    db.init_db()
    mkt.ensure_schema()
    return monkeypatch


@pytest.fixture()
def client(mkt_env):
    app = FastAPI()
    app.include_router(mkt_router)
    with TestClient(app) as c:
        yield c


def _seed_default_cost():
    from app.services import merchant_config
    merchant_config.upsert_config(
        platform="taobao", category="汽车用品", purchase_cost_cny=18.0,
        shipping_cny=6.0, platform_fee_rate=0.05, ad_rate=0.08,
        return_rate=0.08, return_loss_rate=0.5, source="default",
        note="默认估算（测试）")


# ---------------------------------------------------------------- 活动 CRUD
def test_campaign_crud_full_chain(client):
    r = client.post("/api/marketing/campaigns", json={
        "name": "双11大促", "platform": "taobao", "start_date": "2026-11-01",
        "end_date": "2026-11-11", "campaign_type": "major_sale",
        "target_gmv_cny": 50000, "target_orders": 800, "note": "主推车载收纳"})
    assert r.status_code == 200, r.text
    camp = r.json()
    assert camp["id"].startswith("camp-")
    assert camp["campaign_type_label"] == "大促"
    assert camp["status"] == "preparing" and camp["status_label"] == "筹备中"

    lst = client.get("/api/marketing/campaigns").json()
    assert lst["total"] == 1 and lst["items"][0]["id"] == camp["id"]
    filtered = client.get("/api/marketing/campaigns", params={"status": "ongoing"}).json()
    assert filtered["total"] == 0

    detail = client.get(f"/api/marketing/campaigns/{camp['id']}").json()
    assert detail["target_gmv_cny"] == 50000 and detail["plans"] == []

    upd = client.put(f"/api/marketing/campaigns/{camp['id']}",
                     json={"status": "ongoing", "target_gmv_cny": 60000})
    assert upd.status_code == 200
    assert upd.json()["status"] == "ongoing"
    assert upd.json()["target_gmv_cny"] == 60000
    assert upd.json()["name"] == "双11大促"  # 未传字段保持不变

    deleted = client.delete(f"/api/marketing/campaigns/{camp['id']}")
    assert deleted.json() == {"deleted": True, "id": camp["id"]}
    assert client.get(f"/api/marketing/campaigns/{camp['id']}").status_code == 404


def test_campaign_validation_rejects(client):
    bad_range = client.post("/api/marketing/campaigns", json={
        "name": "x", "platform": "taobao", "start_date": "2026-11-11",
        "end_date": "2026-11-01", "campaign_type": "major_sale"})
    assert bad_range.status_code == 422
    assert "end_date" in bad_range.json()["detail"]

    bad_type = client.post("/api/marketing/campaigns", json={
        "name": "x", "platform": "taobao", "start_date": "2026-11-01",
        "end_date": "2026-11-11", "campaign_type": "flash"})
    assert bad_type.status_code == 422

    bad_date = client.post("/api/marketing/campaigns", json={
        "name": "x", "platform": "taobao", "start_date": "2026/11/01",
        "end_date": "2026-11-11"})
    assert bad_date.status_code == 422

    neg = client.post("/api/marketing/campaigns", json={
        "name": "x", "platform": "taobao", "start_date": "2026-11-01",
        "end_date": "2026-11-11", "target_gmv_cny": -5})
    assert neg.status_code == 422
    assert client.get("/api/marketing/campaigns").json()["total"] == 0  # 未落库

    assert client.put("/api/marketing/campaigns/camp-none", json={"status": "ongoing"}).status_code == 404
    assert client.delete("/api/marketing/campaigns/camp-none").status_code == 404


def test_reference_calendar_labeled(client):
    r = client.get("/api/marketing/reference-calendar").json()
    assert r["total"] >= 4 and r["is_reference"] is True
    names = [x["name"] for x in r["items"]]
    for expected in ("618", "双11", "双12", "年货节"):
        assert expected in names
    assert all(x["is_reference"] for x in r["items"])
    assert "非商家数据" in r["note"]
    # 参考节点不混入商家活动列表
    assert client.get("/api/marketing/campaigns").json()["total"] == 0


# ---------------------------------------------------------------- 优惠测算
def test_calc_three_schemes_handchecked(client):
    r = client.post("/api/marketing/promo/calc",
                    json={**BASE_INPUT, "fixed_cost_cny": 10000, "schemes": THREE_SCHEMES})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["status"] == "ok" and out["engine"] == "deterministic"
    base = out["baseline"]
    # 手算：100-40-6-5-8-4=37.00，毛利率 37.0%
    assert base["unit_profit"] == 37.0 and base["margin_rate"] == 0.37
    assert base["breakeven_units"] == 271  # ceil(10000/37)

    by_label = {s["label"]: s for s in out["schemes"]}
    full = by_label["满100减20"]
    assert full["received_cny"] == 80.0 and full["unit_profit"] == 20.4
    assert full["margin_rate"] == 0.255
    assert full["triggered"] is True
    disc = by_label["8折"]
    assert disc["received_cny"] == 80.0 and disc["unit_profit"] == 20.4
    assert disc["margin_rate"] == 0.255
    # 保总毛利所需销量涨幅 37/20.4-1=81.37%
    assert disc["sales_uplift_to_hold_profit"] == pytest.approx(0.8137, abs=1e-4)
    assert disc["breakeven_units"] == 491 and disc["breakeven_units_delta"] == 220
    assert disc["unit_profit_delta"] == -16.6
    coupon = by_label["满100减15券"]
    assert coupon["received_cny"] == 85.0 and coupon["unit_profit"] == 24.55
    assert coupon["margin_rate"] == pytest.approx(0.2888, abs=1e-4)
    # 三方案均低于基线
    assert all(s["margin_rate"] < base["margin_rate"] for s in out["schemes"])


def test_calc_threshold_not_met_and_repeatable(client):
    out = client.post("/api/marketing/promo/calc", json={
        **BASE_INPUT, "schemes": [
            {"type": "full_reduction", "threshold_cny": 200, "amount_cny": 30, "stackable": True},
            {"type": "coupon", "face_cny": 10, "threshold_cny": 150, "stackable": True},
        ]}).json()
    for s in out["schemes"]:
        assert s["triggered"] is False
        assert s["received_cny"] == 100.0
        assert any("未触发" in n for n in s["notes"])

    # 每满叠加：3 件共 300 元，满100减20 每满叠加 → 减 60，单件实收 80
    rep = client.post("/api/marketing/promo/calc", json={
        **BASE_INPUT, "quantity": 3, "schemes": [
            {"type": "full_reduction", "threshold_cny": 100, "amount_cny": 20,
             "stackable": True, "repeatable": True}]}).json()
    assert rep["schemes"][0]["order_received_cny"] == 240.0
    assert rep["schemes"][0]["received_cny"] == 80.0
    # 不叠加（只减一次）：300-20=280，单件 93.33
    once = client.post("/api/marketing/promo/calc", json={
        **BASE_INPUT, "quantity": 3, "schemes": [
            {"type": "full_reduction", "threshold_cny": 100, "amount_cny": 20,
             "stackable": True, "repeatable": False}]}).json()
    assert once["schemes"][0]["order_received_cny"] == 280.0
    assert once["schemes"][0]["received_cny"] == pytest.approx(93.33, abs=0.01)


def test_calc_combined_stacking_order(client):
    out = client.post("/api/marketing/promo/calc", json={
        **BASE_INPUT, "price_cny": 300.0, "schemes": [
            {"type": "full_reduction", "threshold_cny": 200, "amount_cny": 30, "stackable": True},
            {"type": "discount", "rate": 0.9, "stackable": True},
            {"type": "coupon", "face_cny": 50, "threshold_cny": 100, "stackable": False},
        ]}).json()
    comb = out["combined"]
    assert comb is not None
    # 折扣先行：300*0.9=270；满200减30 → 240；非叠加券排除
    assert comb["order_received_cny"] == 240.0
    assert comb["unit_profit"] == pytest.approx(153.2, abs=0.01)
    assert any("非叠加方案不进入组合" in n for n in comb["notes"])
    assert comb["applied_schemes"] == ["满200减30", "9折"]


def test_calc_risk_warnings(client):
    out = client.post("/api/marketing/promo/calc", json={
        **BASE_INPUT, "schemes": [
            {"type": "discount", "rate": 0.5, "stackable": True},
            {"type": "discount", "rate": 0.6, "stackable": True},
        ]}).json()
    loss, thin = out["schemes"]
    assert loss["unit_profit"] < 0
    assert any("单件亏损" in w for w in loss["warnings"])
    assert thin["unit_profit"] == pytest.approx(3.8, abs=0.01)
    assert any("低于警戒阈值" in w for w in thin["warnings"])
    assert out["warnings"]  # 汇总风险提示非空


def test_calc_default_cost_disclosed(mkt_env):
    _seed_default_cost()
    out = mkt.calc_promo(price_cny=50.0, platform="taobao", category="汽车用品",
                         schemes=[{"type": "discount", "rate": 0.9, "stackable": True}])
    assert out["status"] == "ok"
    assert out["cost_detail"]["basis"] == "merchant_default"
    assert out["cost_note"] == "使用默认成本参数（待确认）"
    assert out["costs_used"]["purchase_cost_cny"] == 18.0
    # 手算基线：50-18-6-2.5-4-2=17.5，毛利率 35%
    assert out["baseline"]["unit_profit"] == 17.5
    assert out["baseline"]["margin_rate"] == 0.35
    assert out["assumptions_missing"] == []


def test_calc_explicit_cost_overrides_default(mkt_env):
    _seed_default_cost()
    out = mkt.calc_promo(price_cny=50.0, purchase_cost_cny=30.0,
                         platform="taobao", category="汽车用品", schemes=[])
    assert out["cost_detail"]["basis"] == "explicit"
    assert out["cost_note"] is None
    assert out["costs_used"]["purchase_cost_cny"] == 30.0
    # 费率仍从配置解析（显式只给了拿货价）
    assert out["costs_used"]["platform_fee_rate"] == 0.05


def test_calc_missing_cost_refuses(mkt_env):
    out = mkt.calc_promo(price_cny=50.0, platform="taobao", category="不存在的类目", schemes=[])
    assert out["status"] == "insufficient_data"
    assert "拿货价" in out["missing_items"]
    assert out["baseline"] is None and out["schemes"] == []
    assert "拒绝给出毛利结论" in out["note"]


def test_calc_missing_rates_flagged(mkt_env):
    out = mkt.calc_promo(price_cny=100.0, purchase_cost_cny=40.0, schemes=[])
    assert out["status"] == "ok"
    for label in ("运费", "平台扣点", "广告占比", "退货率", "退货损耗率"):
        assert label in out["assumptions_missing"]
    # 缺失按 0 计算但已明示：100-40=60
    assert out["baseline"]["unit_profit"] == 60.0


def test_calc_validation(client):
    assert client.post("/api/marketing/promo/calc", json={"price_cny": 0}).status_code == 422
    bad_scheme = client.post("/api/marketing/promo/calc", json={
        "price_cny": 100, "schemes": [{"type": "discount", "rate": 1.5}]})
    assert bad_scheme.status_code == 422
    bad_full = client.post("/api/marketing/promo/calc", json={
        "price_cny": 100, "schemes": [{"type": "full_reduction", "threshold_cny": 100, "amount_cny": 120}]})
    assert bad_full.status_code == 422


# ---------------------------------------------------------------- 方案保存
def test_plan_save_and_attach(client):
    camp = client.post("/api/marketing/campaigns", json={
        "name": "618大促", "platform": "taobao", "start_date": "2026-06-01",
        "end_date": "2026-06-20", "campaign_type": "major_sale"}).json()
    plan = client.post("/api/marketing/promo/plans", json={
        "name": "618满减方案", "campaign_id": camp["id"],
        "input": {**BASE_INPUT, "schemes": THREE_SCHEMES}})
    assert plan.status_code == 200, plan.text
    plan = plan.json()
    assert plan["campaign_id"] == camp["id"] and plan["campaign_name"] == "618大促"
    # 后端按 input 重算快照
    assert plan["result"]["baseline"]["unit_profit"] == 37.0

    lst = client.get("/api/marketing/promo/plans", params={"campaign_id": camp["id"]}).json()
    assert lst["total"] == 1
    assert lst["items"][0]["summary"]["baseline_margin_rate"] == 0.37

    detail = client.get(f"/api/marketing/campaigns/{camp['id']}").json()
    assert len(detail["plans"]) == 1 and detail["plans"][0]["id"] == plan["id"]

    got = client.get(f"/api/marketing/promo/plans/{plan['id']}").json()
    assert got["result"]["schemes"][0]["unit_profit"] == 20.4

    # 删除活动：方案保留但解绑
    client.delete(f"/api/marketing/campaigns/{camp['id']}")
    orphan = client.get(f"/api/marketing/promo/plans/{plan['id']}").json()
    assert orphan["campaign_id"] is None

    assert client.delete(f"/api/marketing/promo/plans/{plan['id']}").status_code == 200
    assert client.get(f"/api/marketing/promo/plans/{plan['id']}").status_code == 404


def test_plan_bad_campaign_rejected(client):
    r = client.post("/api/marketing/promo/plans", json={
        "name": "坏方案", "campaign_id": "camp-none",
        "input": {**BASE_INPUT, "schemes": []}})
    assert r.status_code == 422


# ---------------------------------------------------------------- 复盘数据
def test_review_data_no_orders_honest(client):
    camp = client.post("/api/marketing/campaigns", json={
        "name": "双12清仓", "platform": "taobao", "start_date": "2026-12-01",
        "end_date": "2026-12-12", "campaign_type": "clearance",
        "target_gmv_cny": 30000, "target_orders": 500}).json()
    out = client.get(f"/api/marketing/campaigns/{camp['id']}/review-data").json()
    assert out["has_order_data"] is False
    assert out["aggregates"] is None and out["attainment"] is None
    assert "订单" in out["note"]
    assert out["target_gmv_cny"] == 30000  # 目标原样回显
    assert client.get("/api/marketing/campaigns/camp-none/review-data").status_code == 404


def test_review_data_aggregates_orders(client):
    camp = client.post("/api/marketing/campaigns", json={
        "name": "双11大促", "platform": "taobao", "start_date": "2026-11-01",
        "end_date": "2026-11-11", "campaign_type": "major_sale",
        "target_gmv_cny": 600, "target_orders": 4}).json()
    from app import db
    c = db.conn()
    c.execute("CREATE TABLE orders(id TEXT, amount_cny REAL, paid_at TEXT, platform TEXT, quantity INTEGER)")
    c.executemany("INSERT INTO orders VALUES(?,?,?,?,?)", [
        ("o1", 100.0, "2026-11-03 10:00:00", "taobao", 1),
        ("o2", 200.0, "2026-11-11 23:00:00", "taobao", 2),
        ("o3", 999.0, "2026-11-20 10:00:00", "taobao", 1),   # 窗口外，不计
        ("o4", 555.0, "2026-11-05 10:00:00", "jd", 1),       # 平台不符，不计
    ])
    c.commit()
    c.close()
    out = client.get(f"/api/marketing/campaigns/{camp['id']}/review-data").json()
    assert out["has_order_data"] is True
    assert out["aggregates"]["order_count"] == 2
    assert out["aggregates"]["gmv_cny"] == 300.0
    assert out["aggregates"]["avg_order_value_cny"] == 150.0
    assert out["aggregates"]["units"] == 3
    assert out["attainment"]["gmv_rate"] == 0.5
    assert out["attainment"]["orders_rate"] == 0.5


# ---------------------------------------------------------------- Campaign Agent
def test_agent_advice_ranking_and_recommendation(client):
    out = client.post("/api/marketing/promo/calc", json={
        **BASE_INPUT, "schemes": [
            {"type": "discount", "rate": 0.5, "stackable": False},
            {"type": "coupon", "face_cny": 15, "threshold_cny": 100, "stackable": True},
            {"type": "full_reduction", "threshold_cny": 500, "amount_cny": 50, "stackable": True},
        ]}).json()
    advice = out["agent_advice"]
    assert advice["basis"] == "rule"
    assert "规则" in advice["basis_label"]
    # 券方案毛利率 28.9% 为唯一可执行 → 推荐券
    assert advice["recommended"] == "满100减15券"
    ranking = {r["label"]: r for r in advice["ranking"]}
    assert ranking["5折"]["verdict"] == "亏损，禁用"
    assert ranking["满500减50"]["verdict"] == "未触发"
    assert ranking["满100减15券"]["verdict"] == "可执行"
    assert any("单件亏损" in r for r in advice["risks"])
    assert any("未达门槛" in i for i in advice["margin_impact"])
    assert advice["actions"]


def test_agent_advice_all_unexecutable(client):
    out = client.post("/api/marketing/promo/calc", json={
        **BASE_INPUT, "schemes": [{"type": "discount", "rate": 0.6, "stackable": True}]}).json()
    assert out["agent_advice"]["recommended"] is None
    assert "不可直接执行" in out["agent_advice"]["summary"]


# ---------------------------------------------------------------- 定价引擎
PRICING_INPUT = {
    "target_margin_rate": 0.35, "purchase_cost_cny": 18.0, "shipping_cny": 6.0,
    "platform_fee_rate": 0.05, "ad_rate": 0.08, "return_rate": 0.08,
    "return_loss_rate": 0.5,
}


def test_pricing_suggest_handchecked(client):
    out = client.post("/api/marketing/pricing/suggest", json=PRICING_INPUT).json()
    assert out["status"] == "ok"
    # 手算：(18+6)/(1-0.05-0.08-0.04-0.35)=24/0.48=50.00
    assert out["suggested_price_cny"] == 50.0
    # 保本价：24/0.83=28.92
    assert out["breakeven_price_cny"] == pytest.approx(28.92, abs=0.01)
    tiers = {t["label"]: t["price_cny"] for t in out["tiers"]}
    assert tiers["目标价"] == 50.0
    # 无关键词/样本 → 价格带明示缺失，不编造
    assert out["price_band_position"] is None
    assert "无价格带定位" in out["price_band_note"]
    assert "定价引擎管日常售价" in out["scope_note"]


def test_pricing_channel_spread(client):
    out = client.post("/api/marketing/pricing/suggest", json={
        **PRICING_INPUT, "channels": [
            {"platform": "taobao", "platform_fee_rate": 0.05},
            {"platform": "jd", "platform_fee_rate": 0.08},
        ]}).json()
    jd = next(c for c in out["channels"] if c["platform"] == "jd")
    # 京东扣点 8%：24/(1-0.08-0.08-0.04-0.35)=24/0.45=53.33，价差 +6.7%
    assert jd["suggested_price_cny"] == pytest.approx(53.33, abs=0.01)
    assert jd["spread_vs_base_pct"] == pytest.approx(0.0667, abs=1e-3)


def test_pricing_band_position_with_products(client):
    products = [{"price_cny": float(p), "shop": f"店{i}", "platform": "taobao", "is_demo": False}
                for i, p in enumerate([30, 35, 40, 42, 45, 48, 55, 60, 65, 70, 75, 80])]
    out = client.post("/api/marketing/pricing/suggest",
                      json={**PRICING_INPUT, "products": products}).json()
    pos = out["price_band_position"]
    assert pos is not None
    assert out["price_band"]["median"] == 48.0 or out["price_band"]["median"] == 55.0
    assert pos["position"] in ("p25_median", "median_p75", "below_p25", "above_p75")
    assert "真实样本" in pos["label"]


def test_pricing_default_cost_and_infeasible(mkt_env):
    _seed_default_cost()
    out = mkt.suggest_pricing(target_margin_rate=0.35, platform="taobao", category="汽车用品")
    assert out["status"] == "ok"
    assert out["cost_note"] == "使用默认成本参数（待确认）"
    assert out["suggested_price_cny"] == 50.0  # 默认成本与手算输入一致
    bad = mkt.suggest_pricing(target_margin_rate=0.9, purchase_cost_cny=18.0,
                              shipping_cny=6.0, platform_fee_rate=0.05, ad_rate=0.08,
                              return_rate=0.08, return_loss_rate=0.5)
    assert bad["status"] == "infeasible" and bad["suggested_price_cny"] is None


def test_pricing_missing_cost_refuses(mkt_env):
    out = mkt.suggest_pricing(target_margin_rate=0.3, platform="taobao", category="不存在的类目")
    assert out["status"] == "insufficient_data"
    assert "拿货价" in out["missing_items"]


# ---------------------------------------------------------------- 广告诊断
ADS_CSV = (
    "计划,展现,点击,花费,成交金额,成交单数,平台,类目\n"
    "车载收纳-搜索,10000,300,600,1800,30,taobao,汽车用品\n"
    "车载收纳-信息流,20000,100,500,300,5,taobao,汽车用品\n"
    "香薰-搜索,5000,0,0,0,0,taobao,汽车用品\n"
)


def test_ads_import_and_diagnosis(client):
    r = client.post("/api/marketing/ads/import", json={"csv_text": ADS_CSV})
    assert r.status_code == 200, r.text
    assert r.json()["imported"] == 3 and r.json()["batch_id"]

    diag = client.get("/api/marketing/ads/diagnosis").json()
    assert diag["status"] == "ok" and diag["has_data"] is True
    overall = diag["overall"]
    assert overall["impressions"] == 35000 and overall["clicks"] == 400
    assert overall["spend_cny"] == 1100.0
    plans = {p["plan_name"]: p for p in diag["plans"]}
    search = plans["车载收纳-搜索"]["funnel"]
    # 手算：CTR 3%，CPC 2，转化率 10%，ROI 3，CPA 20，客单 60
    assert search["ctr"] == 0.03 and search["cpc_cny"] == 2.0
    assert search["cvr"] == 0.10 and search["roi"] == 3.0
    assert search["cpa_cny"] == 20.0 and search["avg_order_value_cny"] == 60.0
    feed = plans["车载收纳-信息流"]["funnel"]
    assert feed["roi"] == 0.6  # 亏损
    # P0：信息流 ROI<1
    assert any(a["level"] == "P0" and "ROI" in a["issue"] for a in diag["actions"])
    assert diag["action_counts"]["P0"] >= 1
    # 基准对比：汽车用品有参考区间
    assert diag["benchmark"]["reference"] is not None
    assert plans["车载收纳-搜索"]["benchmark_compare"]["ctr_vs_ref"] == "参考区间内"
    assert "经验参考" in diag["benchmark"]["note"]


def test_ads_diagnosis_no_data_and_no_benchmark(client):
    empty = client.get("/api/marketing/ads/diagnosis").json()
    assert empty["status"] == "no_data" and empty["has_data"] is False

    csv_text = "计划,展现,点击,花费,成交金额,成交单数\n未知类目计划,1000,50,100,400,10\n"
    client.post("/api/marketing/ads/import", json={"csv_text": csv_text})
    diag = client.get("/api/marketing/ads/diagnosis").json()
    assert diag["benchmark"]["reference"] is None
    assert "无该类目基准" in diag["benchmark"]["note"]
    assert diag["plans"][0]["benchmark_compare"] is None


def test_ads_import_validation(client):
    bad = client.post("/api/marketing/ads/import",
                      json={"csv_text": "计划,花费\nx,100\n"}).json()
    assert bad["imported"] == 0
    assert "未识别到列" in bad["errors"][0]["error"]
    assert client.post("/api/marketing/ads/import", json={"csv_text": "  "}).status_code == 422
    rows = client.get("/api/marketing/ads/rows").json()
    assert rows["total"] == 0
