"""模块 D：热点深化 + 复盘深化（命中解释/选题/带入/卡片/归因/类目/沉淀/周报）。"""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("COMMERCEPILOT_DB_PATH", str(tmp_path / "t.db"))
    monkeypatch.setenv("COMMERCEPILOT_CHECKPOINT_PATH", str(tmp_path / "c.db"))
    monkeypatch.setenv("SHOPME_OFFLINE", "1")
    for k in ("FEISHU_WEBHOOK_URL", "DINGTALK_WEBHOOK_URL", "WECOM_WEBHOOK_URL"):
        monkeypatch.delenv(k, raising=False)
    from app import db
    db.init_db()
    app = FastAPI()
    from app.services.review_deep_router import router
    from app.services.review_router import router as base_router
    app.include_router(base_router)
    app.include_router(router)
    with TestClient(app) as c:
        yield c


SALES_CSV = """订单号,订单创建时间,宝贝标题,类目,购买数量,实付金额,退款金额,成本
S1,2026-12-01,车载香氛固体香薰,汽车用品,10,500,25,200
S2,2026-12-08,车载香氛固体香薰,汽车用品,10,460,46,200
S3,2026-12-02,宠物智能喂食器,宠物用品,2,600,0,360
S4,2026-12-09,宠物智能喂食器,宠物用品,3,900,0,540
"""


def _seed_sales(env):
    r = env.post("/api/sales/import",
                 json={"csv_text": SALES_CSV, "source": "sample-2weeks"})
    assert r.json()["imported"] == 4


def _mk_case(cid="ana-1", verdict="go", keyword="车载香氛"):
    from app import cases
    return cases.save_case_from_analysis({
        "id": cid, "question": f"{keyword} 入场时机", "keyword": keyword,
        "conclusion": "建议入场", "candidate": {"verdict": verdict},
        "confidence": {"score": 0.72}})


# ---------------- 命中解释 ----------------

def test_explain_watchlist_hit_and_velocity_z(env):
    from app.services import watchlist as w
    flat = [{"kind": "keyword", "term": "车载香氛"},
            {"kind": "category", "term": "汽车用品"}]
    items = [{"topic": "车载香氛走红", "category": "汽车用品", "velocity": 9.0},
             {"topic": "普通话题A", "category": "其他", "velocity": 1.0},
             {"topic": "普通话题B", "category": "其他", "velocity": 1.2},
             {"topic": "普通话题C", "category": "其他", "velocity": 0.8}]
    stats = w.velocity_stats(items)
    exp = w.explain_hotspot(items[0], flat, stats)
    types = [r["type"] for r in exp["reasons"]]
    assert "watchlist_hit" in types
    assert "velocity_anomaly" in types
    assert exp["velocity_z"] >= 1
    cold = w.explain_hotspot(items[1], flat, stats)
    assert cold["reasons"] == []
    assert "全网热度入选" in cold["summary"]


def test_rank_hotspots_attaches_explanation(env):
    from app.services import watchlist as w
    w.add_item("keyword", "香氛")
    ranked = w.rank_hotspots([
        {"topic": "车载香氛热卖", "category": "汽车用品", "heat": 80, "velocity": 2.0},
        {"topic": "无关话题", "category": "娱乐", "heat": 90, "velocity": 1.0},
        {"topic": "另一话题", "category": "娱乐", "heat": 70, "velocity": 1.1}])
    first = ranked["items"][0]
    assert first["topic"] == "车载香氛热卖"
    assert first["explanation"]["reasons"]
    assert "命中" in first["explanation"]["summary"]


# ---------------- 内容选题 ----------------

def test_topics_template_mode_explicit(env):
    r = env.post("/api/hotspots/deep/topics",
                 json={"topic": "车载香氛走红", "category": "汽车用品",
                       "use_llm": False})
    assert r.status_code == 200
    body = r.json()
    assert body["mode"] == "template"
    assert "模板" in body["mode_note"]
    platforms = {t["platform"] for t in body["topics"]}
    assert platforms == {"xiaohongshu", "douyin"}
    assert len(body["topics"]) == 6
    for t in body["topics"]:
        assert t["title_angle"] and t["hook"] and t["outline"] and t["tags"]


