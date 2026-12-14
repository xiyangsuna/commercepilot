"""deep2-gap 验收测试：通知中心/导出中心/导入向导/店铺设置/备份/API 令牌/操作日志。

gap_router 由协调者注册进 main.py；本测试在导入期幂等补注册，
保证注册前后两种状态下测试都可运行。
"""
import csv
import io

import pytest


def _ensure_gap_router():
    from app.main import app
    paths = {getattr(r, "path", "") for r in app.routes}
    if "/api/gap/notifications" not in paths:
        from app.gap_router import router
        app.include_router(router)


_ensure_gap_router()


# ---- 通知中心 ----

def test_notifications_empty_state_is_honest(client):
    r = client.get("/api/gap/notifications")
    assert r.status_code == 200, r.text
    data = r.json()
    # 种子工单可能物化通知；空状态口径：有通知则计数一致，无则给诚实文案
    assert data["total"] == len(data["items"]) or data["total"] >= len(data["items"])
    assert data["unread_count"] >= 0
    if data["total"] == 0:
        assert data["notice"] and "暂无通知" in data["notice"]


def test_notifications_materialize_from_alert_and_read_flow(client):
    from app import db
    from app.services import alerts as alerts_svc
    alerts_svc.ensure_alerts_schema()
    c = db.conn()
    c.execute(
        "INSERT INTO alerts(rule_code,level,domain,title,detail,evidence_json,"
        "suggested_action,entity_ref,dedupe_key,status,created_at,updated_at) "
        "VALUES('low_stock','high','inventory','库存低水位：测试SKU','数量 0',"
        "'{}','补货','SKU-T','test-gap-1','open',"
        "'2026-12-14T00:00:00+00:00','2026-12-14T00:00:00+00:00')")
    c.commit()
    c.close()
    r = client.get("/api/gap/notifications")
    assert r.status_code == 200
    items = r.json()["items"]
    hit = [i for i in items if "测试SKU" in (i["title"] or "")]
    assert hit, items
    nid = hit[0]["id"]
    assert hit[0]["read"] is False
    before = client.get("/api/gap/notifications/unread-count").json()["unread_count"]
    r = client.post(f"/api/gap/notifications/{nid}/read")
    assert r.status_code == 200 and r.json()["changed"] is True
    after = client.get("/api/gap/notifications/unread-count").json()["unread_count"]
    assert after == before - 1
    # 重复标记不报错且不复活
    r = client.post(f"/api/gap/notifications/{nid}/read")
    assert r.status_code == 200 and r.json()["changed"] is False
    r = client.post("/api/gap/notifications/read-all")
    assert r.status_code == 200
    assert client.get("/api/gap/notifications/unread-count").json()["unread_count"] == 0


def test_notification_read_missing_422(client):
    r = client.post("/api/gap/notifications/999999/read")
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "validation_error"


# ---- 导出中心 ----

def test_export_orders_roundtrip_with_download_record(client):
    r = client.post("/api/gap/exports", json={"kind": "orders", "filters": {}})
    assert r.status_code == 200, r.text
    job = r.json()
    assert job["status"] == "done" and job["filename"].endswith(".csv")
    r = client.get(f"/api/gap/exports/{job['id']}/download")
    assert r.status_code == 200
    text = r.content.decode("utf-8-sig")
    rows = list(csv.reader(io.StringIO(text)))
    assert rows[0][0] == "渠道"
    assert len(rows) - 1 == job["row_count"]
    items = client.get("/api/gap/exports").json()["items"]
    mine = [i for i in items if i["id"] == job["id"]][0]
    assert mine["download_count"] == 1 and mine["downloaded_at"]
    assert "csv_text" not in mine  # 列表不回传文件体


def test_export_invalid_kind_422(client):
    r = client.post("/api/gap/exports", json={"kind": "nope"})
    assert r.status_code == 422


def test_export_download_missing_404(client):
    r = client.get("/api/gap/exports/exp-missing/download")
    assert r.status_code == 404


# ---- 导入向导 ----

PRODUCTS_CSV = (
    "商品名,售价,成本,渠道\n"
    "测试收纳盒,29.9,12,taobao\n"
    ",19.9,8,taobao\n"
    "坏价格商品,abc,8,taobao\n"
)


def test_import_preview_maps_and_reports_errors(client):
    r = client.post("/api/gap/imports/preview",
                    json={"target": "products", "csv_text": PRODUCTS_CSV})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["mapping"]["name"] == "商品名"
    assert data["mapping"]["price_cny"] == "售价"
    assert data["total_rows"] == 3
    assert data["valid_rows"] == 1 and data["invalid_rows"] == 2
    err_rows = {e["row"] for e in data["errors"]}
    assert err_rows == {3, 4}
    assert any("商品名" in e for e in data["errors"][0]["errors"])


def test_import_commit_only_valid_rows_and_batch_recorded(client):
    r = client.post("/api/gap/imports/commit",
                    json={"target": "products", "csv_text": PRODUCTS_CSV,
                          "filename": "test.csv"})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["committed_rows"] == 1 and data["invalid_rows"] == 2
    from app.services.products import list_products
    items = list_products(keyword="测试收纳盒")["items"]
    assert len(items) == 1
    batches = client.get("/api/gap/imports/batches").json()["items"]
    assert batches and batches[0]["id"] == data["batch_id"]
    assert batches[0]["committed_rows"] == 1


def test_import_commit_unmapped_required_422(client):
    r = client.post("/api/gap/imports/commit",
                    json={"target": "orders", "csv_text": "商品名\n某商品\n"})
    assert r.status_code == 422
    assert "未映射" in r.json()["error"]["message"]


