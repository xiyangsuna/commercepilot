"""库存履约 + 客户中心域：台账/导入/预警/扣减/发货视图/客户聚合。

订单域以手工建表模拟（orders/shipments），验证防御式读取在订单表
不存在与存在两种状态下都成立。
"""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("COMMERCEPILOT_DB_PATH", str(tmp_path / "t.db"))
    monkeypatch.setenv("COMMERCEPILOT_CHECKPOINT_PATH", str(tmp_path / "c.db"))
    monkeypatch.setenv("SHOPME_OFFLINE", "1")
    from app import db
    db.init_db()
    app = FastAPI()
    from app.services.inventory_router import router
    app.include_router(router)
    with TestClient(app) as c:
        yield c


INV_CSV = """SKU编码,商品名称,规格,库存数量,预警阈值,仓库
CAR-001,车载香氛固体香薰,海洋香,3,5,余杭仓A1
CAR-002,座椅缝隙收纳盒,黑色,40,10,余杭仓A2
CAR-003,后备箱收纳箱,大号,8,8,余杭仓B1
CAR-004,坏行商品,,不是数字,5,
"""


def _make_orders_domain():
    """模拟订单域：建 orders + shipments 表并写入样本。"""
    from app import db
    c = db.conn()
    c.executescript("""
    CREATE TABLE IF NOT EXISTS orders(
        id TEXT PRIMARY KEY, buyer_nick TEXT, total_amount REAL,
        status TEXT, created_at TEXT, product_name TEXT,
        sku_code TEXT, quantity INTEGER);
    CREATE TABLE IF NOT EXISTS shipments(
        id TEXT PRIMARY KEY, order_id TEXT, carrier TEXT,
        tracking_no TEXT, shipped_at TEXT, product_name TEXT,
        sku_code TEXT, quantity INTEGER);
    """)
    c.execute("INSERT INTO orders VALUES(?,?,?,?,?,?,?,?)",
              ("ORD-1", "小明买家", 129.9, "shipped", "2026-12-10T10:00:00+00:00",
               "车载香氛固体香薰", "CAR-001", 2))
    c.execute("INSERT INTO orders VALUES(?,?,?,?,?,?,?,?)",
              ("ORD-2", "小明买家", 74.5, "shipped", "2026-12-12T09:00:00+00:00",
               "座椅缝隙收纳盒", "CAR-002", 1))
    c.execute("INSERT INTO orders VALUES(?,?,?,?,?,?,?,?)",
              ("ORD-3", "阿花", 59.9, "pending", "2026-12-12T11:00:00+00:00",
               "后备箱收纳箱", "CAR-003", 1))
    c.execute("INSERT INTO shipments VALUES(?,?,?,?,?,?,?,?)",
              ("SHP-1", "ORD-1", "顺丰", "SF1001", "2026-12-10T15:00:00+00:00",
               "车载香氛固体香薰", "CAR-001", 2))
    c.execute("INSERT INTO shipments VALUES(?,?,?,?,?,?,?,?)",
              ("SHP-2", "ORD-2", "中通", "ZT2002", "2026-12-12T16:00:00+00:00",
               "座椅缝隙收纳盒豪华版", "", 1))
    c.execute("INSERT INTO shipments VALUES(?,?,?,?,?,?,?,?)",
              ("SHP-3", "ORD-9", "圆通", "YT3003", "2026-12-12T17:00:00+00:00",
               "不存在的商品", "NOPE-1", 5))
    c.commit()
    c.close()


def _make_ticket(tid, buyer=None, order_id=None, is_demo=False,
                 created="2026-12-12T08:00:00+00:00", text="咨询一下发货进度"):
    from app import db
    t = {"id": tid, "text": text, "category": "order_status",
         "status": "pending_approval", "order_id": order_id,
         "created_at": created, "is_demo": is_demo}
    if buyer:
        t["buyer_nick"] = buyer
    db.save_ticket(t)
    return t


# ---------------- 库存台账 ----------------

