import os, ssl, re
from pathlib import Path
from urllib.parse import quote
import httpx
from datetime import datetime, timezone
from .. import db

def make_client(timeout=8):
    """本机 egress 代理兼容：显式取 HTTPS_PROXY、trust_env=False 绕 NO_PROXY [::1] 解析 bug、系统 CA 含代理 MITM 证书。"""
    proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
    ca = "/etc/ssl/certs/ca-certificates.crt"
    verify = ssl.create_default_context(cafile=ca) if Path(ca).exists() else True
    return httpx.Client(proxy=proxy, trust_env=False, timeout=timeout, follow_redirects=True, verify=verify,
                        headers={"User-Agent":"Mozilla/5.0 CommercePilot/0.2"})

def _now(): return datetime.now(timezone.utc).isoformat()

def _validate(items, source_label):
    """结构校验：条数>0 且标题非空，不过即抛错标 failed（36氪假 200 教训）。"""
    items = [i for i in items if (i.get("title") or "").strip()]
    if not items:
        raise ValueError(f"{source_label} 结构校验失败：解析 0 条有效标题（可能为挑战页/结构变更）")
    return items

def fetch_bilibili():
    with make_client(8) as c:
        r=c.get("https://api.bilibili.com/x/web-interface/popular?ps=10&pn=1"); r.raise_for_status()
        data=r.json(); items=[]
        for it in (data.get("data") or {}).get("list",[])[:10]:
            items.append({"platform":"bilibili","title":it.get("title",""),"url":f"https://www.bilibili.com/video/{it.get('bvid','')}","likes":(it.get("stat") or {}).get("like",0),"excerpt":(it.get("desc") or "")[:120],"ts":_now(),"market":"domestic","category":"公开源"})
        return _validate(items, "B站热门")

def fetch_hn():
    with make_client(8) as c:
        r=c.get("https://hn.algolia.com/api/v1/search?tags=front_page&hitsPerPage=10"); r.raise_for_status()
        items=[]
        for h in r.json().get("hits",[])[:10]:
            items.append({"platform":"hackernews","title":h.get("title") or h.get("story_title") or "","url":h.get("url") or f"https://news.ycombinator.com/item?id={h.get('objectID','')}","likes":h.get("points",0),"excerpt":"","ts":h.get("created_at") or _now(),"market":"cross_border","category":"公开源"})
        return _validate(items, "Hacker News")

def fetch_weibo():
    """微博热搜（探针验证 connected）：data.realtime 50 条；hotgov 置顶项标注降权。"""
    with make_client(8) as c:
        r=c.get("https://weibo.com/ajax/side/hotSearch", headers={"Referer":"https://weibo.com/"}); r.raise_for_status()
        data=(r.json().get("data") or {})
        items=[]
        for it in data.get("realtime",[])[:20]:
            word=it.get("word_scheme") or it.get("note") or ""
            items.append({"platform":"weibo","title":it.get("note") or word,
                          "url":f"https://s.weibo.com/weibo?q={quote(word)}",
                          "likes":it.get("num",0),"excerpt":f"微博热搜第 {it.get('realpos','')} 名",
                          "ts":_now(),"market":"domestic","category":"公开源"})
        return _validate(items, "微博热搜")

def fetch_v2ex():
    """V2EX 热门（探针验证 connected）：promotions 节点降权标注。"""
    with make_client(8) as c:
        r=c.get("https://www.v2ex.com/api/topics/hot.json"); r.raise_for_status()
        items=[]
        for it in r.json()[:10]:
            node=(it.get("node") or {})
            promo = node.get("name")=="promotions"
            items.append({"platform":"v2ex","title":it.get("title",""),"url":it.get("url",""),
                          "likes":it.get("replies",0),
                          "excerpt":("推广节点（已降权）" if promo else f"V2EX 节点 {node.get('title','')}"),
                          "ts":_now(),"market":"domestic","category":"公开源",
                          "weight":0.3 if promo else 1.0})
        return _validate(items, "V2EX 热门")

