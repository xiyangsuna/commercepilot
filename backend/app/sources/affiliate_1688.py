"""1688 官方 API 薄客户端（DomesticPriceProvider 实现，企业认证门控）。

官方开放平台（open.1688.com）接口形状（按官方文档实现，接入即通路径）：
- 网关：POST https://gw.open.1688.com/openapi/param2/1/{namespace}/
  {apiName}/{appKey}，表单参数 + _aop_timestamp（毫秒）+ _aop_signature
- 签名：HMAC-SHA1(appSecret, apiPath + 按 key 排序的 key+value 拼接)
  小写十六进制；apiPath = param2/1/{namespace}/{apiName}/{appKey}
- 商品搜索：com.alibaba.product / alibaba.product.search
  （keywords/pageNo/pageSize；返回批发价/起订量/供应商）
- 商品详情：com.alibaba.product / alibaba.product.get（productID）

门控语义（诚实标注，不造假连通）：
- 1688 开放平台 AppKey 申请需企业认证（营业执照/个体户执照）。未配置
  ALIBABA_1688_APP_KEY/ALIBABA_1688_APP_SECRET 或未声明企业认证完成
  （ALIBABA_1688_ENTERPRISE_CERTIFIED=1）时，状态 needs_license，
  search/detail 抛 ProviderUnavailable("needs_license")，批发价走商家
  成本配置（手动录入/供应商报价 CSV 导入）。
- 认证完成后填三项 env 即走真实签名调用；签名与解析由契约测试覆盖
  （mock 传输），真实企业账号联调需执照就绪后复验一次并回填证据。
"""
import hashlib
import hmac
import os
import time

from .affiliate_common import AffiliateTransport, cache_get, cache_set, now_iso, parse_price, parse_sales, probe_health
from .cache_layer import key_lock, negcache_check, stamp_from_cache
from .domestic_price import DomesticPriceProvider, ProviderUnavailable

GATEWAY = "https://gw.open.1688.com/openapi"
NAMESPACE = "com.alibaba.product"
SUPPORTED_PLATFORMS = ["1688"]
LICENSE_NOTE = ("1688 官方 API 需企业认证（营业执照/个体户执照）后申请 AppKey，"
                "当前未认证；批发价请走商家成本配置（手动录入/供应商报价 CSV 导入）")


def aop_sign(api_path, params, secret):
    """1688 开放平台签名：HMAC-SHA1(secret, apiPath + 排序 key+value 拼接)。"""
    parts = [api_path]
    for k in sorted(params):
        if k == "_aop_signature":
            continue
        v = params[k]
        if v is None or v == "":
            continue
        parts.append(f"{k}{v}")
    return hmac.new(secret.encode("utf-8"), "".join(parts).encode("utf-8"),
                    hashlib.sha1).hexdigest()


def _first(raw, *names):
    for n in names:
        v = raw.get(n)
        if v not in (None, ""):
            return v
    return None


def normalize_item(raw, fetched_at=None):
    """1688 商品条目 → 统一结构（批发价口径，防御式字段映射）。"""
    if not isinstance(raw, dict):
        return None
    price = parse_price(_first(raw, "price", "salePrice", "wholesalePrice",
                               "productPrice", "priceInfo"))
    if price is None and isinstance(raw.get("skuInfos"), list) and raw["skuInfos"]:
        price = parse_price((raw["skuInfos"][0] or {}).get("price"))
    pid = _first(raw, "productID", "productId", "offerId", "id")
    title = _first(raw, "subject", "title", "productName") or ""
    if not pid and not title:
        return None
    moq = _first(raw, "minOrderQuantity", "startAmount", "moq")
    return {
        "product_id": str(pid or ""),
        "title": str(title),
        "price_cny": price,
        "currency": "CNY",
        "platform": "1688",
        "url": _first(raw, "detailUrl", "productUrl", "url")
               or (f"https://detail.1688.com/offer/{pid}.html" if pid else ""),
        "sales": parse_sales(_first(raw, "sales", "soldCount", "tradeCount")),
        "shop": _first(raw, "companyName", "supplierName", "shopName"),
        "fetched_at": fetched_at or now_iso(),
        "is_demo": False,
        "price_note": "1688 批发价口径（官方 API，企业认证账号）"
                      + (f"；起订量 {moq}" if moq else ""),
        "source": "alibaba-1688-api",
        "min_order_quantity": parse_sales(moq),
    }