# ---------------- 带入 + 卡片 ----------------

def test_seed_event_recorded(env):
    r = env.post("/api/hotspots/deep/seed",
                 json={"topic": "车载香氛走红", "keyword": "车载香氛"})
    assert r.status_code == 200
    assert r.json()["selection_params"]["keyword"] == "车载香氛"
    items = env.get("/api/hotspots/deep/seed-events").json()["items"]
    assert len(items) == 1 and items[0]["topic"] == "车载香氛走红"


def test_card_payloads_three_buttons(env):
    r = env.get("/api/hotspots/deep/card-payload",
                params={"base_url": "http://localhost:8000"})
    body = r.json()
    feishu_actions = body["feishu"]["card"]["elements"][-1]["actions"]
    assert [a["value"]["action"] for a in feishu_actions] == [
        "to_selection", "ignore", "add_watchlist"]
    ding_btns = body["dingtalk"]["actionCard"]["btns"]
    assert len(ding_btns) == 3
    assert "action=add_watchlist" in ding_btns[2]["actionURL"]


def test_card_action_dispatch_mock_chain(env):
    # mock 点击「加 watchlist」
    r = env.post("/api/hotspots/deep/card-action",
                 json={"action": "add_watchlist", "topic": "香氛热点",
                       "keyword": "香氛"})
    assert r.json()["ok"] is True
    wl = env.get("/api/watchlist").json()
    assert "香氛" in wl["keywords"]
    # mock 点击「去选品」
    r = env.post("/api/hotspots/deep/card-action",
                 json={"action": "to_selection", "topic": "香氛热点",
                       "keyword": "香氛"})
    assert r.json()["seed"]["selection_params"]["keyword"] == "香氛"
    # mock 点击「忽略」
    r = env.post("/api/hotspots/deep/card-action",
                 json={"action": "ignore", "topic": "香氛热点"})
    assert r.json()["ok"] is True
    events = env.get("/api/hotspots/deep/action-events").json()["items"]
    assert [e["action"] for e in events] == ["ignore", "to_selection",
                                              "add_watchlist"]
    # 未知动作拒绝
    r = env.post("/api/hotspots/deep/card-action",
                 json={"action": "delete_all", "topic": "x"})
    assert r.status_code == 422


# ---------------- 四因素归因 ----------------

def test_attribution_identity_and_dominant(env):
    pred = {"price": 50, "units": 100, "return_rate": 0.05,
            "ad_rate": 0.10, "unit_cost": 20, "shipping": 3,
            "fee_rate": 0.05, "return_loss_rate": 0.5}
    act = {"price": 48, "units": 80, "return_rate": 0.20,
           "ad_rate": 0.12, "unit_cost": 20}
    r = env.post("/api/review/deep/attribution",
                 json={"predicted": pred, "actual": act})
    body = r.json()
    assert body["computable"] is True
    assert abs(body["identity_check"]) < 0.011
    total = sum(body["factors"].values())
    assert abs(total - body["variance"]) < 0.011
    assert body["factors"]["return"] < 0
    assert body["dominant_factor"] in ("return", "volume", "price", "ad")


def test_attribution_missing_data_explicit(env):
    r = env.get("/api/review/deep/attribution",
                params={"product": "不存在的商品"})
    body = r.json()
    assert body["computable"] is False
    assert any("预测" in m for m in body["missing"])


