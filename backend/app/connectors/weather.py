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
            raise WeatherUpstreamError(
                "天气服务请求过于频繁（HTTP 429），请稍后再试", status) from None
        raise WeatherUpstreamError(
            f"天气服务暂时不可用（HTTP {status}），请稍后重试", status) from None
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


CACHE_TTL_SECONDS = 1800  # 天气 30min 缓存：二次查询秒回并明示 data_time


def _record_weather_probe(ok, latency_ms, error=None, count=None):
    """真实查询即探活：结果写入数据源状态（open-meteo-weather）。"""
    try:
        from datetime import datetime, timezone

        from .. import db
        from ..sources.cache_layer import record_probe
        now = datetime.now(timezone.utc).isoformat()
        if ok:
            db.set_source_status("open-meteo-weather", "connected", now,
                                 f"真请求成功，延迟 {latency_ms}ms",
                                 last_ok_at=now, last_count=count)
            record_probe("open-meteo-weather", ok=True, latency_ms=latency_ms,
                         count=count, status="connected")
        else:
            db.set_source_status("open-meteo-weather", "failed", now,
                                 str(error)[:200])
            record_probe("open-meteo-weather", ok=False, latency_ms=latency_ms,
                         count=0, error=str(error), status="failed")
    except Exception:
        pass


def query_weather(city: str = "杭州", client: Optional[httpx.Client] = None,
                  force_refresh: bool = False) -> dict:
    """按城市名查当前天气 + 3 日预报；查不到城市返回 ok=False 明示。

    真实路径（client=None）走 30min 落库缓存：TTL 内秒回并带
    cached=True 与 data_time；force_refresh 绕过缓存真请求。
    注入 client（测试）时直连不缓存。
    """
    import time as _time
    from datetime import datetime, timezone

    cache_key = f"weather|{city}"
    if client is None and not force_refresh:
        from ..sources.cache_layer import cache_lookup
        hit = cache_lookup(cache_key)
        if hit is not None:
            payload, data_time = hit
            return {**payload, "cached": True, "data_time": data_time}
    t0 = _time.monotonic()
    try:
        result = _query_weather_live(city, client=client)
    except WeatherUpstreamError as e:
        if client is None:
            _record_weather_probe(False, round((_time.monotonic() - t0) * 1000, 1),
                                  error=e)
        raise
    latency = round((_time.monotonic() - t0) * 1000, 1)
    data_time = datetime.now(timezone.utc).isoformat()
    result = {**result, "cached": False, "data_time": data_time,
              "latency_ms": latency}
    if client is None:
        _record_weather_probe(bool(result.get("ok")), latency,
                              error=result.get("detail"), count=1)
        if result.get("ok"):
            from ..sources.cache_layer import cache_store
            cache_store(cache_key, city, "weather",
                        {k: v for k, v in result.items()
                         if k not in ("cached", "latency_ms")},
                        CACHE_TTL_SECONDS, fetched_at=data_time)
    return result


def _query_weather_live(city: str = "杭州", client: Optional[httpx.Client] = None) -> dict:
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
