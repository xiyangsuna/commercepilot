"""refactor-rb：库存/客户/营销真实商家工作流重构测试。

覆盖：客户详情聚合（档案/统计/时间线/标签备注）、未关联咨询队列、
活动效果回看（有/无订单两态、缺成本缺口）、库存分页筛选与数量分层、
盘点单、调拨单、批量阈值、导出历史。独立临时 DB（conftest client 夹具）。
"""
from datetime import datetime, timedelta, timezone


def _now(days_ago=0):
    return (datetime.now(timezone.utc) - timedelta(days=days_ago)).isoformat()


def _date(days_ago=0):
    return (datetime.now(timezone.utc) - timedelta(days=days_ago)).date().isoformat()


def _make_orders_schema():
    from app.services.orders import ensure_orders_schema
    ensure_orders_schema()


def _insert_order(order_no, buyer, amount, product="车载收纳盒", sku="SKU-A",
                  qty=1, status="completed", days_ago=1, platform="taobao"):
    from app import db
    _make_orders_schema()
    c = db.conn()
    c.execute(
        "INSERT INTO orders(platform,order_no,product_name,sku,quantity,amount,"
        "buyer_nick,ordered_at,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (platform, order_no, product, sku, qty, amount, buyer,
         _now(days_ago), status, _now(days_ago), _now(days_ago)))
    c.commit()
    c.close()


def _insert_ticket(tid, text="咨询一下发货时间", buyer=None, order_id=None,
                   category="order_status", days_ago=1):
    from app import db
    t = {"id": tid, "text": text, "category": category, "status": "pending",
         "order_id": order_id, "created_at": _now(days_ago), "is_demo": False}
    if buyer:
        t["buyer_nick"] = buyer
    db.save_ticket(t)


def _create_sku(client, code, qty=10, threshold=5, channel="", name="车载收纳盒"):
    r = client.post("/api/inventory", json={
        "sku_code": code, "product_name": name, "quantity": qty,
        "alert_threshold": threshold, "channel": channel})
    assert r.status_code == 200, r.text
    return r.json()


# ---------------------------------------------------------------- 客户

def test_customer_detail_aggregation(client):
    _insert_order("ORD-1", "买家小王", 200.0, days_ago=5)
    _insert_order("ORD-2", "买家小王", 300.0, days_ago=2)
    _insert_ticket("TKT-RB-1", buyer="买家小王", days_ago=3)

    r = client.get("/api/customers/买家小王")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["profile"]["label"] == "买家小王"
    assert set(d["profile"]["sources"]) == {"订单", "客服工单"}
    assert d["stats"]["purchase_count"] == 2
    assert d["stats"]["purchase_amount"] == 500.0
    assert d["stats"]["avg_order_amount"] == 250.0
    assert d["stats"]["last_purchase_at"] is not None
    assert len(d["orders"]) == 2
    assert len(d["tickets"]) == 1
    assert "repeat" in d["segments"]  # 购买 2 次 → 复购
    types = [e["type"] for e in d["timeline"]]
    assert types.count("order") == 2 and "ticket" in types


def test_customer_detail_404(client):
    r = client.get("/api/customers/不存在的人")
    assert r.status_code == 404


def test_customer_tags_notes_timeline(client):
    _insert_order("ORD-10", "标签客", 1500.0, days_ago=1)
    r = client.post("/api/customers/标签客/tags", json={"tag": "批发意向"})
    assert r.status_code == 200, r.text
    assert r.json()["tags"] == ["批发意向"]

    r = client.post("/api/customers/标签客/notes",
                    json={"text": "电话沟通偏好微信联系"})
    assert r.status_code == 200, r.text

    d = client.get("/api/customers/标签客").json()
    assert "high_value" in d["segments"]  # ≥¥1000
    assert "tagged" in d["segments"]
    assert d["tags"] == ["批发意向"]
    assert any(e["type"] == "note" for e in d["timeline"])

    r = client.delete("/api/customers/标签客/tags", params={"tag": "批发意向"})
    assert r.status_code == 200
    assert r.json()["tags"] == []


def test_unlinked_consultations_not_customers(client):
    _insert_ticket("TKT-UNLINK-1", buyer=None, order_id=None)
    _insert_order("ORD-20", "已识别买家", 99.0, days_ago=1)

    lst = client.get("/api/customers").json()
    labels = [i["label"] for i in lst["items"]]
    assert "已识别买家" in labels
    assert all("未标识" not in x for x in labels)
    assert lst["unlinked_count"] >= 1

    q = client.get("/api/customers/unlinked-consultations").json()
    ids = [i["ticket_id"] for i in q["items"]]
    assert "TKT-UNLINK-1" in ids
    item = next(i for i in q["items"] if i["ticket_id"] == "TKT-UNLINK-1")
    assert item["unlinked_reason"]


