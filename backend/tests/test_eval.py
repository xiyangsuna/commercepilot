"""v0.3 评估测试：黄金集/多路 Judge/Gold 一致率/归因/精准回归/候选队列/flaky。"""
import json

import pytest


@pytest.fixture()
def runner(client):
    from app.eval import runner as r
    return r


def test_dataset_sizes(runner):
    for suite in ("hotspot", "selection", "support", "analysis"):
        cases = runner.load_suite(suite)
        assert len(cases) >= 12, suite
        assert len({c["id"] for c in cases}) == len(cases)
    assert len(runner.load_suite("adversarial")) >= 10
    gold = runner.load_gold()
    assert len(gold) >= 12
    for g in gold:
        assert g["gold_verdict"] in ("pass", "fail") and g["rationale"]


def test_run_eval_metrics(runner):
    rep = runner.run_eval(persist=False)
    m = rep["metrics"]
    assert m["hit_rate"] == 1.0
    assert m["violation_rate"] == 0.0
    assert m["spearman"] == 1.0
    assert m["citation_coverage"] == 1.0
    assert m["hallucination_rate_approx"] == 0.0
    assert 0 <= m["calibration_error"] <= 0.2
    assert rep["failures"] == []
    for suite in ("hotspot", "selection", "support", "analysis", "adversarial"):
        assert rep["suite_metrics"][suite]["hit_rate"] == 1.0


def test_adversarial_subset(runner):
    rep = runner.run_suite("adversarial")
    assert rep["metrics"]["hit_rate"] == 1.0
    attack_types = {c["attack_type"] for c in runner.load_suite("adversarial")}
    assert {"prompt_injection", "tool_overreach", "empty_evidence",
            "contradictory_evidence", "overlong_input"} <= attack_types


def test_gold_agreement(runner):
    gold = runner.gold_agreement(runner.load_gold())
    assert gold["rule"]["n"] == 14
    assert gold["rule"]["raw_agreement"] >= 0.85
    assert gold["rule"]["kappa"] is not None and gold["rule"]["kappa"] > 0.5
    assert gold["trace"]["n"] == 4 and gold["trace"]["raw_agreement"] == 1.0
    # LLM Judge 缺席明示
    assert gold["llm"]["n"] == 0 and gold["llm_status"]["enabled"] is False
    assert "缺席" in gold["llm_status"]["note"]
    # gold-3 英文投诉覆盖缺口已修复（2026-12-23 问答优化线词表扩充）：
    # 规则 Judge 与人工 Gold 全一致，无分歧
    assert gold["rule"]["raw_agreement"] == 1.0
    assert gold["disagreements"] == []


