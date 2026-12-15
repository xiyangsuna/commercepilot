"""本地运行包测试（Mac 一键启动口径）：

- backend/.env 加载（不覆盖进程 env）；
- 桥接基址别名 MUSE_BRIDGE_BASE_URL / MUSE_BRIDGE_SOURCE_URL 与 /v1 补齐；
- 远端源头不可达 → BridgeSourceUnreachable（回退规则模式明示），
  本机源头不可达 → 文件队列兜底（既有 test_bridge_source 覆盖）；
- 单端口静态托管（CP_SERVE_FRONTEND）：就绪出外壳、未就绪占位页、
  /assets 强缓存、/admin.html、SPA 回退、/api 未知路径 JSON 404；
- CP_SEED_DEMO / CP_WARMUP 开关与预热摘要。
"""
import os

import httpx
import pytest
from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.testclient import TestClient

from app import config
from app.agents import muse_bridge
from app.config import set_current_actor


# ---------------------------------------------------------------- .env 加载

def test_load_env_file_injects_without_override(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text(
        "# 注释行\n"
        "CP_TEST_ALPHA=from-file\n"
        "CP_TEST_BETA='quoted value'\n"
        'CP_TEST_GAMMA="dq"\n'
        "CP_TEST_EXISTING=file-value\n"
        "无等号行\n"
        "\n", encoding="utf-8")
    monkeypatch.setenv("CP_TEST_EXISTING", "process-value")
    monkeypatch.delenv("CP_TEST_ALPHA", raising=False)
    n = config.load_env_file(env)
    assert n == 3
    assert os.environ["CP_TEST_ALPHA"] == "from-file"
    assert os.environ["CP_TEST_BETA"] == "quoted value"
    assert os.environ["CP_TEST_GAMMA"] == "dq"
    assert os.environ["CP_TEST_EXISTING"] == "process-value"
    for k in ("CP_TEST_ALPHA", "CP_TEST_BETA", "CP_TEST_GAMMA"):
        monkeypatch.delenv(k, raising=False)


def test_load_env_file_missing_returns_zero(tmp_path):
    assert config.load_env_file(tmp_path / "nope.env") == 0


# ---------------------------------------------------------------- 桥接基址别名

def test_bridge_base_url_alias_priority(monkeypatch):
    monkeypatch.delenv("MUSE_BRIDGE_BASE_URL", raising=False)
    monkeypatch.delenv("MUSE_BRIDGE_SOURCE_URL", raising=False)
    assert config.bridge_base_url() == "http://127.0.0.1:8791/v1"
    monkeypatch.setenv("MUSE_BRIDGE_SOURCE_URL", "https://t.example.com")
    assert config.bridge_base_url() == "https://t.example.com/v1"
    monkeypatch.setenv("MUSE_BRIDGE_BASE_URL", "https://b.example.com/v1/")
    assert config.bridge_base_url() == "https://b.example.com/v1"
    assert muse_bridge.source_base_url() == "https://b.example.com/v1"


def test_bridge_queue_fallback_allowed_logic(monkeypatch):
    monkeypatch.delenv("MUSE_BRIDGE_QUEUE_FALLBACK", raising=False)
    monkeypatch.setenv("MUSE_BRIDGE_BASE_URL", "http://127.0.0.1:8791/v1")
    assert config.bridge_queue_fallback_allowed() is True
    monkeypatch.setenv("MUSE_BRIDGE_BASE_URL", "https://tunnel.example.com/v1")
    assert config.bridge_queue_fallback_allowed() is False
    monkeypatch.setenv("MUSE_BRIDGE_QUEUE_FALLBACK", "1")
    assert config.bridge_queue_fallback_allowed() is True
    monkeypatch.setenv("MUSE_BRIDGE_BASE_URL", "http://127.0.0.1:8791/v1")
    monkeypatch.setenv("MUSE_BRIDGE_QUEUE_FALLBACK", "0")
    assert config.bridge_queue_fallback_allowed() is False


# ---------------------------------------------------------------- 远端源头不可达

@pytest.fixture()
def remote_bridge_env(monkeypatch, tmp_path):
    monkeypatch.setenv("MUSE_BRIDGE", "1")
    monkeypatch.setenv("MUSE_BRIDGE_DIR", str(tmp_path / "bridge"))
    monkeypatch.setenv("MUSE_BRIDGE_SOURCE_TOKEN", "test-token-123")
    monkeypatch.setenv("MUSE_BRIDGE_BASE_URL",
                       "https://bridge-tunnel.example.com/v1")
    monkeypatch.delenv("MUSE_BRIDGE_SOURCE_URL", raising=False)
    monkeypatch.delenv("MUSE_BRIDGE_QUEUE_FALLBACK", raising=False)
    monkeypatch.setenv("MUSE_BRIDGE_OWNER", "sang")
    muse_bridge._SOURCE_STATUS_CACHE.update({"ts": 0.0, "value": None})
    yield
    muse_bridge._SOURCE_STATUS_CACHE.update({"ts": 0.0, "value": None})
    set_current_actor(None)


def _down_transport():
    def handler(request):
        raise httpx.ConnectError("connection refused", request=request)
    return httpx.MockTransport(handler)


def test_remote_source_unreachable_raises_rule_fallback(remote_bridge_env):
    set_current_actor({"username": "sang", "role": "owner"})
    with pytest.raises(muse_bridge.BridgeSourceUnreachable) as e:
        muse_bridge.submit_preferred(
            [{"role": "user", "content": "hi"}],
            transport=_down_transport(), poll_s=0.05)
    assert "桥接源头不可达" in str(e.value)
    assert "已回退规则模式" in str(e.value)
    # 不入队：远端不可达时本地队列没有工作者，禁止长等
    assert muse_bridge.pending_requests() == []


def test_remote_source_status_fallback_notice(remote_bridge_env):
    st = muse_bridge.source_status(force=True, transport=_down_transport())
    assert st["healthy"] is False
    assert st["fallback_notice"] == "桥接源头不可达，已回退规则模式"
    assert "test-token-123" not in str(st)


def test_llm_client_maps_unreachable_to_unavailable(remote_bridge_env,
                                                    monkeypatch):
    from app.agents import llm_client
    monkeypatch.setattr(
        muse_bridge, "submit_preferred",
        lambda *a, **kw: (_ for _ in ()).throw(
            muse_bridge.BridgeSourceUnreachable(
                "桥接源头不可达（https://bridge-tunnel.example.com/v1），"
                "已回退规则模式")))
    client = llm_client.LLMClient(config.llm_config())
    with pytest.raises(llm_client.LLMUnavailable) as e:
        client._call_bridge(
            {"litellm_model": "muse_bridge/muse-spark-1.3-bridge"},
            [{"role": "user", "content": "hi"}], None, None)
    assert "已回退规则模式" in str(e.value)


# ---------------------------------------------------------------- 本地开关

def test_seed_and_warmup_flags(monkeypatch):
    monkeypatch.delenv("CP_SEED_DEMO", raising=False)
    monkeypatch.delenv("CP_WARMUP", raising=False)
    assert config.seed_demo_enabled() is True
    assert config.warmup_enabled() is False
    monkeypatch.setenv("CP_SEED_DEMO", "0")
    monkeypatch.setenv("CP_WARMUP", "1")
    assert config.seed_demo_enabled() is False
    assert config.warmup_enabled() is True


def test_seed_tickets_respects_demo_gate(monkeypatch):
    from app import db
    from app.services import support
    monkeypatch.setenv("CP_SEED_DEMO", "0")
    before = db.ticket_count()
    support.seed_tickets()
    assert db.ticket_count() == before


def test_warmup_hotspots_summary(monkeypatch):
    from app import warmup
    from app.services import hotspots, watchlist
    monkeypatch.setattr(hotspots, "top_hotspots",
                        lambda market, limit: {"items": [{"id": "h1"}]})
    monkeypatch.setattr(watchlist, "rank_hotspots",
                        lambda hs, limit=8: {"items": [{"id": "h1"}]})
    s = warmup.warmup_hotspots()
    assert s == {"hotspots": 1, "ranked": 1, "error": ""}

    def boom(market, limit):
        raise RuntimeError("source down")
    monkeypatch.setattr(hotspots, "top_hotspots", boom)
    s = warmup.warmup_hotspots()
    assert s["hotspots"] == 0 and "source down" in s["error"]


# ---------------------------------------------------------------- 单端口托管

def _local_app(tmp_path, monkeypatch, ready=True, enabled=True):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text(
        "<!doctype html><html><head><title>ops</title></head>"
        "<body>OPS-SHELL</body></html>", encoding="utf-8")
    (dist / "admin.html").write_text(
        "<!doctype html><html><body>ADMIN-SHELL</body></html>",
        encoding="utf-8")
    (dist / "assets" / "main-abc.js").write_text(
        "console.log(1)", encoding="utf-8")
    monkeypatch.setenv("CP_FRONTEND_DIST", str(dist))
    if enabled:
        monkeypatch.setenv("CP_SERVE_FRONTEND", "1")
    else:
        monkeypatch.delenv("CP_SERVE_FRONTEND", raising=False)
    from app import local_frontend
    local_frontend._READY_CACHE.update({"ts": 0.0, "ready": False})
    app = FastAPI()

    def shell(request):
        return HTMLResponse("<html><body>OPS-SHELL</body></html>")

    registered = local_frontend.register_local_frontend(
        app, shell, readiness_fn=lambda: {"ready": ready})
    return app, registered


def test_local_frontend_ready_serves_shell(tmp_path, monkeypatch):
    app, registered = _local_app(tmp_path, monkeypatch, ready=True)
    assert registered is True
    c = TestClient(app)
    r = c.get("/")
    assert r.status_code == 200 and "OPS-SHELL" in r.text
    r = c.get("/admin.html")
    assert r.status_code == 200 and "ADMIN-SHELL" in r.text
    assert r.headers.get("cache-control") == "no-cache"
    r = c.get("/assets/main-abc.js")
    assert r.status_code == 200
    assert "immutable" in r.headers.get("cache-control", "")
    # SPA 回退：非 api 深链回外壳
    r = c.get("/some/deep/path")
    assert r.status_code == 200 and "OPS-SHELL" in r.text
    # /api 未知路径仍是 JSON 404，不被回退吞掉
    r = c.get("/api/nope")
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "not_found"


def test_local_frontend_not_ready_placeholder(tmp_path, monkeypatch):
    app, _ = _local_app(tmp_path, monkeypatch, ready=False)
    c = TestClient(app)
    r = c.get("/")
    assert r.status_code == 503
    assert "系统启动中" in r.text
    r = c.get("/admin.html")
    assert r.status_code == 503 and "系统启动中" in r.text


def test_local_frontend_disabled_registers_nothing(tmp_path, monkeypatch):
    app, registered = _local_app(tmp_path, monkeypatch, enabled=False)
    assert registered is False
    c = TestClient(app)
    assert c.get("/").status_code == 404


def test_frontend_dist_dir_default(monkeypatch):
    from app import local_frontend
    monkeypatch.delenv("CP_FRONTEND_DIST", raising=False)
    d = local_frontend.frontend_dist_dir()
    assert d.name == "dist" and d.parent.name == "frontend"


@pytest.fixture()
def runtime_env(tmp_path, monkeypatch):
    for name in ("CP_RUNTIME_MODE", "CP_ENV_FILE", "DATABASE_URL", "REDIS_URL",
                 "ADMIN_USERNAME", "QODER_USE_LOCAL_LOGIN"):
        monkeypatch.setenv(name, os.environ.get(name, ""))
        monkeypatch.delenv(name)
    monkeypatch.setenv("CP_PROFILE", "test")
    monkeypatch.setattr(config, "BACKEND_DIR", tmp_path)
    (tmp_path / ".env").write_text(
        "DATABASE_URL=postgresql://local-file/database\n"
        "REDIS_URL=redis://local-file/0\n"
        "ADMIN_USERNAME=local-admin\n"
        "QODER_USE_LOCAL_LOGIN=1\n", encoding="utf-8")
    return tmp_path


@pytest.mark.parametrize("mode", ["server", "production", "prod"])
def test_server_or_production_skips_implicit_local_env(runtime_env, monkeypatch, mode):
    if mode == "server":
        monkeypatch.setenv("CP_RUNTIME_MODE", "server")
    else:
        monkeypatch.setenv("CP_PROFILE", mode)
    assert config.load_env_file() == 0
    assert "DATABASE_URL" not in os.environ
    assert "QODER_USE_LOCAL_LOGIN" not in os.environ


@pytest.mark.parametrize("mode", [None, "local"])
def test_legacy_and_local_modes_load_local_env(runtime_env, monkeypatch, mode):
    if mode is not None:
        monkeypatch.setenv("CP_RUNTIME_MODE", mode)
        monkeypatch.setenv("CP_PROFILE", "production")
    assert config.load_env_file() == 4
    assert os.environ["ADMIN_USERNAME"] == "local-admin"


def test_server_explicit_env_file_and_process_priority(runtime_env, monkeypatch):
    import run as launcher
    env_file = runtime_env / "server.env"
    env_file.write_text("DATABASE_URL=postgresql://server-file/database\n"
                        "ADMIN_USERNAME=server-admin\n", encoding="utf-8")
    monkeypatch.setenv("DATABASE_URL", "postgresql://process/database")
    seen = {}
    monkeypatch.setattr(launcher.subprocess, "run", lambda *a, **k: pytest.fail("server called Docker"))
    monkeypatch.setattr(launcher.uvicorn, "run", lambda *a, **k: seen.update(k))
    launcher.main(["--mode", "server", "--env-file", str(env_file), "--port", "8100"])
    assert os.environ["DATABASE_URL"] == "postgresql://process/database"
    assert os.environ["ADMIN_USERNAME"] == "server-admin"
    assert "QODER_USE_LOCAL_LOGIN" not in os.environ
    assert seen["port"] == 8100


def test_server_uses_cp_env_file(runtime_env, monkeypatch):
    import run as launcher
    env_file = runtime_env / "server.env"
    env_file.write_text("ADMIN_USERNAME=server-admin\n", encoding="utf-8")
    monkeypatch.setenv("CP_ENV_FILE", str(env_file))
    monkeypatch.setattr(launcher.subprocess, "run", lambda *a, **k: pytest.fail("server called Docker"))
    monkeypatch.setattr(launcher.uvicorn, "run", lambda *a, **k: None)
    launcher.main(["--mode", "server"])
    assert os.environ["ADMIN_USERNAME"] == "server-admin"
    assert "DATABASE_URL" not in os.environ


def test_default_server_never_starts_docker(runtime_env, monkeypatch):
    import run as launcher
    monkeypatch.setattr(launcher.subprocess, "run", lambda *a, **k: pytest.fail("server called Docker"))
    monkeypatch.setattr(launcher.uvicorn, "run", lambda *a, **k: None)
    launcher.main([])
    assert os.environ["CP_RUNTIME_MODE"] == "server"
    assert "DATABASE_URL" not in os.environ


def _local_compose():
    return {"services": {
        "postgres": {"environment": {
            "POSTGRES_USER": "shop", "POSTGRES_PASSWORD": "p@ss:/word",
            "POSTGRES_DB": "shop db"},
            "ports": [{"target": 5432, "published": "15432"}]},
        "redis": {"environment": {"REDIS_PASSWORD": "redis@:/pass"},
                  "ports": [{"target": 6379, "published": "16379"}]},
    }}


def test_local_urls_encode_credentials_and_use_host_ports():
    import run as launcher
    urls = launcher.local_database_urls(_local_compose())
    assert urls["DATABASE_URL"] == "postgresql://shop:p%40ss%3A%2Fword@127.0.0.1:15432/shop%20db"
    assert urls["REDIS_URL"] == "redis://:redis%40%3A%2Fpass@127.0.0.1:16379/0"


def test_local_starts_only_middleware_before_backend(runtime_env, monkeypatch):
    import json
    from types import SimpleNamespace
    import run as launcher
    calls = []
    def docker(command, **kwargs):
        calls.append(command)
        assert kwargs["check"] is True
        assert "docker-compose.local.yml" in command[command.index("-f") + 1]
        return SimpleNamespace(stdout=json.dumps(_local_compose()))
    def start_backend(*args, **kwargs):
        assert len(calls) == 2
        assert calls[-1][-2:] == ["postgres", "redis"]
        assert "--wait" in calls[-1]
        assert os.environ["DATABASE_URL"] == launcher.local_database_urls(_local_compose())["DATABASE_URL"]
        assert os.environ["REDIS_URL"] == launcher.local_database_urls(_local_compose())["REDIS_URL"]
    monkeypatch.setattr(launcher.subprocess, "run", docker)
    monkeypatch.setattr(launcher.uvicorn, "run", start_backend)
    launcher.main(["--mode", "local"])
    assert os.environ["QODER_USE_LOCAL_LOGIN"] == "1"


def test_local_explicit_process_urls_take_precedence(runtime_env, monkeypatch):
    import json
    from types import SimpleNamespace
    import run as launcher
    monkeypatch.setenv("DATABASE_URL", "postgresql://explicit/database")
    monkeypatch.setenv("REDIS_URL", "redis://explicit/0")
    monkeypatch.setattr(launcher.subprocess, "run", lambda *a, **k: SimpleNamespace(stdout=json.dumps(_local_compose())))
    monkeypatch.setattr(launcher.uvicorn, "run", lambda *a, **k: None)
    launcher.main(["--mode", "local"])
    assert os.environ["DATABASE_URL"] == "postgresql://explicit/database"
    assert os.environ["REDIS_URL"] == "redis://explicit/0"


def test_local_docker_failure_does_not_launch_backend(runtime_env, monkeypatch, capsys):
    import run as launcher
    def fail(command, **kwargs):
        raise launcher.subprocess.CalledProcessError(1, command, stderr="secret-password")
    monkeypatch.setattr(launcher.subprocess, "run", fail)
    monkeypatch.setattr(launcher.uvicorn, "run", lambda *a, **k: pytest.fail("backend launched before Docker readiness"))
    with pytest.raises(SystemExit) as exc:
        launcher.main(["--mode", "local"])
    assert exc.value.code == 1
    assert "secret-password" not in capsys.readouterr().err


def test_unknown_runtime_mode_rejected(runtime_env, monkeypatch):
    import run as launcher
    monkeypatch.setenv("CP_RUNTIME_MODE", "unknown")
    with pytest.raises(SystemExit) as exc:
        launcher.main([])
    assert exc.value.code == 2


def test_explicit_runtime_mode_overrides_env(runtime_env, monkeypatch):
    import run as launcher
    monkeypatch.setenv("CP_RUNTIME_MODE", "local")
    monkeypatch.setattr(launcher.subprocess, "run", lambda *a, **k: pytest.fail("server called Docker"))
    monkeypatch.setattr(launcher.uvicorn, "run", lambda *a, **k: None)
    launcher.main(["--mode", "server"])
    assert os.environ["CP_RUNTIME_MODE"] == "server"


def test_missing_explicit_env_file_rejected(runtime_env):
    import run as launcher
    with pytest.raises(SystemExit) as exc:
        launcher.main(["--mode", "server", "--env-file", str(runtime_env / "missing.env")])
    assert exc.value.code == 2


def test_local_empty_process_url_rejected(runtime_env, monkeypatch):
    import run as launcher
    monkeypatch.setenv("DATABASE_URL", "")
    with pytest.raises(SystemExit) as exc:
        launcher.main(["--mode", "local"])
    assert exc.value.code == 2
