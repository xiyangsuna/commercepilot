"""v0.3 发布门禁测试：评估指标低于 baseline.json 基线即失败并输出差异明细。

基线为实测值（eval/baseline.json，executor=rule）；容差见 runner.GATE_TOLERANCES：
hit_rate/spearman/citation_coverage/gold_agreement 留 0.05 余量，
violation_rate 留 0.02，calibration/hallucination 留 0.05。
"""
import copy

import pytest


@pytest.fixture()
def runner(client):
    from app.eval import runner as r
    return r


def test_gate_green_on_current_implementation(runner):
    baseline = runner.load_baseline()
    assert baseline is not None, "baseline.json 缺失：先运行 runner --write-baseline"
    report = runner.run_eval(persist=False)
    result = runner.compare_baseline(report, baseline)
    assert result["passed"], f"门禁差异明细: {result['diffs']}"


def test_gate_blocks_regression(runner):
    baseline = runner.load_baseline()
    report = runner.run_eval(persist=False)
    regressed = copy.deepcopy(report)
    regressed["metrics"]["hit_rate"] = baseline["metrics"]["hit_rate"] - 0.2
    regressed["metrics"]["violation_rate"] = baseline["metrics"]["violation_rate"] + 0.1
    result = runner.compare_baseline(regressed, baseline)
    assert result["passed"] is False
    failed = {d["metric"] for d in result["diffs"] if d["status"] == "fail"}
    assert failed == {"hit_rate", "violation_rate"}
    for d in result["diffs"]:
        if d["status"] == "fail":
            assert "当前" in d["detail"] and "基线" in d["detail"]


def test_gate_missing_baseline(runner):
    report = runner.run_eval(persist=False)
    result = runner.compare_baseline(report, None)
    assert result["passed"] is False


def test_release_check_endpoint_contract(runner):
    result = runner.release_check()
    assert result["passed"] is True
    assert all(d["status"] in ("pass", "skipped") for d in result["diffs"])
