"""账号体系测试（deep2-accounts）：注册/owner/自助/用户管理矩阵/锁定/会话。

accounts_router 尚未由协调者合并进 main.py，故本文件自建与合并后等价
接线的测试 app（中间件序 RequestId→Auth→RateLimit→BodySize→Audit→
handler）。owner 密码为测试专用临时 env 值，非真实凭据。
"""
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import db
from tests.conftest import ADMIN_PASS, ADMIN_USER, _base_env, _login

OWNER_USER = "owner1"
OWNER_PASS = "owner-test-pass-1"
REG_USER = "newbie1"
REG_PASS = "newbie-pass-123"


def _build_app():
    from app.accounts_router import router as accounts_router
    from app.audit import AuditMiddleware
    from app.audit import router as audit_router
    from app.auth import AuthMiddleware, RequestIdMiddleware
    from app.auth import router as auth_router
    from app.platform_router import (BodySizeLimitMiddleware,
                                     RateLimitMiddleware, reset_rate_limits)
    from app.platform_router import router as platform_router

    reset_rate_limits()
    app = FastAPI(title="CommercePilot-accounts-test")
    app.add_middleware(AuditMiddleware)
    app.add_middleware(BodySizeLimitMiddleware)
    app.add_middleware(RateLimitMiddleware)
    app.add_middleware(AuthMiddleware)
    app.add_middleware(RequestIdMiddleware)
    app.include_router(auth_router)
    app.include_router(accounts_router)
    app.include_router(audit_router)
    app.include_router(platform_router)

    @app.get("/api/health")
    def _health():
        return {"status": "ok"}

    return app


def _setup(tmp_path, monkeypatch, with_owner=True):
    _base_env(tmp_path, monkeypatch)
    from app import redis_util
    redis_util.reset_redis_state()
    if with_owner:
        monkeypatch.setenv("OWNER_USERNAME", OWNER_USER)
        monkeypatch.setenv("OWNER_PASSWORD", OWNER_PASS)
    else:
        monkeypatch.delenv("OWNER_USERNAME", raising=False)
        monkeypatch.delenv("OWNER_PASSWORD", raising=False)
    from app.auth import bootstrap_admin, bootstrap_owner
    bootstrap_admin()
    bootstrap_owner()
    return _build_app()


@pytest.fixture()
def aapp(tmp_path, monkeypatch):
    return _setup(tmp_path, monkeypatch)


@pytest.fixture()
def anon(aapp):
    with TestClient(aapp) as c:
        yield c


@pytest.fixture()
def owner(aapp):
    with TestClient(aapp) as c:
        _login(c, OWNER_USER, OWNER_PASS)
        yield c


@pytest.fixture()
def admin(aapp):
    with TestClient(aapp) as c:
        _login(c, ADMIN_USER, ADMIN_PASS)
        yield c


def _register(c, username=REG_USER, password=REG_PASS, **kw):
    return c.post("/api/auth/register",
                  json={"username": username, "password": password, **kw})


def _make_operator(admin_c, username="op-a", password="<redacted>"):
    r = admin_c.post("/api/auth/users", json={
        "username": username, "password": password, "role": "operator"})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _user_id(username):
    return db.get_user_by_name(username)["id"]


# ---- 注册 ----
def test_register_then_login(anon):
    r = _register(anon)
    assert r.status_code == 201, r.text
    assert r.json()["role"] == "operator"
    # 注册不自动登录
    assert anon.get("/api/auth/me").status_code == 401
    _login(anon, REG_USER, REG_PASS)
    me = anon.get("/api/auth/me").json()
    assert me == {"username": REG_USER, "role": "operator", "frontends": ["ops"]}


def test_register_validation(anon):
    assert _register(anon, password="short1").status_code == 422
    assert _register(anon, password="onlyletters").status_code == 422
    assert _register(anon, password="123456789").status_code == 422
    r = _register(anon, username="userx1", password="userx1pass")
    assert r.status_code == 201  # 密码含用户名但不相等，允许
    r = _register(anon, username="sameuser1", password="sameuser1")
    assert r.status_code == 422 and "不能与用户名相同" in r.json()["error"]["message"]
    r = _register(anon, username="bad name!")
    assert r.status_code == 422
    r = _register(anon, confirm_password="different-123")
    assert r.status_code == 422 and "不一致" in r.json()["error"]["message"]


