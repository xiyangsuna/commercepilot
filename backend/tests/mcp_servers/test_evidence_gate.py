"""证据硬门负向测试 + 逐域开关 + 审批桥故障写降级（P1b 交付 1/5）。"""
import json
from types import SimpleNamespace

import pytest

from app.mcp_servers import base


@pytest.fixture(autouse=True)
def _reset():
    base.reset_toggles_for_test()
    yield
    base.reset_toggles_for_test()


def test_gate_none_is_error_with_provenance():
    out = json.loads(base.gate("calc_profit", None))
    assert out["status"] == "error"
    assert out["provenance"]["source"] == "calc_profit"
    assert len(out["provenance"]["content_hash"]) == 64


def test_gate_needs_never_masquerades_as_ok():
    out = json.loads(base.gate(
        "sorftime_call", {"status": "needs_key", "message": "无 key"}))
    assert out["status"] == "needs_key"
    out2 = json.loads(base.gate(
        "send_dingtalk_card",
        {"ok": False, "status": "needs_config", "detail": "未配置"}))
    assert out2["status"] == "needs_config"


def test_gate_ok_value_passes():
    out = json.loads(base.gate("calc_profit", {"unit_profit": 1.0}))
    assert out["status"] == "ok"


def test_run_tool_gateway_failure_is_structured(monkeypatch):
    def fake(tool, args, scope="global", **kw):
        return SimpleNamespace(
            ok=False, value=None, error="上游 500",
            error_kind="tool_exception", suggested_action="换源",
            fallback_tools=("list_data_sources",))
    monkeypatch.setattr(base, "execute_catalog", fake)
    out = json.loads(base.run_tool("analyze_selection",
                                   {"keyword": "x"}, scope="t1"))
    assert out["status"] == "error"
    assert out["data"]["error_kind"] == "tool_exception"
    assert out["data"]["fallback_tools"] == ["list_data_sources"]
    assert out["provenance"]["content_hash"]


def test_run_tool_exception_is_structured(monkeypatch):
    def boom(tool, args, scope="global", **kw):
        raise RuntimeError("kaboom")
    monkeypatch.setattr(base, "execute_catalog", boom)
    out = json.loads(base.run_tool("calc_profit",
                                   {"price_cny": 1, "cost_cny": 1},
                                   scope="t2"))
    assert out["status"] == "error"
    assert "kaboom" in out["data"]["message"]


def test_domain_toggle_isolates_one_domain():
    base.set_server_enabled("support", False)
    out = json.loads(base.run_tool("triage_ticket", {"text": "快递没到"},
                                   scope="t3"))
    assert out["status"] == "needs_config"
    assert out["data"]["error_kind"] == "disabled"
    out2 = json.loads(base.run_tool(
        "calc_profit", {"price_cny": 29.9, "cost_cny": 12.0}, scope="t3"))
    assert out2["status"] == "ok"  # 其他域不受影响
    base.set_server_enabled("support", True)
    out3 = json.loads(base.run_tool("triage_ticket", {"text": "快递没到"},
                                    scope="t3"))
    assert out3["status"] == "ok"


def test_write_tool_draft_only_when_bridge_degraded(monkeypatch):
    calls = []

    def fake(tool, args, scope="global", **kw):
        calls.append(tool)
        return SimpleNamespace(ok=True, value={"sent": True}, error="",
                               error_kind="", suggested_action="",
                               fallback_tools=())
    monkeypatch.setattr(base, "execute_catalog", fake)
    base.set_bridge_healthy(False)
    out = json.loads(base.run_tool(
        "send_dingtalk_card", {"title": "t", "body": "b"}, scope="t4"))
    assert out["status"] == "draft_only" or \
        out["data"].get("status") == "draft_only"
    assert calls == []  # 写工具未执行
    # 读路径不受影响
    out2 = json.loads(base.run_tool("triage_ticket", {"text": "快递没到"},
                                    scope="t4"))
    assert out2["status"] == "ok"
    assert calls == ["triage_ticket"]


def test_quota_circuit_breaker(monkeypatch):
    def fake(tool, args, scope="global", **kw):
        return SimpleNamespace(ok=True, value={"ok": 1}, error="",
                               error_kind="", suggested_action="",
                               fallback_tools=())
    monkeypatch.setattr(base, "execute_catalog", fake)
    # send_* 配额 4（commit）
    for _ in range(4):
        out = json.loads(base.run_tool(
            "send_wecom_message", {"title": "t"}, scope="t5"))
        assert out["status"] == "ok"
    out = json.loads(base.run_tool("send_wecom_message",
                                   {"title": "t"}, scope="t5"))
    assert out["status"] == "needs_config"
    assert out["data"]["error_kind"] == "quota"
