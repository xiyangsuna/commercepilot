"""domain-products 测试：在售商品档案/建档去重/CSV 导入/价格历史/适配器。

路由未合并进 main.py 前以独立 FastAPI app 挂载 products_router 验证
（协调者合并 main.py 后端点行为不变）。
"""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient


@pytest.fixture()
def pclient(tmp_path, monkeypatch):
    monkeypatch.setenv("COMMERCEPILOT_DB_PATH", str(tmp_path / "products.db"))
    from app import db
    db._schema_ready_paths.discard(str(tmp_path / "products.db"))
    db.init_db()
    from app.services.products_router import router
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as c:
        yield c


TAOBAO_CSV = """商品名称,平台,宝贝链接,一口价,拿货价,状态,类目
车载座椅缝隙收纳盒,淘宝,https://item.taobao.com/item.htm?id=1001&spm=a1z10,¥129.00,58,在售,汽车用品
固体香薰套装,淘宝,https://item.taobao.com/item.htm?id=1002,¥49.90,18.5,在售,汽车用品
后备箱收纳箱,淘宝,https://item.taobao.com/item.htm?id=1003,¥89.00,,下架,汽车用品
车载座椅缝隙收纳盒,淘宝,https://item.taobao.com/item.htm?id=1001,129,58,在售,汽车用品
坏行商品,淘宝,https://item.taobao.com/item.htm?id=1004,面议,,在售,汽车用品
"""


def _create(c, **kw):
    body = {"name": "车载收纳盒", "platform": "taobao",
            "url": "https://item.taobao.com/item.htm?id=2001",
            "price_cny": 129, "cost_cny": 58, "category": "汽车用品"}
    body.update(kw)
    return c.post("/api/products", json=body)


def test_manual_create_and_detail_with_initial_price_history(pclient):
    r = _create(pclient)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["deduplicated"] is False
    p = data["product"]
    assert p["platform_label"] == "淘宝" and p["source"] == "manual"
    assert p["lifecycle"] == "new" and p["status"] == "on_sale"
    assert p["url"] == "https://item.taobao.com/item.htm?id=2001"

    detail = pclient.get(f"/api/products/{p['id']}").json()
    assert len(detail["price_history"]) == 1
    h = detail["price_history"][0]
    assert h["old_price"] is None and h["new_price"] == 129
    assert h["source"] == "create"


def test_manual_create_validation(pclient):
    r = _create(pclient, price_cny=0)
    assert r.status_code == 422 and "售价" in r.json()["detail"]
    r = _create(pclient, name="")
    assert r.status_code == 422 and "商品名" in r.json()["detail"]
    r = _create(pclient, cost_cny=-1)
    # 负拿货价在请求模型层被拦（ge=0）：独立 app 无 main 的中文映射
    # 处理器，detail 为 pydantic 列表，须能定位到 cost_cny 字段；
    # 生产 main app 会映射为「拿货价：不能小于0」（见扫荡回归测试）。
    assert r.status_code == 422 and "cost_cny" in str(r.json()["detail"])


def test_manual_create_dedupe_same_platform_url(pclient):
    first = _create(pclient).json()["product"]
    r = _create(pclient, name="同链接另一标题", price_cny=139)
    data = r.json()
    assert data["deduplicated"] is True
    assert data["product"]["id"] == first["id"]
    assert "链接" in data["dedupe_reason"]
    assert pclient.get("/api/products").json()["total"] == 1


def test_list_filters_and_summary(pclient):
    _create(pclient)
    _create(pclient, name="拼多多香薰", platform="pinduoduo",
            url="https://mobile.yangkeduo.com/goods.html?goods_id=9",
            price_cny=19.9, status="off_sale", lifecycle="mature")
    _create(pclient, name="抖音收纳箱", platform="douyin",
            url="https://haohuo.jinritemai.com/ecommerce/trade/detail/index.html?id=7",
            price_cny=89, lifecycle="growth")

    all_data = pclient.get("/api/products").json()
    assert all_data["total"] == 3 and all_data["total_all"] == 3
    assert all_data["summary"]["by_platform"]["taobao"] == 1
    assert all_data["summary"]["by_status"]["off_sale"] == 1

    tb = pclient.get("/api/products", params={"platform": "taobao"}).json()
    assert tb["total"] == 1 and tb["items"][0]["name"] == "车载收纳盒"

    kw = pclient.get("/api/products", params={"keyword": "香薰"}).json()
    assert kw["total"] == 1

    lc = pclient.get("/api/products", params={"lifecycle": "growth"}).json()
    assert lc["total"] == 1 and lc["items"][0]["platform"] == "douyin"