def test_register_duplicate_and_owner_name(anon):
    assert _register(anon).status_code == 201
    r = _register(anon)
    assert r.status_code == 409 and "已存在" in r.json()["error"]["message"]
    r = _register(anon, username=OWNER_USER, password="whatever-123")
    assert r.status_code == 409


def test_register_switch(anon, admin, aapp):
    assert anon.get("/api/auth/register/status").json()["enabled"] is True
    r = admin.put("/api/accounts/settings/registration", json={"enabled": False})
    assert r.status_code == 200 and r.json()["registration_enabled"] is False
    assert anon.get("/api/auth/register/status").json()["enabled"] is False
    r = _register(anon)
    assert r.status_code == 403 and "注册已关闭" in r.json()["error"]["message"]
    admin.put("/api/accounts/settings/registration", json={"enabled": True})
    assert _register(anon).status_code == 201


def test_register_rate_limit(anon, monkeypatch):
    monkeypatch.setenv("REGISTER_RATE_LIMIT_PER_HOUR", "2")
    assert _register(anon, username="rl-user-1").status_code == 201
    assert _register(anon, username="rl-user-2").status_code == 201
    r = _register(anon, username="rl-user-3")
    assert r.status_code == 429 and "过于频繁" in r.json()["error"]["message"]


# ---- owner 引导与权限 ----
def test_owner_bootstrap_idempotent(aapp):
    from app.auth import bootstrap_owner
    before = db.get_user_by_name(OWNER_USER)["hashed_password"]
    result = bootstrap_owner()
    assert result["created"] is False
    after = db.get_user_by_name(OWNER_USER)
    assert after["hashed_password"] == before and after["role"] == "owner"
    owners = [u for u in db.list_users() if u["role"] == "owner"]
    assert len(owners) == 1 and owners[0]["is_superuser"] == 1


def test_owner_promote_existing_account(tmp_path, monkeypatch):
    app = _setup(tmp_path, monkeypatch, with_owner=False)
    with TestClient(app) as c:
        _login(c, ADMIN_USER, ADMIN_PASS)
        _make_operator(c, "promote-owner", "promote-pass-1")
    monkeypatch.setenv("OWNER_USERNAME", "promote-owner")
    monkeypatch.setenv("OWNER_PASSWORD", "env-pass-999")
    from app.auth import bootstrap_owner
    result = bootstrap_owner()
    assert result.get("promoted") is True
    with TestClient(app) as c:
        # 保留原密码，env 密码不覆盖
        _login(c, "promote-owner", "promote-pass-1")
        assert c.get("/api/auth/me").json()["role"] == "owner"
        assert c.post("/api/auth/login", json={
            "username": "promote-owner", "password": "env-pass-999"}
        ).status_code == 401


def test_owner_full_admin_access(owner):
    me = owner.get("/api/auth/me").json()
    assert me["role"] == "owner" and me["frontends"] == ["ops", "admin"]
    assert owner.get("/api/auth/users").status_code == 200
    assert owner.get("/api/accounts/settings/registration").status_code == 200


def test_owner_cannot_be_disabled_or_demoted(owner, admin):
    oid = _user_id(OWNER_USER)
    assert owner.patch(f"/api/accounts/users/{oid}",
                       json={"is_active": False}).status_code == 409
    assert owner.patch(f"/api/accounts/users/{oid}",
                       json={"role": "admin"}).status_code == 409
    assert admin.patch(f"/api/accounts/users/{oid}",
                       json={"is_active": False}).status_code == 409
    assert owner.post(f"/api/accounts/users/{oid}/reset-password",
                      json={"new_password": "reset-pass-123"}).status_code == 409
    assert admin.post(f"/api/accounts/users/{oid}/reset-password",
                      json={"new_password": "reset-pass-123"}).status_code == 409
    row = db.get_user_by_id(oid)
    assert row["role"] == "owner" and row["is_active"] == 1


