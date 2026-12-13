"""登录与权限（企业级底座 P1-1）：借 fastapi-users 做登录/JWT，不自研密码细节。

- 密码哈希：fastapi-users PasswordHelper（argon2id）
- 登录令牌：JWTStrategy 签发，CookieTransport 下发（httponly cookie）
- 登出失效：服务端 sessions 表存 token 哈希，登出删记录后 JWT 即使未过期也拒绝
- 登录限流：同 IP+用户名连续失败 5 次锁定 5 分钟（Redis 计数，内存兜底）
- 角色：admin/operator（role 列，admin 同步 is_superuser）
- 用户表由 SQLAlchemy 模型映射（fastapi-users SQLAlchemy 适配器），
  DDL 在 db.py 统一建表（本期 SQLite，终态 Postgres 见部署文档）

env：ADMIN_USERNAME/ADMIN_PASSWORD（初始管理员引导）、JWT_SECRET
（缺省生成并持久化到 data/.jwt_secret）、SESSION_TTL_HOURS、
SESSION_COOKIE_SECURE、AUTH_ENABLED=0（仅本地开发关闭鉴权）。
"""
import hashlib
import os
import re
import secrets
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse
from fastapi_users import BaseUserManager
from fastapi_users.authentication import AuthenticationBackend, CookieTransport, JWTStrategy
from fastapi_users.db import SQLAlchemyBaseUserTable, SQLAlchemyUserDatabase
from fastapi_users.password import PasswordHelper
from pydantic import BaseModel
from sqlalchemy import String
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from starlette.middleware.base import BaseHTTPMiddleware

from . import audit, db, redis_util
from .config import DATA_DIR, db_path
from .logging_config import get_logger

logger = get_logger("commercepilot.auth")

COOKIE_NAME = "cp_session"
ROLES = ("admin", "operator")
LOGIN_FAIL_LIMIT = 5
LOGIN_FAIL_WINDOW_S = 300
password_helper = PasswordHelper()


def _now_dt():
    return datetime.now(timezone.utc)


def auth_enabled() -> bool:
    return os.environ.get("AUTH_ENABLED", "1") != "0"


def _jwt_secret() -> str:
    env = os.environ.get("JWT_SECRET", "")
    if env:
        return env
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    f = DATA_DIR / ".jwt_secret"
    if f.exists():
        return f.read_text(encoding="utf-8").strip()
    secret = secrets.token_hex(32)
    f.write_text(secret, encoding="utf-8")
    try:
        os.chmod(f, 0o600)
    except Exception:
        pass
    logger.warning("JWT_SECRET 未设置，已生成并持久化到 %s（生产建议 env 注入）", f)
    return secret


# ---- SQLAlchemy 模型（fastapi-users） ----
class Base(DeclarativeBase):
    pass


class User(SQLAlchemyBaseUserTable[int], Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String, unique=True, index=True)
    role: Mapped[str] = mapped_column(String, default="operator")
    created_at: Mapped[str] = mapped_column(String, default="")


class UsernameUserDatabase(SQLAlchemyUserDatabase):
    """登录按 username 查（fastapi-users 默认按 email）。"""

    async def get_by_email(self, email: str):
        from sqlalchemy import select
        statement = select(self.user_table).where(self.user_table.username == email)
        return await self._get_user(statement)


_engines = {}


def _session_maker():
    path = str(db_path())
    if path not in _engines:
        engine = create_async_engine(f"sqlite+aiosqlite:///{path}")
        _engines[path] = async_sessionmaker(engine, expire_on_commit=False)
    return _engines[path]


async def get_user_db():
    async with _session_maker()() as session:
        yield UsernameUserDatabase(session, User)


class UserManager(BaseUserManager[User, int]):
    reset_password_token_secret = "unused"
    verification_token_secret = "unused"

    def parse_id(self, value) -> int:
        return int(value)

    async def on_after_register(self, user, request=None):
        logger.info("用户已注册 username=%s", user.username)


