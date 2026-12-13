"""国内 MCP/连接器注册表：真实验证状态，不编造可用性。

验证记录（2026-12-13 实测）：
- Open-Meteo 天气：免密钥，预报+地理编码 API 实测返回真实数据
  （杭州 11.3°C/小雨）→ connected，工具 query_weather 真实接通。
- 高德地图 MCP（官方）：Streamable HTTP 端点 https://mcp.amap.com/mcp
  可达；REST 无 key 实测返回 INVALID_USER_KEY → needs_key，
  需在高德开放平台申请「Web 服务」Key（env AMAP_MAPS_API_KEY）。
- 快递100 MCP（官方）：SSE/Streamable/stdio 三种接入，均需
  KUAIDI100_API_KEY（注册后有免费额度）→ needs_key。
- 和风天气：需 API Key（env QWEATHER_API_KEY），免费订阅有额度
  → needs_key（与 Open-Meteo 互为天气源备选）。
"""
from .base import (STATUS_CONFIGURED_UNVERIFIED, STATUS_NEEDS_KEY, env)
from .weather import query_weather

DOMESTIC_MCP = [
    {
        "id": "open-meteo-weather",
        "name": "Open-Meteo 天气",
        "kind": "api_wrapped_as_tool",
        "env": None,
        "endpoint": "https://api.open-meteo.com/v1/forecast",
        "tools": ["query_weather"],
        "apply": "免密钥免注册，直接可用（CC BY 4.0）",
        "verified": "2026-12-13 实测：杭州预报+地理编码返回真实数据",
    },
    {
        "id": "amap-maps-mcp",
        "name": "高德地图 MCP（官方）",
        "kind": "mcp_remote_streamable_http",
        "env": "AMAP_MAPS_API_KEY",
        "endpoint": "https://mcp.amap.com/mcp?key=<AMAP_MAPS_API_KEY>",
        "tools": ["maps_geo", "maps_regeocode", "maps_weather",
                  "maps_text_search", "maps_around_search", "maps_direction_driving"],
        "apply": "高德开放平台 lbs.amap.com 注册开发者 → 创建应用 → 添加「Web 服务」Key",
        "verified": "2026-12-13 实测：MCP 端点可达；REST 无 key 返回 INVALID_USER_KEY",
    },
    {
        "id": "kuaidi100-mcp",
        "name": "快递100 MCP（官方）",
        "kind": "mcp_remote_sse_or_stdio",
        "env": "KUAIDI100_API_KEY",
        "endpoint": "https://api.kuaidi100.com/mcp/streamable?key=<KUAIDI100_API_KEY>",
        "tools": ["query_trace", "estimate_time", "estimate_price"],
        "apply": "快递100 API 开放平台 api.kuaidi100.com 注册 → 企业管理后台取授权 Key（有免费额度）",
        "verified": "2026-12-13 核查：官方文档与 PyPI kuaidi100-mcp 均要求 KUAIDI100_API_KEY",
    },
    {
        "id": "qweather",
        "name": "和风天气",
        "kind": "api",
        "env": "QWEATHER_API_KEY",
        "endpoint": "https://devapi.qweather.com/v7/weather/now",
        "tools": ["query_weather_qweather"],
        "apply": "和风天气开发平台 dev.qweather.com 注册 → 创建项目取 API Key（免费订阅有额度）",
        "verified": "2026-12-13 核查：官方 API 需 key；未实测（无 key）",
    },
]


def _entry_status(entry: dict) -> str:
    if entry["env"] is None:
        return "connected"
    if env(entry["env"]):
        return STATUS_CONFIGURED_UNVERIFIED
    return STATUS_NEEDS_KEY


def list_domestic_mcp_status() -> list:
    return [{**e, "status": _entry_status(e)} for e in DOMESTIC_MCP]


def query_amap_poi(keyword: str, city: str = "", client=None) -> dict:
    """高德 POI 查询：无 key 明示 needs_key；有 key 走 REST 文本搜索。"""
    key = env("AMAP_MAPS_API_KEY")
    if not key:
        return {"ok": False, "status": STATUS_NEEDS_KEY, "source": "amap",
                "detail": "未配置 AMAP_MAPS_API_KEY；申请：高德开放平台创建应用并添加「Web 服务」Key"}
    from .http_client import make_client
    own = client is None
    client = client or make_client(10.0)
    try:
        resp = client.get("https://restapi.amap.com/v3/place/text",
                          params={"key": key, "keywords": keyword,
                                  "city": city, "offset": 10})
        data = resp.json()
    finally:
        if own:
            client.close()
    if data.get("status") != "1":
        return {"ok": False, "status": "error", "source": "amap",
                "detail": f"高德返回 {data.get('info')}（infocode={data.get('infocode')}）"}
    pois = [{"name": p.get("name"), "address": p.get("address"),
             "location": p.get("location"), "type": p.get("type")}
            for p in data.get("pois") or []]
    return {"ok": True, "status": "connected", "source": "amap",
            "keyword": keyword, "city": city, "pois": pois}


def query_express(tracking_no: str, phone: str = "", client=None) -> dict:
    """快递轨迹查询：无 key 明示 needs_key；有 key 走快递100 实时查询 API。"""
    key = env("KUAIDI100_API_KEY")
    if not key:
        return {"ok": False, "status": STATUS_NEEDS_KEY, "source": "kuaidi100",
                "detail": "未配置 KUAIDI100_API_KEY；申请：快递100 API 开放平台注册取授权 Key（有免费额度）"}
    from .http_client import make_client
    own = client is None
    client = client or make_client(10.0)
    try:
        resp = client.post("https://poll.kuaidi100.com/poll/query.do",
                           data={"key": key, "num": tracking_no, "phone": phone})
        data = resp.json()
    finally:
        if own:
            client.close()
    if data.get("status") != "200":
        return {"ok": False, "status": "error", "source": "kuaidi100",
                "detail": f"快递100返回 status={data.get('status')} message={data.get('message')}"}
    return {"ok": True, "status": "connected", "source": "kuaidi100",
            "tracking_no": tracking_no, "state": data.get("state"),
            "traces": data.get("data") or []}


__all__ = ["DOMESTIC_MCP", "list_domestic_mcp_status", "query_amap_poi",
           "query_express", "query_weather"]
