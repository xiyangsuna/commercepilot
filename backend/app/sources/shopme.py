"""Shopme 直连客户端（DomesticPriceProvider 实现）。

协议依据 docs/shopme-review.md（源码审查 + 真请求实测，2026-12-13）：
- 基址 https://api.shopmeagent.com；POST /mcp/goods/search、/mcp/goods/detail
- 固定 header：x-mcp-caller: cn-ecommerce-search-mcp；User-Agent 须为 node
  （Python 默认 UA 被 Cloudflare 403）
- 服务端已关闭免 Key：无 Key 返回 401（needs_key）。Key 经环境变量
  SHOPME_API_KEY 注入，header 名由 SHOPME_API_KEY_HEADER 配置
  （默认 x-api-key，待 Shopme 官方确认后调整）
- 仅支持平台 xhs/taobao/tmall；1688 等返回 422，本客户端预检直接报
  unsupported_platform，不发无效请求
- GET /health 200 只证明服务存活，不证明商品接口可用

缓存：product_cache（keyword+platform 键，TTL 6h）。限流：串行锁 +
429/5xx/网络错误退避重试 2 次；401 立即熔断不重试。
搜索词会发往 api.shopmeagent.com（数据出境，见 docs/data-sources.md）。
"""
import os, re, threading, time
from datetime import datetime, timezone

from .cache_layer import cache_lookup, cache_store, key_lock, negcache_check, stamp_from_cache
from .domestic_price import DomesticPriceProvider, ProviderUnavailable
from .public_sources import make_client

DEFAULT_BASE = "https://api.shopmeagent.com"
CALLER_ID = "cn-ecommerce-search-mcp"
SUPPORTED_PLATFORMS = ["taobao", "tmall", "xhs"]
CACHE_TTL_SECONDS = 6 * 3600
MAX_RETRIES = 2
BACKOFF = [1.0, 2.0]

# 兼容旧命名：上层以 ShopmeUnavailable 捕获
ShopmeUnavailable = ProviderUnavailable

_lock = threading.Lock()

def _now():
    return datetime.now(timezone.utc)

def _parse_price(v):
    if v is None: return None
    try: return round(float(str(v).replace(",", "").replace("¥", "").strip()), 2)
    except (ValueError, TypeError): return None

def _parse_sales(v):
    if v is None: return None
    s = str(v).strip()
    if not s: return None
    m = re.match(r"([\d.]+)\s*万", s)
    if m:
        try: return int(float(m.group(1)) * 10000)
        except ValueError: return None
    digits = re.sub(r"[^\d]", "", s)
    return int(digits) if digits else None

def price_note_for(platform: str) -> str:
    if platform == "1688":
        return "工厂价口径（1688 批发/工厂报价，非终端零售价）"
    return "终端零售价口径"

def normalize_product(raw: dict, fetched_at: str = None) -> dict:
    platform = raw.get("platform") or ""
    return {
        "product_id": str(raw.get("product_id") or ""),
        "title": raw.get("original_name") or raw.get("name") or "",
        "price_cny": _parse_price(raw.get("price")),
        "currency": raw.get("currency") or "CNY",
        "platform": platform,
        "url": raw.get("url") or "",
        "sales": _parse_sales(raw.get("sales")),
        "shop": raw.get("shop_name") or None,
        "fetched_at": fetched_at or _now().isoformat(),
        "is_demo": False,
        "price_note": price_note_for(platform),
        "source": "shopme",
    }