def test_create_and_update_sku_with_logs(env):
    r = env.post("/api/inventory", json={
        "sku_code": "CAR-001", "product_name": "车载香氛固体香薰",
        "spec": "海洋香", "quantity": 3, "alert_threshold": 5,
        "warehouse": "余杭仓A1"})
    assert r.status_code == 200, r.text
    sku = r.json()
    assert sku["low_stock"] is True
    assert sku["shortage_to_threshold"] == 2

    r2 = env.put(f"/api/inventory/{sku['id']}", json={"quantity": 20})
    assert r2.status_code == 200
    assert r2.json()["quantity"] == 20
    assert r2.json()["low_stock"] is False

    logs = env.get(f"/api/inventory/{sku['id']}/logs").json()
    assert logs["total"] == 2
    types = [x["change_type"] for x in logs["items"]]
    assert types == ["update", "create"]
    upd = logs["items"][0]
    assert upd["qty_before"] == 3 and upd["qty_after"] == 20 and upd["qty_delta"] == 17


def test_create_duplicate_sku_conflict(env):
    body = {"sku_code": "CAR-001", "product_name": "车载香氛", "quantity": 1}
    assert env.post("/api/inventory", json=body).status_code == 200
    r = env.post("/api/inventory", json=body)
    assert r.status_code == 409
    assert "已存在" in r.json()["detail"]


def test_update_unknown_sku_404(env):
    r = env.put("/api/inventory/sku-nope", json={"quantity": 1})
    assert r.status_code == 404


def test_inventory_csv_import_mapping_dedupe_and_bad_row(env):
    rep = env.post("/api/inventory/import", json={"csv_text": INV_CSV}).json()
    assert rep["total_rows"] == 4
    assert rep["imported"] == 3
    assert len(rep["failed"]) == 1 and rep["failed"][0]["line"] == 5
    assert rep["fields_mapped"]["sku_code"] == "SKU编码"
    assert rep["fields_mapped"]["alert_threshold"] == "预警阈值"

    rep2 = env.post("/api/inventory/import", json={"csv_text": INV_CSV}).json()
    assert rep2["imported"] == 0 and rep2["updated"] == 0
    assert rep2["deduped"] == 3
    assert env.get("/api/inventory").json()["total"] == 3

    changed = INV_CSV.replace("CAR-001,车载香氛固体香薰,海洋香,3,5",
                              "CAR-001,车载香氛固体香薰,海洋香,9,5")
    rep3 = env.post("/api/inventory/import", json={"csv_text": changed}).json()
    assert rep3["updated"] == 1
    items = env.get("/api/inventory").json()["items"]
    car1 = next(i for i in items if i["sku_code"] == "CAR-001")
    assert car1["quantity"] == 9


def test_import_missing_required_column(env):
    rep = env.post("/api/inventory/import",
                   json={"csv_text": "a,b\n1,2\n"}).json()
    assert rep["imported"] == 0
    assert "缺少必填列映射" in rep["failed"][0]["reason"]


def test_low_stock_alerts(env):
    env.post("/api/inventory/import", json={"csv_text": INV_CSV})
    alerts = env.get("/api/inventory/alerts").json()
    codes = [i["sku_code"] for i in alerts["items"]]
    assert codes == ["CAR-001", "CAR-003"]  # 3<=5、8<=8；40>10 不入选
    assert alerts["total"] == 2
    low = env.get("/api/inventory?low_only=true").json()
    assert low["total"] == 2 and low["low_stock_count"] == 2


# ---------------- 发货视图与扣减（订单未就绪） ----------------

def test_shipments_not_ready_without_orders(env):
    view = env.get("/api/inventory/shipments").json()
    assert view["ready"] is False
    assert view["items"] == []
    assert "订单模块未就绪" in view["notice"]


def test_deduct_not_ready_without_orders(env):
    env.post("/api/inventory/import", json={"csv_text": INV_CSV})
    r = env.post("/api/inventory/deduct-by-order", json={}).json()
    assert r["ready"] is False
    assert r["deducted"] == []
    assert "订单模块未就绪" in r["notice"]
    assert env.get("/api/inventory").json()["total_quantity"] == 51


