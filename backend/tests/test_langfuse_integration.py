"""Langfuse 正式集成测试（mock client）：嵌套 trace 树、generation、

Critic/审批 score、评测 scores + Dataset 同步、离线兜底回放补传、
未配置时零影响。CI 无 Langfuse 服务时全绿（不触网）。
"""
import pytest


@pytest.fixture(autouse=True)
def _isolated_db(tmp_path, monkeypatch):
    monkeypatch.setenv("COMMERCEPILOT_DB_PATH", str(tmp_path / "test.db"))
    monkeypatch.setenv("COMMERCEPILOT_CHECKPOINT_PATH", str(tmp_path / "ckpt.db"))
    monkeypatch.setenv("SHOPME_OFFLINE", "1")
    for k in ("OPENAI_API_KEY", "DEEPSEEK_API_KEY", "DASHSCOPE_API_KEY",
              "LLM_API_KEY", "MUSE_BRIDGE", "SHOPME_API_KEY",
              "LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY"):
        monkeypatch.delenv(k, raising=False)
    from app import db, observability
    db.init_db()
    observability.set_client_for_tests(None)
    observability._client_tried = False
    observability._schema_ready = None
    yield
    observability.set_client_for_tests(None)
    observability._client_tried = False


class FakeObservation:
    _seq = 0

    def __init__(self, sink, name, as_type, trace_context, kw):
        FakeObservation._seq += 1
        self.id = f"obs-{FakeObservation._seq}"
        self.sink, self.name, self.as_type = sink, name, as_type
        self.trace_context = trace_context or {}
        self.kw = kw
        self.updates = []
        self.ended = False
        sink.append(self)

    def update(self, **kw):
        self.updates.append(kw)

    def end(self):
        self.ended = True


class FakeLangfuse:
    """记录观测树/分数/Dataset 的假客户端（与 SDK 3.15 调用面一致）。"""

    def __init__(self):
        self.observations = []
        self.scores = []
        self.datasets = {}
        self.dataset_items = []
        self.flushes = 0

    def start_observation(self, name=None, as_type=None, trace_context=None, **kw):
        return FakeObservation(self.observations, name, as_type, trace_context, kw)

    def create_score(self, name=None, value=None, trace_id=None, comment=None, **kw):
        self.scores.append({"name": name, "value": value, "trace_id": trace_id,
                            "comment": comment, **kw})

    def create_dataset(self, name=None, **kw):
        self.datasets[name] = kw
        return {"name": name}

    def create_dataset_item(self, dataset_name=None, id=None, **kw):
        self.dataset_items.append({"dataset_name": dataset_name, "id": id, **kw})
        return {"id": id}

    def flush(self):
        self.flushes += 1


@pytest.fixture()
def fake_lf(monkeypatch):
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-test")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-test")
    from app import observability
    fake = FakeLangfuse()
    observability.set_client_for_tests(fake)
    return fake


def _obs_by_name(fake, name):
    return [o for o in fake.observations if o.name == name]


# ------------------------------------------------------------------ 嵌套树

def test_nested_span_tree_and_local_parent_chain(fake_lf):
    from app import observability as obs
    ctx = obs.start_trace("run-lf-1", name="loop-deep_analysis")
    with ctx.span("round-1", input={"round": 1}) as rnd:
        with ctx.span("tool:search", as_type="tool", input={"q": "x"}) as tsp:
            tsp.set_output({"ok": True})
        ctx.event("loop_round", "LoopEngine", {"evidence_delta": 2}, node="loop")
        rnd.score("round_quality", 0.8)
    ctx.end(status="completed", output={"verdict": "go"})

    root = _obs_by_name(fake_lf, "loop-deep_analysis")[0]
    rnd = _obs_by_name(fake_lf, "round-1")[0]
    tool = _obs_by_name(fake_lf, "tool:search")[0]
    ev = _obs_by_name(fake_lf, "LoopEngine:loop_round")[0]
    assert rnd.trace_context["parent_span_id"] == root.id
    assert tool.trace_context["parent_span_id"] == rnd.id
    assert ev.trace_context["parent_span_id"] == rnd.id
    assert tool.as_type == "tool" and tool.ended and rnd.ended
    # span 级 score 挂 observation_id
    sc = [s for s in fake_lf.scores if s["name"] == "round_quality"][0]
    assert sc["observation_id"] == rnd.id and sc["trace_id"] == ctx.trace_id
    # 本地 parent_id 链可重建树
    rep = obs.replay("run-lf-1")
    spans = {e["payload"].get("name"): e for e in rep["events"]
             if e["event_type"] == "span"}
    assert spans["round-1"]["parent_id"] == "root"
    assert spans["tool:search"]["parent_id"] == spans["round-1"]["payload"]["span_id"]
    assert spans["round-1"]["payload"]["duration_ms"] is not None


