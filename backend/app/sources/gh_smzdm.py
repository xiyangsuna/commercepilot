"""带价好价样本 provider（S 线借用：RSSHub 什么值得买关键词路由）。

借用对象：DIYgod/RSSHub（AGPL-3.0）`/smzdm/keyword/:keyword` 路由——
什么值得买好价条目标题含真实到手价（如「…7351.01元（需用券）」）。
集成方式：独立服务 HTTP 调用 RSSHub 实例（自托管优先，复用既有
rsshub_base_url 解析；未配置时按官方公共实例清单顺序尝试），不并入
其代码。只用免登录路由：SMZDM_COOKIE 为该路由可选配置，本实现不
注入任何 Cookie；排行榜路由需登录 Cookie，按红线不借用。

现状（2026-12-14 实测）：rsshub.app 自本机出口被 Cloudflare 挑战，
官方清单内 6 个公共实例对该路由返回 503/超时/断连，SMZDM 直连返回
JS 挑战页（202）——本机出口当前取不到 SMZDM 好价，provider 如实抛
ProviderUnavailable 降级；运营者在可达出口自托管 RSSHub 后自动恢复。
价格解析只认标题中明示的「X元」，取不到 price_cny=None 绝不猜价。
频率克制：每关键词每实例至多 1 请求，缓存 6h。
"""
import os
import re
import threading
import time
from datetime import datetime, timezone
from urllib.parse import quote

from .borrowed_hotspots import parse_rsshub_feed, rsshub_base_url
from .cache_layer import cache_lookup, cache_store, key_lock, negcache_check, stamp_from_cache
from .domestic_price import DomesticPriceProvider, ProviderUnavailable
from .public_sources import make_client

CACHE_TTL_SECONDS = 6 * 3600
MIN_INTERVAL_S = 2.0

# RSSHub 官方公共实例清单（docs.rsshub.app/guide/instances）子集，按序尝试
PUBLIC_INSTANCES = [
    "https://rsshub.ktachibana.party",  # 2026-12-17 实测可用（其余实例自本机出口断连/503）
    "https://rsshub.app",
    "https://rsshub.rssforever.com",
    "https://rsshub.umzzz.com",
    "https://hub.slarker.me",
]

PRICE_NOTE = "什么值得买好价口径（标题明示到手价，含券/补贴条件以原文为准）"
PRICE_MISSING_NOTE = "什么值得买条目标题未明示价格"

_MALLS = [("京东", "jd"), ("天猫", "tmall"), ("淘宝", "taobao"),
          ("拼多多", "pdd"), ("苏宁", "suning"), ("唯品会", "vip"),
          ("亚马逊", "amazon"), ("网易严选", "yanxuan"), ("小米", "mi")]

_lock = threading.Lock()
_last_call = {"at": 0.0}


def _now():
    return datetime.now(timezone.utc)


def parse_title_price(title: str):
    """从好价标题解析明示价格：优先「X元」中最后一个金额（到手价通常在末尾）。"""
    nums = re.findall(r"(\d+(?:\.\d+)?)\s*元", title or "")
    if not nums:
        return None
    try:
        value = float(nums[-1])
    except ValueError:
        return None
    return value if value > 0 else None


def detect_mall(text: str):
    for name, code in _MALLS:
        if name in (text or ""):
            return code
    return "smzdm"


def feed_items_to_samples(feed_items: list, keyword: str, fetched_at: str = None) -> list:
    fetched_at = fetched_at or _now().isoformat()
    samples = []
    for it in feed_items:
        title = (it.get("title") or "").strip()
        if not title:
            continue
        price = parse_title_price(title)
        mall = detect_mall(f"{title} {it.get('excerpt') or ''}")
        samples.append({
            "product_id": it.get("url") or title[:40],
            "title": title, "price_cny": price, "currency": "CNY",
            "platform": mall, "url": it.get("url") or "",
            "sales": None, "shop": None,
            "brand": title.split(" ")[0][:12],
            "fetched_at": fetched_at, "is_demo": False,
            "price_note": PRICE_NOTE if price is not None else PRICE_MISSING_NOTE,
            "source": "gh-smzdm",
        })
    return samples


def candidate_bases() -> list:
    configured = rsshub_base_url()
    bases = [configured] if configured else []
    for b in PUBLIC_INSTANCES:
        if b not in bases:
            bases.append(b)
    return bases


class GhSmzdmProvider(DomesticPriceProvider):
    name = "gh-smzdm"
    supported_platforms = ["jd", "tmall", "taobao", "pdd", "suning", "vip"]

    def __init__(self, fetcher=None, sleeper=None, bases=None):
        # fetcher(url) -> rss text；测试注入
        self._fetcher = fetcher
        self._sleeper = sleeper or time.sleep
        self._bases = bases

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
            # 单实例 8s 上限：挂死实例不吃满探活/回退预算（4 实例轮试 ≤32s）
            with make_client(8) as c:
                r = c.get(url)
                if r.status_code != 200:
                    raise ProviderUnavailable("unreachable", f"RSSHub 实例 HTTP {r.status_code}")
                return r.text

    def search(self, keyword: str, platform: str = None, limit: int = 20, force_refresh: bool = False) -> list:
        if platform == "1688":
            raise ProviderUnavailable("unsupported_platform", "什么值得买为零售好价，不提供 1688 工厂价")
        cache_key = f"gh-smzdm|{keyword}|all"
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
        errors = []
        for base in (self._bases or candidate_bases()):
            try:
                text = self._fetch(f"{base}/smzdm/keyword/{quote(keyword)}")
                feed_items = parse_rsshub_feed(text, "smzdm", "什么值得买好价·RSSHub")
            except ProviderUnavailable as e:
                if e.reason_code == "offline":
                    raise
                errors.append(f"{base}: {e.message}")
                continue
            except Exception as e:
                errors.append(f"{base}: {type(e).__name__}: {e}")
                continue
            samples = feed_items_to_samples(feed_items, keyword)
            if not samples:
                errors.append(f"{base}: 解析 0 条")
                continue
            cache_store(cache_key, keyword, "gh-smzdm", samples, CACHE_TTL_SECONDS)
            return samples[:limit]
        raise ProviderUnavailable(
            "unreachable",
            "RSSHub SMZDM 关键词路由全部实例不可用（自托管 RSSHub 后自动恢复）: "
            + "; ".join(errors)[:240])

    def detail(self, product_id: str = None, url: str = None, platform: str = None) -> dict:
        raise ProviderUnavailable("unsupported_platform", "什么值得买好价源不提供单品详情（以搜索样本为准）")

    def health(self) -> dict:
        if os.environ.get("SHOPME_OFFLINE") == "1":
            return {"status": "unreachable", "detail": "离线模式（SHOPME_OFFLINE=1）"}
        from .affiliate_common import probe_health
        return probe_health("gh-smzdm", "RSSHub SMZDM 关键词路由（自托管优先，公共实例兜底）")