def _parse_rss(text, platform, label):
    titles=re.findall(r"<item>.*?<title>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</title>", text, re.S)
    links=re.findall(r"<item>.*?<link>(.*?)</link>", text, re.S)
    dates=re.findall(r"<item>.*?<pubDate>(.*?)</pubDate>", text, re.S)
    items=[]
    for i,t in enumerate(titles[:10]):
        items.append({"platform":platform,"title":t.strip(),"url":links[i].strip() if i<len(links) else "",
                      "likes":0,"excerpt":"","ts":dates[i].strip() if i<len(dates) else _now(),
                      "market":"domestic","category":"公开源"})
    return _validate(items, label)

def fetch_sspai():
    """少数派 RSS（探针验证 connected）：标准 RSS 2.0。"""
    with make_client(8) as c:
        r=c.get("https://sspai.com/feed"); r.raise_for_status()
        return _parse_rss(r.text, "sspai", "少数派 RSS")

def fetch_juejin():
    """掘金热榜（探针验证 connected）：article_rank 综合榜。"""
    with make_client(8) as c:
        r=c.get("https://api.juejin.cn/content_api/v1/content/article_rank?category_id=1&type=hot"); r.raise_for_status()
        data=r.json()
        if data.get("err_no") != 0:
            raise ValueError(f"掘金热榜 err_no={data.get('err_no')}")
        items=[]
        for it in data.get("data",[])[:15]:
            content=it.get("content") or {}
            counter=it.get("content_counter") or {}
            cid=content.get("content_id") or it.get("content_id") or ""
            items.append({"platform":"juejin","title":content.get("title",""),
                          "url":f"https://juejin.cn/post/{cid}" if cid else "https://juejin.cn",
                          "likes":counter.get("hot_rank",0),"excerpt":"掘金综合热榜",
                          "ts":_now(),"market":"domestic","category":"公开源"})
        return _validate(items, "掘金热榜")

def fetch_36kr():
    """36氪（探针复核 failed：全入口 WAF 挑战假 200）。保留抓取尝试，结构校验不过即 failed。"""
    with make_client(8) as c:
        r=c.get("https://36kr.com/feed"); r.raise_for_status()
        if "__waf_verification_challenge" in r.text:
            raise ValueError("36氪返回 WAF 验证挑战页（假 200），免验证公开入口不可用")
        return _parse_rss(r.text, "36kr", "36氪 RSS")

def fetch_zhihu():
    """知乎热榜（探针验证 failed：API 401 需登录）。只做真请求尝试并如实标 failed，不绕登录。"""
    with make_client(8) as c:
        r=c.get("https://www.zhihu.com/api/v3/feed/topstory/hot-lists/total?limit=10")
        if r.status_code in (401,403):
            raise ValueError(f"知乎热榜需登录鉴权（HTTP {r.status_code}），免登录公开入口不可用，可走用户授权导入")
        r.raise_for_status()
        data=r.json(); items=[]
        for it in data.get("data",[])[:10]:
            target=it.get("target") or {}
            items.append({"platform":"zhihu","title":target.get("title",""),
                          "url":f"https://www.zhihu.com/question/{target.get('id','')}",
                          "likes":0,"excerpt":"知乎热榜","ts":_now(),"market":"domestic","category":"公开源"})
        return _validate(items, "知乎热榜")

def fetch_rsshub():
    from .borrowed_hotspots import fetch_rsshub as _f
    return _f()

def fetch_trendradar():
    from .borrowed_hotspots import fetch_trendradar as _f
    return _f()

def fetch_douyin():
    from .borrowed_hotspots import fetch_douyin as _f
    return _f()

def fetch_gh_newsnow():
    from .gh_newsnow import fetch_newsnow as _f
    return _f()

def fetch_gh_dailyhot():
    from .gh_dailyhot import fetch_dailyhot as _f
    return _f()

def fetch_gdelt():
    from .gdelt import fetch_gdelt as _f
    return _f()