def test_generation_carries_usage_cost_and_no_metric_double_count(fake_lf):
    from app import observability as obs
    from app.services.metrics import compute_metrics_from_events
    ctx = obs.start_trace("run-lf-2", name="loop", executor="llm", model="m1")
    with obs.activate(ctx):
        gen = obs.start_generation("gpt-x", input=[{"role": "user", "content": "hi"}],
                                   metadata={"provider": "openai"})
        gen.end(output="ok", tokens_in=120, tokens_out=30, cost_usd=0.002,
                cost_cny=0.014, latency_ms=250)
    ctx.end()
    g = _obs_by_name(fake_lf, "llm:gpt-x")[0]
    assert g.as_type == "generation" and g.kw["model"] == "gpt-x"
    upd = g.updates[-1]
    assert upd["usage_details"] == {"input": 120, "output": 30}
    assert upd["cost_details"] == {"total": 0.002}
    # 本地 generation 明细事件：列为 0（台账由 llm_usage 承担），payload 有真实用量
    rep = obs.replay("run-lf-2")
    gev = [e for e in rep["events"] if e["event_type"] == "llm_generation"][0]
    assert gev["tokens_in"] == 0 and gev["cost_usd"] == 0.0
    assert gev["payload"]["tokens_in"] == 120 and gev["payload"]["latency_ms"] == 250
    m = compute_metrics_from_events(rep["events"], run_status="completed")
    assert m["tokens"] == {"in": 0, "out": 0} and m["cost_usd_per_run"] == 0.0


