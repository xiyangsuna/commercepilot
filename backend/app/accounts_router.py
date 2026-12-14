"""账号体系（deep2-accounts）：开放注册、注册开关、会话自助、用户管理矩阵。

端点：
- POST /api/auth/register                 公开注册（默认 operator）
- GET  /api/auth/register/status          公开：注册开关状态
- GET  /api/accounts/settings/registration  admin/owner：读注册开关
- PUT  /api/accounts/settings/registration  admin/owner：改注册开关
- GET  /api/accounts/sessions             本人会话列表
- DELETE /api/accounts/sessions/{id}      踢出本人某个其他会话
- POST /api/accounts/sessions/revoke-others 撤销本人其他全部会话
- PATCH /api/accounts/users/{id}          改角色/停用/启用（矩阵强制）
- POST /api/accounts/users/{id}/reset-password 重置密码（矩阵强制）

权限矩阵（接口层强制，中间件另有 admin-only 登记）：
- operator：用户管理与开关一律 403；会话自助仅本人。
- admin：仅可操作 operator 目标，且不得提升为 admin。
- owner：可操作 admin/operator 目标；owner 目标一律 409 不可停用/降权/
  重置（owner 改密走自助改密码）。
- 任何人不得停用/降级自己；停用/降级最后一个启用 admin 需存在启用
  owner 才放行。

注册防滥用：平台三档限流中间件写档自动覆盖注册请求，另加注册专用
IP 计数（redis_util 计数，默认 10 次/小时，env
REGISTER_RATE_LIMIT_PER_HOUR 可调）。注册开关存 account_settings 表
（懒建表，默认开；env REGISTRATION_ENABLED 作初始缺省）。
旧 PATCH /api/auth/users/{id}（platform_router）保持兼容，前端已切换
至本路由矩阵接口。
"""
import json
import os
import re
import sqlite3
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from . import audit, db, redis_util
from .auth import (COOKIE_NAME, _token_hash, is_admin_like, password_helper,
                   validate_password_strength)
from .config import owner_username
from .logging_config import get_logger

logger = get_logger("commercepilot.accounts")

router = APIRouter(tags=["accounts"])

_USERNAME_RE = re.compile(r"^[A-Za-z0-9_.\-]{3,64}$")


def _err(code, message, status, **extra):
    body = {"error": {"code": code, "message": message, **extra}}
    return JSONResponse(status_code=status, content=body)


def _now():
    return datetime.now(timezone.utc).isoformat()


def _actor(request: Request) -> dict:
    return getattr(request.state, "user", None) or {}


def _ip(request: Request) -> str:
    return request.client.host if request.client else ""


# ---- 注册开关（account_settings 懒建表） ----
def _ensure_settings_table(c):
    c.execute(
        "CREATE TABLE IF NOT EXISTS account_settings("
        "key TEXT PRIMARY KEY, value TEXT, updated_by TEXT, updated_at TEXT)")


def registration_enabled() -> bool:
    c = db.conn()
    try:
        _ensure_settings_table(c)
        row = c.execute(
            "SELECT value FROM account_settings WHERE key='registration_enabled'"
        ).fetchone()
        if row is not None:
            return row[0] == "1"
    finally:
        c.close()
    return os.environ.get("REGISTRATION_ENABLED", "1") != "0"


def _registration_setting_detail() -> dict:
    c = db.conn()
    try:
        _ensure_settings_table(c)
        row = c.execute(
            "SELECT value, updated_by, updated_at FROM account_settings "
            "WHERE key='registration_enabled'").fetchone()
    finally:
        c.close()
    if row is not None:
        return {"registration_enabled": row[0] == "1", "source": "admin_setting",
                "updated_by": row[1], "updated_at": row[2]}
    return {"registration_enabled": registration_enabled(),
            "source": "env_default", "updated_by": None, "updated_at": None}


# ---- 公开注册 ----
class RegisterRequest(BaseModel):
    username: str = Field(max_length=256)
    password: str = Field(max_length=256)
    confirm_password: Optional[str] = Field(default=None, max_length=256)


def _register_rate_limited(ip: str) -> bool:
    try:
        limit = max(1, int(os.environ.get("REGISTER_RATE_LIMIT_PER_HOUR", "10")))
    except ValueError:
        limit = 10
    key = f"register:{ip}"
    if redis_util.failure_count(key) >= limit:
        return True
    redis_util.record_failure(key, 3600)
    return False


