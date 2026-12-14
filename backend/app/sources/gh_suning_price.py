"""苏宁带价样本 provider（S 线借用：苏宁搜索页自带公开价格接口）。

方法来源：苏宁搜索页前端 JS（res.suning.cn result.bundle.js）公开调用
`https://ds.suning.com/ds/generalForTile/{items}-{city}-{type}-{code}-1--{cb}.jsonp`
批量取价（免登录、无签名，页面自身即如此取价；GitHub 价格工具亦以
ds.suning.com 为苏宁公开价源）。本实现按页面 JS 的 datasku 字段映射
构造同一请求：标题集来自搜索页 SSR（与既有 suning 源同一公开页），
价格来自 DS 接口 rs[].price，城市码取页面默认 lesCode 025（价格可能
随城市变化，price_note 明示口径）。取价失败抛 ProviderUnavailable，
回退链继续由既有苏宁标题源供标题，绝不猜价。

频率克制：每关键词 1 次搜索页 + 1 次 DS 批量请求，间隔≥3s，缓存 6h。
"""
import json
import os
import re
import threading
import time
from collections import Counter
from datetime import datetime, timezone
from urllib.parse import quote

from .cache_layer import cache_lookup, cache_store, key_lock, negcache_check, stamp_from_cache
from .domestic_price import DomesticPriceProvider, ProviderUnavailable
from .public_sources import make_client
from .suning import parse_search_html

CACHE_TTL_SECONDS = 6 * 3600
MIN_INTERVAL_S = 3.0
CITY_LES_CODE = "025"  # 页面 JS 默认 lesCode（getSnCity 无 cookie 时回退 025）
PRICE_NOTE = "苏宁零售价（ds.suning.com 公开价格接口，城市码025口径，价格可能随城市变化）"
PRICE_MISSING_NOTE = "苏宁 DS 价格接口未返回该商品价格"

_lock = threading.Lock()
_last_call = {"at": 0.0}


def _now():
    return datetime.now(timezone.utc)


def parse_datasku(html: str) -> dict:
    """从搜索页提取 {partnumber: {type, supplier_code, specflag}}（页面 JS 同款映射）。"""
    out = {}
    for m in re.finditer(r'datasku="([^"]+)"', html):
        fields = m.group(1).split("|")
        if not fields or not fields[0].isdigit():
            continue
        pn = fields[0]
        typ = fields[2] if len(fields) > 2 else ""
        # 页面 moreVendor=1 模式下 supplierCode 取 datasku[5]（店铺码），
        # 否则取 datasku[3]；2026-12-14 实测搜索页为 moreVendor 模式，
        # generalForTile + type=2 + code=datasku[5] 取价成功。
        supplier = (fields[5] if len(fields) > 5 and fields[5] else
                    fields[3] if len(fields) > 3 else "")
        if typ not in ("100", "101", "102", "03", "04", "p", "m", "o1", "o2", "zl", "g", "o1m", "lv"):
            if typ == "2":
                supplier = "0000000000"
            elif supplier == "":
                typ = "1"
            else:
                typ = "2"
        out[pn] = {"type": str(typ), "supplier_code": supplier}
    return out


def build_ds_url(datasku_map: dict, partnumbers: list, callback: str = "ds0000000001234") -> str:
    """按页面 JS 规则构造 DS 批量取价 URL（defaultType/defaultCode 取众数）。"""
    types = Counter()
    codes = Counter()
    for pn in partnumbers:
        info = datasku_map.get(pn) or {"type": "1", "supplier_code": ""}
        types[info["type"]] += 1
        codes[info["supplier_code"]] += 1
    default_type = types.most_common(1)[0][0] if types else "1"
    default_code = codes.most_common(1)[0][0] if codes else ""
    items = []
    for pn in partnumbers:
        info = datasku_map.get(pn) or {"type": "1", "supplier_code": ""}
        typ = info["type"] if (info["type"] != default_type or info["supplier_code"] != default_code) else ""
        code = info["supplier_code"] if info["supplier_code"] != default_code else ""
        entry = [pn.rjust(18, "0"), "", typ, code, "", "", "", "", ""]
        items.append("_".join(entry))
    general = "generalForTile" if default_code else "general"
    return (f"https://ds.suning.com/ds/{general}/{','.join(items)}"
            f"-{CITY_LES_CODE}-{default_type}-{default_code}-1--{callback}.jsonp")