async def get_user_manager(user_db=Depends(get_user_db)):
    yield UserManager(user_db, password_helper)


def get_jwt_strategy() -> JWTStrategy:
    ttl = int(os.environ.get("SESSION_TTL_HOURS", "168")) * 3600
    return JWTStrategy(secret=_jwt_secret(), lifetime_seconds=ttl)


def get_cookie_transport() -> CookieTransport:
    ttl = int(os.environ.get("SESSION_TTL_HOURS", "168")) * 3600
    return CookieTransport(
        cookie_name=COOKIE_NAME, cookie_max_age=ttl, cookie_path="/",
        cookie_secure=os.environ.get("SESSION_COOKIE_SECURE", "0") == "1",
        cookie_httponly=True, cookie_samesite="lax")


def get_auth_backend() -> AuthenticationBackend:
    return AuthenticationBackend(name="jwt-cookie",
                                 transport=get_cookie_transport(),
                                 get_strategy=get_jwt_strategy)


# ---- 引导管理员（同步路径，供 startup 调用） ----
def bootstrap_admin():
    if db.count_users() > 0:
        return {"created": False, "reason": "已有用户"}
    pw = os.environ.get("ADMIN_PASSWORD", "")
    if not pw:
        logger.warning("未设置 ADMIN_PASSWORD 且无用户：请设置 env 后重启以创建初始管理员")
        return {"created": False, "reason": "ADMIN_PASSWORD 未设置"}
    username = os.environ.get("ADMIN_USERNAME", "admin")
    db.create_user(username, password_helper.hash(pw), "admin", _now_dt().isoformat())
    logger.info("初始管理员已创建 username=%s", username)
    return {"created": True, "username": username}


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _err(code, message, status):
    return JSONResponse(status_code=status,
                        content={"error": {"code": code, "message": message}})


# ---- 路由 ----
router = APIRouter(tags=["auth"])


class LoginRequest(BaseModel):
    username: str
    password: str


class CreateUserRequest(BaseModel):
    username: str
    password: str
    role: str = "operator"


class ChangePasswordRequest(BaseModel):
    old_password: str
    new_password: str


@router.post("/api/auth/login")
async def login(req: LoginRequest, request: Request,
                user_manager: UserManager = Depends(get_user_manager)):
    ip = request.client.host if request.client else ""
    rl_key = f"login:{ip}:{req.username}"
    if redis_util.failure_count(rl_key) >= LOGIN_FAIL_LIMIT:
        audit.record(req.username, "", "login_rate_limited", "user",
                     req.username, {}, ip=ip)
        return _err("rate_limited", "登录失败次数过多，请稍后再试", 429)
    user = await user_manager.authenticate(
        SimpleNamespace(username=req.username, password=req.password))
    if not user or not user.is_active:
        redis_util.record_failure(rl_key, LOGIN_FAIL_WINDOW_S)
        audit.record(req.username, "", "login_failed", "user", req.username,
                     {"reason": "invalid_credentials"}, ip=ip)
        return _err("unauthorized", "用户名或密码错误", 401)
    redis_util.reset_failures(rl_key)
    strategy = get_jwt_strategy()
    token = await strategy.write_token(user)
    ttl = int(os.environ.get("SESSION_TTL_HOURS", "168"))
    now = _now_dt()
    db.create_session(_token_hash(token), user.id, now.isoformat(),
                      (now + timedelta(hours=ttl)).isoformat())
    audit.record(user.username, user.role, "login_success", "user",
                 user.username, {}, ip=ip)
    backend = get_auth_backend()
    login_resp = await backend.login(strategy, user)
    resp = JSONResponse(content={"username": user.username, "role": user.role,
                                 "frontends": frontends_for(user.role)})
    cookie = login_resp.headers.get("set-cookie")
    if cookie:
        resp.headers["set-cookie"] = cookie
    return resp


