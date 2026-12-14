"""domain-p1 测试：评价管理+经营告警+结论事后验证。

p1_router 尚未由协调者合并进 main.py，本测试自建 FastAPI 应用挂载
p1_router 验证端点；合并后端点路径不变。依赖域表（库存/订单/商品/
销售）以其服务或直接 SQL 播种，验证防御式读取口径。
"""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient


@pytest.fixture()
def p1_client(tmp_path, monkeypatch):
    monkeypatch.setenv("COMMERCEPILOT_DB_PATH", str(tmp_path / "p1.db"))
    monkeypatch.setenv("COMMERCEPILOT_CHECKPOINT_PATH", str(tmp_path / "ckpt.db"))
    monkeypatch.setenv("LOG_DIR", str(tmp_path / "logs"))
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    from app import db
    db.init_db()
    from app.services.p1_router import router
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as c:
        yield c


REVIEWS_CSV = """平台,商品名称,评分,评价内容,评价时间,买家昵称
淘宝,车载香氛固体香薰,5,味道很好闻物流也快非常满意,2026-12-10,小明同学
淘宝,车载香氛固体香薰,1,和图片完全不一样色差严重货不对板,2026-12-11,阿丽
拼多多,座椅缝隙收纳盒,2,包装被压坏了盒子都变形了,2026-12-11,大壮
拼多多,座椅缝隙收纳盒,4,质量不错做工精细推荐购买,2026-12-12,小红
抖音,车载香氛固体香薰,3,一般般吧凑合用,2026-12-12,老王
抖音,座椅缝隙收纳盒,,物流太慢了等了好久还没到,2026-12-12,小李
"""


def _import_reviews(client):
    r = client.post("/api/reviews/import", json={"csv_text": REVIEWS_CSV})
    assert r.status_code == 200, r.text
    return r.json()


# ---------------------------------------------------------------- 评价管理
def test_reviews_import_and_distributions(p1_client):
    report = _import_reviews(p1_client)
    assert report["total_rows"] == 6
    assert report["created"] == 6
    assert report["deduped"] == 0

    r = p1_client.get("/api/reviews")
    assert r.status_code == 200
    data = r.json()
    assert data["total"] == 6
    dist = {d["code"]: d["count"] for d in data["sentiment_distribution"]}
    # 5分好评、4分好评=2；1分差评、2分差评、无评分物流差评=3；3分中评=1
    assert dist == {"positive": 2, "neutral": 1, "negative": 3}
    attr = {d["code"]: d["count"] for d in data["attribution_distribution"]}
    assert attr["description"] == 1  # 色差/货不对板
    assert attr["packaging"] == 1    # 包装压坏
    assert attr["logistics"] >= 1    # 物流太慢
    # 买家昵称脱敏
    nicks = {i["buyer_nick"] for i in data["items"]}
    assert "小***" in nicks and "小明同学" not in nicks
    # 无评分行按关键词判差评
    no_rating = [i for i in data["items"] if i["rating"] is None]
    assert len(no_rating) == 1 and no_rating[0]["sentiment"] == "negative"
    assert "关键词" in no_rating[0]["sentiment_basis"]


def test_reviews_import_dedupe(p1_client):
    _import_reviews(p1_client)
    report = _import_reviews(p1_client)
    assert report["created"] == 0 and report["deduped"] == 6
    assert p1_client.get("/api/reviews").json()["total"] == 6


def test_reviews_filter_and_update(p1_client):
    _import_reviews(p1_client)
    negatives = p1_client.get("/api/reviews?sentiment=negative").json()
    assert negatives["total"] == 3
    rid = negatives["items"][0]["id"]
    r = p1_client.put(f"/api/reviews/{rid}", json={"status": "replied"})
    assert r.status_code == 200 and r.json()["status"] == "replied"
    replied = p1_client.get("/api/reviews?status=replied").json()
    assert replied["total"] == 1
    # 非法枚举拒绝
    r = p1_client.put(f"/api/reviews/{rid}", json={"status": "done"})
    assert r.status_code == 422
    # 不存在
    r = p1_client.put("/api/reviews/9999", json={"status": "replied"})
    assert r.status_code == 404


