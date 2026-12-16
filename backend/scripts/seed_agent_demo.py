"""Agent-first 核心演示种子数据（§13.3 演示脚本第 1 步）。

为两个可验收闭环准备**有明确来源的测试数据**，写入既有业务表
（orders / inventory_skus），复用既有服务路径
（services.orders.create_order、services.inventory.create_sku），
不另造数据通道。

来源与诚实标记（铁律：演示数据不冒充真实经营数据）：
- 每行 source = "agent_demo_seed_2026-12-15"（orders.create_order
  硬编码 source="manual"，本脚本在创建后对种子行做定向回填，
  raw_json 内同时写入 provenance/is_demo 标记）；
- order_no / sku_code 均带 DEMO- 前缀，商品名与买家昵称为虚构；
- 种子清单 JSON 明示 is_demo=true 与每行场景标签。

场景设计（数值经 services.orders.anomaly_scan 实测校验，见清单
expected_anomalies_measured）：
- 前周期（8–13 天前）6 单全部完成、0 退款 → 退款基线 0%；
- 近 7 天 14 单：超时未发货 3（120h 高严重度/72h/60h）、
  地址异常 2（市缺失/省="未知"）、退款 3（退款率 21.4% → 激增）、
  正常 6；
- 库存 4 SKU：缺货 1（与 120h 超时订单同商品 → 缺货影响订单）、
  低库存 2、正常 1；
- 闭环 A 场景：shop_id="demo-shop-001" + 禁止外发/采购约束，
  可完整走通 巡检→草稿→审批→工单回执；
- 闭环 B 场景：关键词「宠物喂食器」、selection 不带成本 →
  证据门禁进入 waiting_input；清单给出补充消息样本
  （商家成本 42 元）供演示第 4 步。

幂等：重跑先删除本种子行（按 source 标记，含订单状态日志与
库存日志），再重新写入；非种子数据不受影响。

用法：
    cd backend && python scripts/seed_agent_demo.py
    （数据库由 app 配置决定：COMMERCEPILOT_DB_PATH / DATABASE_URL）
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

SEED_SOURCE = "agent_demo_seed_2026-12-15"
EVIDENCE_DIR = BACKEND / "evidence" / "agent-first"
MANIFEST_PATH = EVIDENCE_DIR / "demo-seed-manifest.json"

# 商品名在订单与库存间保持一致：闭环 A 以 product_name 交叉
# 「缺货影响订单」，种子必须真实满足该确定性匹配。
P_FEEDER = "智能宠物喂食器"
P_LITTER = "猫砂 10kg"
P_DOGFOOD = "狗粮 2kg"
P_FOUNTAIN = "宠物饮水机"


def _ts(days_ago: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days_ago)).isoformat()


def _order_specs() -> list[dict]:
    """(order_no, status, days_ago, product, province, city, tags)"""
    specs = []
    # 前周期基线：8–13 天前 6 单全部完成（退款率基线 0%）
    for i, d in enumerate((8, 9, 10, 11, 12, 13), start=1):
        specs.append({
            "order_no": f"DEMO-ORD-P{i:02d}", "status": "completed",
            "days_ago": float(d), "product": P_DOGFOOD,
            "province": "浙江省", "city": "杭州市",
            "tags": ["prior_window_baseline"]})
    specs += [
        # 超时未发货：120h → high（工单审批目标），商品缺货
        {"order_no": "DEMO-ORD-001", "status": "pending_ship",
         "days_ago": 5.0, "product": P_FEEDER,
         "province": "浙江省", "city": "杭州市",
         "tags": ["overdue_ship_high", "stock_affected"]},
        # 超时未发货 72h → medium，商品低库存
        {"order_no": "DEMO-ORD-002", "status": "pending_ship",
         "days_ago": 3.0, "product": P_LITTER,
         "province": "江苏省", "city": "南京市",
         "tags": ["overdue_ship_medium", "stock_affected"]},
        # 超时未发货 60h → medium
        {"order_no": "DEMO-ORD-003", "status": "pending_ship",
         "days_ago": 2.5, "product": P_DOGFOOD,
         "province": "广东省", "city": "深圳市",
         "tags": ["overdue_ship_medium"]},
        # 地址异常：市缺失
        {"order_no": "DEMO-ORD-004", "status": "shipped",
         "days_ago": 1.0, "product": P_FOUNTAIN,
         "province": "浙江省", "city": "",
         "tags": ["address_anomaly_missing_city"]},
        # 地址异常：省含异常标记「未知」；下单 20h 未超时
        {"order_no": "DEMO-ORD-005", "status": "pending_ship",
         "days_ago": 20 / 24, "product": P_LITTER,
         "province": "未知", "city": "杭州市",
         "tags": ["address_anomaly_mark"]},
        # 退款 3 单（近 7 天退款率 3/14 ≈ 21.4% → 退款激增）
        {"order_no": "DEMO-ORD-006", "status": "refunded",
         "days_ago": 2.0, "product": P_FEEDER,
         "province": "上海市", "city": "上海市",
         "tags": ["refund_spike_sample"]},
        {"order_no": "DEMO-ORD-007", "status": "refunded",
         "days_ago": 4.0, "product": P_LITTER,
         "province": "浙江省", "city": "宁波市",
         "tags": ["refund_spike_sample"]},
        {"order_no": "DEMO-ORD-008", "status": "refunding",
         "days_ago": 6.0, "product": P_DOGFOOD,
         "province": "江苏省", "city": "苏州市",
         "tags": ["refund_spike_sample"]},
    ]
    # 近 7 天正常单 6（退款率分母）
    for i, (d, st) in enumerate(
            ((0.5, "shipped"), (1.5, "completed"), (2.2, "shipped"),
             (3.5, "completed"), (4.5, "shipped"), (5.5, "completed")),
            start=9):
        specs.append({
            "order_no": f"DEMO-ORD-{i:03d}", "status": st,
            "days_ago": d, "product": P_DOGFOOD if i % 2 else P_FOUNTAIN,
            "province": "浙江省", "city": "杭州市", "tags": ["normal"]})
    return specs


def _sku_specs() -> list[dict]:
    return [
        {"sku_code": "DEMO-SKU-001", "product": P_FEEDER, "quantity": 0,
         "alert_threshold": 20, "tags": ["out_of_stock", "stock_affected"]},
        {"sku_code": "DEMO-SKU-002", "product": P_LITTER, "quantity": 3,
         "alert_threshold": 10, "tags": ["low_stock", "stock_affected"]},
        {"sku_code": "DEMO-SKU-003", "product": P_DOGFOOD, "quantity": 150,
         "alert_threshold": 10, "tags": ["normal"]},
        {"sku_code": "DEMO-SKU-004", "product": P_FOUNTAIN, "quantity": 1,
         "alert_threshold": 5, "tags": ["low_stock"]},
    ]


def clear_seed_data() -> dict:
    """删除本种子写入的行（按 source 标记），返回删除计数。"""
    from app import db
    from app.services import inventory as inv_svc
    from app.services import orders as orders_svc

    orders_svc.ensure_orders_schema()
    inv_svc.ensure_schema()
    c = db.conn()
    try:
        order_ids = [r[0] for r in c.execute(
            "SELECT id FROM orders WHERE source=?", (SEED_SOURCE,)).fetchall()]
        if order_ids:
            marks = ",".join("?" * len(order_ids))
            c.execute(f"DELETE FROM order_status_log WHERE order_id IN ({marks})",
                      order_ids)
            c.execute(f"DELETE FROM shipments WHERE order_id IN ({marks})",
                      order_ids)
            c.execute(f"DELETE FROM order_notes WHERE order_id IN ({marks})",
                      order_ids)
            c.execute("DELETE FROM orders WHERE source=?", (SEED_SOURCE,))
        sku_ids = [r[0] for r in c.execute(
            "SELECT id FROM inventory_skus WHERE source=?",
            (SEED_SOURCE,)).fetchall()]
        if sku_ids:
            marks = ",".join("?" * len(sku_ids))
            c.execute(f"DELETE FROM inventory_logs WHERE sku_id IN ({marks})",
                      sku_ids)
            c.execute("DELETE FROM inventory_skus WHERE source=?", (SEED_SOURCE,))
        c.commit()
        return {"orders_deleted": len(order_ids), "skus_deleted": len(sku_ids)}
    finally:
        c.close()


def seed_demo_data(write_manifest: bool = True) -> dict:
    """幂等写入演示数据，返回种子清单 dict（同时落盘清单 JSON）。"""
    from app import db
    from app.services import inventory as inv_svc
    from app.services import orders as orders_svc

    cleared = clear_seed_data()

    seeded_orders = []
    for spec in _order_specs():
        payload = {
            "order_no": spec["order_no"], "platform": "manual",
            "product_name": spec["product"], "sku": "",
            "quantity": 1, "amount": 129.0,
            "buyer_nick": "演示买家", "status": spec["status"],
            "ordered_at": _ts(spec["days_ago"]),
            "province": spec["province"], "city": spec["city"],
            # provenance 随 raw_json 落库（create_order 存 payload 全文）
            "provenance": {"source": SEED_SOURCE, "is_demo": True,
                           "scenario_tags": spec["tags"]},
        }
        order = orders_svc.create_order(payload)
        seeded_orders.append({
            "order_id": order["id"], "order_no": spec["order_no"],
            "status": spec["status"], "ordered_at": payload["ordered_at"],
            "product_name": spec["product"], "scenario_tags": spec["tags"]})

    # create_order 硬编码 source="manual"：对种子行定向回填来源标记，
    # 使「按 source 清理/核查」成立；非种子行不受影响。
    c = db.conn()
    try:
        c.execute(
            "UPDATE orders SET source=? WHERE order_no LIKE 'DEMO-ORD-%'",
            (SEED_SOURCE,))
        c.commit()
    finally:
        c.close()

    seeded_skus = []
    for spec in _sku_specs():
        sku = inv_svc.create_sku(
            spec["sku_code"], spec["product"], quantity=spec["quantity"],
            alert_threshold=spec["alert_threshold"], source=SEED_SOURCE,
            note=f"Agent 演示种子（{SEED_SOURCE}）")
        seeded_skus.append({
            "sku_id": sku["id"], "sku_code": spec["sku_code"],
            "product_name": spec["product"], "quantity": spec["quantity"],
            "alert_threshold": spec["alert_threshold"],
            "scenario_tags": spec["tags"]})

    # 实测校验：种子落库后立即跑确定性巡检，清单记录实测结果而非设计值
    scan = orders_svc.anomaly_scan(refund_window_days=7)
    low = inv_svc.list_inventory(low_only=True, page=1, page_size=100,
                                 sort="shortage")
    manifest = {
        "seed_source": SEED_SOURCE,
        "is_demo": True,
        "note": "Agent-first 核心演示测试数据（虚构），来源标记 "
                "source=agent_demo_seed_2026-12-15，不冒充真实经营数据",
        "seeded_at": datetime.now(timezone.utc).isoformat(),
        "cleared_before_seed": cleared,
        "orders": seeded_orders,
        "skus": seeded_skus,
        "expected_anomalies_measured": {
            "total_orders_scanned": scan["total_orders_scanned"],
            "summary": scan["summary"],
            "anomaly_order_nos": sorted({
                a.get("order_no") for a in scan["anomalies"]
                if a.get("order_no")}),
            "low_stock_sku_codes": sorted(
                i["sku_code"] for i in low["items"]
                if i["sku_code"].startswith("DEMO-")),
        },
        "loop_a_scenario": {
            "instruction": "检查最近 7 天订单和库存异常，优先处理影响发货"
                           "的问题，给我可执行方案；先不要给客户发消息，"
                           "也不要下采购单",
            "context": {"domain": "orders", "shop_id": "demo-shop-001",
                        "time_range": {"kind": "last_days", "days": 7}},
            "constraints": {"allow_external_send": False,
                            "allow_purchase": False},
            "expected_artifacts": ["anomaly_report",
                                   "replenishment_suggestion",
                                   "support_draft"],
        },
        "loop_b_scenario": {
            "instruction": "帮我判断宠物喂食器是否适合进入；需要真实价格"
                           "和成本依据，通过后生成上架物料草稿，不要自动上架",
            "context": {"domain": "selection",
                        "selection": {"market": "both"}},
            "constraints": {"allow_listing": False},
            "missing_by_design": ["商家成本"],
            "supplement_message": "补充商家成本：宠物喂食器单件成本 42 元，"
                                  "目标售价 129 元",
            "supplement_values": {"cost_cny": 42.0, "price_cny": 129.0},
        },
    }
    if write_manifest:
        EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
        MANIFEST_PATH.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2),
            encoding="utf-8")
        manifest["manifest_path"] = str(MANIFEST_PATH)
    return manifest


def main() -> int:
    manifest = seed_demo_data()
    print(json.dumps({
        "seed_source": manifest["seed_source"],
        "orders": len(manifest["orders"]),
        "skus": len(manifest["skus"]),
        "expected_anomalies_measured": manifest["expected_anomalies_measured"],
        "manifest_path": manifest.get("manifest_path"),
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
