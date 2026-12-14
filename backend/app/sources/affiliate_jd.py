"""京东联盟薄客户端（DomesticPriceProvider 实现）。

官方 API（只调官方接口，自研签名）：
- 网关 https://api.jd.com/routerjson，公共参数 app_key/method/
  timestamp/format=json/v=1.0/sign_method=md5/param_json
- 签名：MD5(secret + 按 key 排序的 key+value 拼接 + secret) 大写
- 关键词搜索：jd.union.open.goods.query（需申请权限；未获批时
  自动降级 jd.union.open.goods.jingfen.query 精选并按标题过滤，明示降级）
- 返回 priceInfo 价格、commissionInfo 佣金、inOrderCount30Days
  近30天引单量、shopInfo 店铺、couponInfo 优惠券

密钥经环境变量 JD_APP_KEY / JD_APP_SECRET 注入（京东联盟
union.jd.com 注册应用后获取）；未配置时 needs_key。
"""
import json
import os
from datetime import datetime, timedelta, timezone

from .affiliate_common import AffiliateTransport, cache_get, cache_set, md5_sign, now_iso, parse_price, parse_sales, probe_health
from .cache_layer import key_lock, negcache_check, stamp_from_cache
from .domestic_price import DomesticPriceProvider, ProviderUnavailable

GATEWAY = "https://api.jd.com/routerjson"
SUPPORTED_PLATFORMS = ["jd"]
JINGFEN_ELITE_ID = 1  # 好券商品频道


def _timestamp():
    return datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S")


def _coupon_after_price(raw):
    price_info = raw.get("priceInfo") or {}
    price = parse_price(price_info.get("lowestPrice") or price_info.get("price"))
    if price is None:
        return None, 0.0
    coupon = 0.0
    for c in (raw.get("couponInfo") or {}).get("couponList") or []:
        discount = parse_price(c.get("discount")) or 0.0
        quota = parse_price(c.get("quota")) or 0.0
        if price >= quota and discount > coupon:
            coupon = discount
    return round(price - coupon, 2), coupon


def normalize_item(raw, fetched_at=None, via="goods.query"):
    price, coupon = _coupon_after_price(raw)
    commission = (raw.get("commissionInfo") or {}).get("commission")
    images = ((raw.get("imageInfo") or {}).get("imageList")) or []
    return {
        "product_id": str(raw.get("skuId") or ""),
        "title": raw.get("skuName") or "",
        "price_cny": price,
        "currency": "CNY",
        "platform": "jd",
        "url": raw.get("materialUrl") or (images[0].get("url") if images else "") or "",
        "sales": parse_sales(raw.get("inOrderCount30Days")),
        "shop": (raw.get("shopInfo") or {}).get("shopName") or None,
        "fetched_at": fetched_at or now_iso(),
        "is_demo": False,
        "price_note": "京东联盟券后价口径" if coupon else "京东联盟到手价口径",
        "source": "jd-union",
        "commission": parse_price(commission),
        "coupon_amount": coupon,
        "via": via,
    }


def _is_permission_error(code, msg):
    text = f"{code} {msg}".lower()
    return any(k in text for k in ("permission", "权限", "未申请", "not authorized", "403"))


class JdUnionProvider(DomesticPriceProvider):
    name = "jd-union"
    supported_platforms = SUPPORTED_PLATFORMS
    empty_note = "京东联盟库无结果（该品类长尾货未参加联盟推广，非接口故障）"

    def __init__(self, transport=None, sleeper=None):
        self._t = AffiliateTransport(transport=transport, sleeper=sleeper)

    def _keys(self):
        return os.environ.get("JD_APP_KEY"), os.environ.get("JD_APP_SECRET")

    def _require_keys(self):
        app_key, secret = self._keys()
        if not app_key or not secret:
            raise ProviderUnavailable(
                "needs_key",
                "京东联盟未配置 JD_APP_KEY/JD_APP_SECRET（京东联盟 union.jd.com 注册应用后填入）")
        return app_key, secret

    def _call(self, method, dto):
        app_key, secret = self._require_keys()
        params = {"app_key": app_key, "method": method, "timestamp": _timestamp(),
                  "format": "json", "v": "1.0", "sign_method": "md5",
                  "param_json": json.dumps({"goodsReqDTO": dto}, ensure_ascii=False)}
        params["sign"] = md5_sign(params, secret)
        payload = self._t.post_form(GATEWAY, params, "京东联盟")
        resp_key = method.replace(".", "_") + "_response"
        resp = (payload or {}).get(resp_key) or {}
        result_raw = resp.get("queryResult") or resp.get("getResult") or {}
        if isinstance(result_raw, str):
            try:
                result = json.loads(result_raw)
            except ValueError:
                result = {}
        else:
            result = result_raw or {}
        code = result.get("code")
        if code not in (200, "200", None) or (payload or {}).get("error_response"):
            err = (payload or {}).get("error_response") or {}
            msg = result.get("message") or err.get("msg") or str(code)
            if _is_permission_error(code, msg):
                raise ProviderUnavailable("permission_denied", f"京东联盟权限未获批: {msg}")
            raise ProviderUnavailable("unreachable", f"京东联盟错误 {code}: {msg}")
        return result.get("data") or []

    def search(self, keyword, platform=None, limit=20, force_refresh=False):
        if platform and platform not in SUPPORTED_PLATFORMS:
            raise ProviderUnavailable("unsupported_platform", f"京东联盟不支持平台 {platform}")
        self._require_keys()
        cache_key = f"jd-union:{keyword}:{limit}"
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
            return self._search_live(keyword, cache_key, limit)

    def _search_live(self, keyword, cache_key, limit):
        via = "goods.query"
        try:
            data = self._call("jd.union.open.goods.query", {
                "keyword": keyword, "pageIndex": 1, "pageSize": min(max(limit, 1), 50),
                "sortName": "inOrderCount30Days", "sort": "desc"})
        except ProviderUnavailable as e:
            if e.reason_code != "permission_denied":
                raise
            # 关键词权限未获批：降级精选频道并按标题过滤，明示降级
            via = "jingfen.query(降级)"
            data = self._call("jd.union.open.goods.jingfen.query", {
                "eliteId": JINGFEN_ELITE_ID, "pageIndex": 1,
                "pageSize": min(max(limit * 2, 20), 50), "sortName": "inOrderCount30Days", "sort": "desc"})
            kw = keyword.replace(" ", "")
            data = [d for d in data if kw in (d.get("skuName") or "").replace(" ", "")]
        fetched = now_iso()
        items = [normalize_item(r, fetched, via=via) for r in data][:limit]
        cache_set(cache_key, keyword, "jd", items)
        return items

    def detail(self, product_id=None, url=None, platform=None):
        if not product_id:
            raise ProviderUnavailable("unreachable", "京东联盟详情需 product_id（skuId）")
        data = self._call("jd.union.open.goods.query", {"skuIds": [int(product_id)] if str(product_id).isdigit() else [product_id]})
        if not data:
            raise ProviderUnavailable("unreachable", "京东联盟详情无结果（商品可能已下架或未参加推广）")
        item = normalize_item(data[0])
        item.update({"description": "", "skus": [], "reviews": [], "reviews_available": False})
        return item

    def health(self):
        app_key, secret = self._keys()
        if not app_key or not secret:
            return {"status": "needs_key", "detail": "未配置 JD_APP_KEY/JD_APP_SECRET（京东联盟注册）"}
        return probe_health("jd-union", "已配置京东联盟密钥（关键词接口需单独申请权限）")