@router.post("/api/auth/register", status_code=201)
def register(req: RegisterRequest, request: Request):
    ip = _ip(request)
    if not registration_enabled():
        return _err("registration_closed",
                    "注册已关闭，请联系管理员开通账号", 403)
    if _register_rate_limited(ip):
        return _err("rate_limited", "注册尝试过于频繁，请稍后再试", 429)
    username = req.username.strip()
    if not _USERNAME_RE.match(username):
        return _err("validation_error",
                    "用户名需为 3–64 位字母、数字、下划线、点或连字符", 422)
    if owner_username() and username == owner_username():
        return _err("conflict", "该用户名不可用，请换一个", 409)
    strength_err = validate_password_strength(req.password, username)
    if strength_err:
        return _err("validation_error", strength_err, 422)
    if req.confirm_password is not None and req.confirm_password != req.password:
        return _err("validation_error", "两次输入的密码不一致", 422)
    if db.get_user_by_name(username):
        return _err("conflict", "用户名已存在，请换一个或直接登录", 409)
    try:
        uid = db.create_user(username, password_helper.hash(req.password),
                             "operator", _now())
    except sqlite3.IntegrityError:
        return _err("conflict", "用户名已存在，请换一个或直接登录", 409)
    audit.record(username, "operator", "user.register", "user", username,
                 {}, ip=ip)
    return {"id": uid, "username": username, "role": "operator",
            "message": "注册成功，请使用新账号登录"}


@router.get("/api/auth/register/status")
def register_status():
    enabled = registration_enabled()
    return {"enabled": enabled,
            "message": "开放注册中" if enabled else "注册已关闭，请联系管理员开通账号"}


# ---- 注册开关管理 ----
class RegistrationSettingRequest(BaseModel):
    enabled: bool


@router.get("/api/accounts/settings/registration")
def get_registration_setting(request: Request):
    if not is_admin_like(_actor(request).get("role", "")):
        return _err("forbidden", "注册开关管理限管理员（admin/owner）", 403)
    return _registration_setting_detail()


@router.put("/api/accounts/settings/registration")
def put_registration_setting(req: RegistrationSettingRequest, request: Request):
    actor = _actor(request)
    if not is_admin_like(actor.get("role", "")):
        return _err("forbidden", "注册开关管理限管理员（admin/owner）", 403)
    c = db.conn()
    try:
        _ensure_settings_table(c)
        c.execute(
            "INSERT INTO account_settings(key,value,updated_by,updated_at) "
            "VALUES('registration_enabled',?,?,?) ON CONFLICT(key) DO "
            "UPDATE SET value=excluded.value, updated_by=excluded.updated_by, "
            "updated_at=excluded.updated_at",
            ("1" if req.enabled else "0", actor["username"], _now()))
        c.commit()
    finally:
        c.close()
    audit.record(actor["username"], actor["role"],
                 "settings.registration_update", "settings",
                 "registration_enabled", {"enabled": req.enabled},
                 ip=_ip(request))
    return _registration_setting_detail()


# ---- 会话自助 ----
def _current_token_hash(request: Request) -> str:
    return _token_hash(request.cookies.get(COOKIE_NAME, ""))


def _own_sessions(user_id: int):
    c = db.conn()
    try:
        rows = c.execute(
            "SELECT token_hash, created_at, expires_at, last_seen_at "
            "FROM sessions WHERE user_id=? ORDER BY created_at DESC",
            (user_id,)).fetchall()
    finally:
        c.close()
    now = _now()
    return [r for r in rows if (r[2] or "") > now]


@router.get("/api/accounts/sessions")
def list_sessions(request: Request):
    actor = _actor(request)
    if not actor:
        return _err("unauthorized", "未登录，请先登录", 401)
    current = _current_token_hash(request)
    items = []
    for token_hash, created_at, expires_at, last_seen_at in _own_sessions(actor["id"]):
        items.append({
            "session_id": token_hash[:16],
            "created_at": created_at,
            "expires_at": expires_at,
            "last_seen_at": last_seen_at,
            "is_current": token_hash == current,
        })
    return {"items": items, "total": len(items),
            "current_session_id": current[:16] if current else None}


@router.delete("/api/accounts/sessions/{session_id}")
def revoke_session(session_id: str, request: Request):
    actor = _actor(request)
    if not actor:
        return _err("unauthorized", "未登录，请先登录", 401)
    current = _current_token_hash(request)
    target = None
    for token_hash, *_ in _own_sessions(actor["id"]):
        if token_hash[:16] == session_id:
            target = token_hash
            break
    if not target:
        return _err("not_found", "会话不存在或已失效", 404)
    if target == current:
        return _err("conflict", "不能踢出当前会话，如需退出请使用退出登录", 409)
    db.delete_session(target)
    audit.record(actor["username"], actor["role"], "user.session_revoke",
                 "user", actor["username"], {"session_id": session_id},
                 ip=_ip(request))
    return {"revoked": True, "session_id": session_id}


@router.post("/api/accounts/sessions/revoke-others")
def revoke_other_sessions(request: Request):
    actor = _actor(request)
    if not actor:
        return _err("unauthorized", "未登录，请先登录", 401)
    current = _current_token_hash(request)
    c = db.conn()
    try:
        cur = c.execute(
            "DELETE FROM sessions WHERE user_id=? AND token_hash<>?",
            (actor["id"], current))
        revoked = cur.rowcount
        c.commit()
    finally:
        c.close()
    audit.record(actor["username"], actor["role"], "user.session_revoke",
                 "user", actor["username"], {"revoked_others": revoked},
                 ip=_ip(request))
    return {"revoked": revoked}


