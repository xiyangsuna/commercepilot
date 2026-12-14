"""就绪门禁测试（deep2-ready，K 线）：GET /api/health/ready 五分项探针。

覆盖：DB 连通/不可用、迁移未完成（缺表/缺列/未播种）、调度与队列
探针映射（含 DB 未就绪时跳过、Arq Redis 不可用）、关键配置（管理员/
登录密钥/前端产物）、端点 200/503 契约与响应体零技术细节。
端点测试用独立 mini-app 挂 health_router（main.py 注册由协调者合并，
此处另有一例把 router 挂到主 app 验证登录态集成）。
"""
import os
import sqlite3

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import health_router as hr

# SQLite 文件语义专项（缺文件/目录路径/手工建表）：PG 模式下探针走 PG，
# 文件语义不适用，改由文末 PG 探针用例覆盖。
sqlite_only = pytest.mark.skipif(
    bool(os.environ.get("CP_TEST_DATABASE_URL") or os.environ.get("DATABASE_URL")),
    reason="SQLite 文件语义专项，PG 模式跳过")


def _mini_client():
    app = FastAPI()
    app.include_router(hr.router)
    return TestClient(app)


def _make_db(path, tables=()):
    c = sqlite3.connect(str(path))
    for t in tables:
        c.execute(f"CREATE TABLE {t}(id INTEGER PRIMARY KEY)")
    c.commit()
    c.close()


def _full_schema_db(tmp_path, monkeypatch):
    """用 db.init_db 建完整 schema（与生产迁移同路径），返回 DB 路径。"""
    db_file = tmp_path / "ready.db"
    monkeypatch.setenv("COMMERCEPILOT_DB_PATH", str(db_file))
    from app import db

    db.init_db()
    return db_file


# ---- 数据库连通探针 ----

@sqlite_only
def test_probe_database_missing_file(tmp_path, monkeypatch):
    monkeypatch.setenv("COMMERCEPILOT_DB_PATH", str(tmp_path / "nope.db"))
    ok, _detail = hr.probe_database()
    assert ok is False


@sqlite_only
def test_probe_database_directory_path(tmp_path, monkeypatch):
    monkeypatch.setenv("COMMERCEPILOT_DB_PATH", str(tmp_path))
    ok, _detail = hr.probe_database()
    assert ok is False


@sqlite_only
def test_probe_database_ok(tmp_path, monkeypatch):
    _full_schema_db(tmp_path, monkeypatch)
    ok, _detail = hr.probe_database()
    assert ok is True


# ---- 迁移与播种探针 ----

@sqlite_only
def test_probe_migration_no_tables(tmp_path, monkeypatch):
    db_file = tmp_path / "empty.db"
    _make_db(db_file)
    monkeypatch.setenv("COMMERCEPILOT_DB_PATH", str(db_file))
    ok, detail = hr.probe_migration()
    assert ok is False
    assert "缺少" in detail


@sqlite_only
def test_probe_migration_partial_tables(tmp_path, monkeypatch):
    db_file = tmp_path / "partial.db"
    _make_db(db_file, tables=("imports", "users"))
    monkeypatch.setenv("COMMERCEPILOT_DB_PATH", str(db_file))
    ok, _detail = hr.probe_migration()
    assert ok is False


@sqlite_only
def test_probe_migration_unseeded(tmp_path, monkeypatch):
    """schema 齐备但种子剧本未播种（playbooks=0）→ 迁移分项未就绪。"""
    _full_schema_db(tmp_path, monkeypatch)
    ok, detail = hr.probe_migration()
    assert ok is False
    assert "默认内容" in detail


@sqlite_only
def test_probe_migration_seeded_ok(tmp_path, monkeypatch):
    db_file = _full_schema_db(tmp_path, monkeypatch)
    c = sqlite3.connect(str(db_file))
    c.execute(
        "INSERT INTO playbooks(scene,title,steps_json,source_url,source_type,"
        "market,evidence,origin,keywords_json,created_at) "
        "VALUES('s','t','[]','u','seed','both','','seed','[]','2026-01-01')")
    c.commit()
    c.close()
    ok, _detail = hr.probe_migration()
    assert ok is True


@sqlite_only
def test_probe_migration_missing_column(tmp_path, monkeypatch):
    """旧库缺增量迁移列（users.hashed_password）→ 未就绪。"""
    db_file = _full_schema_db(tmp_path, monkeypatch)
    c = sqlite3.connect(str(db_file))
    c.execute("INSERT INTO playbooks(scene,title,steps_json,source_url,"
              "source_type,market,evidence,origin,keywords_json,created_at) "
              "VALUES('s','t','[]','u','seed','both','','seed','[]','2026-01-01')")
    c.execute("ALTER TABLE source_status DROP COLUMN last_ok_at")
    c.commit()
    c.close()
    ok, detail = hr.probe_migration()
    assert ok is False
    assert "字段" in detail


# ---- 调度 / 队列探针映射 ----

def test_probe_scheduler_skipped_without_db():
    ok, _detail = hr.probe_scheduler(db_ready=False)
    assert ok is False


