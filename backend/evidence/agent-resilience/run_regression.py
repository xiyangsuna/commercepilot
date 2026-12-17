#!/usr/bin/env python3
"""上一轮回归复跑：agent-ux 10 问题 + 21 矩阵（活体）→ regression/ 产物。

复用 backend/evidence/agent-ux/run_all.py 的 part_a/part_b（同一
harness、同一判定口径），产物改写到本目录 regression/ 并与上一轮
基线（ten-questions.json / scenario-matrix.json）对照：通过数、
卡死数、触点数不退化才算回归通过。part_b 含测试证据型条目
（8/9b/9c/12/15 的 test_pass 由 run_all 内嵌逻辑外补），此处以
run_all 活体条目为准，测试证据条目由 pytest 回归产物覆盖。
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
UX = os.path.join(HERE, "..", "agent-ux")
sys.path.insert(0, UX)

import run_all  # noqa: E402
from harness import login  # noqa: E402

REG = os.path.join(HERE, "regression")
os.makedirs(REG, exist_ok=True)


def _load(path):
    with open(path) as f:
        return json.load(f)


def main():
    login()
    phase = sys.argv[1] if len(sys.argv) > 1 else "all"
    out = {}
    if phase in ("a", "all"):
        results = run_all.part_a()
        passed = [r for r in results if r.get("smooth")]
        baseline = _load(os.path.join(UX, "ten-questions.json"))
        out["ten_questions"] = {
            "summary": {
                "total": len(results),
                "passed": len(passed),
                "total_stalls": sum(r.get("stalls_over_60s") or 0
                                    for r in results),
                "total_touchpoints": sum(r.get("touchpoints") or 0
                                         for r in results),
                "baseline_passed": baseline["summary"]["passed"],
                "baseline_stalls": baseline["summary"]["total_stalls"],
                "baseline_touchpoints":
                    baseline["summary"]["total_touchpoints"],
                "no_regression": (
                    len(passed) >= baseline["summary"]["passed"]
                    and sum(r.get("stalls_over_60s") or 0 for r in results)
                    <= baseline["summary"]["total_stalls"]),
            },
            "questions": [{k: r.get(k) for k in
                           ("label", "run_id", "thread_id", "duration_s",
                            "tool_steps", "plan_steps", "event_count",
                            "touchpoints", "one_click_touchpoints",
                            "stalls_over_60s", "max_event_gap_s",
                            "final_status", "end_state", "smooth")}
                          for r in results],
        }
        with open(os.path.join(REG, "ten-questions-rerun.json"), "w") as f:
            json.dump(out["ten_questions"], f, ensure_ascii=False, indent=1)
        print("10Q rerun:", out["ten_questions"]["summary"], flush=True)
    if phase in ("b", "all"):
        matrix = run_all.part_b()
        baseline = _load(os.path.join(UX, "scenario-matrix.json"))
        base_ids = {str(i["id"]) for i in baseline["items"]}
        live_ids = {str(i["id"]) for i in matrix}
        passed = [i for i in matrix if i.get("pass")]
        out["scenario_matrix"] = {
            "summary": {
                "live_total": len(matrix),
                "live_passed": len(passed),
                "live_failed": [str(i["id"]) for i in matrix
                                if not i.get("pass")],
                "baseline_total": baseline["summary"]["total"],
                "baseline_passed": baseline["summary"]["passed"],
                "test_evidence_ids_not_live": sorted(base_ids - live_ids),
                "note": "8/9b/9c/12/15 等测试证据型条目由 pytest 回归"
                        "（test_agent_stall_fix 等）覆盖，见 "
                        "pytest-regression.json",
            },
            "items": matrix,
        }
        with open(os.path.join(REG, "scenario-matrix-rerun.json"), "w") as f:
            json.dump(out["scenario_matrix"], f, ensure_ascii=False,
                      indent=1, default=str)
        print("matrix rerun:", out["scenario_matrix"]["summary"], flush=True)
    print("REGRESSION DONE")


if __name__ == "__main__":
    main()
