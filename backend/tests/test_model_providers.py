"""deep2-models L 线测试：预设完整性/脱敏/存储/探活分类/场景路由/成本归集。

全部离线：探活走 httpx.MockTransport，不打真实平台。
"""
import json
import os
import stat

import httpx
import pytest

from app.agents import model_providers as mp

REQUIRED_IDS = {
    "openai", "anthropic", "gemini", "vertex_ai", "azure_openai", "bedrock",
    "deepseek", "dashscope", "moonshot", "zhipu", "volcengine_ark",
    "qianfan", "hunyuan", "minimax", "stepfun", "siliconflow", "openrouter",
    "groq", "together", "fireworks", "ollama", "lmstudio", "vllm",
    "custom", "muse_bridge", "qoder",
}


@pytest.fixture(autouse=True)
def isolated_store(tmp_path, monkeypatch):
    monkeypatch.setenv("MODEL_PROVIDERS_DIR", str(tmp_path))
    for var in ("OPENAI_API_KEY", "DEEPSEEK_API_KEY", "DASHSCOPE_API_KEY",
                "ANTHROPIC_API_KEY", "LLM_API_KEY", "LLM_BASE_URL", "MUSE_BRIDGE"):
        monkeypatch.delenv(var, raising=False)
    yield tmp_path


# ---------- 预设注册表完整性 ----------

def test_preset_coverage_and_shape():
    ids = {p["id"] for p in mp.PRESETS}
    assert REQUIRED_IDS <= ids
    for p in mp.PRESETS:
        assert p["name"] and p["category"] and p["litellm_prefix"]
        assert p["auth_env"] and p["billing"] and p["borrow"]
        assert p["probe"] in ("models", "chat", "cloud", "bridge", "cli", "qoder")
        if p["id"] != "custom":
            assert p["models"], p["id"]
        for m in p["models"]:
            assert m["id"] and isinstance(m["tools"], bool)
            assert isinstance(m["streaming"], bool)
            assert isinstance(m["structured"], bool)
    counts = mp.preset_count()
    assert counts["providers"] >= 25 and counts["models"] >= 60


def test_litellm_model_mapping():
    assert mp.litellm_model_for("deepseek", "deepseek-v4-pro") == "deepseek/deepseek-v4-pro"
    assert mp.litellm_model_for("openai", "openai/gpt-4o") == "openai/gpt-4o"
    assert mp.litellm_model_for("custom", "my-model") == "openai/my-model"
    assert mp.litellm_model_for("bedrock", "global.anthropic.claude-sonnet-5-5") \
        == "bedrock/global.anthropic.claude-sonnet-5-5"


# ---------- 脱敏与密钥安全 ----------

def test_mask_and_scrub():
    assert mp.mask_key("sk-abcdef1234") == "••••1234"
    assert mp.mask_key("abc") == "••••"
    assert mp.mask_key("") == ""
    assert "sk-secret9999" not in mp.scrub("err sk-secret9999 bad", "sk-secret9999")


def test_store_encrypts_and_600(isolated_store):
    mp.save_provider_config("deepseek", api_key="sk-testkey-7777",
                            model="deepseek-flash")
    raw = (isolated_store / "model_providers.json").read_text(encoding="utf-8")
    assert "sk-testkey-7777" not in raw          # 明文不落盘
    if os.name != "nt":
        mode = stat.S_IMODE(os.stat(isolated_store / "model_providers.json").st_mode)
        assert mode == 0o600
    status = mp.provider_status("deepseek")
    assert status["configured"] and status["key_masked"] == "••••7777"
    assert status["key_source"] == "stored"
    assert "sk-testkey-7777" not in json.dumps(status)  # 对外无明文


def test_env_takes_precedence(monkeypatch):
    mp.save_provider_config("openai", api_key="sk-stored-1111")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-envkey-2222")
    status = mp.provider_status("openai")
    assert status["key_source"] == "env" and status["key_masked"] == "••••2222"