def test_reviews_improve_suggestion_and_todo(p1_client):
    _import_reviews(p1_client)
    items = p1_client.get("/api/reviews?attribution=description").json()["items"]
    assert len(items) == 1
    rid = items[0]["id"]
    r = p1_client.post(f"/api/reviews/{rid}/improve-suggestion",
                       json={"create_todo": True})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["needs_improvement"] is True
    targets = {a["target"] for a in data["actions"]}
    assert "标题" in targets and "详情" in targets
    assert data["todo"]["improvement_id"] >= 1
    assert "supervisor_todos" in data["todo"]["notice"]  # 表不存在明示落本地
    improvements = p1_client.get("/api/reviews/improvements").json()
    assert improvements["total"] == 1
    # 好评无需修补
    pos = p1_client.get("/api/reviews?sentiment=positive").json()["items"][0]
    r = p1_client.post(f"/api/reviews/{pos['id']}/improve-suggestion",
                       json={"create_todo": True})
    assert r.json()["needs_improvement"] is False
    assert r.json()["actions"] == []


def test_reviews_import_bad_rows(p1_client):
    csv_text = "商品名称,评分,评价内容\n测试商品,,\n测试商品,5,很好\n"
    r = p1_client.post("/api/reviews/import", json={"csv_text": csv_text})
    assert r.status_code == 200
    report = r.json()
    assert report["created"] == 1 and len(report["failed"]) == 1


# ---------------------------------------------------------------- 经营告警
def _seed_alert_dependencies():
    from app import db
    from app.services import inventory as inv_svc
    from app.services import orders as orders_svc
    from app.services import products as products_svc
    from app.services.watchlist import add_item

    inv_svc.create_sku("CAR-001", "车载香氛固体香薰", "海洋香", 0, 5, "主仓A1")
    inv_svc.create_sku("CAR-002", "座椅缝隙收纳盒", "黑色", 40, 10, "主仓A2")

    orders_svc.ensure_orders_schema()
    c = db.conn()
    # 近 7 天 10 单、4 单退款（40%）；前 7 天 10 单、1 单退款（10%）
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)
    rows = []
    for i in range(10):
        rows.append((f"R{i}", (now - timedelta(days=2)).isoformat(),
                     "refunded" if i < 4 else "completed"))
    for i in range(10):
        rows.append((f"P{i}", (now - timedelta(days=10)).isoformat(),
                     "refunded" if i < 1 else "completed"))
    for order_no, ordered_at, status in rows:
        c.execute(
            "INSERT INTO orders(platform,order_no,product_name,quantity,amount,"
            "ordered_at,status,source,created_at,updated_at)"
            " VALUES('taobao',?,'车载香氛固体香薰',1,39.9,?,?,'manual',?,?)",
            (order_no, ordered_at, status, ordered_at, ordered_at))
    c.commit()
    c.close()

    created = products_svc.create_manual(
        {"name": "车载香氛固体香薰", "platform": "taobao", "price_cny": 39.9,
         "cost_cny": 15})
    product = created["product"] if isinstance(created, dict) else created[0]
    products_svc.update_product(product["id"], {"price_cny": 29.9})  # -25%

    c = db.conn()
    c.execute(
        "INSERT OR REPLACE INTO source_status(id,status,last_checked,detail)"
        " VALUES('demo-source','error',?,'连接超时')", (now.isoformat(),))
    c.commit()
    c.close()

    add_item("category", "宠物用品")


def test_alerts_scan_five_rules(p1_client):
    _seed_alert_dependencies()
    r = p1_client.post("/api/alerts/scan")
    assert r.status_code == 200, r.text
    report = r.json()
    rules = {x["rule_code"]: x for x in report["rules"]}
    assert rules["low_stock"]["hits"] == 1
    assert rules["refund_spike"]["hits"] == 1
    assert rules["price_change"]["hits"] == 1
    assert rules["hotspot_velocity"]["hits"] >= 1
    assert rules["source_failure"]["hits"] == 1
    assert report["created"] >= 5

    data = p1_client.get("/api/alerts").json()
    assert data["summary"]["open_high"] >= 1  # 库存为 0 高级别
    low = [a for a in data["items"] if a["rule_code"] == "low_stock"][0]
    assert low["evidence"]["sku_code"] == "CAR-001"
    assert low["level"] == "high"
    refund = [a for a in data["items"] if a["rule_code"] == "refund_spike"][0]
    assert refund["evidence"]["recent_refund_rate"] == 0.4


