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
    # 同步软等拉满 30s：产品口径是「短等→202 轮询」，多数用例按同步完成
    # 断言；CI/覆盖率下执行变慢时 8s 默认软等会批量返回 202 误伤
    monkeypatch.setenv("SYNC_JOB_WAIT_SECONDS", "30")
    # 测试期禁用自动化调度任务（后台重写 DB 与请求并发争用会引发间歇 401/锁竞争）；
    # 自动化逻辑本身由 test_automation 直调 run_once 覆盖，foundation 心跳/备份任务不受影响。
    monkeypatch.setenv("AUTOMATION_ENABLED", "0")
    # E1 观测轮询线程在测试中关闭（后台消费与每测 TRUNCATE/DROP 隔离
    # 并发会引发 DDL 竞态/死锁；观测逻辑由 test_observability_adapter
    # 直调 consume/panel 覆盖，轮询本身已在试用栈实测）；
    # 专项测试显式开启时自行 monkeypatch 覆盖。
    monkeypatch.setenv("CP_OBS_POLLER", "0")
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
               "LLM_API_KEY", "MUSE_BRIDGE", "QODER_PERSONAL_ACCESS_TOKEN",
               "QODER_USE_LOCAL_LOGIN", "CP_MODEL_LOOP", "QODER_CLI_PATH"):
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
    _stop_background()
    graph.reset_graph()
    pipeline_graph.reset_pipeline_graph()
    db.init_db()
    from app.services.knowledge import load_seed_playbooks
    load_seed_playbooks()
    from app.services.support import seed_tickets
    seed_tickets()


# pytest-xdist 并行时每 worker 独立 schema（worker id 由 xdist 注入），
# 串行时保持 cp_test_main 不变
_PG_TEST_SCHEMA = "cp_test_" + os.environ.get("PYTEST_XDIST_WORKER", "main")
_pg_admin_conn = None


def _pg_base_url():
    return (os.environ.get("CP_TEST_DATABASE_URL", "").strip()
            or os.environ.get("DATABASE_URL", "").strip())


@pytest.fixture(scope="session", autouse=True)
def _pg_session_schema():
    """PG 测试模式：会话级建一次测试 schema（结构全量），每测只清数据。

    per-test 独立 schema 需重跑全部 DDL（实测慢一个量级）；改为单 schema
    + 每测 TRUNCATE，与 SQLite「每测空库」语义等价（表结构常驻、数据隔离）。
    """
    base = _pg_base_url()
    if not base:
        yield
        return
    import psycopg
    global _pg_admin_conn
    _pg_admin_conn = psycopg.connect(base, autocommit=True)
    # 隔离 DDL 快速失败：锁等待超 15s 直接报错定位，不再静默拖慢整轮
    _pg_admin_conn.execute("SET lock_timeout = '15s'")
    _pg_admin_conn.execute("SET statement_timeout = '120s'")
    _pg_admin_conn.execute(f'DROP SCHEMA IF EXISTS "{_PG_TEST_SCHEMA}" CASCADE')
    _pg_admin_conn.execute(f'CREATE SCHEMA "{_PG_TEST_SCHEMA}"')
    sep = "&" if "?" in base else "?"
    url = base + sep + f"options=-c%20search_path%3D{_PG_TEST_SCHEMA}"
    old = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = url
    from app import db as _db
    _db.init_db()
    # 懒建表预建（2026-12-15）：search_path 含 public（pgvector 需要），
    # 若懒表只存在于 public，测试读路径会穿透到 public 的真实数据
    # （analysis_chain_runs/loop_runs 曾因此污染隔离）。会话级在测试
    # schema 内预建全部懒表，隔离时只清数据不删结构。
    try:
        from app.agents.analysis_chain import ensure_chain_schema
        from app.agents.loop_engine import ensure_loop_schema
        from app import agent_run_store as _ars
        ensure_chain_schema()
        ensure_loop_schema()
        _ars.ensure_schema()
    except Exception:
        pass
    yield
    try:
        _db.close_pools()
    except Exception:
        pass
    if old is None:
        os.environ.pop("DATABASE_URL", None)
    else:
        os.environ["DATABASE_URL"] = old
    try:
        _pg_admin_conn.execute(f'DROP SCHEMA "{_PG_TEST_SCHEMA}" CASCADE')
        _pg_admin_conn.close()
    except Exception:
        pass


