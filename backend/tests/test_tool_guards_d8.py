"""D8 护栏下沉定向测试（批 7）：fencing/provenance/caps 在 execute_tool
内闭环，CP_TOOL_GUARD_MODE=audit 只记录不拦截、enforce 拦截。

另含 MCP registry approval_mode 从 ToolSpec.approval_required 派生的
等价性断言（commit→prompt 既有映射不变）。
"""
import pytest

from app import agent_run_store as store
from app.agent_dto import BudgetSpec, CreateTaskRequest
from app.tools_robust import (
    GUARD_AUDIT_LOG, ToolSpec, execute_tool, guard_audit_records,
    register_tool,
)


def _probe(name, fn=None, **kw):
    spec = ToolSpec(name=name, fn=fn or (lambda **k: {"ok": True}),
                    description="D8 护栏探针", timeout_s=5.0,
                    max_retries=0, **kw)
    return register_tool(spec)


@pytest.fixture(autouse=True)
def _clear_guard_log():
    GUARD_AUDIT_LOG.clear()
    yield
    GUARD_AUDIT_LOG.clear()


def _make_run():
    _t, run_id = store.create_task_run(
        "alice", CreateTaskRequest(instruction="D8 护栏定向测试",
                                   budget=BudgetSpec()))
    return run_id


# ---------------------------------------------------------------- fencing
def test_fencing_mismatch_audit_records_only(client, monkeypatch):
    monkeypatch.setenv("CP_TOOL_GUARD_MODE", "audit")
    run_id = _make_run()
    _probe("d8.probe_fencing")
    res = execute_tool("d8.probe_fencing", run_id=run_id,
                       fencing_token=999)
    assert res.ok  # audit：只记录不拦截
    assert guard_audit_records("fencing")


def test_fencing_mismatch_enforce_rejected(client, monkeypatch):
    monkeypatch.setenv("CP_TOOL_GUARD_MODE", "enforce")
    run_id = _make_run()
    _probe("d8.probe_fencing2")
    res = execute_tool("d8.probe_fencing2", run_id=run_id,
                       fencing_token=999)
    assert not res.ok
    assert res.error_kind == "blocked"
    recs = [r for r in guard_audit_records("fencing") if r["enforced"]]
    assert recs


def test_fencing_match_enforce_passes(client, monkeypatch):
    monkeypatch.setenv("CP_TOOL_GUARD_MODE", "enforce")
    run_id = _make_run()
    current = store.get_run(run_id)["fencing_token"]
    _probe("d8.probe_fencing3", result_provenance="d8.probe")
    res = execute_tool("d8.probe_fencing3", run_id=run_id,
                       fencing_token=current)
    assert res.ok


# ---------------------------------------------------------------- caps
def test_caps_enforce_rejected(monkeypatch):
    monkeypatch.setenv("CP_TOOL_GUARD_MODE", "enforce")
    _probe("d8.probe_caps", result_provenance="d8.probe")
    res = execute_tool("d8.probe_caps",
                       run_budget={"max_tool_calls": 2,
                                   "tool_calls_used": 2})
    assert not res.ok
    assert res.error_kind == "budget_exceeded"


def test_caps_audit_records_only(monkeypatch):
    monkeypatch.setenv("CP_TOOL_GUARD_MODE", "audit")
    _probe("d8.probe_caps2", result_provenance="d8.probe")
    res = execute_tool("d8.probe_caps2",
                       run_budget={"max_tool_calls": 2,
                                   "tool_calls_used": 2})
    assert res.ok
    assert [r for r in guard_audit_records("caps")
            if "caps 超限" in r["detail"]]


# ---------------------------------------------------------------- provenance
def test_provenance_missing_enforce_marks_and_blocks_evidence(monkeypatch):
    monkeypatch.setenv("CP_TOOL_GUARD_MODE", "enforce")
    _probe("d8.probe_prov")
    res = execute_tool("d8.probe_prov")
    assert res.ok
    assert res.provenance_missing is True
    assert res.value["_provenance_missing"] is True
    assert res.value["_evidence_blocked"] is True
    assert guard_audit_records("provenance")


def test_provenance_missing_audit_marks_without_value_mutation(monkeypatch):
    monkeypatch.setenv("CP_TOOL_GUARD_MODE", "audit")
    _probe("d8.probe_prov2")
    res = execute_tool("d8.probe_prov2")
    assert res.ok and res.provenance_missing is True
    assert "_provenance_missing" not in res.value


def test_provenance_declared_spec_passes(monkeypatch):
    monkeypatch.setenv("CP_TOOL_GUARD_MODE", "enforce")
    _probe("d8.probe_prov3", result_provenance="d8.declared_source")
    res = execute_tool("d8.probe_prov3")
    assert res.ok and res.provenance_missing is False
    assert res.provenance["source"] == "d8.declared_source"


def test_provenance_value_metadata_passes(monkeypatch):
    monkeypatch.setenv("CP_TOOL_GUARD_MODE", "enforce")
    _probe("d8.probe_prov4",
           fn=lambda **k: {"data": 1, "provenance": {
               "source": "mcp.gate", "data_time": "2026-12-31T00:00:00Z",
               "content_hash": "abc"}})
    res = execute_tool("d8.probe_prov4")
    assert res.ok and res.provenance_missing is False
    assert res.provenance["source"] == "mcp.gate"


# ---------------------------------------------------------------- MCP provenance 包装
def test_mcp_gate_always_attaches_provenance():
    """D8 三路径同效（MCP 侧）：base.gate 对 ok/needs/error 三态结果
    一律附 provenance{source, data_time, content_hash}。"""
    import json

    from app.mcp_servers.base import gate
    for value in ({"a": 1}, {"status": "needs_key"},
                  {"status": "error", "message": "x"}, [1, 2], "text"):
        out = json.loads(gate("d8.some_tool", value))
        prov = out["provenance"]
        assert prov["source"] == "d8.some_tool"
        assert prov["data_time"]
        assert len(prov["content_hash"]) == 64


# ---------------------------------------------------------------- registry 派生
def test_registry_approval_mode_derived_from_toolspec():
    from app.mcp_servers import registry
    tools = registry.all_tools()
    assert tools  # 目录非空
    for name, spec in tools.items():
        if spec["side_effect"] == "commit":
            # commit→prompt 既有映射保持行为等价
            assert spec["approval_mode"] == "prompt", name
        else:
            assert spec["approval_mode"] == "approve", name


def test_registry_approval_mode_helper_reads_approval_required():
    from app.mcp_servers.registry import _approval_mode_for

    class _Spec:
        def __init__(self, ar, side):
            self.approval_required = ar
            self.side_effect = side

    assert _approval_mode_for(_Spec(True, "read")) == "prompt"
    assert _approval_mode_for(_Spec(False, "read")) == "approve"
    assert _approval_mode_for(_Spec(False, "draft")) == "approve"
    assert _approval_mode_for(_Spec(True, "commit")) == "prompt"
    # 存量 commit 规格（声明由 side_effect 蕴含）等价映射不变
    assert _approval_mode_for(_Spec(False, "commit")) == "prompt"
