"""domain-orders 证据运行：三平台样本真实导入 + 去重/冲突 + 复盘桥接 + 异常巡检。

在临时 DB 上经真实 FastAPI 路由（orders_router + review_router）执行，
结果写入同目录 evidence-result.json。运行：
  cd backend && ../.venv/bin/python evidence/domain-orders/run_evidence.py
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
tmp = tempfile.mkdtemp(prefix="orders-evidence-")
os.environ["COMMERCEPILOT_DB_PATH"] = str(Path(tmp) / "evidence.db")
os.environ["COMMERCEPILOT_CHECKPOINT_PATH"] = str(Path(tmp) / "ckpt.db")
os.environ["SHOPME_OFFLINE"] = "1"

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import db  # noqa: E402

db.init_db()
app = FastAPI()
from app.services.orders_router import router as orders_router  # noqa: E402
from app.services.review_router import router as review_router  # noqa: E402

app.include_router(orders_router)
app.include_router(review_router)

result = {"run_at": datetime.now(timezone.utc).isoformat(), "imports": {}}

with TestClient(app) as c:
    for name in ("taobao", "pinduoduo", "douyin"):
        csv_text = (HERE / "samples" / f"{name}-export.csv").read_text(encoding="utf-8")
        rep = c.post("/api/orders/import", json={
            "csv_text": csv_text, "filename": f"{name}-export.csv"}).json()
        result["imports"][name] = rep

    # 重复导入淘宝（状态推进 + 金额冲突 + 状态回退冲突）
    reimport = """订单编号,宝贝标题,购买数量,买家应付货款,订单状态,买家会员名,订单创建时间
TB1001,车载香氛固体香薰,2,99.80,卖家已发货,buyer_zhang,2026-12-10 09:30:00
TB1002,座椅缝隙收纳盒,1,45.00,卖家已发货,buyer_li,2026-12-09 14:20:00
TB1003,后备箱收纳箱,1,129.00,等待卖家发货,buyer_wang,2026-12-05 20:00:00
"""
    result["reimport_taobao"] = c.post(
        "/api/orders/import", json={"csv_text": reimport}).json()

    result["orders_list"] = c.get("/api/orders").json()
    result["sales_summary_bridge"] = c.get("/api/sales/summary").json()
    result["review_report_ok"] = c.get("/api/review/report").status_code

    # 发货登记 + 退款打标
    items = {i["order_no"]: i for i in result["orders_list"]["items"]}
    ship = c.post(f"/api/orders/{items['PDD2001']['id']}/ship",
                  json={"carrier": "中通快递", "tracking_no": "ZT20261213001"})
    result["ship"] = {"status_code": ship.status_code,
                      "order_status": ship.json().get("status")}
    result["shipments"] = c.get("/api/orders/shipments").json()
    tag = c.put(f"/api/orders/{items['TB1004']['id']}/reason",
                json={"reason_code": "quality"})
    result["tag_reason"] = {"status_code": tag.status_code,
                            "reason_label": tag.json().get("reason_label")}
    result["reason_stats"] = c.get("/api/orders/reason-stats").json()

    # 异常巡检真实运行：补一单超时未发货 + 一单地址缺失后巡检
    now = datetime.now(timezone.utc)
    old = (now - timedelta(hours=120)).strftime("%Y-%m-%d %H:%M:%S")
    recent = (now - timedelta(hours=2)).strftime("%Y-%m-%d %H:%M:%S")
    c.post("/api/orders", json={
        "order_no": "EV-OLD-1", "platform": "manual",
        "product_name": "超时未发货证据单", "quantity": 1, "amount": 66.0,
        "ordered_at": old, "province": "浙江省", "city": "杭州市"})
    c.post("/api/orders", json={
        "order_no": "EV-ADDR-1", "platform": "manual",
        "product_name": "地址缺失证据单", "quantity": 1, "amount": 33.0,
        "ordered_at": recent})
    scan = c.post("/api/orders/anomaly-scan", json={"overdue_hours": 48}).json()
    result["anomaly_scan"] = scan
    overdue = next((a for a in scan["anomalies"]
                    if a["type"] == "overdue_ship" and a["order_no"] == "EV-OLD-1"),
                   None)
    if overdue:
        ticket = c.post(f"/api/orders/{overdue['order_id']}/anomaly-ticket",
                        json={"anomaly_type": "overdue_ship"})
        result["anomaly_ticket"] = {"status_code": ticket.status_code,
                                    **ticket.json()}

    result["adapters"] = c.get("/api/orders/adapters").json()

out = HERE / "evidence-result.json"
out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

print("== 三平台导入 ==")
for name, rep in result["imports"].items():
    print(f"{name}: 平台={rep['platform_label']} 总行={rep['total_rows']} "
          f"新建={rep['created']} 更新={rep['updated']} 冲突={len(rep['conflicts'])} "
          f"失败={len(rep['failed'])} 桥接新增={rep['sales_bridge']['inserted']}")
rep = result["reimport_taobao"]
print(f"淘宝复导: 新建={rep['created']} 更新={rep['updated']} 无变化={rep['unchanged']} "
      f"冲突={[(x['order_no'], x['type']) for x in rep['conflicts']]}")
s = result["sales_summary_bridge"]
print(f"复盘桥接: sales 记录={s['record_count']} 金额={s['total_amount']} 退款={s['total_refund']}")
print(f"订单汇总: {result['orders_list']['summary']}")
print(f"发货登记: {result['ship']} 发货记录数={result['shipments']['total']}")
print(f"原因打标: {result['tag_reason']} 分布={result['reason_stats']['distribution']}")
scan = result["anomaly_scan"]
print(f"异常巡检: 扫描={scan['total_orders_scanned']} 异常={scan['summary']}")
for a in scan["anomalies"]:
    print(f"  - {a['type_label']} {a['order_no']} 口径={a['basis']}")
print(f"异常转工单: {result.get('anomaly_ticket')}")
print(f"证据已写: {out}")
