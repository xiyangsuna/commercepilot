"""平台底座深化（deep-platform）：用户管理闭环 + 限流/输入约束 + 健康分项。

端点：
- PATCH /api/auth/users/{id}   改角色/停用用户（admin-only，审计 user.update）
- GET   /api/health/detail     健康分项（db/调度/队列/桥接/数据源，需登录）
- GET   /api/platform/limits   限流与字段约束清单（需登录）

中间件（协调者在 main.py 注册，顺序见 register_platform docstring）：
- RateLimitMiddleware：IP+用户维度令牌桶（通用/写操作/登录三档，
  登录更严；429 带 Retry-After 与 X-RateLimit 头；健康检查豁免）
- BodySizeLimitMiddleware：请求体大小上限（413）+ JSON 关键字段
  长度约束全局校验（422）

env：RATE_LIMIT_ENABLED（0 关，仅测试/压测）、RATE_LIMIT_GENERAL_PER_MIN
（默认 300）、RATE_LIMIT_WRITE_PER_MIN（默认 60）、
RATE_LIMIT_LOGIN_PER_MIN（默认 20）、MAX_BODY_BYTES（默认 1048576）。
"""
import json
import os
import threading
import time
from typing import Literal, Optional

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.middleware.base import BaseHTTPMiddleware

from . import audit, db, foundation
from .logging_config import get_logger

logger = get_logger("commercepilot.platform")

router = APIRouter(tags=["platform"])


def _err(code, message, status, **extra):
    body = {"error": {"code": code, "message": message, **extra}}
    return JSONResponse(status_code=status, content=body)


# ================= 输入约束清单 =================
# 关键字符串字段长度上限（字符数）：按现网请求形状留余量，批量导入
# 与知识导入文本经路径覆盖放宽。清单同时供前端做输入校验参考。
FIELD_LIMITS = {
    "username": 64, "password": 128, "old_password": 128,
    "new_password": 128, "role": 16, "email": 254,
    "keyword": 100, "category": 100, "market": 32, "scene": 64,
    "platform": 64, "source_name": 100, "default_platform": 64,
    "default_category": 64,
    "question": 2000, "goal": 2000, "text": 5000, "final_text": 5000,
    "approver": 64, "decision": 32, "gate": 64, "reason": 1000,
    "order_hint": 128, "order_id": 64, "event_id": 128, "event_type": 64,
    "title": 1000, "url": 2048, "filename": 255, "name": 128,
    "note": 1000, "supplier": 128, "product_key": 128,
    "csv_text": 1_000_000,
}
GENERIC_STRING_MAX = 10_000     # 未在清单内的字符串字段通用上限
LIST_MAX_ITEMS = 2000           # 任意 JSON 数组长度上限
PATH_FIELD_OVERRIDES = {
    "/api/knowledge/import": {"text": 500_000},
    "/api/merchant/costs/import": {"csv_text": 5_000_000},
    # 登录保持宽容上限（与 auth.LoginRequest 一致）：建号上限 128，
    # 但 env 引导管理员密码可能更长，登录字段守卫不得把其锁死在 422
    "/api/auth/login": {"username": 256, "password": 256},
}
BODY_LIMIT_OVERRIDES = [
    ("/api/sources/import", 10 * 1024 * 1024),
    ("/api/merchant/costs/import", 10 * 1024 * 1024),
    ("/api/knowledge/import", 10 * 1024 * 1024),
    ("/api/support/import", 10 * 1024 * 1024),
]


def _field_limit(path, field):
    override = PATH_FIELD_OVERRIDES.get(path, {})
    if field in override:
        return override[field]
    return FIELD_LIMITS.get(field, GENERIC_STRING_MAX)