def test_owner_manages_admin(owner, anon):
    aid = _user_id(ADMIN_USER)
    r = owner.patch(f"/api/accounts/users/{aid}", json={"is_active": False})
    assert r.status_code == 200 and r.json()["is_active"] is False
    bad = anon.post("/api/auth/login", json={
        "username": ADMIN_USER, "password": ADMIN_PASS})
    assert bad.status_code == 401 and "已被停用" in bad.json()["error"]["message"]
    r = owner.patch(f"/api/accounts/users/{aid}", json={"is_active": True})
    assert r.status_code == 200
    _login(anon, ADMIN_USER, ADMIN_PASS)


def test_owner_demotes_last_admin_allowed(owner):
    # 存在启用 owner 时，降级最后一个 admin 放行（owner 保留管理能力）
    aid = _user_id(ADMIN_USER)
    r = owner.patch(f"/api/accounts/users/{aid}", json={"role": "operator"})
    assert r.status_code == 200 and r.json()["role"] == "operator"


# ---- 权限矩阵 ----
def test_admin_matrix(admin, owner):
    op_id = _make_operator(admin, "matrix-op")
    # admin 可停用/启用 operator
    assert admin.patch(f"/api/accounts/users/{op_id}",
                       json={"is_active": False}).status_code == 200
    assert admin.patch(f"/api/accounts/users/{op_id}",
                       json={"is_active": True}).status_code == 200
    # admin 不得提升 operator 为 admin
    assert admin.patch(f"/api/accounts/users/{op_id}",
                       json={"role": "admin"}).status_code == 403
    # admin 不得操作 admin 目标（owner 新建一个 admin）
    r = owner.post("/api/auth/users", json={
        "username": "admin-b", "password": "adminb-pass-1", "role": "admin"})
    assert r.status_code == 200, r.text
    b_id = r.json()["id"]
    assert admin.patch(f"/api/accounts/users/{b_id}",
                       json={"is_active": False}).status_code == 403
    assert admin.post(f"/api/accounts/users/{b_id}/reset-password",
                      json={"new_password": "reset-pass-123"}).status_code == 403
    # owner 可提升 operator 为 admin
    assert owner.patch(f"/api/accounts/users/{op_id}",
                       json={"role": "admin"}).status_code == 200


def test_operator_forbidden_everywhere(aapp, admin):
    op_id = _make_operator(admin, "guard-op", "op-pass-123")
    with TestClient(aapp) as op:
        _login(op, "guard-op", "op-pass-123")
        assert op.patch(f"/api/accounts/users/{op_id}",
                        json={"is_active": False}).status_code == 403
        assert op.post(f"/api/accounts/users/{op_id}/reset-password",
                       json={"new_password": "reset-pass-123"}).status_code == 403
        assert op.put("/api/accounts/settings/registration",
                      json={"enabled": False}).status_code == 403
        assert op.get("/api/accounts/settings/registration").status_code == 403
        assert op.get("/api/auth/users").status_code == 403
        # 会话自助对 operator 可用
        assert op.get("/api/accounts/sessions").status_code == 200


def test_self_protection(admin):
    aid = _user_id(ADMIN_USER)
    assert admin.patch(f"/api/accounts/users/{aid}",
                       json={"is_active": False}).status_code == 409
    assert admin.post(f"/api/accounts/users/{aid}/reset-password",
                      json={"new_password": "reset-pass-123"}).status_code == 409


def test_create_owner_via_api_rejected(owner):
    r = owner.post("/api/auth/users", json={
        "username": "fake-owner", "password": "fake-pass-123", "role": "owner"})
    assert r.status_code == 422


