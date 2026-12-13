"""v0.3 证据收尾测试：故障注入五场景、审计字段完整性、精准回归选集与
发布门禁拦截（证据产物见 backend/evidence/，由 run_evidence.py 生成）。
"""
import copy
import importlib.util
import shutil
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parent.parent


def _load_evidence_module():
    spec = importlib.util.spec_from_file_location(
        "run_evidence", BACKEND / "evidence" / "run_evidence.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def eval_tmp(tmp_path):
    """临时 eval 目录（候选用例写入重定向，不污染仓库 backend/eval/）。"""
    d = tmp_path / "eval"
    d.mkdir()
    for name in ("gold_gold.jsonl", "baseline.json"):
        shutil.copy(BACKEND / "eval" / name, d / name)
    return str(d)


# ---------- 精准回归选集 ----------

def test_select_suites_robustness_and_infra_mappings():
    from app.eval import runner
    assert set(runner.select_suites(["app/tools_robust.py"])) == {
        "hotspot", "selection", "support", "analysis"}
    assert set(runner.select_suites(["backend/app/db.py"])) == {
        "hotspot", "selection", "support", "analysis", "adversarial"}
    assert runner.select_suites(["app/services/selection.py"]) == ["selection", "analysis"]


def test_select_suites_unmapped_backend_falls_back_full():
    from app.eval import runner
    # 未映射的后端模块宁可多跑全量，不静默跳过
    assert set(runner.select_suites(["app/brand_new_module.py"])) == set(runner.SUITE_FILES)
    # 前端路径不触发评估子集（与既有行为一致）
    assert runner.select_suites(["frontend/src/App.tsx"]) == []


def test_precise_regression_runs_selected_suites_only(client, eval_tmp):
    from app.eval import runner
    suites = runner.select_suites(["services/selection.py"])
    assert suites == ["selection", "analysis"]
    report = runner.run_eval(suites=suites, persist=False, eval_dir=eval_tmp)
    assert report["suites"] == ["selection", "analysis"]
    total = sum(m["cases"] for m in report["suite_metrics"].values())
    assert total == 34  # selection 17 + analysis 17（全量 79）
    assert report["metrics"]["hit_rate"] == 1.0
    assert report["failures"] == []


# ---------- 发布门禁 ----------

def test_release_gate_blocks_multiple_regressions(client, eval_tmp):
    from app.eval import runner
    baseline = runner.load_baseline(eval_tmp)
    report = runner.run_eval(persist=False, eval_dir=eval_tmp)
    regressed = copy.deepcopy(report)
    regressed["metrics"]["hit_rate"] = baseline["metrics"]["hit_rate"] - 0.2
    regressed["metrics"]["violation_rate"] = baseline["metrics"]["violation_rate"] + 0.1
    regressed["metrics"]["gold_agreement"] = baseline["metrics"]["gold_agreement"] - 0.15
    regressed["metrics"]["calibration_error"] = baseline["metrics"]["calibration_error"] + 0.1
    result = runner.compare_baseline(regressed, baseline)
    assert result["passed"] is False
    assert "release blocked" in result["gate"]
    failed = {d["metric"] for d in result["diffs"] if d["status"] == "fail"}
    assert failed == {"hit_rate", "violation_rate", "gold_agreement", "calibration_error"}
    for d in result["diffs"]:
        if d["status"] == "fail":
            assert "当前" in d["detail"] and "基线" in d["detail"]
            assert d["delta"] is not None


def test_release_gate_pass_case_allows(client, eval_tmp):
    from app.eval import runner
    result = runner.release_check(eval_dir=eval_tmp)
    assert result["passed"] is True
    assert result["gate"] == "release allowed"


# ---------- 故障注入五场景 + 审计样本 ----------

def test_fault_injection_five_scenarios_pass(client):
    from app import db
    ev = _load_evidence_module()
    result = ev.run_fault_injection(db)
    assert result["all_passed"], result["scenarios"]
    by_name = {s["scenario"]: s for s in result["scenarios"]}
    assert by_name["retry_success"]["actual"]["retries"] == 2
    assert by_name["degrade_cache"]["actual"]["second"]["degradation"] == "cache"
    assert by_name["degrade_demo"]["actual"]["value"]["is_demo"] is True
    assert by_name["permission_denied"]["actual"]["fn_calls"] == 0
    assert by_name["idempotent_dedupe"]["actual"]["fn_calls"] == 1
    assert by_name["idempotent_dedupe"]["actual"]["audit_outcomes"] == ["ok", "deduped", "deduped"]


def test_audit_sample_field_completeness(client):
    from app import db
    ev = _load_evidence_module()
    sample = ev.run_audit_sample(db)
    check = sample["field_check"]
    assert check["passed"], check
    assert check["event_count"] == 5
    assert check["outcomes"] == ["ok", "ok", "ok", "deduped", "permission_denied"]
    for event in sample["events"]:
        assert event["tool"] and event["agent"] and event["outcome"]
        assert event["duration_ms"] is not None
        assert event["node"] == "tools_robust"
    write_events = [e for e in sample["events"] if e["tool"] == "evidence_write_listing"]
    assert all(e["idempotency_key"] for e in write_events if e["outcome"] in ("ok", "deduped"))
