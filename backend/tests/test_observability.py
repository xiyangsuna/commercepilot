"""v0.3 可观测测试：Langfuse env 门控、本地 trace 同 schema、分数与回放。"""
import pytest


@pytest.fixture()
def obs(client, monkeypatch):
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    monkeypatch.delenv("LANGFUSE_SECRET_KEY", raising=False)
    from app import observability
    observability.set_client_for_tests(None)
    observability._client_tried = False
    observability._schema_ready = None
    observability.ensure_observability_schema()
    yield observability
    observability.set_client_for_tests(None)
    observability._client_tried = False


def test_no_key_local_trace_replay(obs):
    assert obs.langfuse_enabled() is False
    assert obs.get_langfuse_client() is None
    ctx = obs.start_trace("run-obs-1", name="analysis", metadata={"q": "宠物"})
    ctx.event("tool_call", "Scout", {"tool": "domestic_price.search", "returned": 3},
              node="gather", duration_ms=12)
    ctx.event("judgment", "Trend", {"stage": "上升"}, node="analyze", duration_ms=5)
    ctx.score("citation_coverage", 0.9, comment="eval")
    ctx.end(status="completed", output={"verdict": "watch"})
    rep = obs.replay("run-obs-1")
    assert rep["total"] == 4  # start + 2 events + end
    assert rep["trace_id"] == ctx.trace_id
    types = [e["event_type"] for e in rep["events"]]
    assert types[0] == "trace_start" and types[-1] == "trace_end"
    ev = rep["events"][1]
    assert ev["executor"] == "rule" and ev["model"] == "rule-engine"
    assert ev["duration_ms"] == 12 and ev["node"] == "gather"
    assert rep["scores"][0]["name"] == "citation_coverage"
    assert rep["scores"][0]["value"] == 0.9


def test_rule_mode_cost_zero(obs):
    ctx = obs.start_trace("run-obs-2", name="x")
    ctx.event("generation", "Selector", {}, observation_type="generation",
              executor="rule", tokens_in=100, tokens_out=50, cost_usd=9.99)
    ctx.end()
    rep = obs.replay("run-obs-2")
    gen = [e for e in rep["events"] if e["event_type"] == "generation"][0]
    assert gen["cost_usd"] == 0.0 and gen["cost_note"] == "rule_zero"


class FakeObservation:
    def __init__(self, sink, name):
        self.sink, self.name = sink, name

    def update(self, **kw):
        self.sink.append(("update", self.name, kw))

    def end(self):
        self.sink.append(("end", self.name))


class FakeLangfuse:
    def __init__(self):
        self.calls = []

    def start_observation(self, name=None, as_type=None, trace_context=None, **kw):
        self.calls.append(("start_observation", name, as_type, trace_context))
        return FakeObservation(self.calls, name)

    def create_score(self, name=None, value=None, trace_id=None, comment=None):
        self.calls.append(("create_score", name, value, trace_id))

    def flush(self):
        self.calls.append(("flush",))


def test_langfuse_reporting_with_fake_client(obs, monkeypatch):
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-test")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-test")
    fake = FakeLangfuse()
    obs.set_client_for_tests(fake)
    assert obs.langfuse_enabled() is True
    ctx = obs.start_trace("run-obs-3", name="analysis")
    ctx.event("generation", "Selector", {"prompt": "x"}, observation_type="generation",
              executor="openai-sdk", model="gpt-4o-mini", tokens_in=10, tokens_out=5,
              cost_usd=0.001, cost_note="sdk_usage")
    ctx.score("hit_rate", 1.0)
    ctx.end(output={"ok": True})
    kinds = [c[0] for c in fake.calls]
    assert kinds.count("start_observation") == 2  # root + generation
    assert ("create_score", "hit_rate", 1.0, ctx.trace_id) in fake.calls
    assert ("flush",) in fake.calls
    # 本地仍有完整回放（双写）
    rep = obs.replay("run-obs-3")
    assert rep["total"] >= 3 and rep["langfuse_enabled"] is True


def test_langfuse_failure_does_not_break_run(obs, monkeypatch):
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-test")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-test")

    class BrokenLangfuse:
        def start_observation(self, **kw):
            raise RuntimeError("langfuse down")

        def create_score(self, **kw):
            raise RuntimeError("langfuse down")

        def flush(self):
            raise RuntimeError("langfuse down")

    obs.set_client_for_tests(BrokenLangfuse())
    ctx = obs.start_trace("run-obs-4", name="analysis")
    ctx.event("judgment", "Trend", {"stage": "上升"})
    ctx.score("x", 0.5)
    ctx.end()
    rep = obs.replay("run-obs-4")
    assert any(e["event_type"] == "langfuse_error" for e in rep["events"])
    assert any(e["event_type"] == "judgment" for e in rep["events"])


def test_metrics_five_items(client):
    from app.services.metrics import compute_metrics_from_events, compute_run_metrics
    events = [
        {"event_type": "plan", "duration_ms": 10, "cost_usd": 0.0, "cost_note": "rule_zero", "payload": {}},
        {"event_type": "tool_call", "duration_ms": 100, "cost_usd": 0.0, "payload": {"tool": "x"}},
        {"event_type": "judgment", "duration_ms": 50, "cost_usd": 0.0,
         "payload": {"structured": True, "structured_valid": False}},
        {"event_type": "decision", "duration_ms": 200, "cost_usd": 0.0, "payload": {}},
    ]
    claims = [{"text": "a", "evidence_ids": ["e1"]}, {"text": "b", "evidence_ids": [], "speculated": True}]
    m = compute_metrics_from_events(events, claims=claims, run_status="completed")
    assert m["success_rate"] == 1.0
    assert m["hallucination_rate_approx"] == 0.5
    assert m["latency_ms"]["p50"] == 50 and m["latency_ms"]["p95"] == 200
    assert m["cost_usd_per_run"] == 0.0
    assert m["structured_validation_failure_rate"] == 1.0

    r = client.post("/api/analysis/start", json={"question": "宠物智能喂食器现在入场晚不晚", "market": "both"})
    assert r.status_code == 200
    m2 = compute_run_metrics("analysis", r.json()["id"])
    assert m2["found"] is True and m2["success_rate"] == 1.0
    assert m2["cost_usd_per_run"] == 0.0 and "rule_zero" in m2["cost_notes"]
    assert m2["latency_ms"]["samples"] > 0
