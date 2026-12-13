"""热点聚合借用整服务（P0-8 借用调研并入）：RSSHub / TrendRadar / 抖音 API。

借用原则：独立整服务 HTTP 调用，不并入其代码——
- RSSHub（DIYgod/RSSHub，AGPL-3.0）：独立服务调用无传染；默认自托管
  （docker-compose 内置 rsshub 服务），公共实例 https://rsshub.app 可选。
- TrendRadar（sansan0/TrendRadar，GPL-3.0）：独立部署（官方镜像
  wantcat/trendradar），本模块只拉取其聚合 feed，不并入代码；
  未部署时 needs_config，现有公开源照常。
- Evil0ctal/Douyin_TikTok_Download_API（Apache-2.0）：整服务可选，
  默认关；公开数据采集存在平台条款灰区，启用者自担合规风险。

未配置时 fetch_* 抛 NeedsConfigError，refresh 层标 needs_config
而非 failed。
"""
import os
import re
from datetime import datetime, timezone

from .public_sources import make_client, _validate


class NeedsConfigError(RuntimeError):
    pass


def _now():
    return datetime.now(timezone.utc).isoformat()


# ---------------- RSSHub ----------------

DEFAULT_RSSHUB_ROUTES = [
    ("/weibo/search/hot", "weibo", "微博热搜·RSSHub"),
    ("/zhihu/hot", "zhihu", "知乎热榜·RSSHub"),
    ("/36kr/hot-list", "36kr", "36氪热榜·RSSHub"),
    ("/bilibili/popular/all", "bilibili", "B站热门·RSSHub"),
]


def rsshub_base_url() -> str:
    """自托管优先：RSSHUB_BASE_URL（compose 默认 http://rsshub:1200）；
    RSSHUB_USE_PUBLIC=1 时用公共实例 https://rsshub.app。"""
    base = os.environ.get("RSSHUB_BASE_URL", "").strip()
    if base:
        return base.rstrip("/")
    if os.environ.get("RSSHUB_USE_PUBLIC") in ("1", "true", "True"):
        return "https://rsshub.app"
    return ""


def rsshub_routes() -> list:
    raw = os.environ.get("RSSHUB_ROUTES", "").strip()
    if not raw:
        return list(DEFAULT_RSSHUB_ROUTES)
    routes = []
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        if "|" in part:
            path, platform = part.split("|", 1)
        else:
            path, platform = part, "rsshub"
        routes.append((path.strip(), platform.strip(),
                       f"{platform.strip()}·RSSHub"))
    return routes


def rsshub_status() -> dict:
    base = rsshub_base_url()
    if not base:
        return {"status": "needs_config",
                "detail": "未配置 RSSHUB_BASE_URL：docker compose 自托管 "
                          "rsshub 服务（默认 http://rsshub:1200），或设 "
                          "RSSHUB_USE_PUBLIC=1 使用公共实例 rsshub.app"}
    mode = "public" if base == "https://rsshub.app" else "self-hosted"
    return {"status": "available",
            "detail": f"RSSHub {mode} 实例 {base}，路由 "
                      f"{[r[0] for r in rsshub_routes()]}"}


def parse_rsshub_feed(text: str, platform: str, label: str) -> list:
    """解析 RSSHub 输出（RSS 2.0 / Atom 均可），产出证据条目。"""
    items = []
    # RSS 2.0 <item>
    for block in re.findall(r"<item>(.*?)</item>", text, re.S):
        title = re.search(r"<title>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</title>",
                          block, re.S)
        link = re.search(r"<link>(.*?)</link>", block, re.S)
        date = re.search(r"<pubDate>(.*?)</pubDate>", block, re.S)
        if title and title.group(1).strip():
            items.append({
                "platform": platform, "title": title.group(1).strip(),
                "url": link.group(1).strip() if link else "",
                "likes": 0, "excerpt": label,
                "ts": date.group(1).strip() if date else _now(),
                "market": "domestic", "category": "公开源"})
    if not items:
        # Atom <entry>
        for block in re.findall(r"<entry>(.*?)</entry>", text, re.S):
            title = re.search(r"<title[^>]*>(.*?)</title>", block, re.S)
            link = re.search(r'<link[^>]*href="([^"]+)"', block)
            if title and title.group(1).strip():
                items.append({
                    "platform": platform, "title": title.group(1).strip(),
                    "url": link.group(1) if link else "",
                    "likes": 0, "excerpt": label, "ts": _now(),
                    "market": "domestic", "category": "公开源"})
    return _validate(items[:15], label)


