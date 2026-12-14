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
    assert "桥接（源头服务）" in st["mode_label"]
    assert st["gateway"].startswith("muse-bridge")
    assert st["base_url"] == "http://127.0.0.1:8791/v1"
    assert "bridge_source" in st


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
        assert "仅限所有者账号" in str(e.value)
        assert "需配置自己的模型密钥" in str(e.value)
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
    """API 层：operator 触发物料生成时桥接守卫拒绝入队，降级规则模板草稿。"""
    monkeypatch.setenv("MUSE_BRIDGE_OWNER", "__owner__")
    r = operator_client.post("/api/listing/materials", json={
        "params": {"product_name": "宠物喂食器", "category": "宠物用品",
                   "material": "ABS", "specs": {"容量": "4L"},
                   "scenarios": ["出差"], "core_selling_points": ["定时定量"],
                   "target_platform": "taobao"}})
    assert r.status_code == 200
    d = r.json()
    assert d["generation_mode"] == "rule_template" and d["title_cn"]
    assert muse_bridge.pending_requests() == []


# ---- 所有者守卫三方验收（2026-12-14 澄清：桥接唯一授权 = owner 特殊账号） ----

def _set_actor(monkeypatch, username, role):
    from app.config import current_actor
    monkeypatch.setenv("OWNER_USERNAME", "sang")
    monkeypatch.setenv("MUSE_BRIDGE_OWNER", "sang")
    token = current_actor.set({"username": username, "role": role})
    return token


def test_bridge_owner_account_allowed(bridge_env, monkeypatch):
    """owner 特殊账号登录 → 桥接调用入队并完成。"""
    from app.config import current_actor
    token = _set_actor(monkeypatch, "sang", "owner")
    try:
        _auto_respond(content="所有者桥接回复")
        raw = muse_bridge.submit([{"role": "user", "content": "你好"}],
                                 timeout_s=10)
        assert raw["choices"][0]["message"]["content"] == "所有者桥接回复"
        assert muse_bridge.pending_requests() == []
    finally:
        current_actor.reset(token)


def test_bridge_operator_refused_no_enqueue(bridge_env, monkeypatch):
    """普通注册用户（operator）→ 拒绝、不入队、明示需自备密钥。"""
    from app.config import current_actor
    token = _set_actor(monkeypatch, "newuser01", "operator")
    try:
        with pytest.raises(muse_bridge.BridgeForbidden) as exc:
            muse_bridge.submit([{"role": "user", "content": "你好"}],
                               timeout_s=2)
        assert "需配置自己的模型密钥" in str(exc.value)
        assert muse_bridge.pending_requests() == []
        assert not list((bridge_env / "req").glob("*.json"))
    finally:
        current_actor.reset(token)


def test_loop_background_thread_inherits_actor(bridge_env, monkeypatch):
    """循环后台线程须继承发起者 actor：operator 发起的循环调用桥接被拒。

    回归背景：start_loop_task 以裸线程执行，contextvar 未传播时 actor
    为空 → 守卫按 system 放行，非 owner 循环会绕过所有者守卫入队。
    """
    import time as _time

    from app.agents import loop_engine
    from app.config import current_actor

    seen = {"usernames": []}

    def fake_submit(messages, tools=None, max_tokens=None, model=None,
                    timeout_s=None, poll_s=None, transport=None):
        actor = current_actor.get() or {}
        seen["usernames"].append(actor.get("username"))
        raise muse_bridge.BridgeForbidden("需配置自己的模型密钥（测试）")

    monkeypatch.setattr(muse_bridge, "submit_preferred", fake_submit)
    token = _set_actor(monkeypatch, "op-loop", "operator")
    try:
        started = loop_engine.start_loop_task(
            "analysis", {"question": "宠物用品能做吗", "market": "domestic",
                         "budget_cny": 10000},
            loop_engine.LoopConfig(mode="llm"))
        run_id = started["run_id"]
        deadline = _time.time() + 30
        run = None
        while _time.time() < deadline:
            run = loop_engine.get_loop_run(run_id)
            if run and run["status"] != "running":
                break
            _time.sleep(0.5)
        # 全量套件下其他测试的后台线程可能交错调用 fake_submit，
        # 只锁定「本循环的调用带 op-loop」这一守卫前提
        assert "op-loop" in seen["usernames"], \
            f"后台线程未继承 actor：{seen}"
        # 桥接被拒后循环降级规则版继续取证（可能仍在 running），
        # 本回归只锁定 actor 传播这一守卫前提
    finally:
        current_actor.reset(token)


def test_bridge_admin_non_owner_refused(bridge_env, monkeypatch):
    """普通 admin（非 owner）→ 同样拒绝（旧 ADMIN 兼容口径已移除）。"""
    from app.config import current_actor
    monkeypatch.setenv("ADMIN_USERNAME", "admin")
    token = _set_actor(monkeypatch, "admin", "admin")
    try:
        with pytest.raises(muse_bridge.BridgeForbidden) as exc:
            muse_bridge.submit([{"role": "user", "content": "你好"}],
                               timeout_s=2)
        assert "需配置自己的模型密钥" in str(exc.value)
        assert muse_bridge.pending_requests() == []
    finally:
        current_actor.reset(token)
