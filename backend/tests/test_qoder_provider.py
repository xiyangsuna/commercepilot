"""Qoder provider 适配测试：mock qodercli 子进程，不真实调用。

覆盖：正常文本、工具协议 JSON 解析、文本答复降级标注、超时、
令牌缺失明示、CLI 缺失明示、连接探活（list-models）、
resolve_provider 配置判定、LLMClient 分发与 credits 台账。
"""
import json

import pytest

from app.agents import model_providers as mp


def _runner_ok(result_text="你好", credits=0.01, capture=None):
    def run(cmd, timeout_s, env=None, cwd=None):
        if capture is not None:
            capture["cmd"] = cmd
            capture["env_token"] = (env or {}).get("QODER_PERSONAL_ACCESS_TOKEN", "")
            capture["cwd"] = cwd
        return {"returncode": 0, "stderr": "",
                "stdout": json.dumps({
                    "type": "result", "is_error": False,
                    "result": result_text, "total_credits": credits,
                    "duration_api_ms": 1200,
                    "usage": {"input_tokens": 0, "output_tokens": 0}})}
    return run


@pytest.fixture(autouse=True)
def isolate_qoder_login(monkeypatch):
    monkeypatch.delenv("QODER_USE_LOCAL_LOGIN", raising=False)
    monkeypatch.delenv("QODER_PERSONAL_ACCESS_TOKEN", raising=False)
    monkeypatch.delenv("QODER_CLI_PATH", raising=False)
    monkeypatch.delenv("QODER_MODEL", raising=False)
    monkeypatch.delenv("QODER_CONTEXT_WINDOW", raising=False)
    monkeypatch.delenv("QODER_REASONING_EFFORT", raising=False)
    monkeypatch.delenv("LLM_MODEL", raising=False)


@pytest.fixture()
def qoder_env(monkeypatch):
    monkeypatch.setenv("QODER_PERSONAL_ACCESS_TOKEN", "pt-test-token")
    monkeypatch.setattr(mp, "find_qoder_cli", lambda: "/fake/qodercli")


def test_plain_chat_shape(qoder_env):
    cap = {}
    out = mp.call_qoder_cli(
        [{"role": "system", "content": "简洁回答"},
         {"role": "user", "content": "1+1=?"}],
        model="Auto", runner=_runner_ok("2", capture=cap))
    msg = out["choices"][0]["message"]
    assert msg["content"] == "2" and msg["tool_calls"] == []
    assert out["usage"]["qoder_credits"] == 0.01
    assert out["usage"]["tool_protocol"] == "none"
    cmd = cap["cmd"]
    assert "-p" in cmd and "--system-prompt" in cmd
    assert cmd[cmd.index("--system-prompt") + 1] == "简洁回答"
    assert "--tools" in cmd and cmd[cmd.index("--tools") + 1] == ""
    assert cap["env_token"] == "pt-test-token"
    assert cap["cwd"]  # 独立临时工作目录


def test_tool_protocol_parsed(qoder_env):
    tools = [{"type": "function", "function": {
        "name": "hotspots.list_hotspots", "description": "查热点",
        "parameters": {"type": "object", "properties": {"limit": {"type": "integer"}}}}}]
    out = mp.call_qoder_cli(
        [{"role": "user", "content": "查热点"}], tools=tools,
        runner=_runner_ok('{"tool_calls":[{"name":"hotspots.list_hotspots","arguments":{"limit":5}}]}'))
    msg = out["choices"][0]["message"]
    assert out["choices"][0]["finish_reason"] == "tool_calls"
    assert msg["content"] == ""
    tc = msg["tool_calls"][0]
    assert tc["function"]["name"] == "hotspots.list_hotspots"
    assert json.loads(tc["function"]["arguments"]) == {"limit": 5}
    assert out["usage"]["tool_protocol"] == "prompt-json"