def test_alerts_rescan_dedupes_and_ack_flow(p1_client):
    _seed_alert_dependencies()
    p1_client.post("/api/alerts/scan")
    total1 = p1_client.get("/api/alerts").json()["summary"]["total"]
    report2 = p1_client.post("/api/alerts/scan").json()
    assert report2["created"] == 0 and report2["refreshed"] >= 5
    assert p1_client.get("/api/alerts").json()["summary"]["total"] == total1

    alert = p1_client.get("/api/alerts?status=open").json()["items"][0]
    r = p1_client.put(f"/api/alerts/{alert['id']}/ack", json={"action": "ack"})
    assert r.json()["status"] == "acked"
    r = p1_client.put(f"/api/alerts/{alert['id']}/ack", json={"action": "close"})
    assert r.json()["status"] == "closed"
    r = p1_client.put(f"/api/alerts/{alert['id']}/ack", json={"action": "ack"})
    assert r.status_code == 422  # 已关闭不可再确认
    r = p1_client.put("/api/alerts/9999/ack", json={"action": "ack"})
    assert r.status_code == 404


def test_alerts_to_todo_draft(p1_client):
    _seed_alert_dependencies()
    p1_client.post("/api/alerts/scan")
    alert = p1_client.get("/api/alerts").json()["items"][0]
    r = p1_client.post(f"/api/alerts/{alert['id']}/to-todo")
    assert r.status_code == 200
    data = r.json()
    assert data["todo"]["title"].startswith("[告警]")
    assert data["written_to"] is None
    assert "草稿" in data["notice"]


def test_alerts_scan_skips_missing_dependencies(p1_client):
    # 空库：库存/价格规则缺表跳过，扫描不报错
    r = p1_client.post("/api/alerts/scan")
    assert r.status_code == 200
    rules = {x["rule_code"]: x for x in r.json()["rules"]}
    assert rules["low_stock"]["status"] == "skipped"
    assert rules["price_change"]["status"] == "skipped"
    assert "不存在" in rules["low_stock"]["note"]


# ---------------------------------------------------------------- 结论事后验证
def _seed_sales(product, rows):
    from app import db
    from app.services import sales as sales_svc
    sales_svc.ensure_sales_schema()
    c = db.conn()
    for i, (qty, amt, refund, cost) in enumerate(rows):
        c.execute(
            "INSERT INTO sales_records(sale_date,product,category,quantity,"
            "amount,refund_amount,cost,order_id,source,dedupe_hash,created_at)"
            " VALUES('2026-12-10',?,'汽车用品',?,?,?,?,?,'manual',?,?)",
            (product, qty, amt, refund, cost, f"S{i}", f"hash-{product}-{i}",
             "2026-12-10T00:00:00"))
    c.commit()
    c.close()


def test_hypothesis_verify_true(p1_client):
    r = p1_client.post("/api/hypotheses", json={
        "product": "车载香氛固体香薰", "conclusion": "香薰品类可做，预期月销100件毛利30%",
        "expected_margin_rate": 0.30, "expected_units": 100})
    assert r.status_code == 200, r.text
    hid = r.json()["id"]
    assert r.json()["status"] == "pending"
    # 实际：销量120、金额4788、退款0、成本3000 → 毛利率 (4788-3000)/4788≈37.3%
    _seed_sales("车载香氛固体香薰", [(120, 4788, 0, 3000)])
    r = p1_client.post(f"/api/hypotheses/{hid}/verify")
    data = r.json()
    assert data["status"] == "verified_true"
    assert data["actual_units"] == 120
    assert data["verification"]["checks"][0]["passed"] is True