def test_empty_list_real_zero(pclient):
    data = pclient.get("/api/products").json()
    assert data["items"] == [] and data["total"] == 0
    assert data["summary"]["by_status"]["on_sale"] == 0


def test_update_price_writes_history(pclient):
    p = _create(pclient).json()["product"]
    r = pclient.put(f"/api/products/{p['id']}",
                    json={"price_cny": 119, "lifecycle": "growth"})
    assert r.status_code == 200, r.text
    detail = r.json()
    assert detail["price_cny"] == 119 and detail["lifecycle"] == "growth"
    assert len(detail["price_history"]) == 2
    h = detail["price_history"][1]
    assert h["old_price"] == 129 and h["new_price"] == 119 and h["source"] == "manual"

    # 售价未变不写历史
    r2 = pclient.put(f"/api/products/{p['id']}", json={"price_cny": 119})
    assert len(r2.json()["price_history"]) == 2

    # 清空拿货价
    r3 = pclient.put(f"/api/products/{p['id']}", json={"cost_cny": None})
    assert r3.json()["cost_cny"] is None

    missing = pclient.get("/api/products/prod-nope")
    assert missing.status_code == 404


def test_from_selection_create_and_dedupe(pclient):
    body = {"selection_id": "case-001",
            "candidate": {"id": "cand-1", "name": "宠物智能喂食器",
                          "category": "宠物用品", "price_cny": 299,
                          "cost_cny": 150, "platforms": ["taobao"],
                          "verdict": "go"}}
    r = pclient.post("/api/products/from-selection", json=body)
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["deduplicated"] is False
    assert data["product"]["source"] == "selection"
    assert data["product"]["selection_id"] == "case-001"
    assert data["product"]["price_cny"] == 299

    again = pclient.post("/api/products/from-selection", json=body).json()
    assert again["deduplicated"] is True
    assert again["product"]["id"] == data["product"]["id"]
    assert pclient.get("/api/products").json()["total"] == 1


def test_from_selection_without_price_becomes_draft(pclient):
    r = pclient.post("/api/products/from-selection",
                     json={"selection_id": "case-002",
                           "candidate": {"name": "无价候选", "verdict": "go"}})
    p = r.json()["product"]
    assert p["price_cny"] is None and p["status"] == "draft"


def test_from_listing_create_and_dedupe(pclient):
    from app.agents.listing import ProductParams, create_listing_material
    material = create_listing_material(ProductParams(
        product_name="车载内饰清洁湿巾", category="汽车用品",
        target_platform="pinduoduo", price_cny=29.9))
    mid = material["material_id"]

    r = pclient.post("/api/products/from-listing", json={"material_id": mid})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["deduplicated"] is False
    assert data["product"]["source"] == "listing"
    assert data["product"]["listing_id"] == mid
    assert data["product"]["platform"] == "pinduoduo"
    assert data["product"]["price_cny"] == 29.9

    again = pclient.post("/api/products/from-listing", json={"material_id": mid}).json()
    assert again["deduplicated"] is True
    assert again["product"]["id"] == data["product"]["id"]

    missing = pclient.post("/api/products/from-listing", json={"material_id": "mat-nope"})
    assert missing.status_code == 404


def test_csv_import_taobao_format_dedupe_and_failures(pclient):
    r = pclient.post("/api/products/import", json={"csv_text": TAOBAO_CSV})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["total_rows"] == 5
    assert data["created"] == 3
    assert data["skipped_duplicates"] == 1
    assert data["price_updated"] == 0
    assert data["failed"] == 1
    assert data["failures"][0]["row"] == 6
    assert "售价" in data["failures"][0]["reason"]
    assert data["column_mapping"]["price_cny"] == "一口价"

    lst = pclient.get("/api/products").json()
    assert lst["total"] == 3
    assert lst["summary"]["by_source"]["csv_import"] == 3
    assert lst["summary"]["by_status"]["off_sale"] == 1


