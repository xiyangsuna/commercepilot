"""热点聚合借用：DailyHotApi（imsyy/DailyHotApi，MIT，~4.1k stars）。

集成方式：独立服务 HTTP 调用（官方 Docker 镜像 imsyy/dailyhot-api
自托管，DAILYHOT_BASE_URL 指向实例），不并入其代码。只启用免登录
路由（头条/百度/知乎/36氪/抖音），其上游为各平台公开榜单接口；
不启用任何需 Cookie 的路由配置。

现状（2026-12-14 实测）：官方公共演示实例 api-hot.imsyy.top 自本机
出口不可达（连接被断开），故默认 needs_config；运营者自托管官方
镜像后设 DAILYHOT_BASE_URL 即启用。解析按其公开 API 契约
{code, data:[{title,url,mobileUrl,hot}], updateTime}，单路由失败
不拖垮整源，全部失败如实标 failed。
"""
import os
from datetime import datetime, timezone

from .borrowed_hotspots import NeedsConfigError
from .public_sources import make_client, _validate

# (route, platform, label)
DEFAULT_ROUTES = [
    ("toutiao", "toutiao", "今日头条·DailyHotApi"),
    ("baidu", "baidu", "百度热搜·DailyHotApi"),
    ("zhihu", "zhihu", "知乎热榜·DailyHotApi"),
    ("36kr", "36kr", "36氪人气榜·DailyHotApi"),
    ("douyin", "douyin", "抖音热榜·DailyHotApi"),
]


def _now():
    return datetime.now(timezone.utc).isoformat()


def dailyhot_base_url() -> str:
    return os.environ.get("DAILYHOT_BASE_URL", "").strip().rstrip("/")


def dailyhot_routes() -> list:
    raw = os.environ.get("DAILYHOT_ROUTES", "").strip()
    if not raw:
        return list(DEFAULT_ROUTES)
    routes = []
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        if "|" in part:
            route, platform = part.split("|", 1)
        else:
            route, platform = part, part
        routes.append((route.strip(), platform.strip(), f"{platform.strip()}·DailyHotApi"))
    return routes


def dailyhot_status() -> dict:
    base = dailyhot_base_url()
    if not base:
        return {"status": "needs_config",
                "detail": "DailyHotApi（imsyy/DailyHotApi，MIT）未配置实例："
                          "官方公共演示实例 api-hot.imsyy.top 自本机出口不可达"
                          "（2026-12-14 实测连接断开）；自托管官方镜像 "
                          "imsyy/dailyhot-api 后设 DAILYHOT_BASE_URL 启用"}
    return {"status": "available",
            "detail": f"DailyHotApi 实例 {base}，路由 {[r[0] for r in dailyhot_routes()]}"}


def parse_dailyhot_payload(payload: dict, platform: str, label: str) -> list:
    """解析 DailyHotApi 响应 {code, data:[{title,url,mobileUrl,hot,desc}]}。"""
    items = []
    for it in (payload or {}).get("data") or []:
        if not isinstance(it, dict):
            continue
        title = str(it.get("title") or "").strip()
        if not title:
            continue
        items.append({
            "platform": platform, "title": title,
            "url": it.get("url") or it.get("mobileUrl") or "",
            "likes": it.get("hot") or 0,
            "excerpt": label, "ts": _now(),
            "market": "domestic", "category": "公开源"})
    return _validate(items[:20], label)


def fetch_dailyhot(client=None) -> list:
    base = dailyhot_base_url()
    if not base:
        raise NeedsConfigError(dailyhot_status()["detail"])
    own = client is None
    client = client or make_client(12)
    items, errors = [], []
    try:
        for route, platform, label in dailyhot_routes():
            try:
                r = client.get(f"{base}/{route}")
                r.raise_for_status()
                items.extend(parse_dailyhot_payload(r.json(), platform, label))
            except Exception as e:  # 单路由失败不拖垮整源
                errors.append(f"{route}: {type(e).__name__}: {e}")
    finally:
        if own:
            client.close()
    if not items:
        raise ValueError("DailyHotApi 全部路由失败: " + "; ".join(errors)[:300])
    return items
