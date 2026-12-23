"""E1 观测接 Codex 测试：离线消费双写/幂等/五指标/data_time/
v_run_cost/覆盖率/无 key 诚实标注/观测失败隔离/面板接口。"""
import pytest

from app import agent_events, agent_run_store as store, db, observability
from app.agent_dto import CreateTaskRequest
from app.codex_kernel import cost_ledger, engine_switch
from app.codex_kernel import observability_adapter as obs


@pytest.fixture()
def e1(client, monkeypatch):
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    monkeypatch.delenv("LANGFUSE_SECRET_KEY", raising=False)
    monkeypatch.setenv("CP_OBS_POLLER", "0")
    obs.stop_observer()
    observability.set_client_for_tests(None)
    observability._client_tried = False
    observability._schema_ready = None
    obs._schema_ready = None
    obs.ensure_e1_schema()
    yield obs
    observability.set_client_for_tests(None)
    observability._client_tried = False


def _make_codex_run(quality="verified", credits=9.9, terminal="completed"):
    task_id, run_id = store.create_task_run(
        "owner1", CreateTaskRequest(instruction="选品分析测试"))
    engine_switch.mark_run(run_id, task_id, "owner1", "codex")
    store.transition(run_id, "planning")
    store.transition(run_id, "running")
    agent_events.emit(run_id, "plan_updated",
                      {"plan": [{"step": "取证"}, {"step": "结论"}]},
                      agent_role="codex_kernel")
    agent_events.emit(run_id, "reasoning_delta",
                      {"text_delta": "思考中"}, agent_role="codex_kernel")
    agent_events.emit(run_id, "message_delta",
                      {"text_delta": "结论生成中"}, agent_role="codex_kernel")
    ev_ids = []
    for i, src in enumerate(("domestic_price.search", "hotspots.list",
                             "selection.analyze")):
        ev_ids.append(store.add_evidence(run_id, {
            "source": src, "summary": f"证据{i}",
            "payload": {"provenance": {
                "source": src,
                "data_time": "2026-12-22T08:00:00+00:00",
                "content_hash": "a" * 64}}}))
        agent_events.emit(run_id, "item_completed", {
            "item_type": "mcpToolCall", "tool": src, "status": "completed",
            "duration_ms": 120 + i * 30}, agent_role="codex_kernel")
    agent_events.emit(run_id, "critic.completed",
                      {"passed": True, "cited_refs": ev_ids,
                       "independent_source_count": 3},
                      agent_role="codex_kernel")
    agent_events.emit(run_id, "conclusion.emitted", {
        "status": "completed", "verdict": "建议上架",
        "quality": quality, "evidence_ids": ev_ids,
        "claims": [{"text": "建议上架", "evidence_ids": ev_ids,
                    "speculated": False}], "missing": []},
        agent_role="codex_kernel")
    cost_ledger.record_run_cost(
        run_id, task_id=task_id, owner_id="owner1", credits=credits,
        delegate_calls=1, evidence_count=len(ev_ids),
        result_quality=quality, terminal_state=terminal)
    engine_switch.update_run_map(run_id, credits=credits,
                                 first_content_s=0.8, max_silence_s=2.5,
                                 terminal_state=terminal)
    store.transition(run_id, terminal, result_quality=quality)
    return run_id, ev_ids


