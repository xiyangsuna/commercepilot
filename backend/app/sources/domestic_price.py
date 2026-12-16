"""国内商品真实价格源统一接口（v0.2）。

所有国内商品价源实现 DomesticPriceProvider，条目统一结构：
{product_id, title, price_cny, currency, platform, url, sales, shop,
 fetched_at, is_demo, price_note, source}

回退链：真实源（按 PROVIDERS 顺序）→ 源内缓存 → 全部不可用时返回
data_status 说明，由上层回退演示并明示 fallback_demo=true。
探针结论（docs/v02-domestic-price-probe.md）出来后，新增主源只需
实现该接口并加入 PROVIDERS，调用方无需改动。
"""
from abc import ABC, abstractmethod

class ProviderUnavailable(Exception):
    """真实源不可用。reason_code: needs_key / unreachable / unsupported_platform / offline"""
    def __init__(self, reason_code: str, message: str):
        super().__init__(message)
        self.reason_code = reason_code
        self.message = message

class DomesticPriceProvider(ABC):
    name = "base"
    supported_platforms: list = []

    @abstractmethod
    def search(self, keyword: str, platform: str = None, limit: int = 20,
               force_refresh: bool = False) -> list:
        """返回标准化商品条目列表；不可用时抛 ProviderUnavailable。

        force_refresh=True 时绕过落库缓存真请求（探活/强制刷新路径）；
        缓存命中的条目带 from_cache=True 且 fetched_at 为缓存数据时间。
        """

    @abstractmethod
    def detail(self, product_id: str = None, url: str = None, platform: str = None) -> dict:
        """返回标准化商品详情（含 reviews 列表，可为空）；不可用时抛 ProviderUnavailable。"""

    @abstractmethod
    def health(self) -> dict:
        """{status: ok/needs_key/unreachable, detail, ...}"""

def _providers():
    # 主源：三家官方联盟 API；苏宁公开源次之；Shopme 降为补充源
    # （来源不透明）；1688 骨架最后（needs_license，企业认证后接入）。
    from .affiliate_taobao import TaobaoAffiliateProvider
    from .affiliate_jd import JdUnionProvider
    from .affiliate_pdd import PddDdkProvider
    from .gh_suning_price import GhSuningPriceProvider
    from .suning import SuningProvider
    from .gh_smzdm import GhSmzdmProvider
    from .shopme import ShopmeProvider
    from .gh_openprices import GhOpenPricesProvider
    from .crawl4ai_source import Crawl4AIProvider
    from .affiliate_1688 import Alibaba1688Provider
    # Crawl4AI 公开网页抽取（web_extracted·待核验）排在 API 直连源之后：
    # 抽取样本只作补充证据，结论层由真实性硬门要求直连源交叉（见
    # sources/evidence_truth.py）；未配置时 needs_config 快速降级。
    return [TaobaoAffiliateProvider(), JdUnionProvider(), PddDdkProvider(),
            GhSuningPriceProvider(), GhSmzdmProvider(), SuningProvider(),
            ShopmeProvider(), GhOpenPricesProvider(), Crawl4AIProvider(),
            Alibaba1688Provider()]

PROVIDERS = None  # 测试可 monkeypatch 注入假 provider 列表

def get_providers():
    global PROVIDERS
    if PROVIDERS is not None:
        return PROVIDERS
    return _providers()

def _provider_timeout_s() -> float:
    import os
    try:
        return max(1.0, min(30.0, float(os.environ.get("CP_PROVIDER_TIMEOUT_S", "6"))))
    except ValueError:
        return 6.0