def test_csv_import_price_change_writes_import_history(pclient):
    pclient.post("/api/products/import", json={"csv_text": TAOBAO_CSV})
    changed = """商品名称,平台,宝贝链接,一口价,拿货价,状态
车载座椅缝隙收纳盒,淘宝,https://item.taobao.com/item.htm?id=1001,¥119.00,55,在售
"""
    r = pclient.post("/api/products/import", json={"csv_text": changed})
    data = r.json()
    assert data["created"] == 0 and data["price_updated"] == 1

    items = pclient.get("/api/products", params={"keyword": "缝隙"}).json()["items"]
    assert len(items) == 1 and items[0]["price_cny"] == 119
    detail = pclient.get(f"/api/products/{items[0]['id']}").json()
    assert len(detail["price_history"]) == 2
    h = detail["price_history"][1]
    assert h["old_price"] == 129 and h["new_price"] == 119 and h["source"] == "import"
    assert detail["cost_cny"] == 55

    # 同价重导：哈希去重跳过
    again = pclient.post("/api/products/import", json={"csv_text": changed}).json()
    assert again["skipped_duplicates"] == 1 and again["price_updated"] == 0


def test_csv_import_missing_columns_rejected(pclient):
    r = pclient.post("/api/products/import", json={"csv_text": "商品名,平台\n某商品,淘宝\n"})
    assert r.status_code == 422 and "售价" in r.json()["detail"]
    r = pclient.post("/api/products/import", json={"csv_text": ""})
    assert r.status_code == 422


def test_adapters_needs_config_with_access_path(pclient):
    data = pclient.get("/api/products/adapters").json()
    assert data["total"] == 4
    by_platform = {a["platform"]: a for a in data["items"]}
    assert by_platform["taobao"]["status"] == "needs_config"
    assert "淘宝开放平台" in by_platform["taobao"]["access_path"]
    assert "拼多多开放平台" in by_platform["pinduoduo"]["access_path"]
    assert "抖音电商开放平台" in by_platform["douyin"]["access_path"]
    assert "京东宙斯" in by_platform["jd"]["access_path"]
    assert "CSV" in data["note"]


# ---------------------------------------------------------------- 渠道 / SKU / PriceWatch

def test_channel_filter_and_counts(pclient):
    _create(pclient)
    _create(pclient, name="淘宝二号", url="https://item.taobao.com/item.htm?id=2002")
    _create(pclient, name="拼多多香薰", platform="pinduoduo",
            url="https://mobile.yangkeduo.com/goods.html?goods_id=9", price_cny=19.9)

    data = pclient.get("/api/products", params={"channel": "taobao"}).json()
    assert data["total"] == 2
    assert all(p["platform"] == "taobao" for p in data["items"])
    channels = {c["value"]: c["count"] for c in data["channels"]}
    assert channels["taobao"] == 2 and channels["pinduoduo"] == 1
    assert data["summary"]["by_channel"]["taobao"] == 2


def test_sku_create_update_price_history(pclient):
    r = _create(pclient, skus=[{"sku_code": "SKU-A", "spec": "黑色",
                                "price_cny": 59, "cost_cny": 25}])
    assert r.json()["skus_added"] == 1
    p = r.json()["product"]
    assert len(p["skus"]) == 1
    sku = p["skus"][0]
    assert sku["sku_code"] == "SKU-A" and sku["price_cny"] == 59

    r2 = pclient.post(f"/api/products/{p['id']}/skus",
                      json={"sku_code": "SKU-B", "spec": "白色", "price_cny": 65})
    assert r2.status_code == 200, r2.text

    r3 = pclient.put(f"/api/products/{p['id']}/skus/{sku['id']}",
                     json={"price_cny": 49})
    assert r3.status_code == 200 and r3.json()["price_cny"] == 49

    detail = pclient.get(f"/api/products/{p['id']}").json()
    assert len(detail["skus"]) == 2
    sku_hist = [h for h in detail["price_history"] if h["sku_id"] == sku["id"]]
    assert len(sku_hist) == 2  # 建档初始价 + 改价
    assert sku_hist[1]["old_price"] == 59 and sku_hist[1]["new_price"] == 49
    assert sku_hist[1]["source"] == "manual"

    bad = pclient.post(f"/api/products/{p['id']}/skus", json={"price_cny": 0})
    assert bad.status_code == 422


