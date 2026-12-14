"""苏宁易购搜索 SSR 商品源（DomesticPriceProvider 实现）。

探针依据 docs/v02-domestic-price-probe.md：search.suning.com/{keyword}/
服务端渲染，标题/品牌/商品链接免登录可得；价格异步加载，旧价格接口
已 404。本实现解析 SSR 标题集，并尝试从页面内嵌 JSON 提取价格：
取到则填 price_cny（标注苏宁零售价口径），取不到 price_cny=None +
price_note 明示，绝不猜价。低频（串行+间隔≥3s）+ 缓存 TTL 6h。
"""
import os, re, threading, time
from datetime import datetime, timezone
from urllib.parse import quote

from .cache_layer import cache_lookup, cache_store, key_lock, negcache_check, stamp_from_cache
from .domestic_price import DomesticPriceProvider, ProviderUnavailable
from .public_sources import make_client

CACHE_TTL_SECONDS = 6 * 3600
MIN_INTERVAL_S = 3.0
PRICE_MISSING_NOTE = "苏宁页价格异步加载未取到"
PRICE_FOUND_NOTE = "苏宁零售价口径（页面内嵌数据，非全网均价）"

_lock = threading.Lock()
_last_call = {"at": 0.0}

def _now(): return datetime.now(timezone.utc)

def _strip_tags(html: str) -> str:
    text = re.sub(r"<[^>]+>", " ", html or "")
    return re.sub(r"\s+", " ", text).strip()

def _extract_prices(html: str) -> dict:
    """从内嵌 JSON 中按 partNumber 邻近提取价格。返回 {partNumber: price}。"""
    prices = {}
    # 形态1: "partNumber":"123"... "price":"259.00"（同一 JSON 对象邻近）
    for m in re.finditer(r'"(?:partNumber|partnumber|skuId)"\s*:\s*"?(\d{6,})"?.{0,400}?"(?:price|salePrice|finalPrice)"\s*:\s*"?([\d]+\.?\d*)', html, re.S):
        try: prices[m.group(1)] = float(m.group(2))
        except ValueError: pass
    # 形态2: "price":259.00 ... "partNumber":"123"
    for m in re.finditer(r'"(?:price|salePrice|finalPrice)"\s*:\s*"?([\d]+\.?\d*)"?.{0,400}?"(?:partNumber|partnumber|skuId)"\s*:\s*"?(\d{6,})', html, re.S):
        try: prices.setdefault(m.group(2), float(m.group(1)))
        except ValueError: pass
    return prices

_UI_CHROME = ("评价", "对比", "关注", "加入购物车", "取消")

def parse_search_html(html: str, keyword: str, fetched_at: str = None) -> list:
    fetched_at = fetched_at or _now().isoformat()
    prices = _extract_prices(html)
    items = []
    seen = set()
    # 主路径：<li class="item-wrap {shopId}-{partNumber}"> 商品块
    for m in re.finditer(r'<li[^>]*class="[^"]*item-wrap\s+(\d+)-(\d+)[^"]*"[^>]*>(.*?)</li>', html, re.S | re.I):
        shop_id, part_number, block = m.group(1), m.group(2), m.group(3)
        if part_number in seen:
            continue
        anchors = [_strip_tags(a) for a in re.findall(r'<a[^>]*>(.*?)</a>', block, re.S | re.I)]
        title_candidates = [a for a in anchors if len(a) >= 8 and not any(u in a for u in _UI_CHROME)]
        title = max(title_candidates, key=len) if title_candidates else ""
        if len(title) < 8:
            continue
        seen.add(part_number)
        shop = next((a for a in anchors if a.endswith("店") and len(a) <= 20), None)
        rev = re.search(r"(\d+)\s*评价", block)
        price = prices.get(part_number)
        items.append({
            "product_id": part_number, "title": title,
            "price_cny": price, "currency": "CNY", "platform": "suning",
            "url": f"https://product.suning.com/{shop_id}/{part_number}.html",
            "sales": None, "shop": shop, "brand": title.split(" ")[0][:12],
            "shop_id": shop_id, "review_count": int(rev.group(1)) if rev else None,
            "fetched_at": fetched_at, "is_demo": False,
            "price_note": PRICE_FOUND_NOTE if price is not None else PRICE_MISSING_NOTE,
            "source": "suning",
        })
    if items:
        return items
    # 兜底：锚点直解
    anchor_re = re.compile(
        r'<a[^>]+href="[^"]*product\.suning\.com/(\d+)/(\d+)\.html"[^>]*>(.*?)</a>', re.S | re.I)
    for m in anchor_re.finditer(html):
        shop_id, part_number, inner = m.group(1), m.group(2), m.group(3)
        if part_number in seen:
            continue
        title = _strip_tags(inner)
        if len(title) < 6:
            tm = re.search(r'title="([^"]+)"', m.group(0))
            title = tm.group(1).strip() if tm else title
        if len(title) < 6:
            continue
        seen.add(part_number)
        price = prices.get(part_number)
        items.append({
            "product_id": part_number, "title": title,
            "price_cny": price, "currency": "CNY", "platform": "suning",
            "url": f"https://product.suning.com/{shop_id}/{part_number}.html",
            "sales": None, "shop": None, "brand": title.split(" ")[0][:12], "shop_id": shop_id,
            "fetched_at": fetched_at, "is_demo": False,
            "price_note": PRICE_FOUND_NOTE if price is not None else PRICE_MISSING_NOTE,
            "source": "suning",
        })
    return items

