"""deep2-perf 性能优化回归测试：缓存失效、批量等价、索引匹配语义、延迟护栏。

口径：功能等价优先（优化前后结果一致），延迟只做宽松护栏防数量级回退；
真延迟数字见 backend/evidence/deep2-perf/（8001 临时实例实测）。
"""
import time
from datetime import datetime, timedelta, timezone


def _today(offset_days=0):
    return (datetime.now(timezone.utc) + timedelta(days=offset_days)).date().isoformat()


def test_merchant_config_cache_invalidation(client):
    from app.services import merchant_config as mc

    mc.upsert_config("taobao", "汽车用品", purchase_cost_cny=10, shipping_cny=3)
    r1 = mc.resolve("taobao", "汽车用品", "车载收纳盒")
    assert r1["config"] is not None and r1["config"]["purchase_cost_cny"] == 10
    # 更新后立即生效（缓存失效）
    mc.upsert_config("taobao", "汽车用品", purchase_cost_cny=12, shipping_cny=3)
    r2 = mc.resolve("taobao", "汽车用品", "车载收纳盒")
    assert r2["config"]["purchase_cost_cny"] == 12
    # 删除后立即缺失
    cid = r2["config"]["id"]
    assert mc.delete_config(cid)
    r3 = mc.resolve("taobao", "汽车用品", "车载收纳盒")
    assert r3["config"] is None


def test_campaign_batch_summaries_equal_single(client):
    from app.services import marketing as mkt
    from app.services import orders as orders_svc

    camps = []
    for i in range(3):
        camps.append(mkt.create_campaign(
            name=f"活动{i}", platform="taobao", start_date=_today(-10),
            end_date=_today(10), status="ongoing"))
    camps.append(mkt.create_campaign(
        name="拼多多活动", platform="pinduoduo", start_date=_today(-10),
        end_date=_today(10), status="ongoing"))
    for i in range(30):
        orders_svc.create_order({
            "order_no": f"PERF-{i:03d}", "platform": "taobao",
            "product_name": "车载收纳盒", "quantity": 1, "amount": 50 + i,
            "ordered_at": _today(-1), "status": "completed"})
    batch = mkt.campaign_effect_summaries(camps)
    for camp in camps:
        single = mkt.campaign_effect_summary(camp["id"])
        assert batch[camp["id"]] == single, camp["name"]


def test_campaign_list_latency_guard(client):
    """活动列表效果摘要不得回退到逐单查配置的数量级（原量级实测 20s）。"""
    from app.services import marketing as mkt
    from app.services import merchant_config as mc
    from app.services import orders as orders_svc

    mc.upsert_config("taobao", "*", purchase_cost_cny=10, shipping_cny=3)
    camps = [mkt.create_campaign(
        name=f"护栏活动{i}", platform="taobao", start_date=_today(-30),
        end_date=_today(30), status="ongoing") for i in range(10)]
    for i in range(300):
        orders_svc.create_order({
            "order_no": f"GUARD-{i:04d}", "platform": "taobao",
            "product_name": "车载收纳盒", "quantity": 2, "amount": 80,
            "ordered_at": _today(-2), "status": "completed"})
    t0 = time.perf_counter()
    out = mkt.campaign_effect_summaries(camps)
    elapsed = time.perf_counter() - t0
    assert len(out) == 10
    assert all(v["order_count"] == 300 for v in out.values())
    assert elapsed < 2.0, f"批量效果摘要耗时 {elapsed:.2f}s（护栏 2s）"


def test_sku_index_match_semantics(client):
    from app.services.inventory import _SkuIndex

    skus = [
        {"id": "1", "sku_code": "A-1", "product_name": "收纳盒"},
        {"id": "2", "sku_code": "B-2", "product_name": "车载收纳盒大号"},
        {"id": "3", "sku_code": "C-3", "product_name": "车载收纳盒"},
        {"id": "4", "sku_code": "D-4", "product_name": "车载收纳盒"},
    ]
    idx = _SkuIndex(skus)
    # 编码精确优先（忽略大小写）
    s, mt, amb = idx.match({"sku_code": "b-2", "product_name": "收纳盒"})
    assert (s["id"], mt, amb) == ("2", "sku_code", False)
    # 商品名精确：多命中 ambiguous，取首个
    s, mt, amb = idx.match({"sku_code": "", "product_name": "车载收纳盒"})
    assert (s["id"], mt, amb) == ("3", "product_exact", True)
    # 包含匹配：按名称长度降序取最长
    s, mt, amb = idx.match({"sku_code": "", "product_name": "车载收纳盒大号Pro"})
    assert (s["id"], mt) == ("2", "product_contains")
    # 无命中
    s, mt, amb = idx.match({"sku_code": "ZZZ", "product_name": "不存在的商品"})
    assert s is None and mt is None and amb is False


