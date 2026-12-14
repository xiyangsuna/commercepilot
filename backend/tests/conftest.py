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
    # 限流在测试中关闭（登录限流会误伤夹具批量登录；限流专项测试显式开启）
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "0")
    # 测试期禁用自动化调度任务（后台重写 DB 与请求并发争用会引发间歇 401/锁竞争）；
    # 自动化逻辑本身由 test_automation 直调 run_once 覆盖，foundation 心跳/备份任务不受影响。
    monkeypatch.setenv("AUTOMATION_ENABLED", "0")
    try:
        from app.platform_router import reset_rate_limits
        reset_rate_limits()
    except Exception:
        pass
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    # 配置类 env 全量清场：防个别测试用 os.environ 直写泄漏到后续测试（配置状态中心类断言）
    for _k in ("SORFTIME_KEY", "SORFTIME_ACCOUNT_SK", "SHOPME_API_KEY", "TAOBAO_APP_KEY",
               "TAOBAO_APP_SECRET", "TAOBAO_ADZONE_ID", "JD_APP_KEY", "JD_APP_SECRET",
               "PDD_CLIENT_ID", "PDD_CLIENT_SECRET", "PDD_PID", "DINGTALK_WEBHOOK_URL",
               "DINGTALK_SECRET", "FEISHU_WEBHOOK_URL", "WECOM_WEBHOOK_URL", "AMAP_MAPS_API_KEY",
               "CN_ECOMMERCE_MCP_URL", "ZOODATA_MCP_URL", "DEEPSEEK_API_KEY", "DASHSCOPE_API_KEY",
               "LLM_API_KEY", "MUSE_BRIDGE"):
        monkeypatch.delenv(_k, raising=False)
    # 前端产物：就绪门禁与主 app 外壳依赖 frontend/dist/index.html；
    # CI 后端 job 不构建前端，测试自备临时 dist 指向 CP_FRONTEND_DIST，
    # 不依赖本机已构建的真实 dist（缺失语义由 test_health_ready 专项覆盖）
    dist = tmp_path / "frontend_dist"
    dist.mkdir(parents=True, exist_ok=True)
    (dist / "index.html").write_text(
        "<!doctype html><html><head><title>CommercePilot</title></head>"
        "<body><div id=\"root\"></div></body></html>", encoding="utf-8")
    (dist / "admin.html").write_text(
        "<!doctype html><html><head><title>CommercePilot Admin</title></head>"
        "<body><div id=\"root\"></div></body></html>", encoding="utf-8")
    monkeypatch.setenv("CP_FRONTEND_DIST", str(dist))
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


@pytest.fixture(autouse=True)
def _connector_state_isolation():
    """连接器注册表/调度适配器为进程级缓存：每测前后重置注入的 http
    client、SMTP 工厂与实例缓存，防跨测试污染（配置粘性/http 残留
    会让 needs_config 断言误判为 attempted/error）。"""
    from app.connectors import notify_dispatch, registry

    registry.set_http_client(None)
    registry.reset_registry()
    notify_dispatch.set_http_client(None)
    notify_dispatch.set_smtp_factory(None)
    yield
    registry.set_http_client(None)
    registry.reset_registry()
    notify_dispatch.set_http_client(None)
    notify_dispatch.set_smtp_factory(None)


@pytest.fixture(autouse=True)
def _skills_dir_isolation():
    """技能注册表落盘于 backend/skills（非 tmp DB）：测试新增技能后还原，防跨测试污染。"""
    import shutil
    skills_dir = BACKEND / "skills"
    before = {p.name for p in skills_dir.iterdir()} if skills_dir.exists() else set()
    yield
    if skills_dir.exists():
        for p in skills_dir.iterdir():
            if p.name not in before:
                shutil.rmtree(p, ignore_errors=True) if p.is_dir() else p.unlink(missing_ok=True)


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
