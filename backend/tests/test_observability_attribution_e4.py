"""E4 失败归因测试：环节五分类/资格判定/落表幂等/聚合/回流候选/
API 权限/无模型 key 诚实降级。"""
import pytest

from app import agent_events, agent_run_store as store, db
from app import observability_attribution as attr
from app.agent_dto import CreateTaskRequest
from app.codex_kernel import cost_ledger, engine_switch
from app.codex_kernel import observability_adapter as obs


@pytest.fixture()
def e4(client, monkeypatch):
    monkeypatch.delenv("CP_ATTRIBUTION_MODEL", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.setenv("CP_OBS_POLLER", "0")
    obs.stop_observer()
    obs._schema_ready = None
    attr._schema_ready = None
    obs.ensure_e1_schema()
    attr.ensure_attribution_schema()
    return client


def _run(goal="选品分析测试", terminal="completed", quality="partial",
         stop_reason="", events=(), evidence=0, cited=0, credits=5.0,
         budget_tripped=0, approvals=()):
    task_id, run_id = store.create_task_run(
        "owner1", CreateTaskRequest(instruction=goal))
    engine_switch.mark_run(run_id, task_id, "owner1", "codex")
    store.transition(run_id, "planning")
    store.transition(run_id, "running")
    ev_ids = []
    for i in range(evidence):
        ev_ids.append(store.add_evidence(run_id, {
            "source": f"src{i}", "summary": f"证据{i}",
            "payload": {"provenance": {"source": f"src{i}",
                                       "content_hash": "a" * 64}}}))
    for etype, payload in events:
        agent_events.emit(run_id, etype, payload,
                          agent_role="codex_kernel")
    if cited or quality:
        agent_events.emit(run_id, "conclusion.emitted", {
            "status": terminal, "quality": quality,
            "evidence_ids": ev_ids[:cited], "claims": [],
            "missing": []}, agent_role="codex_kernel")
    for status in approvals:
        c = db.conn()
        try:
            c.execute(
                "INSERT INTO agent_approvals(id, run_id, step_id, status,"
                " decided_by, created_at) VALUES(?,?,?,?,?,?)",
                (f"appr-{run_id[:8]}-{status}-{len(status)}", run_id,
                 "draft", status, "admin", "2026-12-23T00:00:00+00:00"))
            c.commit()
        finally:
            c.close()
    cost_ledger.record_run_cost(
        run_id, task_id=task_id, owner_id="owner1", credits=credits,
        delegate_calls=1, evidence_count=evidence,
        result_quality=quality, terminal_state=terminal,
        budget_tripped=budget_tripped)
    store.transition(run_id, terminal, result_quality=quality,
                     stop_reason=stop_reason or None)
    return run_id


PLAN = ("plan_updated", {"plan": [{"step": "取证"}, {"step": "结论"}]})
TOOL_OK = ("item_completed", {"item_type": "mcpToolCall",
                              "tool": "selection.analyze",
                              "status": "completed", "duration_ms": 100})
TOOL_FAIL = ("item_completed", {"item_type": "mcpToolCall",
                                "tool": "selection.analyze",
                                "status": "failed", "duration_ms": 100})


def test_intent_clarification_timeout(e4):
    run_id = _run(terminal="failed", quality="not_applicable",
                  stop_reason="clarification_timeout")
    out = attr.attribute_run(run_id)
    assert out["attributed"] and out["category"] == "intent"


def test_decomposition_plan_validation(e4):
    run_id = _run(terminal="failed", quality="not_applicable",
                  stop_reason="plan_validation_failed")
    assert attr.attribute_run(run_id)["category"] == "decomposition"


def test_tool_errors_no_evidence(e4):
    run_id = _run(events=[PLAN, TOOL_FAIL, TOOL_FAIL], evidence=0)
    out = attr.attribute_run(run_id)
    assert out["category"] == "tool"
    detail = attr.detail(run_id)
    assert any(r["kind"] == "event_seq"
               for r in detail["evidence_refs"])


def test_evidence_insufficient(e4):
    run_id = _run(quality="insufficient_evidence",
                  events=[PLAN, TOOL_OK], evidence=1, cited=0)
    out = attr.attribute_run(run_id)
    assert out["category"] == "evidence"
    assert "evidence_gap" in out["tags"]


def test_evidence_critic_invalid_refs(e4):
    run_id = _run(events=[PLAN, TOOL_OK,
                          ("critic_rejected",
                           {"invalid_refs": ["ev_x"], "action": "downgrade",
                            "reasons": ["invalid_ref"]})],
                  evidence=2, cited=1)
    out = attr.attribute_run(run_id)
    assert out["category"] == "evidence"
    assert "evidence_gap" in out["tags"]


def test_conclusion_approval_rejected(e4):
    run_id = _run(events=[PLAN, TOOL_OK], evidence=3, cited=2,
                  approvals=("rejected",))
    out = attr.attribute_run(run_id)
    assert out["category"] == "conclusion"
    assert "approval_rejected" in out["tags"]


def test_conclusion_approval_timeout(e4):
    run_id = _run(events=[PLAN, TOOL_OK], evidence=3, cited=2,
                  stop_reason="approval_timeout",
                  approvals=("expired",))
    out = attr.attribute_run(run_id)
    assert out["category"] == "conclusion"
    assert "approval_timeout" in out["tags"]


def test_budget_tripped_tag(e4):
    run_id = _run(events=[PLAN, TOOL_OK], evidence=3, cited=2,
                  stop_reason="budget_exceeded", budget_tripped=1)
    out = attr.attribute_run(run_id)
    assert out["category"] == "conclusion"
    assert "budget_tripped" in out["tags"]


def test_unknown_no_signal(e4):
    run_id = _run(terminal="failed", quality="not_applicable",
                  events=[PLAN, TOOL_OK], evidence=2, cited=1)
    out = attr.attribute_run(run_id)
    assert out["category"] == "unknown"
    assert out["confidence"] < 0.5


def test_verified_clean_not_attributed(e4):
    run_id = _run(quality="verified", events=[PLAN, TOOL_OK],
                  evidence=3, cited=3)
    out = attr.attribute_run(run_id)
    assert out["attributed"] is False
    assert out["reason"] == "not_eligible"
    assert attr.detail(run_id) is None


def test_waiting_approval_not_attributed(e4):
    run_id = _run(terminal="waiting_approval", quality="partial",
                  events=[PLAN, TOOL_OK], evidence=2, cited=1)
    assert attr.attribute_run(run_id)["attributed"] is False


def test_idempotent_and_manual_kept(e4):
    run_id = _run(events=[PLAN, TOOL_OK], evidence=1, cited=0)
    first = attr.attribute_run(run_id)
    assert first["attributed"]
    again = attr.attribute_run(run_id)
    assert again["reason"] == "already_attributed"
    c = db.conn()
    try:
        c.execute("UPDATE run_failure_attribution SET method='manual',"
                  " category='intent' WHERE run_id=?", (run_id,))
        c.commit()
    finally:
        c.close()
    kept = attr.attribute_run(run_id)
    assert kept["reason"] == "manual_kept"
    assert attr.detail(run_id)["category"] == "intent"


def test_model_not_configured_honest(e4, monkeypatch):
    monkeypatch.setenv("CP_ATTRIBUTION_MODEL", "1")
    status = attr.model_status()
    assert status["state"] == "not_configured"
    run_id = _run(events=[PLAN, TOOL_OK], evidence=1, cited=0)
    out = attr.attribute_run(run_id)
    assert out["method"] == "auto_rule"
    assert attr.detail(run_id)["model_status"] == "not_configured"


def test_aggregate_distribution_and_backfill(e4):
    _run(quality="insufficient_evidence", events=[PLAN, TOOL_OK],
         evidence=1)
    _run(events=[PLAN, TOOL_FAIL, TOOL_FAIL], evidence=0)
    _run(quality="verified", events=[PLAN, TOOL_OK], evidence=3, cited=3)
    result = attr.backfill(limit=50)
    assert result["scanned"] == 3
    assert result["attributed"] == 2
    assert result["skipped"] == 1
    agg = attr.aggregate(limit=10)
    assert agg["total_attributed"] == 2
    assert agg["terminal_codex_runs"] == 3
    counts = {d["category"]: d["count"] for d in agg["distribution"]}
    assert counts["evidence"] == 1 and counts["tool"] == 1
    assert sum(counts.values()) == agg["items_total"] == 2


def test_candidates_generate_dedupe_and_trace(e4, tmp_path, monkeypatch):
    monkeypatch.setattr(attr, "_candidates_path",
                        lambda: tmp_path / "attribution_candidates.jsonl")
    run_id = _run(goal="真实失败样本目标", quality="insufficient_evidence",
                  events=[PLAN, TOOL_OK], evidence=1)
    attr.attribute_run(run_id)
    first = attr.generate_candidates(run_ids=[run_id])
    assert first["added_count"] == 1
    cand = first["added"][0]
    assert cand["source_run_id"] == run_id
    assert cand["status"] == "pending_review"
    assert cand["goal"] == "真实失败样本目标"
    second = attr.generate_candidates(run_ids=[run_id])
    assert second["added_count"] == 0
    assert second["existed_count"] == 1
    assert attr.detail(run_id)["candidate_generated"] is True
    listed = attr.list_candidates()
    assert listed["total"] == 1
    lines = (tmp_path / "attribution_candidates.jsonl") \
        .read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 1


def test_e1_consume_triggers_attribution(e4):
    run_id = _run(events=[PLAN, TOOL_OK], evidence=1, cited=0)
    out = obs.consume_run(run_id)
    assert out["observed"] is True
    detail = attr.detail(run_id)
    assert detail is not None
    assert detail["replay"]["timeline_count"] > 0
    assert detail["replay"]["scores"]


def test_api_admin_flow(e4):
    run_id = _run(quality="insufficient_evidence",
                  events=[PLAN, TOOL_OK], evidence=1)
    r = e4.get("/api/observability/attribution")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["total_attributed"] >= 1
    assert sum(d["count"] for d in body["distribution"]) \
        == body["total_attributed"]
    r = e4.get(f"/api/observability/attribution/{run_id}")
    assert r.status_code == 200
    assert r.json()["category"] == "evidence"
    r = e4.post("/api/observability/attribution/candidates",
                json={"run_ids": [run_id]})
    assert r.status_code == 200, r.text
    assert r.json()["added_count"] == 1
    r = e4.get("/api/observability/attribution/candidates")
    assert r.status_code == 200 and r.json()["total"] == 1
    r = e4.get("/api/observability/attribution/nonexistent-run")
    assert r.status_code == 404


def test_api_operator_forbidden(operator_client, monkeypatch):
    monkeypatch.setenv("CP_OBS_POLLER", "0")
    attr._schema_ready = None
    r = operator_client.get("/api/observability/attribution")
    assert r.status_code == 403


def test_api_anon_unauthorized(anon_client, monkeypatch):
    monkeypatch.setenv("CP_OBS_POLLER", "0")
    attr._schema_ready = None
    r = anon_client.get("/api/observability/attribution")
    assert r.status_code == 401