def test_consume_run_local_double_write(e1):
    run_id, _ = _make_codex_run()
    out = e1.consume_run(run_id)
    assert out["observed"] is True
    assert out["langfuse_status"] == "not_configured_local_only"
    rep = observability.replay(run_id)
    types = [e["event_type"] for e in rep["events"]]
    assert types[0] == "trace_start" and types[-1] == "trace_end"
    assert "tool_call" in types and "conclusion" in types
    assert "critic.completed" in types
    # delta 聚合为一条 span，不逐条落
    assert types.count("reasoning_delta") == 1
    assert types.count("message_delta") == 1
    # seq 自 1 连续、trace_id 一致
    assert [e["seq"] for e in rep["events"]] == list(
        range(1, len(rep["events"]) + 1))
    assert len({e["trace_id"] for e in rep["events"]}) == 1
    scores = {s["name"]: s["value"] for s in rep["scores"]}
    assert scores["run_success"] == 1.0
    assert scores["result_quality_score"] == 1.0
    assert scores["evidence_count"] == 3.0
    assert scores["credits"] == 9.9
    assert scores["critic_pass"] == 1.0
    assert scores["first_content_ms"] == 800.0
    # 五指标齐备
    m = out["metrics"]
    for key in ("success_rate", "hallucination_rate_approx", "latency_ms",
                "cost_usd_per_run", "structured_validation_failure_rate",
                "credits_per_run"):
        assert key in m
    assert m["success_rate"] == 1.0
    assert m["hallucination_rate_approx"] == 0.0
    assert m["credits_per_run"] == 9.9
    assert m["latency_ms"]["samples"] > 0


def test_consume_idempotent_and_replay_integrity(e1):
    run_id, _ = _make_codex_run()
    first = e1.consume_run(run_id)
    second = e1.consume_run(run_id)
    assert second["reason"] == "already_observed"
    forced = e1.consume_run(run_id, force=True)
    assert forced["trace_events"] == first["trace_events"]
    assert forced["scores"] == first["scores"]
    rep = observability.replay(run_id)
    assert rep["total"] == first["trace_events"]
    assert len(rep["scores"]) == first["scores"]  # 不重复累积
    verify = observability.verify_replay(run_id)
    assert verify["completeness"] == 1.0, verify


def test_coverage_and_consume_pending(e1):
    run_a, _ = _make_codex_run()
    run_b, _ = _make_codex_run(quality="partial", credits=5.0)
    cov = e1.coverage()
    assert cov["total_terminal_codex_runs"] == 2
    assert cov["observed_runs"] == 0
    result = e1.consume_pending()
    assert result["consumed"] == 2 and result["failed"] == 0
    cov = e1.coverage()
    assert cov["coverage_rate"] == 1.0
    assert cov["coverage_label"] == "2/2"
    # 再次追赶无 pending
    assert e1.consume_pending()["pending"] == 0
    assert run_a != run_b


def test_data_time_column_backfilled(e1):
    run_id, ev_ids = _make_codex_run()
    e1.consume_run(run_id)
    c = db.conn()
    rows = c.execute(
        "SELECT evidence_id, data_time FROM agent_evidence"
        " WHERE run_id=?", (run_id,)).fetchall()
    c.close()
    assert len(rows) == 3
    assert all(r["data_time"] == "2026-12-22T08:00:00+00:00"
               for r in rows)
    # data_time 可直接查列过滤
    c = db.conn()
    n = c.execute(
        "SELECT COUNT(*) FROM agent_evidence"
        " WHERE data_time >= '2026-12-22'").fetchone()[0]
    c.close()
    assert n >= 3


def test_v_run_cost_unified(e1):
    run_id, _ = _make_codex_run()
    e1.consume_run(run_id)
    # harness run：budget 结算 credits
    _t, h_run = store.create_task_run(
        "owner1", CreateTaskRequest(instruction="旧路径任务"))
    store.settle_budget(h_run, credits_actual=3.25)
    c = db.conn()
    rows = {r["run_id"]: {k: r[k] for k in r.keys()} for r in c.execute(
        "SELECT * FROM v_run_cost WHERE run_id IN (?,?)",
        (run_id, h_run)).fetchall()}
    c.close()
    assert rows[run_id]["engine"] == "codex"
    assert rows[run_id]["credits"] == 9.9
    assert rows[run_id]["credits_source"] == "codex_cost_ledger"
    assert rows[run_id]["evidence_count"] == 3
    assert "路由层" in rows[run_id]["token_note"]
    assert rows[h_run]["credits"] == 3.25
    assert rows[h_run]["credits_source"] == "harness_budget_settle"