class SuningProvider(DomesticPriceProvider):
    name = "suning"
    supported_platforms = ["suning"]

    def __init__(self, fetcher=None, sleeper=None):
        # fetcher(url) -> html_text；测试注入
        self._fetcher = fetcher
        self._sleeper = sleeper or time.sleep

    def _fetch(self, url):
        if os.environ.get("SHOPME_OFFLINE") == "1":
            raise ProviderUnavailable("offline", "SHOPME_OFFLINE=1，真实源已禁用（离线模式）")
        if self._fetcher is not None:
            return self._fetcher(url)
        with _lock:
            wait = MIN_INTERVAL_S - (time.time() - _last_call["at"])
            if wait > 0:
                self._sleeper(wait)
            _last_call["at"] = time.time()
            with make_client(15) as c:
                r = c.get(url)
                if r.status_code == 429 or r.status_code >= 500:
                    raise ProviderUnavailable("unreachable", f"苏宁 HTTP {r.status_code}")
                if r.status_code != 200:
                    raise ProviderUnavailable("unreachable", f"苏宁 HTTP {r.status_code}")
                return r.text

    def search(self, keyword: str, platform: str = None, limit: int = 20, force_refresh: bool = False) -> list:
        if platform == "1688":
            raise ProviderUnavailable("unsupported_platform", "苏宁为零售平台，不提供 1688 工厂价")
        cache_key = f"suning|{keyword}|all"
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
            return self._search_live(keyword, cache_key, limit)

    def _search_live(self, keyword, cache_key, limit):
        html = self._fetch(f"https://search.suning.com/{quote(keyword)}/")
        items = parse_search_html(html, keyword)
        if not items:
            raise ProviderUnavailable("unreachable", "苏宁搜索页未解析到商品（结构变更或品类无供给）")
        cache_store(cache_key, keyword, "suning", items, CACHE_TTL_SECONDS)
        return items[:limit]

    def detail(self, product_id: str = None, url: str = None, platform: str = None) -> dict:
        if not url and not product_id:
            raise ProviderUnavailable("unreachable", "detail 需要 url 或 product_id")
        target = url or f"https://product.suning.com/0000000000/{product_id}.html"
        html = self._fetch(target)
        prices = _extract_prices(html)
        price = prices.get(str(product_id)) if product_id else (next(iter(prices.values())) if prices else None)
        tm = re.search(r"<title[^>]*>(.*?)</title>", html, re.S | re.I)
        title = _strip_tags(tm.group(1))[:80] if tm else ""
        return {"product_id": str(product_id or ""), "title": title, "price_cny": price,
                "currency": "CNY", "platform": "suning", "url": target, "sales": None,
                "shop": None, "fetched_at": _now().isoformat(), "is_demo": False,
                "price_note": PRICE_FOUND_NOTE if price is not None else PRICE_MISSING_NOTE,
                "source": "suning", "description": "", "skus": [], "reviews": [],
                "reviews_available": False}

    def health(self) -> dict:
        if os.environ.get("SHOPME_OFFLINE") == "1":
            return {"status": "unreachable", "detail": "离线模式（SHOPME_OFFLINE=1）"}
        try:
            self._fetch("https://search.suning.com/")
            return {"status": "ok", "detail": "苏宁搜索页可达（标题/品牌/链接可得；价格异步加载，提取结果以实际搜索为准）"}
        except ProviderUnavailable as e:
            return {"status": "unreachable", "detail": e.message}
