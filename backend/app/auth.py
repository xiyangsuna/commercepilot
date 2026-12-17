"""登录与权限（企业级底座 P1-1）：借 fastapi-users 做登录/JWT，不自研密码细节。

- 密码哈希：fastapi-users PasswordHelper（argon2id）
- 登录令牌：JWTStrategy 签发，CookieTransport 下发（httponly cookie）
- 登出失效：服务端 sessions 表存 token 哈希，登出删记录后 JWT 即使未过期也拒绝
- 登录锁定：同 IP+用户名连续失败达阈值（默认 5 次）锁定（默认 300 秒，
  login_lockouts 表持久化，错误密码触发指数退避 429，正确密码可解锁；env LOGIN_FAIL_LIMIT /
  LOGIN_LOCK_SECONDS 可调）
- 角色：owner/admin/operator（role 列，owner/admin 同步 is_superuser；
  owner 为 env 引导的所有者特殊账号，不可停用/降权，见 bootstrap_owner）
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
from pydantic import BaseModel, Field
from sqlalchemy import String
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from starlette.middleware.base import BaseHTTPMiddleware

from . import audit, db
from .config import DATA_DIR, db_path
from .logging_config import get_logger

logger = get_logger("commercepilot.auth")

COOKIE_NAME = "cp_session"
ROLES = ("owner", "admin", "operator")
ROLE_RANK = {"operator": 1, "admin": 2, "owner": 3}
LOGIN_FAIL_LIMIT = 5
LOGIN_FAIL_WINDOW_S = 300
LOGIN_LOCK_SECONDS = 300
def _make_password_helper():
    """测试 profile 用低成本 Argon2 参数（哈希串自带参数，校验兼容）：
    默认参数单次哈希 ~300ms，全量测试每测多次登录/注册成为 setup/call
    主成本；生产/开发保持 fastapi-users 默认强度不变。"""
    from .config import profile as _profile
    if _profile() == "test":
        from pwdlib import PasswordHash
        from pwdlib.hashers.argon2 import Argon2Hasher
        from pwdlib.hashers.bcrypt import BcryptHasher
        return PasswordHelper(PasswordHash((
            Argon2Hasher(time_cost=1, memory_cost=8192, parallelism=1),
            BcryptHasher(),
        )))
    return PasswordHelper()


password_helper = _make_password_helper()


def is_admin_like(role: str) -> bool:
    """admin 全部权限的角色集合：admin 与 owner。"""
    return role in ("admin", "owner")


def _env_int(name: str, default: int) -> int:
    try:
        return max(1, int(os.environ.get(name, "") or default))
    except ValueError:
        return default


def _gov_policy_value(key: str, default: int) -> int:
    """治理安全策略回读（deep2-governance 对齐）：env 显式设置优先，
    否则读管理后台安全策略（gov_kv security_policy），再退回代码默认。"""
    try:
        from .services.governance_store import kv_get
        stored = kv_get("security_policy") or {}
        value = stored.get(key)
        if isinstance(value, int) and value >= 1:
            return value
    except Exception:
        pass
    return default


def login_fail_limit() -> int:
    if os.environ.get("LOGIN_FAIL_LIMIT"):
        return _env_int("LOGIN_FAIL_LIMIT", LOGIN_FAIL_LIMIT)
    return _gov_policy_value("login_fail_limit", LOGIN_FAIL_LIMIT)


def login_lock_seconds() -> int:
    if os.environ.get("LOGIN_LOCK_SECONDS"):
        return _env_int("LOGIN_LOCK_SECONDS", LOGIN_LOCK_SECONDS)
    return _gov_policy_value("login_lock_seconds", LOGIN_LOCK_SECONDS)


def login_lock_max_seconds() -> int:
    if os.environ.get("LOGIN_LOCK_MAX_SECONDS"):
        return max(login_lock_seconds(), _env_int("LOGIN_LOCK_MAX_SECONDS", 900))
    return max(login_lock_seconds(), _gov_policy_value("login_lock_max_seconds", 900))


def session_ttl_hours() -> int:
    if os.environ.get("SESSION_TTL_HOURS"):
        return _env_int("SESSION_TTL_HOURS", 168)
    return _gov_policy_value("session_ttl_hours", 168)


# ---- 密码强度（注册/改密/重置共用；管理员建号保留 ≥8 兼容口径） ----
_WEAK_PASSWORDS = {
    "password", "password123", "12345678", "123456789", "qwerty123",
    "abc123456", "admin123", "letmein123", "11111111", "00000000",
}


def validate_password_strength(password: str, username: str = ""):
    """返回中文错误文案；通过返回 None。"""
    if len(password) < 8 or len(password) > 128:
        return "密码需为 8–128 位"
    if not any(ch.isalpha() for ch in password):
        return "密码需同时包含字母和数字"
    if not any(ch.isdigit() for ch in password):
        return "密码需同时包含字母和数字"
    if username and password.lower() == username.lower():
        return "密码不能与用户名相同"
    if password.lower() in _WEAK_PASSWORDS:
        return "该密码过于常见，请换一个更复杂的密码"
    return None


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
    from .config import database_url, db_identity, is_postgres
    key = db_identity()
    if key not in _engines:
        if is_postgres():
            url = database_url()
            if url.startswith("postgresql://"):
                url = "postgresql+psycopg://" + url[len("postgresql://"):]
            elif url.startswith("postgres://"):
                url = "postgresql+psycopg://" + url[len("postgres://"):]
            # 显式小池：默认 5+10 在多 worker 测试/多实例下会打爆 PG
            # max_connections；认证查询短小，5+5 足够（生产同口径）
            engine = create_async_engine(url, pool_pre_ping=True,
                                         pool_size=5, max_overflow=5)
        else:
            engine = create_async_engine(f"sqlite+aiosqlite:///{db_path()}", connect_args={"timeout": 30})
        _engines[key] = async_sessionmaker(engine, expire_on_commit=False)
    return _engines[key]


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


class _SessionJWTStrategy(JWTStrategy):
    """每会话唯一 jti：fastapi-users 默认 payload 仅 sub/aud/exp，
    同一秒内多次登录会生成完全相同的 token 并共用一条会话记录，
    导致会话列表无法区分、逐个撤销失效（扫荡终验 L4-09 暴露）。
    加入 jti 后每次登录 token 必不同，会话可逐个定位与撤销。"""

    async def write_token(self, user) -> str:
        import uuid

        from fastapi_users.jwt import generate_jwt

        data = {"sub": str(user.id), "aud": self.token_audience,
                "jti": uuid.uuid4().hex}
        return generate_jwt(data, self.encode_key, self.lifetime_seconds,
                            algorithm=self.algorithm)


def get_jwt_strategy() -> JWTStrategy:
    ttl = session_ttl_hours() * 3600
    return _SessionJWTStrategy(secret=_jwt_secret(), lifetime_seconds=ttl)


def get_cookie_transport() -> CookieTransport:
    ttl = session_ttl_hours() * 3600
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


# ---- 所有者特殊账号（env 引导，幂等） ----
def bootstrap_owner():
    """按 env OWNER_USERNAME/OWNER_PASSWORD 幂等创建所有者账号。

    - 未设置 env → 跳过（不创建）；
    - 已有同名账号 → 提升为 owner 并确保启用，保留原密码
      （env 密码仅首次创建时写入哈希，绝不覆盖/落盘明文）；
    - 已有其他用户名的 owner → 跳过（单所有者，不重复创建）；
    - 已有 admin 账号保留兼容，不受影响。
    """
    from .config import owner_password, owner_username
    username = owner_username()
    pw = owner_password()
    if not username or not pw:
        if username or pw:
            logger.warning("OWNER_USERNAME/OWNER_PASSWORD 需同时设置，所有者账号未创建")
        return {"created": False, "reason": "OWNER env 未完整设置"}
    c = db.conn()
    try:
        existing_owner = c.execute(
            "SELECT username FROM users WHERE role='owner'").fetchone()
        if existing_owner and existing_owner[0] != username:
            logger.warning("已有所有者账号 %s，跳过创建 %s",
                           existing_owner[0], username)
            return {"created": False, "reason": "已有 owner 账号",
                    "username": existing_owner[0]}
        row = c.execute("SELECT id, role, is_active, is_superuser FROM users "
                        "WHERE username=?", (username,)).fetchone()
        if row:
            if row[1] != "owner" or not row[2] or not row[3]:
                c.execute("UPDATE users SET role='owner', is_superuser=1, "
                          "is_active=1 WHERE id=?", (row[0],))
                c.commit()
                audit.record("system", "owner", "user.owner_promote", "user",
                             username, {"from_role": row[1]})
                logger.info("既有账号已提升为所有者 username=%s", username)
                return {"created": False, "promoted": True, "username": username}
            return {"created": False, "reason": "owner 已存在",
                    "username": username}
        c.execute(
            "INSERT INTO users(email,username,hashed_password,is_active,"
            "is_superuser,is_verified,role,created_at) "
            "VALUES(?,?,?,1,1,1,'owner',?)",
            (f"{username}@commercepilot.local", username,
             password_helper.hash(pw), _now_dt().isoformat()))
        c.commit()
    finally:
        c.close()
    audit.record("system", "owner", "user.owner_bootstrap", "user",
                 username, {})
    logger.info("所有者账号已创建 username=%s", username)
    return {"created": True, "username": username}


# ---- 登录失败锁定（login_lockouts 懒建表，不改 db.py schema） ----
def _ensure_lockout_table(c):
    c.execute(
        "CREATE TABLE IF NOT EXISTS login_lockouts("
        "ip TEXT, username TEXT, failures INTEGER DEFAULT 0, "
        "locked_until TEXT, updated_at TEXT, PRIMARY KEY(ip, username))")


def _lockout_remaining(ip: str, username: str) -> int:
    """剩余锁定秒数（未锁定返回 0）；锁定到期自动清零计数。"""
    now = _now_dt()
    c = db.conn()
    try:
        _ensure_lockout_table(c)
        row = c.execute(
            "SELECT failures, locked_until FROM login_lockouts "
            "WHERE ip=? AND username=?", (ip, username)).fetchone()
        if not row or not row[1]:
            return 0
        locked_until = datetime.fromisoformat(row[1])
        import math
        remaining = math.ceil((locked_until - now).total_seconds())
        if remaining > 0:
            return remaining
        c.execute("UPDATE login_lockouts SET failures=0, locked_until=NULL, "
                  "updated_at=? WHERE ip=? AND username=?",
                  (now.isoformat(), ip, username))
        c.commit()
        return 0
    finally:
        c.close()


def _record_login_failure(ip: str, username: str) -> int:
    """记一次登录失败；达阈值则锁定。返回当前连续失败次数。"""
    now = _now_dt()
    c = db.conn()
    try:
        _ensure_lockout_table(c)
        row = c.execute(
            "SELECT failures, locked_until, updated_at FROM login_lockouts "
            "WHERE ip=? AND username=?", (ip, username)).fetchone()
        failures = 0
        if row:
            failures = row[0] or 0
            # 超出计数窗口且未锁定时，旧失败不再累计
            if not row[1] and row[2]:
                try:
                    age = (now - datetime.fromisoformat(row[2])).total_seconds()
                    if age > LOGIN_FAIL_WINDOW_S:
                        failures = 0
                except ValueError:
                    failures = 0
        failures += 1
        locked_until = None
        if failures >= login_fail_limit():
            # 指数退避并封顶：持续猜测越久等待越久，但合法用户凭正确密码可立即解锁。
            exponent = min(10, failures - login_fail_limit())
            lock_seconds = min(login_lock_max_seconds(),
                               login_lock_seconds() * (2 ** exponent))
            locked_until = (now + timedelta(seconds=lock_seconds)).isoformat()
        c.execute(
            "INSERT INTO login_lockouts(ip,username,failures,locked_until,"
            "updated_at) VALUES(?,?,?,?,?) ON CONFLICT(ip,username) DO "
            "UPDATE SET failures=excluded.failures, "
            "locked_until=excluded.locked_until, "
            "updated_at=excluded.updated_at",
            (ip, username, failures, locked_until, now.isoformat()))
        c.commit()
        return failures
    finally:
        c.close()


def _clear_login_failures(ip: str, username: str):
    c = db.conn()
    try:
        _ensure_lockout_table(c)
        c.execute("DELETE FROM login_lockouts WHERE ip=? AND username=?",
                  (ip, username))
        c.commit()
    finally:
        c.close()


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _err(code, message, status, **extra):
    body = {"error": {"code": code, "message": message, **extra}}
    return JSONResponse(status_code=status, content=body)


# ---- 路由 ----
router = APIRouter(tags=["auth"])


class LoginRequest(BaseModel):
    # 登录保持宽容上限（异常超长输入 422，正常错误凭据仍走通用 401 不泄露）
    username: str = Field(max_length=256)
    password: str = Field(max_length=256)


class CreateUserRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64,
                          pattern=r"^[A-Za-z0-9_.\-]+$")
    password: str = Field(max_length=128)
    role: str = Field(default="operator", max_length=16)


class ChangePasswordRequest(BaseModel):
    old_password: str = Field(max_length=256)
    new_password: str = Field(max_length=128)


@router.post("/api/auth/login")
async def login(req: LoginRequest, request: Request,
                user_manager: UserManager = Depends(get_user_manager)):
    ip = request.client.host if request.client else ""
    remaining = _lockout_remaining(ip, req.username)
    user = await user_manager.authenticate(
        SimpleNamespace(username=req.username, password=req.password))
    if user and not user.is_active:
        # 密码正确但账号被停用：明示停用（不计入失败锁定）
        audit.record(req.username, "", "login_failed", "user", req.username,
                     {"reason": "account_disabled"}, ip=ip)
        return _err("unauthorized", "该账号已被停用，请联系管理员启用", 401)
    if not user:
        was_locked = remaining > 0
        _record_login_failure(ip, req.username)
        audit.record(req.username, "", "login_failed", "user", req.username,
                     {"reason": "invalid_credentials", "was_locked": was_locked}, ip=ip)
        remaining = _lockout_remaining(ip, req.username)
        # 达到失败上限的本次尝试仍按 401 返回，锁定对后续尝试生效（429）。
        if was_locked and remaining > 0:
            audit.record(req.username, "", "login_rate_limited", "user",
                         req.username, {"retry_after_seconds": remaining}, ip=ip)
            minutes = max(1, -(-remaining // 60))
            resp = _err("rate_limited",
                        f"登录失败次数过多，账号已临时锁定，请约 {minutes} 分钟后再试；使用正确密码可立即解锁",
                        429, retry_after_seconds=remaining)
            resp.headers["Retry-After"] = str(remaining)
            return resp
        return _err("unauthorized", "用户名或密码错误", 401)
    # 正确密码即解锁：共享出口 IP 下攻击者不能把合法管理员锁在门外。
    _clear_login_failures(ip, req.username)
    if remaining > 0:
        audit.record(req.username, user.role, "login_lockout_cleared", "user",
                     req.username, {"retry_after_seconds": remaining}, ip=ip)
    strategy = get_jwt_strategy()
    backend = get_auth_backend()
    # 先让 backend 生成登录响应（其内部 write_token 决定 Cookie 中的 token），
    # 再以 Cookie 实际 token 落会话记录。两次 write_token 跨秒时 exp 不同会
    # 产生不同 token，曾导致会话哈希与 Cookie 不一致的间歇 401。
    login_resp = await backend.login(strategy, user)
    cookie = login_resp.headers.get("set-cookie", "")
    token = ""
    for part in cookie.split(";"):
        part = part.strip()
        if part.startswith(f"{COOKIE_NAME}="):
            token = part[len(COOKIE_NAME) + 1:]
            break
    if not token:
        token = await strategy.write_token(user)
    ttl = session_ttl_hours()
    now = _now_dt()
    db.create_session(_token_hash(token), user.id, now.isoformat(),
                      (now + timedelta(hours=ttl)).isoformat())
    audit.record(user.username, user.role, "login_success", "user",
                 user.username, {}, ip=ip)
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
    if not is_admin_like(user.get("role", "")):
        return _err("forbidden", "用户管理限管理员（admin/owner）", 403)
    return {"items": db.list_users()}


@router.post("/api/auth/users")
async def create_user(req: CreateUserRequest, request: Request,
                      user_db=Depends(get_user_db)):
    user = getattr(request.state, "user", None) or {}
    if not is_admin_like(user.get("role", "")):
        return _err("forbidden", "用户管理限管理员（admin/owner）", 403)
    if req.role == "owner":
        return _err("validation_error",
                    "owner 账号仅可由环境变量引导创建，不能经接口创建", 422)
    if req.role not in ("admin", "operator"):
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
    if req.new_password == req.old_password:
        return _err("validation_error", "新密码不能与原密码相同", 422)
    strength_err = validate_password_strength(req.new_password, user["username"])
    if strength_err:
        return _err("validation_error", strength_err, 422)
    await user_manager.user_db.update(
        full, {"hashed_password": password_helper.hash(req.new_password)})
    # 改密后撤销其他会话（保留当前会话），防旧会话被他人继续使用
    current_hash = _token_hash(request.cookies.get(COOKIE_NAME, ""))
    c = db.conn()
    try:
        cur = c.execute(
            "DELETE FROM sessions WHERE user_id=? AND token_hash<>?",
            (user["id"], current_hash))
        revoked = cur.rowcount
        c.commit()
    finally:
        c.close()
    audit.record(user["username"], user["role"], "user.password_change",
                 "user", user["username"],
                 {"revoked_other_sessions": revoked},
                 ip=request.client.host if request.client else "")
    return {"changed": True, "revoked_other_sessions": revoked}


# ---- 鉴权中间件 ----
PUBLIC_EXACT = {
    "/api/health",
    "/api/health/ready",   # 就绪探针：供 Caddy/探活守护未登录轮询（响应不含敏感信息）
    "/api/auth/login",
    "/api/auth/logout",
    "/api/auth/register",
    "/api/auth/register/status",
    "/api/integrations/erp/health",
    "/api/integrations/erp/order-event",   # ERP webhook：自带 secret 校验
}
PUBLIC_PREFIXES = (
    "/api/connectors/callback/",           # 平台回调：自带验签
    "/api/connectors/approve/",            # 签名 URL 审批：HMAC token
    "/api/governance/published/",          # 网页发布公开链接：脱敏只读（deep2-governance）
    "/api/notify/callback/",               # 通知平台入站回调：自带验签（deep2-notify）
    "/api/pm/webhook/",                    # PM 平台状态回调：自带校验（deep2-pm）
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
    ("PUT", re.compile(r"^/api/llm/")),
    ("PATCH", re.compile(r"^/api/llm/")),
    ("DELETE", re.compile(r"^/api/llm/")),
    # 知识库配置导入
    ("POST", re.compile(r"^/api/knowledge/import$")),
    # 自动化开关/手动触发（提案决策属日常运营决策，运营端「今日行动」可批准/驳回，不在此列）
    ("POST", re.compile(r"^/api/automation/run/[^/]+$")),
    # 结论沉淀审批（playbook 沉淀属知识治理，仅 admin）
    ("POST", re.compile(r"^/api/review/deep/conclusions/approve$")),
    # Agent 平台管理（MCP/Skill/Agent 团队/工具/Prompt/工作流，仅 admin）
    ("GET", re.compile(r"^/api/platform/(mcp|skills|agents|tools|prompts|workflows)")),
    ("POST", re.compile(r"^/api/platform/(mcp|skills|agents|tools|prompts|workflows)")),
    ("PUT", re.compile(r"^/api/platform/(mcp|skills|agents|tools|prompts|workflows)")),
    ("DELETE", re.compile(r"^/api/platform/(mcp|skills|agents|tools|prompts|workflows)")),
    # Langfuse 观测管理（状态/离线补传/Dataset 同步，仅 admin）
    ("GET", re.compile(r"^/api/observability/")),
    ("POST", re.compile(r"^/api/observability/")),
    # 评估门禁
    ("POST", re.compile(r"^/api/eval/(run|release-check)$")),
    ("POST", re.compile(r"^/api/eval/candidates/[^/]+/review$")),
    ("POST", re.compile(r"^/api/skills/[^/]+/eval$")),
    # 用户管理 / 审计 / 备份与管理接口
    ("GET", re.compile(r"^/api/auth/users$")),
    ("POST", re.compile(r"^/api/auth/users$")),
    ("PATCH", re.compile(r"^/api/auth/users/[^/]+$")),
    # 账号体系（deep2-accounts）：用户矩阵接口与注册开关仅 admin/owner；
    # 会话自助接口（/api/accounts/sessions）不在此列，登录用户均可
    ("PATCH", re.compile(r"^/api/accounts/users/[^/]+$")),
    ("POST", re.compile(r"^/api/accounts/users/[^/]+/reset-password$")),
    ("GET", re.compile(r"^/api/accounts/settings/registration$")),
    ("PUT", re.compile(r"^/api/accounts/settings/registration$")),
    ("GET", re.compile(r"^/api/audit/")),
    ("GET", re.compile(r"^/api/admin/")),
    ("POST", re.compile(r"^/api/admin/")),
    ("PUT", re.compile(r"^/api/admin/")),
    # 客服政策库（deep-support）：政策增删改查仅 admin
    ("GET", re.compile(r"^/api/support/policies")),
    ("POST", re.compile(r"^/api/support/policies")),
    ("PUT", re.compile(r"^/api/support/policies")),
    ("DELETE", re.compile(r"^/api/support/policies")),
    # 治理控制台（deep2-governance）：不在此做整段拦截——治理权限由
    # governance_router._guard 按权限点判定（owner/admin 全量、自定义角色
    # 按点放行、operator 无点 403+审计、IP 白名单、品牌只读例外）。
    # 中间件整段拦截会误伤权限点放行与品牌只读，故治理段以路由器守卫为准。
    # 版本化中心（deep2-versioning）：资产版本治理仅 admin
    ("GET", re.compile(r"^/api/versioning/")),
    ("POST", re.compile(r"^/api/versioning/")),
    ("PUT", re.compile(r"^/api/versioning/")),
    ("PATCH", re.compile(r"^/api/versioning/")),
    ("DELETE", re.compile(r"^/api/versioning/")),
    # 通知/PM 连接器配置面（deep2-notify/deep2-pm）：回调与 webhook 已在 PUBLIC_PREFIXES
    ("GET", re.compile(r"^/api/notify/")),
    ("POST", re.compile(r"^/api/notify/")),
    ("PUT", re.compile(r"^/api/notify/")),
    ("GET", re.compile(r"^/api/pm/")),
    ("POST", re.compile(r"^/api/pm/")),
    ("PUT", re.compile(r"^/api/pm/")),
    # API 令牌发放/吊销（开放平台凭据管理，仅 admin/owner）
    ("GET", re.compile(r"^/api/gap/tokens$")),
    ("POST", re.compile(r"^/api/gap/tokens$")),
    ("DELETE", re.compile(r"^/api/gap/tokens/[^/]+$")),
    # 模型提供商配置（deep2-models）：/api/admin/ 前缀补 PUT/DELETE
    ("PUT", re.compile(r"^/api/admin/")),
    ("PATCH", re.compile(r"^/api/admin/")),
    ("DELETE", re.compile(r"^/api/admin/")),
]


# operator 只读放行表（deep-platform）：命中此处的方法+路径即使落在
# ADMIN_ONLY 范围内也对 operator 放行（仅只读 GET）。当前仅成本台账：
# operator 经营复盘需要成本可见，但 LLM 状态/配置面仍 admin-only。
OPERATOR_READONLY = [
    ("GET", re.compile(r"^/api/llm/costs(/[^/]+)?$")),
]


def operator_readonly(method, path):
    """该请求是否属于 operator 只读放行范围。"""
    return any(m == method and rx.match(path) for m, rx in OPERATOR_READONLY)


def frontends_for(role: str):
    """角色可进入的前端：owner/admin 双端，operator 仅运营端（供前端路由守卫）。"""
    return ["ops", "admin"] if is_admin_like(role) else ["ops"]


def _is_public(path):
    return path in PUBLIC_EXACT or any(path.startswith(p) for p in PUBLIC_PREFIXES)


def _admin_only(method, path):
    if operator_readonly(method, path):
        return False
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
        # 开放 API（/api/open/*）：API Key 鉴权分支（enterprise-pg-demock C 线）。
        # 令牌只读且路径受限：伪用户 role=operator，ADMIN_ONLY 仍生效；
        # 无有效 Key 时回退 Cookie 会话（管理端可自测开放端点）。
        if path.startswith("/api/open/"):
            from .open_api import user_from_api_key
            api_user = user_from_api_key(request)
            if api_user:
                request.state.user = api_user
                _set_actor(api_user)
                return await call_next(request)
            user = await _user_from_cookie(request)
            if not user:
                audit.record("anonymous", "", "access.denied", "api", path,
                             {"method": request.method, "reason": "api_key_invalid"},
                             ip=request.client.host if request.client else "")
                return _err("unauthorized",
                            "API Key 无效或未提供（X-API-Key 头），且未登录", 401)
            request.state.user = user
            _set_actor(user)
            return await call_next(request)
        user = await _user_from_cookie(request)
        if not user:
            return _err("unauthorized", "未登录，请先登录", 401)
        request.state.user = user
        _set_actor(user)
        if _admin_only(request.method, path) and not is_admin_like(user["role"]):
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
