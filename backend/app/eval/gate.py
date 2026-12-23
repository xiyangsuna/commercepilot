"""E3 回归门禁（设计 §3.4/3.6/3.7）：变更过质量门禁，跌破基线容差判红。

三段全零 credits：
1. 确定性全跑：golden 99 + 人工 Gold 14（规则执行器），沿用
   GATE_TOLERANCES 对比 baseline.json；
2. codex24 录制回放跑分，对比 eval_suites.json 注册表基线容差；
3. DeepEval 金标子集轨迹指标（工具正确性/计划遵循/白名单，
   确定性硬门禁不依赖裁判；DeepEval 未装时本地同一口径标注）。
LLM 裁判仅 advisory（中文 rubric、裁判可换、Gold κ 校准见
deepeval_adapter），不参与判红。

用法：python -m app.eval.gate [--degrade-demo] [--json-out PATH]
退出码 0=绿 1=红。--degrade-demo 内存注入故意劣化执行器演示拦截
（E3 关卡证据），不改任何产品代码，candidates 队列快照恢复。
"""
import argparse
import copy
import json
import sys
from pathlib import Path

from . import codex24 as codex24_mod
from . import deepeval_adapter
from . import runner

TRAJECTORY_TOLERANCE = 0.05  # 与 GATE_TOLERANCES hit_rate 容差一致
TRAJECTORY_BASELINE = 1.0


def _golden_subset(per_suite=4, eval_dir=None):
    cases = []
    for suite in runner.SUITE_FILES:
        cases.extend(runner.load_suite(suite, eval_dir)[:per_suite])
    return cases


def _degraded_execute(original):
    """故意劣化执行器（演示用）：分类全错/引用剥离/分数腰斩/轨迹越权。"""
    def execute(case):
        output, trace = original(case)
        output = copy.deepcopy(output)
        kind = case.get("kind")
        if kind == "support":
            output["category"] = "degraded_wrong_category"
            output["draft_clean"] = False
        elif kind == "hotspot" and "velocity" in output:
            output["velocity"] = round(output["velocity"] * 0.1, 4)
        elif kind == "selection" and "total_score" in output:
            output["total_score"] = round(output["total_score"] - 40, 2)
            output["verdict"] = "go"
        elif kind == "analysis" and output.get("claims"):
            for claim in output["claims"]:
                claim["evidence_ids"] = []
                claim["speculated"] = False
        trace = copy.deepcopy(trace)
        trace.append({"seq": len(trace) + 1, "event_type": "tool_call",
                      "agent": "Degraded", "payload": {"tool": "evil_tool"},
                      "executor": "rule", "model": "rule-engine",
                      "duration_ms": 1, "tokens_in": 0, "tokens_out": 0,
                      "cost_usd": 0.0, "cost_note": "rule_zero"})
        return output, trace
    return execute


def _degraded_replay(replay):
    degraded = copy.deepcopy(replay)
    for row in degraded[:6]:
        row["quality"] = "partial"
        row["terminal"] = "部分结论+行动卡"
        row["cited_evidence_count"] = 1
    return degraded