def test_tool_protocol_text_answer(qoder_env):
    tools = [{"type": "function", "function": {"name": "x.y", "parameters": {}}}]
    out = mp.call_qoder_cli(
        [{"role": "user", "content": "答复"}], tools=tools,
        runner=_runner_ok("这是最终答复"))
    assert out["choices"][0]["message"]["content"] == "这是最终答复"
    assert out["usage"]["tool_protocol"] == "prompt-json-text"


def test_tool_results_in_prompt(qoder_env):
    cap = {}
    mp.call_qoder_cli(
        [{"role": "user", "content": "查"},
         {"role": "tool", "name": "hotspots.list_hotspots", "content": "[]"}],
        runner=_runner_ok("ok", capture=cap))
    prompt = cap["cmd"][cap["cmd"].index("-p") + 1]
    assert "[工具结果 hotspots.list_hotspots]" in prompt


def test_timeout_raises(qoder_env):
    def run(cmd, timeout_s, env=None, cwd=None):
        raise TimeoutError("slow")
    with pytest.raises(RuntimeError, match="超时"):
        mp.call_qoder_cli([{"role": "user", "content": "x"}], runner=run)


def test_cli_failure_raises(qoder_env):
    def run(cmd, timeout_s, env=None, cwd=None):
        return {"returncode": 3, "stdout": "", "stderr": "boom"}
    with pytest.raises(RuntimeError, match="exit 3"):
        mp.call_qoder_cli([{"role": "user", "content": "x"}], runner=run)


def test_token_missing_explicit(monkeypatch):
    monkeypatch.delenv("QODER_PERSONAL_ACCESS_TOKEN", raising=False)
    monkeypatch.setattr(mp, "find_qoder_cli", lambda: "/fake/qodercli")
    with pytest.raises(RuntimeError, match="QODER_PERSONAL_ACCESS_TOKEN"):
        mp.call_qoder_cli([{"role": "user", "content": "x"}],
                          runner=_runner_ok())


def test_cli_missing_explicit(monkeypatch):
    monkeypatch.setattr(mp, "find_qoder_cli", lambda: "")
    with pytest.raises(RuntimeError, match="未检测到 qodercli"):
        mp.call_qoder_cli([{"role": "user", "content": "x"}],
                          runner=_runner_ok())


def test_list_models_parse(qoder_env, monkeypatch):
    def run(cmd, timeout_s, env=None, cwd=None):
        assert "--list-models" in cmd
        return {"returncode": 0, "stderr": "",
                "stdout": "MODEL\nAuto\nUltimate\nQwen4-Max\n"}
    monkeypatch.setattr(mp, "_run_subprocess", run)
    assert mp.qoder_list_models() == ["Auto", "Ultimate", "Qwen4-Max"]


def test_resolve_and_status(qoder_env):
    r = mp.resolve_provider("qoder")
    assert r["configured"] is True and r["key_source"] == "env"
    assert "pt-test-token" not in json.dumps(mp.provider_status("qoder"))
    st = mp.provider_status("qoder")
    assert st["qoder_cli"]["found"] is True
    assert st["qoder_cli"]["token_configured"] is True


def test_resolve_unconfigured(monkeypatch):
    monkeypatch.delenv("QODER_PERSONAL_ACCESS_TOKEN", raising=False)
    monkeypatch.setattr(mp, "find_qoder_cli", lambda: "")
    r = mp.resolve_provider("qoder")
    assert r["configured"] is False


def test_connection_probe_ok(qoder_env, monkeypatch):
    monkeypatch.setattr(mp, "qoder_list_models",
                        lambda token="", timeout_s=30.0: ["Auto", "Ultimate"])
    res = mp.test_connection("qoder")
    assert res["ok"] is True and "2 个" in res["detail"]


def test_connection_probe_no_token(monkeypatch):
    monkeypatch.delenv("QODER_PERSONAL_ACCESS_TOKEN", raising=False)
    monkeypatch.setattr(mp, "find_qoder_cli", lambda: "/fake/qodercli")
    res = mp.test_connection("qoder")
    assert res["ok"] is False and res["category"] == "not_configured"


