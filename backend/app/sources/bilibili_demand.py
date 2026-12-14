"""B站搜索需求证据源：search/all/v2 按关键词取视频量/播放量/UP主。

探针依据 docs/v02-domestic-price-probe.md：免登录、无需 WBI 签名；
连打触发 412 风控 → 间隔 ≥2s、缓存 1h、412 退避一次后熔断。
产出 kind=demand 证据（内容热度非销量，标注口径）。
"""
import os, re, threading, time
from datetime import datetime, timezone
from urllib.parse import quote

from .cache_layer import cache_lookup, cache_store, key_lock
from .domestic_price import ProviderUnavailable
from .public_sources import make_client

CACHE_TTL_SECONDS = 3600
MIN_INTERVAL_S = 2.5

_lock = threading.Lock()
_last_call = {"at": 0.0}

def _now(): return datetime.now(timezone.utc)

def parse_search_payload(payload: dict) -> dict:
    data = payload.get("data") or {}
    num = data.get("numResults") or 0
    videos = []
    for group in data.get("result") or []:
        if group.get("result_type") != "video":
            continue
        for v in group.get("data") or []:
            title = re.sub(r"<[^>]+>", "", v.get("title") or "")
            videos.append({
                "title": title, "play": v.get("play") or 0,
                "favorites": v.get("favorites") or 0, "review": v.get("review") or 0,
                "author": v.get("author") or "", "bvid": v.get("bvid") or "",
                "url": f"https://www.bilibili.com/video/{v.get('bvid','')}",
                "pubdate": v.get("pubdate"),
            })
    return {"videos": videos, "num_results": num, "num_results_capped": num >= 1000}

class BilibiliDemandProvider:
    name = "bilibili-demand"

    def __init__(self, fetcher=None, sleeper=None):
        # fetcher(url) -> (status, payload_dict)；测试注入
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
            with make_client(10) as c:
                r = c.get(url, headers={"Referer": "https://www.bilibili.com/"})
                try:
                    payload = r.json()
                except Exception:
                    payload = {}
                return r.status_code, payload

    def search_demand(self, keyword: str, limit: int = 10, force_refresh: bool = False) -> dict:
        cache_key = f"bili-demand|{keyword}|all"
        if not force_refresh:
            hit = cache_lookup(cache_key)
            if hit is not None:
                payload, data_time = hit
                out = dict(payload)
                out["cached"] = True
                out["data_time"] = data_time
                out["videos"] = (out.get("videos") or [])[:limit]
                return out
        with key_lock(cache_key):  # 单飞：同词并发只拉一次
            if not force_refresh:
                hit = cache_lookup(cache_key)
                if hit is not None:
                    payload, data_time = hit
                    out = dict(payload)
                    out["cached"] = True
                    out["data_time"] = data_time
                    out["videos"] = (out.get("videos") or [])[:limit]
                    return out
            return self._search_live(keyword, cache_key, limit)

    def _search_live(self, keyword, cache_key, limit):
        url = f"https://api.bilibili.com/x/web-interface/search/all/v2?keyword={quote(keyword)}&page=1"
        status, payload = self._fetch(url)
        if status == 412:
            self._sleeper(5.0)
            status, payload = self._fetch(url)
            if status == 412:
                raise ProviderUnavailable("unreachable", "B站搜索 412 风控限流，退避后仍被拦，本轮熔断")
        if status != 200 or payload.get("code") != 0:
            raise ProviderUnavailable("unreachable", f"B站搜索失败 HTTP {status} code={payload.get('code')}")
        parsed = parse_search_payload(payload)
        if not parsed["videos"]:
            raise ProviderUnavailable("unreachable", "B站搜索未返回视频结果（结构变更或无相关内容）")
        videos = parsed["videos"][:limit]
        result = {"keyword": keyword, "videos": videos,
                  "num_results": parsed["num_results"],
                  "num_results_capped": parsed["num_results_capped"],
                  "total_play_top": sum(v["play"] for v in videos),
                  "fetched_at": _now().isoformat(), "is_demo": False,
                  "source": "bilibili-demand", "cached": False,
                  "note": "内容热度证据（播放量非销量）；numResults 1000 封顶为量级信号"}
        result["data_time"] = result["fetched_at"]
        cache_store(cache_key, keyword, "bilibili", result, CACHE_TTL_SECONDS)
        return result

_provider = None

def get_provider() -> BilibiliDemandProvider:
    global _provider
    if _provider is None:
        _provider = BilibiliDemandProvider()
    return _provider

def search_demand(keyword: str, limit: int = 10) -> dict:
    return get_provider().search_demand(keyword, limit=limit)
