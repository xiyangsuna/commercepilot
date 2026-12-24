"""路由护栏/config 剥离断言/工具集断言/engine 开关/MCP 共享层单测。"""
import json
import os

from app.codex_kernel import config_render, engine_switch, responses_router
from app.mcp_servers import base, registry


def _tools_body(called=None, outputs=None, user="猫砂现在值不值得做"):
    tools = []
    for server in registry.SERVERS:
        tools.append({"type": "namespace", "name": f"mcp__{server}",
                      "tools": [{"name": registry.all_tools()[n]["mcp_name"]}
                                for n in registry.tools_for_server(server)]})
    tools += [
        {"name": "update_plan"},
        {"name": "list_mcp_resources"},
        {"name": "list_mcp_resource_templates"},
        {"name": "read_mcp_resource"},
        {"name": "message_user.request_user_input"},
    ]
    items = [{"type": "message", "role": "user",
              "content": [{"type": "input_text", "text": user}]}]
    for c in called or []:
        items.append({"type": "function_call", "name": c})
    for o in outputs or []:
        items.append({"type": "function_call_output", "output": o})
    return {"tools": tools, "input": items,
            "client_metadata": {"thread_id": "th1", "turn_id": "tu1"}}


def test_plan_then_delegate_flow():
    kind, payload = responses_router.plan_turn(_tools_body(), "run_x")
    assert kind == "plan"
    intent, steps = payload
    assert intent == "选品决策" and len(steps) == 3
    kind, payload = responses_router.plan_turn(
        _tools_body(called=["update_plan"]), "run_x")
    assert kind == "delegate_call"
    tool, args = payload
    assert tool["name"] == "delegate_qoder"
    assert "[run_id=run_x]" in args["context"]


def test_guardrail_parse_failure_honest_close():
    """P0 事故回归：delegate 已执行但输出不可解析 → 诚实收尾不重试。"""
    body = _tools_body(called=["update_plan", "delegate_qoder"],
                       outputs=["Elapsed: 3s\n<drifted>"])
    kind, payload = responses_router.plan_turn(body, "")
    assert kind == "final"
    assert "护栏" in payload or "解析失败" in payload


def test_delegate_final_parses():
    gate = json.dumps({"status": "ok",
                       "data": {"conclusion": "暂缓备货", "credits": 2.0,
                                "evidence": [], "drafts": []},
                       "provenance": {"source": "delegate_qoder",
                                      "data_time": "t",
                                      "content_hash": "h"}})
    wrapped = f'Wall time: 9s\nOutput:\n{{"result":{json.dumps(gate)}}}'
    body = _tools_body(called=["update_plan", "delegate_qoder"],
                       outputs=[wrapped])
    kind, payload = responses_router.plan_turn(body, "")
    assert kind == "delegate_final" and payload["conclusion"] == "暂缓备货"


def test_toolset_assertion_pass_and_forbidden():
    body = _tools_body()
    records = [{"tools": responses_router.extract_tool_names(body["tools"])}]
    result = responses_router.toolset_assertion(records)
    assert result["pass"], result
    bad = [{"tools": records[0]["tools"] + ["shell_exec"]}]
    result2 = responses_router.toolset_assertion(bad)
    assert not result2["pass"] and result2["forbidden_found"]


