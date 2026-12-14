"""domain-marketing 验收证据生成：真实调用营销域服务层，落盘 JSON + 摘要。

运行：cd backend && ../.venv/bin/python evidence/domain-marketing/run_evidence.py
"""
import json
import os
import sys
import tempfile
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BACKEND))
OUT = Path(__file__).resolve().parent

tmp = tempfile.mkdtemp(prefix="mkt-evidence-")
os.environ["COMMERCEPILOT_DB_PATH"] = str(Path(tmp) / "evidence.db")
os.environ["SHOPME_OFFLINE"] = "1"

from app import db  # noqa: E402
from app.services import marketing as mkt  # noqa: E402
from app.services.defaults import seed_merchant_costs  # noqa: E402

db.init_db()
mkt.ensure_schema()


def dump(name, payload):
    (OUT / name).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"wrote {name}")


# 1) 默认成本播种（验证默认成本明示的数据前提）
seed_report = seed_merchant_costs()

# 2) 活动 CRUD 全链路
camp = mkt.create_campaign(
    name="双11大促", platform="taobao", start_date="2026-11-01", end_date="2026-11-11",
    campaign_type="major_sale", target_gmv_cny=50000, target_orders=800, note="主推车载收纳")
created = dict(camp)
listed = mkt.list_campaigns(status="preparing")
updated = mkt.update_campaign(camp["id"], status="ongoing", target_gmv_cny=60000)
review_empty = mkt.campaign_review_data(camp["id"])
dump("campaign-crud.json", {
    "seed_report": seed_report,
    "created": created,
    "list_preparing_total": len(listed),
    "updated": updated,
    "review_data_no_orders": review_empty,
})

# 3) 三方案测算（显式成本，手算可校验）+ Campaign Agent 建议
calc_input = {
    "price_cny": 100.0, "quantity": 1, "purchase_cost_cny": 40.0,
    "shipping_cny": 6.0, "platform_fee_rate": 0.05, "ad_rate": 0.08,
    "return_rate": 0.08, "return_loss_rate": 0.5, "fixed_cost_cny": 10000,
    "schemes": [
        {"type": "full_reduction", "threshold_cny": 100, "amount_cny": 20, "stackable": True},
        {"type": "discount", "rate": 0.8, "stackable": True},
        {"type": "coupon", "face_cny": 15, "threshold_cny": 100, "stackable": True},
    ],
}
calc = mkt.calc_promo(**calc_input)
dump("promo-calc-three-schemes.json", {"input": calc_input, "result": calc})

# 4) 方案保存并挂活动
plan = mkt.save_plan("双11三方案对比", calc_input, calc, campaign_id=camp["id"])
detail = mkt.get_campaign(camp["id"], with_plans=True)
dump("plan-attach.json", {"plan_id": plan["id"], "campaign_plans": detail["plans"]})

# 5) 默认成本明示验证（不传拿货价，命中默认成本配置）
calc_default = mkt.calc_promo(
    price_cny=50.0, platform="taobao", category="汽车用品",
    schemes=[{"type": "discount", "rate": 0.9, "stackable": True}])
dump("default-cost-disclosure.json", {
    "cost_basis": calc_default["cost_detail"]["basis"],
    "cost_note": calc_default["cost_note"],
    "costs_used": calc_default["costs_used"],
    "baseline": calc_default["baseline"],
    "agent_risks": calc_default["agent_advice"]["risks"],
    "verified": calc_default["cost_note"] == "使用默认成本参数（待确认）",
})

# 6) 定价引擎样本（默认成本 + 渠道价差 + 给定真实样本价格带）
products = [{"price_cny": float(p), "shop": f"样本店{i}", "platform": "taobao", "is_demo": False}
            for i, p in enumerate([30, 35, 40, 42, 45, 48, 55, 60, 65, 70, 75, 80])]
pricing = mkt.suggest_pricing(
    target_margin_rate=0.35, platform="taobao", category="汽车用品",
    channels=[{"platform": "taobao", "platform_fee_rate": 0.05},
              {"platform": "jd", "platform_fee_rate": 0.08}],
    products=products)
dump("pricing-suggest.json", pricing)

