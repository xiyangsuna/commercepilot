"""淘宝联盟 TOP 薄客户端（DomesticPriceProvider 实现）。

官方 API（只调官方接口，自研签名）：
- 网关 https://eco.taobao.com/router/rest，公共参数 method/app_key/
  timestamp(GMT+8, yyyy-MM-dd HH:mm:ss)/format=json/v=2.0/sign_method=md5
- 签名：MD5(secret + 按 key 排序的 key+value 拼接 + secret) 大写
- 搜索：taobao.tbk.dg.material.optional（adzone_id 必填，q 关键词；
  返回 zk_final_price 折扣价、coupon_amount 券额、volume 近30天销量、
  commission_rate 佣金率、shop_title 店铺）
- 详情：taobao.tbk.item.info.get（num_iids）

密钥经环境变量 TAOBAO_APP_KEY / TAOBAO_APP_SECRET / TAOBAO_ADZONE_ID
注入（淘宝联盟后台 pub.alimama.com 注册应用后获取）；未配置时
needs_key。联盟库无结果返回空列表并由回退链呈现为信号。
"""
import os
from datetime import datetime, timedelta, timezone

from .affiliate_common import AffiliateTransport, cache_get, cache_set, md5_sign, now_iso, parse_price, parse_sales, probe_health
from .cache_layer import key_lock, negcache_check, stamp_from_cache
from .domestic_price import DomesticPriceProvider, ProviderUnavailable

GATEWAY = "https://eco.taobao.com/router/rest"
SUPPORTED_PLATFORMS = ["taobao", "tmall"]


def _timestamp():
    return datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S")


def _coupon_after_price(zk_final_price, coupon_amount, coupon_start_fee):
    zk = parse_price(zk_final_price)
    if zk is None:
        return None, None
    coupon = parse_price(coupon_amount) or 0.0
    threshold = parse_price(coupon_start_fee) or 0.0
    if coupon > 0 and zk >= threshold:
        return round(zk - coupon, 2), coupon
    return zk, 0.0


def normalize_item(raw, fetched_at=None):
    price, coupon = _coupon_after_price(raw.get("zk_final_price"), raw.get("coupon_amount"),
                                        raw.get("coupon_start_fee"))
    platform = "tmall" if str(raw.get("user_type")) == "1" else "taobao"
    return {
        "product_id": str(raw.get("item_id") or ""),
        "title": raw.get("title") or "",
        "price_cny": price,
        "currency": "CNY",
        "platform": platform,
        "url": raw.get("coupon_share_url") or raw.get("item_url") or raw.get("url") or "",
        "sales": parse_sales(raw.get("volume")),
        "shop": raw.get("shop_title") or None,
        "fetched_at": fetched_at or now_iso(),
        "is_demo": False,
        "price_note": "淘宝联盟券后价口径（折扣价-优惠券）" if coupon else "淘宝联盟折扣价口径",
        "source": "taobao-affiliate",
        "commission_rate": parse_price(raw.get("commission_rate")),
        "coupon_amount": coupon,
        "reserve_price": parse_price(raw.get("reserve_price")),
    }


class TaobaoAffiliateProvider(DomesticPriceProvider):
    name = "taobao-affiliate"
    supported_platforms = SUPPORTED_PLATFORMS
    empty_note = "淘宝联盟库无结果（该品类长尾货未参加联盟推广，非接口故障）"

    def __init__(self, transport=None, sleeper=None):
        self._t = AffiliateTransport(transport=transport, sleeper=sleeper)

    def _keys(self):
        return (os.environ.get("TAOBAO_APP_KEY"), os.environ.get("TAOBAO_APP_SECRET"),
                os.environ.get("TAOBAO_ADZONE_ID"))

    def _require_keys(self):
        app_key, secret, adzone = self._keys()
        if not app_key or not secret or not adzone:
            raise ProviderUnavailable(
                "needs_key",
                "淘宝联盟未配置 TAOBAO_APP_KEY/TAOBAO_APP_SECRET/TAOBAO_ADZONE_ID"
                "（淘宝联盟后台 pub.alimama.com 注册应用与推广位后填入）")
        return app_key, secret, adzone

    def _call(self, method, biz_params):
        app_key, secret, _ = self._require_keys()
        params = {"method": method, "app_key": app_key, "timestamp": _timestamp(),
                  "format": "json", "v": "2.0", "sign_method": "md5"}
        params.update({k: str(v) for k, v in biz_params.items() if v is not None})
        params["sign"] = md5_sign(params, secret)
        payload = self._t.post_form(GATEWAY, params, "淘宝联盟")
        if isinstance(payload, dict) and payload.get("error_response"):
            err = payload["error_response"]
            msg = f"淘宝联盟错误 {err.get('code')}: {err.get('msg') or err.get('sub_msg') or ''}"
            if str(err.get("code")) in ("25", "26", "27") or "key" in msg.lower():
                raise ProviderUnavailable("needs_key", msg)
            raise ProviderUnavailable("unreachable", msg)
        return payload

    def search(self, keyword, platform=None, limit=20, force_refresh=False):
        if platform and platform not in SUPPORTED_PLATFORMS:
            raise ProviderUnavailable("unsupported_platform", f"淘宝联盟不支持平台 {platform}")
        _, _, adzone = self._require_keys()
        cache_key = f"tbk-material:{keyword}:{platform or 'all'}:{limit}"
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
            return self._search_live(keyword, platform, adzone, cache_key, limit)

    def _search_live(self, keyword, platform, adzone, cache_key, limit):
        # 不强制 has_coupon：券后价口径由 price_note 逐条明示，强制有券
        # 会系统性缩小样本（无券商品被排除），价格带失真。
        payload = self._call("taobao.tbk.dg.material.optional", {
            "adzone_id": adzone, "q": keyword, "page_no": 1,
            "page_size": min(max(limit, 1), 100), "platform": 2})
        resp = (payload or {}).get("tbk_dg_material_optional_response") or {}
        items_raw = ((resp.get("result_list") or {}).get("map_data")) or []
        fetched = now_iso()
        items = [normalize_item(r, fetched) for r in items_raw]
        if platform:
            items = [i for i in items if i["platform"] == platform]
        items = items[:limit]
        cache_set(cache_key, keyword, platform or "taobao", items)
        return items

    def detail(self, product_id=None, url=None, platform=None):
        if not product_id:
            raise ProviderUnavailable("unreachable", "淘宝联盟详情需 product_id（num_iid）")
        payload = self._call("taobao.tbk.item.info.get",
                             {"num_iids": product_id, "platform": 2})
        resp = (payload or {}).get("tbk_item_info_get_response") or {}
        items_raw = ((resp.get("results") or {}).get("n_tbk_item")) or []
        if not items_raw:
            raise ProviderUnavailable("unreachable", "淘宝联盟详情无结果（商品可能已下架或未参加推广）")
        item = normalize_item(items_raw[0])
        item.update({"description": "", "skus": [], "reviews": [], "reviews_available": False})
        return item

    def health(self):
        app_key, secret, adzone = self._keys()
        if not app_key or not secret or not adzone:
            return {"status": "needs_key",
                    "detail": "未配置 TAOBAO_APP_KEY/TAOBAO_APP_SECRET/TAOBAO_ADZONE_ID（淘宝联盟后台注册）"}
        return probe_health("taobao-affiliate", "已配置淘宝联盟密钥")
