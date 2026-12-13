import time
import pytest
from app import db
from app.tools_robust import ToolSpec, execute_tool, register_tool, list_specs
from app.agents.tools_registry import call_tool_robust, LOCAL_TOOLS


def _audit_events(run_id):
    return [e for e in db.list_trace(run_id) if e["event_type"] == "tool_audit"]


def test_registry_specs_have_robustness_fields(client):
    specs = {s["name"]: s for s in list_specs()}
    for name in LOCAL_TOOLS:
        s = specs[name]
        assert s["timeout_s"] > 0 and s["max_retries"] >= 0
        assert s["category"] in ("perception", "execution", "collaboration")
        assert s["permission_scope"], name


def test_flaky_tool_retries_then_succeeds(client):
    calls = {"n": 0}
    def flaky(x=1):
        calls["n"] += 1
        if calls["n"] < 3:
            raise RuntimeError("5xx upstream")
        return {"value": x * 10}
    spec = register_tool(ToolSpec(name="fake_flaky", fn=flaky, timeout_s=2,
                                  max_retries=3, backoff_base_s=0.01,
                                  permission_scope=("Scout",)))
    r = execute_tool(spec, agent="Scout", run_id="run-flaky", x=2)
    assert r.ok and r.value == {"value": 20} and r.retries == 2 and not r.degraded
    audits = _audit_events("run-flaky")
    assert audits and audits[-1]["payload"]["outcome"] == "ok"
    assert audits[-1]["payload"]["retries"] == 2
    assert audits[-1]["duration_ms"] is not None


def test_timeout_retries_then_demo_degradation(client):
    def slow():
        time.sleep(0.6)
        return {"late": True}
    spec = register_tool(ToolSpec(name="fake_slow", fn=slow, timeout_s=0.05,
                                  max_retries=1, backoff_base_s=0.01,
                                  permission_scope=("Scout",),
                                  demo_fallback={"items": [], "note": "demo"}))
    r = execute_tool(spec, agent="Scout", run_id="run-slow")
    assert r.ok and r.degraded and r.degradation == "demo"
    assert r.value["is_demo"] is True and "降级" in r.degradation_reason
    audits = _audit_events("run-slow")
    assert audits[-1]["payload"]["outcome"] == "degraded_demo"
    assert audits[-1]["payload"]["degraded"] is True


def test_failure_degrades_to_cache(client):
    state = {"fail": False}
    def sometimes():
        if state["fail"]:
            raise ConnectionError("down")
        return {"price": 42}
    spec = register_tool(ToolSpec(name="fake_cache", fn=sometimes, timeout_s=2,
                                  max_retries=1, backoff_base_s=0.01,
                                  permission_scope=("Scout",)))
    r1 = execute_tool(spec, agent="Scout", run_id="run-cache")
    assert r1.ok and r1.value == {"price": 42}
    state["fail"] = True
    r2 = execute_tool(spec, agent="Scout", run_id="run-cache")
    assert r2.ok and r2.degraded and r2.degradation == "cache" and r2.value == {"price": 42}
    assert _audit_events("run-cache")[-1]["payload"]["outcome"] == "degraded_cache"


def test_permission_denied_and_audited(client):
    spec = register_tool(ToolSpec(name="fake_scoped", fn=lambda: {"ok": 1},
                                  permission_scope=("Selector",)))
    r = execute_tool(spec, agent="Trend", run_id="run-perm")
    assert not r.ok and "permission_denied" in r.error
    audits = _audit_events("run-perm")
    assert audits and audits[-1]["payload"]["outcome"] == "permission_denied"


def test_idempotent_write_dedupes(client):
    calls = {"n": 0}
    def write_order(order_id="A1"):
        calls["n"] += 1
        return {"order_id": order_id, "seq": calls["n"]}
    spec = register_tool(ToolSpec(name="fake_write", fn=write_order,
                                  idempotent=True, category="execution",
                                  permission_scope=("Selector",)))
    r1 = execute_tool(spec, agent="Selector", run_id="run-idem",
                      idempotency_key="order-A1", order_id="A1")
    r2 = execute_tool(spec, agent="Selector", run_id="run-idem",
                      idempotency_key="order-A1", order_id="A1")
    assert r1.ok and r2.ok and r2.deduped and calls["n"] == 1
    assert r1.value == r2.value


def test_existing_tools_via_wrapper(client):
    ok = call_tool_robust("calc_profit", agent="Selector", price_cny=100.0, cost_cny=40.0)
    assert ok.ok and ok.value["unit_profit"] is not None
    denied = call_tool_robust("calc_profit", agent="Trend", price_cny=100.0, cost_cny=40.0)
    assert not denied.ok