def test_csv_import_with_sku_columns(pclient):
    csv_text = """商品名称,平台,宝贝链接,一口价,SKU编码,规格
车载收纳盒,淘宝,https://item.taobao.com/item.htm?id=3001,59,BOX-BLK,黑色
"""
    data = pclient.post("/api/products/import", json={"csv_text": csv_text}).json()
    assert data["created"] == 1 and data["skus_upserted"] == 1
    pid = data["created_ids"][0]
    detail = pclient.get(f"/api/products/{pid}").json()
    assert len(detail["skus"]) == 1
    assert detail["skus"][0]["sku_code"] == "BOX-BLK"


MARKET_SAMPLES = [
    {"title": f"竞品收纳盒{i}", "platform": "taobao", "shop": f"店{i}",
     "price_cny": price}
    for i, price in enumerate([89, 99, 109, 119, 129, 139, 149, 159])
]


def test_price_watch_scan_proposal_approve_applies_price(pclient):
    p = _create(pclient, price_cny=199, cost_cny=80).json()["product"]

    scan = pclient.post("/api/products/price-watch/scan",
                        json={"provided_samples": MARKET_SAMPLES}).json()
    assert scan["scanned"] == 1
    assert scan["proposal_count"] == 1, scan
    prop = scan["proposals"][0]
    assert prop["product_id"] == p["id"]
    assert prop["current_price"] == 199
    assert prop["suggested_price"] < 199
    assert "p75" in prop["basis"]
    assert prop["evidence"]["priced_count"] == 8
    assert prop["margin_impact"]["status"] == "ok"
    assert any(t["tool"] == "selection_deep.price_distribution"
               for t in scan["tool_calls"])

    pending = pclient.get("/api/products/price-watch/proposals",
                          params={"status": "pending"}).json()
    assert pending["total"] == 1

    approved = pclient.post(
        f"/api/products/price-watch/proposals/{prop['id']}/approve",
        json={"approver": "商家本人"}).json()
    assert approved["proposal"]["status"] == "approved"
    assert approved["applied_product"]["price_cny"] == prop["suggested_price"]

    detail = pclient.get(f"/api/products/{p['id']}").json()
    pw_hist = [h for h in detail["price_history"] if h["source"] == "price_watch"]
    assert len(pw_hist) == 1
    assert pw_hist[0]["old_price"] == 199
    assert pw_hist[0]["new_price"] == prop["suggested_price"]

    again = pclient.post(
        f"/api/products/price-watch/proposals/{prop['id']}/approve", json={})
    assert again.status_code == 409


def test_price_watch_reject_keeps_price(pclient):
    p = _create(pclient, price_cny=199, cost_cny=80).json()["product"]
    scan = pclient.post("/api/products/price-watch/scan",
                        json={"provided_samples": MARKET_SAMPLES}).json()
    prop = scan["proposals"][0]
    rejected = pclient.post(
        f"/api/products/price-watch/proposals/{prop['id']}/reject",
        json={"approver": "商家本人", "note": "大促前先不动价"}).json()
    assert rejected["proposal"]["status"] == "rejected"
    assert rejected["proposal"]["decision_note"] == "大促前先不动价"
    detail = pclient.get(f"/api/products/{p['id']}").json()
    assert detail["price_cny"] == 199
    assert not [h for h in detail["price_history"] if h["source"] == "price_watch"]


def test_price_watch_insufficient_samples_no_proposal(pclient):
    _create(pclient, price_cny=199)
    scan = pclient.post("/api/products/price-watch/scan",
                        json={"provided_samples": MARKET_SAMPLES[:2]}).json()
    assert scan["proposal_count"] == 0
    assert len(scan["skipped"]) == 1
    assert "证据不足" in scan["skipped"][0]["reason"]


def test_price_watch_in_band_no_proposal(pclient):
    _create(pclient, price_cny=129, cost_cny=60)
    scan = pclient.post("/api/products/price-watch/scan",
                        json={"provided_samples": MARKET_SAMPLES}).json()
    assert scan["proposal_count"] == 0
    assert "主流带" in scan["skipped"][0]["reason"]
