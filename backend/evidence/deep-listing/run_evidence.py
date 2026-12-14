"""deep-listing 证据运行：车载座椅缝隙收纳盒三版本真生成（Muse 桥接）。

运行：MUSE_BRIDGE=1 MUSE_BRIDGE_TIMEOUT_S=900 .venv/bin/python evidence/deep-listing/run_evidence.py
产出落本目录：输入、三版本物料、Markdown 导出、违规标题规则命中、质量汇总。
桥接不可用时物料如实为 needs_llm，证据照样落盘并注明。
"""
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BACKEND))
OUT = Path(__file__).resolve().parent

from app.agents.listing import (ProductParams, SelectionContext,
                                analyze_listing_rules, create_listing_material,
                                export_listing_markdown)

params = ProductParams(
    product_name="车载座椅缝隙收纳盒", category="车载收纳",
    material="ABS+植绒内衬", specs={"尺寸": "32×12×8cm", "容量": "双格大容量"},
    scenarios=["主驾座椅缝隙", "副驾收纳手机钥匙", "长途自驾随手取放"],
    core_selling_points=["防滑底座不晃动", "大容量可放两部手机", "缝隙填充防掉落",
                         "植绒内衬不刮花"],
    forbidden_words=["清仓甩卖"], target_platform="taobao", price_cny=49.9)
context = SelectionContext(
    competitor_keywords=[{"word": "缝隙收纳", "count": 18},
                         {"word": "防掉落", "count": 12},
                         {"word": "大容量", "count": 9}],
    price_band={"min": 29.9, "median": 49.9, "max": 89.9, "count": 24},
    evidence=[{"id": "ev-gap-pain", "kind": "note",
               "title": "座椅缝隙掉物痛点（竞品评论高频）", "is_demo": False}],
    brand_names=["竞品牌甲", "竞品牌乙"])


def dump(name, payload):
    (OUT / name).write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                            encoding="utf-8")
    print("wrote", name)


def main():
    started = datetime.now(timezone.utc).isoformat()
    dump("01-input.json", {"params": params.model_dump(),
                           "context": context.model_dump(),
                           "versions": ["functional", "scenario", "value"],
                           "started_at": started,
                           "bridge_env": os.environ.get("MUSE_BRIDGE", "")})
    material = create_listing_material(
        params, context, versions=["functional", "scenario", "value"])
    dump("02-material.json", material)
    (OUT / "03-export.md").write_text(export_listing_markdown(material),
                                      encoding="utf-8")
    print("wrote 03-export.md; status =", material.get("status"),
          "; versions =", len(material.get("versions") or []))

    # 规则引擎演示：故意违规的标题（极限词/违禁词/堆砌/导流/超长）
    bad_title = "★全网第一收纳盒收纳收纳收纳 最高级独家 拼多多同款加微信13800138000清仓甩卖"
    analysis = analyze_listing_rules(
        {"title_cn": bad_title, "target_platform": "taobao",
         "search_keywords": ["收纳"]},
        "taobao", brand_names=context.brand_names,
        forbidden_words=params.forbidden_words, keywords=["收纳"])
    dump("04-rules-check-violating-title.json",
         {"input_title": bad_title, **analysis})

    summary = {
        "material_id": material.get("material_id"),
        "status": material.get("status"),
        "generation_mode": material.get("generation_mode"),
        "note": material.get("note"),
        "versions": [
            {"angle": v.get("angle"), "angle_label": v.get("angle_label"),
             "title_cn": v.get("title_cn"), "status": v.get("status"),
             "quality_score": v.get("quality_score"),
             "rule_hits": v.get("rule_hits"),
             "title_metrics": v.get("title_metrics"),
             "main_image_suggestion": v.get("main_image_suggestion")}
            for v in (material.get("versions") or [])],
        "top_quality_score": material.get("quality_score"),
        "finished_at": datetime.now(timezone.utc).isoformat(),
    }
    dump("05-quality-summary.json", summary)


if __name__ == "__main__":
    main()