def test_import_orders_commit(client):
    csv_text = ("订单号,商品名,数量,金额,渠道\n"
                "T20261214001,测试商品,2,59.8,taobao\n"
                "T20261214002,坏单,0,10,taobao\n")
    r = client.post("/api/gap/imports/commit",
                    json={"target": "orders", "csv_text": csv_text})
    assert r.status_code == 200, r.text
    assert r.json()["committed_rows"] == 1
    from app.services.orders import list_orders
    items = list_orders(q="T20261214001")["items"]
    assert len(items) == 1


# ---- 店铺设置 ----

def test_settings_defaults_marked_and_update(client):
    r = client.get("/api/gap/settings")
    assert r.status_code == 200
    data = r.json()
    assert data["settings"]["timezone"] == "Asia/Shanghai"
    assert data["is_default"]["timezone"] is True
    assert data["notice"] and "默认值" in data["notice"]
    r = client.put("/api/gap/settings",
                   json={"shop_name": "测试店铺", "timezone": "Asia/Tokyo",
                         "currency": "JPY", "default_channel": "douyin"})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["settings"]["shop_name"] == "测试店铺"
    assert data["is_default"]["timezone"] is False


def test_settings_invalid_timezone_422(client):
    r = client.put("/api/gap/settings", json={"timezone": "Mars/Olympus"})
    assert r.status_code == 422


def test_settings_put_forbidden_for_operator(operator_client):
    r = operator_client.put("/api/gap/settings", json={"shop_name": "x"})
    assert r.status_code == 403
    r = operator_client.get("/api/gap/settings")
    assert r.status_code == 200


# ---- API 令牌 ----

def test_token_lifecycle_hash_only_and_masked(client):
    r = client.post("/api/gap/tokens", json={"name": "ERP 对接"})
    assert r.status_code == 200, r.text
    created = r.json()
    token = created["token"]
    assert token.startswith("cp_")
    # 列表脱敏：不出现明文与哈希
    items = client.get("/api/gap/tokens").json()["items"]
    assert items and token not in str(items)
    assert items[0]["masked"].endswith("••••••••")
    assert "token_hash" not in items[0]
    # DB 只存哈希
    from app import db
    c = db.conn()
    row = c.execute("SELECT token_hash FROM gap_api_tokens WHERE id=?",
                    (created["id"],)).fetchone()
    c.close()
    assert row["token_hash"] != token and len(row["token_hash"]) == 64
    # 校验有效 → 吊销 → 校验失败
    r = client.post("/api/gap/tokens/verify", json={"token": token})
    assert r.json()["valid"] is True
    r = client.delete(f"/api/gap/tokens/{created['id']}")
    assert r.status_code == 200 and r.json()["status"] == "revoked"
    r = client.post("/api/gap/tokens/verify", json={"token": token})
    assert r.json()["valid"] is False and "吊销" in r.json()["reason"]


def test_token_verify_garbage(client):
    r = client.post("/api/gap/tokens/verify", json={"token": "cp_nope"})
    assert r.json()["valid"] is False


# ---- 备份恢复 ----

def test_backup_create_list_and_restore_guard(client):
    r = client.post("/api/gap/backups")
    assert r.status_code == 200, r.text
    rec = r.json()
    items = client.get("/api/gap/backups").json()["items"]
    assert any(i["filename"] == rec["filename"] for i in items)
    # 确认文件名不一致 → 拒绝且数据不变
    r = client.post("/api/gap/backups/restore",
                    json={"filename": rec["filename"],
                          "confirm_filename": "wrong.db"})
    assert r.status_code == 422
    assert "不一致" in r.json()["error"]["message"]
    # 一致 → 恢复成功并留存 pre_restore
    r = client.post("/api/gap/backups/restore",
                    json={"filename": rec["filename"],
                          "confirm_filename": rec["filename"]})
    assert r.status_code == 200, r.text
    assert r.json()["restored"] == rec["filename"]


def test_backup_forbidden_for_operator(operator_client):
    assert operator_client.get("/api/gap/backups").status_code == 403
    assert operator_client.post("/api/gap/backups").status_code == 403


# ---- 操作日志 ----

def test_activity_timeline_for_order(client):
    from app.services.orders import create_order, change_status
    order = create_order({"order_no": "ACT-001", "product_name": "时间线商品",
                          "platform": "taobao", "quantity": 1, "amount": 10})
    oid = order["id"]
    change_status(oid, "shipped", note="测试发货")
    r = client.get("/api/gap/activity",
                   params={"target_type": "order", "target_id": str(oid)})
    assert r.status_code == 200, r.text
    items = r.json()["items"]
    labels = [i["action_label"] for i in items]
    assert any("shipped" in l for l in labels), labels
    assert all(i["at"] and i["source"] for i in items)


def test_activity_empty_state_honest(client):
    r = client.get("/api/gap/activity",
                   params={"target_type": "product", "target_id": "no-such"})
    assert r.status_code == 200
    data = r.json()
    assert data["total"] == 0 and "暂无操作记录" in data["notice"]


def test_activity_invalid_target_422(client):
    r = client.get("/api/gap/activity", params={"target_type": "nope"})
    assert r.status_code == 422


# ---- 接入状态与鉴权 ----

def test_integrations_status_needs_key_explicit(client):
    r = client.get("/api/gap/integrations/status")
    assert r.status_code == 200
    data = r.json()
    assert data["total"] > 0
    needs = [i for i in data["items"] if i["needs_key"]]
    assert data["needs_key_count"] == len(needs)
    assert all(i["config_entry"] for i in data["items"])


def test_gap_endpoints_require_login(anon_client):
    for path in ("/api/gap/notifications", "/api/gap/exports",
                 "/api/gap/settings", "/api/gap/activity"):
        r = anon_client.get(path)
        assert r.status_code == 401, (path, r.text)
