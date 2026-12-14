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


# ---------- deep2-gates：九域精准回归映射与 needs_key 门禁 ----------

def test_gate_nine_domain_module_selection(runner):
    """九域新模块选集为精准子集（非全量回退），与 regression_map.json 一致。"""
    import json
    from pathlib import Path
    reg_map = json.loads(
        (Path(__file__).resolve().parent.parent / "eval" / "regression_map.json")
        .read_text(encoding="utf-8"))
    full = set(runner.SUITE_FILES)
    for domain, spec in reg_map["domains"].items():
        if domain == "platform_foundation":
            continue
        for mod in spec["source_modules"]:
            selected = set(runner.select_suites([f"app/{mod}"]))
            assert selected and selected != full, f"{domain}/{mod}"
    # 代表性断言：售后变更只跑客服+对抗，商品变更只跑选品+分析
    assert set(runner.select_suites(["app/services/aftersale_router.py"])) == {
        "support", "adversarial"}
    assert set(runner.select_suites(["app/services/products_router.py"])) == {
        "selection", "analysis"}


def test_gate_llm_judge_needs_key_explicit(runner, monkeypatch):
    """无 key 时 LLM Judge 明示缺席并弃权；门禁报告 judges 段如实标注。"""
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    status = runner.llm_judge_status()
    assert status["enabled"] is False and "缺席" in status["note"]
    out = runner.llm_judge({"kind": "support", "input": {"text": "退货"},
                            "expected": {"category": "return"}}, {"category": "return"})
    assert out["verdict"] == "abstain" and out["enabled"] is False
    report = runner.run_eval(suites=["support"], persist=False)
    assert report["judges"]["llm"]["enabled"] is False
    assert report["gold_agreement"]["llm"]["n"] == 0


def test_gate_llm_judge_one_click_with_key(runner, monkeypatch):
    """配置 env key 后同一路径启用（假传输冒烟证明接线可通，无需真 key）。

    真实接入：设置 OPENAI_API_KEY 或 DEEPSEEK_API_KEY 后运行
    evidence/deep2-gates/run_gates.py --check-keys 即走真实调用；
    调用失败时弃权并注明原因，不静默吞、不伪造通过。
    """
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test-fake")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    status = runner.llm_judge_status()
    assert status == {"enabled": True, "provider": "deepseek"}
    case = {"kind": "support", "input": {"text": "退货"},
            "expected": {"category": "return"}}
    out = runner.llm_judge(case, {"category": "return"},
                           transport=lambda p: '{"verdict":"pass","reason":"ok"}')
    assert out["verdict"] == "pass" and out["enabled"] is True
    broken = runner.llm_judge(
        case, {}, transport=lambda p: (_ for _ in ()).throw(RuntimeError("boom")))
    assert broken["verdict"] == "abstain" and "弃权" in broken["note"]


def test_gate_report_counts_pass_and_block(runner):
    """门禁真跑数字口径：diffs 逐项 pass/fail/skipped 计数与总判定一致。"""
    result = runner.release_check()
    counts = {"pass": 0, "fail": 0, "skipped": 0, "missing": 0}
    for d in result["diffs"]:
        counts[d["status"]] = counts.get(d["status"], 0) + 1
    assert sum(counts.values()) == len(runner.GATE_TOLERANCES)
    assert result["passed"] is (counts["fail"] == 0 and counts["missing"] == 0)
    assert result["gate"] == ("release allowed" if result["passed"]
                              else "release blocked: 指标低于基线门槛")