def test_no_key_honest_label(e1):
    status = observability.status()
    assert status["configured"] is False
    assert status["connection_state"] == "not_configured"
    assert "未连通" in status["connection_label"]


def test_langfuse_reported_once_with_fake_client(e1, monkeypatch):
    monkeypatch.setenv("LANGFUSE_PUBLIC_KEY", "pk-test")
    monkeypatch.setenv("LANGFUSE_SECRET_KEY", "sk-test")

    class FakeObs:
        id = "obs-1"

        def update(self, **kw):
            pass

        def end(self):
            pass

    class FakeLF:
        def __init__(self):
            self.observations = 0
            self.scores = 0

        def start_observation(self, **kw):
            self.observations += 1
            return FakeObs()

        def create_score(self, **kw):
            self.scores += 1

        def flush(self):
            pass

    fake = FakeLF()
    observability.set_client_for_tests(fake)
    run_id, _ = _make_codex_run()
    out = e1.consume_run(run_id)
    assert out["langfuse_status"] == "reported"
    assert fake.observations > 0 and fake.scores > 0
    obs_count = fake.observations
    # 重消费不重复上报
    e1.consume_run(run_id, force=True)
    assert fake.observations == obs_count


def test_observation_failure_isolated(e1, monkeypatch):
    run_a, _ = _make_codex_run()
    run_b, _ = _make_codex_run()
    real = e1.consume_run

    def flaky(run_id, force=False):
        if run_id == run_a:
            raise RuntimeError("观测注入故障")
        return real(run_id, force=force)

    monkeypatch.setattr(e1, "consume_run", flaky)
    result = e1.consume_pending()
    assert result["failed"] == 1 and result["consumed"] == 1
    # 任务终态不受观测失败影响，错误留痕
    assert store.get_run(run_a)["run_status"] == "completed"
    c = db.conn()
    err = c.execute(
        "SELECT error FROM codex_observation_state WHERE run_id=?",
        (run_a,)).fetchone()[0]
    c.close()
    assert "观测注入故障" in err
    # 修复后可补消费至覆盖 100%
    monkeypatch.setattr(e1, "consume_run", real)
    assert e1.consume_pending()["coverage"]["coverage_rate"] == 1.0
    assert run_b


def test_non_terminal_and_non_codex_skipped(e1):
    _t, run_id = store.create_task_run(
        "owner1", CreateTaskRequest(instruction="未终态"))
    engine_switch.mark_run(run_id, _t, "owner1", "codex")
    out = e1.consume_run(run_id)
    assert out["observed"] is False and out["reason"] == "not_terminal"
    _t2, h_run = store.create_task_run(
        "owner1", CreateTaskRequest(instruction="旧路径"))
    out = e1.consume_run(h_run)
    assert out["observed"] is False and out["reason"] == "not_codex_run"


def test_panel_api(e1, client):
    run_id, _ = _make_codex_run()
    resp = client.get("/api/observability/panel")
    assert resp.status_code == 200
    data = resp.json()
    # 面板打开同步追赶：覆盖率 100%
    assert data["coverage"]["coverage_rate"] == 1.0
    assert data["five_metrics"]["runs"] >= 1
    assert data["cost"]["credits_per_verified"] == 9.9
    assert data["cost"]["cost_cny_estimate"] is None  # 未配汇率不编造
    assert data["evidence_freshness"]["data_time_coverage"] == 1.0
    assert data["langfuse"]["connection_state"] == "not_configured"
    recent = {r["run_id"]: r for r in data["recent_runs"]}
    assert recent[run_id]["trace_event_count"] > 0
    assert recent[run_id]["score_count"] > 0
    assert "未连通" in recent[run_id]["langfuse_label"]
    resp = client.post("/api/observability/consume")
    assert resp.status_code == 200
    assert resp.json()["coverage"]["coverage_rate"] == 1.0