def test_attribution_for_product_end_to_end(env):
    _seed_sales(env)
    env.post("/api/review/deep/predictions", json={
        "product": "车载香氛固体香薰", "category": "汽车用品",
        "price": 50, "units": 20, "return_rate": 0.05,
        "ad_rate": 0.10, "unit_cost": 20})
    env.post("/api/review/deep/ad-spend", json={
        "product": "车载香氛固体香薰", "spend": 96, "category": "汽车用品"})
    body = env.get("/api/review/deep/attribution",
                   params={"product": "车载香氛固体香薰"}).json()
    assert body["computable"] is True
    # 实际：销量20，金额960，均价48，退款率71/960，单位成本20
    assert body["actual"]["units"] == 20
    assert body["actual"]["price"] == pytest.approx(48.0)
    assert abs(body["identity_check"]) < 0.011
    assert body["factors"]["return"] < 0  # 实际退款率高于预测


# ---------------- 类目复盘 ----------------

def test_category_review_hit_rate_and_unmapped(env):
    _seed_sales(env)
    case_id = _mk_case()
    env.post(f"/api/cases/{case_id}/outcome", json={
        "listed": True, "product": "车载香氛固体香薰",
        "actual_units": 20, "actual_gross_profit": 489})
    case2 = _mk_case(cid="ana-2", keyword="不存在的品类词")
    env.post(f"/api/cases/{case2}/outcome", json={
        "listed": True, "product": "查无此商品", "actual_gross_profit": -50})
    body = env.get("/api/review/deep/category-review").json()
    car = next(c for c in body["categories"] if c["category"] == "汽车用品")
    assert car["hit_rate"] == 1.0 and car["hit_sample_size"] == 1
    assert car["gross_profit"] == pytest.approx(960 - 400 - 71)
    assert body["unmapped_cases"] == 1
    assert car["strength"] in ("强类目", "中性类目", "弱类目")


# ---------------- 结论沉淀 ----------------

def test_conclusion_requires_approval_then_written(env):
    r = env.post("/api/review/deep/conclusions/approve", json={
        "title": "汽车用品退货率需保守估计",
        "body": "车载香氛实际退款率高于预测，下次同类选品退货率按 8% 保守估计并预留广告预算。",
        "approved": False})
    assert r.json()["written"] is False
    r = env.post("/api/review/deep/conclusions/approve", json={
        "title": "汽车用品退货率需保守估计",
        "body": "车载香氛实际退款率高于预测，下次同类选品退货率按 8% 保守估计并预留广告预算。",
        "approved": True, "approved_by": "商家", "category": "汽车用品"})
    body = r.json()
    assert body["written"] is True and body["playbook_id"]
    refs = env.get("/api/review/deep/playbook-refs",
                   params={"keyword": "汽车用品 退货率"}).json()
    assert any(ref["playbook_id"] == body["playbook_id"]
               for ref in refs["references"])
    records = env.get("/api/review/deep/conclusions").json()["items"]
    assert records[0]["status"] == "written"


def test_draft_conclusions_from_data(env):
    _seed_sales(env)
    env.post("/api/review/deep/predictions", json={
        "product": "车载香氛固体香薰", "category": "汽车用品",
        "price": 50, "units": 20, "return_rate": 0.05,
        "ad_rate": 0.10, "unit_cost": 20})
    env.post("/api/review/deep/ad-spend", json={
        "product": "车载香氛固体香薰", "spend": 96})
    drafts = env.get("/api/review/deep/conclusions/draft").json()["items"]
    assert drafts
    assert all(d["title"] and d["body"] for d in drafts)


# ---------------- 周报 ----------------

def test_weekly_report_and_push_needs_config(env):
    _seed_sales(env)
    body = env.get("/api/review/deep/weekly").json()
    assert "周复盘报告" in body["markdown"]
    assert "类目复盘" in body["markdown"]
    push = env.post("/api/review/deep/weekly/push").json()
    assert push["pushed"] is False
    assert push["status"] == "needs_config"
    assert push["missing_env"]


def test_existing_endpoints_compatible(env):
    _seed_sales(env)
    assert env.get("/api/review/report").status_code == 200
    daily = env.get("/api/review/hotspot-daily").json()
    assert "items" in daily
    if daily["items"]:
        assert "explanation" in daily["items"][0]