def validate_field_lengths(payload, path=""):
    """校验 JSON 负载（顶层 + 数组内一层字典）的字符串/数组长度。

    返回违规列表 [{"field","limit","actual"}]；空列表表示通过。
    """
    violations = []

    def check_dict(d, prefix=""):
        for key, value in d.items():
            field = f"{prefix}{key}"
            if isinstance(value, str):
                limit = _field_limit(path, key)
                if len(value) > limit:
                    violations.append({"field": field, "limit": limit,
                                       "actual": len(value)})
            elif isinstance(value, list):
                if len(value) > LIST_MAX_ITEMS:
                    violations.append({"field": field, "limit": LIST_MAX_ITEMS,
                                       "actual": len(value)})
                for item in value[:LIST_MAX_ITEMS]:
                    if isinstance(item, dict):
                        check_dict(item, prefix=f"{field}[].")
            elif isinstance(value, dict):
                check_dict(value, prefix=f"{field}.")

    if isinstance(payload, dict):
        check_dict(payload)
    return violations


def max_body_bytes(path):
    for prefix, limit in BODY_LIMIT_OVERRIDES:
        if path.startswith(prefix):
            return limit
    try:
        return max(1024, int(os.environ.get("MAX_BODY_BYTES", "1048576")))
    except ValueError:
        return 1048576


class BodySizeLimitMiddleware(BaseHTTPMiddleware):
    """请求体大小上限 + JSON 字段长度约束（业务处理前拦截）。"""

    async def dispatch(self, request, call_next):
        if request.method in ("GET", "HEAD", "OPTIONS"):
            return await call_next(request)
        # Codex 内核内部通道（Responses/MCP）：协议负载含长 developer
        # 提示与工具结果，不适用业务字段限长；且不得预读 body（SSE
        # 流式接收会被 BaseHTTPMiddleware 回放破坏）。仅保留体积上限。
        if request.url.path.startswith(("/internal/codex/", "/mcp/")):
            declared = request.headers.get("content-length")
            if declared is not None:
                try:
                    if int(declared) > 16 * 1024 * 1024:
                        return _err("payload_too_large",
                                    "请求体超过上限 16777216 字节", 413)
                except ValueError:
                    pass
            return await call_next(request)
        limit = max_body_bytes(request.url.path)
        declared = request.headers.get("content-length")
        if declared is not None:
            try:
                if int(declared) > limit:
                    return _err("payload_too_large",
                                f"请求体超过上限 {limit} 字节", 413)
            except ValueError:
                pass
        body = await request.body()
        if len(body) > limit:
            return _err("payload_too_large",
                        f"请求体超过上限 {limit} 字节", 413)
        if body and "json" in request.headers.get("content-type", ""):
            try:
                payload = json.loads(body)
            except (ValueError, UnicodeDecodeError):
                payload = None    # 非法 JSON 交由框架校验返回 422
            if payload is not None:
                violations = validate_field_lengths(payload, request.url.path)
                if violations:
                    first = violations[0]
                    return _err(
                        "validation_error",
                        f"字段 {first['field']} 超过长度上限 "
                        f"{first['limit']}（实际 {first['actual']}）",
                        422, fields=violations[:5])
        # 回放已读请求体给下游 handler
        async def _replay():
            return {"type": "http.request", "body": body, "more_body": False}
        request._receive = _replay
        return await call_next(request)


# ================= 令牌桶限流 =================
def _rate_config():
    def _int(name, default):
        try:
            return max(1, int(os.environ.get(name, str(default))))
        except ValueError:
            return default
    return {
        "enabled": os.environ.get("RATE_LIMIT_ENABLED", "1") != "0",
        "general_per_min": _int("RATE_LIMIT_GENERAL_PER_MIN", 300),
        "write_per_min": _int("RATE_LIMIT_WRITE_PER_MIN", 180),
        "bulk_write_per_min": _int("RATE_LIMIT_BULK_WRITE_PER_MIN", 600),
        "login_per_min": _int("RATE_LIMIT_LOGIN_PER_MIN", 20),
        "open_per_min": _int("OPEN_API_RATE_PER_MIN", 120),
    }


class _TokenBucket:
    __slots__ = ("tokens", "updated")

    def __init__(self, now):
        self.tokens = None     # 首次访问按满桶初始化
        self.updated = now


