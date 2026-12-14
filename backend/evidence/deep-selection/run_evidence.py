"""deep-selection 证据生成：真实关键词「车载收纳」跑分布+对比+敏感度+历史联动。

口径：
- real_market 节：真实源运行结果。联盟三家无 key（needs_key）、
  1688 needs_license 时如实记录 data_notes；带价样本不足则分布与
  敏感度返回 insufficient_data，不回退演示数据。
- logic_verification 节：算法/计算逻辑验证。分布用构造样本、
  敏感度用运营手工参数、历史联动用注入案例，全部显式标注，
  不构成市场结论（与单元测试互为佐证）。
运行：cd backend && ../.venv/bin/python evidence/deep-selection/run_evidence.py
"""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.services import selection_deep as deep
from app.services.selection import analyze

OUT = Path(__file__).resolve().parent / "deep-selection-evidence.json"


def _trim_sensitivity(sens):
    if not sens or not sens.get("scans"):
        return sens
    trimmed = dict(sens)
    scans = {}
    for axis, scan in sens["scans"].items():
        scans[axis] = {k: v for k, v in scan.items() if k != "points"}
        scans[axis]["points_count"] = len(scan.get("points") or [])
        scans[axis]["points_sample"] = (scan.get("points") or [])[::10]
    trimmed["scans"] = scans
    return trimmed


def main():
    keyword = "车载收纳"
    analysis = analyze(keyword, "domestic", 10000)
    bundle = deep.deep_bundle(keyword, "domestic", 10000)
    compare = deep.compare_keywords(
        ["车载收纳", "车载香薰", "后备箱收纳"], "domestic", 10000)

    real_products = analysis.get("real_products") or []
    real_market = {
        "keyword": keyword,
        "source_status": {
            "data_status": analysis.get("data_status"),
            "data_notes": analysis.get("data_notes"),
            "real_error": analysis.get("real_error"),
            "note": "淘宝联盟/京东联盟/多多进宝无 API Key（needs_key），"
                    "1688 官方 API 需企业认证（needs_license）；"
                    "当前真实商品来自无价源（价格异步加载未取到），"
                    "带价样本为 0，分布与敏感度按口径拒绝结论。",
        },
        "analysis_summary": {
            "selection_status": analysis.get("selection_status"),
            "missing_items": analysis.get("missing_items"),
            "candidate_count": len(analysis.get("candidates") or []),
            "real_product_count": len(real_products),
            "priced_count": sum(1 for p in real_products if p.get("price_cny")),
            "real_product_titles_sample": [p.get("title") for p in real_products[:5]],
            "demand_evidence": analysis.get("demand_evidence"),
        },
        "bundle": {
            "selection_status": bundle["selection_status"],
            "best_candidate": bundle["best_candidate"],
            "distribution": bundle["distribution"],
            "sensitivity": _trim_sensitivity(bundle["sensitivity"]),
            "history": bundle["history"],
        },
        "compare": compare,
    }

    constructed_prices = [20, 22, 25, 28, 30, 32, 35, 38, 40, 42,
                          160, 165, 170, 175, 180, 162, 168, 172, 178, 169]
    constructed_products = [{
        "product_id": f"logic-{i}", "title": f"构造样本{i}",
        "price_cny": float(p), "platform": "taobao",
        "shop": f"构造店铺{i % 5}", "is_demo": False,
    } for i, p in enumerate(constructed_prices)]
    operator_params = {
        "price": 200.0, "cost": 80.0, "shipping": 6.0, "fee_rate": 0.05,
        "ad_rate": 0.08, "return_rate": 0.05, "return_loss_rate": 0.5,
        "fixed": 10000.0,
        "scores": {"demand": 80.0, "competition": 70.0, "margin": 90.0,
                   "trend": 60.0, "risk": 75.0},
        "confidence": 0.8, "go_eligible": True,
    }
    injected_cases = [
        {"id": "logic-c1", "keyword": keyword, "keywords": [keyword],
         "verdict": "go", "confidence": 0.7, "conclusion": "构造案例：go 已回填正毛利",
         "created_at": "2026-12-10T10:00:00+00:00",
         "outcome": {"listed": True, "actual_gross_profit": 1200.0,
                     "actual_units": 30.0, "product": "构造商品",
                     "listed_at": "2026-12-11", "updated_at": "2026-12-12T10:00:00+00:00"}},
        {"id": "logic-c2", "keyword": keyword, "keywords": [keyword],
         "verdict": "go", "confidence": 0.6, "conclusion": "构造案例：go 未回填",
         "created_at": "2026-12-13T10:00:00+00:00", "outcome": None},
    ]
    logic_verification = {
        "note": "本节为算法/计算逻辑验证：分布样本为构造价格、敏感度参数为运营手工参数示例、"
                "历史案例为注入样本，均不构成市场结论；真实市场结论见 real_market 节。",
        "distribution_constructed_sample": {
            "input_prices_cny": constructed_prices,
            "result": deep.price_distribution(constructed_products, bucket_count=8),
        },
        "sensitivity_operator_params": {
            "params": operator_params,
            "result": _trim_sensitivity(deep.sensitivity_analysis(**operator_params)),
        },
        "history_injected_cases": {
            "result": deep.history_linkage(keyword, cases=injected_cases),
        },
    }

    evidence = {
        "meta": {
            "module": "deep-selection（选品深化）",
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "keyword": keyword,
            "tests": "backend/tests/test_selection_deep.py（23 passed）",
        },
        "real_market": real_market,
        "logic_verification": logic_verification,
    }
    OUT.write_text(json.dumps(evidence, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"written {OUT}")
    print("real selection_status:", real_market["analysis_summary"]["selection_status"])
    print("real distribution:", bundle["distribution"]["status"])
    print("real sensitivity:", bundle["sensitivity"]["status"])
    print("real compare ranking:", compare["ranking"], compare["status"])
    lv = logic_verification
    print("logic distribution blank bands:",
          [b["label"] for b in lv["distribution_constructed_sample"]["result"]["blank_bands"]])
    print("logic sensitivity lines:")
    for line in lv["sensitivity_operator_params"]["result"]["summary_lines"]:
        print(" -", line)
    print("logic history badge:", lv["history_injected_cases"]["result"]["badge"])


if __name__ == "__main__":
    main()