# 7) 广告导入 + 诊断样本
ads_csv = (
    "计划,展现,点击,花费,成交金额,成交单数,平台,类目\n"
    "车载收纳-搜索,10000,300,600,1800,30,taobao,汽车用品\n"
    "车载收纳-信息流,20000,100,500,300,5,taobao,汽车用品\n"
    "香薰-搜索,5000,0,0,0,0,taobao,汽车用品\n"
)
import_result = mkt.import_ads_csv(ads_csv)
diagnosis = mkt.ads_diagnosis()
dump("ads-diagnosis.json", {"import": import_result, "diagnosis": diagnosis})

# 8) 删除活动（方案解绑验证）
deleted = mkt.delete_campaign(camp["id"])
orphan = mkt.get_plan(plan["id"])
dump("campaign-delete-unbind.json", {
    "deleted": deleted, "plan_campaign_id_after": orphan["campaign_id"],
    "campaign_gone": mkt.get_campaign(camp["id"]) is None,
})

# 摘要
b = calc["baseline"]
row_lines = []
for s in calc["schemes"]:
    uplift = s.get("sales_uplift_to_hold_profit")
    uplift_txt = f"{uplift:.1%}" if uplift is not None else "—"
    row_lines.append(
        f"| {s['label']} | ¥{s['received_cny']:.2f} | ¥{s['unit_profit']:.2f} | {s['margin_rate']:.1%} | {uplift_txt} |")
rows = "\n".join(row_lines)
summary = f"""# domain-marketing 验收证据摘要

## 测算样本（售价 ¥100、拿货价 ¥40、运费 ¥6、扣点 5%、广告 8%、退货率 8%、损耗率 50%、固定成本 ¥10000）

| 方案 | 单件实收 | 单件毛利 | 毛利率 | 保毛利销量增幅 |
|---|---|---|---|---|
| 不促销（基线） | ¥{b['received_cny']:.2f} | ¥{b['unit_profit']:.2f} | {b['margin_rate']:.1%} | — |
{rows}
| 叠加组合 | ¥{calc['combined']['received_cny']:.2f} | ¥{calc['combined']['unit_profit']:.2f} | {calc['combined']['margin_rate']:.1%} | {calc['combined']['sales_uplift_to_hold_profit']:.1%} |

Campaign Agent 推荐：{calc['agent_advice']['recommended']}（{calc['agent_advice']['basis_label']}）

## 默认成本明示

- 成本口径：{calc_default['cost_detail']['basis']}，明示文案「{calc_default['cost_note']}」，验证：{calc_default['cost_note'] == '使用默认成本参数（待确认）'}

## 定价引擎样本

- 目标毛利率 35% → 建议价 ¥{pricing['suggested_price_cny']:.2f}，保本价 ¥{pricing['breakeven_price_cny']:.2f}
- 价格带定位：{pricing['price_band_position']['label']}（相对中位价 {pricing['price_band_position']['vs_median_pct']:+.1%}）
- 京东渠道价 ¥{pricing['channels'][1]['suggested_price_cny']:.2f}（价差 {pricing['channels'][1]['spread_vs_base_pct']:+.1%}）

## 广告诊断样本

- 导入 {import_result['imported']} 条；整体 ROI {diagnosis['overall']['roi']}，CTR {diagnosis['overall']['ctr']:.2%}
- 动作分布：{diagnosis['action_counts']}；P0 首条：{next((a['issue'] for a in diagnosis['actions'] if a['level'] == 'P0'), '无')}

## 活动 CRUD 全链路

- 创建 → 列表（筹备中 {len(listed)} 条）→ 更新（进行中，目标 GMV ¥60000）→ 复盘（无订单诚实空态：{review_empty['has_order_data']}）→ 删除（方案解绑保留：campaign_id={orphan['campaign_id']}）

证据文件：campaign-crud.json、promo-calc-three-schemes.json、plan-attach.json、
default-cost-disclosure.json、pricing-suggest.json、ads-diagnosis.json、campaign-delete-unbind.json
"""
(OUT / "summary.md").write_text(summary, encoding="utf-8")
print("wrote summary.md")
print(summary)
