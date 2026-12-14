"""库存履约+客户中心证据链：SKU 导入→低库存预警→扣减演练→补货预测→
采购到货→客户聚合样本。

口径明示：全部样本为演练导入数据（库存 CSV、样本订单/发货/工单均由
本脚本在临时库中构造），用于验证链路而非真实经营数据。运行：
    cd backend && ../.venv/bin/python evidence/domain-inventory-customers/run_evidence.py
"""
import json
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parents[1]
sys.path.insert(0, str(BACKEND))

tmp = tempfile.mkdtemp(prefix="cp-inv-evidence-")
os.environ["COMMERCEPILOT_DB_PATH"] = str(Path(tmp) / "evidence.db")
os.environ["COMMERCEPILOT_CHECKPOINT_PATH"] = str(Path(tmp) / "ckpt.db")
os.environ["SHOPME_OFFLINE"] = "1"

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import db  # noqa: E402

db.init_db()
app = FastAPI()
from app.services.inventory_router import router  # noqa: E402

app.include_router(router)

INV_CSV = """SKU编码,商品名称,规格,库存数量,预警阈值,仓库,渠道
CAR-001,车载香氛固体香薰,海洋香,3,5,余杭仓A1,taobao
CAR-002,座椅缝隙收纳盒,黑色,40,10,余杭仓A2,
CAR-003,后备箱收纳箱,大号,8,8,余杭仓B1,pinduoduo
CAR-004,坏行商品,,不是数字,5,,
"""

results = {"口径": "演练导入样本（临时库构造），非真实经营数据", "steps": {}}

