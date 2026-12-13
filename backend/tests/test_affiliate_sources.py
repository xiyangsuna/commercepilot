"""官方联盟 API 薄客户端契约测试（全离线 mock）。

覆盖：MD5 签名向量、响应解析（券后价/佣金/销量）、空结果作信号、
needs_key / needs_license、京东权限降级、注册表治理。
真实验证等用户注册后填 AppKey/Secret。
"""
import hashlib
import json

import pytest

from app.sources.affiliate_common import md5_sign
from app.sources.affiliate_taobao import TaobaoAffiliateProvider
from app.sources.affiliate_jd import JdUnionProvider
from app.sources.affiliate_pdd import PddDdkProvider
from app.sources.affiliate_1688 import Alibaba1688Provider
from app.sources.domestic_price import ProviderUnavailable, search_with_fallback


def _expected_sign(params, secret):
    parts = [secret]
    for k in sorted(params):
        if k == "sign" or params[k] in (None, ""):
            continue
        parts.append(f"{k}{params[k]}")
    parts.append(secret)
    return hashlib.md5("".join(parts).encode("utf-8")).hexdigest().upper()


def test_md5_sign_vector():
    params = {"method": "taobao.tbk.dg.material.optional", "app_key": "12345",
              "timestamp": "2026-12-13 19:00:00", "format": "json", "v": "2.0",
              "sign_method": "md5", "q": "宠物用品", "adzone_id": "999"}
    assert md5_sign(params, "secret123") == _expected_sign(params, "secret123")
    assert md5_sign(params, "secret123") == md5_sign(params, "secret123").upper()


# ---------------- 淘宝联盟 ----------------

TB_PAYLOAD = {"tbk_dg_material_optional_response": {"result_list": {"map_data": [
    {"item_id": 111, "title": "宠物智能喂食器 自动定时", "zk_final_price": "199.00",
     "reserve_price": "259.00", "coupon_amount": "30", "coupon_start_fee": "100",
     "volume": 5200, "commission_rate": "5.0", "shop_title": "宠物旗舰店",
     "user_type": 1, "coupon_share_url": "https://example.com/tb/111"},
    {"item_id": 222, "title": "猫咪饮水机 静音", "zk_final_price": "89.00",
     "coupon_amount": "0", "volume": "1.2万", "commission_rate": "8.0",
     "shop_title": "小店", "user_type": 0, "item_url": "https://example.com/tb/222"},
]}}}


def _tb_provider(monkeypatch, payload=TB_PAYLOAD):
    monkeypatch.setenv("TAOBAO_APP_KEY", "k1")
    monkeypatch.setenv("TAOBAO_APP_SECRET", "s1")
    monkeypatch.setenv("TAOBAO_ADZONE_ID", "999")
    monkeypatch.delenv("SHOPME_OFFLINE", raising=False)
    calls = []

    def transport(url, params):
        calls.append((url, dict(params)))
        return 200, payload

    return TaobaoAffiliateProvider(transport=transport, sleeper=lambda s: None), calls


def test_taobao_search_parse_and_sign(client, monkeypatch):
    p, calls = _tb_provider(monkeypatch)
    items = p.search("宠物用品", limit=20)
    assert len(items) == 2
    first = items[0]
    assert first["price_cny"] == 169.0  # 199 - 30 券后价
    assert first["sales"] == 5200
    assert first["platform"] == "tmall" and first["shop"] == "宠物旗舰店"
    assert first["source"] == "taobao-affiliate" and first["is_demo"] is False
    assert items[1]["sales"] == 12000  # 1.2万
    url, params = calls[0]
    assert params["method"] == "taobao.tbk.dg.material.optional"
    assert params["adzone_id"] == "999" and params["q"] == "宠物用品"
    assert params["sign"] == _expected_sign(params, "s1")


def test_taobao_needs_key(client, monkeypatch):
    for e in ("TAOBAO_APP_KEY", "TAOBAO_APP_SECRET", "TAOBAO_ADZONE_ID"):
        monkeypatch.delenv(e, raising=False)
    p = TaobaoAffiliateProvider(transport=lambda u, p: (200, {}))
    assert p.health()["status"] == "needs_key"
    with pytest.raises(ProviderUnavailable) as ei:
        p.search("宠物用品")
    assert ei.value.reason_code == "needs_key"


def test_taobao_empty_is_signal(client, monkeypatch):
    empty = {"tbk_dg_material_optional_response": {"result_list": {"map_data": []}}}
    p, _ = _tb_provider(monkeypatch, payload=empty)
    assert p.search("长尾货") == []
    from app.sources import domestic_price
    monkeypatch.setattr(domestic_price, "PROVIDERS", [p])
    res = search_with_fallback("长尾货")
    assert res["items"] == []
    assert any("联盟库无结果" in n for n in res["data_notes"])


# ---------------- 京东联盟 ----------------

def _jd_payload(items, code=200, message="success"):
    result = {"code": code, "message": message, "data": items}
    return {"jd_union_open_goods_query_response": {"queryResult": json.dumps(result, ensure_ascii=False)}}


JD_ITEM = {"skuId": 9001, "skuName": "车载吸尘器 大吸力", "materialUrl": "https://example.com/jd/9001",
           "priceInfo": {"price": 159.0, "lowestPrice": 139.0},
           "commissionInfo": {"commission": 12.5}, "inOrderCount30Days": 3200,
           "shopInfo": {"shopName": "京东自营"}, "couponInfo": {"couponList": [{"discount": 20, "quota": 100}]},
           "imageInfo": {"imageList": [{"url": "https://example.com/img.jpg"}]}}


