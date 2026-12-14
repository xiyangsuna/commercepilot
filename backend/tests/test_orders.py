"""交易中心订单管理（domain-orders）：导入/去重/流转/发货/复盘桥接。"""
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
    from app.services.orders_router import router
    from app.services.review_router import router as review_router
    app.include_router(router)
    app.include_router(review_router)
    with TestClient(app) as c:
        yield c


TAOBAO_CSV = """订单编号,宝贝标题,宝贝规格,购买数量,买家应付货款,订单状态,买家会员名,订单创建时间
TB1001,车载香氛固体香薰,海洋味,2,99.80,等待卖家发货,buyer_zhang,2026-12-10 09:30:00
TB1002,座椅缝隙收纳盒,黑色,1,39.90,卖家已发货,buyer_li,2026-12-09 14:20:00
TB1003,后备箱收纳箱,大号,1,129.00,交易成功,buyer_wang,2026-12-05 20:00:00
TB1004,车载香氛固体香薰,柠檬味,1,49.90,退款成功,buyer_zhao,2026-12-08 11:00:00
TB1005,坏行商品,无,1,abc,等待卖家发货,buyer_bad,2026-12-10 10:00:00
"""

PDD_CSV = """订单号,商品,规格,商品数量,订单金额,订单状态,买家,成交时间
PDD2001,车内清洁湿巾套装,80抽x3,1,25.90,待发货,pdd_user1,2026-12-11 08:00:00
PDD2002,座椅背收纳袋,灰色,2,59.80,已发货,pdd_user2,2026-12-10 16:00:00
PDD2003,车载香氛固体香薰,海洋味,1,49.90,退款中,pdd_user3,2026-12-09 12:00:00
"""

DOUYIN_CSV = """订单号,商品名称,规格,购买数量,订单金额,订单状态,买家昵称,下单时间
DY3001,车载香氛固体香薰,海洋味,3,149.70,待发货,抖音买家甲,2026-12-12 21:00:00
DY3002,座椅缝隙收纳盒,黑色,1,39.90,已取消,抖音买家乙,2026-12-11 19:00:00
DY3003,神秘商品,无,1,10.00,未知状态文案,抖音买家丙,2026-12-11 19:30:00
"""


def _import(env, csv_text, **kw):
    r = env.post("/api/orders/import", json={"csv_text": csv_text, **kw})
    assert r.status_code == 200, r.text
    return r.json()


def test_taobao_import_detect_and_map(env):
    rep = _import(env, TAOBAO_CSV)
    assert rep["platform"] == "taobao"
    assert rep["total_rows"] == 5
    assert rep["created"] == 4
    assert len(rep["failed"]) == 1 and "金额" in rep["failed"][0]["reason"]
    assert rep["batch_id"]
    items = env.get("/api/orders").json()["items"]
    by_no = {i["order_no"]: i for i in items}
    assert by_no["TB1001"]["status"] == "pending_ship"
    assert by_no["TB1002"]["status"] == "shipped"
    assert by_no["TB1003"]["status"] == "completed"
    assert by_no["TB1004"]["status"] == "refunded"
    assert by_no["TB1001"]["sku"] == "海洋味"
    assert by_no["TB1001"]["source"] == "import"
    assert by_no["TB1001"]["import_batch_id"] == rep["batch_id"]
    # 买家昵称默认脱敏
    assert by_no["TB1001"]["buyer_nick"] == "b***"
    assert by_no["TB1001"]["buyer_masked"] is True


def test_pinduoduo_and_douyin_import(env):
    rep = _import(env, PDD_CSV)
    assert rep["platform"] == "pinduoduo" and rep["created"] == 3
    rep2 = _import(env, DOUYIN_CSV)
    assert rep2["platform"] == "douyin" and rep2["created"] == 2
    assert len(rep2["failed"]) == 1 and "状态" in rep2["failed"][0]["reason"]
    body = env.get("/api/orders").json()
    assert body["summary"]["order_count"] == 5
    assert body["summary"]["by_status"]["pending_ship"] == 2
    assert body["summary"]["by_status"]["cancelled"] == 1
    assert body["summary"]["by_status"]["refunding"] == 1