def test_llm_client_dispatch_and_credits(qoder_env, monkeypatch):
    from app.agents.llm_client import LLMClient
    from app.config import LLMConfig
    monkeypatch.setattr(mp, "_run_subprocess", _runner_ok("结论：可做"))
    cfg = LLMConfig(provider="qoder", base_url="qoder-cli://local",
                    api_key="pt-test-token", model="Auto",
                    litellm_model="qoder/Auto",
                    timeout_s=30, max_retries=0)
    client = LLMClient(config=cfg)
    out = client.chat([{"role": "user", "content": "评估"}])
    assert out["content"] == "结论：可做"
    assert out["usage"]["provider"] == "qoder"
    assert out["usage"]["qoder_credits"] == 0.01
    assert out["usage"]["cost_usd"] == 0  # credits 口径，不编造 USD


def test_local_login_calls_without_pat(monkeypatch):
    monkeypatch.setenv("QODER_USE_LOCAL_LOGIN", "1")
    monkeypatch.setattr(mp, "find_qoder_cli", lambda: "/fake/qodercli")
    cap = {}
    out = mp.call_qoder_cli(
        [{"role": "user", "content": "你好"}], max_tokens=256,
        runner=_runner_ok("你好", capture=cap))
    assert out["choices"][0]["message"]["content"] == "你好"
    assert cap["env_token"] == ""
    cmd = cap["cmd"]
    assert "--max-turns" not in cmd
    assert cmd[cmd.index("--max-output-tokens") + 1] == "256"
    assert "--strict-mcp-config" in cmd
    assert json.loads(cmd[cmd.index("--mcp-config") + 1]) == {"mcpServers": {}}


def test_local_login_status_and_config(monkeypatch):
    from app import config
    monkeypatch.setenv("QODER_USE_LOCAL_LOGIN", "true")
    monkeypatch.setattr(mp, "find_qoder_cli", lambda: "/fake/qodercli")
    monkeypatch.setattr(config, "_PROVIDER_ORDER", ["qoder"])
    r = mp.resolve_provider("qoder", store={})
    assert r["configured"] is True
    assert r["key_source"] == "cli" and r["api_key"] == ""
    st = mp.provider_status("qoder", store={})
    assert st["qoder_cli"]["local_login_enabled"] is True
    assert st["qoder_cli"]["token_configured"] is False
    cfg = config.llm_config()
    assert cfg.enabled is True and cfg.provider == "qoder"
    assert cfg.api_key == ""
    assert cfg.model == r["model"] == st["model"] == "Auto"


def test_local_login_missing_cli(monkeypatch):
    monkeypatch.setenv("QODER_USE_LOCAL_LOGIN", "1")
    monkeypatch.setattr(mp, "find_qoder_cli", lambda: "")
    assert mp.resolve_provider("qoder", store={})["configured"] is False


def test_pat_precedes_local_login(qoder_env, monkeypatch):
    monkeypatch.setenv("QODER_USE_LOCAL_LOGIN", "1")
    r = mp.resolve_provider("qoder", store={})
    assert r["key_source"] == "env"
    assert r["api_key"] == "pt-test-token"


def test_local_login_probe_without_pat(monkeypatch):
    monkeypatch.setenv("QODER_USE_LOCAL_LOGIN", "1")
    monkeypatch.setattr(mp, "find_qoder_cli", lambda: "/fake/qodercli")
    def list_models(token="", timeout_s=30.0):
        assert token == ""
        return ["Auto", "Ultimate"]
    monkeypatch.setattr(mp, "qoder_list_models", list_models)
    assert mp.test_connection("qoder")["ok"] is True


