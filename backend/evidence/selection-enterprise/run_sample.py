"""企业级选品可信化真实运行样本。

真实源：三家联盟 API（needs_key，如实标注）→ 苏宁 SSR → Shopme（needs_key）。
流程：①无商家成本跑一轮 ②导入供应商报价 CSV 后重跑，对比结论变化。
运行：COMMERCEPILOT_DB_PATH=/tmp/cp-evidence.db python run_sample.py
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app import db
from app.services import merchant_config as mc
from app.services.selection import analyze
from app.sources.registry import list_sources

db.init_db()

print("== 数据源状态（联盟主源）==")
for s in list_sources()["items"]:
    if s["id"] in ("taobao-affiliate", "jd-union", "pdd-ddk", "alibaba-1688-api", "suning", "shopme"):
        print(f"- {s['name']}: {s['status']}")

KW = "车载收纳"
print(f"\n== 第一轮：无商家成本配置，analyze({KW}) ==")
r1 = analyze(KW, "domestic", 10000)
print("data_status:", r1["data_status"], "| selection_status:", r1["selection_status"])
print("missing_items:", r1["missing_items"])
print("real_products:", len(r1["real_products"]), "| price_band:", r1["price_band"])
for c in r1["candidates"][:3]:
    print(f"- 候选 {c['name']}: verdict={c['verdict']} 样本={c['sample_count']} 带价={c['priced_count']} "
          f"scores={c['scores']} 缺失={c['missing_signals']}")

print("\n== 导入供应商报价 CSV（商家自备）==")
csv_text = ("产品,平台,类目,拿货价,运费,平台扣点,广告占比,退货率,供应商\n"
            ",suning,车载收纳,18.5,4,5%,8%,6%,义乌车品厂\n"
            ",taobao,车载收纳,16.8,4,5%,8%,6%,义乌车品厂\n"
            "车载置物箱,suning,车载收纳,22.0,4,5%,8%,6%,义乌车品厂\n")
res = mc.import_supplier_csv(csv_text)
print("imported:", res["imported"], "errors:", res["errors"])

print(f"\n== 第二轮：导入成本后 analyze({KW}) ==")
r2 = analyze(KW, "domestic", 10000)
print("data_status:", r2["data_status"], "| selection_status:", r2["selection_status"])
print("missing_items:", r2["missing_items"])
for c in r2["candidates"][:3]:
    print(f"- 候选 {c['name']}: verdict={c['verdict']} total={c['total_score']} conf={c['confidence']} "
          f"price={c['price_cny']} cost={c['cost_cny']} cost_basis={c['provenance']['cost_basis']} "
          f"profit={c['profit']}")
print("\ndemand_evidence:", json.dumps(r2.get("demand_evidence"), ensure_ascii=False)[:300])
print("data_notes:", r2["data_notes"])
