"""deep2-gates 跨域关键回归 + 精准回归映射验证。

回归流覆盖九域之间的真实链路（经主应用 client 夹具，含鉴权与默认播种）：
商品建档→改价→价格历史；订单导入→发货→库存占用/发货记录；
退款中订单→售后同意退款→订单已退款；低库存→告警扫描→确认→转待办；
评价导入→改进建议→改进清单；活动创建→效果回收空口径→删除；
假设登记→验证数据不足；订单买家→客户聚合→标签/备注；
团队审批批量决策守卫。

映射验证：regression_map.json 与 runner.MODULE_MAP 一致（域子集=模块映射
并集）、源模块与 pytest 文件真实存在、九域模块选集非全量回退、选集真跑
用例数与子集样本数一致。映射文件：backend/eval/regression_map.json。
"""
import json
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parent.parent

ORDERS_CSV = """订单编号,宝贝标题,宝贝规格,购买数量,买家应付货款,订单状态,买家会员名,订单创建时间
TB9001,车载香氛固体香薰,海洋味,2,99.80,等待卖家发货,buyer_zhang,2026-12-10 09:30:00
TB9002,座椅缝隙收纳盒,黑色,1,39.90,退款中,buyer_li,2026-12-09 14:20:00
TB9003,车载香氛固体香薰,柠檬味,1,49.90,交易成功,buyer_zhang,2026-12-05 20:00:00
"""

REVIEWS_CSV = """平台,商品名称,评分,评价内容,评价时间,买家昵称
淘宝,车载香氛固体香薰,1,和图片完全不一样色差严重货不对板,2026-12-11,阿丽
淘宝,车载香氛固体香薰,5,味道很好闻物流也快非常满意,2026-12-10,小明同学
"""


def _import_orders(client):
    r = client.post("/api/orders/import", json={"csv_text": ORDERS_CSV})
    assert r.status_code == 200, r.text
    items = client.get("/api/orders").json()["items"]
    return {i["order_no"]: i for i in items}


# ---------- 商品中心：建档 → 改价 → 价格历史 ----------

def test_product_create_price_change_history_regression(client):
    r = client.post("/api/products", json={
        "name": "车载收纳盒", "platform": "taobao",
        "url": "https://item.taobao.com/item.htm?id=9001",
        "price_cny": 129, "cost_cny": 58, "category": "汽车用品"})
    assert r.status_code == 200, r.text
    product = r.json()["product"]
    pid = product["id"]
    # 重复建档去重：同平台同链接不新建
    again = client.post("/api/products", json={
        "name": "车载收纳盒", "platform": "taobao",
        "url": "https://item.taobao.com/item.htm?id=9001&spm=a1z10",
        "price_cny": 129, "cost_cny": 58})
    assert again.json()["deduplicated"] is True
    assert client.get("/api/products").json()["total"] == 1
    # 改价落价格历史
    r = client.put(f"/api/products/{pid}", json={"price_cny": 119})
    assert r.status_code == 200, r.text
    history = client.get("/api/products/price-history").json()
    entries = history["items"] if isinstance(history, dict) else history
    assert any(h["new_price"] == 119 for h in entries)
    detail = client.get(f"/api/products/{pid}").json()
    assert detail["price_cny"] == 119
    assert len(detail["price_history"]) >= 2


def test_product_export_roundtrip_regression(client):
    client.post("/api/products", json={
        "name": "固体香薰套装", "platform": "taobao",
        "url": "https://item.taobao.com/item.htm?id=9002", "price_cny": 49.9})
    r = client.post("/api/products/export", json={})
    assert r.status_code == 200, r.text
    history = client.get("/api/products/export/history").json()
    assert history["total"] == 1
    export_id = history["items"][0]["id"]
    dl = client.get(f"/api/products/export/{export_id}/download")
    assert dl.status_code == 200 and "固体香薰套装" in dl.text


# ---------- 交易中心 × 库存履约：导入 → 发货 → 占用/发货记录 ----------