# (source_id, fetcher, ttl_seconds)——TTL 依据探针报告
FETCHERS = [
    ("bilibili-popular", fetch_bilibili, 600),
    ("hackernews-algolia", fetch_hn, 600),
    ("weibo-hotsearch", fetch_weibo, 300),
    ("v2ex-hot", fetch_v2ex, 600),
    ("sspai-rss", fetch_sspai, 1800),
    ("juejin-rank", fetch_juejin, 600),
    ("36kr-rss", fetch_36kr, 3600),
    ("zhihu-hot", fetch_zhihu, 3600),
    # 借用整服务（P0-8）：未配置时标 needs_config，不影响现有源
    ("rsshub", fetch_rsshub, 600),
    ("trendradar", fetch_trendradar, 600),
    ("douyin-evil0ctal", fetch_douyin, 600),
    # S 线 GitHub 借用热点（deep2-datasources）
    ("gh-newsnow", fetch_gh_newsnow, 600),
    ("gh-dailyhot", fetch_gh_dailyhot, 600),
    # GDELT 全球新闻（证据不足清零·数据面线）：5s 节流+30min 缓存防 429
    ("gdelt-news", fetch_gdelt, 1800),
]

TTL_MAP = {sid: ttl for sid, _, ttl in FETCHERS}

def _within_ttl(st, ttl):
    if not st or not st.get("last_ok_at") or st.get("status") != "connected":
        return False
    try:
        last = datetime.fromisoformat(st["last_ok_at"])
    except (ValueError, TypeError):
        return False
    return (datetime.now(timezone.utc) - last).total_seconds() < ttl

def _refresh_one(sid, fn, ttl, force, status_map):
    """单源刷新：TTL 内跳过真请求；真请求计时并落探活元数据。

    返回 (result_dict, wrote_evidence)。状态写入只来自真请求结果：
    成功 connected、NeedsConfigError needs_config、其余 failed
    （保留旧 last_ok_at/last_count）。
    """
    import time as _time
    from .cache_layer import record_probe
    st = status_map.get(sid)
    if not force and _within_ttl(st, ttl):
        return ({"source": sid, "ok": True, "count": st.get("last_count") or 0,
                 "error": None, "skipped": True, "cached": True,
                 "last_ok_at": st.get("last_ok_at"), "ttl_seconds": ttl,
                 "data_time": st.get("last_ok_at")}, False)
    t0 = _time.monotonic()
    try:
        items = fn()
        latency = round((_time.monotonic() - t0) * 1000, 1)
        # 证据硬门落库补齐：每条热点证据带 source+data_time+content_hash
        # （2026-12-17 实测发现旧记录缺 source/hash，溯源不完整）。
        import hashlib as _hashlib
        fetched_at = _now()
        for it in items:
            it.setdefault("source", sid)
            it.setdefault("data_time", it.get("ts") or fetched_at)
            it.setdefault("fetched_at", fetched_at)
            if not it.get("content_hash"):
                basis = f"{sid}|{it.get('title','')}|{it.get('url','')}|{it.get('ts','')}"
                it["content_hash"] = _hashlib.sha256(basis.encode("utf-8")).hexdigest()
            db.add_evidence(it, _now())
        now = _now()
        detail = f"真请求成功，入库 {len(items)} 条，延迟 {latency}ms"
        db.set_source_status(sid, "connected", now, detail,
                             last_ok_at=now, last_count=len(items))
        record_probe(sid, ok=True, latency_ms=latency, count=len(items),
                     status="connected", detail=detail)
        return ({"source": sid, "ok": True, "count": len(items), "error": None,
                 "skipped": False, "last_ok_at": now, "ttl_seconds": ttl,
                 "latency_ms": latency, "data_time": now}, bool(items))
    except Exception as e:
        latency = round((_time.monotonic() - t0) * 1000, 1)
        from .borrowed_hotspots import NeedsConfigError
        if isinstance(e, NeedsConfigError):
            db.set_source_status(sid, "needs_config", _now(), str(e)[:300])
            record_probe(sid, ok=False, latency_ms=latency, count=0,
                         error=str(e), status="needs_config")
            return ({"source": sid, "ok": False, "count": 0,
                     "error": str(e)[:300], "skipped": False,
                     "status": "needs_config", "ttl_seconds": ttl,
                     "latency_ms": latency}, False)
        db.set_source_status(sid, "failed", _now(), str(e)[:200])
        record_probe(sid, ok=False, latency_ms=latency, count=0,
                     error=str(e), status="failed")
        return ({"source": sid, "ok": False, "count": 0,
                 "error": str(e)[:200], "skipped": False,
                 "ttl_seconds": ttl, "latency_ms": latency}, False)