class RateLimiter:
    """进程内令牌桶（单商家单进程部署口径；多 worker 时各进程独立计数）。"""

    def __init__(self):
        self._buckets = {}
        self._lock = threading.Lock()

    def reset(self):
        with self._lock:
            self._buckets.clear()

    def acquire(self, key, per_min, now=None):
        """尝试取 1 个令牌。返回 (allowed, retry_after_s, remaining)。"""
        now = time.monotonic() if now is None else now
        capacity = float(per_min)
        refill = per_min / 60.0
        with self._lock:
            bucket = self._buckets.get(key)
            if bucket is None:
                if len(self._buckets) > 10000:
                    self._buckets = {k: v for k, v in self._buckets.items()
                                     if now - v.updated < 600}
                bucket = _TokenBucket(now)
                bucket.tokens = capacity
                self._buckets[key] = bucket
            elapsed = max(0.0, now - bucket.updated)
            bucket.tokens = min(capacity, bucket.tokens + elapsed * refill)
            bucket.updated = now
            if bucket.tokens >= 1.0:
                bucket.tokens -= 1.0
                return True, 0, int(bucket.tokens)
            retry_after = (1.0 - bucket.tokens) / refill if refill > 0 else 60
            return False, max(1, int(retry_after + 0.999)), 0


rate_limiter = RateLimiter()


def reset_rate_limits():
    rate_limiter.reset()


_RATE_EXEMPT = ("/api/health", "/api/health/detail")
_WRITE_METHODS = ("POST", "PUT", "PATCH", "DELETE")


class RateLimitMiddleware(BaseHTTPMiddleware):
    """IP+用户维度限流：登录（IP 维度更严）/写操作/通用三档。"""

    async def dispatch(self, request, call_next):
        cfg = _rate_config()
        path = request.url.path
        if (not cfg["enabled"] or request.method == "OPTIONS"
                or not path.startswith("/api/") or path in _RATE_EXEMPT):
            return await call_next(request)
        ip = request.client.host if request.client else ""
        user = getattr(request.state, "user", None) or {}
        username = user.get("username") or "anon"
        if path == "/api/auth/login" and request.method == "POST":
            tier, per_min, key = "login", cfg["login_per_min"], f"login:{ip}"
        elif path.startswith("/api/open/"):
            # 开放 API 独立档：维度=令牌名+IP（username 为 api:{name}）
            tier, per_min = "open", cfg["open_per_min"]
            key = f"open:{ip}:{username}"
        elif request.method in _WRITE_METHODS:
            if any(marker in path for marker in ("/batch", "/import", "/bulk")):
                tier, per_min = "bulk_write", cfg["bulk_write_per_min"]
            else:
                tier, per_min = "write", cfg["write_per_min"]
            key = f"{tier}:{ip}:{username}"
        else:
            tier, per_min = "general", cfg["general_per_min"]
            key = f"general:{ip}:{username}"
        allowed, retry_after, remaining = rate_limiter.acquire(key, per_min)
        if not allowed:
            logger.warning("rate_limited tier=%s key=%s path=%s",
                           tier, key, path)
            resp = _err("rate_limited", "请求过于频繁，请稍后再试", 429)
            resp.headers["Retry-After"] = str(retry_after)
            resp.headers["X-RateLimit-Limit"] = str(per_min)
            resp.headers["X-RateLimit-Remaining"] = "0"
            resp.headers["X-RateLimit-Tier"] = tier
            return resp
        response = await call_next(request)
        response.headers["X-RateLimit-Limit"] = str(per_min)
        response.headers["X-RateLimit-Remaining"] = str(remaining)
        response.headers["X-RateLimit-Tier"] = tier
        return response


# ================= 用户管理闭环 =================
class PatchUserRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Optional[Literal["admin", "operator"]] = Field(default=None)
    is_active: Optional[bool] = Field(default=None)


def _public_user(row):
    return {"id": row["id"], "username": row["username"],
            "email": row.get("email"), "role": row["role"],
            "is_active": bool(row["is_active"]),
            "is_superuser": bool(row["is_superuser"]),
            "created_at": row.get("created_at")}


def _count_active_admins():
    c = db.conn()
    try:
        return c.execute(
            "SELECT COUNT(*) FROM users WHERE role='admin' AND is_active=1"
        ).fetchone()[0]
    finally:
        c.close()