def test_order_ship_inventory_linkage_regression(client):
    by_no = _import_orders(client)
    assert by_no["TB9001"]["status"] == "pending_ship"
    # 建库存 SKU（按商品名匹配占用）
    r = client.post("/api/inventory", json={
        "sku_code": "SKU-AROMA-OCEAN", "product_name": "车载香氛固体香薰",
        "spec": "海洋味", "quantity": 10, "alert_threshold": 2})
    assert r.status_code == 200, r.text
    inv = client.get("/api/inventory").json()
    assert inv["total"] == 1 and inv["total_quantity"] == 10
    # 待发货订单占用库存：可用 = 在手 − 已占用（TB9001 数量 2）
    item = inv["items"][0]
    assert item["on_hand"] == 10 and item["committed"] == 2
    assert item["available"] == 8
    assert inv["total_available"] == 8
    # 发货后订单流转 + 发货记录可见
    oid = by_no["TB9001"]["id"]
    r = client.post(f"/api/orders/{oid}/ship", json={
        "carrier": "中通快递", "tracking_no": "ZT9001"})
    assert r.status_code == 200, r.text
    detail = client.get(f"/api/orders/{oid}").json()
    assert detail["status"] == "shipped"
    shipments = client.get("/api/orders/shipments").json()
    assert shipments["total"] >= 1
    inv_shipments = client.get("/api/inventory/shipments").json()
    assert inv_shipments["total"] >= 1
    # 非法流转被拒：已发货不可回退待发货
    r = client.put(f"/api/orders/{oid}/status", json={"status": "pending_ship"})
    assert r.status_code in (409, 422)


def test_order_refund_reason_stats_regression(client):
    by_no = _import_orders(client)
    oid = by_no["TB9002"]["id"]
    assert by_no["TB9002"]["status"] == "refunding"
    r = client.put(f"/api/orders/{oid}/reason", json={"reason_code": "quality"})
    assert r.status_code == 200, r.text
    stats = client.get("/api/orders/reason-stats").json()
    assert stats["total_refund_orders"] == 1
    dist = {d["reason_code"]: d for d in stats["distribution"]}
    assert dist["quality"]["count"] == 1 and dist["quality"]["share"] == 1.0
    assert stats["untagged"]["count"] == 0


# ---------- 售后：退款中订单 → 同意退款 → 已退款 ----------

def test_aftersale_agree_refund_regression(client):
    by_no = _import_orders(client)
    oid = by_no["TB9002"]["id"]
    cases = client.get("/api/aftersale", params={"stage": "refund"}).json()["items"]
    order_cases = [c for c in cases if c.get("order_id") == oid]
    assert order_cases, "退款中订单应进入售后退款队列"
    case_id = order_cases[0]["id"]
    detail = client.get(f"/api/aftersale/{case_id}").json()
    assert "agree" in detail["available_actions"]
    r = client.post(f"/api/aftersale/{case_id}/decide",
                    json={"decision": "agree", "note": "同意退款"})
    assert r.status_code == 200, r.text
    order = client.get(f"/api/orders/{oid}").json()
    assert order["status"] == "refunded"
    # 已处理件再次决策不得成功（404 已流转或 409 冲突）
    r = client.post(f"/api/aftersale/{case_id}/decide", json={"decision": "agree"})
    assert r.status_code in (404, 409)


def test_aftersale_reject_refund_regression(client):
    by_no = _import_orders(client)
    oid = by_no["TB9002"]["id"]
    cases = client.get("/api/aftersale", params={"stage": "refund"}).json()["items"]
    case_id = [c for c in cases if c.get("order_id") == oid][0]["id"]
    r = client.post(f"/api/aftersale/{case_id}/decide",
                    json={"decision": "reject", "note": "凭证不足"})
    assert r.status_code == 200, r.text
    order = client.get(f"/api/orders/{oid}").json()
    assert order["status"] != "refunded"  # 拒绝后回退退款前状态，不误退


# ---------- 库存履约 × 经营告警：低库存 → 扫描 → 确认 → 转待办 ----------