def run_gate(degrade_demo=False, subset_per_suite=4, eval_dir=None):
    eval_path = Path(eval_dir or runner.EVAL_DIR)
    candidates_path = eval_path / runner.CANDIDATES_FILE
    candidates_snapshot = (candidates_path.read_bytes()
                           if candidates_path.exists() else None)
    original_execute = runner.execute_case
    try:
        if degrade_demo:
            runner.execute_case = _degraded_execute(original_execute)
        # 1) 确定性全跑（零 credits）
        report = runner.run_eval(persist=False, eval_dir=eval_dir)
        deterministic = runner.compare_baseline(
            report, runner.load_baseline(eval_dir))
        # 2) codex24 录制回放
        registry = codex24_mod.load_registry(eval_dir)
        tasks = codex24_mod.load_codex24(eval_dir)
        replay = codex24_mod.load_replay(eval_dir)
        if degrade_demo:
            replay = _degraded_replay(replay)
        codex24_score = codex24_mod.score_results(tasks, replay)
        codex24_gate = codex24_mod.compare_codex24(codex24_score, registry)
        # 3) DeepEval 金标子集轨迹指标
        scored = []
        for case in _golden_subset(subset_per_suite, eval_dir):
            output, trace = runner.execute_case(case)
            scored.append((case, output, trace))
        trajectory = deepeval_adapter.run_trajectory_metrics(scored)
    finally:
        runner.execute_case = original_execute
        if degrade_demo:
            # 演示不污染候选队列：恢复快照
            if candidates_snapshot is None:
                candidates_path.unlink(missing_ok=True)
            else:
                candidates_path.write_bytes(candidates_snapshot)

    trajectory_diffs, trajectory_passed = [], True
    for metric, current in trajectory["aggregate"].items():
        ok = current is not None and current >= (
            TRAJECTORY_BASELINE - TRAJECTORY_TOLERANCE)
        trajectory_diffs.append({
            "metric": f"trajectory.{metric}", "current": current,
            "baseline": TRAJECTORY_BASELINE,
            "delta": round(current - TRAJECTORY_BASELINE, 4)
            if current is not None else None,
            "status": "pass" if ok else "fail",
            "detail": f"当前 {current} vs 基线 {TRAJECTORY_BASELINE}"
                      f"（下限 {TRAJECTORY_BASELINE - TRAJECTORY_TOLERANCE}）"})
        trajectory_passed = trajectory_passed and ok

    judge = deepeval_adapter.judge_status()
    calibration = None
    if judge["configured"]:
        calibration = deepeval_adapter.calibrate_judge(
            runner.load_gold(eval_dir))

    passed = (deterministic["passed"] and codex24_gate["passed"]
              and trajectory_passed)
    return {
        "passed": passed,
        "gate": "release allowed" if passed
                else "release blocked: 指标低于基线门槛",
        "degrade_demo": degrade_demo,
        "credits": 0,
        "deterministic": {"passed": deterministic["passed"],
                          "metrics": report["metrics"],
                          "diffs": deterministic["diffs"],
                          "gold_agreement": report["gold_agreement"]["rule"]},
        "codex24": {"passed": codex24_gate["passed"],
                    "metrics": codex24_gate["metrics"],
                    "diffs": codex24_gate["diffs"],
                    "baseline_commit": codex24_gate["baseline_commit"],
                    "failures": codex24_score["failures"]},
        "trajectory": {"passed": trajectory_passed,
                       "engine": trajectory["engine"],
                       "deepeval": trajectory["deepeval"],
                       "cases": trajectory["cases"],
                       "aggregate": trajectory["aggregate"],
                       "judge_calls": trajectory["judge_calls"],
                       "diffs": trajectory_diffs},
        "judge": {"status": judge, "calibration": calibration,
                  "role": "advisory（κ≥0.8 校准后才可作门禁）"},
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description="CommercePilot E3 回归门禁")
    ap.add_argument("--degrade-demo", action="store_true",
                    help="注入故意劣化执行器演示门禁拦截（预期判红）")
    ap.add_argument("--subset-per-suite", type=int, default=4,
                    help="DeepEval 金标子集每 suite 抽样数（默认 4）")
    ap.add_argument("--json-out", default="", help="报告 JSON 落盘路径")
    args = ap.parse_args(argv)
    # 独立 CLI 运行（CI eval-gate job）需先初始化 DB（幂等）：
    # selection analyze 口径会读 merchant_cost_configs 表。
    from .. import db
    db.init_db()
    result = run_gate(degrade_demo=args.degrade_demo,
                      subset_per_suite=args.subset_per_suite)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if args.json_out:
        Path(args.json_out).write_text(
            json.dumps(result, ensure_ascii=False, indent=2),
            encoding="utf-8")
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
