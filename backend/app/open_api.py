"""对外开放 API（enterprise-pg-demock C 线）：API Key 鉴权 + 快拉数据端点。

- 鉴权：X-API-Key 头（或 Authorization: Bearer cp_...）校验既有
  gap_api_tokens 令牌（哈希存储/过期/吊销，管理端 /api/gap/tokens
  发放）；校验在 auth.AuthMiddleware 的开放路径分支完成，本模块
  提供令牌解析与端点。开放端点只读（scopes=read），令牌不能访问
  管理/写端点（角色 operator 且路径限 /api/open/）。
- 限流：platform_router 的 open 档（OPEN_API_RATE_PER_MIN，默认
  120/分，维度=令牌名+IP），429 带 Retry-After 与 X-RateLimit 头。
- 审计：AuditMiddleware 对 /api/open/* 全方法记录（open.* 语义动作）。
- 快拉：价格/热点/天气端点走落库缓存，响应带 data_time 与 cache
  汇总；force_refresh=true 绕缓存真请求（受限流约束）。
- OpenAPI：端点带 summary/description/tags；ensure_openapi_summaries
  为全站缺失 summary 的端点以 docstring 首行/函数名补齐，保证
  /docs 与 /openapi.json 完整可读。
"""
import os

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse

from .logging_config import get_logger

logger = get_logger("commercepilot.open_api")

router = APIRouter(prefix="/api/open", tags=["open-api"])

OPEN_PREFIX = "/api/open/"


def _err(code, message, status):
    return JSONResponse(status_code=status,
                        content={"error": {"code": code, "message": message}})


def extract_api_key(request):
    """取 API Key：X-API-Key 优先，其次 Authorization: Bearer cp_...。"""
    key = (request.headers.get("X-API-Key") or "").strip()
    if key:
        return key
    auth = (request.headers.get("Authorization") or "").strip()
    if auth.lower().startswith("bearer "):
        token = auth[7:].strip()
        if token.startswith("cp_"):
            return token
    return ""


def user_from_api_key(request):
    """校验 API Key → 伪用户 {username: api:{name}, role: operator}。

    无效/吊销/过期返回 None。令牌校验复用 gap_settings.verify_token
    （哈希比对 + last_used_at 更新），不新增凭据存储。
    """
    key = extract_api_key(request)
    if not key:
        return None
    try:
        from .services.gap_settings import verify_token
        result = verify_token(key)
    except Exception:
        logger.exception("API Key 校验异常")
        return None
    if not result.get("valid"):
        return None
    return {"id": 0, "username": f"api:{result.get('name') or 'token'}",
            "role": "operator", "api_key": True,
            "scopes": result.get("scopes") or "read"}


def _require_api_user(request):
    """开放端点调用者：API Key 伪用户或已登录会话均可（未登录已被中间件 401）。"""
    user = getattr(request.state, "user", None) or {}
    if not user.get("username"):
        return None
    return user


@router.get("/health", summary="开放 API 健康检查",
            description="校验 API Key 有效性并返回开放 API 版本与可用端点清单。")
def open_health(request: Request):
    user = _require_api_user(request)
    if not user:
        return _err("unauthorized", "API Key 无效或未提供（X-API-Key 头）", 401)
    from .config import VERSION
    return {"status": "ok", "version": VERSION, "actor": user["username"],
            "endpoints": ["/api/open/sources", "/api/open/prices",
                          "/api/open/hotspots", "/api/open/weather"]}


@router.get("/sources", summary="数据源状态清单（真实探活结果）",
            description="全部数据源的真实状态：最近检查时间、最近成功时间（data_time）、最近延迟、最近错误。状态只来自真实探活，不造假 connected。")
def open_sources(request: Request):
    if not _require_api_user(request):
        return _err("unauthorized", "API Key 无效或未提供（X-API-Key 头）", 401)
    from .sources.registry import list_sources
    return list_sources()


@router.get("/prices", summary="商品真实价格快拉（落库缓存优先）",
            description="并行拉取全部真实价格源（官方联盟/苏宁/Open Prices 等）并合并；TTL 内走落库缓存秒回，响应带 data_time 与逐源 latency/cached 状态。force_refresh=true 绕缓存真请求。")
def open_prices(request: Request,
                keyword: str = Query(..., min_length=1, max_length=100,
                                     description="搜索关键词"),
                platform: str = Query("", max_length=32,
                                      description="平台过滤：taobao/tmall/jd/pdd/suning/1688，空=全部"),
                limit: int = Query(20, ge=1, le=50, description="返回条数上限"),
                force_refresh: bool = Query(False, description="绕过缓存强制真请求")):
    if not _require_api_user(request):
        return _err("unauthorized", "API Key 无效或未提供（X-API-Key 头）", 401)
    from .sources.domestic_price import search_with_fallback
    result = search_with_fallback(keyword.strip(), platform=platform or None,
                                  limit=limit, force_refresh=force_refresh)
    return {"keyword": keyword.strip(), "platform": platform or None, **result}


@router.get("/hotspots", summary="热点清单快拉（证据池聚合）",
            description="热点聚合列表（真实证据池），响应带 data_time。")
def open_hotspots(request: Request,
                  market: str = Query("all", max_length=32,
                                      description="市场：all/domestic/cross_border"),
                  page: int = Query(1, ge=1),
                  page_size: int = Query(20, ge=1, le=100)):
    if not _require_api_user(request):
        return _err("unauthorized", "API Key 无效或未提供（X-API-Key 头）", 401)
    from .services.hotspots import list_hotspots
    return list_hotspots(market, page, page_size)


@router.get("/weather", summary="城市天气查询（Open-Meteo 真实数据）",
            description="按城市名查当前天气与 3 日预报；30min 落库缓存，响应带 data_time 与 cached 标记。")
def open_weather(request: Request,
                 city: str = Query("杭州", min_length=1, max_length=32,
                                   description="城市名"),
                 force_refresh: bool = Query(False, description="绕过缓存强制真请求")):
    if not _require_api_user(request):
        return _err("unauthorized", "API Key 无效或未提供（X-API-Key 头）", 401)
    from .connectors.weather import WeatherUpstreamError, query_weather
    try:
        result = query_weather(city.strip(), force_refresh=force_refresh)
    except WeatherUpstreamError as e:
        return _err("upstream_error", str(e), 502)
    if not result.get("ok"):
        return _err("not_found", result.get("detail") or "未找到该城市", 404)
    return result


# ---------------- OpenAPI summary 补齐 ----------------

def _humanize(name):
    return (name or "").replace("_", " ").strip()


def ensure_openapi_summaries(app):
    """为缺失 summary 的端点补齐：docstring 首行优先，其次函数名。

    FastAPI 默认以函数名生成 summary（如 "Sources Refresh"），可读性
    差；本补齐让 /docs 与 /openapi.json 每端点都有中文语义摘要
    （有 docstring 的端点）或可读名称。返回补齐数量。
    """
    filled = 0
    for route in app.routes:
        summary = getattr(route, "summary", None)
        endpoint = getattr(route, "endpoint", None)
        if endpoint is None:
            continue
        doc = (getattr(endpoint, "__doc__", "") or "").strip()
        first_line = doc.splitlines()[0].strip() if doc else ""
        default_summary = _humanize(getattr(endpoint, "__name__", "")).title()
        if first_line and (not summary or summary == default_summary):
            route.summary = first_line[:120]
            filled += 1
        elif not summary:
            route.summary = default_summary or getattr(route, "path", "")
            filled += 1
    # 失效已缓存的 OpenAPI schema，确保补齐生效
    app.openapi_schema = None
    return filled
