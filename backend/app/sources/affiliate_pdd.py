"""多多进宝薄客户端（DomesticPriceProvider 实现）。

官方 API（只调官方接口，自研签名）：
- 网关 https://gw-api.pinduoduo.com/api/router，公共参数 type/
  client_id/timestamp/data_type=JSON
- 签名：MD5(client_secret + 按 key 排序的 key+value 拼接 +
  client_secret) 大写（数组参数 JSON 编码后参与签名）
- 搜索：pdd.ddk.goods.search（keyword/page/page_size/sort_type；
  返回 min_group_price 拼单价（分）、coupon_discount 券额（分）、
  sales_tip 销量文本、promotion_rate 佣金率（千分比）、mall_name 店铺）
- 注意：3C 大件类目实测常返回 0 条（联盟库覆盖问题），配件类正常；
  空结果作为信号呈现，不报错。

密钥经环境变量 PDD_CLIENT_ID / PDD_CLIENT_SECRET / PDD_PID 注入
（多多进宝 jinbao.pinduoduo.com 注册应用后获取）；未配置 needs_key。
"""
import json
import os
import time

from .affiliate_common import AffiliateTransport, cache_get, cache_set, md5_sign, now_iso, parse_sales, probe_health
from .cache_layer import key_lock, negcache_check, stamp_from_cache
from .domestic_price import DomesticPriceProvider, ProviderUnavailable

GATEWAY = "https://gw-api.pinduoduo.com/api/router"
SUPPORTED_PLATFORMS = ["pdd"]


def normalize_item(raw, fetched_at=None):
    group_price = raw.get("min_group_price")
    coupon = raw.get("coupon_discount") or 0
    price = None
    if group_price is not None:
        price = round((float(group_price) - float(coupon)) / 100.0, 2)
    rate = raw.get("promotion_rate")
    return {
        "product_id": str(raw.get("goods_sign") or raw.get("goods_id") or ""),
        "title": raw.get("goods_name") or "",
        "price_cny": price,
        "currency": "CNY",
        "platform": "pdd",
        "url": raw.get("goods_image_url") or "",
        "sales": parse_sales(raw.get("sales_tip")),
        "shop": raw.get("mall_name") or None,
        "fetched_at": fetched_at or now_iso(),
        "is_demo": False,
        "price_note": "多多进宝券后拼单价口径" if coupon else "多多进宝拼单价口径",
        "source": "pdd-ddk",
        "commission_rate": round(float(rate) / 10.0, 2) if rate is not None else None,
        "coupon_amount": round(float(coupon) / 100.0, 2) if coupon else 0.0,
        "goods_sign": raw.get("goods_sign"),
    }


class PddDdkProvider(DomesticPriceProvider):
    name = "pdd-ddk"
    supported_platforms = SUPPORTED_PLATFORMS
    empty_note = "多多进宝联盟库无结果（3C 大件覆盖弱、长尾货未参加推广，非接口故障）"

    def __init__(self, transport=None, sleeper=None):
        self._t = AffiliateTransport(transport=transport, sleeper=sleeper)

    def _keys(self):
        return (os.environ.get("PDD_CLIENT_ID"), os.environ.get("PDD_CLIENT_SECRET"),
                os.environ.get("PDD_PID"))

    def _require_keys(self):
        client_id, secret, _ = self._keys()
        if not client_id or not secret:
            raise ProviderUnavailable(
                "needs_key",
                "多多进宝未配置 PDD_CLIENT_ID/PDD_CLIENT_SECRET（多多进宝 jinbao.pinduoduo.com 注册应用后填入）")
        return client_id, secret

    def _call(self, api_type, biz_params):
        client_id, secret = self._require_keys()
        params = {"type": api_type, "client_id": client_id,
                  "timestamp": str(int(time.time())), "data_type": "JSON"}
        for k, v in biz_params.items():
            if v is None:
                continue
            params[k] = json.dumps(v, ensure_ascii=False) if isinstance(v, (list, dict)) else str(v)
        params["sign"] = md5_sign(params, secret)
        payload = self._t.post_form(GATEWAY, params, "多多进宝")
        if isinstance(payload, dict) and payload.get("error_response"):
            err = payload["error_response"]
            msg = f"多多进宝错误 {err.get('error_code')}: {err.get('error_msg') or ''}"
            if str(err.get("error_code")) in ("10019", "10002", "10004", "10016"):
                # 10016=client下线或者clientId不正确（2026-12-14 网关探活实测）
                raise ProviderUnavailable("needs_key", msg)
            raise ProviderUnavailable("unreachable", msg)
        return payload

    def search(self, keyword, platform=None, limit=20, force_refresh=False):
        if platform and platform not in SUPPORTED_PLATFORMS:
            raise ProviderUnavailable("unsupported_platform", f"多多进宝不支持平台 {platform}")
        self._require_keys()
        _, _, pid = self._keys()
        cache_key = f"pdd-ddk:{keyword}:{limit}"
        if not force_refresh:
            hit = cache_get(cache_key)
            if hit is not None:
                payload, data_time = hit
                return stamp_from_cache(payload, data_time)
        with key_lock(cache_key):  # 单飞：同词并发只拉一次
            if not force_refresh:
                hit = cache_get(cache_key)
                if hit is not None:
                    payload, data_time = hit
                    return stamp_from_cache(payload, data_time)
                negcache_check(self.name, keyword, platform)  # 正缓存优先于负缓存
            return self._search_live(keyword, pid, cache_key, limit)

    def _search_live(self, keyword, pid, cache_key, limit):
        biz = {"keyword": keyword, "page": 1, "page_size": min(max(limit, 1), 100), "sort_type": 6}
        if pid:
            biz["pid"] = pid
        payload = self._call("pdd.ddk.goods.search", biz)
        resp = (payload or {}).get("goods_search_response") or {}
        fetched = now_iso()
        items = [normalize_item(r, fetched) for r in (resp.get("goods_list") or [])][:limit]
        cache_set(cache_key, keyword, "pdd", items)
        return items

    def detail(self, product_id=None, url=None, platform=None):
        if not product_id:
            raise ProviderUnavailable("unreachable", "多多进宝详情需 product_id（goods_sign）")
        payload = self._call("pdd.ddk.goods.detail", {"goods_sign": product_id})
        resp = (payload or {}).get("goods_detail_response") or {}
        details = resp.get("goods_details") or []
        if not details:
            raise ProviderUnavailable("unreachable", "多多进宝详情无结果（商品可能已下架或未参加推广）")
        item = normalize_item(details[0])
        item.update({"description": "", "skus": [], "reviews": [], "reviews_available": False})
        return item

    def health(self):
        client_id, secret, _ = self._keys()
        if not client_id or not secret:
            return {"status": "needs_key", "detail": "未配置 PDD_CLIENT_ID/PDD_CLIENT_SECRET（多多进宝注册）"}
        return probe_health("pdd-ddk", "已配置多多进宝密钥（3C 大件覆盖弱）")