def test_probe_scheduler_ok(monkeypatch):
    import app.foundation as foundation

    monkeypatch.setattr(foundation, "_scheduler_probe", lambda: (
        "ok", {"enabled": True, "running": True, "heartbeat_age_s": 3.0,
               "stale_after_s": 90}))
    ok, _detail = hr.probe_scheduler(db_ready=True)
    assert ok is True


def test_probe_scheduler_stale_heartbeat(monkeypatch):
    import app.foundation as foundation

    monkeypatch.setattr(foundation, "_scheduler_probe", lambda: (
        "degraded", {"enabled": True, "running": True,
                     "heartbeat_age_s": 999.0, "stale_after_s": 90}))
    ok, _detail = hr.probe_scheduler(db_ready=True)
    assert ok is False


def test_probe_scheduler_disabled_counts_ready(monkeypatch):
    import app.foundation as foundation

    monkeypatch.setattr(foundation, "_scheduler_probe", lambda: (
        "degraded", {"enabled": False, "running": False,
                     "heartbeat_age_s": None, "stale_after_s": 90}))
    ok, _detail = hr.probe_scheduler(db_ready=True)
    assert ok is True


def test_probe_queue_skipped_without_db():
    ok, _detail = hr.probe_queue(db_ready=False)
    assert ok is False


def test_probe_queue_ok_db_fallback(monkeypatch):
    import app.foundation as foundation
    import app.task_queue as task_queue

    monkeypatch.setattr(foundation, "_queue_probe",
                        lambda: ("ok", {"mode": "db-fallback"}))
    monkeypatch.setattr(task_queue, "arq_enabled", lambda: False)
    ok, _detail = hr.probe_queue(db_ready=True)
    assert ok is True


def test_probe_queue_arq_redis_down(monkeypatch):
    import app.foundation as foundation
    import app.redis_util as redis_util
    import app.task_queue as task_queue

    monkeypatch.setattr(foundation, "_queue_probe",
                        lambda: ("ok", {"mode": "arq+redis"}))
    monkeypatch.setattr(task_queue, "arq_enabled", lambda: True)
    monkeypatch.setattr(redis_util, "redis_available", lambda: False)
    ok, _detail = hr.probe_queue(db_ready=True)
    assert ok is False


def test_probe_queue_exception(monkeypatch):
    import app.foundation as foundation

    def boom():
        raise RuntimeError("queue exploded")

    monkeypatch.setattr(foundation, "_queue_probe", boom)
    ok, _detail = hr.probe_queue(db_ready=True)
    assert ok is False


# ---- 关键配置探针 ----

def _frontend_dist(tmp_path, monkeypatch):
    """自备临时前端产物并指向 CP_FRONTEND_DIST：配置探针含前端产物
    分项，测试不得依赖本机已构建的 frontend/dist（CI 后端 job 无此
    产物）；产物缺失语义由 test_probe_config_missing_frontend 覆盖。"""
    dist = tmp_path / "dist"
    dist.mkdir(parents=True, exist_ok=True)
    (dist / "index.html").write_text("<!doctype html><html></html>",
                                     encoding="utf-8")
    monkeypatch.setenv("CP_FRONTEND_DIST", str(dist))
    return dist


def _seed_admin(db_file):
    c = sqlite3.connect(str(db_file))
    c.execute(
        "INSERT INTO users(email,username,hashed_password,is_active,"
        "is_superuser,is_verified,role,created_at) "
        "VALUES('a@x','admin','h',1,1,1,'admin','2026-01-01')")
    c.commit()
    c.close()


@sqlite_only
def test_probe_config_no_admin(tmp_path, monkeypatch):
    _full_schema_db(tmp_path, monkeypatch)
    _frontend_dist(tmp_path, monkeypatch)
    monkeypatch.setenv("JWT_SECRET", "test-secret")
    ok, detail = hr.probe_config()
    assert ok is False
    assert "管理员" in detail


@sqlite_only
def test_probe_config_ok(tmp_path, monkeypatch):
    db_file = _full_schema_db(tmp_path, monkeypatch)
    _seed_admin(db_file)
    _frontend_dist(tmp_path, monkeypatch)
    monkeypatch.setenv("JWT_SECRET", "test-secret")
    ok, _detail = hr.probe_config()
    assert ok is True


@sqlite_only
def test_probe_config_missing_frontend(tmp_path, monkeypatch):
    db_file = _full_schema_db(tmp_path, monkeypatch)
    _seed_admin(db_file)
    monkeypatch.setenv("JWT_SECRET", "test-secret")
    monkeypatch.setenv("CP_FRONTEND_DIST", str(tmp_path / "no-dist"))
    ok, detail = hr.probe_config()
    assert ok is False
    assert "前端" in detail


@sqlite_only
def test_probe_config_auth_disabled_skips_admin(tmp_path, monkeypatch):
    _full_schema_db(tmp_path, monkeypatch)
    _frontend_dist(tmp_path, monkeypatch)
    monkeypatch.setenv("AUTH_ENABLED", "0")
    monkeypatch.delenv("JWT_SECRET", raising=False)
    ok, _detail = hr.probe_config()
    assert ok is True