# ---- 用户管理矩阵 ----
def _public_user(row):
    return {"id": row["id"], "username": row["username"],
            "email": row.get("email"), "role": row["role"],
            "is_active": bool(row["is_active"]),
            "is_superuser": bool(row["is_superuser"]),
            "created_at": row.get("created_at")}


def _count_active(role: str) -> int:
    c = db.conn()
    try:
        return c.execute(
            "SELECT COUNT(*) FROM users WHERE role=? AND is_active=1",
            (role,)).fetchone()[0]
    finally:
        c.close()


def _matrix_guard(actor: dict, target: dict):
    """目标可操作性检查：返回错误响应或 None（可操作）。"""
    if not is_admin_like(actor.get("role", "")):
        return _err("forbidden", "用户管理限管理员（admin/owner）", 403)
    if target["role"] == "owner":
        return _err("conflict",
                    "所有者账号不可停用、降权或重置密码", 409)
    if actor.get("role") == "admin" and target["role"] != "operator":
        return _err("forbidden",
                    "管理员只能管理运营账号，管理员账号请由所有者操作", 403)
    return None


class PatchAccountRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: Optional[str] = Field(default=None, max_length=16)
    is_active: Optional[bool] = Field(default=None)


@router.patch("/api/accounts/users/{user_id}")
def patch_account(user_id: int, req: PatchAccountRequest, request: Request):
    actor = _actor(request)
    if req.role is not None and req.role not in ("admin", "operator"):
        return _err("validation_error",
                    "role 必须是 admin/operator（owner 不可经接口设置）", 422)
    if req.role is None and req.is_active is None:
        return _err("validation_error", "至少提供 role 或 is_active 之一", 422)
    target = db.get_user_by_id(user_id)
    if not target:
        if not is_admin_like(actor.get("role", "")):
            return _err("forbidden", "用户管理限管理员（admin/owner）", 403)
        return _err("not_found", "用户不存在", 404)
    if target["role"] == "owner":
        return _err("conflict",
                    "所有者账号不可停用、降权或重置密码", 409)
    before = {"role": target["role"], "is_active": bool(target["is_active"])}
    new_role = req.role if req.role is not None else before["role"]
    new_active = req.is_active if req.is_active is not None else before["is_active"]
    if actor.get("id") == target["id"] and (
            not new_active or new_role != before["role"]):
        return _err("conflict", "不能停用或降级自己的账号", 409)
    guard = _matrix_guard(actor, target)
    if guard:
        return guard
    if actor.get("role") == "admin" and req.role == "admin":
        return _err("forbidden",
                    "管理员不能提升账号为管理员，请由所有者操作", 403)
    changed = [f for f, new in (("role", new_role), ("is_active", new_active))
               if new != before[f]]
    if not changed:
        return {**_public_user(target), "changed_fields": []}
    losing_admin = (before["role"] == "admin" and before["is_active"]
                    and (not new_active or new_role != "admin"))
    if losing_admin and _count_active("admin") <= 1 and _count_active("owner") < 1:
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
    audit.record(actor["username"], actor["role"], "user.update", "user",
                 target["username"],
                 {"user_id": user_id, "before": before,
                  "after": {"role": new_role, "is_active": new_active},
                  "changed_fields": changed, "via": "accounts"},
                 ip=_ip(request))
    return {**_public_user(db.get_user_by_id(user_id)),
            "changed_fields": changed}


class ResetPasswordRequest(BaseModel):
    new_password: str = Field(max_length=256)


@router.post("/api/accounts/users/{user_id}/reset-password")
def reset_password(user_id: int, req: ResetPasswordRequest, request: Request):
    actor = _actor(request)
    target = db.get_user_by_id(user_id)
    if not target:
        if not is_admin_like(actor.get("role", "")):
            return _err("forbidden", "用户管理限管理员（admin/owner）", 403)
        return _err("not_found", "用户不存在", 404)
    if target["role"] == "owner":
        return _err("conflict",
                    "所有者账号不可停用、降权或重置密码", 409)
    if actor.get("id") == target["id"]:
        return _err("conflict", "重置自己的密码请使用「修改密码」", 409)
    guard = _matrix_guard(actor, target)
    if guard:
        return guard
    strength_err = validate_password_strength(req.new_password,
                                              target["username"])
    if strength_err:
        return _err("validation_error", strength_err, 422)
    db.update_user_password(user_id, password_helper.hash(req.new_password))
    c = db.conn()
    try:
        c.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
        c.commit()
    finally:
        c.close()
    audit.record(actor["username"], actor["role"], "user.password_reset",
                 "user", target["username"], {"user_id": user_id},
                 ip=_ip(request))
    return {"reset": True, "username": target["username"],
            "message": "密码已重置，该用户需重新登录"}
