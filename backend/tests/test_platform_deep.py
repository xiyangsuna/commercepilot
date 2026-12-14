"""平台底座深化测试（deep-platform）：用户 PATCH/成本只读/限流与输入约束/
健康分项/Postgres 迁移脚本。

platform_router 尚未由协调者合并进 main.py，故本文件自建与合并后
等价接线的测试 app（中间件序 RequestId→Auth→RateLimit→BodySize→
Audit→handler）；成本只读矩阵另经 conftest 的 main-app 夹具验证。
"""
import json
import sqlite3
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import db
from tests.conftest import (ADMIN_PASS, ADMIN_USER, OPERATOR_PASS,
                            OPERATOR_USER, _base_env, _login)

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))


def _build_app():
    from app.audit import AuditMiddleware
    from app.audit import router as audit_router
    from app.auth import AuthMiddleware, RequestIdMiddleware
    from app.auth import router as auth_router
    from app.agents.listing_router import router as listing_router
    from app.foundation import router as foundation_router
    from app.platform_router import (BodySizeLimitMiddleware,
                                     RateLimitMiddleware, reset_rate_limits)
    from app.platform_router import router as platform_router

    reset_rate_limits()
    app = FastAPI(title="CommercePilot-platform-test")
    # add 顺序与执行序相反：Audit→BodySize→RateLimit→Auth→RequestId
    app.add_middleware(AuditMiddleware)
    app.add_middleware(BodySizeLimitMiddleware)
    app.add_middleware(RateLimitMiddleware)
    app.add_middleware(AuthMiddleware)
    app.add_middleware(RequestIdMiddleware)
    app.include_router(auth_router)
    app.include_router(audit_router)
    app.include_router(foundation_router)
    app.include_router(platform_router)
    app.include_router(listing_router)

    @app.get("/api/health")
    def _health():
        return {"status": "ok"}

    @app.post("/api/support/triage")
    def _triage(req: dict):
        return {"echo": req.get("text", "")}

    return app


@pytest.fixture()
def pclient(tmp_path, monkeypatch):
    """平台测试 app 的 admin 已登录客户端。"""
    _base_env(tmp_path, monkeypatch)
    from app.auth import bootstrap_admin
    bootstrap_admin()
    with TestClient(_build_app()) as c:
        _login(c, ADMIN_USER, ADMIN_PASS)
        yield c


@pytest.fixture()
def panon(tmp_path, monkeypatch):
    _base_env(tmp_path, monkeypatch)
    from app.auth import bootstrap_admin
    bootstrap_admin()
    with TestClient(_build_app()) as c:
        yield c


@pytest.fixture()
def poperator(tmp_path, monkeypatch):
    _base_env(tmp_path, monkeypatch)
    from app.auth import bootstrap_admin
    bootstrap_admin()
    app = _build_app()
    with TestClient(app) as admin_c:
        _login(admin_c, ADMIN_USER, ADMIN_PASS)
        r = admin_c.post("/api/auth/users", json={
            "username": OPERATOR_USER, "password": OPERATOR_PASS,
            "role": "operator"})
        assert r.status_code == 200, r.text
    # 不 logout admin：登出会吊销该用户全部会话，误伤并行 admin 夹具；
    # operator 用独立客户端（独立 cookie 罐）登录。
    with TestClient(app) as c:
        _login(c, OPERATOR_USER, OPERATOR_PASS)
        yield c


def _make_user(client, username, role="operator", password="user-pass-123"):
    r = client.post("/api/auth/users", json={
        "username": username, "password": password, "role": role})
    assert r.status_code == 200, r.text
    return r.json()["id"]


