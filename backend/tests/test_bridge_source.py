"""Muse Bridge 源头服务与 CommercePilot 切换测试。

源头（scripts/muse_bridge_source.py）：鉴权 401、无 token 配置 503、
models、chat 响应形状（含 tool_calls）、超时 504、非 owner actor 403。
CommercePilot 侧：submit_preferred 优先源头、源头不可达回退文件队列、
非 owner 在发请求前被守卫拒绝、供应商状态含源头健康。

CI 无 Muse 环境：作答由 mock 工作者线程写回队列，HTTP 用
httpx.MockTransport，不依赖真实源头进程。
"""
import importlib.util
import itertools
import json
import threading
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.agents import muse_bridge
from app.config import set_current_actor

_SOURCE_PATH = Path(__file__).resolve().parents[1] / "scripts" / \
    "muse_bridge_source.py"
_counter = itertools.count()


def _load_source(monkeypatch, tmp_path, token="test-token-123"):
    monkeypatch.setenv("MUSE_BRIDGE_DIR", str(tmp_path / "bridge"))
    if token is None:
        monkeypatch.delenv("MUSE_BRIDGE_SOURCE_TOKEN", raising=False)
    else:
        monkeypatch.setenv("MUSE_BRIDGE_SOURCE_TOKEN", token)
    name = f"muse_bridge_source_test_{next(_counter)}"
    spec = importlib.util.spec_from_file_location(name, _SOURCE_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _auto_respond(content="源头回复", tool_calls=None):
    def run():
        deadline = time.time() + 8
        while time.time() < deadline:
            pending = muse_bridge.pending_requests()
            if pending:
                muse_bridge.respond(pending[0]["id"], content=content,
                                    tool_calls=tool_calls or [])
                return
            time.sleep(0.05)
    t = threading.Thread(target=run, daemon=True)
    t.start()
    return t


@pytest.fixture()
def source_client(monkeypatch, tmp_path):
    mod = _load_source(monkeypatch, tmp_path)
    return TestClient(mod.app), mod


AUTH = {"Authorization": "Bearer test-token-123"}


# ---- 源头服务 ----

def test_source_health(source_client):
    client, _ = source_client
    r = client.get("/health")
    assert r.status_code == 200
    d = r.json()
    assert d["status"] == "ok"
    assert d["token_configured"] is True
    assert d["pending_requests"] == 0
    assert d["last_call"] is None


def test_source_models_requires_auth(source_client):
    client, _ = source_client
    assert client.get("/v1/models").status_code == 401
    r = client.get("/v1/models",
                   headers={"Authorization": "Bearer wrong"})
    assert r.status_code == 401
    assert r.json()["detail"]["error"]["code"] == "invalid_api_key"
    r = client.get("/v1/models", headers=AUTH)
    assert r.status_code == 200
    assert r.json()["data"][0]["id"] == "muse-spark-1.3-bridge"


def test_source_no_token_configured_503(monkeypatch, tmp_path):
    mod = _load_source(monkeypatch, tmp_path, token=None)
    client = TestClient(mod.app)
    assert client.get("/health").json()["token_configured"] is False
    assert client.get("/v1/models", headers=AUTH).status_code == 503
    r = client.post("/v1/chat/completions", headers=AUTH,
                    json={"messages": [{"role": "user", "content": "hi"}]})
    assert r.status_code == 503


def test_source_chat_shape(source_client):
    client, _ = source_client
    _auto_respond(content="你好，我是源头模型")
    r = client.post("/v1/chat/completions", headers=AUTH, json={
        "model": "muse-spark-1.3-bridge",
        "messages": [{"role": "user", "content": "打个招呼"}]})
    assert r.status_code == 200
    d = r.json()
    assert d["object"] == "chat.completion"
    assert d["choices"][0]["message"]["content"] == "你好，我是源头模型"
    assert d["choices"][0]["finish_reason"] == "stop"
    assert d["usage"]["total_tokens"] == \
        d["usage"]["prompt_tokens"] + d["usage"]["completion_tokens"]
    health = client.get("/health").json()
    assert health["last_call"]["status"] == "ok"
    assert health["last_call"]["latency_ms"] >= 0


def test_source_chat_tool_calls_shape(source_client):
    client, _ = source_client
    _auto_respond(content="", tool_calls=[
        {"name": "search_products", "arguments": {"keyword": "喂食器"}}])
    r = client.post("/v1/chat/completions", headers=AUTH, json={
        "messages": [{"role": "user", "content": "查一下"}],
        "tools": [{"type": "function",
                   "function": {"name": "search_products",
                                "parameters": {}}}]})
    assert r.status_code == 200
    tc = r.json()["choices"][0]["message"]["tool_calls"][0]
    assert tc["function"]["name"] == "search_products"
    assert '"喂食器"' in tc["function"]["arguments"]
    assert r.json()["choices"][0]["finish_reason"] == "tool_calls"


def test_source_chat_timeout_504(source_client, monkeypatch):
    client, _ = source_client
    monkeypatch.setenv("MUSE_BRIDGE_SOURCE_TIMEOUT_S", "0.6")
    r = client.post("/v1/chat/completions", headers=AUTH, json={
        "messages": [{"role": "user", "content": "无人应答"}]})
    assert r.status_code == 504
    assert r.json()["error"]["type"] == "timeout_error"
    assert client.get("/health").json()["last_call"]["status"] == "timeout"


def test_source_non_owner_actor_403(source_client, monkeypatch):
    client, _ = source_client
    monkeypatch.setenv("MUSE_BRIDGE_OWNER", "sang")
    r = client.post("/v1/chat/completions",
                    headers={**AUTH, "X-Bridge-Actor": "operator01"},
                    json={"messages": [{"role": "user", "content": "hi"}]})
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "bridge_forbidden"
    assert muse_bridge.pending_requests() == []


def test_source_empty_messages_400(source_client):
    client, _ = source_client
    r = client.post("/v1/chat/completions", headers=AUTH,
                    json={"messages": []})
    assert r.status_code == 400


# ---- CommercePilot 切换：submit_preferred ----

@pytest.fixture()
def cp_bridge_env(monkeypatch, tmp_path):
    monkeypatch.setenv("MUSE_BRIDGE", "1")
    monkeypatch.setenv("MUSE_BRIDGE_DIR", str(tmp_path / "bridge"))
    monkeypatch.setenv("MUSE_BRIDGE_SOURCE_TOKEN", "test-token-123")
    monkeypatch.setenv("MUSE_BRIDGE_SOURCE_URL",
                       "http://127.0.0.1:8791/v1")
    monkeypatch.setenv("MUSE_BRIDGE_OWNER", "sang")
    muse_bridge._SOURCE_STATUS_CACHE.update({"ts": 0.0, "value": None})
    yield tmp_path / "bridge"
    muse_bridge._SOURCE_STATUS_CACHE.update({"ts": 0.0, "value": None})
    set_current_actor(None)


def _source_transport(calls):
    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path.endswith("/health"):
            return httpx.Response(200, json={
                "status": "ok", "pending_requests": 0,
                "last_call": {"latency_ms": 1234, "status": "ok"}})
        assert request.headers.get("authorization") == \
            "Bearer test-token-123"
        assert request.headers.get("x-bridge-actor") == "sang"
        return httpx.Response(200, json={
            "id": "chatcmpl-x", "object": "chat.completion",
            "model": "muse-spark-1.3-bridge",
            "choices": [{"index": 0,
                         "message": {"role": "assistant",
                                     "content": "源头直连回复",
                                     "tool_calls": None},
                         "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 5, "completion_tokens": 3,
                      "total_tokens": 8}})
    return httpx.MockTransport(handler)


def test_submit_preferred_uses_source(cp_bridge_env):
    set_current_actor({"username": "sang", "role": "owner"})
    calls = []
    raw, transport_used = muse_bridge.submit_preferred(
        [{"role": "user", "content": "hi"}],
        transport=_source_transport(calls))
    assert transport_used == "source"
    assert raw["choices"][0]["message"]["content"] == "源头直连回复"
    assert any(p.endswith("/chat/completions") for p in calls)


def test_submit_preferred_falls_back_to_file_queue(cp_bridge_env):
    set_current_actor({"username": "sang", "role": "owner"})

    def handler(request):
        raise httpx.ConnectError("connection refused", request=request)

    _auto_respond(content="文件队列兜底回复")
    raw, transport_used = muse_bridge.submit_preferred(
        [{"role": "user", "content": "hi"}],
        transport=httpx.MockTransport(handler), poll_s=0.05)
    assert transport_used == "file-queue"
    assert raw["choices"][0]["message"]["content"] == "文件队列兜底回复"


def test_submit_preferred_non_owner_refused_before_request(cp_bridge_env):
    set_current_actor({"username": "operator01", "role": "operator"})
    calls = []
    with pytest.raises(muse_bridge.BridgeForbidden) as e:
        muse_bridge.submit_preferred(
            [{"role": "user", "content": "hi"}],
            transport=_source_transport(calls))
    assert "需配置自己的模型密钥" in str(e.value)
    assert calls == []  # 守卫先行：源头未收到任何请求
    assert muse_bridge.pending_requests() == []


def test_source_status_shape(cp_bridge_env):
    st = muse_bridge.source_status(force=True,
                                   transport=_source_transport([]))
    assert st["healthy"] is True
    assert st["configured"] is True
    assert st["last_call_latency_ms"] == 1234
    assert "test-token-123" not in json.dumps(st)


def test_provider_status_includes_bridge_source(cp_bridge_env, monkeypatch):
    from app.agents import model_providers as mp
    monkeypatch.setattr(muse_bridge, "source_status", lambda **kw: {
        "configured": True, "healthy": True,
        "base_url": "http://127.0.0.1:8791/v1", "latency_ms": 3,
        "pending_requests": 0, "last_call_latency_ms": 999,
        "last_call_status": "ok", "error": ""})
    st = mp.provider_status("muse_bridge")
    assert st["base_url"] == "http://127.0.0.1:8791/v1"
    assert st["key_source"] == "env"
    assert "test-token-123" not in json.dumps(st)
    assert st["bridge_source"]["healthy"] is True
    assert st["bridge_source"]["last_call_latency_ms"] == 999


def test_bridge_connection_probe_uses_source_health(cp_bridge_env):
    from app.agents import model_providers as mp
    r = mp.test_connection("muse_bridge",
                           transport=_source_transport([]))
    assert r["ok"] is True
    assert "源头服务健康" in r["detail"]