def extract_items(payload):
    """防御式提取商品列表（result.toReturn / result.data / data 等形态）。"""
    if not isinstance(payload, dict):
        return []
    result = payload.get("result") or payload.get("data") or {}
    if isinstance(result, list):
        return result
    if isinstance(result, dict):
        for key in ("toReturn", "data", "products", "productList", "list"):
            v = result.get(key)
            if isinstance(v, list):
                return v
            if isinstance(v, dict) and isinstance(v.get("list"), list):
                return v["list"]
    return []


class Alibaba1688Provider(DomesticPriceProvider):
    name = "alibaba-1688-api"
    supported_platforms = SUPPORTED_PLATFORMS
    empty_note = "1688 官方 API 无结果（该品类无工厂供给或未上架批发）"

    def __init__(self, transport=None, sleeper=None):
        self._t = AffiliateTransport(transport=transport, sleeper=sleeper)

    def _keys(self):
        return (os.environ.get("ALIBABA_1688_APP_KEY"),
                os.environ.get("ALIBABA_1688_APP_SECRET"),
                os.environ.get("ALIBABA_1688_ENTERPRISE_CERTIFIED") == "1")

    def _require_license(self):
        app_key, secret, certified = self._keys()
        if not app_key or not secret or not certified:
            raise ProviderUnavailable("needs_license", LICENSE_NOTE)
        return app_key, secret

    def _call(self, api_name, biz_params):
        app_key, secret = self._require_license()
        api_path = f"param2/1/{NAMESPACE}/{api_name}/{app_key}"
        params = {k: str(v) for k, v in biz_params.items() if v is not None}
        params["_aop_timestamp"] = str(int(time.time() * 1000))
        params["_aop_signature"] = aop_sign(api_path, params, secret)
        payload = self._t.post_form(f"{GATEWAY}/{api_path}", params, "1688 官方 API")
        if isinstance(payload, dict):
            err = payload.get("error_message") or payload.get("errorMessage") \
                or payload.get("error")
            code = payload.get("error_code") or payload.get("code")
            if err and str(code) not in ("200", "0", "None"):
                msg = f"1688 官方 API 错误 {code}: {err}"
                if any(k in str(err).lower() for k in ("appkey", "app_key", "signature", "认证", "permission")):
                    raise ProviderUnavailable("needs_license", msg)
                raise ProviderUnavailable("unreachable", msg)
        return payload

    def search(self, keyword, platform=None, limit=20, force_refresh=False):
        if platform and platform not in SUPPORTED_PLATFORMS:
            raise ProviderUnavailable("unsupported_platform", f"1688 官方 API 不支持平台 {platform}")
        self._require_license()
        cache_key = f"1688-api:{keyword}:{limit}"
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
        payload = self._call("alibaba.product.search", {
            "keywords": keyword, "pageNo": 1,
            "pageSize": min(max(limit, 1), 50)})
        fetched = now_iso()
        items = [it for it in (normalize_item(r, fetched)
                               for r in extract_items(payload)) if it][:limit]
        cache_set(cache_key, keyword, "1688", items)
        return items

    def detail(self, product_id=None, url=None, platform=None):
        self._require_license()
        if not product_id:
            raise ProviderUnavailable("unreachable", "1688 详情需 product_id（offerId）")
        payload = self._call("alibaba.product.get", {"productID": product_id})
        raw_items = extract_items(payload)
        raw = raw_items[0] if raw_items else (payload.get("result") or {})
        item = normalize_item(raw if isinstance(raw, dict) else {})
        if not item:
            raise ProviderUnavailable("unreachable", "1688 详情无结果（商品可能已下架）")
        item.update({"description": "", "skus": [], "reviews": [], "reviews_available": False})
        return item

    def health(self):
        app_key, secret, certified = self._keys()
        if not app_key or not secret or not certified:
            return {"status": "needs_license", "detail": LICENSE_NOTE}
        return probe_health("alibaba-1688-api", "已配置 1688 企业认证密钥")