@router.post("/api/auth/logout")
async def logout(request: Request):
    user = getattr(request.state, "user", None)
    token = request.cookies.get(COOKIE_NAME, "")
    if token:
        db.delete_session(_token_hash(token))
    if user:
        audit.record(user["username"], user["role"], "logout", "user",
                     user["username"], {},
                     ip=request.client.host if request.client else "")
    resp = JSONResponse(content={"logged_out": True})
    resp.delete_cookie(COOKIE_NAME, path="/")
    return resp


@router.get("/api/auth/me")
async def me(request: Request):
    user = getattr(request.state, "user", None)
    if not user:
        return _err("unauthorized", "未登录", 401)
    return {"username": user["username"], "role": user["role"],
            "frontends": frontends_for(user["role"])}


@router.get("/api/auth/users")
async def list_users(request: Request):
    user = getattr(request.state, "user", None) or {}
    if user.get("role") != "admin":
        return _err("forbidden", "用户管理限 admin", 403)
    return {"items": db.list_users()}


@router.post("/api/auth/users")
async def create_user(req: CreateUserRequest, request: Request,
                      user_db=Depends(get_user_db)):
    user = getattr(request.state, "user", None) or {}
    if user.get("role") != "admin":
        return _err("forbidden", "用户管理限 admin", 403)
    if req.role not in ROLES:
        return _err("validation_error", "role 必须是 admin/operator", 422)
    if len(req.password) < 8:
        return _err("validation_error", "密码至少 8 位", 422)
    if await user_db.get_by_email(req.username):
        return _err("conflict", "用户名已存在", 409)
    created = await user_db.create({
        "email": f"{req.username}@commercepilot.local",
        "username": req.username,
        "hashed_password": password_helper.hash(req.password),
        "is_active": True, "is_superuser": req.role == "admin",
        "is_verified": True, "role": req.role,
        "created_at": _now_dt().isoformat()})
    audit.record(user["username"], user["role"], "user.create", "user",
                 req.username, {"role": req.role},
                 ip=request.client.host if request.client else "")
    return {"id": created.id, "username": req.username, "role": req.role}


@router.post("/api/auth/change-password")
async def change_password(req: ChangePasswordRequest, request: Request,
                          user_manager: UserManager = Depends(get_user_manager)):
    user = getattr(request.state, "user", None)
    if not user:
        return _err("unauthorized", "未登录", 401)
    full = await user_manager.get(user["id"])
    verified, _ = password_helper.verify_and_update(
        req.old_password, full.hashed_password)
    if not verified:
        return _err("unauthorized", "原密码错误", 401)
    if len(req.new_password) < 8:
        return _err("validation_error", "密码至少 8 位", 422)
    await user_manager.user_db.update(
        full, {"hashed_password": password_helper.hash(req.new_password)})
    return {"changed": True}


# ---- 鉴权中间件 ----
PUBLIC_EXACT = {
    "/api/health",
    "/api/auth/login",
    "/api/auth/logout",
    "/api/integrations/erp/health",
    "/api/integrations/erp/order-event",   # ERP webhook：自带 secret 校验
}
PUBLIC_PREFIXES = (
    "/api/connectors/callback/",           # 平台回调：自带验签
    "/api/connectors/approve/",            # 签名 URL 审批：HMAC token
)