def test_config_render_stripping(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_KERNEL_DATA_ROOT", str(tmp_path))
    home = config_render.render_home("owner1")
    cfg = open(os.path.join(home, "config.toml"), encoding="utf-8").read()
    for feat in config_render.DISABLED_FEATURES:
        assert f"{feat} = false" in cfg, feat
    assert 'web_search = "disabled"' in cfg
    assert 'sandbox_mode = "read-only"' in cfg
    assert "required = true" in cfg
    assert 'approval_mode = "prompt"' in cfg
    assert 'inherit = "none"' in cfg
    assert "/mcp/selection" in cfg and "/mcp/delegate" in cfg
    assert config_render.catalog_stripping_assertions()["pass"]


def test_engine_switch_default_codex_with_model_loop_fallback(monkeypatch):
    monkeypatch.delenv("CP_DEFAULT_ENGINE", raising=False)
    monkeypatch.delenv("CP_CODEX_ENGINE_ENABLED", raising=False)
    assert engine_switch.default_engine() == "codex"
    assert engine_switch.resolve_engine(None) == "codex"
    assert engine_switch.resolve_engine("") == "codex"
    assert engine_switch.resolve_engine("model_loop") == "model_loop"
    assert engine_switch.resolve_engine("codex") == "codex"
    monkeypatch.setenv("CP_DEFAULT_ENGINE", "model_loop")
    assert engine_switch.resolve_engine(None) == "model_loop"
    assert engine_switch.resolve_engine("codex") == "codex"
    monkeypatch.delenv("CP_DEFAULT_ENGINE", raising=False)
    monkeypatch.setenv("CP_CODEX_ENGINE_ENABLED", "0")
    assert engine_switch.default_engine() == "model_loop"
    assert engine_switch.resolve_engine(None) == "model_loop"
    assert engine_switch.resolve_engine("codex") == "model_loop"


def test_mcp_gate_provenance_and_quota():
    out = json.loads(base.gate("list_data_sources", {"a": 1}))
    assert out["provenance"]["source"] == "list_data_sources"
    assert out["provenance"]["content_hash"]
    assert out["provenance"]["data_time"]
    out2 = json.loads(base.run_tool("list_data_sources", {},
                                    scope="gate-test"))
    assert out2["status"] in ("ok", "needs_config")
    assert out2["provenance"]["content_hash"]
    # 配额熔断（P1b 配额以 registry 为准）
    base._quota_counts.clear()
    limit = registry.all_tools()["list_data_sources"]["quota_per_run"]
    for _ in range(limit):
        assert base.quota_check("list_data_sources", scope="t1")
    assert base.quota_check("list_data_sources", scope="t1") is False


def test_delegate_catalog_matches_whitelist():
    text = registry.delegate_catalog_text()
    for name in registry.DELEGATE_WHITELIST:
        assert f"- {name}：" in text
    assert "update_plan" in text and "save_draft" in text
    assert "triage_ticket" not in text  # P1a 白名单外不出现在目录


def test_selection_tool_smoke():
    out = json.loads(base.run_tool("list_data_sources", {},
                                   scope="smoke-test"))
    assert out["status"] in ("ok", "needs_config")
    assert out["provenance"]["content_hash"]


def test_fast_path_greeting_no_delegate():
    for text in ("你好", "您好！", "谢谢", "再见", "好的"):
        kind, payload = responses_router.plan_turn(
            _tools_body(user=text), "run_x")
        assert kind == "fast_final" and payload, text
    # 寒暄+任务不命中快路径，仍走 plan→委托
    kind, _ = responses_router.plan_turn(
        _tools_body(user="你好，猫砂值不值得做"), "run_x")
    assert kind == "plan"
    kind, _ = responses_router.plan_turn(
        _tools_body(user="你好，帮我看看库存"), "run_x")
    assert kind == "plan"


def test_fast_path_sse_no_function_call():
    chunks = responses_router.build_sse_chunks(
        _tools_body(user="你好"), "run_x")
    blob = b"".join(chunks).decode()
    assert "function_call" not in blob
    assert "简单寒暄" in blob and "你好，我在" in blob


def test_plan_kicks_delegate_prewarm(monkeypatch):
    kicked = []
    monkeypatch.setattr(responses_router, "_kick_delegate_prewarm",
                        lambda: kicked.append(1))
    kind, _ = responses_router.plan_turn(_tools_body(), "run_x")
    assert kind == "plan" and kicked == [1]
    # 快路径不预热（零委托）
    kind, _ = responses_router.plan_turn(
        _tools_body(user="你好"), "run_x")
    assert kind == "fast_final" and kicked == [1]