def test_reset_password_flow(admin, anon):
    op_id = _make_operator(admin, "reset-op", "old-pass-123")
    _login(anon, "reset-op", "old-pass-123")
    assert anon.get("/api/auth/me").status_code == 200
    r = admin.post(f"/api/accounts/users/{op_id}/reset-password",
                   json={"new_password": "weak"})
    assert r.status_code == 422
    r = admin.post(f"/api/accounts/users/{op_id}/reset-password",
                   json={"new_password": "new-pass-456"})
    assert r.status_code == 200 and r.json()["reset"] is True
    # 既有会话失效、旧密码失效、新密码可登录
    assert anon.get("/api/auth/me").status_code == 401
    assert anon.post("/api/auth/login", json={
        "username": "reset-op", "password": "old-pass-123"}).status_code == 401
    _login(anon, "reset-op", "new-pass-456")


# ---- 全链路：注册→登录→改密码→停用→被拒 ----
def test_full_chain_register_login_change_disable(anon, admin):
    assert _register(anon).status_code == 201
    _login(anon, REG_USER, REG_PASS)
    # 改密码：旧密码错 401、新旧相同 422、弱密码 422、成功 200
    assert anon.post("/api/auth/change-password", json={
        "old_password": "wrong-123", "new_password": "changed-456"}
    ).status_code == 401
    assert anon.post("/api/auth/change-password", json={
        "old_password": REG_PASS, "new_password": REG_PASS}).status_code == 422
    assert anon.post("/api/auth/change-password", json={
        "old_password": REG_PASS, "new_password": "weak"}).status_code == 422
    r = anon.post("/api/auth/change-password", json={
        "old_password": REG_PASS, "new_password": "changed-456"})
    assert r.status_code == 200 and r.json()["changed"] is True
    anon.post("/api/auth/logout")
    assert anon.post("/api/auth/login", json={
        "username": REG_USER, "password": REG_PASS}).status_code == 401
    _login(anon, REG_USER, "changed-456")
    # 管理员停用：既有会话失效、登录被拒（中文停用提示）
    uid = _user_id(REG_USER)
    assert admin.patch(f"/api/accounts/users/{uid}",
                       json={"is_active": False}).status_code == 200
    assert anon.get("/api/auth/me").status_code == 401
    bad = anon.post("/api/auth/login", json={
        "username": REG_USER, "password": "changed-456"})
    assert bad.status_code == 401 and "已被停用" in bad.json()["error"]["message"]
    # 停用账号密码错误时仍通用提示，不泄露状态
    bad2 = anon.post("/api/auth/login", json={
        "username": REG_USER, "password": "wrong-999"})
    assert bad2.status_code == 401
    assert "用户名或密码错误" in bad2.json()["error"]["message"]
    # 启用后恢复登录
    assert admin.patch(f"/api/accounts/users/{uid}",
                       json={"is_active": True}).status_code == 200
    _login(anon, REG_USER, "changed-456")


# ---- 登录锁定 ----
def test_login_lockout_with_remaining(anon, monkeypatch):
    monkeypatch.setenv("LOGIN_LOCK_SECONDS", "120")
    for _ in range(5):
        r = anon.post("/api/auth/login", json={
            "username": "lock-me", "password": "bad-pass-1"})
        assert r.status_code == 401
    r = anon.post("/api/auth/login", json={
        "username": "lock-me", "password": "bad-pass-1"})
    assert r.status_code == 429
    body = r.json()["error"]
    assert "锁定" in body["message"] and body["retry_after_seconds"] > 0
    assert r.headers.get("Retry-After")
    # 其他用户名不受影响
    _login(anon, ADMIN_USER, ADMIN_PASS)


def test_login_lockout_expires(anon, monkeypatch):
    # 锁定期须显著大于单次登录请求耗时：xdist 并行负载下一次登录可达
    # 1.2s，1s 锁定期会在第三次请求前过期导致 429 断言 flaky（2026-12-17
    # 丝滑度轮分片实测）。本用例断言的是锁定期内行为（错误密码 429、
    # 正确密码立即解锁），不等待自然过期，故锁定期取 5s 不改变语义。
    monkeypatch.setenv("LOGIN_LOCK_SECONDS", "5")
    monkeypatch.setenv("LOGIN_FAIL_LIMIT", "2")
    for _ in range(2):
        assert anon.post("/api/auth/login", json={
            "username": ADMIN_USER, "password": "bad-pass-1"}).status_code == 401
    # F9 修复：锁定期内错误密码仍 429，但正确密码立即解锁（防同 IP 连带锁死合法管理员）
    assert anon.post("/api/auth/login", json={
        "username": ADMIN_USER, "password": "bad-pass-1"}).status_code == 429
    _login(anon, ADMIN_USER, ADMIN_PASS)


