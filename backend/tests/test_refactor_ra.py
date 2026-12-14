"""R-A 真实感重构：商品+订单商家工作流（批量发货/详情富化/分页筛选/导出）。"""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("COMMERCEPILOT_DB_PATH", str(tmp_path / "ra.db"))
    monkeypatch.setenv("COMMERCEPILOT_CHECKPOINT_PATH", str(tmp_path / "c.db"))
    monkeypatch.setenv("SHOPME_OFFLINE", "1")
    from app import db
    db.init_db()
    app = FastAPI()
    from app.services.orders_router import router as orders_router
    from app.services.products_router import router as products_router
    app.include_router(orders_router)
    app.include_router(products_router)
    with TestClient(app) as c:
        yield c


def _order(env, no, status="pending_ship", amount=100.0, **kw):
    body = {"order_no": no, "platform": "taobao", "product_name": "座椅缝隙收纳盒",
            "quantity": 2, "amount": amount, "status": status,
            "province": "浙江", "city": "杭州", **kw}
    r = env.post("/api/orders", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def _product(env, name="座椅缝隙收纳盒", price=50.0, **kw):
    body = {"name": name, "platform": "taobao", "price_cny": price,
            "cost_cny": 20, "category": "汽车用品", **kw}
    r = env.post("/api/products", json=body)
    assert r.status_code == 200, r.text
    return r.json()["product"]


# ---------------- 批量发货 ----------------

def test_batch_ship_all_success(env):
    a = _order(env, "RA1")
    b = _order(env, "RA2")
    r = env.post("/api/orders/batch-ship", json={
        "order_ids": [a["id"], b["id"]], "carrier": "中通快递",
        "tracking_map": {str(a["id"]): "ZT001", str(b["id"]): "ZT002"}})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["success_count"] == 2 and data["failed_count"] == 0
    detail = env.get(f"/api/orders/{a['id']}").json()
    assert detail["status"] == "shipped"
    assert detail["logistics"]["latest"]["tracking_no"] == "ZT001"
    assert any(e["type"] == "shipped" for e in detail["operation_log"])


def test_batch_ship_partial_failure(env):
    a = _order(env, "RA3")
    shipped = _order(env, "RA4", status="shipped")
    r = env.post("/api/orders/batch-ship", json={
        "order_ids": [a["id"], shipped["id"], 99999], "carrier": "圆通速递",
        "tracking_no": "YT100"})
    data = r.json()
    assert data["success_count"] == 1 and data["failed_count"] == 2
    by_id = {x["order_id"]: x for x in data["results"]}
    assert by_id[a["id"]]["ok"] is True
    assert "仅待发货" in by_id[shipped["id"]]["error"]
    assert by_id[99999]["error"] == "订单不存在"
    # 成功单不回滚
    assert env.get(f"/api/orders/{a['id']}").json()["status"] == "shipped"


def test_batch_ship_missing_tracking_not_fabricated(env):
    a = _order(env, "RA5")
    r = env.post("/api/orders/batch-ship", json={
        "order_ids": [a["id"]], "carrier": "申通快递"})
    data = r.json()
    assert data["success_count"] == 1
    assert data["results"][0]["note"] == "单号待补"
    detail = env.get(f"/api/orders/{a['id']}").json()
    assert detail["logistics"]["latest"]["tracking_no"] == ""


def test_batch_ship_empty_and_missing_carrier(env):
    a = _order(env, "RA6")
    r = env.post("/api/orders/batch-ship", json={"order_ids": []})
    assert r.status_code == 422
    r = env.post("/api/orders/batch-ship", json={"order_ids": [a["id"]]})
    data = r.json()
    assert data["failed_count"] == 1
    assert "物流公司不能为空" in data["results"][0]["error"]


# ---------------- 详情富化 ----------------

def test_order_detail_enrichment(env):
    o = _order(env, "RA7", goods_amount=90.0, freight_amount=10.0)
    env.post(f"/api/orders/{o['id']}/ship",
             json={"carrier": "中通快递", "tracking_no": "ZT777"})
    env.post(f"/api/orders/{o['id']}/notes",
             json={"text": "买家催发货，已优先处理", "author": "商家"})
    d = env.get(f"/api/orders/{o['id']}").json()
    assert d["items"][0]["unit_price"] == 45.0
    assert d["items"][0]["line_amount"] == 90.0
    bd = d["amount_breakdown"]
    assert bd["goods_amount"] == 90.0 and bd["freight_amount"] == 10.0
    assert bd["discount_amount"] is None and bd["missing"] == ["优惠"]
    assert bd["paid_amount"] == 100.0
    assert d["logistics"]["latest"]["carrier"] == "中通快递"
    assert d["after_sales"]["tickets"] == []
    types = [e["type"] for e in d["operation_log"]]
    assert types[0] == "created"
    assert "shipped" in types and "note" in types
    note = next(e for e in d["operation_log"] if e["type"] == "note")
    assert note["internal"] is True and note["actor"] == "商家"
    assert d["payment_status_label"] == "已付款"
    assert d["fulfillment_status_label"] == "已发货"


def test_order_detail_missing_breakdown(env):
    o = _order(env, "RA8")
    d = env.get(f"/api/orders/{o['id']}").json()
    assert d["amount_breakdown"]["missing"] == ["商品金额", "运费", "优惠"]
    assert d["items"][0]["unit_price"] is None
    assert d["logistics"]["latest"] is None
    assert d["ship_hours_left"] is not None  # 待发货倒计时


def test_order_note_validation(env):
    o = _order(env, "RA9")
    r = env.post(f"/api/orders/{o['id']}/notes", json={"text": "  "})
    assert r.status_code == 422
    r = env.post("/api/orders/424242/notes", json={"text": "x"})
    assert r.status_code == 404


# ---------------- 分页筛选排序与视图 ----------------

def test_orders_pagination_search_sort_views(env):
    _order(env, "RA10", amount=30.0)
    _order(env, "RA11", amount=90.0)
    _order(env, "RA12", amount=60.0, status="pending_pay")
    _order(env, "RA13", amount=10.0, status="completed")
    r = env.get("/api/orders", params={
        "page": 1, "page_size": 2, "sort": "amount_desc"}).json()
    assert r["total"] == 4 and r["total_pages"] == 2
    assert [o["amount"] for o in r["items"]] == [90.0, 60.0]
    views = {v["key"]: v["count"] for v in r["views"]}
    assert views["pending_pay"] == 1
    assert views["pending_ship"] == 2
    assert views["pending_review"] == 1
    r2 = env.get("/api/orders", params={"q": "RA11"}).json()
    assert r2["total"] == 1 and r2["items"][0]["order_no"] == "RA11"
    r3 = env.get("/api/orders", params={"view": "pending_pay"}).json()
    assert r3["total"] == 1
    assert r3["items"][0]["payment_status_label"] == "待付款"


def test_orders_batch_archive(env):
    a = _order(env, "RA14")
    r = env.post("/api/orders/batch-archive",
                 json={"order_ids": [a["id"], 99999], "archived": True}).json()
    assert r["success_count"] == 1 and r["failed_count"] == 1
    assert env.get("/api/orders").json()["total"] == 0
    archived = env.get("/api/orders", params={"view": "archived"}).json()
    assert archived["total"] == 1


def test_orders_export_download(env):
    _order(env, "RA15")
    _order(env, "RA16", status="shipped")
    ex = env.post("/api/orders/export", json={"view": "pending_ship"}).json()
    assert ex["row_count"] == 1
    hist = env.get("/api/orders/export/history").json()
    assert hist["total"] == 1
    dl = env.get(f"/api/orders/export/{ex['id']}/download")
    assert dl.status_code == 200
    assert "RA15" in dl.text and "RA16" not in dl.text


# ---------------- 商品 ----------------

def test_products_pagination_sort_views(env):
    _product(env, "商品甲", price=30)
    _product(env, "商品乙", price=90)
    _product(env, "商品丙", price=60, status="off_sale")
    r = env.get("/api/products", params={
        "page": 1, "page_size": 2, "sort": "price_desc"}).json()
    assert r["total"] == 3 and r["total_pages"] == 2
    assert [p["price_cny"] for p in r["items"]] == [90, 60]
    views = {v["key"]: v["count"] for v in r["views"]}
    assert views["on_sale"] == 2 and views["off_sale"] == 1
    r2 = env.get("/api/products", params={"q": "乙"}).json()
    assert r2["total"] == 1


def test_products_batch_status_and_price(env):
    a = _product(env, "批量甲", price=40)
    b = _product(env, "批量乙", price=40)
    r = env.post("/api/products/batch-status", json={
        "product_ids": [a["id"], "missing-id"], "status": "off_sale"}).json()
    assert r["success_count"] == 1 and r["failed_count"] == 1
    assert env.get(f"/api/products/{a['id']}").json()["status"] == "off_sale"
    r2 = env.post("/api/products/batch-price", json={"items": [
        {"product_id": a["id"], "price_cny": 45},
        {"product_id": b["id"], "price_cny": 0}]}).json()
    assert r2["success_count"] == 1 and r2["failed_count"] == 1
    d = env.get(f"/api/products/{a['id']}").json()
    assert d["price_cny"] == 45
    assert any(h["new_price"] == 45 for h in d["price_history"])
    types = [e["type"] for e in d["operation_log"]]
    assert "batch_status" in types and "batch_price" in types


def test_product_readiness_sellable_and_missing(env):
    _order(env, "RA17", quantity=30)  # 近30日销量 30（同名商品）
    p = _product(env, "座椅缝隙收纳盒", price=50, stock=60)
    d = env.get(f"/api/products/{p['id']}").json()
    assert d["sales_30d"] == 30
    assert d["sellable_days"] == 60.0
    checks = {c["key"]: c["passed"] for c in d["readiness"]["checks"]}
    assert checks == {"title": True, "image": False, "category": True,
                      "price": True, "stock": True}
    assert d["missing_fields"] == ["图片未填"]
    p2 = _product(env, "无库存商品", price=10)
    d2 = env.get(f"/api/products/{p2['id']}").json()
    assert d2["stock"] is None and d2["sellable_days"] is None
    assert "库存未维护" in d2["missing_fields"]


def test_product_edit_stock_and_note(env):
    p = _product(env, "编辑商品", price=20)
    r = env.put(f"/api/products/{p['id']}", json={
        "name": "编辑商品（新）", "stock": 120, "image_url": "https://x/y.jpg",
        "status": "off_sale"})
    assert r.status_code == 200, r.text
    env.post(f"/api/products/{p['id']}/notes", json={"text": "下周补图"})
    d = env.get(f"/api/products/{p['id']}").json()
    assert d["stock"] == 120 and d["name"] == "编辑商品（新）"
    assert d["readiness"]["ready"] is True
    types = [e["type"] for e in d["operation_log"]]
    assert "status_changed" in types and "note" in types
    r2 = env.put(f"/api/products/{p['id']}", json={"stock": -1})
    assert r2.status_code == 422


def test_products_export_and_price_history(env):
    p = _product(env, "导出商品", price=33)
    env.put(f"/api/products/{p['id']}", json={"price_cny": 36})
    hist = env.get("/api/products/price-history").json()
    assert hist["total"] >= 2
    assert hist["items"][0]["product_name"] == "导出商品"
    ex = env.post("/api/products/export", json={"view": "on_sale"}).json()
    assert ex["row_count"] == 1
    dl = env.get(f"/api/products/export/{ex['id']}/download")
    assert dl.status_code == 200 and "导出商品" in dl.text