def test_local_login_probe_reports_expired_login(monkeypatch):
    monkeypatch.setenv("QODER_USE_LOCAL_LOGIN", "1")
    monkeypatch.setattr(mp, "find_qoder_cli", lambda: "/fake/qodercli")
    def list_models(token="", timeout_s=30.0):
        raise RuntimeError("请先登录")
    monkeypatch.setattr(mp, "qoder_list_models", list_models)
    assert mp.test_connection("qoder")["ok"] is False


def test_subprocess_uses_utf8(monkeypatch):
    # Qoder 子进程已改 Popen（取消句柄）：断言 encoding=utf-8 仍传给 Popen
    import subprocess

    class FakePopen:
        def __init__(self, cmd, **kwargs):
            assert kwargs["encoding"] == "utf-8"
            self.returncode = 0

        def communicate(self, timeout=None):
            return "中文答复", ""

        def poll(self):
            return self.returncode

    monkeypatch.setattr(subprocess, "Popen", FakePopen)
    assert mp._run_subprocess(["qodercli"], 30)["stdout"] == "中文答复"


def test_qoder_default_auto_1m_high(qoder_env):
    # 默认模型定版 Auto（2026-12-30：Ultimate 在 Qoder 侧当前不可用，
    # 直调实测以 Auto 路由为准）
    cap = {}
    out = mp.call_qoder_cli(
        [{"role": "user", "content": "你好"}],
        runner=_runner_ok("你好", capture=cap))
    cmd = cap["cmd"]
    assert cmd.count("-m") == 1
    assert cmd[cmd.index("-m") + 1] == "Auto"
    assert cmd[cmd.index("--context-window") + 1] == "1000000"
    assert cmd[cmd.index("--reasoning-effort") + 1] == "high"
    assert out["usage"]["qoder_model"] == "Auto"


def test_qoder_explicit_model_preserved(qoder_env, monkeypatch):
    cap = {}
    monkeypatch.setenv("QODER_MODEL", "Ultimate")
    out = mp.call_qoder_cli(
        [{"role": "user", "content": "你好"}], model="Auto",
        runner=_runner_ok("你好", capture=cap))
    cmd = cap["cmd"]
    assert cmd.count("-m") == 1
    assert cmd[cmd.index("-m") + 1] == "Auto"
    assert out["usage"]["qoder_model"] == "Auto"


def test_qoder_environment_overrides(qoder_env, monkeypatch):
    from app import config
    monkeypatch.setenv("QODER_MODEL", "Fast")
    monkeypatch.setenv("QODER_CONTEXT_WINDOW", "262144")
    monkeypatch.setenv("QODER_REASONING_EFFORT", "medium")
    monkeypatch.setattr(config, "_PROVIDER_ORDER", ["qoder"])
    cap = {}
    out = mp.call_qoder_cli(
        [{"role": "user", "content": "你好"}],
        runner=_runner_ok("你好", capture=cap))
    cmd = cap["cmd"]
    assert cmd[cmd.index("-m") + 1] == "Fast"
    assert cmd[cmd.index("--context-window") + 1] == "262144"
    assert cmd[cmd.index("--reasoning-effort") + 1] == "medium"
    assert out["usage"]["qoder_model"] == "Fast"
    assert config.llm_config().model == "Fast"
    assert mp.resolve_provider("qoder", store={})["model"] == "Fast"
    assert mp.resolve_provider("qoder", store={"providers": {"qoder": {"model": "Auto"}}})["model"] == "Auto"


def test_qoder_shared_model_override(qoder_env, monkeypatch):
    from app import config
    monkeypatch.setenv("LLM_MODEL", "Efficient")
    monkeypatch.setattr(config, "_PROVIDER_ORDER", ["qoder"])
    cap = {}
    mp.call_qoder_cli([{"role": "user", "content": "你好"}],
                      runner=_runner_ok("你好", capture=cap))
    assert cap["cmd"][cap["cmd"].index("-m") + 1] == "Efficient"
    assert config.llm_config().model == "Efficient"
    assert mp.resolve_provider("qoder", store={})["model"] == "Efficient"