def test_custom_preset_first_class():
    mp.save_provider_config("custom", api_key="sk-custom-3333",
                            base_url="https://example.com/v1", model="my-model")
    r = mp.resolve_provider("custom")
    assert r["configured"] and r["base_url"] == "https://example.com/v1"
    assert mp.litellm_model_for("custom", r["model"]) == "openai/my-model"


# ---------- 连接测试：mock 成功路径 + 错误分类 ----------

def _mock(handler):
    return httpx.MockTransport(handler)


def test_probe_models_success():
    def handler(request):
        assert request.headers["authorization"] == "Bearer sk-x"
        return httpx.Response(200, json={"data": [{"id": "deepseek-v4-pro"}]})
    r = mp.test_connection("deepseek", api_key="sk-x", transport=_mock(handler))
    assert r["ok"] and r["category"] == "ok" and r["latency_ms"] is not None


def test_probe_model_not_in_catalog():
    def handler(request):
        return httpx.Response(200, json={"data": [{"id": "other-model"}]})
    r = mp.test_connection("deepseek", api_key="sk-x", model="deepseek-v4-pro",
                           transport=_mock(handler))
    assert not r["ok"] and r["category"] == "model_not_found"
    assert "模型不存在" in r["message"]


@pytest.mark.parametrize("status,body,category", [
    (401, "invalid api key", "auth_invalid"),
    (403, "forbidden", "auth_invalid"),
    (404, "model not found", "model_not_found"),
    (429, "rate limit", "rate_limited"),
    (429, "insufficient quota", "quota"),
    (402, "payment required", "quota"),
    (500, "internal error", "server"),
])
def test_probe_error_categories(status, body, category):
    def handler(request):
        return httpx.Response(status, text=body)
    r = mp.test_connection("openai", api_key="sk-secret9999",
                           transport=_mock(handler))
    assert not r["ok"] and r["category"] == category
    assert r["recovery"] and "sk-secret9999" not in r["detail"]  # 日志脱敏


def test_probe_network_error():
    def handler(request):
        raise httpx.ConnectError("connection refused", request=request)
    r = mp.test_connection("ollama", transport=_mock(handler))
    assert not r["ok"] and r["category"] == "network"


def test_probe_chat_path_success():
    def handler(request):
        payload = json.loads(request.content)
        assert payload["max_tokens"] == 1 and payload["model"] == "glm-5.4"
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})
    r = mp.test_connection("zhipu", api_key="sk-x", transport=_mock(handler))
    assert r["ok"]


def test_probe_not_configured_and_cloud():
    r = mp.test_connection("moonshot")
    assert not r["ok"] and r["category"] == "not_configured"
    r = mp.test_connection("vertex_ai")
    assert not r["ok"] and r["category"] == "cloud_credentials"
    r = mp.test_connection("muse_bridge")
    assert not r["ok"] and r["category"] == "not_configured"


def test_classify_pure():
    assert mp.classify_probe_error(400, "model xyz not exist") == "model_not_found"
    assert mp.classify_probe_error(503, "") == "server"
    assert mp.classify_probe_error(exc=TimeoutError("timed out")) == "network"


# ---------- 场景路由 ----------

def test_scene_routing_resolution():
    mp.save_provider_config("moonshot", api_key="sk-moon-4444", model="kimi-k3")
    mp.save_routes({"analysis": {"provider": "moonshot", "model": "kimi-k2.6"},
                    "support": {"provider": "moonshot", "model": ""}})
    r = mp.resolve_scene("analysis")
    assert r["configured"] and r["model"] == "kimi-k2.6"
    assert r["litellm_model"] == "moonshot/kimi-k2.6"
    r = mp.resolve_scene("support")
    assert r["model"] == "kimi-k3"          # 路由未指定模型→提供商配置模型
    assert mp.resolve_scene("hotspot") is None  # 未配→回退 env 链