def test_deduct_manual_items_matching_and_idempotent(env):
    env.post("/api/inventory/import", json={"csv_text": INV_CSV})
    payload = {"items": [
        {"sku_code": "car-001", "quantity": 2, "order_id": "DRILL-1",
         "shipment_id": "DRILL-S1"},
        {"product_name": "座椅缝隙收纳盒豪华版", "quantity": 3,
         "order_id": "DRILL-1", "shipment_id": "DRILL-S1"},
        {"product_name": "不存在的商品", "quantity": 1,
         "order_id": "DRILL-1", "shipment_id": "DRILL-S1"},
    ]}
    r = env.post("/api/inventory/deduct-by-order", json=payload).json()
    assert len(r["deducted"]) == 2
    assert len(r["unmatched"]) == 1
    assert "未匹配到 SKU" in r["unmatched"][0]["reason"]
    by_code = {d["sku_code_matched"]: d for d in r["deducted"]}
    assert by_code["CAR-001"]["match_type"] == "sku_code"
    assert by_code["CAR-001"]["quantity_after"] == 1
    assert by_code["CAR-002"]["match_type"] == "product_contains"
    assert by_code["CAR-002"]["quantity_after"] == 37

    r2 = env.post("/api/inventory/deduct-by-order", json=payload).json()
    assert r2["deducted"] == []
    assert len(r2["already_deducted"]) == 2
    items = env.get("/api/inventory").json()["items"]
    assert next(i for i in items if i["sku_code"] == "CAR-001")["quantity"] == 1


def test_deduct_shortage_floors_at_zero(env):
    env.post("/api/inventory/import", json={"csv_text": INV_CSV})
    r = env.post("/api/inventory/deduct-by-order", json={"items": [
        {"sku_code": "CAR-001", "quantity": 10, "shipment_id": "DRILL-S9"}]}).json()
    d = r["deducted"][0]
    assert d["deducted"] == 3 and d["shortage"] == 7 and d["quantity_after"] == 0
    logs = env.get(f"/api/inventory/{d['sku_id']}/logs").json()
    assert logs["items"][0]["change_type"] == "shipment_deduct"


def test_deduct_dry_run_does_not_change(env):
    env.post("/api/inventory/import", json={"csv_text": INV_CSV})
    r = env.post("/api/inventory/deduct-by-order", json={
        "dry_run": True,
        "items": [{"sku_code": "CAR-002", "quantity": 5,
                   "shipment_id": "DRILL-DRY"}]}).json()
    assert r["deducted"][0]["quantity_after"] == 35
    items = env.get("/api/inventory").json()["items"]
    assert next(i for i in items if i["sku_code"] == "CAR-002")["quantity"] == 40


# ---------------- 发货视图与扣减（订单就绪） ----------------

def test_shipments_and_deduct_with_orders_domain(env):
    env.post("/api/inventory/import", json={"csv_text": INV_CSV})
    _make_orders_domain()
    view = env.get("/api/inventory/shipments").json()
    assert view["ready"] is True
    assert view["total"] == 3
    first = view["items"][0]
    assert first["carrier"] == "圆通" and first["tracking_no"] == "YT3003"

    r = env.post("/api/inventory/deduct-by-order", json={}).json()
    assert r["ready"] is True
    assert len(r["deducted"]) == 2
    assert len(r["unmatched"]) == 1
    assert r["unmatched"][0]["order_id"] == "ORD-9"
    items = env.get("/api/inventory").json()["items"]
    assert next(i for i in items if i["sku_code"] == "CAR-001")["quantity"] == 1
    assert next(i for i in items if i["sku_code"] == "CAR-002")["quantity"] == 39


# ---------------- 客户聚合 ----------------