def test_customer_list_pagination_sort_segment(client):
    for i in range(5):
        _insert_order(f"ORD-P{i}", f"分页客{i}", 100.0 * (i + 1), days_ago=i)
    r = client.get("/api/customers",
                   params={"page": 2, "page_size": 2, "sort": "amount"}).json()
    assert r["total"] == 5 and r["total_pages"] == 3
    assert len(r["items"]) == 2
    amounts = [i["purchase_amount"] for i in r["items"]]
    assert amounts == sorted(amounts, reverse=True)
    assert r["segment_counts"]["all"] == 5

    r2 = client.get("/api/customers", params={"segment": "high_value"}).json()
    assert all(i["purchase_amount"] >= 1000 for i in r2["items"])


def test_customer_export_history(client):
    _insert_order("ORD-E1", "导出客", 120.0, days_ago=1)
    r = client.post("/api/customers/exports")
    assert r.status_code == 200, r.text
    rec = r.json()
    assert rec["rows"] >= 1 and rec["id"]
    hist = client.get("/api/customers/exports").json()
    assert hist["items"][0]["id"] == rec["id"]
    dl = client.get(rec["download_path"])
    assert dl.status_code == 200
    assert "客户标识" in dl.text and "导出客" in dl.text


# ---------------------------------------------------------------- 库存

def test_inventory_pagination_low_filter(client):
    for i in range(6):
        _create_sku(client, f"SKU-PG-{i}", qty=i, threshold=3)
    r = client.get("/api/inventory",
                   params={"page": 1, "page_size": 2}).json()
    assert r["total"] == 6 and r["total_pages"] == 3 and len(r["items"]) == 2

    low = client.get("/api/inventory",
                     params={"low_only": "true", "page_size": 100}).json()
    assert low["total"] == 4  # qty 0..3 ≤ 阈值 3
    assert all(i["low_stock"] for i in low["items"])
    assert low["low_stock_count"] == 4


def test_inventory_layers_and_sellable_days(client):
    sku = _create_sku(client, "SKU-A", qty=10, threshold=5)
    _insert_order("ORD-L1", "层客", 100.0, sku="SKU-A", qty=3,
                  status="pending_ship", days_ago=1)
    _insert_order("ORD-L2", "层客", 200.0, sku="SKU-A", qty=6,
                  status="completed", days_ago=2)
    # 在途采购：建供应商+采购单并流转到已下单（下单须指定供应商）
    sup = client.post("/api/inventory/suppliers",
                      json={"name": "测试供应商"}).json()
    po = client.post("/api/inventory/purchases",
                     json={"sku_id": sku["id"], "quantity": 5,
                           "supplier_id": sup["id"]}).json()
    r = client.put(f"/api/inventory/purchases/{po['id']}",
                   json={"status": "ordered"})
    assert r.status_code == 200, r.text

    item = client.get("/api/inventory", params={"q": "SKU-A"}).json()["items"][0]
    assert item["on_hand"] == 10
    assert item["committed"] == 3
    assert item["available"] == 7
    assert item["in_transit"] == 5
    # 近30日销量 = 3(待发货计入销量窗口? 待发货未排除) + 6 = 9 → 日均 0.3 → 可售 33.3 天
    assert item["sales_qty_30d"] == 9
    assert item["sellable_days"] == round(10 / 0.3, 1)

    detail = client.get(f"/api/inventory/{sku['id']}/detail").json()
    assert detail["turnover"]["ready"] is True
    assert detail["timeline"], "应含建档流水"
    assert detail["timeline"][0]["type_label"]


def test_inventory_no_sales_sellable_note(client):
    _create_sku(client, "SKU-NOSALE", qty=8, threshold=2)
    item = client.get("/api/inventory",
                      params={"q": "SKU-NOSALE"}).json()["items"][0]
    assert item["sellable_days"] is None
    assert "无销量数据" in item["sellable_note"]


def test_bulk_threshold(client):
    a = _create_sku(client, "SKU-B1", qty=5, threshold=1)
    b = _create_sku(client, "SKU-B2", qty=5, threshold=1)
    r = client.post("/api/inventory/bulk-threshold",
                    json={"sku_ids": [a["id"], b["id"], "sku-nope"],
                          "threshold": 9})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["updated"] == 2 and len(d["failed"]) == 1
    items = client.get("/api/inventory",
                       params={"page_size": 100}).json()["items"]
    assert all(i["alert_threshold"] == 9 for i in items
               if i["sku_code"] in ("SKU-B1", "SKU-B2"))


def test_stocktake_flow(client):
    sku = _create_sku(client, "SKU-ST", qty=10, threshold=2)
    st = client.post("/api/inventory/stocktakes", json={}).json()
    assert st["total_items"] == 1
    r = client.put(f"/api/inventory/stocktakes/{st['id']}/counted",
                   json={"sku_id": sku["id"], "counted_qty": 8})
    assert r.status_code == 200, r.text
    done = client.post(f"/api/inventory/stocktakes/{st['id']}/complete").json()
    assert done["summary"]["shortage_qty"] == 2
    assert done["summary"]["adjusted_skus"] == 1
    item = client.get("/api/inventory",
                      params={"q": "SKU-ST"}).json()["items"][0]
    assert item["quantity"] == 8
    logs = client.get(f"/api/inventory/{sku['id']}/logs").json()
    assert any(l["change_type"] == "stocktake_adjust" for l in logs["items"])
    # 重复完成被拒
    again = client.post(f"/api/inventory/stocktakes/{st['id']}/complete")
    assert again.status_code == 422