@router.patch("/api/auth/users/{user_id}")
def patch_user(user_id: int, req: PatchUserRequest, request: Request):
    """改角色/停用用户（admin-only）。

    - 停用或降级最后一个启用中的 admin → 409（管理后台不锁死）
    - 停用即撤销该用户全部会话；角色变更对既有会话即时生效
      （鉴权中间件逐请求回读用户角色）
    - 成功变更写审计 user.update（before/after/changed_fields）
    """
    actor = getattr(request.state, "user", None) or {}
    if actor.get("role") != "admin":
        return _err("forbidden", "用户管理限 admin", 403)
    if req.role is None and req.is_active is None:
        return _err("validation_error", "至少提供 role 或 is_active 之一", 422)
    target = db.get_user_by_id(user_id)
    if not target:
        return _err("not_found", "用户不存在", 404)
    before = {"role": target["role"], "is_active": bool(target["is_active"])}
    new_role = req.role if req.role is not None else before["role"]
    new_active = req.is_active if req.is_active is not None else before["is_active"]
    changed = [f for f, new in (("role", new_role), ("is_active", new_active))
               if new != before[f]]
    if not changed:
        return {**_public_user(target), "changed_fields": []}
    losing_admin = (before["role"] == "admin" and before["is_active"]
                    and (not new_active or new_role != "admin"))
    if losing_admin and _count_active_admins() <= 1:
        return _err("conflict", "不能停用或降级最后一个启用中的 admin", 409)
    c = db.conn()
    try:
        c.execute("UPDATE users SET role=?, is_superuser=?, is_active=? "
                  "WHERE id=?",
                  (new_role, 1 if new_role == "admin" else 0,
                   1 if new_active else 0, user_id))
        if not new_active:
            c.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
        c.commit()
    finally:
        c.close()
    after = {"role": new_role, "is_active": new_active}
    audit.record(actor["username"], actor["role"], "user.update", "user",
                 target["username"],
                 {"user_id": user_id, "before": before, "after": after,
                  "changed_fields": changed},
                 ip=request.client.host if request.client else "")
    updated = db.get_user_by_id(user_id)
    return {**_public_user(updated), "changed_fields": changed}


# ================= 健康分项与约束清单 =================
@router.get("/api/health/detail")
def health_detail(request: Request):
    if not getattr(request.state, "user", None):
        return _err("unauthorized", "未登录，请先登录", 401)
    return foundation.health_detail()


@router.get("/api/platform/limits")
def platform_limits(request: Request):
    if not getattr(request.state, "user", None):
        return _err("unauthorized", "未登录，请先登录", 401)
    cfg = _rate_config()
    return {
        "rate_limit": {
            "enabled": cfg["enabled"],
            "tiers_per_min": {"general": cfg["general_per_min"],
                              "write": cfg["write_per_min"],
                              "bulk_write": cfg["bulk_write_per_min"],
                              "login": cfg["login_per_min"],
                              "open": cfg["open_per_min"]},
            "dimension": "IP+用户（登录为 IP）",
            "exempt_paths": list(_RATE_EXEMPT),
            "login_failure_lockout": "同 IP+用户名连续失败达阈值后错误密码指数退避（封顶 15 分钟）；正确密码可立即解锁",
        },
        "body_limits": {
            "default_bytes": max_body_bytes("/api/"),
            "path_overrides": [{"prefix": p, "bytes": n}
                               for p, n in BODY_LIMIT_OVERRIDES],
        },
        "field_limits": FIELD_LIMITS,
        "path_field_overrides": PATH_FIELD_OVERRIDES,
        "generic_string_max": GENERIC_STRING_MAX,
        "list_max_items": LIST_MAX_ITEMS,
    }


def register_platform(app):
    """协调者注册入口（main.py 合并时调用）。

    中间件执行序须为 RequestId → Auth → RateLimit → BodySize →
    Audit → handler（限流要读到 Auth 解析出的用户维度），故本
    函数须在 main.py 中 `app.add_middleware(AuthMiddleware)` 一行
    之前调用（Starlette 中后 add 的中间件先执行）。路由挂载
    位置不限。
    """
    app.add_middleware(BodySizeLimitMiddleware)
    app.add_middleware(RateLimitMiddleware)
    app.include_router(router)
    return app