def test_customers_empty_state(env):
    data = env.get("/api/customers").json()
    assert data["items"] == [] and data["total"] == 0
    assert data["orders_ready"] is False
    assert "订单模块未就绪" in data["orders_notice"]
    assert "暂无客户档案" in data["notice"]


def test_customers_ticket_only_aggregation(env):
    _make_ticket("TKT-a1", buyer="小明买家",
                 created="2026-12-11T08:00:00+00:00")
    _make_ticket("TKT-a2", buyer="小明买家",
                 created="2026-12-12T09:30:00+00:00")
    _make_ticket("TKT-a3", buyer="阿花")
    _make_ticket("TKT-demo", buyer="演示客", is_demo=True)
    data = env.get("/api/customers").json()
    assert data["orders_ready"] is False
    assert data["demo_tickets_excluded"] == 1
    by_label = {i["label"]: i for i in data["items"]}
    assert set(by_label) == {"小明买家", "阿花"}
    xm = by_label["小明买家"]
    assert xm["consultation_count"] == 2 and xm["ticket_count"] == 2
    assert xm["purchase_count"] == 0
    assert xm["last_consultation_at"] == "2026-12-12T09:30:00+00:00"

    detail = env.get("/api/customers/小明买家").json()
    assert len(detail["tickets"]) == 2
    assert detail["orders"] == []


def test_customers_orders_and_tickets_merged(env):
    _make_orders_domain()
    _make_ticket("TKT-b1", order_id="ORD-1")  # 经订单关联到小明买家
    _make_ticket("TKT-b2", buyer="阿花", order_id="ORD-3")
    data = env.get("/api/customers").json()
    assert data["orders_ready"] is True
    by_label = {i["label"]: i for i in data["items"]}
    xm = by_label["小明买家"]
    assert xm["purchase_count"] == 2
    assert xm["purchase_amount"] == pytest.approx(204.4)
    assert xm["last_order_at"] == "2026-12-12T09:00:00+00:00"
    assert xm["consultation_count"] == 1
    ah = by_label["阿花"]
    assert ah["purchase_count"] == 1 and ah["consultation_count"] == 1

    detail = env.get("/api/customers/阿花").json()
    assert len(detail["orders"]) == 1
    assert detail["orders"][0]["id"] == "ORD-3"
    assert len(detail["tickets"]) == 1


def test_customer_detail_unknown_404(env):
    r = env.get("/api/customers/不存在的人")
    assert r.status_code == 404
    assert "客户不存在" in r.json()["detail"]


def test_unidentified_tickets_grouped(env):
    # 重构后口径：无联系人工单不形成客户档案，计入 unlinked_count 明示
    _make_ticket("TKT-u1")
    _make_ticket("TKT-u2")
    data = env.get("/api/customers").json()
    assert data["total"] == 0
    assert data["unlinked_count"] == 2
    assert "暂无客户档案" in data["notice"]


# ---------------- 渠道作用域 ----------------

def test_channel_scope_and_filter(env):
    env.post("/api/inventory", json={"sku_code": "TB-1", "product_name": "淘宝款香薰",
                                     "quantity": 5, "channel": "taobao"})
    env.post("/api/inventory", json={"sku_code": "UNI-1", "product_name": "通用收纳盒",
                                     "quantity": 5})
    env.post("/api/inventory", json={"sku_code": "TB-1", "product_name": "抖音款香薰",
                                     "quantity": 5, "channel": "douyin"})
    tb = env.get("/api/inventory?channel=taobao").json()
    assert {i["sku_code"] for i in tb["items"]} == {"TB-1", "UNI-1"}
    assert tb["channels"] == ["douyin", "taobao"]
    dy = env.get("/api/inventory?channel=douyin").json()
    assert {i["product_name"] for i in dy["items"]} == {"抖音款香薰", "通用收纳盒"}
    dup = env.post("/api/inventory", json={"sku_code": "TB-1",
                                           "product_name": "重复", "channel": "taobao"})
    assert dup.status_code == 409


# ---------------- 补货预测 ----------------