def test_llm_client_emits_generation_with_mock_transport(fake_lf):
    """LLMClient 真实调用路径（mock 传输）在激活 trace 下产 generation。"""
    from app import observability as obs
    from app.agents.llm_client import LLMClient

    def transport(messages, tools, max_tokens):
        return {"choices": [{"message": {"content": "好的", "tool_calls": []},
                             "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 50, "completion_tokens": 10}}

    ctx = obs.start_trace("run-lf-3", name="loop", executor="llm", model="mock")
    client = LLMClient(transport=transport)
    with obs.activate(ctx):
        out = client.chat([{"role": "user", "content": "你好"}])
    ctx.end()
    assert out["content"] == "好的"
    gens = [o for o in fake_lf.observations if o.as_type == "generation"]
    assert len(gens) == 1
    assert gens[0].updates[-1]["usage_details"] == {"input": 50, "output": 10}
    rep = obs.replay("run-lf-3")
    assert any(e["event_type"] == "llm_generation" for e in rep["events"])


# ------------------------------------------------------------------ 循环全链路

def test_loop_run_produces_round_tool_critic_spans_and_scores(fake_lf):
    from app.agents.loop_engine import (LoopConfig, LoopTool, make_evidence,
                                        make_reflect_fn, run_loop_custom)

    def _conclude(state):
        ev_ids = [e["id"] for e in state.evidence if e.get("id")]
        claims = [{"text": "两源证据一致", "evidence_ids": ev_ids[:2]}] if ev_ids else []
        return ({"verdict": "done", "confidence": 0.87, "claims": claims},
                {"passed": True, "reasons": ["证据充分"], "challenges": []},
                "completed")

    counter = {"n": 0}

    def fn(state, **_args):
        counter["n"] += 1
        from app.agents.loop_engine import ToolOutcome
        src = "src-x" if counter["n"] % 2 else "src-y"  # 双独立源满足真实链路硬门
        ev = make_evidence(state.next_ev_seq(), "product", f"证据{counter['n']}",
                           src, key_numbers={"n": counter["n"]}, tool="novel")
        return ToolOutcome(ok=True, evidence=[ev], summary="ok")

    class Planner:
        mode = "rule"

        def cost_cny(self):
            return 0.0

        def plan(self, state, reflection):
            from app.agents.loop_engine import PlanAction
            return PlanAction(finish=False, tool_calls=[("novel", {})],
                              rationale="测试")

    tools = [LoopTool("novel", "新证据", ("product", "price"), fn)]
    run = run_loop_custom(tools, Planner(), make_reflect_fn(["product", "price"], tools),
                          _conclude, config=LoopConfig(max_steps=2, mode="rule"),
                          question="Langfuse 集成测试")
    assert run["status"] == "completed"
    names = [o.name for o in fake_lf.observations]
    assert "round-1" in names and "tool:novel" in names and "critic_gate" in names
    gate = _obs_by_name(fake_lf, "critic_gate")[0]
    assert gate.as_type == "guardrail"
    score_names = {(s["name"], s["value"]) for s in fake_lf.scores}
    assert ("critic_pass", 1.0) in score_names
    assert ("conclusion_confidence", 0.87) in score_names
    assert [s for s in fake_lf.scores if s["name"] == "critic_pass"][0][
        "observation_id"] == gate.id


# ------------------------------------------------------------------ 审批

def test_support_approval_records_span_and_score(fake_lf):
    from app.services.support import approve_ticket, make_ticket, reject_ticket
    t = make_ticket("包裹到哪了")
    approve_ticket(t["id"], "operator-x")
    names = [o.name for o in fake_lf.observations]
    assert "approval:support_ticket" in names
    sc = [s for s in fake_lf.scores if s["name"] == "human_approval"]
    assert sc and sc[0]["value"] == 1.0 and "operator-x" in sc[0]["comment"]

    t2 = make_ticket("要退货")
    reject_ticket(t2["id"], "operator-x", reason="信息不足")
    sc2 = [s for s in fake_lf.scores if s["name"] == "human_approval"]
    assert any(s["value"] == 0.0 for s in sc2)


# ------------------------------------------------------------------ 评测

def test_eval_run_reports_full_scores_and_syncs_dataset(fake_lf):
    from app.eval.runner import load_suite, run_eval
    report = run_eval(suites=["support"], persist=True)
    lf = report["langfuse"]
    assert lf["enabled"] is True
    for name in ("hit_rate", "violation_rate", "gold_agreement"):
        assert name in lf["scores_reported"]
    score_names = {s["name"] for s in fake_lf.scores}
    assert "hit_rate" in score_names and "support:hit_rate" in score_names
    suite_span = _obs_by_name(fake_lf, "suite:support")[0]
    assert suite_span.as_type == "evaluator"
    assert [s for s in fake_lf.scores if s["name"] == "support:hit_rate"][0][
        "observation_id"] == suite_span.id
    # Dataset 同步：数据集与条目数与黄金集一致
    assert "commercepilot-support" in fake_lf.datasets
    items = [i for i in fake_lf.dataset_items
             if i["dataset_name"] == "commercepilot-support"]
    assert len(items) == len(load_suite("support"))
    assert items[0]["id"].startswith("support:")
    assert items[0]["expected_output"] is not None


# ------------------------------------------------------------------ 离线兜底

def test_backfill_replays_offline_run_to_langfuse(fake_lf):
    from app import observability as obs
    # 先在无 client 时记录（离线兜底）：临时摘掉假 client
    obs.set_client_for_tests(None)
    obs._client_tried = True  # 模拟未配置（get 返回 None）
    ctx = obs.start_trace("run-lf-off", name="loop-deep_analysis")
    with ctx.span("round-1") as rnd:
        ctx.event("loop_round", "LoopEngine", {"evidence_delta": 1}, node="loop")
    ctx.score("critic_pass", 1.0)
    ctx.end(status="completed")
    # Langfuse 恢复后补传
    obs.set_client_for_tests(fake_lf)
    result = obs.backfill_run("run-lf-off")
    assert result["backfilled"] is True
    assert result["observations"] >= 2 and result["scores"] == 1
    names = [o.name for o in fake_lf.observations]
    assert "round-1" in names and "LoopEngine:loop_round" in names
    rnd = _obs_by_name(fake_lf, "round-1")[0]
    ev = _obs_by_name(fake_lf, "LoopEngine:loop_round")[0]
    assert ev.trace_context["parent_span_id"] == rnd.id
    # 二次补传跳过（防重复观测），force 可重传
    assert obs.backfill_run("run-lf-off")["reason"] == "already_backfilled"
    assert obs.backfill_run("run-lf-off", force=True)["backfilled"] is True


def test_backfill_without_langfuse_is_noop():
    from app import observability as obs
    ctx = obs.start_trace("run-lf-none", name="x")
    ctx.end()
    assert obs.backfill_run("run-lf-none")["reason"] == "langfuse_not_configured"
    assert obs.sync_eval_datasets()["enabled"] is False


# ------------------------------------------------------------------ 未配置零影响

def test_disabled_mode_local_only_no_errors():
    from app import observability as obs
    assert obs.langfuse_enabled() is False
    assert obs.get_langfuse_client() is None
    ctx = obs.start_trace("run-lf-off2", name="loop")
    with ctx.span("round-1") as rnd:
        rnd.score("critic_pass", 0.0)
        gen = ctx.generation("m", input=[])
        gen.end(output="x", tokens_in=1, tokens_out=1)
    ctx.end(status="completed")
    rep = obs.replay("run-lf-off2")
    types = [e["event_type"] for e in rep["events"]]
    assert "span" in types and "llm_generation" in types
    assert rep["scores"][0]["name"] == "critic_pass"
    assert rep["langfuse_trace_url"] is None
    st = obs.status()
    assert st["configured"] is False and st["host"]


def test_httpx_client_builder_survives_bad_no_proxy(monkeypatch):
    """回归：NO_PROXY 含异常条目时 SDK httpx 构造不崩（实测部署坑）。"""
    from app import observability as obs
    monkeypatch.setenv("NO_PROXY", "[::1],localhost,127.0.0.1")
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9999")
    c1 = obs._build_httpx_client("http://127.0.0.1:9011")  # loopback 直连
    c2 = obs._build_httpx_client("https://cloud.langfuse.com")  # 走代理
    assert c1 is not None and c2 is not None
    c1.close(); c2.close()
    st = obs.status()
    assert "client_error" in st and "client_ready" in st


def test_status_and_trace_url_with_project(monkeypatch, fake_lf):
    from app import observability as obs
    monkeypatch.setenv("LANGFUSE_PROJECT_ID", "proj-123")
    st = obs.status()
    assert st["configured"] is True
    assert st["traces_url"].endswith("/project/proj-123/traces")
    assert obs.trace_url("a" * 32).endswith(f"/project/proj-123/traces/{'a' * 32}")