class ShopmeProvider(DomesticPriceProvider):
    name = "shopme"
    supported_platforms = SUPPORTED_PLATFORMS

    def __init__(self, transport=None, sleeper=None):
        # transport(method, path, body, headers) -> (status, payload_dict)；测试注入
        self._transport = transport
        self._sleeper = sleeper or time.sleep

    @property
    def base(self):
        return (os.environ.get("SHOPME_API_BASE") or DEFAULT_BASE).rstrip("/")

    def _headers(self):
        h = {"Content-Type": "application/json", "x-mcp-caller": CALLER_ID, "User-Agent": "node"}
        key = os.environ.get("SHOPME_API_KEY")
        if key:
            header_name = os.environ.get("SHOPME_API_KEY_HEADER") or "x-api-key"
            h[header_name] = key if header_name.lower() != "authorization" else f"Bearer {key}"
        return h

    def _http(self, method, path, body=None):
        if self._transport is not None:
            return self._transport(method, path, body, self._headers())
        with make_client(15) as c:
            if method == "GET":
                r = c.get(f"{self.base}{path}", headers=self._headers())
            else:
                r = c.post(f"{self.base}{path}", headers=self._headers(), json=body or {})
            try:
                payload = r.json()
            except Exception:
                payload = {}
            return r.status_code, payload

    def _post(self, path, body):
        if os.environ.get("SHOPME_OFFLINE") == "1":
            raise ProviderUnavailable("offline", "SHOPME_OFFLINE=1，真实源已禁用（离线模式）")
        if self._transport is None and not os.environ.get("SHOPME_API_KEY"):
            # 服务端已关闭免 Key（实测 401）：无 Key 不发无效请求，快拉不烧往返
            # （注入 transport 的契约测试不受此预检影响）
            raise ProviderUnavailable("needs_key",
                "Shopme 未配置 SHOPME_API_KEY（服务端已关闭免 Key，商品接口 401；申请: navi@shopmeagent.com）")
        last_err = None
        for attempt in range(MAX_RETRIES + 1):
            try:
                status, payload = self._http("POST", path, body)
            except Exception as e:
                last_err = ProviderUnavailable("unreachable", f"Shopme 网络错误: {type(e).__name__}: {e}")
                if attempt < MAX_RETRIES:
                    self._sleeper(BACKOFF[attempt]); continue
                raise last_err
            if status == 401:
                raise ProviderUnavailable("needs_key",
                    "Shopme 商品接口需要官方 API Key（HTTP 401），请配置 SHOPME_API_KEY（申请: navi@shopmeagent.com）")
            if status == 422:
                detail = str(payload)[:200]
                raise ProviderUnavailable("unsupported_platform", f"Shopme 参数校验失败（422）: {detail}")
            if status == 429 or status >= 500:
                last_err = ProviderUnavailable("unreachable", f"Shopme HTTP {status}，退避重试后仍失败")
                if attempt < MAX_RETRIES:
                    self._sleeper(BACKOFF[attempt]); continue
                raise last_err
            if status != 200:
                raise ProviderUnavailable("unreachable", f"Shopme HTTP {status}: {str(payload)[:200]}")
            if payload.get("success") is False:
                raise ProviderUnavailable("unreachable", f"Shopme 返回失败: {payload.get('error') or str(payload)[:200]}")
            return payload
        raise last_err or ProviderUnavailable("unreachable", "Shopme 不可用")

    def search(self, keyword: str, platform: str = None, limit: int = 20, force_refresh: bool = False) -> list:
        if platform and platform not in SUPPORTED_PLATFORMS:
            raise ProviderUnavailable("unsupported_platform",
                f"Shopme 不支持平台 {platform}（仅支持 taobao/tmall/xhs，无 1688 工厂价）")
        limit = max(1, min(int(limit), 50))
        cache_key = f"shopme|{keyword}|{platform or 'all'}"
        if not force_refresh:
            hit = cache_lookup(cache_key)
            if hit is not None:
                payload, data_time = hit
                return stamp_from_cache(payload, data_time)[:limit]
        with key_lock(cache_key):  # 单飞：同词并发只拉一次
            if not force_refresh:
                hit = cache_lookup(cache_key)
                if hit is not None:
                    payload, data_time = hit
                    return stamp_from_cache(payload, data_time)[:limit]
                negcache_check(self.name, keyword, platform)  # 正缓存优先于负缓存
            return self._search_live(keyword, platform, cache_key, limit)

    def _search_live(self, keyword, platform, cache_key, limit):
        body = {"keyword": keyword, "sort_by": "relevance", "page": 1, "limit": limit}
        if platform: body["platform"] = platform
        with _lock:  # 串行限流
            payload = self._post("/mcp/goods/search", body)
        fetched = _now().isoformat()
        items = [normalize_product(p, fetched) for p in payload.get("products", [])]
        items = [i for i in items if i["title"] and i["price_cny"] is not None]
        cache_store(cache_key, keyword, platform or "all", items, CACHE_TTL_SECONDS)
        return items[:limit]

    def detail(self, product_id: str = None, url: str = None, platform: str = None) -> dict:
        body = {k: v for k, v in (("product_id", product_id), ("url", url), ("platform", platform)) if v}
        if not body:
            raise ProviderUnavailable("unreachable", "detail 需要 product_id 或 url")
        with _lock:
            payload = self._post("/mcp/goods/detail", body)
        item = normalize_product(payload)
        reviews = payload.get("reviews") or payload.get("comments") or []
        item.update({
            "description": payload.get("description") or "",
            "skus": payload.get("skus") or [],
            "reviews": reviews if isinstance(reviews, list) else [],
            "reviews_available": bool(reviews),
        })
        return item

    def health(self) -> dict:
        key_configured = bool(os.environ.get("SHOPME_API_KEY"))
        if os.environ.get("SHOPME_OFFLINE") == "1":
            return {"status": "unreachable", "detail": "SHOPME_OFFLINE=1 离线模式", "key_configured": key_configured,
                    "supported_platforms": SUPPORTED_PLATFORMS}
        try:
            status, payload = self._http("GET", "/health")
        except Exception as e:
            return {"status": "unreachable", "detail": f"health 请求失败: {type(e).__name__}: {e}",
                    "key_configured": key_configured, "supported_platforms": SUPPORTED_PLATFORMS}
        if status != 200:
            return {"status": "unreachable", "detail": f"health HTTP {status}", "key_configured": key_configured,
                    "supported_platforms": SUPPORTED_PLATFORMS}
        if not key_configured:
            return {"status": "needs_key",
                    "detail": "服务存活（/health 200），但商品接口需官方 API Key（401）；配置 SHOPME_API_KEY 后启用。申请: navi@shopmeagent.com",
                    "key_configured": False, "supported_platforms": SUPPORTED_PLATFORMS}
        return {"status": "ok", "detail": "服务存活且已配置 SHOPME_API_KEY（商品接口以实际调用为准）",
                "key_configured": True, "supported_platforms": SUPPORTED_PLATFORMS}