def _call_search(provider, keyword, platform, limit, force_refresh):
    """兼容旧签名 provider（测试假源）：支持 force_refresh 才透传。"""
    import inspect
    try:
        params = inspect.signature(provider.search).parameters
        accepts = "force_refresh" in params or any(
            p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    except (TypeError, ValueError):
        accepts = False
    if accepts:
        return provider.search(keyword, platform=platform, limit=limit,
                               force_refresh=force_refresh)
    return provider.search(keyword, platform=platform, limit=limit)


def _timed_search(provider, keyword, platform, limit, force_refresh):
    """线程内计时（收集序不污染逐源延迟）+ 失败负缓存记录。

    负缓存短路在 provider 内部（正缓存优先，见 cache_layer.negcache_check）；
    此处只记录新失败（from_negcache 的短路异常不重复记录以免续期）。
    """
    import time as _time
    from .cache_layer import negcache_record
    t0 = _time.monotonic()
    try:
        items = _call_search(provider, keyword, platform, limit, force_refresh)
        return items, None, round((_time.monotonic() - t0) * 1000, 1)
    except ProviderUnavailable as e:
        latency = round((_time.monotonic() - t0) * 1000, 1)
        if e.reason_code == "unreachable" and not getattr(e, "from_negcache", False):
            negcache_record(provider.name, keyword, platform, e.message)
        return None, e, latency
    except Exception as e:
        latency = round((_time.monotonic() - t0) * 1000, 1)
        negcache_record(provider.name, keyword, platform,
                        f"{type(e).__name__}: {e}")
        return None, e, latency


def _search_all_providers(keyword: str, platform, limit: int, force_refresh: bool = False):
    """全部真实源并行拉取（perf-2026-12-14）：单源超时降级为该源不可达，
    其余源结果照常合并；按 PROVIDERS 顺序回收保证结果确定性。
    返回 [(provider, items|None, exception|None, latency_ms)]。"""
    from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeout
    import time as _time
    providers = get_providers()
    timeout_s = _provider_timeout_s()
    outcomes = [None] * len(providers)
    if not providers:
        return outcomes
    pool = ThreadPoolExecutor(max_workers=min(8, len(providers)),
                              thread_name_prefix="cp-price-src")
    try:
        deadline = _time.monotonic() + timeout_s  # 全局截止：逐个 result 的超时不得串行叠加
        futures = {}
        for i, p in enumerate(providers):
            futures[pool.submit(_timed_search, p, keyword, platform, limit,
                                force_refresh)] = i
        for fut, i in futures.items():
            try:
                items, exc, latency = fut.result(
                    timeout=max(0.0, deadline - _time.monotonic()))
                outcomes[i] = (providers[i], items, exc, latency)
            except FuturesTimeout:
                # 超时负缓存 300s：正缓存由 provider 先行检查（优先于负缓存），
                # 后台线程补写的正缓存不会被遮蔽，故可与普通失败同 TTL
                from .cache_layer import negcache_record
                negcache_record(providers[i].name, keyword, platform,
                                f"源响应超时（>{timeout_s:.0f}s）")
                outcomes[i] = (providers[i], None,
                               ProviderUnavailable("unreachable",
                                                   f"源响应超时（>{timeout_s:.0f}s，已降级跳过）"),
                               round(timeout_s * 1000, 1))
            except Exception as e:  # _timed_search 已兜底，此为最后防线
                outcomes[i] = (providers[i], None, e, None)
    finally:
        # 不等卡死的源线程：超时源已降级，残余线程自行结束（daemon 语义由进程退出兜底）。
        pool.shutdown(wait=False, cancel_futures=True)
    return outcomes


def _source_data_time(items):
    """一组条目的数据时间：取最旧 fetched_at（诚实下限，不冒充实时）。"""
    times = [str(it.get("fetched_at")) for it in (items or [])
             if isinstance(it, dict) and it.get("fetched_at")]
    return min(times) if times else None


def search_with_fallback(keyword: str, platform: str = None, limit: int = 20,
                         force_refresh: bool = False) -> dict:
    """合并全部真实源结果；返回 {items, data_status, provider, error, data_notes}。

    data_status:
    - real：有真实条目且全部带价格
    - real_partial：有真实标题/条目但价格不全（如苏宁价格异步加载未取到）
    - needs_key_fallback / unreachable_fallback：无真实条目，调用方回退演示并明示
    不在此处伪造演示条目。

    快拉语义（enterprise-pg-demock C 线）：逐源 source_status 带
    latency_ms/cached/data_time；顶层 data_time 为全部条目最旧
    fetched_at，cache 汇总命中/实时源；force_refresh 绕过落库缓存。
    """
    errors = []
    notes = []
    saw_needs_key = False
    merged = []
    seen = set()
    providers_used = []
    source_status = []  # 每源状态（前端/证据展示「先出部分结果+来源状态」）
    cache_hit_sources = []
    live_sources = []
    for p, items, exc, latency_ms in _search_all_providers(keyword, platform, limit, force_refresh):
        try:
            if exc is not None:
                raise exc
            cached = bool(items) and all(
                isinstance(it, dict) and it.get("from_cache") for it in items)
            source_status.append({"source": p.name,
                                  "status": "ok" if items else "empty",
                                  "items": len(items or []),
                                  "latency_ms": latency_ms,
                                  "cached": cached,
                                  "data_time": _source_data_time(items)})
            if items:
                (cache_hit_sources if cached else live_sources).append(p.name)
                providers_used.append(p.name)
                for it in items:
                    key = (it.get("source"), it.get("product_id"), it.get("url"))
                    if key not in seen:
                        seen.add(key)
                        merged.append(it)
            else:
                # 联盟库无结果是信号（长尾货未参加推广），不是接口报错
                note = getattr(p, "empty_note", None)
                if note:
                    notes.append(f"{p.name}: {note}")
                errors.append(f"{p.name}: 返回 0 条")
        except ProviderUnavailable as e:
            source_status.append({"source": p.name, "status": e.reason_code,
                                  "items": 0, "detail": e.message,
                                  "latency_ms": latency_ms,
                                  "cached": False, "data_time": None})
            errors.append(f"{p.name}: {e.message}")
            if e.reason_code == "needs_key":
                saw_needs_key = True
                notes.append(f"{p.name} 需配置 API Key，暂无该源数据")
            elif e.reason_code == "needs_license":
                notes.append(f"{p.name} 需企业认证（needs_license），暂无该源数据")
            elif e.reason_code == "unsupported_platform":
                notes.append(f"{p.name} 不支持平台 {platform}")
            elif e.reason_code == "needs_config":
                notes.append(f"{p.name} 未配置（needs_config），暂无该源数据")
            elif e.reason_code in ("robots_disallowed", "login_wall", "captcha_wall"):
                notes.append(f"{p.name} 公开路线受限（{e.reason_code}），不绕过站点规则")
        except Exception as e:  # 源实现异常按不可达处理，不冒充真实
            source_status.append({"source": p.name, "status": "unreachable",
                                  "items": 0, "detail": f"{type(e).__name__}: {e}",
                                  "latency_ms": latency_ms,
                                  "cached": False, "data_time": None})
            errors.append(f"{p.name}: {type(e).__name__}: {e}")
    if merged:
        # 同商品去重（deep2-datasources 对齐）：归一标题相同视为同一商品，
        # 优先保留带价条目（无价条目仅在无带价同名时保留），避免价格带被
        # 同一商品的无价重复条目稀释、data_status 误判 real_partial。
        import re as _re

        def _norm_title(t):
            return _re.sub(r"[\s\-_/【】\[\]（）()·,.，。:：;；|｜]+", "",
                           str(t or "")).lower()

        by_title = {}
        order = []
        for it in merged:
            key = _norm_title(it.get("title") or it.get("name"))
            if not key:
                order.append(it)
                continue
            prev = by_title.get(key)
            if prev is None:
                by_title[key] = it
                order.append(it)
            elif prev.get("price_cny") is None and it.get("price_cny") is not None:
                order[order.index(prev)] = it
                by_title[key] = it
        merged = order
        priced = [i for i in merged if i.get("price_cny") is not None]
        unpriced = len(merged) - len(priced)
        if unpriced:
            notes.append(f"{unpriced}/{len(merged)} 条真实商品无价格（价格异步加载未取到），价格带仅基于 {len(priced)} 条带价样本")
        status = "real" if unpriced == 0 else "real_partial"
        return {"items": merged[:limit] if limit else merged, "data_status": status,
                "provider": "+".join(providers_used), "error": None,
                "data_notes": notes, "priced_count": len(priced),
                "source_status": source_status,
                "data_time": _source_data_time(merged),
                "cache": {"hit_sources": cache_hit_sources,
                          "live_sources": live_sources,
                          "all_cached": bool(cache_hit_sources) and not live_sources}}
    status = "needs_key_fallback" if saw_needs_key else "unreachable_fallback"
    return {"items": [], "data_status": status, "provider": None,
            "error": "; ".join(errors) if errors else "无可用真实源",
            "data_notes": notes, "priced_count": 0, "source_status": source_status,
            "data_time": None,
            "cache": {"hit_sources": cache_hit_sources,
                      "live_sources": live_sources, "all_cached": False}}

def detail_with_fallback(product_id: str = None, url: str = None, platform: str = None) -> dict:
    errors = []
    for p in get_providers():
        try:
            d = p.detail(product_id=product_id, url=url, platform=platform)
            if d:
                return {"detail": d, "data_status": "real", "provider": p.name, "error": None}
        except ProviderUnavailable as e:
            errors.append(f"{p.name}: {e.message}")
        except Exception as e:
            errors.append(f"{p.name}: {type(e).__name__}: {e}")
    return {"detail": None, "data_status": "unreachable_fallback", "provider": None,
            "error": "; ".join(errors) if errors else "无可用真实源"}