def fetch_rsshub(client=None) -> list:
    base = rsshub_base_url()
    if not base:
        raise NeedsConfigError(rsshub_status()["detail"])
    own = client is None
    client = client or make_client(10)
    items, errors = [], []
    try:
        for path, platform, label in rsshub_routes():
            try:
                r = client.get(base + path)
                r.raise_for_status()
                items.extend(parse_rsshub_feed(r.text, platform, label))
            except Exception as e:  # 单路由失败不拖垮整源
                errors.append(f"{path}: {type(e).__name__}: {e}")
    finally:
        if own:
            client.close()
    if not items:
        raise ValueError("RSSHub 全部路由失败: " + "; ".join(errors)[:300])
    return items


# ---------------- TrendRadar ----------------

def trendradar_feed_url() -> str:
    return os.environ.get("TRENDRADAR_FEED_URL", "").strip()


def trendradar_status() -> dict:
    url = trendradar_feed_url()
    if not url:
        return {"status": "needs_config",
                "detail": "TrendRadar 未部署：docker compose --profile "
                          "trendradar up -d 后将 TRENDRADAR_FEED_URL 指向其"
                          "聚合 feed（JSON/RSS）；未部署时现有公开源照常工作。"
                          "GPL 独立部署调用，不并入代码"}
    return {"status": "available",
            "detail": f"TrendRadar 聚合 feed 已配置: {url}"}


def parse_trendradar_feed(payload, content_type: str = "") -> list:
    """解析 TrendRadar 聚合输出：JSON 列表或 RSS 文本，容错字段名。"""
    if isinstance(payload, str):
        return parse_rsshub_feed(payload, "trendradar", "TrendRadar 聚合")
    rows = payload
    if isinstance(payload, dict):
        for key in ("items", "data", "news", "results", "list"):
            if isinstance(payload.get(key), list):
                rows = payload[key]
                break
        else:
            rows = []
    items = []
    for it in rows or []:
        if not isinstance(it, dict):
            continue
        title = it.get("title") or it.get("name") or it.get("keyword") or ""
        if not str(title).strip():
            continue
        items.append({
            "platform": it.get("platform") or it.get("source") or "trendradar",
            "title": str(title).strip(),
            "url": it.get("url") or it.get("link") or "",
            "likes": it.get("hot") or it.get("heat") or it.get("score") or 0,
            "excerpt": "TrendRadar 聚合",
            "ts": it.get("time") or it.get("ts") or _now(),
            "market": "domestic", "category": "公开源"})
    return _validate(items[:30], "TrendRadar 聚合")


def fetch_trendradar(client=None) -> list:
    url = trendradar_feed_url()
    if not url:
        raise NeedsConfigError(trendradar_status()["detail"])
    own = client is None
    client = client or make_client(10)
    try:
        r = client.get(url)
        r.raise_for_status()
        ctype = r.headers.get("content-type", "")
        if "json" in ctype or url.endswith(".json"):
            return parse_trendradar_feed(r.json(), ctype)
        return parse_trendradar_feed(r.text, ctype)
    finally:
        if own:
            client.close()


# ---------------- 抖音 Evil0ctal（可选整服务，灰区标注） ----------------

def douyin_base_url() -> str:
    return os.environ.get("DOUYIN_API_BASE_URL", "").strip().rstrip("/")


def douyin_status() -> dict:
    base = douyin_base_url()
    if not base:
        return {"status": "needs_config",
                "detail": "抖音整服务未启用（默认关）：自部署 "
                          "Evil0ctal/Douyin_TikTok_Download_API（Apache-2.0）"
                          "后设置 DOUYIN_API_BASE_URL。注意：公开数据采集"
                          "存在平台条款灰区，启用者自担合规风险"}
    return {"status": "available",
            "detail": f"抖音整服务已配置: {base}（公开数据采集灰区，"
                      "平台条款风险自担）"}


def fetch_douyin(client=None) -> list:
    base = douyin_base_url()
    if not base:
        raise NeedsConfigError(douyin_status()["detail"])
    own = client is None
    client = client or make_client(10)
    try:
        r = client.get(base + "/api/douyin/web/fetch_hot_search_result")
        r.raise_for_status()
        data = r.json()
        rows = (((data.get("data") or {}).get("data") or {}).get("word_list")
                or (data.get("data") or {}).get("word_list") or [])
        items = []
        for it in rows[:20]:
            word = it.get("word") or it.get("title") or ""
            if not str(word).strip():
                continue
            items.append({
                "platform": "douyin", "title": str(word).strip(),
                "url": "https://www.douyin.com/search/"
                       + str(word).strip(),
                "likes": it.get("hot_value") or 0,
                "excerpt": "抖音热搜（整服务采集，灰区标注）",
                "ts": _now(), "market": "domestic", "category": "公开源"})
        return _validate(items, "抖音热搜")
    finally:
        if own:
            client.close()