with TestClient(app) as c:
    # 1) SKU 导入（含坏行与去重）
    rep = c.post("/api/inventory/import", json={"csv_text": INV_CSV}).json()
    rep2 = c.post("/api/inventory/import", json={"csv_text": INV_CSV}).json()
    results["steps"]["01_sku_import"] = {"first": rep, "reimport_dedupe": rep2}

    # 2) 低库存预警
    results["steps"]["02_low_stock_alerts"] = c.get("/api/inventory/alerts").json()

    # 3) 订单未就绪时：发货视图/预测诚实明示
    results["steps"]["03a_shipments_not_ready"] = c.get("/api/inventory/shipments").json()
    results["steps"]["03b_forecast_missing_orders"] = c.get("/api/inventory/forecast").json()

    # 4) 构造样本订单域（演练）：orders + shipments + 工单
    from app.services.orders import ensure_orders_schema

    ensure_orders_schema()
    now = datetime.now(timezone.utc)
    conn = db.conn()
    orders = [
        ("taobao", "E-1001", "车载香氛固体香薰", "CAR-001", 20, 999.0, "小明买家",
         (now - timedelta(days=5)).isoformat(), "completed"),
        ("taobao", "E-1002", "车载香氛固体香薰", "CAR-001", 10, 499.0, "小明买家",
         (now - timedelta(days=2)).isoformat(), "shipped"),
        ("pinduoduo", "E-1003", "座椅缝隙收纳盒", "CAR-002", 6, 149.0, "阿花",
         (now - timedelta(days=3)).isoformat(), "completed"),
        ("taobao", "E-1004", "车载香氛固体香薰", "CAR-001", 100, 4990.0, "退款客",
         (now - timedelta(days=1)).isoformat(), "refunded"),
    ]
    order_ids = {}
    for r in orders:
        cur = conn.execute(
            "INSERT INTO orders(platform,order_no,product_name,sku,quantity,amount,"
            "buyer_nick,ordered_at,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (*r, now.isoformat(), now.isoformat()))
        order_ids[r[1]] = cur.lastrowid
    conn.execute(
        "INSERT INTO shipments(order_id,platform,order_no,product_name,sku,quantity,"
        "carrier,tracking_no,shipped_at,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
        (order_ids["E-1002"], "taobao", "E-1002", "车载香氛固体香薰", "CAR-001", 2,
         "顺丰", "SF-E1002", (now - timedelta(days=1)).isoformat(), now.isoformat()))
    conn.execute(
        "INSERT INTO shipments(order_id,platform,order_no,product_name,sku,quantity,"
        "carrier,tracking_no,shipped_at,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
        (order_ids["E-1003"], "pinduoduo", "E-1003", "座椅缝隙收纳盒豪华版", "", 1,
         "中通", "ZT-E1003", (now - timedelta(days=2)).isoformat(), now.isoformat()))
    conn.commit()
    conn.close()

    tickets = [
        ("TKT-E1", "阿花", "E-1003", "我要投诉，包裹太慢了"),
        ("TKT-E2", "阿花", None, "我要退款"),
        ("TKT-E3", "阿花", None, "退货怎么处理"),
        ("TKT-E4", None, "E-1001", "包裹到哪了"),
        ("TKT-E5", "咨询客", None, "这个有货吗多少钱"),
        ("TKT-E6", "咨询客", None, "规格有哪些"),
        ("TKT-E7", "咨询客", None, "有优惠吗"),
    ]
    for tid, buyer, oid, text in tickets:
        t = {"id": tid, "text": text, "category": "order_status",
             "status": "pending_approval", "order_id": oid,
             "created_at": (now - timedelta(hours=5)).isoformat(),
             "is_demo": False}
        if buyer:
            t["buyer_nick"] = buyer
        if "投诉" in text:
            t["category"] = "complaint"
        if "退款" in text or "退货" in text:
            t["category"] = "return"
        db.save_ticket(t)
    results["steps"]["04_sample_orders_domain"] = {
        "orders": [o[1] for o in orders], "shipments": ["SF-E1002", "ZT-E1003"],
        "tickets": [t[0] for t in tickets]}

    # 5) 发货视图 + 手动扣减（含幂等复跑）
    results["steps"]["05a_shipments_view"] = c.get("/api/inventory/shipments").json()
    results["steps"]["05b_deduct"] = c.post("/api/inventory/deduct-by-order", json={}).json()
    results["steps"]["05c_deduct_rerun_idempotent"] = c.post(
        "/api/inventory/deduct-by-order", json={}).json()
    inv_after = c.get("/api/inventory").json()
    results["steps"]["05d_inventory_after_deduct"] = {
        i["sku_code"]: i["quantity"] for i in inv_after["items"]}

    # 6) 补货预测（真实预测运行，样本订单演练口径）
    fc = c.get("/api/inventory/forecast?days=30&lead_time_days=7&review_days=7").json()
    results["steps"]["06_forecast"] = fc

    # 7) 一键采购草稿 → 下单 → 到货入库
    sup = c.post("/api/inventory/suppliers", json={
        "name": "义乌香氛厂", "contact": "张三 13800000000",
        "categories": "汽车香氛", "payment_terms": "月结30天"}).json()
    car1 = next(i for i in inv_after["items"] if i["sku_code"] == "CAR-001")
    po = c.post("/api/inventory/forecast/purchase-draft", json={
        "sku_id": car1["id"], "supplier_id": sup["id"], "unit_price": 12.5}).json()
    ordered = c.put(f"/api/inventory/purchases/{po['id']}",
                    json={"status": "ordered"}).json()
    received = c.post(f"/api/inventory/purchases/{po['id']}/receive").json()
    inv_final = c.get("/api/inventory").json()
    logs = c.get(f"/api/inventory/{car1['id']}/logs").json()
    results["steps"]["07_purchase_flow"] = {
        "supplier": sup, "draft": po, "ordered_status": ordered["status"],
        "received_status": received["status"],
        "car001_quantity_final": next(
            i["quantity"] for i in inv_final["items"] if i["sku_code"] == "CAR-001"),
        "car001_log_types": [x["change_type"] for x in logs["items"]]}

    # 8) 客户聚合样本（含风险标注）
    results["steps"]["08a_customers"] = c.get("/api/customers").json()
    results["steps"]["08b_customer_detail_ahua"] = c.get("/api/customers/阿花").json()
    results["steps"]["08c_customer_detail_xiaoming"] = c.get("/api/customers/小明买家").json()

    # 9) 渠道筛选
    results["steps"]["09_channel_filter_taobao"] = [
        i["sku_code"] for i in c.get("/api/inventory?channel=taobao").json()["items"]]

out = HERE / "evidence.json"
out.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")

s = results["steps"]
summary = f"""# 库存履约+客户中心 证据摘要

口径：{results['口径']}。证据脚本 `run_evidence.py` 在临时库构造演练样本并全链路运行，原始结果见 `evidence.json`。

## 链路结果
- SKU 导入：首次导入新建 {s['01_sku_import']['first']['imported']}、失败 {len(s['01_sku_import']['first']['failed'])} 行（坏行明示行号）；重导入去重 {s['01_sku_import']['reimport_dedupe']['deduped']} 行、零新增。
- 低库存预警：{s['02_low_stock_alerts']['total']} 个 SKU 入选（{', '.join(i['sku_code'] for i in s['02_low_stock_alerts']['items'])}）。
- 订单未就绪明示：发货视图 ready={s['03a_shipments_not_ready']['ready']}，预测 ready={s['03b_forecast_missing_orders']['ready']} 且列出缺失数据，不编造数字。
- 发货扣减：扣减 {len(s['05b_deduct']['deducted'])} 行、未扣减 {len(s['05b_deduct']['unmatched'])} 行；复跑已扣减跳过 {len(s['05c_deduct_rerun_idempotent']['already_deducted'])} 行（幂等）；扣减后库存 {s['05d_inventory_after_deduct']}。
- 补货预测（样本订单演练）：窗口订单 {s['06_forecast'].get('order_count_window')} 单；CAR-001 销量 {next(i['sales_qty_window'] for i in s['06_forecast']['items'] if i['sku_code']=='CAR-001')}、日均 {next(i['daily_avg'] for i in s['06_forecast']['items'] if i['sku_code']=='CAR-001')}、周转 {next(i['turnover_days'] for i in s['06_forecast']['items'] if i['sku_code']=='CAR-001')} 天、安全库存 {next(i['safety_stock'] for i in s['06_forecast']['items'] if i['sku_code']=='CAR-001')}、建议补货 {next(i['suggested_reorder_qty'] for i in s['06_forecast']['items'] if i['sku_code']=='CAR-001')} 件。
- 采购闭环：预测草稿 {s['07_purchase_flow']['draft']['quantity']} 件 → 已下单 → 已到货入库，CAR-001 最终库存 {s['07_purchase_flow']['car001_quantity_final']}，流水类型 {s['07_purchase_flow']['car001_log_types']}。
- 客户聚合：共 {s['08a_customers']['total']} 位客户；阿花风险等级 {s['08b_customer_detail_ahua']['risk_level']}（{', '.join(f['label'] for f in s['08b_customer_detail_ahua']['risk_flags'])}）；小明买家购买 {s['08c_customer_detail_xiaoming']['purchase_count']} 次、金额 ¥{s['08c_customer_detail_xiaoming']['purchase_amount']}。
- 渠道筛选（taobao，含通用）：{s['09_channel_filter_taobao']}。
"""
(HERE / "summary.md").write_text(summary, encoding="utf-8")
print(summary)
print(f"evidence written: {out}")