def test_reimport_updates_status_and_conflict(env):
    _import(env, TAOBAO_CSV)
    updated_csv = """订单编号,宝贝标题,购买数量,买家应付货款,订单状态,买家会员名,订单创建时间
TB1001,车载香氛固体香薰,2,99.80,卖家已发货,buyer_zhang,2026-12-10 09:30:00
TB1002,座椅缝隙收纳盒,1,45.00,卖家已发货,buyer_li,2026-12-09 14:20:00
TB1003,后备箱收纳箱,1,129.00,等待卖家发货,buyer_wang,2026-12-05 20:00:00
"""
    rep = _import(env, updated_csv)
    assert rep["created"] == 0
    assert rep["updated"] == 1  # TB1001 待发货->已发货
    assert rep["unchanged"] == 2
    types = {(c["order_no"], c["type"]) for c in rep["conflicts"]}
    assert ("TB1002", "amount") in types
    assert ("TB1003", "status") in types  # 已完成->待发货回退冲突
    items = {i["order_no"]: i for i in env.get("/api/orders").json()["items"]}
    assert items["TB1001"]["status"] == "shipped"
    assert items["TB1002"]["amount"] == 39.90  # 冲突不覆盖
    assert items["TB1003"]["status"] == "completed"


def test_sales_bridge_and_no_double_count(env):
    rep = _import(env, TAOBAO_CSV)
    assert rep["sales_bridge"]["inserted"] == 4
    summary = env.get("/api/sales/summary").json()
    assert summary["record_count"] == 4
    assert summary["total_amount"] == pytest.approx(99.80 + 39.90 + 129.00 + 49.90)
    # 已退款订单桥接计入退款金额
    assert summary["total_refund"] == pytest.approx(49.90)
    _import(env, TAOBAO_CSV)
    summary2 = env.get("/api/sales/summary").json()
    assert summary2["record_count"] == 4
    assert summary2["total_amount"] == summary["total_amount"]
    # 既有 sales CSV 导入口径不受影响
    r = env.post("/api/sales/import", json={
        "csv_text": "订单号,订单创建时间,宝贝标题,购买数量,实付金额\nS9,2026-12-01,手工销售行,1,10\n"})
    assert r.json()["imported"] == 1
    assert env.get("/api/sales/summary").json()["record_count"] == 5


