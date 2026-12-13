"""Muse 临时桥接测试：配置解析、队列往返、超时、工具调用形状、状态明示。"""
import threading
import time

import pytest

from app.agents import muse_bridge
from app.agents.llm_client import LLMClient, LLMUnavailable
from app.config import llm_config, llm_status


@pytest.fixture()
def bridge_env(tmp_path, monkeypatch):
    monkeypatch.setenv("MUSE_BRIDGE", "1")
    monkeypatch.setenv("MUSE_BRIDGE_DIR", str(tmp_path / "bridge"))
    monkeypatch.setenv("MUSE_BRIDGE_TIMEOUT_S", "10")
    for k in ("DEEPSEEK_API_KEY", "DASHSCOPE_API_KEY", "OPENAI_API_KEY",
              "LLM_API_KEY", "OLLAMA_MODEL", "OLLAMA_BASE_URL"):
        monkeypatch.delenv(k, raising=False)
    return tmp_path / "bridge"


def _auto_respond(content="桥接回复", tool_calls=None, delay=0.2):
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


def test_bridge_config_enabled(bridge_env):
    cfg = llm_config()
    assert cfg.provider == "muse_bridge"
    assert cfg.enabled is True
    st = llm_status()
    assert st["enabled"] is True
    assert "临时桥接" in st["mode_label"]
    assert st["gateway"].startswith("muse-bridge")


def test_bridge_roundtrip(bridge_env):
    _auto_respond(content="你好，我是桥接模型")
    raw = muse_bridge.submit([{"role": "user", "content": "打个招呼"}],
                             poll_s=0.05)
    assert raw["choices"][0]["message"]["content"] == "你好，我是桥接模型"
    assert raw["choices"][0]["finish_reason"] == "stop"
    assert muse_bridge.pending_requests() == []


def test_bridge_tool_calls_shape(bridge_env):
    _auto_respond(content="", tool_calls=[
        {"name": "search_products", "arguments": {"keyword": "喂食器"}}])
    raw = muse_bridge.submit(
        [{"role": "user", "content": "查一下"}],
        tools=[{"type": "function",
                "function": {"name": "search_products", "parameters": {}}}],
        poll_s=0.05)
    tc = raw["choices"][0]["message"]["tool_calls"][0]
    assert tc["function"]["name"] == "search_products"
    assert '"喂食器"' in tc["function"]["arguments"]


def test_bridge_timeout(bridge_env):
    with pytest.raises(muse_bridge.BridgeTimeout):
        muse_bridge.submit([{"role": "user", "content": "无人应答"}],
                           timeout_s=0.6, poll_s=0.05)


def test_client_chat_via_bridge(bridge_env):
    _auto_respond(content='{"verdict": "ok"}')
    client = LLMClient()
    assert client.gateway == "muse-bridge"
    out = client.chat_json([{"role": "user", "content": "给 JSON"}])
    assert out["json"] == {"verdict": "ok"}
    assert client.usage["cost_cny"] == 0.0
    assert client.usage["provider"] == "muse_bridge"


def test_client_bridge_timeout_no_resubmit(bridge_env, monkeypatch):
    monkeypatch.setenv("MUSE_BRIDGE_TIMEOUT_S", "0.6")
    client = LLMClient()
    with pytest.raises(LLMUnavailable):
        client.chat([{"role": "user", "content": "超时测试"}])
    # 超时不重试提交：队列里只有 1 个请求
    assert len(muse_bridge.pending_requests()) == 1


def test_bridge_owner_only_guard(bridge_env, monkeypatch):
    """仅限所有者本人：非所有者账号触发桥接被拒绝，请求不入队。"""
    from app.config import set_current_actor
    monkeypatch.setenv("MUSE_BRIDGE_OWNER", "sang")
    set_current_actor({"username": "operator01", "role": "operator"})
    try:
        with pytest.raises(muse_bridge.BridgeForbidden) as e:
            muse_bridge.submit([{"role": "user", "content": "hi"}],
                               timeout_s=0.5, poll_s=0.05)
        assert "仅限所有者本人" in str(e.value)
        assert muse_bridge.pending_requests() == []
    finally:
        set_current_actor(None)


def test_bridge_owner_allowed_and_actor_recorded(bridge_env, monkeypatch):
    from app.config import set_current_actor
    monkeypatch.setenv("MUSE_BRIDGE_OWNER", "sang")
    set_current_actor({"username": "sang", "role": "admin"})
    try:
        _auto_respond(content="本人可用")
        raw = muse_bridge.submit([{"role": "user", "content": "hi"}],
                                 poll_s=0.05)
        assert raw["choices"][0]["message"]["content"] == "本人可用"
        done = list((bridge_env / "done").glob("*.req.json"))
        assert done and '"actor": "sang"' in done[0].read_text(encoding="utf-8")
    finally:
        set_current_actor(None)


def test_bridge_multi_tenant_disabled(bridge_env, monkeypatch):
    monkeypatch.setenv("COMMERCEPILOT_MULTI_TENANT", "1")
    with pytest.raises(muse_bridge.BridgeForbidden) as e:
        muse_bridge.submit([{"role": "user", "content": "hi"}],
                           timeout_s=0.5, poll_s=0.05)
    assert "多租户" in str(e.value)
    assert muse_bridge.pending_requests() == []


def test_operator_listing_blocked_by_bridge_guard(client, operator_client,
                                                  bridge_env, monkeypatch):
    """API 层：operator 触发物料生成时桥接守卫拒绝，返回 needs_llm 明示。"""
    monkeypatch.setenv("MUSE_BRIDGE_OWNER", "__owner__")
    r = operator_client.post("/api/listing/materials", json={
        "params": {"product_name": "宠物喂食器", "category": "宠物用品",
                   "material": "ABS", "specs": {"容量": "4L"},
                   "scenarios": ["出差"], "core_selling_points": ["定时定量"],
                   "target_platform": "taobao"}})
    assert r.status_code == 200
    d = r.json()
    assert d["status"] == "needs_llm"
    assert muse_bridge.pending_requests() == []
