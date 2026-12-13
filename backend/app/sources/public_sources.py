
import os, ssl, re
from pathlib import Path
import httpx
from datetime import datetime, timezone
from .. import db

def make_client(timeout=8):
    """本机 egress 代理兼容：显式取 HTTPS_PROXY、trust_env=False 绕 NO_PROXY [::1] 解析 bug、系统 CA 含代理 MITM 证书。"""
    proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
    ca = "/etc/ssl/certs/ca-certificates.crt"
    verify = ssl.create_default_context(cafile=ca) if Path(ca).exists() else True
    return httpx.Client(proxy=proxy, trust_env=False, timeout=timeout, follow_redirects=True, verify=verify,
                        headers={"User-Agent":"Mozilla/5.0 CommercePilot/0.1"})

def _now(): return datetime.now(timezone.utc).isoformat()

def fetch_bilibili():
    with make_client(8) as c:
        r=c.get("https://api.bilibili.com/x/web-interface/popular?ps=10&pn=1"); r.raise_for_status()
        data=r.json(); items=[]
        for it in (data.get("data") or {}).get("list",[])[:10]:
            items.append({"platform":"bilibili","title":it.get("title",""),"url":f"https://www.bilibili.com/video/{it.get('bvid','')}","likes":(it.get("stat") or {}).get("like",0),"excerpt":(it.get("desc") or "")[:120],"ts":_now(),"market":"domestic","category":"公开源"})
        return items

def fetch_hn():
    with make_client(8) as c:
        r=c.get("https://hn.algolia.com/api/v1/search?tags=front_page&hitsPerPage=10"); r.raise_for_status()
        items=[]
        for h in r.json().get("hits",[])[:10]:
            items.append({"platform":"hackernews","title":h.get("title") or h.get("story_title") or "","url":h.get("url") or f"https://news.ycombinator.com/item?id={h.get('objectID','')}","likes":h.get("points",0),"excerpt":"","ts":h.get("created_at") or _now(),"market":"cross_border","category":"公开源"})
        return items

def fetch_36kr():
    with make_client(8) as c:
        r=c.get("https://36kr.com/feed"); r.raise_for_status()
        text=r.text
        titles=re.findall(r"<item>.*?<title>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</title>", text, re.S)
        links=re.findall(r"<item>.*?<link>(.*?)</link>", text, re.S)
        items=[]
        for i,t in enumerate(titles[:10]):
            items.append({"platform":"36kr","title":t.strip(),"url":links[i].strip() if i<len(links) else "https://36kr.com","likes":0,"excerpt":"","ts":_now(),"market":"domestic","category":"公开源"})
        return items

FETCHERS = [("bilibili-popular", fetch_bilibili), ("hackernews-algolia", fetch_hn), ("36kr-rss", fetch_36kr)]

def refresh_all():
    results=[]
    for sid, fn in FETCHERS:
        try:
            items=fn()
            if sid=="36kr-rss" and len(items)==0:
                db.set_source_status(sid,"failed",_now(),"可达但内容非 RSS（返回 HTML 页面，解析 0 条）")
                results.append({"source":sid,"ok":False,"count":0,"error":"可达但内容非 RSS"})
                continue
            for it in items: db.add_evidence(it, _now())
            db.set_source_status(sid,"connected",_now(),f"真请求成功，入库 {len(items)} 条")
            results.append({"source":sid,"ok":True,"count":len(items),"error":None})
        except Exception as e:
            db.set_source_status(sid,"failed",_now(),str(e)[:200])
            results.append({"source":sid,"ok":False,"count":0,"error":str(e)[:200]})
    return {"results": results}