def test_llm_config_scene_and_client(monkeypatch):
    from app.config import llm_config
    mp.save_provider_config("zhipu", api_key="sk-glm-5555", model="glm-5.4")
    mp.save_routes({"listing": {"provider": "zhipu", "model": "glm-5.3-flash"}})
    cfg = llm_config("listing")
    assert cfg.provider == "zhipu" and cfg.model == "glm-5.3-flash"
    assert cfg.litellm_model == "zhipu/glm-5.3-flash" and cfg.enabled
    cfg_default = llm_config()              # 无场景→既有链（无 env 时未配置）
    assert not cfg_default.enabled
    from app.agents.llm_client import LLMClient
    client = LLMClient(scene="listing")
    assert client.config.provider == "zhipu"
    assert client.usage["provider"] == "zhipu"


def test_route_to_unconfigured_falls_back():
    from app.config import llm_config
    mp.save_routes({"analysis": {"provider": "groq", "model": ""}})
    r = mp.resolve_scene("analysis")
    assert r is not None and not r["configured"]
    assert not llm_config("analysis").enabled   # 不静默换模型，回退规则模式


# ---------- 成本归集 ----------

def test_costs_by_provider(tmp_path, monkeypatch):
    monkeypatch.setenv("COMMERCEPILOT_DB_PATH", str(tmp_path / "t.db"))
    from app import db
    db.init_db()
    from app.agents.llm_client import record_usage
    record_usage("run-1", "Selector", {"provider": "deepseek", "model": "deepseek-v4-pro",
                                       "prompt_tokens": 100, "completion_tokens": 50,
                                       "cost_cny": 0.01, "cost_usd": 0.0014,
                                       "latency_ms": 10, "gateway": "litellm"})
    record_usage("run-2", "Support", {"provider": "moonshot", "model": "kimi-k3",
                                      "prompt_tokens": 200, "completion_tokens": 80,
                                      "cost_cny": 0.02, "cost_usd": 0.0028,
                                      "latency_ms": 10, "gateway": "litellm"})
    out = mp.costs_by_provider()
    by = {b["provider"]: b for b in out["by_provider"]}
    assert by["deepseek"]["calls"] == 1 and by["moonshot"]["calls"] == 1
    assert out["total"]["calls"] == 2
    assert abs(out["total"]["cost_cny"] - 0.03) < 1e-9


def test_infer_provider():
    assert mp.infer_provider("kimi-k3") == "moonshot"
    assert mp.infer_provider("whatever", "groq") == "groq"
    assert mp.infer_provider("unknown-model") == "unknown"


# ---------- 路由端点（TestClient，auth 关闭环境） ----------

def test_router_endpoints(client):
    # client 夹具已以 admin 登录；router 由协调者在 main.py 合并，
    # 测试内幂等挂载（已挂载则跳过，避免重复路由）。
    from app.main import app
    if not any(getattr(r, "path", "") == "/api/admin/model-providers/presets"
               for r in app.routes):
        from app.agents.model_providers_router import router
        app.include_router(router)
    r = client.get("/api/admin/model-providers/presets")
    assert r.status_code == 200
    body = r.json()
    assert body["counts"]["providers"] >= 25
    assert "api_key_enc" not in json.dumps(body)
    r = client.post("/api/admin/model-providers/config",
                    json={"provider": "groq", "api_key": "sk-groq-6666",
                          "model": "openai/gpt-oss-20b"})
    assert r.status_code == 200 and r.json()["status"]["key_masked"] == "••••6666"
    r = client.put("/api/admin/model-providers/routes",
                   json={"routes": {"hotspot": {"provider": "groq", "model": ""}}})
    assert r.status_code == 200
    r = client.get("/api/admin/model-providers/status")
    assert r.status_code == 200 and "scenes" in r.json()
    r = client.get("/api/admin/model-providers/costs")
    assert r.status_code == 200 and "by_provider" in r.json()
    r = client.post("/api/admin/model-providers/test",
                    json={"provider": "groq", "api_key": "sk-groq-6666"})
    # 真实探活在离线/无网环境允许失败，但必须给中文分类且不外抛异常
    assert r.status_code == 200 and r.json()["category"] in mp.CATEGORIES
