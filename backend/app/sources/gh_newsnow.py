"""热点聚合借用：NewsNow（newsnext/newsnow，MIT，~22.6k stars）。

集成方式：独立服务 HTTP 调用其公开实例 JSON API（默认官方演示实例
newsnow.busiyi.world，NEWSNOW_BASE_URL 可覆盖为自托管实例），不并入
其代码。只用免登录公开榜单路由（头条/百度/抖音/华尔街见闻/财联社，
知乎/36氪一并尝试、单路由失败不拖垮整源）。上游为各平台公开榜单
接口；本适配器请求频率克制（刷新 TTL 600s，实例侧自带 30 分钟缓存）。
维护状态注记：上游 README 已宣布下一代 NewsNext 且暂停接受贡献，
API 形态可能变化——解析层做容错，失败如实标 failed 并保留旧记录。
"""
import os
from datetime import datetime, timezone

from .borrowed_hotspots import NeedsConfigError
from .public_sources import make_client, _validate

DEFAULT_BASE = "https://newsnow.busiyi.world"

# (newsnow source id, platform, label)
DEFAULT_ROUTES = [
    ("toutiao", "toutiao", "今日头条·NewsNow"),
    ("baidu", "baidu", "百度热搜·NewsNow"),
    ("douyin", "douyin", "抖音热榜·NewsNow"),
    ("wallstreetcn", "wallstreetcn", "华尔街见闻·NewsNow"),
    ("cls", "cls", "财联社·NewsNow"),
    ("zhihu", "zhihu", "知乎热榜·NewsNow"),
    ("36kr", "36kr", "36氪·NewsNow"),
]


def _now():
    return datetime.now(timezone.utc).isoformat()


def newsnow_base_url() -> str:
    return (os.environ.get("NEWSNOW_BASE_URL", "").strip() or DEFAULT_BASE).rstrip("/")


def newsnow_routes() -> list:
    raw = os.environ.get("NEWSNOW_ROUTES", "").strip()
    if not raw:
        return list(DEFAULT_ROUTES)
    routes = []
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        if "|" in part:
            sid, platform = part.split("|", 1)
        else:
            sid, platform = part, part
        routes.append((sid.strip(), platform.strip(), f"{platform.strip()}·NewsNow"))
    return routes


def newsnow_status() -> dict:
    base = newsnow_base_url()
    mode = "public" if base == DEFAULT_BASE else "self-hosted"
    return {"status": "available",
            "detail": f"NewsNow（newsnext/newsnow，MIT）{mode} 实例 {base}，"
                      f"路由 {[r[0] for r in newsnow_routes()]}；上游已宣布 "
                      f"NewsNext 继任、暂停接受贡献，API 变化时如实标 failed"}


def parse_newsnow_payload(payload: dict, platform: str, label: str) -> list:
    """解析 NewsNow /api/s 响应 {status, items:[{title,url,extra}]}。"""
    items = []
    for it in (payload or {}).get("items") or []:
        if not isinstance(it, dict):
            continue
        title = str(it.get("title") or "").strip()
        if not title:
            continue
        extra = it.get("extra") if isinstance(it.get("extra"), dict) else {}
        items.append({
            "platform": platform, "title": title,
            "url": it.get("url") or it.get("mobileUrl") or "",
            "likes": extra.get("info") or 0,
            "excerpt": label, "ts": _now(),
            "market": "domestic", "category": "公开源"})
    return _validate(items[:20], label)


def fetch_newsnow(client=None) -> list:
    base = newsnow_base_url()
    if not base:
        raise NeedsConfigError("NewsNow 未配置实例地址")
    own = client is None
    client = client or make_client(12)
    items, errors = [], []
    try:
        for sid, platform, label in newsnow_routes():
            try:
                r = client.get(f"{base}/api/s", params={"id": sid})
                r.raise_for_status()
                items.extend(parse_newsnow_payload(r.json(), platform, label))
            except Exception as e:  # 单路由失败不拖垮整源
                errors.append(f"{sid}: {type(e).__name__}: {e}")
    finally:
        if own:
            client.close()
    if not items:
        raise ValueError("NewsNow 全部路由失败: " + "; ".join(errors)[:300])
    return items