def _make_recent_orders():
    """近 30 天样本订单（演练）：CAR-001 卖 30 件、CAR-002 卖 6 件。"""
    from datetime import datetime, timedelta, timezone
    from app import db
    from app.services.orders import ensure_orders_schema
    ensure_orders_schema()
    now = datetime.now(timezone.utc)
    c = db.conn()
    rows = [
        ("taobao", "F-1", "车载香氛固体香薰", "CAR-001", 20, 999.0, "小明买家",
         (now - timedelta(days=5)).isoformat(), "completed"),
        ("taobao", "F-2", "车载香氛固体香薰", "CAR-001", 10, 499.0, "阿花",
         (now - timedelta(days=2)).isoformat(), "shipped"),
        ("pinduoduo", "F-3", "座椅缝隙收纳盒", "CAR-002", 6, 149.0, "小明买家",
         (now - timedelta(days=3)).isoformat(), "completed"),
        ("taobao", "F-4", "车载香氛固体香薰", "CAR-001", 100, 4990.0, "退款客",
         (now - timedelta(days=1)).isoformat(), "refunded"),
        ("taobao", "F-5", "未建档商品", "NOPE-9", 4, 40.0, "路人",
         (now - timedelta(days=1)).isoformat(), "completed"),
    ]
    for r in rows:
        c.execute("INSERT INTO orders(platform,order_no,product_name,sku,quantity,"
                  "amount,buyer_nick,ordered_at,status,created_at,updated_at)"
                  " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                  (*r, now.isoformat(), now.isoformat()))
    c.commit()
    c.close()


def test_forecast_missing_orders_explicit(env):
    env.post("/api/inventory/import", json={"csv_text": INV_CSV})
    fc = env.get("/api/inventory/forecast").json()
    assert fc["ready"] is False
    assert fc["items"] == []
    assert "缺订单数据，无法预测" in fc["notice"]
    assert fc["missing"] and "订单" in fc["missing"][0]


def test_forecast_turnover_and_reorder(env):
    env.post("/api/inventory/import", json={"csv_text": INV_CSV})
    _make_recent_orders()
    fc = env.get("/api/inventory/forecast?days=30&lead_time_days=7&review_days=7").json()
    assert fc["ready"] is True
    assert fc["order_count_window"] == 4  # 已退款单排除
    assert fc["unmatched_sales_lines"] == 1
    by_code = {i["sku_code"]: i for i in fc["items"]}
    car1 = by_code["CAR-001"]
    assert car1["sales_qty_window"] == 30
    assert car1["daily_avg"] == 1.0
    assert car1["turnover_days"] == 3.0
    assert car1["safety_stock"] == 7
    assert car1["suggested_reorder_qty"] == 11  # 目标 14 - 现有 3
    assert car1["status"] == "需补货"
    car2 = by_code["CAR-002"]
    assert car2["sales_qty_window"] == 6
    assert car2["status"] == "充足"
    assert by_code["CAR-003"]["status"] == "无销量"


def test_forecast_purchase_draft_one_click(env):
    env.post("/api/inventory/import", json={"csv_text": INV_CSV})
    _make_recent_orders()
    items = env.get("/api/inventory").json()["items"]
    car1 = next(i for i in items if i["sku_code"] == "CAR-001")
    sup = env.post("/api/inventory/suppliers", json={
        "name": "义乌香氛厂", "contact": "13800000000", "categories": "汽车香氛",
        "payment_terms": "月结30天"}).json()
    po = env.post("/api/inventory/forecast/purchase-draft", json={
        "sku_id": car1["id"], "supplier_id": sup["id"], "unit_price": 12.5}).json()
    assert po["status"] == "draft" and po["source"] == "forecast"
    assert po["quantity"] == 11
    assert po["total_amount"] == 137.5
    assert "补货预测生成" in po["note"]


# ---------------- 供应商与采购 ----------------

def test_supplier_crud_and_purchase_receive_stocks_in(env):
    env.post("/api/inventory/import", json={"csv_text": INV_CSV})
    sup = env.post("/api/inventory/suppliers", json={
        "name": "义乌香氛厂", "contact": "张三 13800000000",
        "categories": "汽车香氛", "payment_terms": "月结30天"}).json()
    assert sup["id"].startswith("sup-")
    lst = env.get("/api/inventory/suppliers").json()
    assert lst["total"] == 1

    items = env.get("/api/inventory").json()["items"]
    car1 = next(i for i in items if i["sku_code"] == "CAR-001")
    po = env.post("/api/inventory/purchases", json={
        "sku_id": car1["id"], "quantity": 50, "unit_price": 12.0,
        "supplier_id": sup["id"]}).json()
    assert po["status"] == "draft" and po["total_amount"] == 600.0

    bad = env.post(f"/api/inventory/purchases/{po['id']}/receive")
    assert bad.status_code == 409  # 草稿不可直接到货

    ordered = env.put(f"/api/inventory/purchases/{po['id']}",
                      json={"status": "ordered"}).json()
    assert ordered["status"] == "ordered" and ordered["ordered_at"]

    received = env.post(f"/api/inventory/purchases/{po['id']}/receive").json()
    assert received["status"] == "received" and received["stock_in_done"] == 1
    items2 = env.get("/api/inventory").json()["items"]
    assert next(i for i in items2 if i["sku_code"] == "CAR-001")["quantity"] == 53
    logs = env.get(f"/api/inventory/{car1['id']}/logs").json()
    assert logs["items"][0]["change_type"] == "purchase_receive"

    again = env.post(f"/api/inventory/purchases/{po['id']}/receive")
    assert again.status_code == 409  # 已到货不可重复入库

    upd = env.put(f"/api/inventory/suppliers/{sup['id']}",
                  json={"payment_terms": "货到付款"}).json()
    assert upd["payment_terms"] == "货到付款"
    removed = env.delete(f"/api/inventory/suppliers/{sup['id']}").json()
    assert removed["removed"] is True
    assert env.get("/api/inventory/suppliers").json()["total"] == 0


def test_purchase_order_requires_supplier(env):
    env.post("/api/inventory/import", json={"csv_text": INV_CSV})
    car1 = next(i for i in env.get("/api/inventory").json()["items"]
                if i["sku_code"] == "CAR-001")
    po = env.post("/api/inventory/purchases",
                  json={"sku_id": car1["id"], "quantity": 10}).json()
    r = env.put(f"/api/inventory/purchases/{po['id']}", json={"status": "ordered"})
    assert r.status_code == 422
    assert "供应商" in r.json()["detail"]


# ---------------- 客户风险标注 ----------------

def test_customer_risk_flags_with_basis(env):
    _make_orders_domain()
    # 阿花：投诉 + 两次退款咨询
    _make_ticket("TKT-r1", buyer="阿花", text="我要投诉，客服太差")
    _make_ticket("TKT-r2", buyer="阿花", text="我要退款")
    _make_ticket("TKT-r3", buyer="阿花", text="退货怎么处理")
    # 咨询客：3 次咨询未下单
    for i in range(3):
        _make_ticket(f"TKT-c{i}", buyer="咨询客", text="这个有货吗多少钱")
    data = env.get("/api/customers").json()
    by_label = {i["label"]: i for i in data["items"]}
    ah = by_label["阿花"]
    codes = {f["code"]: f for f in ah["risk_flags"]}
    assert codes["complaint"]["level"] == "中"
    assert "TKT-r1" in codes["complaint"]["basis"]
    assert codes["frequent_refund"]["level"] == "中"
    assert "2 次" in codes["frequent_refund"]["basis"]
    assert ah["risk_level"] == "中"
    consult = by_label["咨询客"]
    assert consult["risk_flags"][0]["code"] == "high_consult_no_order"
    assert "咨询 3 次" in consult["risk_flags"][0]["basis"]
    detail = env.get("/api/customers/阿花").json()
    assert detail["risk_level"] == "中"
    assert "规则标注" in detail["risk_rules"]
