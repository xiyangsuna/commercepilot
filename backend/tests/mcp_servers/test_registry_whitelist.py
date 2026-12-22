"""委托目录与白名单同源 + 按域白名单 + 工具集断言 + delegate 护栏。"""
import re

import pytest

from app.mcp_servers import base, registry


@pytest.fixture(autouse=True)
def _reset():
    base.reset_toggles_for_test()
    yield
    base.reset_toggles_for_test()


def _catalog_names(text):
    return set(re.findall(r"^- ([a-zA-Z0-9_.]+)：", text, re.M))


@pytest.mark.parametrize("domain", ["selection", "support", "listing",
                                    "hotspots", "review", "general"])
def test_catalog_matches_whitelist_verbatim(domain):
    wl = registry.domain_whitelist(domain)
    text = registry.delegate_catalog_text(wl, domain=domain)
    names = _catalog_names(text)
    assert names == wl | set(registry.BRIDGE_TOOLS_CATALOG)
    assert "改用白名单内工具" in text
    assert "不缩小" in text or "不要因此缩小" in text


def test_support_whitelist_has_triage():
    wl = registry.domain_whitelist("support")
    assert "triage_ticket" in wl
    assert "query_connector_status" in wl
    assert "support.create_ticket" in wl
    assert registry.domain_for_task("客户说快递三天没到，怎么回") == "support"
    assert registry.domain_for_task("猫砂值不值得做") == "selection"


def test_disabled_domain_removed_from_whitelist():
    base.set_server_enabled("support", False)
    assert "triage_ticket" not in registry.domain_whitelist("support")
    assert "calc_profit" in registry.domain_whitelist("selection")


def test_delegate_ctx_whitelist_gate():
    from app.mcp_servers.delegate_server import _DelegateCtx
    wl = registry.domain_whitelist("support")
    ctx = _DelegateCtx("run_test_p1b", "support", wl)
    res = ctx.call_tool("s1", "triage_ticket", {"text": "快递没到"})
    assert res.ok and res.value["category"]
    res2 = ctx.call_tool("s1", "sorftime_call", {"tool_name": "x"})
    assert not res2.ok and res2.error_kind == "not_authorized"


def test_toolset_assertion_full_list():
    from app.codex_kernel import responses_router
    expected = registry.expected_mcp_tool_names()
    assert len(expected) == 50
    records = [{"tools": sorted(expected) + ["update_plan",
                                             "list_mcp_resources"]}]
    out = responses_router.toolset_assertion(records)
    assert out["pass"] is True, out
    assert out["forbidden_found"] == []
    # 域工具名含 browser 子串不误杀（已登记合法工具面）
    assert "mcp__listing.browser_open_page" in expected
    bad = [{"tools": sorted(expected) + ["update_plan", "shell_exec"]}]
    out2 = responses_router.toolset_assertion(bad)
    assert out2["pass"] is False
    assert "shell_exec" in out2["forbidden_found"]


def test_config_render_six_servers():
    from app.codex_kernel import config_render
    sections = config_render._mcp_sections("http://127.0.0.1:8000", "tok")
    for server in registry.SERVERS:
        assert f"[mcp_servers.{server}]" in sections
    assert 'approval_mode = "prompt"' in sections
    assert "triage_ticket" in sections
    assert "delegate_qoder" in sections


def test_delegate_hang_guardrail(monkeypatch):
    """delegate 挂死：墙钟护栏触发 degraded 诚实收尾 + guardrail 留痕。"""
    monkeypatch.setenv("CP_DELEGATE_WALL_S", "0.5")
    monkeypatch.setenv("CP_DELEGATE_JOIN_GRACE_S", "0.5")
    monkeypatch.setenv("CP_DELEGATE_IDLE_S", "5")
    from app import agent_run_store as store
    from app.agent_dto import CreateTaskRequest
    _t, run_id = store.create_task_run(
        "owner1", CreateTaskRequest(instruction="挂死测试"))
    from app.mcp_servers import delegate_server
    monkeypatch.setattr(
        "app.agents.qoder_sdk_runner.sdk_status",
        lambda: {"available": True})
    base.set_delegate_hang_s(3.0)
    result = delegate_server._delegate_sync(
        "挂死任务", f"[run_id={run_id}][domain=general]")
    base.set_delegate_hang_s(0.0)
    assert "delegate_timeout" in result["degraded_reason"]
    assert result["conclusion"]  # 诚实收尾文案非空
    from app import agent_events
    types = [e["type"] for e in
             agent_events.list_events(run_id, after_seq=0, limit=200)]
    assert "delegate_guardrail_tripped" in types


def test_guardrail_delegate_limit_still_enforced():
    from app.codex_kernel import responses_router
    assert responses_router.MAX_DELEGATE_PER_TURN == 3
    body = {"input": [], "tools": [], "client_metadata": {}}
    kind, _payload = responses_router.plan_turn(body, "run_x")
    assert kind in ("plan", "final", "delegate_call", "delegate_final")