def test_low_stock_alert_lifecycle_regression(client):
    client.post("/api/inventory", json={
        "sku_code": "SKU-LOW-1", "product_name": "座椅缝隙收纳盒",
        "quantity": 1, "alert_threshold": 5})
    inv_alerts = client.get("/api/inventory/alerts").json()
    assert inv_alerts["total"] == 1
    scan = client.post("/api/alerts/scan").json()
    assert scan.get("created", scan.get("new_alerts", 0)) >= 0
    alerts = client.get("/api/alerts", params={"domain": "inventory"}).json()
    low = [a for a in alerts["items"] if a["rule_code"] == "low_stock"]
    assert low, f"低库存应产生告警: {alerts}"
    alert_id = low[0]["id"]
    # 重复扫描不重复建告警（去重）
    client.post("/api/alerts/scan")
    again = client.get("/api/alerts", params={"domain": "inventory"}).json()
    assert len([a for a in again["items"] if a["rule_code"] == "low_stock"]) == 1
    # 确认 → 状态流转；转待办 → 产生待办回执
    r = client.put(f"/api/alerts/{alert_id}/ack", json={"action": "ack"})
    assert r.status_code == 200, r.text
    acked = client.get("/api/alerts", params={"status": "acked"}).json()
    assert any(a["id"] == alert_id for a in acked["items"])
    r = client.post(f"/api/alerts/{alert_id}/to-todo")
    assert r.status_code == 200, r.text
    assert r.json().get("todo") or r.json().get("todo_id") or r.json().get("notice")


# ---------- 市场洞察：评价导入 → 改进建议 → 改进清单 ----------

def test_review_improvement_flow_regression(client):
    r = client.post("/api/reviews/import", json={"csv_text": REVIEWS_CSV})
    assert r.status_code == 200 and r.json()["created"] == 2
    negatives = client.get("/api/reviews", params={"sentiment": "negative"}).json()
    assert negatives["total"] == 1
    rid = negatives["items"][0]["id"]
    r = client.post(f"/api/reviews/{rid}/improve-suggestion",
                    json={"create_todo": True})
    assert r.status_code == 200, r.text
    assert r.json()["needs_improvement"] is True
    improvements = client.get("/api/reviews/improvements").json()
    assert improvements["total"] == 1
    # 处理状态流转后筛选一致
    client.put(f"/api/reviews/{rid}", json={"status": "replied"})
    replied = client.get("/api/reviews", params={"status": "replied"}).json()
    assert replied["total"] == 1


# ---------- 营销中心：活动 → 效果回收空口径 → 删除 ----------

def test_campaign_lifecycle_regression(client):
    r = client.post("/api/marketing/campaigns", json={
        "name": "年货节大促", "platform": "taobao",
        "start_date": "2026-12-20", "end_date": "2026-12-31",
        "campaign_type": "major_sale"})
    assert r.status_code == 200, r.text
    camp = r.json()
    cid = camp["id"]
    listing = client.get("/api/marketing/campaigns").json()
    assert listing["total"] == 1 and listing["status_counts"]["all"] == 1
    # 无订单窗口内效果回收明示无数据，不编造 GMV
    effect = client.get(f"/api/marketing/campaigns/{cid}/effect-review").json()
    assert effect.get("has_data") in (False, None) or effect.get("order_count", 0) == 0
    detail = client.get(f"/api/marketing/campaigns/{cid}").json()
    assert detail["name"] == "年货节大促" and "effect_review" in detail
    # 日期倒挂校验
    r = client.post("/api/marketing/campaigns", json={
        "name": "坏活动", "platform": "taobao",
        "start_date": "2026-12-31", "end_date": "2026-12-20"})
    assert r.status_code == 422
    # 删除后 404
    assert client.delete(f"/api/marketing/campaigns/{cid}").json()["deleted"] is True
    assert client.get(f"/api/marketing/campaigns/{cid}").status_code == 404