# ---- 端点契约 ----

def _patch_all_ok(monkeypatch):
    monkeypatch.setattr(hr, "probe_database", lambda: (True, "数据库连接正常"))
    monkeypatch.setattr(hr, "probe_migration", lambda: (True, "数据准备完成"))
    monkeypatch.setattr(hr, "probe_scheduler", lambda db_ready: (True, "后台调度运行正常"))
    monkeypatch.setattr(hr, "probe_queue", lambda db_ready: (True, "任务队列运行正常"))
    monkeypatch.setattr(hr, "probe_config", lambda: (True, "关键配置齐备"))


def test_endpoint_ready_200(monkeypatch):
    _patch_all_ok(monkeypatch)
    r = _mini_client().get("/api/health/ready")
    assert r.status_code == 200
    body = r.json()
    assert body["ready"] is True
    assert [c["key"] for c in body["checks"]] == [
        "database", "migration", "scheduler", "queue", "config"]
    assert all(c["ok"] for c in body["checks"])
    assert [c["name"] for c in body["checks"]] == [
        "数据库连通", "数据迁移与默认配置", "后台调度", "任务队列", "关键配置"]


def test_endpoint_not_ready_503(monkeypatch):
    _patch_all_ok(monkeypatch)
    monkeypatch.setattr(hr, "probe_migration",
                        lambda: (False, "数据准备尚未完成（缺少 3 张数据表）"))
    r = _mini_client().get("/api/health/ready")
    assert r.status_code == 503
    body = r.json()
    assert body["ready"] is False
    by_key = {c["key"]: c for c in body["checks"]}
    assert by_key["migration"]["ok"] is False
    assert by_key["database"]["ok"] is True
    # DB 就绪判定含迁移：迁移未完成时调度/队列探针收到 db_ready=False
    assert by_key["scheduler"]["ok"] is True  # 本例探针被 patch 为恒 ok


@sqlite_only
def test_endpoint_db_down_skips_scheduler_queue(tmp_path, monkeypatch):
    """真实探针链：DB 文件缺失 → database/migration/config 失败，
    调度/队列标等待 DB，整体 503 且响应无异常原文/路径。"""
    monkeypatch.setenv("COMMERCEPILOT_DB_PATH", str(tmp_path / "gone.db"))
    _frontend_dist(tmp_path, monkeypatch)
    monkeypatch.setenv("JWT_SECRET", "test-secret")
    r = _mini_client().get("/api/health/ready")
    assert r.status_code == 503
    body = r.json()
    assert body["ready"] is False
    by_key = {c["key"]: c for c in body["checks"]}
    assert by_key["database"]["ok"] is False
    assert by_key["migration"]["ok"] is False
    assert by_key["scheduler"]["ok"] is False
    assert by_key["queue"]["ok"] is False
    assert "Traceback" not in r.text
    assert str(tmp_path) not in r.text
    assert "sqlite" not in r.text.lower()


@sqlite_only
def test_endpoint_real_probes_ready(tmp_path, monkeypatch):
    """真实探针全链：完整 schema+播种+管理员，调度/队列 patch 为 ok
    （mini-app 无 startup 调度器）→ 200。"""
    db_file = _full_schema_db(tmp_path, monkeypatch)
    _seed_admin(db_file)
    c = sqlite3.connect(str(db_file))
    c.execute("INSERT INTO playbooks(scene,title,steps_json,source_url,"
              "source_type,market,evidence,origin,keywords_json,created_at) "
              "VALUES('s','t','[]','u','seed','both','','seed','[]','2026-01-01')")
    c.commit()
    c.close()
    _frontend_dist(tmp_path, monkeypatch)
    monkeypatch.setenv("JWT_SECRET", "test-secret")
    monkeypatch.setattr(hr, "probe_scheduler", lambda db_ready: (True, "后台调度运行正常"))
    monkeypatch.setattr(hr, "probe_queue", lambda db_ready: (True, "任务队列运行正常"))
    r = _mini_client().get("/api/health/ready")
    assert r.status_code == 200, r.text
    assert r.json()["ready"] is True


def test_main_app_integration_logged_in(client):
    """router 挂到主 app 后，登录态可达且全分项通过（startup 已完成
    迁移/播种/调度）。未登录公开访问依赖协调者把路径加入
    auth.PUBLIC_EXACT，合并后由试用栈验证覆盖。"""
    from app.main import app

    if not any(getattr(r, "path", "") == "/api/health/ready" for r in app.routes):
        app.include_router(hr.router)
    r = client.get("/api/health/ready")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ready"] is True, body


# ---- PG 模式探针（enterprise-pg-demock） ----

@pytest.mark.skipif(
    not (os.environ.get("CP_TEST_DATABASE_URL") or os.environ.get("DATABASE_URL")),
    reason="仅 PG 模式")
def test_pg_probes_ok(client):
    ok, detail = hr.probe_database()
    assert ok, detail
    ok, detail = hr.probe_migration()
    assert ok, detail