def test_orders_list_filters_preserved(client):
    from app.services import orders as orders_svc

    orders_svc.create_order({
        "order_no": "F-001", "platform": "taobao", "product_name": "收纳盒",
        "quantity": 1, "amount": 50, "ordered_at": _today(-1), "status": "completed"})
    orders_svc.create_order({
        "order_no": "F-002", "platform": "jd", "product_name": "香薰",
        "quantity": 1, "amount": 30, "ordered_at": _today(-20), "status": "refunded"})
    orders_svc.create_order({
        "order_no": "F-003", "platform": "taobao", "product_name": "香薰",
        "quantity": 1, "amount": 30, "ordered_at": _today(-20), "status": "completed"})

    by_platform = orders_svc.list_orders(platform="taobao", limit=0)
    assert {o["order_no"] for o in by_platform["items"]} == {"F-001", "F-003"}
    by_status = orders_svc.list_orders(status="refunded", limit=0)
    assert {o["order_no"] for o in by_status["items"]} == {"F-002"}
    by_date = orders_svc.list_orders(date_from=_today(-5), limit=0)
    assert {o["order_no"] for o in by_date["items"]} == {"F-001"}
    by_kw = orders_svc.list_orders(keyword="香薰", limit=0)
    assert {o["order_no"] for o in by_kw["items"]} == {"F-002", "F-003"}
    # 视图计数按全部口径
    views = {v["key"]: v["count"] for v in by_platform["views"]}
    assert views.get("all", by_platform["total"]) >= 2


def test_bootstrap_cache_hit(client):
    from app.main import _bootstrap_cache

    _bootstrap_cache.invalidate()
    r1 = client.get("/api/overview/bootstrap")
    assert r1.status_code == 200
    cached = _bootstrap_cache.get("all")
    assert cached is not None
    r2 = client.get("/api/overview/bootstrap")
    assert r2.status_code == 200
    assert r2.json()["summary"]["kpis"] == r1.json()["summary"]["kpis"]
    # 缓存命中时返回同一对象（未重算）
    assert _bootstrap_cache.get("all") is cached


def test_anomaly_ids_fast_path_equivalent(client):
    """轻量异常 ID 扫描与 anomaly_scan 详情版判定一致。"""
    from app.services import orders as orders_svc

    # 超时未发货 + 地址异常 + 近期退款激增样本
    orders_svc.create_order({
        "order_no": "A-001", "platform": "taobao", "product_name": "收纳盒",
        "quantity": 1, "amount": 50, "ordered_at": _today(-5),
        "status": "pending_ship", "province": "浙江", "city": "杭州"})
    orders_svc.create_order({
        "order_no": "A-002", "platform": "taobao", "product_name": "香薰",
        "quantity": 1, "amount": 30, "ordered_at": _today(-1),
        "status": "completed", "province": "", "city": ""})
    for i in range(4):
        orders_svc.create_order({
            "order_no": f"A-10{i}", "platform": "taobao", "product_name": "香薰",
            "quantity": 1, "amount": 30, "ordered_at": _today(-1),
            "status": "refunded", "province": "浙江", "city": "杭州"})
    scan = orders_svc.anomaly_scan()
    expected = set()
    for a in scan["anomalies"]:
        if a.get("order_id"):
            expected.add(a["order_id"])
        expected.update(a.get("order_ids") or [])
    assert orders_svc._anomaly_order_ids() == expected
    assert len(expected) >= 2


def test_schema_once_per_db(client):
    from app.services import perf_cache

    calls = []
    perf_cache.schema_once("test-marker", lambda: calls.append(1))
    perf_cache.schema_once("test-marker", lambda: calls.append(1))
    assert calls == [1]