# ---- PATCH 用户：改角色/停用 ----
def test_patch_user_role_and_superuser_sync(pclient):
    uid = _make_user(pclient, "promote-me")
    r = pclient.patch(f"/api/auth/users/{uid}", json={"role": "admin"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["role"] == "admin" and body["is_superuser"] is True
    assert body["changed_fields"] == ["role"]
    row = db.get_user_by_id(uid)
    assert row["role"] == "admin" and row["is_superuser"] == 1
    # 审计 user.update 含 before/after
    logs = pclient.get("/api/audit/logs",
                       params={"action": "user.update"}).json()["items"]
    assert logs and logs[0]["actor"] == ADMIN_USER
    assert logs[0]["target_id"] == "promote-me"
    assert logs[0]["detail"]["before"]["role"] == "operator"
    assert logs[0]["detail"]["after"]["role"] == "admin"


def test_patch_deactivate_revokes_session_and_login(pclient, panon):
    uid = _make_user(pclient, "to-disable", password="disable-pass-1")
    _login(panon, "to-disable", "disable-pass-1")
    assert panon.get("/api/auth/me").status_code == 200
    r = pclient.patch(f"/api/auth/users/{uid}", json={"is_active": False})
    assert r.status_code == 200 and r.json()["is_active"] is False
    # 既有会话即时失效 + 重新登录被拒
    assert panon.get("/api/auth/me").status_code == 401
    bad = panon.post("/api/auth/login", json={
        "username": "to-disable", "password": "disable-pass-1"})
    assert bad.status_code == 401
    # 重新启用后可登录
    r2 = pclient.patch(f"/api/auth/users/{uid}", json={"is_active": True})
    assert r2.status_code == 200 and r2.json()["changed_fields"] == ["is_active"]
    _login(panon, "to-disable", "disable-pass-1")


def test_patch_last_admin_protected(pclient):
    admin_id = db.get_user_by_name(ADMIN_USER)["id"]
    r = pclient.patch(f"/api/auth/users/{admin_id}", json={"is_active": False})
    assert r.status_code == 409
    r2 = pclient.patch(f"/api/auth/users/{admin_id}", json={"role": "operator"})
    assert r2.status_code == 409
    # 有第二个 admin 后可降级第一个
    _make_user(pclient, "admin2", role="admin")
    r3 = pclient.patch(f"/api/auth/users/{admin_id}", json={"role": "operator"})
    assert r3.status_code == 200 and r3.json()["role"] == "operator"


def test_patch_user_guards(pclient, poperator, panon):
    uid = _make_user(pclient, "guard-target")
    assert panon.patch(f"/api/auth/users/{uid}",
                       json={"role": "admin"}).status_code == 401
    assert poperator.patch(f"/api/auth/users/{uid}",
                           json={"role": "admin"}).status_code == 403
    assert pclient.patch("/api/auth/users/99999",
                         json={"role": "admin"}).status_code == 404
    assert pclient.patch(f"/api/auth/users/{uid}",
                         json={"role": "root"}).status_code == 422
    assert pclient.patch(f"/api/auth/users/{uid}", json={}).status_code == 422
    assert pclient.patch(f"/api/auth/users/{uid}",
                         json={"username": "x"}).status_code == 422
    # 无变更 PATCH 幂等返回且不写审计
    before = len(pclient.get("/api/audit/logs",
                             params={"action": "user.update"}).json()["items"])
    r = pclient.patch(f"/api/auth/users/{uid}", json={"role": "operator"})
    assert r.status_code == 200 and r.json()["changed_fields"] == []
    after = len(pclient.get("/api/audit/logs",
                            params={"action": "user.update"}).json()["items"])
    assert after == before


def test_role_change_effective_on_existing_session(pclient, panon):
    uid = _make_user(pclient, "rising-op", password="rising-pass-1")
    _login(panon, "rising-op", "rising-pass-1")
    assert panon.get("/api/auth/me").json()["role"] == "operator"
    pclient.patch(f"/api/auth/users/{uid}", json={"role": "admin"})
    me = panon.get("/api/auth/me").json()
    assert me["role"] == "admin" and me["frontends"] == ["ops", "admin"]


# ---- operator 成本台账只读 ----
def test_operator_costs_readonly_platform_app(poperator):
    r = poperator.get("/api/llm/costs")
    assert r.status_code == 200, r.text
    # 不存在的运行记录返回 404（扫荡 F14：不再以 200 空结果冒充存在）；
    # 存在记录的明细读取由 listing 深测覆盖，此处钉住只读+404 语义。
    assert poperator.get("/api/llm/costs/some-run").status_code == 404
    # LLM 状态与写操作仍 admin-only
    assert poperator.get("/api/llm/status").status_code == 403
    assert poperator.post("/api/llm/status", json={}).status_code == 403
    assert poperator.put("/api/llm/config", json={}).status_code == 403
    assert poperator.delete("/api/llm/config").status_code == 403


def test_operator_costs_readonly_main_app(operator_client):
    """main.py 现有接线下 auth 矩阵调整即生效（协调者无需改 listing 路由）。"""
    assert operator_client.get("/api/llm/costs").status_code == 200
    assert operator_client.get("/api/llm/status").status_code == 403


def test_admin_costs_still_ok(pclient):
    assert pclient.get("/api/llm/costs").status_code == 200
    assert pclient.get("/api/llm/status").status_code == 200


# ---- 限流 ----
def test_rate_limit_general_tier(pclient, monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "1")
    monkeypatch.setenv("RATE_LIMIT_GENERAL_PER_MIN", "5")
    from app.platform_router import reset_rate_limits
    reset_rate_limits()
    codes = [pclient.get("/api/platform/limits").status_code
             for _ in range(8)]
    assert codes[:5] == [200] * 5
    assert 429 in codes[5:]
    r = pclient.get("/api/platform/limits")
    assert r.status_code == 429
    assert int(r.headers["retry-after"]) >= 1
    assert r.headers["x-ratelimit-tier"] == "general"
    assert r.json()["error"]["code"] == "rate_limited"
    # 健康检查豁免
    assert pclient.get("/api/health").status_code == 200
    assert pclient.get("/api/health/detail").status_code == 200


def test_rate_limit_login_tier(panon, monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "1")
    monkeypatch.setenv("RATE_LIMIT_LOGIN_PER_MIN", "3")
    from app.platform_router import reset_rate_limits
    reset_rate_limits()
    codes = []
    for _ in range(5):
        codes.append(panon.post("/api/auth/login", json={
            "username": "nobody", "password": "bad-pass"}).status_code)
    assert codes[:3] == [401] * 3
    assert codes[3] == 429


def test_rate_limit_disabled_env(pclient, monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "0")
    monkeypatch.setenv("RATE_LIMIT_GENERAL_PER_MIN", "1")
    from app.platform_router import reset_rate_limits
    reset_rate_limits()
    for _ in range(5):
        assert pclient.get("/api/platform/limits").status_code == 200


def test_token_bucket_unit():
    from app.platform_router import RateLimiter
    limiter = RateLimiter()
    t0 = 1000.0
    assert limiter.acquire("k", 60, now=t0) == (True, 0, 59)
    for _ in range(59):
        ok, _, _ = limiter.acquire("k", 60, now=t0)
        assert ok
    ok, retry, remaining = limiter.acquire("k", 60, now=t0)
    assert not ok and retry >= 1 and remaining == 0
    # 1 秒后补充 1 个令牌（60/min）
    ok, _, _ = limiter.acquire("k", 60, now=t0 + 1.0)
    assert ok
    # 不同 key 独立计数
    ok, _, _ = limiter.acquire("other", 60, now=t0)
    assert ok


# ---- 请求体大小与字段约束 ----
def test_body_size_limit(pclient, monkeypatch):
    monkeypatch.setenv("MAX_BODY_BYTES", "2048")
    big = {"text": "x" * 3000}
    r = pclient.post("/api/support/triage", json=big)
    assert r.status_code == 413
    assert r.json()["error"]["code"] == "payload_too_large"
    # 正常大小请求体仍可达 handler（回放机制）
    ok = pclient.post("/api/support/triage", json={"text": "包裹到哪了"})
    assert ok.status_code == 200 and ok.json()["echo"] == "包裹到哪了"


def test_field_length_guard(pclient):
    # keyword 上限 100
    r = pclient.post("/api/support/triage",
                     json={"text": "ok", "keyword": "k" * 101})
    assert r.status_code == 422
    assert r.json()["error"]["fields"][0]["field"] == "keyword"
    # 数组内字典字段同样校验
    r2 = pclient.post("/api/support/triage", json={
        "records": [{"title": "t" * 1001}]})
    assert r2.status_code == 422
    assert "records[].title" in r2.json()["error"]["message"]


def test_field_limits_endpoint(pclient, panon):
    r = pclient.get("/api/platform/limits")
    assert r.status_code == 200
    body = r.json()
    assert body["field_limits"]["keyword"] == 100
    assert body["rate_limit"]["tiers_per_min"]["login"] == 20
    assert body["body_limits"]["default_bytes"] == 1048576
    assert panon.get("/api/platform/limits").status_code == 401


def test_validate_field_lengths_unit():
    from app.platform_router import validate_field_lengths
    assert validate_field_lengths({"keyword": "车载香氛"}) == []
    v = validate_field_lengths({"text": "x" * 6000})
    assert v and v[0]["field"] == "text" and v[0]["limit"] == 5000
    # 路径覆盖：知识导入 text 放宽
    assert validate_field_lengths(
        {"text": "x" * 6000}, path="/api/knowledge/import") == []
    v2 = validate_field_lengths({"records": [{}] * 2001})
    assert v2 and v2[0]["field"] == "records"


def test_login_long_password_not_field_blocked(panon):
    """登录字段守卫放宽到 256：超 128 的错误密码走 401 而非 422，
    env 引导的长密码管理员不会被字段约束锁死。"""
    from app.platform_router import validate_field_lengths
    assert validate_field_lengths(
        {"username": "admin", "password": "p" * 200},
        path="/api/auth/login") == []
    r = panon.post("/api/auth/login", json={
        "username": ADMIN_USER, "password": "p" * 200})
    assert r.status_code == 401


def test_create_user_field_constraints(pclient):
    r = pclient.post("/api/auth/users", json={
        "username": "bad name!", "password": "user-pass-123",
        "role": "operator"})
    assert r.status_code == 422
    r2 = pclient.post("/api/auth/users", json={
        "username": "u" * 65, "password": "user-pass-123",
        "role": "operator"})
    assert r2.status_code == 422


# ---- 健康分项 ----
def test_health_detail_shape(pclient, panon):
    r = pclient.get("/api/health/detail")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] in ("ok", "degraded")
    assert body["checked_at"] and body["latency_ms"] >= 0
    comps = body["components"]
    assert set(comps) == {"db", "scheduler", "queue", "bridge", "sources"}
    for comp in comps.values():
        assert comp["status"] in ("ok", "degraded", "error")
        assert isinstance(comp["latency_ms"], (int, float))
    assert comps["db"]["status"] == "ok"
    assert comps["db"]["detail"]["tables"] >= 20
    assert "heartbeat_age_s" in comps["scheduler"]["detail"]
    assert "persisted_by_status" in comps["queue"]["detail"]
    assert "mode" in comps["bridge"]["detail"]
    assert comps["sources"]["detail"]["total"] >= 1
    # 不泄露路径与密钥
    text = json.dumps(body, ensure_ascii=False)
    assert "commercepilot.db" not in text
    assert panon.get("/api/health/detail").status_code == 401
    assert panon.get("/api/health").status_code == 200


def test_health_detail_operator_allowed(poperator):
    assert poperator.get("/api/health/detail").status_code == 200


# ---- Postgres 迁移脚本 ----
def _sample_sqlite(path):
    conn = sqlite3.connect(str(path))
    conn.executescript("""
    CREATE TABLE authors(id INTEGER PRIMARY KEY AUTOINCREMENT,
                         name TEXT NOT NULL, active BOOLEAN DEFAULT 1);
    CREATE TABLE books(id INTEGER PRIMARY KEY AUTOINCREMENT,
                       author_id INTEGER REFERENCES authors(id) ON DELETE CASCADE,
                       title TEXT, price REAL, blob BLOB);
    CREATE UNIQUE INDEX idx_books_title ON books(title);
    CREATE TABLE notes(key TEXT PRIMARY KEY, body TEXT);
    INSERT INTO authors(name, active) VALUES('张三', 1), ('李四', 0);
    INSERT INTO books(author_id, title, price) VALUES(1, '电商运营', 39.9), (2, '选品手册', 59.0);
    INSERT INTO notes VALUES('k1', '第一条');
    """)
    conn.commit()
    conn.close()


def test_migration_type_mapping_and_ddl():
    import migrate_sqlite_to_postgres as mig
    assert mig.pg_type("INTEGER") == "BIGINT"
    assert mig.pg_type("BOOLEAN") == "BOOLEAN"
    assert mig.pg_type("TEXT") == "TEXT"
    assert mig.pg_type("REAL") == "DOUBLE PRECISION"
    assert mig.pg_type("BLOB") == "BYTEA"
    assert mig.convert_value(1, "BOOLEAN") is True
    assert mig.convert_value(0, "BOOLEAN") is False
    assert mig.convert_value(None, "BIGINT") is None


def test_migration_dry_run_plan(tmp_path):
    import migrate_sqlite_to_postgres as mig
    src = tmp_path / "src.db"
    _sample_sqlite(src)
    plan = mig.plan_migration(str(src))
    assert plan["mode"] == "dry-run"
    assert plan["total_rows"] == 5
    names = [t["name"] for t in plan["tables"]]
    assert names.index("authors") < names.index("books")   # FK 依赖顺序
    authors = next(t for t in plan["tables"] if t["name"] == "authors")
    assert "GENERATED BY DEFAULT AS IDENTITY" in authors["pg_ddl"][0]
    books = next(t for t in plan["tables"] if t["name"] == "books")
    assert any("CREATE UNIQUE INDEX" in s for s in books["pg_ddl"])
    assert any("REFERENCES" in s and "ON DELETE CASCADE" in s
               for s in books["pg_ddl"])


def test_migration_sqlite_simulated(tmp_path):
    import migrate_sqlite_to_postgres as mig
    src, dst = tmp_path / "src.db", tmp_path / "dst.db"
    _sample_sqlite(src)
    report = mig.migrate_sqlite_to_sqlite(str(src), str(dst))
    assert report["mode"] == "sqlite-simulated"
    assert report["all_match"] is True
    conn = sqlite3.connect(str(dst))
    assert conn.execute("SELECT name FROM authors WHERE id=1").fetchone()[0] == "张三"
    assert conn.execute("SELECT price FROM books WHERE id=2").fetchone()[0] == 59.0
    # 唯一索引在目标生效
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO books(author_id,title) VALUES(1,'电商运营')")
    conn.close()
    # 目标已存在且未 --replace 时拒绝
    with pytest.raises(RuntimeError):
        mig.migrate_sqlite_to_sqlite(str(src), str(dst))


@pytest.mark.skipif(bool(__import__("os").environ.get("CP_TEST_DATABASE_URL") or __import__("os").environ.get("DATABASE_URL")), reason="SQLite 源库演练，PG 模式由 test_pg_adapter 迁移用例覆盖")
def test_migration_real_db_dry_run(tmp_path, monkeypatch):
    """真实业务库（db.init_db 全表）dry-run：全表覆盖且 DDL 可生成。"""
    import migrate_sqlite_to_postgres as mig
    monkeypatch.setenv("COMMERCEPILOT_DB_PATH", str(tmp_path / "real.db"))
    db.init_db()
    db.add_import("mig-test", {"marker": "x"}, "2026-12-13T00:00:00+00:00")
    plan = mig.plan_migration(str(tmp_path / "real.db"))
    names = {t["name"] for t in plan["tables"]}
    assert {"users", "sessions", "audit_log", "tickets", "tasks"} <= names
    users = next(t for t in plan["tables"] if t["name"] == "users")
    active = next(c for c in users["columns"] if c["name"] == "is_active")
    assert active["pg_type"] == "BOOLEAN"
    dst = tmp_path / "real-dst.db"
    report = mig.migrate_sqlite_to_sqlite(str(tmp_path / "real.db"), str(dst))
    # 后台调度（心跳/备份检查）可能在迁移窗口内写入易变表，容忍其行数漂移
    volatile = {"backups", "scheduler_state", "audit_log", "trace_events",
                "sessions", "tasks"}
    mismatched = {k for k, v in report["tables"].items()
                  if v.get("source_rows") != v.get("target_rows")}
    assert mismatched <= volatile, mismatched
    assert report["tables"]["imports"]["target_rows"] >= 1


def _start_embedded_pg(tmp_path):
    """启动 pgserver 内嵌 Postgres，返回 (dsn, stop_fn)。

    本机以 root 运行而 initdb 拒绝 root：root 时经 setpriv 以 nobody
    身份执行 initdb/pg_ctl，连接走 /tmp 下 unix socket。
    """
    import os
    import shutil
    import subprocess
    import time

    import pgserver
    pgbin = Path(pgserver.__file__).parent / "pginstall" / "bin"
    if not (pgbin / "initdb").exists():
        pytest.skip("pgserver 内嵌 Postgres 二进制不可用")
    import tempfile
    # pytest tmp_path 祖先目录 0700，nobody 无法穿越；用 /tmp 直属目录
    # /tmp 为 512M tmpfs，pginstall 复制会写满；/var/tmp 2G 且 nobody 可达
    work = Path(tempfile.mkdtemp(prefix="cp-pg-", dir="/var/tmp"))
    work.chmod(0o755)
    data = work / "data"
    sock = work / "sock"
    data.mkdir(parents=True)
    sock.mkdir(parents=True)
    as_nobody = os.geteuid() == 0 and shutil.which("setpriv")
    if as_nobody:
        # venv 内 pgserver.libs 对 others 无权限：复制二进制树到 work
        # 并按 RPATH 相对布局摆放（pgserver/pginstall + pgserver.libs）
        site = Path(pgserver.__file__).parent.parent
        shutil.copytree(site / "pgserver" / "pginstall",
                        work / "pgserver" / "pginstall")
        shutil.copytree(site / "pgserver.libs", work / "pgserver.libs")
        pgbin = work / "pgserver" / "pginstall" / "bin"
        subprocess.run(["chmod", "-R", "a+rX", str(work)], check=True)
        subprocess.run(["chown", "-R", "nobody:nogroup", str(work)],
                       check=True)

    def run(cmd, **kw):
        prefix = (["setpriv", "--reuid=nobody", "--regid=nogroup",
                   "--clear-groups"] if as_nobody else [])
        env = {**os.environ,
               "LD_LIBRARY_PATH": str(pgbin.parent / "lib"),
               "HOME": str(work)}
        return subprocess.run(prefix + [str(c) for c in cmd],
                              capture_output=True, text=True, env=env, **kw)

    r = run([pgbin / "initdb", "-D", data, "--auth=trust",
             "--encoding=utf8", "-U", "postgres"])
    assert r.returncode == 0, r.stderr[-500:]
    r = run([pgbin / "pg_ctl", "-D", data, "-l", work / "pg.log",
             "-o", f"-k {sock} -p 55439 -c listen_addresses=''",
             "-w", "start"])
    assert r.returncode == 0, r.stderr[-500:]
    dsn = f"host={sock} port=55439 user=postgres dbname=postgres"
    import psycopg
    deadline = time.time() + 30
    while True:
        try:
            with psycopg.connect(dsn, connect_timeout=2) as conn:
                conn.execute("SELECT 1")
            break
        except Exception:
            if time.time() > deadline:
                raise
            time.sleep(0.5)

    def stop():
        run([pgbin / "pg_ctl", "-D", data, "-m", "immediate", "stop"])
        # 复制的二进制树数十 MB：不清理会撑满小容量 /tmp 导致后续 initdb 失败
        shutil.rmtree(work, ignore_errors=True)

    return dsn, stop


def test_migration_postgres_real(tmp_path):
    """真实 Postgres 实测（pgserver 内嵌实例；无 pgserver 时跳过并明示）。"""
    try:
        import pgserver  # noqa: F401
    except Exception as e:  # pgserver 不可用/环境受限时明示跳过
        pytest.skip(f"pgserver 不可用: {type(e).__name__}: {e}")
    import migrate_sqlite_to_postgres as mig
    assert mig.pg_available()
    src = tmp_path / "src.db"
    _sample_sqlite(src)
    dsn, stop = _start_embedded_pg(tmp_path)
    try:
        report = mig.migrate_to_postgres(str(src), dsn)
        assert report["mode"] == "postgres"
        assert report["all_match"] is True
        import psycopg
        with psycopg.connect(dsn) as conn:
            row = conn.execute(
                "SELECT name, active FROM authors WHERE id=2").fetchone()
            assert row == ("李四", False)          # BOOLEAN 真转换
            price = conn.execute(
                "SELECT price FROM books WHERE id=1").fetchone()[0]
            assert abs(price - 39.9) < 1e-9
            # identity 序列已重置：新插入不撞主键
            new_id = conn.execute(
                "INSERT INTO authors(name) VALUES('王五') RETURNING id"
            ).fetchone()[0]
            assert new_id == 3
            conn.commit()
    finally:
        stop()
