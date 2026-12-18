"""跨境带价样本 provider（S 线借用：Open Food Facts Open Prices 公开 API）。

借用对象：openfoodfacts/open-prices（代码 AGPL-3.0、价格数据 ODbL）
与 Open Food Facts 商品检索服务（search.openfoodfacts.org）。集成
方式：公开 API HTTP 调用（读接口免账号；OFF 条款要求自定义 UA 与
限流，本实现带 CommercePilot UA、每关键词请求个位数、缓存 6h），
不并入其代码。数据为全球众包真实零售价（食品杂货类为主），每条
样本带采集日期与 ODbL 署名；币种按源数据保留，不做汇率换算冒充
人民币价——currency!=CNY 时 price_cny=None，金额在 price_amount。
"""
import os
import threading
import time
from datetime import datetime, timezone
from urllib.parse import quote

from .cache_layer import cache_lookup, cache_store, key_lock, negcache_check, stamp_from_cache
from .domestic_price import DomesticPriceProvider, ProviderUnavailable
from .public_sources import make_client

CACHE_TTL_SECONDS = 6 * 3600
MIN_INTERVAL_S = 1.0
MAX_PRODUCTS = 5
OFF_SEARCH_URL = "https://search.openfoodfacts.org/search"
PRICES_URL = "https://prices.openfoodfacts.org/api/v1/prices"

_lock = threading.Lock()
_last_call = {"at": 0.0}


def _now():
    return datetime.now(timezone.utc)


def latest_price(rows: list):
    """从价格记录中取日期最新一条（同日取最后一条）。"""
    best = None
    for row in rows or []:
        if not isinstance(row, dict) or row.get("price") is None:
            continue
        if best is None or str(row.get("date") or "") >= str(best.get("date") or ""):
            best = row
    return best


def price_row_to_sample(product: dict, row: dict, fetched_at: str = None) -> dict:
    fetched_at = fetched_at or _now().isoformat()
    currency = (row.get("currency") or "").upper() or None
    amount = row.get("price")
    date = row.get("date") or "日期未标注"
    return {
        "product_id": str(product.get("code") or row.get("product_code") or ""),
        "title": product.get("product_name") or row.get("product_name") or "",
        "price_cny": float(amount) if currency == "CNY" and amount is not None else None,
        "price_amount": float(amount) if amount is not None else None,
        "currency": currency,
        "platform": "openprices",
        "url": f"https://world.openfoodfacts.org/product/{product.get('code') or row.get('product_code') or ''}",
        "sales": None, "shop": None,
        "brand": (product.get("brands") or "")[:20] or None,
        "fetched_at": fetched_at, "is_demo": False,
        "price_note": (f"Open Prices 众包零售价 {amount} {currency}（采集于 {date}，"
                       f"数据 © Open Prices / Open Food Facts，ODbL）"),
        "source": "gh-openprices",
    }


class GhOpenPricesProvider(DomesticPriceProvider):
    name = "gh-openprices"
    supported_platforms = ["openprices", "cross_border"]
    # 探活须用食品词：通用探活词「宠物用品」不在食品杂货覆盖内，
    # 用它探活会把「覆盖外无结果」误判为源故障并污染负缓存。
    probe_keyword = "nutella"
    empty_note = "食品杂货类覆盖内无价格记录（跨境食品价样本源）"

    def __init__(self, fetcher=None, sleeper=None):
        # fetcher(url) -> dict(JSON)；测试注入
        self._fetcher = fetcher
        self._sleeper = sleeper or time.sleep

    def _fetch_json(self, url):
        if os.environ.get("SHOPME_OFFLINE") == "1":
            raise ProviderUnavailable("offline", "SHOPME_OFFLINE=1，真实源已禁用（离线模式）")
        if self._fetcher is not None:
            return self._fetcher(url)
        with _lock:
            wait = MIN_INTERVAL_S - (time.time() - _last_call["at"])
            if wait > 0:
                self._sleeper(wait)
            _last_call["at"] = time.time()
            # prices 接口实测可达 14.5s（2026-12-14），超时放宽到 25s；
            # 回退链 6s 全局截止仍兜底用户侧延迟。
            with make_client(25) as c:
                r = c.get(url, headers={"User-Agent": "CommercePilot/0.2 (open-prices client)"})
                if r.status_code != 200:
                    raise ProviderUnavailable("unreachable", f"Open Food Facts HTTP {r.status_code}")
                return r.json()

    def search(self, keyword: str, platform: str = None, limit: int = 20, force_refresh: bool = False) -> list:
        if platform in ("taobao", "tmall", "jd", "pdd", "suning", "1688"):
            raise ProviderUnavailable("unsupported_platform", "Open Prices 为跨境食品杂货价，不覆盖国内平台")
        cache_key = f"gh-openprices|{keyword}|all"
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
        search = self._fetch_json(
            f"{OFF_SEARCH_URL}?q={quote(keyword)}&page_size=10"
            f"&fields=code,product_name,brands")
        products = [p for p in (search.get("hits") or []) if p.get("code")][:10]
        if not products:
            raise ProviderUnavailable("unreachable", "Open Food Facts 未检索到匹配商品（食品杂货类覆盖）")
        samples = []
        fetched_at = _now().isoformat()
        lookups = 0
        # 2026-12-17 实测：检索排序前列多为无价格记录的长尾条码，
        # 只查 5 个会误报无价；放宽到全部 10 个候选逐个查价。
        for product in products:
            if len(samples) >= MAX_PRODUCTS or lookups >= 10:
                break
            lookups += 1
            try:
                payload = self._fetch_json(
                    f"{PRICES_URL}?product_code={quote(str(product['code']))}&page_size=10")
            except ProviderUnavailable:
                continue
            row = latest_price(payload.get("items") or [])
            if row is not None:
                samples.append(price_row_to_sample(product, row, fetched_at))
        if not samples:
            raise ProviderUnavailable("unreachable", "匹配商品均无 Open Prices 价格记录")
        cache_store(cache_key, keyword, "gh-openprices", samples, CACHE_TTL_SECONDS)
        return samples[:limit]

    def detail(self, product_id: str = None, url: str = None, platform: str = None) -> dict:
        if not product_id:
            raise ProviderUnavailable("unreachable", "detail 需要 product_id（条码）")
        payload = self._fetch_json(f"{PRICES_URL}?product_code={quote(str(product_id))}&page_size=10")
        row = latest_price(payload.get("items") or [])
        if row is None:
            raise ProviderUnavailable("unreachable", "该条码无 Open Prices 价格记录")
        sample = price_row_to_sample({"code": str(product_id)}, row)
        sample.update({"description": "", "skus": [], "reviews": [], "reviews_available": False})
        return sample

    def health(self) -> dict:
        if os.environ.get("SHOPME_OFFLINE") == "1":
            return {"status": "unreachable", "detail": "离线模式（SHOPME_OFFLINE=1）"}
        from .affiliate_common import probe_health
        return probe_health("gh-openprices", "Open Prices 公开 API（ODbL 数据，食品杂货类）")
