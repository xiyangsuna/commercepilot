"""商家成本配置测试：CRUD、解析回退链、CSV 导入。"""
import pytest

from app.services import merchant_config as mc


def test_crud_and_resolve(client):
    cfg = mc.upsert_config(platform="淘宝", category="宠物用品", purchase_cost_cny=60,
                           shipping_cny=6, platform_fee_rate=0.05, ad_rate=0.08,
                           return_rate=0.05, return_loss_rate=0.5, supplier="义乌某厂")
    assert cfg["id"] and cfg["source"] == "manual"
    res = mc.resolve("淘宝", "宠物用品", "宠物智能喂食器")
    assert res["config"]["purchase_cost_cny"] == 60
    assert res["matched_by"] == "category"
    assert res["missing_fields"] == []
    # 更新同一键不新增行
    mc.upsert_config(platform="淘宝", category="宠物用品", purchase_cost_cny=55,
                     shipping_cny=6, platform_fee_rate=0.05, ad_rate=0.08,
                     return_rate=0.05, return_loss_rate=0.5)
    assert len(mc.list_configs(platform="淘宝")) == 1
    assert mc.resolve("淘宝", "宠物用品")["config"]["purchase_cost_cny"] == 55
    assert mc.delete_config(cfg["id"]) is True
    # 默认配置包：用户配置删除后回退到默认成本（source=default），不再是空缺。
    after = mc.resolve("淘宝", "宠物用品")["config"]
    assert after is not None and after["source"] == "default"
    assert after["purchase_cost_cny"] == 45


def test_resolve_fallback_chain(client):
    mc.upsert_config(platform="淘宝", category="*", purchase_cost_cny=99, shipping_rate=0.06)
    mc.upsert_config(platform="淘宝", category="宠物用品", purchase_cost_cny=60, shipping_cny=6)
    mc.upsert_config(platform="淘宝", category="宠物用品", product_key="喂食器",
                     purchase_cost_cny=45, shipping_cny=5)
    r = mc.resolve("淘宝", "宠物用品", "宠物智能喂食器大容量")
    assert r["matched_by"] == "product_key" and r["config"]["purchase_cost_cny"] == 45
    r = mc.resolve("淘宝", "宠物用品", "猫砂盆")
    assert r["matched_by"] == "category" and r["config"]["purchase_cost_cny"] == 60
    r = mc.resolve("淘宝", "家居小电", "加湿器")
    assert r["matched_by"] == "platform_default" and r["config"]["purchase_cost_cny"] == 99
    r = mc.resolve("京东", "宠物用品", "喂食器")
    assert r["matched_by"] == "product_key"  # 平台口径不一致时按产品键跨平台命中


def test_resolve_missing_fields(client):
    mc.upsert_config(platform="淘宝", category="宠物用品", purchase_cost_cny=60)
    r = mc.resolve("淘宝", "宠物用品")
    assert "platform_fee_rate" in r["missing_fields"]
    assert "shipping_cny" in r["missing_fields"]
    assert mc.shipping_for(r["config"], 100) is None


def test_validation(client):
    with pytest.raises(ValueError):
        mc.upsert_config(platform="", category="宠物用品", purchase_cost_cny=60)
    with pytest.raises(ValueError):
        mc.upsert_config(platform="淘宝", category="宠物用品", purchase_cost_cny=-1)
    with pytest.raises(ValueError):
        mc.upsert_config(platform="淘宝", category="宠物用品", ad_rate=1.5)


def test_csv_import(client):
    csv_text = ("产品,平台,类目,拿货价,运费,平台扣点,广告占比,退货率,供应商\n"
                "喂食器,淘宝,宠物用品,45,5,5%,8%,5%,义乌某厂\n"
                "饮水机,淘宝,宠物用品,¥38,4,0.05,0.08,0.05,深圳某厂\n"
                "坏行,淘宝,宠物用品,-10,4,5%,8%,5%,坏供应商\n")
    res = mc.import_supplier_csv(csv_text)
    assert res["imported"] == 2 and res["skipped"] == 1
    assert res["errors"] and res["errors"][0]["row"] == 4
    r = mc.resolve("淘宝", "宠物用品", "宠物智能喂食器")
    assert r["config"]["purchase_cost_cny"] == 45
    assert r["config"]["source"] == "csv_import"
    assert r["config"]["platform_fee_rate"] == 0.05
    r2 = mc.resolve("淘宝", "宠物用品", "猫咪饮水机")
    assert r2["config"]["purchase_cost_cny"] == 38


def test_csv_import_bad_header(client):
    res = mc.import_supplier_csv("a,b,c\n1,2,3\n")
    assert res["imported"] == 0 and res["errors"]
    res = mc.import_supplier_csv("")
    assert res["imported"] == 0 and res["errors"]


def test_shipping_rate(client):
    cfg = mc.upsert_config(platform="淘宝", category="宠物用品", purchase_cost_cny=60, shipping_rate=0.06)
    assert mc.shipping_for(cfg, 200) == 12.0
    r = mc.resolve("淘宝", "宠物用品")
    assert "shipping_cny" not in r["missing_fields"]  # 费率运费视为已配置
