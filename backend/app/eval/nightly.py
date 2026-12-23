"""codex24 nightly 真实抽跑（E3，设计 §3.4：抽 8 题约 80 credits/晚）。

默认·待确认：抽样数 8 / 预算 80 credits 为设计建议值，sang 拍板
预算后生效。真实抽跑经试用栈 API（POST /api/codex/runs）逐题真跑，
credits 预算缰绳超限停止创建新任务；按 codex24 期望门槛打分。
未配置 CP_EVAL_BASE_URL / CP_EVAL_USERNAME / CP_EVAL_PASSWORD 时
诚实 needs_config 非零退出，不伪造通过。本轮不真跑 nightly。

用法：python -m app.eval.nightly [--sample 8] [--budget-credits 80]
      [--seed N] [--dry-run] [--json-out PATH]
--dry-run 只输出抽选清单与预算口径（零 credits，不连栈）。
"""
import argparse
import json
import os
import sys
import time
from datetime import date

from . import codex24 as codex24_mod

DEFAULT_SAMPLE = 8          # 默认·待确认
DEFAULT_BUDGET_CREDITS = 80.0  # 默认·待确认（约 80 credits/晚）
TERMINAL = ("completed", "failed", "cancelled", "interrupted")


def plan(sample=DEFAULT_SAMPLE, budget_credits=DEFAULT_BUDGET_CREDITS,
         seed=None, eval_dir=None):
    tasks = codex24_mod.load_codex24(eval_dir)
    if seed is None:
        seed = date.today().toordinal()
    picked = codex24_mod.select_subset(tasks, sample=sample,
                                       rotation_seed=seed)
    return {"sample": sample, "budget_credits": budget_credits,
            "seed": seed, "task_ids": [t["id"] for t in picked],
            "categories": [t["category"] for t in picked],
            "baseline_credits_estimate": round(
                sum(t["baseline"]["credits"] for t in picked), 4),
            "note": "默认·待确认：8 题/晚约 80 credits（设计 §3.4/§7）",
            "tasks": picked}


def config_status(env=None):
    env = env if env is not None else os.environ
    missing = [k for k in ("CP_EVAL_BASE_URL", "CP_EVAL_USERNAME",
                           "CP_EVAL_PASSWORD") if not env.get(k)]
    return {"configured": not missing, "missing": missing,
            "note": ("试用栈抽跑配置就绪" if not missing else
                     "needs_config：未配置 " + ", ".join(missing)
                     + "（自托管 runner + 试用栈凭据 secrets，待 sang 确认）")}


def run_nightly(sample=DEFAULT_SAMPLE, budget_credits=DEFAULT_BUDGET_CREDITS,
                seed=None, eval_dir=None, client=None, poll_seconds=2.0,
                timeout_seconds=1200):
    """真跑抽选任务；client 可注入（测试用假栈），默认 httpx 连试用栈。"""
    planned = plan(sample, budget_credits, seed, eval_dir)
    status = config_status()
    if client is None and not status["configured"]:
        return {"passed": False, "needs_config": True, "status": status,
                "plan": {k: v for k, v in planned.items() if k != "tasks"},
                "credits": 0}
    own_client = client is None
    if own_client:
        import httpx
        client = httpx.Client(base_url=os.environ["CP_EVAL_BASE_URL"],
                              trust_env=False, timeout=60)
        resp = client.post("/api/auth/login", json={
            "username": os.environ["CP_EVAL_USERNAME"],
            "password": os.environ["CP_EVAL_PASSWORD"]})
        resp.raise_for_status()
    results, credits_used, stopped = [], 0.0, None
    try:
        for task in planned["tasks"]:
            if credits_used >= budget_credits:
                stopped = (f"credits 预算缰绳触发：已用 {credits_used} "
                           f"≥ 上限 {budget_credits}，停止创建新任务")
                break
            created = client.post("/api/codex/runs", json={
                "instruction": task["instruction"], "engine": "codex"})
            created.raise_for_status()
            run_id = created.json()["run_id"]
            deadline = time.time() + timeout_seconds
            run = {}
            while time.time() < deadline:
                run = client.get(f"/api/codex/runs/{run_id}").json()
                if run.get("run_status") in TERMINAL or (
                        run.get("run_status") == "waiting_approval"):
                    break
                time.sleep(poll_seconds)
            cost = run.get("cost") or {}
            credits = float(cost.get("credits") or run.get("credits") or 0.0)
            credits_used = round(credits_used + credits, 6)
            quality = run.get("result_quality") or ""
            results.append({
                "id": task["id"], "category": task["category"],
                "quality": quality,
                "terminal": ("证据不足拒绝" if quality == "insufficient_evidence"
                             else run.get("terminal_state") or run.get("run_status")),
                "evidence_count": run.get("evidence_count") or 0,
                "cited_evidence_count": run.get("cited_evidence_count")
                or run.get("evidence_count") or 0,
                "credits": credits, "run_id": run_id})
    finally:
        if own_client:
            client.close()
    scored_tasks = [t for t in planned["tasks"]
                    if t["id"] in {r["id"] for r in results}]
    score = codex24_mod.score_results(scored_tasks, results)
    passed = (stopped is None and len(results) == len(planned["tasks"])
              and not score["failures"])
    return {"passed": passed, "needs_config": False,
            "plan": {k: v for k, v in planned.items() if k != "tasks"},
            "credits": credits_used, "budget_credits": budget_credits,
            "budget_stopped": stopped, "metrics": score["metrics"],
            "failures": score["failures"], "results": results}


def main(argv=None):
    ap = argparse.ArgumentParser(description="codex24 nightly 抽跑")
    ap.add_argument("--sample", type=int, default=DEFAULT_SAMPLE)
    ap.add_argument("--budget-credits", type=float,
                    default=DEFAULT_BUDGET_CREDITS)
    ap.add_argument("--seed", type=int, default=None,
                    help="轮转种子（默认日期序号）")
    ap.add_argument("--dry-run", action="store_true",
                    help="只输出抽选清单（零 credits）")
    ap.add_argument("--json-out", default="")
    args = ap.parse_args(argv)
    if args.dry_run:
        planned = plan(args.sample, args.budget_credits, args.seed)
        result = {"dry_run": True,
                  "plan": {k: v for k, v in planned.items() if k != "tasks"},
                  "config": config_status(), "credits": 0}
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    result = run_nightly(args.sample, args.budget_credits, args.seed)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if args.json_out:
        with open(args.json_out, "w", encoding="utf-8") as fh:
            json.dump(result, fh, ensure_ascii=False, indent=2)
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