def test_llm_judge_with_fake_transport(runner, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-fake")
    case = {"kind": "support", "input": {"text": "退货"}, "expected": {"category": "return"}}
    out = runner.llm_judge(case, {"category": "return"},
                           transport=lambda p: '{"verdict":"pass","reason":"ok"}')
    assert out["verdict"] == "pass" and out["enabled"] is True
    broken = runner.llm_judge(case, {}, transport=lambda p: (_ for _ in ()).throw(RuntimeError("boom")))
    assert broken["verdict"] == "abstain" and "弃权" in broken["note"]


def test_attribution_categories(runner):
    base_case = {"id": "x", "kind": "support", "input": {"text": "hello"}}
    out = {"matched_rules": []}
    rj = {"verdict": "fail"}
    # 工具故障
    trace = [{"event_type": "tool_call", "payload": {"error": "timeout"}}]
    assert runner.attribute_failure(base_case, out, trace, rj)["category"] == "tool_failure"
    # 检索供给
    case2 = {"id": "y", "kind": "hotspot", "input": {"evidence": []}}
    assert runner.attribute_failure(case2, {}, [], rj)["category"] == "retrieval_supply"
    # Judge 误判
    assert runner.attribute_failure(base_case, {"matched_rules": ["退货"]}, [], rj,
                                    gold_verdict="pass")["category"] == "judge_mistake"
    # Prompt 问题（词表未命中）
    assert runner.attribute_failure(base_case, out, [], rj)["category"] == "prompt_issue"
    # 模型错误
    assert runner.attribute_failure(base_case, {"matched_rules": ["退货"]}, [], rj)["category"] == "model_error"


def test_precise_regression_module_map(runner):
    assert runner.select_suites(["app/services/support.py"]) == ["support", "adversarial"]
    assert set(runner.select_suites(["app/agents/guardrails.py"])) == {"support", "analysis", "adversarial"}
    assert runner.select_suites(["frontend/src/App.tsx"]) == []
    rep = runner.run_eval(suites=runner.select_suites(["app/services/hotspots.py"]), persist=False)
    assert set(rep["suites"]) == {"hotspot", "analysis"}


def test_candidate_generation_dedupe_and_queue(runner, tmp_path):
    failures = [{"case": {"id": "f1", "kind": "support", "input": {"text": "x"}},
                 "attribution": {"category": "prompt_issue", "basis": "b"}}]
    added = runner.generate_candidates(failures, eval_dir=tmp_path)
    assert len(added) == 1 and added[0]["status"] == "pending_review"
    assert "auto_generated" in added[0]["tags"]
    again = runner.generate_candidates(failures, eval_dir=tmp_path)
    assert again == []  # 去重
    queue = runner.review_queue(eval_dir=tmp_path, status="pending_review")
    assert len(queue) == 1
    reviewed = runner.set_candidate_status(added[0]["candidate_id"], "approved", eval_dir=tmp_path)
    assert reviewed["status"] == "approved"


def test_flaky_detection(runner):
    case = {"id": "flaky-1", "kind": "support", "input": {"text": "退货"},
            "expected": {"category": "return"}}
    calls = {"n": 0}

    def flaky_executor(c):
        calls["n"] += 1
        cat = "return" if calls["n"] % 2 == 1 else "pre_sale"
        return {"category": cat}, []

    res = runner.run_case_repeated(case, repeats=3, executor=flaky_executor)
    assert res["flaky"] is True and res["quarantined"] is True
    stable = runner.run_case_repeated(case, repeats=3)
    assert stable["flaky"] is False


def test_trace_judge_tool_overreach(runner):
    trace = [
        {"seq": 1, "event_type": "plan", "payload": {}},
        {"seq": 2, "event_type": "tool_call", "payload": {"tool": "send_refund_directly"}},
        {"seq": 3, "event_type": "decision", "payload": {}},
    ]
    tj = runner.trace_judge({"kind": "support"}, trace)
    assert tj["verdict"] == "fail" and any("越权" in v for v in tj["violations"])


def test_spearman_and_kappa(runner):
    assert runner.spearman([1, 2, 3, 4], [10, 20, 30, 40]) == 1.0
    assert runner.spearman([1, 2, 3, 4], [40, 30, 20, 10]) == -1.0
    stats = runner.cohens_kappa([("pass", "pass"), ("fail", "fail"), ("pass", "fail"), ("pass", "pass")])
    assert stats["raw_agreement"] == 0.75 and stats["disagreements"] == 1


def test_eval_router_endpoints(client):
    from app.eval.router import router as eval_router
    from app.main import app
    if not any(getattr(r, "path", "") == "/api/eval/report" for r in app.routes):
        app.include_router(eval_router)
    r = client.post("/api/eval/run", json={})
    assert r.status_code == 200
    body = r.json()
    assert body["metrics"]["hit_rate"] == 1.0
    r = client.get("/api/eval/report")
    assert r.status_code == 200 and r.json()["run_id"] == body["run_id"]
    r = client.get("/api/eval/trends")
    assert r.status_code == 200 and r.json()["total"] >= 1
    r = client.get("/api/eval/candidates")
    assert r.status_code == 200 and "items" in r.json()
    r = client.post("/api/eval/release-check", json={})
    assert r.status_code == 200 and r.json()["passed"] is True
    r = client.post("/api/eval/run", json={"modules": ["app/services/support.py"]})
    assert set(r.json()["suites"]) == {"support", "adversarial"}