def _jd_provider(monkeypatch, handler):
    monkeypatch.setenv("JD_APP_KEY", "jk")
    monkeypatch.setenv("JD_APP_SECRET", "js")
    monkeypatch.delenv("SHOPME_OFFLINE", raising=False)
    calls = []

    def transport(url, params):
        calls.append(dict(params))
        return 200, handler(params)

    return JdUnionProvider(transport=transport, sleeper=lambda s: None), calls


def test_jd_search_parse_and_sign(client, monkeypatch):
    p, calls = _jd_provider(monkeypatch, lambda params: _jd_payload([JD_ITEM]))
    items = p.search("车载吸尘器")
    assert len(items) == 1
    it = items[0]
    assert it["price_cny"] == 119.0  # 139 - 20 券后价
    assert it["sales"] == 3200 and it["shop"] == "京东自营" and it["platform"] == "jd"
    assert calls[0]["method"] == "jd.union.open.goods.query"
    assert calls[0]["sign"] == _expected_sign(calls[0], "js")
    dto = json.loads(calls[0]["param_json"])["goodsReqDTO"]
    assert dto["keyword"] == "车载吸尘器"


def test_jd_permission_fallback_jingfen(client, monkeypatch):
    def handler(params):
        if params["method"] == "jd.union.open.goods.query":
            return _jd_payload([], code=403, message="关键词接口权限未申请")
        return {"jd_union_open_goods_jingfen_query_response": {
            "queryResult": json.dumps({"code": 200, "data": [JD_ITEM,
                {**JD_ITEM, "skuId": 9002, "skuName": "无关商品"}]}, ensure_ascii=False)}}

    p, calls = _jd_provider(monkeypatch, handler)
    items = p.search("车载吸尘器")
    assert [c["method"] for c in calls] == ["jd.union.open.goods.query",
                                            "jd.union.open.goods.jingfen.query"]
    assert len(items) == 1 and "jingfen" in items[0]["via"]  # 按标题过滤 + 明示降级


def test_jd_needs_key(client, monkeypatch):
    monkeypatch.delenv("JD_APP_KEY", raising=False)
    monkeypatch.delenv("JD_APP_SECRET", raising=False)
    p = JdUnionProvider(transport=lambda u, p: (200, {}))
    assert p.health()["status"] == "needs_key"
    with pytest.raises(ProviderUnavailable):
        p.search("车载吸尘器")


# ---------------- 多多进宝 ----------------

PDD_PAYLOAD = {"goods_search_response": {"goods_list": [
    {"goods_id": 7001, "goods_sign": "sign7001", "goods_name": "座椅缝隙收纳盒",
     "min_group_price": 2590, "coupon_discount": 500, "sales_tip": "10万+",
     "promotion_rate": 150, "mall_name": "车品专营店",
     "goods_image_url": "https://example.com/pdd/7001.jpg"}]}}


def _pdd_provider(monkeypatch, payload=PDD_PAYLOAD):
    monkeypatch.setenv("PDD_CLIENT_ID", "cid")
    monkeypatch.setenv("PDD_CLIENT_SECRET", "csecret")
    monkeypatch.setenv("PDD_PID", "pid1")
    monkeypatch.delenv("SHOPME_OFFLINE", raising=False)
    calls = []

    def transport(url, params):
        calls.append(dict(params))
        return 200, payload

    return PddDdkProvider(transport=transport, sleeper=lambda s: None), calls


def test_pdd_search_parse_and_sign(client, monkeypatch):
    p, calls = _pdd_provider(monkeypatch)
    items = p.search("座椅收纳")
    assert len(items) == 1
    it = items[0]
    assert it["price_cny"] == 20.9  # (2590-500)/100 券后拼单价
    assert it["sales"] == 100000
    assert it["commission_rate"] == 15.0
    assert it["platform"] == "pdd" and it["shop"] == "车品专营店"
    assert calls[0]["type"] == "pdd.ddk.goods.search"
    assert calls[0]["sign"] == _expected_sign(calls[0], "csecret")


def test_pdd_empty_signal_and_needs_key(client, monkeypatch):
    p, _ = _pdd_provider(monkeypatch, payload={"goods_search_response": {"goods_list": []}})
    assert p.search("车载冰箱") == []  # 3C 大件联盟库空结果：信号非报错
    monkeypatch.delenv("PDD_CLIENT_ID", raising=False)
    p2 = PddDdkProvider(transport=lambda u, p: (200, {}))
    assert p2.health()["status"] == "needs_key"


# ---------------- 1688 / 注册表治理 ----------------

def test_1688_needs_license(client):
    p = Alibaba1688Provider()
    assert p.health()["status"] == "needs_license"
    with pytest.raises(ProviderUnavailable) as ei:
        p.search("宠物用品", platform="1688")
    assert ei.value.reason_code == "needs_license"


def test_registry_governance(client):
    from app.sources.registry import list_sources
    items = {s["id"]: s for s in list_sources()["items"]}
    assert "mediacrawler" not in items  # 死项目适配器已摘除
    for sid in ("taobao-affiliate", "jd-union", "pdd-ddk"):
        assert items[sid]["status"] == "needs_key"
    assert items["alibaba-1688-api"]["status"] == "needs_license"
    assert "补充源" in items["shopme"]["name"] or "补充源" in items["shopme"]["detail"]


def test_affiliate_primary_in_fallback_chain(client, monkeypatch):
    from app.sources import domestic_price
    names = [p.name for p in domestic_price.get_providers()]
    assert names[:3] == ["taobao-affiliate", "jd-union", "pdd-ddk"]
    assert names.index("shopme") > names.index("suning")  # Shopme 补充源排在苏宁之后
