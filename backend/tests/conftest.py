import os, sys
from pathlib import Path
import pytest

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

ADMIN_USER = "admin"
ADMIN_PASS = "test-admin-password"
OPERATOR_USER = "operator1"
OPERATOR_PASS = "test-operator-password"


def _base_env(tmp_path, monkeypatch):
    monkeypatch.setenv("COMMERCEPILOT_DB_PATH", str(tmp_path/"test.db"))
    monkeypatch.setenv("COMMERCEPILOT_CHECKPOINT_PATH", str(tmp_path/"ckpt.db"))
    monkeypatch.setenv("COMMERCEPILOT_BACKUP_DIR", str(tmp_path/"backups"))
    monkeypatch.setenv("LOG_DIR", str(tmp_path/"logs"))
    monkeypatch.setenv("ADMIN_USERNAME", ADMIN_USER)
    monkeypatch.setenv("ADMIN_PASSWORD", ADMIN_PASS)
    # 定时备份在测试中关闭（手动/演练路径显式触发，避免守护线程干扰断言）
    monkeypatch.setenv("BACKUP_ENABLED", "0")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    # v0.2：测试全离线——真实源默认禁用（回退演示），真实路径由各测试 monkeypatch 注入假源
    monkeypatch.setenv("SHOPME_OFFLINE", "1")
    monkeypatch.delenv("SHOPME_API_KEY", raising=False)
    monkeypatch.delenv("SORFTIME_KEY", raising=False)
    monkeypatch.delenv("SORFTIME_ACCOUNT_SK", raising=False)
    from app import db
    from app.agents import graph, pipeline_graph
    graph.reset_graph()
    pipeline_graph.reset_pipeline_graph()
    db.init_db()
    from app.services.knowledge import load_seed_playbooks
    load_seed_playbooks()
    from app.services.support import seed_tickets
    seed_tickets()


def _login(c, username, password):
    r = c.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, f"测试登录失败: {r.text}"
    return r


@pytest.fixture()
def client(tmp_path, monkeypatch):
    """默认已以 admin 登录的客户端（企业级底座：既有测试无需逐个适配）。"""
    _base_env(tmp_path, monkeypatch)
    from app.agents import graph, pipeline_graph
    from fastapi.testclient import TestClient
    from app.main import app
    with TestClient(app) as c:
        _login(c, ADMIN_USER, ADMIN_PASS)
        yield c
    graph.reset_graph()
    pipeline_graph.reset_pipeline_graph()


@pytest.fixture()
def anon_client(tmp_path, monkeypatch):
    """未登录客户端（验证 401 与公开端点）。"""
    _base_env(tmp_path, monkeypatch)
    from app.agents import graph, pipeline_graph
    from fastapi.testclient import TestClient
    from app.main import app
    with TestClient(app) as c:
        yield c
    graph.reset_graph()
    pipeline_graph.reset_pipeline_graph()


@pytest.fixture()
def operator_client(tmp_path, monkeypatch):
    """operator 角色客户端（验证权限边界）。"""
    _base_env(tmp_path, monkeypatch)
    from app.agents import graph, pipeline_graph
    from fastapi.testclient import TestClient
    from app.main import app
    with TestClient(app) as c:
        _login(c, ADMIN_USER, ADMIN_PASS)
        r = c.post("/api/auth/users", json={
            "username": OPERATOR_USER, "password": OPERATOR_PASS, "role": "operator"})
        assert r.status_code == 200, r.text
        c.post("/api/auth/logout")
        _login(c, OPERATOR_USER, OPERATOR_PASS)
        yield c
    graph.reset_graph()
    pipeline_graph.reset_pipeline_graph()