def test_manual_create_and_duplicate(env):
    r = env.post("/api/orders", json={
        "order_no": "M1", "platform": "manual", "product_name": "手工订单商品",
        "quantity": 1, "amount": 88.0, "buyer_nick": "walkin"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["source"] == "manual" and body["status"] == "pending_ship"
    assert body["buyer_nick"] == "w***"
    r2 = env.post("/api/orders", json={
        "order_no": "M1", "platform": "manual", "product_name": "重复",
        "quantity": 1, "amount": 1.0})
    assert r2.status_code == 409
    r3 = env.post("/api/orders", json={
        "order_no": "", "product_name": "x", "amount": 1.0})
    assert r3.status_code == 422


def test_status_transition_validation_and_log(env):
    _import(env, TAOBAO_CSV)
    items = {i["order_no"]: i for i in env.get("/api/orders").json()["items"]}
    done_id = items["TB1003"]["id"]
    r = env.put(f"/api/orders/{done_id}/status", json={"status": "pending_ship"})
    assert r.status_code == 409
    assert "非法状态流转" in r.json()["detail"]
    pending_id = items["TB1001"]["id"]
    r = env.put(f"/api/orders/{pending_id}/status",
                json={"status": "已发货", "note": "手工改状态"})
    assert r.status_code == 200
    detail = env.get(f"/api/orders/{pending_id}").json()
    assert detail["status"] == "shipped"
    assert len(detail["status_log"]) == 2
    assert detail["status_log"][-1]["from_status"] == "pending_ship"
    assert detail["status_log"][-1]["note"] == "手工改状态"
    assert env.get("/api/orders/99999").status_code == 404


def test_ship_registration(env):
    _import(env, PDD_CSV)
    items = {i["order_no"]: i for i in env.get("/api/orders").json()["items"]}
    oid = items["PDD2001"]["id"]
    r = env.post(f"/api/orders/{oid}/ship",
                 json={"carrier": "中通快递", "tracking_no": "ZT123456"})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "shipped"
    detail = env.get(f"/api/orders/{oid}").json()
    assert len(detail["shipments"]) == 1
    assert detail["shipments"][0]["carrier"] == "中通快递"
    assert detail["shipments"][0]["quantity"] == 1
    ships = env.get("/api/orders/shipments").json()
    assert ships["total"] == 1
    # 非待发货不可再登记
    r2 = env.post(f"/api/orders/{oid}/ship",
                  json={"carrier": "中通快递", "tracking_no": "ZT999"})
    assert r2.status_code == 409
    # 缺单号拒绝
    r3 = env.post(f"/api/orders/{items['PDD2003']['id']}/ship",
                  json={"carrier": "中通快递", "tracking_no": ""})
    assert r3.status_code == 422


def test_list_filters(env):
    _import(env, TAOBAO_CSV)
    _import(env, PDD_CSV)
    body = env.get("/api/orders", params={"status": "pending_ship"}).json()
    assert body["total"] == 2
    assert all(i["status"] == "pending_ship" for i in body["items"])
    body = env.get("/api/orders", params={"platform": "pinduoduo"}).json()
    assert body["total"] == 3
    body = env.get("/api/orders", params={"keyword": "TB100"}).json()
    assert body["total"] == 4
    body = env.get("/api/orders", params={
        "date_from": "2026-12-10", "date_to": "2026-12-10"}).json()
    assert body["total"] == 2  # TB1001 + PDD2002
    assert body["summary"]["total_amount"] == pytest.approx(99.80 + 59.80)


def test_adapters_needs_config(env):
    body = env.get("/api/orders/adapters").json()
    assert len(body["items"]) == 4
    assert all(i["status"] == "needs_config" for i in body["items"])
    assert all(i["access_path"] for i in body["items"])
    assert "导出表导入" in body["note"]


def test_unrecognized_platform_report(env):
    rep = _import(env, "foo,bar\n1,2\n")
    assert rep["created"] == 0
    assert rep["failed"] and "无法识别" in rep["failed"][0]["reason"]


def test_reason_dictionary_and_tagging(env):
    body = env.get("/api/orders/reason-dictionary").json()
    labels = [i["label"] for i in body["items"]]
    assert labels == ["质量问题", "尺码不合", "与描述不符", "物流破损",
                      "买家改变主意", "价格原因", "其他"]
    _import(env, TAOBAO_CSV)
    items = {i["order_no"]: i for i in env.get("/api/orders").json()["items"]}
    refunded_id = items["TB1004"]["id"]
    r = env.put(f"/api/orders/{refunded_id}/reason",
                json={"reason_code": "quality"})
    assert r.status_code == 200, r.text
    assert r.json()["reason_label"] == "质量问题"
    # 非退款订单打标被拒
    r = env.put(f"/api/orders/{items['TB1001']['id']}/reason",
                json={"reason_code": "quality"})
    assert r.status_code == 409
    # 字典外原因被拒
    r = env.put(f"/api/orders/{refunded_id}/reason",
                json={"reason_code": "不存在的原因"})
    assert r.status_code == 422
    stats = env.get("/api/orders/reason-stats").json()
    assert stats["total_refund_orders"] == 1
    assert stats["distribution"][0]["reason_code"] == "quality"
    assert stats["distribution"][0]["share"] == 1.0
    assert stats["untagged"]["count"] == 0
    # 字典新增与停用
    r = env.post("/api/orders/reason-dictionary", json={"label": "发错货"})
    assert r.status_code == 200
    code = r.json()["code"]
    r = env.put(f"/api/orders/reason-dictionary/{code}", json={"active": False})
    assert r.json()["active"] is False
    active_labels = [i["label"] for i in
                     env.get("/api/orders/reason-dictionary").json()["items"]]
    assert "发错货" not in active_labels


def test_settlement_import_and_channel_summary(env):
    csv_text = """订单号,商品名称,购买数量,订单金额,订单状态,买家昵称,下单时间,结算金额,结算状态,收货省份,收货城市
DY9001,车载香氛固体香薰,1,49.90,已完成,买家甲,2026-12-12 10:00:00,47.40,已结算,浙江省,杭州市
DY9002,座椅缝隙收纳盒,1,39.90,待发货,买家乙,2026-12-12 11:00:00,,未结算,浙江省,杭州市
"""
    rep = _import(env, csv_text)
    assert rep["platform"] == "douyin" and rep["created"] == 2
    body = env.get("/api/orders").json()
    by_no = {i["order_no"]: i for i in body["items"]}
    assert by_no["DY9001"]["settlement_amount"] == 47.40
    assert by_no["DY9001"]["settlement_status"] == "settled"
    assert by_no["DY9002"]["settlement_status"] == "unsettled"
    ch = body["summary"]["by_platform"][0]
    assert ch["platform"] == "douyin" and ch["order_count"] == 2
    assert ch["settlement_amount"] == pytest.approx(47.40)
    assert body["summary"]["settlement_amount"] == pytest.approx(47.40)


def test_anomaly_scan_and_ticket(env):
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)
    old = (now - timedelta(hours=100)).strftime("%Y-%m-%d %H:%M:%S")
    recent = (now - timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S")
    prior = (now - timedelta(days=10)).strftime("%Y-%m-%d %H:%M:%S")
    csv_text = f"""订单号,商品,商品数量,订单金额,订单状态,买家,成交时间,收货省份,收货城市
A1,超时商品,1,50.00,待发货,u1,{old},浙江省,杭州市
A2,地址缺失商品,1,30.00,待发货,u2,{recent},,
A3,退款商品一,1,20.00,退款成功,u3,{recent},浙江省,杭州市
A4,退款商品二,1,20.00,退款成功,u4,{recent},浙江省,杭州市
A5,正常商品,1,20.00,已完成,u5,{recent},浙江省,杭州市
A6,历史商品,1,20.00,已完成,u6,{prior},浙江省,杭州市
"""
    rep = _import(env, csv_text)
    assert rep["created"] == 6, rep
    r = env.post("/api/orders/anomaly-scan", json={"overdue_hours": 48})
    assert r.status_code == 200, r.text
    body = r.json()
    types = {a["type"] for a in body["anomalies"]}
    assert "overdue_ship" in types
    assert "address_anomaly" in types
    assert "refund_spike" in types
    overdue = next(a for a in body["anomalies"] if a["type"] == "overdue_ship")
    assert overdue["order_no"] == "A1"
    assert overdue["evidence"]["age_hours"] > 48
    assert overdue["suggestion"]
    spike = next(a for a in body["anomalies"] if a["type"] == "refund_spike")
    assert spike["evidence"]["recent"]["refunds"] == 2
    # 一键转工单
    r = env.post(f"/api/orders/{overdue['order_id']}/anomaly-ticket",
                 json={"anomaly_type": "overdue_ship"})
    assert r.status_code == 200, r.text
    assert r.json()["ticket_id"]
    from app import db
    ticket = db.get_ticket(r.json()["ticket_id"])
    assert ticket and "A1" in ticket["text"]


def test_refund_status_change_updates_bridge(env):
    _import(env, PDD_CSV)
    items = {i["order_no"]: i for i in env.get("/api/orders").json()["items"]}
    oid = items["PDD2003"]["id"]  # refunding
    r = env.put(f"/api/orders/{oid}/status", json={"status": "refunded"})
    assert r.status_code == 200
    summary = env.get("/api/sales/summary").json()
    assert summary["total_refund"] == pytest.approx(49.90)
