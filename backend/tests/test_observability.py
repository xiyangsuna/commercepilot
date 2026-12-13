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


def test_replay_real_analysis_run_complete(client):
    """模块B复核：真实深度分析运行的回放样本完整（节点/工具/结构化/五指标）。"""
    from app import observability
    r = client.post("/api/analysis/start", json={"question": "宠物智能喂食器现在入场晚不晚", "market": "both"})
    assert r.status_code == 200
    aid = r.json()["id"]
    rep = observability.replay(aid)
    assert rep["total"] > 0 and rep["trace_id"] == aid
    types = [e["event_type"] for e in rep["events"]]
    assert "tool_call" in types and "judgment" in types and "structured_output" in types
    nodes = {e["node"] for e in rep["events"]}
    assert {"gather", "analyze"} <= nodes
    seqs = [e["seq"] for e in rep["events"]]
    assert seqs == sorted(seqs) and len(seqs) == len(set(seqs))
    m = rep["metrics"]
    for key in ("success_rate", "hallucination_rate_approx", "latency_ms",
                "cost_usd_per_run", "structured_validation_failure_rate"):
        assert key in m
    assert m["structured_attempts"] > 0  # 结构化校验真实计数（非恒 0 占位）
    assert m["latency_ms"]["samples"] > 0
    # 回放 API（trace 端点）与 replay() 同源一致
    api = client.get(f"/api/analysis/{aid}/trace").json()
    assert api["total"] == rep["total"]
    # 分析响应自带五指标
    assert r.json()["metrics"]["structured_attempts"] == m["structured_attempts"]


def test_team_approval_events_in_replay(client):
    """模块B复核：团队运行的审批门事件进入轨迹回放。"""
    from app import observability
    r = client.post("/api/team/run", json={"goal": "帮我处理一个退货客服工单", "market": "all"})
    assert r.status_code == 200
    d = r.json()
    assert d["status"] == "awaiting_approval"
    rep = observability.replay(d["run_id"])
    types = [e["event_type"] for e in rep["events"]]
    assert "step" in types and "approval_requested" in types
    rr = client.post(f"/api/team/runs/{d['run_id']}/resume", json={"decision": "approve"})
    assert rr.status_code == 200
    rep2 = observability.replay(d["run_id"])
    types2 = [e["event_type"] for e in rep2["events"]]
    assert "approval_decided" in types2 and "run_completed" in types2
    assert rep2["metrics"]["success_rate"] == 1.0


def test_replay_fixture_sample_complete():
    """模块B证据样本（tests/fixtures/trace_replay_sample.json）结构完整性。"""
    import json
    from pathlib import Path
    fx = Path(__file__).parent / "fixtures" / "trace_replay_sample.json"
    data = json.loads(fx.read_text(encoding="utf-8"))
    rep = data["analysis"]["replay"]
    types = [e["event_type"] for e in rep["events"]]
    assert "tool_call" in types and "structured_output" in types and "judgment" in types
    assert rep["total"] == len(rep["events"]) > 0
    assert rep["trace_id"]
    for key in ("success_rate", "hallucination_rate_approx", "latency_ms",
                "cost_usd_per_run", "structured_validation_failure_rate"):
        assert key in rep["metrics"]
    assert rep["metrics"]["structured_attempts"] == types.count("structured_output")


def test_pipeline_approval_events_in_replay(client, monkeypatch):
    """模块B复核：Pipeline 三审批门事件（requested/decided）进入轨迹回放。"""
    from app import observability
    from tests.fakes import FakeProvider, install_fake
    install_fake(monkeypatch, FakeProvider(mode="rich"))
    p = client.post("/api/pipeline/start",
                    json={"category": "宠物喂食器", "market": "domestic", "budget_cny": 10000}).json()
    pid = p["id"]
    for gate in ("selection_go", "listing_final", "launch_plan"):
        p = client.post(f"/api/pipeline/{pid}/approve",
                        json={"gate": gate, "decision": "approve"}).json()
    assert p["status"] == "completed"
    rep = observability.replay(pid)
    types = [e["event_type"] for e in rep["events"]]
    assert types.count("approval_requested") == 3
    assert types.count("approval_decided") == 3
    assert "artifact_saved" in types and "run_completed" in types
    gates = [e["payload"]["gate"] for e in rep["events"] if e["event_type"] == "approval_decided"]
    assert gates == ["selection_go", "listing_final", "launch_plan"]