def test_hypothesis_verify_false_and_insufficient(p1_client):
    r = p1_client.post("/api/hypotheses", json={
        "product": "座椅缝隙收纳盒", "conclusion": "收纳盒预期月销200件",
        "expected_units": 200})
    hid = r.json()["id"]
    _seed_sales("座椅缝隙收纳盒", [(50, 1500, 100, 900)])  # 销量50 < 160
    data = p1_client.post(f"/api/hypotheses/{hid}/verify").json()
    assert data["status"] == "verified_false"

    r = p1_client.post("/api/hypotheses", json={
        "product": "从未销售的商品", "conclusion": "预期月销100件毛利30%",
        "expected_margin_rate": 0.3, "expected_units": 100})
    hid2 = r.json()["id"]
    data = p1_client.post(f"/api/hypotheses/{hid2}/verify").json()
    assert data["status"] == "insufficient_data"
    assert data["verification"]["missing"]


def test_hypothesis_validation_errors(p1_client):
    r = p1_client.post("/api/hypotheses", json={
        "product": "x", "conclusion": "y"})
    assert r.status_code == 422  # 无预期指标
    r = p1_client.post("/api/hypotheses/9999/verify")
    assert r.status_code == 404


def test_hypotheses_sync_conclusions(p1_client):
    from app import db
    from app.services import review as review_svc
    review_svc.record_prediction("车载香氛固体香薰", price=39.9, units=100,
                                 return_rate=0.05, ad_rate=0.1, unit_cost=15,
                                 shipping=3, fee_rate=0.05)
    c = db.conn()
    c.execute(
        "INSERT INTO cases(id,analysis_id,question,keyword,keywords_json,"
        "conclusion,verdict,confidence,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
        ("case-1", "a1", "香薰能做吗", "车载香氛固体香薰", "[]",
         "香薰品类需求旺盛，建议上架", "go", 0.8, "2026-12-10T00:00:00"))
    c.commit()
    c.close()

    report = p1_client.post("/api/hypotheses/sync-conclusions").json()
    assert report["created"] == 2
    report2 = p1_client.post("/api/hypotheses/sync-conclusions").json()
    assert report2["created"] == 0 and report2["skipped_existing"] == 2

    items = p1_client.get("/api/hypotheses").json()["items"]
    pred = [i for i in items if i["source_type"] == "prediction"][0]
    # (39.9-15-3-39.9*0.05)/39.9 ≈ 0.499
    assert abs(pred["expected_margin_rate"] - 0.499) < 0.01
    case = [i for i in items if i["source_type"] == "case"][0]
    # 分析结论无预期指标 → 验证为数据不足；补预期后可验证
    data = p1_client.post(f"/api/hypotheses/{case['id']}/verify").json()
    assert data["status"] == "insufficient_data"
    r = p1_client.put(f"/api/hypotheses/{case['id']}/expectations",
                      json={"expected_units": 50})
    assert r.status_code == 200
    _seed_sales("车载香氛固体香薰", [(60, 2394, 0, 1500)])
    data = p1_client.post(f"/api/hypotheses/{case['id']}/verify").json()
    assert data["status"] == "verified_true"


def test_report_objects(p1_client):
    from app import db
    c = db.conn()
    c.execute(
        "INSERT INTO analysis_runs(id,question,market,status,parent_id,"
        "payload_json,created_at,updated_at) VALUES('run-1','香薰市场分析',"
        "'domestic','completed',NULL,'{}','2026-12-10T00:00:00','2026-12-10T00:00:00')")
    c.execute(
        "INSERT INTO reports(id,kind,report_date,markdown,payload_json,created_at)"
        " VALUES('rep-1','weekly','2026-12-07','# 周报','{}','2026-12-07T00:00:00')")
    c.commit()
    c.close()
    r = p1_client.post("/api/hypotheses", json={
        "product": "车载香氛固体香薰", "conclusion": "预期月销100件",
        "expected_units": 100})
    _seed_sales("车载香氛固体香薰", [(120, 4788, 0, 3000)])
    p1_client.post(f"/api/hypotheses/{r.json()['id']}/verify")

    data = p1_client.get("/api/reports/objects").json()
    types = {o["type"] for o in data["items"]}
    assert {"report", "analysis", "hypothesis_verification"} <= types
    sources = {s["source"]: s for s in data["sources"]}
    assert sources["analysis_runs"]["count"] == 1
    assert sources["hypotheses"]["count"] == 1
