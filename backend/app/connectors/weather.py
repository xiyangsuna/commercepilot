"""天气查询：Open-Meteo 免密钥真实接通（2026-12-13 实测）。

- 地理编码：https://geocoding-api.open-meteo.com/v1/search?name=&language=zh
- 预报：https://api.open-meteo.com/v1/forecast?current=...&daily=...
实测记录（2026-12-13 18:15 CST）：杭州 current 温度 11.3°C、
weather_code 61（小雨），地理编码返回杭州 30.29365/120.16142。
无密钥、无注册，CC BY 4.0 数据许可；电商场景用途：选品季节性、
物流时效提示、直播/大促天气风险提示。
"""
from typing import Optional

import httpx

GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"

# WMO weather_code → 中文（Open-Meteo 文档口径）
WMO_LABELS = {
    0: "晴", 1: "多云间晴", 2: "多云", 3: "阴", 45: "雾", 48: "雾凇",
    51: "毛毛雨（小）", 53: "毛毛雨（中）", 55: "毛毛雨（大）",
    56: "冻毛毛雨（小）", 57: "冻毛毛雨（大）",
    61: "小雨", 63: "中雨", 65: "大雨", 66: "冻雨（小）", 67: "冻雨（大）",
    71: "小雪", 73: "中雪", 75: "大雪", 77: "雪粒",
    80: "阵雨（小）", 81: "阵雨（中）", 82: "阵雨（大）",
    85: "阵雪（小）", 86: "阵雪（大）", 95: "雷阵雨",
    96: "雷阵雨伴小冰雹", 99: "雷阵雨伴大冰雹",
}


class WeatherUpstreamError(Exception):
    """Open-Meteo 上游不可用；调用方应降级为结构化 502，而非裸 500。"""

    def __init__(self, message="天气服务暂时不可用，请稍后重试", status_code=None):
        super().__init__(message)
        self.status_code = status_code


def _get_json(url: str, params: dict, client: Optional[httpx.Client]) -> dict:
    from .http_client import make_client
    own = client is None
    client = client or make_client(10.0)
    try:
        resp = client.get(url, params=params)
        resp.raise_for_status()
        data = resp.json()
        if not isinstance(data, dict):
            raise WeatherUpstreamError("天气服务返回格式异常，请稍后重试")
        return data
    except WeatherUpstreamError:
        raise
    except httpx.HTTPStatusError as e:
        status = e.response.status_code if e.response is not None else None
        if status == 429:
            raise WeatherUpstreamError("天气服务请求过于频繁，请稍后再试", status) from None
        raise WeatherUpstreamError("天气服务暂时不可用，请稍后重试", status) from None
    except (httpx.HTTPError, ValueError) as e:
        raise WeatherUpstreamError("天气服务暂时不可用，请稍后重试") from None
    finally:
        if own:
            client.close()


def geocode(city: str, client: Optional[httpx.Client] = None) -> Optional[dict]:
    data = _get_json(GEOCODE_URL, {"name": city, "count": 1, "language": "zh",
                                   "format": "json"}, client)
    results = data.get("results") or []
    if not results:
        return None
    r = results[0]
    return {"name": r.get("name"), "latitude": r.get("latitude"),
            "longitude": r.get("longitude"), "admin1": r.get("admin1"),
            "country": r.get("country"), "timezone": r.get("timezone")}


def query_weather(city: str = "杭州", client: Optional[httpx.Client] = None) -> dict:
    """按城市名查当前天气 + 3 日预报；查不到城市返回 ok=False 明示。"""
    loc = geocode(city, client=client)
    if loc is None:
        return {"ok": False, "status": "not_found", "city": city,
                "detail": f"Open-Meteo 地理编码未找到城市：{city}"}
    data = _get_json(FORECAST_URL, {
        "latitude": loc["latitude"], "longitude": loc["longitude"],
        "current": "temperature_2m,relative_humidity_2m,weather_code,wind_speed_10m",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max",
        "forecast_days": 3, "timezone": "Asia/Shanghai",
    }, client)
    cur = data.get("current") or {}
    daily = data.get("daily") or {}
    days = []
    for i, date in enumerate(daily.get("time") or []):
        code = (daily.get("weather_code") or [None] * 9)[i]
        days.append({
            "date": date,
            "label": WMO_LABELS.get(code, f"未知代码{code}"),
            "temp_max": (daily.get("temperature_2m_max") or [None] * 9)[i],
            "temp_min": (daily.get("temperature_2m_min") or [None] * 9)[i],
            "precip_probability": (daily.get("precipitation_probability_max") or [None] * 9)[i],
        })
    code = cur.get("weather_code")
    return {
        "ok": True, "status": "connected", "source": "open-meteo",
        "city": loc["name"], "admin1": loc.get("admin1"),
        "latitude": loc["latitude"], "longitude": loc["longitude"],
        "current": {
            "time": cur.get("time"),
            "temperature_c": cur.get("temperature_2m"),
            "humidity_pct": cur.get("relative_humidity_2m"),
            "weather_code": code,
            "label": WMO_LABELS.get(code, f"未知代码{code}"),
            "wind_speed_kmh": cur.get("wind_speed_10m"),
        },
        "daily": days,
    }