def _source_timeout_s():
    try:
        return max(2.0, min(60.0, float(os.environ.get("CP_SOURCE_REFRESH_TIMEOUT_S", "25"))))
    except ValueError:
        return 25.0


def refresh_all(force=False, include_prices=True):
    """并行刷新全部热点源（单源超时降级，不拖垮整批），并探活价格源。

    结果保持 FETCHERS 顺序（确定性）；price_results 为价格源探活结果
    （TTL 节流，见 probe.probe_price_sources）。data_time 为本次刷新
    完成时间；逐源 data_time 为该源数据时间（缓存跳过时为 last_ok_at）。
    """
    from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeout
    import time as _time
    from .cache_layer import record_probe
    status_map = db.get_source_status()
    fetchers = list(FETCHERS)
    results = [None] * len(fetchers)
    wrote_evidence = False
    # 价格源探活与热点刷新并行（互不依赖），总时长取两者最大值而非叠加
    probe_future = None
    probe_pool = None
    if include_prices:
        probe_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="cp-probe-phase")
        from .probe import probe_price_sources
        probe_future = probe_pool.submit(probe_price_sources, force=force)
    if fetchers:
        timeout_s = _source_timeout_s()
        pool = ThreadPoolExecutor(max_workers=min(8, len(fetchers)),
                                  thread_name_prefix="cp-src-refresh")
        try:
            deadline = _time.monotonic() + timeout_s
            futures = {pool.submit(_refresh_one, sid, fn, ttl, force, status_map): i
                       for i, (sid, fn, ttl) in enumerate(fetchers)}
            for fut, i in futures.items():
                sid, _fn, ttl = fetchers[i]
                try:
                    result, wrote = fut.result(
                        timeout=max(0.0, deadline - _time.monotonic()))
                    results[i] = result
                    wrote_evidence = wrote_evidence or wrote
                except FuturesTimeout:
                    msg = f"刷新超时（>{timeout_s:.0f}s，已降级）"
                    db.set_source_status(sid, "failed", _now(), msg)
                    record_probe(sid, ok=False,
                                 latency_ms=round(timeout_s * 1000, 1),
                                 count=0, error=msg, status="failed")
                    results[i] = {"source": sid, "ok": False, "count": 0,
                                  "error": msg, "skipped": False,
                                  "ttl_seconds": ttl,
                                  "latency_ms": round(timeout_s * 1000, 1)}
                except Exception as e:  # _refresh_one 已兜底，此为最后防线
                    results[i] = {"source": sid, "ok": False, "count": 0,
                                  "error": f"{type(e).__name__}: {e}"[:200],
                                  "skipped": False, "ttl_seconds": ttl}
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
    if wrote_evidence:
        # 同 importer：证据池写入后失效热点缓存，避免 TTL 窗口内不可见。
        try:
            from ..services.hotspots import invalidate_hotspots_cache
            invalidate_hotspots_cache()
        except Exception:
            pass
    out = {"results": results, "data_time": _now()}
    if include_prices:
        try:
            out["price_results"] = probe_future.result(timeout=150)["results"]
        except Exception as e:
            out["price_results"] = []
            out["price_probe_error"] = f"{type(e).__name__}: {e}"[:200]
        finally:
            if probe_pool is not None:
                probe_pool.shutdown(wait=False, cancel_futures=True)
    return out