def parse_ds_jsonp(text: str) -> dict:
    """解析 DS JSONP 响应，返回 {partnumber(去前导零): price}。"""
    m = re.search(r"\((\{.*\})\)\s*;?\s*$", text.strip(), re.S)
    if not m:
        raise ValueError("DS 响应非 JSONP 形态")
    data = json.loads(m.group(1))
    prices = {}
    for row in data.get("rs") or []:
        code = str(row.get("cmmdtyCode") or "").lstrip("0")
        raw = row.get("price")
        if code and raw not in (None, "", "0", "0.00"):
            try:
                prices[code] = float(raw)
            except (TypeError, ValueError):
                pass
    return prices


class GhSuningPriceProvider(DomesticPriceProvider):
    name = "gh-suning-price"
    supported_platforms = ["suning"]

    def __init__(self, fetcher=None, sleeper=None):
        # fetcher(url) -> text；测试注入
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
                r = c.get(url, headers={"Referer": "https://search.suning.com/"})
                if r.status_code != 200:
                    raise ProviderUnavailable("unreachable", f"苏宁 HTTP {r.status_code}")
                return r.text

    def search(self, keyword: str, platform: str = None, limit: int = 20, force_refresh: bool = False) -> list:
        if platform == "1688":
            raise ProviderUnavailable("unsupported_platform", "苏宁为零售平台，不提供 1688 工厂价")
        cache_key = f"gh-suning-price|{keyword}|all"
        if not force_refresh:
            hit = cache_lookup(cache_key)
            if hit is not None:
                payload, data_time = hit
                return stamp_from_cache(payload, data_time)[:limit]
        # 单飞：同词并发只拉一次，其余等锁后走缓存（慢源防竞争拖慢）
        with key_lock(cache_key):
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
        datasku_map = parse_datasku(html)
        pns = [it["product_id"] for it in items[:30]]
        # DS 接口整批 30 条实测返回 status 1000（个别条目触发），按 10 条分批，
        # 单批失败只丢该批价格（条目保留无价明示），全部失败才降级标题源。
        prices = {}
        chunk_errors = []
        for i in range(0, len(pns), 10):
            chunk = pns[i:i + 10]
            try:
                ds_text = self._fetch(build_ds_url(datasku_map, chunk))
                prices.update(parse_ds_jsonp(ds_text))
            except ProviderUnavailable as e:
                if e.reason_code == "offline":
                    raise
                chunk_errors.append(e.message)
            except Exception as e:
                chunk_errors.append(f"{type(e).__name__}: {e}")
        if not prices:
            raise ProviderUnavailable(
                "unreachable",
                "苏宁 DS 价格接口全部分批失败（回退标题源）: " + "; ".join(chunk_errors)[:200])
        fetched_at = _now().isoformat()
        for it in items:
            price = prices.get(it["product_id"])
            it["price_cny"] = price
            it["price_note"] = PRICE_NOTE if price is not None else PRICE_MISSING_NOTE
            it["source"] = "gh-suning-price"
            it["fetched_at"] = fetched_at
        cache_store(cache_key, keyword, "gh-suning-price", items, CACHE_TTL_SECONDS)
        return items[:limit]

    def detail(self, product_id: str = None, url: str = None, platform: str = None) -> dict:
        if not product_id:
            m = re.search(r"product\.suning\.com/(\d+)/(\d+)\.html", url or "")
            if not m:
                raise ProviderUnavailable("unreachable", "detail 需要 product_id 或苏宁商品 url")
            product_id = m.group(2)
        ds_map = {str(product_id): {"type": "2", "supplier_code": "0000000000"}}
        ds_text = self._fetch(build_ds_url(ds_map, [str(product_id)]))
        prices = parse_ds_jsonp(ds_text)
        price = prices.get(str(product_id))
        return {"product_id": str(product_id), "title": "", "price_cny": price,
                "currency": "CNY", "platform": "suning",
                "url": url or f"https://product.suning.com/0000000000/{product_id}.html",
                "sales": None, "shop": None, "fetched_at": _now().isoformat(),
                "is_demo": False,
                "price_note": PRICE_NOTE if price is not None else PRICE_MISSING_NOTE,
                "source": "gh-suning-price", "description": "", "skus": [],
                "reviews": [], "reviews_available": False}

    def health(self) -> dict:
        if os.environ.get("SHOPME_OFFLINE") == "1":
            return {"status": "unreachable", "detail": "离线模式（SHOPME_OFFLINE=1）"}
        from .affiliate_common import probe_health
        return probe_health("gh-suning-price", "苏宁 DS 公开价格接口（ds.suning.com generalForTile）")