def test_transfer_flow(client):
    sku = _create_sku(client, "SKU-TR", qty=10, threshold=2, channel="taobao")
    r = client.post("/api/inventory/transfers",
                    json={"sku_id": sku["id"], "quantity": 4,
                          "to_channel": "douyin"})
    assert r.status_code == 200, r.text
    items = client.get("/api/inventory",
                       params={"q": "SKU-TR", "page_size": 100}).json()["items"]
    by_ch = {i["channel"]: i["quantity"] for i in items}
    assert by_ch["taobao"] == 6 and by_ch["douyin"] == 4
    lst = client.get("/api/inventory/transfers").json()
    assert lst["total"] == 1
    # 超库存调拨被拒
    over = client.post("/api/inventory/transfers",
                       json={"sku_id": sku["id"], "quantity": 99,
                             "to_channel": "douyin"})
    assert over.status_code == 422


def test_inventory_export_history(client):
    _create_sku(client, "SKU-EXP", qty=3, threshold=1)
    rec = client.post("/api/inventory/exports").json()
    assert rec["rows"] == 1
    dl = client.get(rec["download_path"])
    assert "SKU-EXP" in dl.text and "在手" in dl.text


# ---------------------------------------------------------------- 营销

def _create_campaign(client, name="双11大促", start=None, end=None, **kw):
    body = {"name": name, "platform": "taobao",
            "start_date": start or _date(3), "end_date": end or _date(0),
            "campaign_type": "major_sale", "status": "ongoing",
            "target_gmv_cny": 1000, "target_orders": 10}
    body.update(kw)
    r = client.post("/api/marketing/campaigns", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def test_campaign_effect_with_orders(client):
    camp = _create_campaign(client)
    _insert_order("ORD-M1", "活动客", 250.0, days_ago=1)
    _insert_order("ORD-M2", "活动客", 250.0, days_ago=2)
    _insert_order("ORD-M3", "活动客", 100.0, days_ago=1)
    # 成本配置：拿货价 20 + 运费 5
    from app.services import merchant_config
    merchant_config.upsert_config("taobao", "*", product_key="车载收纳盒",
                                  purchase_cost_cny=20, shipping_cny=5)
    # 方案：满200减30
    calc_in = {"price_cny": 250, "quantity": 1, "purchase_cost_cny": 20,
               "schemes": [{"type": "full_reduction", "threshold_cny": 200,
                            "amount_cny": 30}]}
    r = client.post("/api/marketing/promo/plans",
                    json={"name": "满200减30方案", "campaign_id": camp["id"],
                          "input": calc_in})
    assert r.status_code == 200, r.text

    eff = client.get(f"/api/marketing/campaigns/{camp['id']}/effect-review").json()
    assert eff["has_order_data"] is True
    assert eff["aggregates"]["order_count"] == 3
    assert eff["aggregates"]["sales_cny"] == 600.0
    # 两单实收250 → 250+30≥200 触发减30；100单不触发
    assert eff["discount"]["discount_cost_cny"] == 60.0
    assert eff["discount"]["triggered_orders"] == 2
    # 毛利：600 − (20+5)×3 = 525
    assert eff["gross"]["gross_profit_cny"] == 525.0
    assert eff["gross"]["margin_impact_cny"] == -60.0
    assert eff["attainment"]["gmv_rate"] == 0.6

    detail = client.get(f"/api/marketing/campaigns/{camp['id']}").json()
    assert detail["effect_review"]["aggregates"]["order_count"] == 3

    lst = client.get("/api/marketing/campaigns").json()
    row = next(i for i in lst["items"] if i["id"] == camp["id"])
    assert row["effect"]["sales_cny"] == 600.0
    assert lst["status_counts"]["ongoing"] >= 1


def test_campaign_effect_no_orders(client):
    camp = _create_campaign(client, name="无单活动", start=_date(30), end=_date(25))
    eff = client.get(f"/api/marketing/campaigns/{camp['id']}/effect-review").json()
    assert eff["has_order_data"] is False
    assert eff["aggregates"] is None
    assert "无订单" in eff["note"]


def test_campaign_effect_missing_cost(client):
    camp = _create_campaign(client, name="缺成本活动")
    _insert_order("ORD-NC1", "缺成本客", 199.0, product="无配置商品XYZ", days_ago=1)
    eff = client.get(f"/api/marketing/campaigns/{camp['id']}/effect-review").json()
    assert eff["has_order_data"] is True
    assert eff["gross"]["gross_profit_cny"] is None
    assert eff["gross"]["missing_products"][0]["product"] == "无配置商品XYZ"
    assert eff["discount"]["estimable"] is False


def test_campaign_list_search_pagination(client):
    _create_campaign(client, name="大促A")
    _create_campaign(client, name="日常B", campaign_type="regular")
    r = client.get("/api/marketing/campaigns",
                   params={"q": "大促", "page_size": 1}).json()
    assert r["total"] == 1
    assert all("大促" in i["name"] for i in r["items"])
    assert r["total_pages"] == 1