@pytest.fixture(autouse=True)
def _default_engine_isolation(monkeypatch):
    """P1 验收后产品默认引擎=codex；存量用例按 model_loop 语义编写，
    测试期固定回退引擎，避免普通入口任务被 codex 分发异步污染断言。
    codex 内核专项用例用 monkeypatch 显式覆盖 env 验证默认/回退。"""
    monkeypatch.setenv("CP_DEFAULT_ENGINE", "model_loop")
    yield


@pytest.fixture(autouse=True)
def _pg_isolation():
    """PG 测试模式：每测前 TRUNCATE 全部表（RESTART IDENTITY），数据隔离。"""
    if not _pg_base_url():
        yield
        return
    admin = _pg_admin_conn
    rows = admin.execute(
        "SELECT tablename FROM pg_tables WHERE schemaname = %s",
        (_PG_TEST_SCHEMA,)).fetchall()
    # apscheduler_jobs 是进程级调度基础设施（调度器进程内单例），不清
    tables = [r[0] for r in rows if r[0] != "apscheduler_jobs"]
    # 非核心表（模块懒建表）直接 DROP：与 SQLite「每测空库」语义等价——
    # 模块就绪态（orders 表不存在→未就绪）等依赖表存在性的逻辑须从零开始；
    # 代次递增后 schema_once/ensure 会按需重建。核心表只清数据保结构。
    from app import db as _dbmod
    keep = set(_dbmod._CORE_TABLES) | {
        "apscheduler_jobs", "checkpoints", "checkpoint_writes",
        "checkpoint_blobs", "checkpoint_migrations", "knowledge_vectors",
        # 懒建表：只清数据保结构，避免删表后读路径穿透 public 真实数据
        "analysis_chain_runs", "analysis_stages", "loop_runs",
        "agent_run_events", "agent_outbox", "tool_executions",
        "agent_approvals", "agent_checkpoints", "agent_messages",
        "agent_evidence"}
    drop = [t for t in tables if t not in keep]
    keep_tables = [t for t in tables if t in keep]
    if drop:
        admin.execute(
            "DROP TABLE IF EXISTS " + ", ".join(
                f'"{_PG_TEST_SCHEMA}"."{t}"' for t in drop) + " CASCADE")
    if keep_tables:
        admin.execute(
            "TRUNCATE TABLE " + ", ".join(
                f'"{_PG_TEST_SCHEMA}"."{t}"' for t in keep_tables)
            + " RESTART IDENTITY CASCADE")
    # 清空后递增 schema 代次：模块懒建表/种子（schema_once）与内存缓存按
    # 代次失效重跑，与 SQLite 换库语义一致
    try:
        from app import db as _db
        _db.bump_schema_generation()
    except Exception:
        pass
    yield
    # thread_conn 已改为借连接代理（不跨语句持有连接），无需回收；
    # 连接池与 saver 池跨测复用（每测关池会与后台线程竞态）。


@pytest.fixture(autouse=True)
def _tool_registry_isolation():
    """工具注册表为进程级 dict：个别测试 register_tool 注入探针工具
    后不注销会污染后续工具盘点断言（50 工具口径）。先触发全量
    注册建立基线（动态注册 import 即注册、移除后不会自恢复），
    每测后恢复基线：移除本测新增、补回被移除的基线工具。"""
    from app import tools_robust
    from app.tool_health import all_registered_tools
    all_registered_tools()
    baseline = dict(tools_robust.ROBUST_TOOLS)
    yield
    for name in set(tools_robust.ROBUST_TOOLS) - set(baseline):
        tools_robust.ROBUST_TOOLS.pop(name, None)
    for name, spec in baseline.items():
        tools_robust.ROBUST_TOOLS.setdefault(name, spec)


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


def _stop_background():
    """测试收尾停调度器：心跳线程不得跨测试写新库（setup 锁竞争根因）。

    PG 模式库身份恒定、心跳只写核心表（隔离 TRUNCATE 与之短暂互斥，
    lock_timeout 兜底），停/启调度器每测重建 jobstore 引擎成本更高，
    故 PG 保持常驻（与企业级分片全绿时的行为一致）；SQLite 每测换库，
    必须停，防止旧调度器写新 tmp 库。
    """
    try:
        from app.config import is_postgres
        if is_postgres():
            return
        from app.foundation import stop_foundation
        stop_foundation(wait=True)
    except Exception:
        pass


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
    _stop_background()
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
    _stop_background()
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
    _stop_background()
    graph.reset_graph()
    pipeline_graph.reset_pipeline_graph()