# ---- 会话自助 ----
def test_sessions_list_and_revoke(aapp, admin):
    _make_operator(admin, "sess-op", "sess-pass-123")
    with TestClient(aapp) as c1, TestClient(aapp) as c2:
        _login(c1, "sess-op", "sess-pass-123")
        time.sleep(1.1)
        _login(c2, "sess-op", "sess-pass-123")
        data = c1.get("/api/accounts/sessions").json()
        assert data["total"] == 2
        current = [s for s in data["items"] if s["is_current"]]
        others = [s for s in data["items"] if not s["is_current"]]
        assert len(current) == 1 and len(others) == 1
        # 不能踢当前会话
        assert c1.delete(
            f"/api/accounts/sessions/{current[0]['session_id']}"
        ).status_code == 409
        # 踢出其他会话
        r = c1.delete(f"/api/accounts/sessions/{others[0]['session_id']}")
        assert r.status_code == 200
        assert c2.get("/api/auth/me").status_code == 401
        assert c1.get("/api/auth/me").status_code == 200
        assert c1.delete("/api/accounts/sessions/deadbeefdeadbeef"
                         ).status_code == 404


def test_change_password_revokes_other_sessions(aapp, admin):
    _make_operator(admin, "chg-op", "chg-pass-123")
    with TestClient(aapp) as c1, TestClient(aapp) as c2:
        _login(c1, "chg-op", "chg-pass-123")
        time.sleep(1.1)
        _login(c2, "chg-op", "chg-pass-123")
        r = c1.post("/api/auth/change-password", json={
            "old_password": "chg-pass-123", "new_password": "chg-pass-789"})
        assert r.status_code == 200 and r.json()["revoked_other_sessions"] == 1
        assert c2.get("/api/auth/me").status_code == 401
        assert c1.get("/api/auth/me").status_code == 200


def test_revoke_others_endpoint(aapp, admin):
    _make_operator(admin, "rev-op", "rev-pass-123")
    with TestClient(aapp) as c1, TestClient(aapp) as c2:
        _login(c1, "rev-op", "rev-pass-123")
        time.sleep(1.1)
        _login(c2, "rev-op", "rev-pass-123")
        r = c1.post("/api/accounts/sessions/revoke-others")
        assert r.status_code == 200 and r.json()["revoked"] == 1
        assert c2.get("/api/auth/me").status_code == 401


# ---- 桥接守卫 ----
def test_bridge_guard_recognizes_owner(monkeypatch):
    from app.agents.muse_bridge import BridgeForbidden, _guard_owner_only
    from app.config import set_current_actor
    monkeypatch.setenv("OWNER_USERNAME", OWNER_USER)
    monkeypatch.delenv("MUSE_BRIDGE_OWNER", raising=False)
    monkeypatch.delenv("COMMERCEPILOT_MULTI_TENANT", raising=False)
    set_current_actor({"username": OWNER_USER, "role": "owner"})
    assert _guard_owner_only() == OWNER_USER
    set_current_actor({"username": "someone", "role": "owner"})
    assert _guard_owner_only() == "someone"
    set_current_actor({"username": OWNER_USER, "role": "admin"})
    assert _guard_owner_only() == OWNER_USER
    set_current_actor({"username": "op-x", "role": "operator"})
    with pytest.raises(BridgeForbidden):
        _guard_owner_only()
    set_current_actor({"username": "admin-x", "role": "admin"})
    with pytest.raises(BridgeForbidden):
        _guard_owner_only()
    set_current_actor(None)
