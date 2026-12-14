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

def refresh_all(force=False):
    status_map = db.get_source_status()
    results=[]
    _wrote_evidence = False
    for sid, fn, ttl in FETCHERS:
        st = status_map.get(sid)
        if not force and _within_ttl(st, ttl):
            results.append({"source":sid,"ok":True,"count":st.get("last_count") or 0,"error":None,
                            "skipped":True,"cached":True,"last_ok_at":st.get("last_ok_at"),"ttl_seconds":ttl})
            continue
        try:
            items=fn()
            for it in items: db.add_evidence(it, _now())
            if items: _wrote_evidence = True
            now=_now()
            db.set_source_status(sid,"connected",now,f"真请求成功，入库 {len(items)} 条",last_ok_at=now,last_count=len(items))
            results.append({"source":sid,"ok":True,"count":len(items),"error":None,"skipped":False,"last_ok_at":now,"ttl_seconds":ttl})
        except Exception as e:
            from .borrowed_hotspots import NeedsConfigError
            if isinstance(e, NeedsConfigError):
                db.set_source_status(sid,"needs_config",_now(),str(e)[:300])
                results.append({"source":sid,"ok":False,"count":0,"error":str(e)[:300],"skipped":False,"status":"needs_config","ttl_seconds":ttl})
                continue
            db.set_source_status(sid,"failed",_now(),str(e)[:200])
            results.append({"source":sid,"ok":False,"count":0,"error":str(e)[:200],"skipped":False,"ttl_seconds":ttl})
    if _wrote_evidence:
        # 同 importer：证据池写入后失效热点缓存，避免 TTL 窗口内不可见。
        try:
            from ..services.hotspots import invalidate_hotspots_cache
            invalidate_hotspots_cache()
        except Exception:
            pass
    return {"results": results}
