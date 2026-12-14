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