# 两端权限矩阵（前端分运营端+管理后台）：
# 运营端接口（选品/物料/客服/热点/复盘/分析）operator+admin 可用——不在下表即运营端；
# 管理端接口（数据源与连接器配置、商家成本配置、用户管理、审计查询、
# 自动化开关、评估门禁、备份、LLM 配置）仅 admin，operator 调用返回 403。
ADMIN_ONLY = [
    # 数据源与连接器配置
    ("GET", re.compile(r"^/api/sources$")),
    ("POST", re.compile(r"^/api/sources/(import|refresh)$")),
    ("GET", re.compile(r"^/api/connectors/")),
    ("POST", re.compile(r"^/api/connectors/")),
    # 商家成本配置（端点预留）与 LLM 配置
    ("GET", re.compile(r"^/api/merchant")),
    ("POST", re.compile(r"^/api/merchant")),
    ("PUT", re.compile(r"^/api/merchant")),
    ("DELETE", re.compile(r"^/api/merchant")),
    ("GET", re.compile(r"^/api/llm/")),
    ("POST", re.compile(r"^/api/llm/")),
    # 知识库配置导入
    ("POST", re.compile(r"^/api/knowledge/import$")),
    # 自动化开关/手动触发与提案决策
    ("POST", re.compile(r"^/api/automation/proposals/[^/]+/decide$")),
    ("POST", re.compile(r"^/api/automation/run/[^/]+$")),
    # 评估门禁
    ("POST", re.compile(r"^/api/eval/(run|release-check)$")),
    ("POST", re.compile(r"^/api/eval/candidates/[^/]+/review$")),
    ("POST", re.compile(r"^/api/skills/[^/]+/eval$")),
    # 用户管理 / 审计 / 备份与管理接口
    ("GET", re.compile(r"^/api/auth/users$")),
    ("POST", re.compile(r"^/api/auth/users$")),
    ("GET", re.compile(r"^/api/audit/")),
    ("GET", re.compile(r"^/api/admin/")),
    ("POST", re.compile(r"^/api/admin/")),
]


def frontends_for(role: str):
    """角色可进入的前端：admin 双端，operator 仅运营端（供前端路由守卫）。"""
    return ["ops", "admin"] if role == "admin" else ["ops"]


def _is_public(path):
    return path in PUBLIC_EXACT or any(path.startswith(p) for p in PUBLIC_PREFIXES)


def _admin_only(method, path):
    return any(m == method and rx.match(path) for m, rx in ADMIN_ONLY)


async def _user_from_cookie(request):
    token = request.cookies.get(COOKIE_NAME, "")
    if not token:
        return None
    if not db.session_exists(_token_hash(token)):
        return None  # 已登出/已撤销
    async with _session_maker()() as session:
        manager = UserManager(UsernameUserDatabase(session, User), password_helper)
        user = await get_jwt_strategy().read_token(token, manager)
    if not user or not user.is_active:
        return None
    return {"id": user.id, "username": user.username, "role": user.role}


def _set_actor(user) -> None:
    """把当前操作者写入 contextvar（Muse 桥接所有者守卫用）。"""
    try:
        from .config import set_current_actor
        set_current_actor(user)
    except Exception:
        pass


class AuthMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        path = request.url.path
        if not auth_enabled():
            request.state.user = {"id": 0, "username": "local-dev", "role": "admin"}
            _set_actor(request.state.user)
            return await call_next(request)
        if request.method == "OPTIONS" or not path.startswith("/api/") or _is_public(path):
            request.state.user = await _user_from_cookie(request)
            _set_actor(request.state.user)
            return await call_next(request)
        user = await _user_from_cookie(request)
        if not user:
            return _err("unauthorized", "未登录，请先登录", 401)
        request.state.user = user
        _set_actor(user)
        if _admin_only(request.method, path) and user["role"] != "admin":
            audit.record(user["username"], user["role"], "access.denied",
                         "api", path, {"method": request.method},
                         ip=request.client.host if request.client else "")
            return _err("forbidden", "该操作需要 admin 角色", 403)
        return await call_next(request)


class RequestIdMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        import time
        import uuid
        from .logging_config import request_id_var
        rid = request.headers.get("X-Request-ID") or f"req-{uuid.uuid4().hex[:12]}"
        token = request_id_var.set(rid)
        t0 = time.time()
        try:
            response = await call_next(request)
        finally:
            duration_ms = round((time.time() - t0) * 1000, 1)
        response.headers["X-Request-ID"] = rid
        logger.info("request", extra={
            "event": "http_request", "method": request.method,
            "path": request.url.path, "status_code": response.status_code,
            "duration_ms": duration_ms})
        request_id_var.reset(token)
        return response
