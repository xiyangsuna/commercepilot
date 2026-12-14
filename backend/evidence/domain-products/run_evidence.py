"""domain-products 验收真跑：淘宝导出 CSV 导入→去重→改价历史→渠道/SKU→PriceWatch 全链。

运行：cd backend && ../.venv/bin/python ../backend/evidence/domain-products/run_evidence.py
输出：同目录 evidence-output.json + 控制台摘要。样本 CSV 落 taobao-export-sample.csv。
"""
import json
import os
import sys
import tempfile
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BACKEND))
os.environ["COMMERCEPILOT_DB_PATH"] = str(Path(tempfile.mkdtemp()) / "evidence.db")
# 不设 SHOPME_OFFLINE：step6 走真实源巡检，如实记录带价样本状态。

from fastapi import FastAPI
from fastapi.testclient import TestClient
from app import db

db.init_db()
from app.services.products_router import router

app = FastAPI()
app.include_router(router)

TAOBAO_CSV = """商品名称,平台,宝贝链接,一口价,拿货价,状态,类目,SKU编码,规格
车载座椅缝隙收纳盒,淘宝,https://item.taobao.com/item.htm?id=1001&spm=a1z10,¥199.00,80,在售,汽车用品,BOX-BLK,黑色
固体香薰套装,淘宝,https://item.taobao.com/item.htm?id=1002,¥49.90,18.5,在售,汽车用品,,
后备箱收纳箱,淘宝,https://item.taobao.com/item.htm?id=1003,¥89.00,,下架,汽车用品,,
车载座椅缝隙收纳盒,淘宝,https://item.taobao.com/item.htm?id=1001,199,80,在售,汽车用品,BOX-BLK,黑色
内饰清洁湿巾,拼多多,https://mobile.yangkeduo.com/goods.html?goods_id=55,¥19.90,7,在售,汽车用品,,
坏行商品,淘宝,https://item.taobao.com/item.htm?id=1004,面议,,在售,汽车用品,,
"""

PRICE_CHANGE_CSV = """商品名称,平台,宝贝链接,一口价,拿货价,状态
固体香薰套装,淘宝,https://item.taobao.com/item.htm?id=1002,¥44.90,17,在售
"""

# PriceWatch 市场样本：竞品车载收纳盒带价样本（provided 口径，真实源不可达时的
# 显式样本输入，与 selection_deep 的 provided_products 同口径并在提议中标注来源）
MARKET_SAMPLES = [
    {"title": f"竞品座椅缝隙收纳盒{i}", "platform": "taobao", "shop": f"竞品店{i}",
     "price_cny": price}
    for i, price in enumerate([89, 99, 109, 119, 129, 139, 149, 159, 169])
]

out = {}
with TestClient(app) as c:
    # 1) CSV 导入（淘宝导出格式）
    r1 = c.post("/api/products/import", json={"csv_text": TAOBAO_CSV}).json()
    out["step1_import"] = r1
    assert r1["created"] == 4 and r1["skipped_duplicates"] == 1 and r1["failed"] == 1, r1

    # 2) 渠道作用域：按渠道筛选+计数
    lst = c.get("/api/products").json()
    out["step2_channels"] = lst["channels"]
    tb = c.get("/api/products", params={"channel": "taobao"}).json()
    assert tb["total"] == 3, tb
    out["step2_taobao_total"] = tb["total"]

    # 3) 同链接改价导入 → 价格历史（来源=导入）
    r2 = c.post("/api/products/import", json={"csv_text": PRICE_CHANGE_CSV}).json()
    out["step3_price_change_import"] = r2
    assert r2["price_updated"] == 1, r2
    aroma = c.get("/api/products", params={"keyword": "香薰"}).json()["items"][0]
    aroma_detail = c.get(f"/api/products/{aroma['id']}").json()
    out["step3_aroma_price_history"] = aroma_detail["price_history"]
    assert aroma_detail["price_history"][-1]["source"] == "import"

    # 4) SKU 价格表：导入带 SKU + SKU 改价留痕
    box = c.get("/api/products", params={"keyword": "缝隙"}).json()["items"][0]
    box_detail = c.get(f"/api/products/{box['id']}").json()
    out["step4_skus_after_import"] = box_detail["skus"]
    assert len(box_detail["skus"]) == 1
    sku = box_detail["skus"][0]
    c.put(f"/api/products/{box['id']}/skus/{sku['id']}", json={"price_cny": 189})
    box_detail = c.get(f"/api/products/{box['id']}").json()
    out["step4_box_price_history"] = box_detail["price_history"]
    assert any(h["sku_id"] == sku["id"] and h["new_price"] == 189
               for h in box_detail["price_history"])

    # 5) 手工改价 → 价格历史（来源=手工）
    c.put(f"/api/products/{aroma['id']}", json={"price_cny": 42.9})
    aroma_detail = c.get(f"/api/products/{aroma['id']}").json()
    out["step5_manual_price_history"] = aroma_detail["price_history"]
    assert aroma_detail["price_history"][-1]["source"] == "manual"

    # 6) PriceWatch 真实源模式巡检（记录工具调用与证据状态，不编造）
    scan_real = c.post("/api/products/price-watch/scan", json={}).json()
    out["step6_price_watch_real_sources"] = {
        "scanned": scan_real["scanned"],
        "proposal_count": scan_real["proposal_count"],
        "skipped": scan_real["skipped"],
        "tool_calls": scan_real["tool_calls"],
    }

    # 7) PriceWatch provided 样本模式：输入→工具调用→提议→批准→改价落库
    scan = c.post("/api/products/price-watch/scan",
                  json={"product_ids": [box["id"]],
                        "provided_samples": MARKET_SAMPLES}).json()
    out["step7_price_watch_scan"] = scan
    assert scan["proposal_count"] == 1, scan
    prop = scan["proposals"][0]
    approved = c.post(
        f"/api/products/price-watch/proposals/{prop['id']}/approve",
        json={"approver": "商家本人（验收）"}).json()
    out["step7_approve"] = {
        "proposal_status": approved["proposal"]["status"],
        "decided_by": approved["proposal"]["decided_by"],
        "applied_price": approved["applied_product"]["price_cny"],
    }
    box_detail = c.get(f"/api/products/{box['id']}").json()
    out["step7_box_final"] = {
        "price_cny": box_detail["price_cny"],
        "price_history": box_detail["price_history"],
    }
    assert any(h["source"] == "price_watch" for h in box_detail["price_history"])

    # 8) 适配器状态
    out["step8_adapters"] = c.get("/api/products/adapters").json()

    # 汇总验收数字
    final = c.get("/api/products").json()
    total_history = 0
    for p in final["items"]:
        total_history += len(c.get(f"/api/products/{p['id']}").json()["price_history"])
    out["acceptance"] = {
        "import_total_rows": r1["total_rows"],
        "import_created": r1["created"],
        "import_skipped_duplicates": r1["skipped_duplicates"],
        "import_failed": r1["failed"],
        "price_updated_via_import": r2["price_updated"],
        "products_total": final["total_all"],
        "channels": final["channels"],
        "price_history_total": total_history,
        "price_watch_proposals": scan["proposal_count"],
        "price_watch_suggested_price": prop["suggested_price"],
        "price_watch_final_price": box_detail["price_cny"],
    }

here = Path(__file__).resolve().parent
(here / "taobao-export-sample.csv").write_text(TAOBAO_CSV, encoding="utf-8")
(here / "evidence-output.json").write_text(
    json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps(out["acceptance"], ensure_ascii=False, indent=2))
print("OK: evidence written to", here)