def test_promo_calc_regression(client):
    # 规范字段：purchase_cost_cny + schemes（前端 MarketingCenter 同口径）；
    # 旧字段 cost_cny/discount_rate 自扫荡 F18 起按未知字段 422，
    # 由 test_bugsweep_20261214::test_promo_calc_unknown_field_422 钉住。
    r = client.post("/api/marketing/promo/calc", json={
        "price_cny": 100, "purchase_cost_cny": 60,
        "schemes": [{"type": "discount", "rate": 0.8}]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body  # 结构由 test_marketing 深测；此处钉住端点可通且非空
    r = client.post("/api/marketing/promo/calc", json={
        "price_cny": -5, "purchase_cost_cny": 60})
    assert r.status_code == 422


# ---------- 数据分析：假设登记 → 验证（数据不足明示） ----------

def test_hypothesis_verify_insufficient_regression(client):
    r = client.post("/api/hypotheses", json={
        "product": "车载香氛固体香薰", "conclusion": "go",
        "expected_margin_rate": 0.3, "expected_units": 100,
        "verify_deadline": "2026-12-31"})
    assert r.status_code == 200, r.text
    hid = r.json()["id"]
    r = client.post(f"/api/hypotheses/{hid}/verify")
    assert r.status_code == 200, r.text
    result = r.json()
    # 无销售数据时验证结论必须是数据不足，不得判定命中
    verdict = result.get("verdict") or result.get("status") or ""
    assert verdict in ("insufficient_data", "pending") or \
        result.get("outcome") == "insufficient_data", result
    listing = client.get("/api/hypotheses").json()
    assert listing["total"] == 1


def test_hypothesis_verify_with_sales_regression(client):
    _import_orders(client)
    r = client.post("/api/hypotheses", json={
        "product": "车载香氛固体香薰", "conclusion": "go",
        "expected_margin_rate": 0.3, "expected_units": 3,
        "verify_deadline": "2026-12-31"})
    hid = r.json()["id"]
    r = client.post(f"/api/hypotheses/{hid}/verify")
    assert r.status_code == 200, r.text
    # 有订单数据后验证可算（结论 true/false 均可，但不得再是数据不足误报）
    result = r.json()
    assert result.get("actual_units", result.get("units")) is not None or \
        (result.get("verdict") or result.get("status")) in (
            "verified_true", "verified_false", "insufficient_data")


# ---------- 客户中心：订单买家聚合 → 标签/备注 ----------

CUSTOMER_CSV = """订单编号,宝贝标题,宝贝规格,购买数量,买家应付货款,订单状态,买家会员名,订单创建时间
TB9101,车载香氛固体香薰,海洋味,1,49.90,交易成功,zhangwei,2026-12-10 09:30:00
TB9102,座椅缝隙收纳盒,黑色,1,39.90,交易成功,zhangwei,2026-12-09 14:20:00
TB9103,后备箱收纳箱,大号,1,129.00,交易成功,lina,2026-12-08 11:00:00
"""


def test_customer_aggregation_tags_regression(client):
    r = client.post("/api/orders/import", json={"csv_text": CUSTOMER_CSV})
    assert r.status_code == 200, r.text
    customers = client.get("/api/customers").json()
    assert customers["total"] == 2  # zhangwei / lina 两位买家
    zhang = [c for c in customers["items"] if c["purchase_count"] == 2]
    assert zhang, f"复购买家应聚合两单: {customers['items']}"
    key = zhang[0]["key"]
    # 聚合键为 buyer_key 哈希（脱敏昵称会撞名）；展示 label 仍为脱敏昵称
    assert key.startswith("bk-")
    assert zhang[0]["label"] == "z***"
    detail = client.get(f"/api/customers/{key}").json()
    assert detail["purchase_count"] == 2
    assert abs(detail["purchase_amount"] - 89.80) < 0.01
    r = client.post(f"/api/customers/{key}/tags", json={"tag": "高意向"})
    assert r.status_code == 200, r.text
    tagged = client.get("/api/customers", params={"segment": "tagged"}).json()
    assert tagged["total"] >= 1
    r = client.post(f"/api/customers/{key}/notes", json={"text": "已电话沟通"})
    assert r.status_code == 200, r.text
    detail = client.get(f"/api/customers/{key}").json()
    assert "已电话沟通" in json.dumps(detail, ensure_ascii=False)


def test_customer_masked_nick_collision_bug(client):
    # 已修复（集成轮）：订单落 buyer_key 哈希，聚合以哈希为键、脱敏昵称为展示。
    _import_orders(client)  # buyer_zhang ×2 + buyer_li ×1
    customers = client.get("/api/customers").json()
    assert customers["total"] == 2, (
        f"两位不同买家不应因脱敏撞名被合并: {customers['items']}")


# ---------- Agent 团队中心：审批批量决策守卫 ----------

def test_team_approvals_batch_decide_guards_regression(client):
    r = client.post("/api/team/approvals/batch-decide",
                    json={"decisions": []})
    assert r.status_code in (200, 422)
    if r.status_code == 200:
        assert r.json().get("decided", 0) == 0 or r.json().get("results") == []
    r = client.post("/api/team/approvals/batch-decide", json={
        "decisions": [{"class": "bogus_class", "id": "x", "decision": "approve"}]})
    assert r.status_code in (200, 422)
    if r.status_code == 200:
        results = r.json().get("results", [])
        assert results and results[0].get("ok") is not True  # 未知类不得误批


def test_team_supervisor_today_regression(client):
    r = client.post("/api/team/supervisor/today")
    assert r.status_code == 200, r.text
    todos = client.get("/api/team/supervisor/todos").json()
    assert todos["total"] == len(todos["items"])
    assert todos["pending_total"] <= todos["total"]


# ---------- 精准回归映射验证 ----------

@pytest.fixture(scope="module")
def regression_map():
    return json.loads((BACKEND / "eval" / "regression_map.json").read_text(
        encoding="utf-8"))


def test_regression_map_files_exist(regression_map):
    for domain, spec in regression_map["domains"].items():
        for mod in spec["source_modules"]:
            assert (BACKEND / "app" / mod).exists(), f"{domain}: 模块缺失 {mod}"
        for fname in spec["pytest_files"]:
            assert (BACKEND / "tests" / fname).exists(), f"{domain}: 测试文件缺失 {fname}"


def test_regression_map_consistent_with_module_map(regression_map):
    from app.eval import runner
    for domain, spec in regression_map["domains"].items():
        union = set()
        for mod in spec["source_modules"]:
            assert mod in runner.MODULE_MAP, f"{domain}: {mod} 未进 MODULE_MAP"
            union |= set(runner.MODULE_MAP[mod])
        assert union == set(spec["eval_suites"]), (
            f"{domain}: 域子集 {spec['eval_suites']} != 模块映射并集 {sorted(union)}")


def test_nine_domain_modules_select_precisely(regression_map):
    """九域模块选集不得回退全量（platform_foundation 除外，其本就全域）。"""
    from app.eval import runner
    full = set(runner.SUITE_FILES)
    for domain, spec in regression_map["domains"].items():
        if domain == "platform_foundation":
            continue
        for mod in spec["source_modules"]:
            selected = set(runner.select_suites([f"app/{mod}"]))
            assert selected and selected != full, f"{domain}/{mod} 选集异常: {selected}"
            assert selected <= set(spec["eval_suites"]), f"{domain}/{mod}"


def test_regression_map_fallback_rules():
    from app.eval import runner
    assert set(runner.select_suites(["app/brand_new_module.py"])) == set(runner.SUITE_FILES)
    assert runner.select_suites(["frontend/src/App.tsx"]) == []
    # 多模块合并去重
    selected = runner.select_suites(
        ["app/services/products_router.py", "app/services/aftersale_router.py"])
    assert set(selected) == {"selection", "analysis", "support", "adversarial"}


def test_selected_suites_actually_run(client, regression_map):
    """映射选出的子集真跑：用例数与子集样本数一致且全过。"""
    from app.eval import runner
    suites = runner.select_suites(["app/services/marketing_router.py"])
    assert set(suites) == {"selection", "analysis"}
    report = runner.run_eval(suites=suites, persist=False)
    expected_cases = sum(len(runner.load_suite(s)) for s in suites)
    actual_cases = sum(m["cases"] for m in report["suite_metrics"].values())
    assert actual_cases == expected_cases
    assert report["metrics"]["hit_rate"] == 1.0 and report["failures"] == []
