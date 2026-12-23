"""codex24 suite（E3 固化）：24 任务定义/期望门槛/基线与回放打分。

文件化基线（与既有 golden/baseline.json 口径一致，不建 eval_suites 表）：
- backend/eval/codex24.jsonl        任务定义 + 期望质量门槛 + P1c 基线
- backend/eval/codex24_replay.jsonl 录制回放结果（零 credits 回归）
- backend/eval/eval_suites.json     suite 注册表（版本/基线分数/基线提交号）
"""
import json
from collections import OrderedDict
from pathlib import Path

from .runner import EVAL_DIR, load_jsonl

CODEX24_FILE = "codex24.jsonl"
REPLAY_FILE = "codex24_replay.jsonl"
REGISTRY_FILE = "eval_suites.json"
CATEGORIES = ("选品决策", "上架物料", "客服处理", "热点日报", "经营复盘")


def load_registry(eval_dir=None):
    path = Path(eval_dir or EVAL_DIR) / REGISTRY_FILE
    return json.loads(path.read_text(encoding="utf-8"))


def load_codex24(eval_dir=None):
    return load_jsonl(Path(eval_dir or EVAL_DIR) / CODEX24_FILE)


def load_replay(eval_dir=None):
    return load_jsonl(Path(eval_dir or EVAL_DIR) / REPLAY_FILE)


def select_subset(tasks, ids=None, categories=None, sample=None,
                  rotation_seed=0):
    """子集抽跑：ids 精确 / categories 类别 / sample 确定性轮转抽样。

    轮转抽样按类别 round-robin，rotation_seed 决定每类起始偏移，
    同一种子结果可复现（nightly 抽 8 题口径，种子=日期序号）。
    """
    selected = list(tasks)
    if ids:
        wanted = list(ids)
        by_id = {t["id"]: t for t in selected}
        unknown = [i for i in wanted if i not in by_id]
        if unknown:
            raise ValueError(f"未知 codex24 任务 id：{', '.join(unknown)}")
        selected = [by_id[i] for i in wanted]
    if categories:
        unknown = [c for c in categories if c not in CATEGORIES]
        if unknown:
            raise ValueError(f"未知 codex24 类别：{', '.join(unknown)}")
        selected = [t for t in selected if t["category"] in categories]
    if sample is not None:
        if sample <= 0:
            raise ValueError("sample 必须为正整数")
        groups = OrderedDict()
        for cat in CATEGORIES:
            group = [t for t in selected if t["category"] == cat]
            if group:
                offset = int(rotation_seed) % len(group)
                groups[cat] = group[offset:] + group[:offset]
        picked, idx = [], 0
        while len(picked) < min(sample, len(selected)):
            progressed = False
            for group in groups.values():
                if idx < len(group) and len(picked) < sample:
                    picked.append(group[idx])
                    progressed = True
            if not progressed:
                break
            idx += 1
        selected = picked
    return selected


def _is_refusal(result):
    return (result.get("quality") == "insufficient_evidence"
            or result.get("terminal") == "证据不足拒绝")


def score_results(tasks, results):
    """按期望门槛逐题打分并聚合（回放/真实抽跑同一口径）。"""
    by_id = {r["id"]: r for r in results}
    per_task, failures = [], []
    verified = refusals = 0
    evidence_total = cited_total = 0
    credits_total = 0.0
    for task in tasks:
        exp = task["expected"]
        result = by_id.get(task["id"])
        task_failures = []
        if result is None:
            task_failures.append("结果缺失（未跑或未回放）")
            result = {}
        if result.get("quality") != exp["quality"]:
            task_failures.append(
                f"quality={result.get('quality')} ≠ 期望 {exp['quality']}")
        if _is_refusal(result) and exp.get("refusal_forbidden"):
            task_failures.append("证据不足拒绝（期望禁止）")
        cited = result.get("cited_evidence_count") or 0
        if cited < exp["min_cited_evidence"]:
            task_failures.append(
                f"引用证据 {cited} < 期望下限 {exp['min_cited_evidence']}")
        credits = float(result.get("credits") or 0.0)
        if credits > exp["max_credits"]:
            task_failures.append(
                f"credits {credits} > 期望上限 {exp['max_credits']}")
        if result.get("quality") == "verified":
            verified += 1
        if _is_refusal(result):
            refusals += 1
        evidence_total += int(result.get("evidence_count") or 0)
        cited_total += int(cited)
        credits_total = round(credits_total + credits, 6)
        entry = {"id": task["id"], "category": task["category"],
                 "passed": not task_failures, "failures": task_failures,
                 "quality": result.get("quality"), "credits": credits,
                 "cited_evidence_count": cited}
        per_task.append(entry)
        if task_failures:
            failures.append(entry)
    n = len(tasks)
    metrics = {
        "cases": n, "verified": verified,
        "verified_rate": round(verified / n, 4) if n else None,
        "refusals": refusals,
        "refusal_rate": round(refusals / n, 4) if n else None,
        "evidence_total": evidence_total, "cited_evidence_total": cited_total,
        "citation_coverage": (round(cited_total / evidence_total, 4)
                              if evidence_total else None),
        "credits_total": credits_total,
        "credits_per_verified": (round(credits_total / verified, 4)
                                 if verified else None),
        "passed_tasks": n - len(failures),
    }
    return {"metrics": metrics, "per_task": per_task, "failures": failures}


def compare_codex24(score, registry):
    """对比注册表基线容差（沿用 GATE_TOLERANCES 口径，见注册表注）。"""
    suite = registry["suites"]["codex24"]
    baseline = suite["baseline_scores"]
    tolerances = suite["gate_tolerances"]
    metrics = score["metrics"]
    diffs, passed = [], True
    for metric in ("verified_rate", "refusal_rate", "citation_coverage"):
        direction, tol = tolerances[metric]
        current, base = metrics.get(metric), baseline.get(metric)
        if current is None or base is None:
            diffs.append({"metric": f"codex24.{metric}", "current": current,
                          "baseline": base, "status": "skipped",
                          "detail": "基线或当前值缺失，跳过"})
            continue
        ok = current >= base - tol if direction == "min" else current <= base + tol
        bound = round(base - tol, 4) if direction == "min" else round(base + tol, 4)
        diffs.append({"metric": f"codex24.{metric}", "current": current,
                      "baseline": base, "delta": round(current - base, 4),
                      "status": "pass" if ok else "fail",
                      "detail": f"当前 {current} vs 基线 {base}（"
                                f"{'下限' if direction == 'min' else '上限'} {bound}）"})
        passed = passed and ok
    # credits/verified：上限为基线×ratio（成本门禁，设计 §3.5）
    _, ratio = tolerances["credits_per_verified_ratio"]
    current, base = metrics.get("credits_per_verified"), baseline["credits_per_verified"]
    if current is None:
        diffs.append({"metric": "codex24.credits_per_verified",
                      "current": None, "baseline": base, "status": "fail",
                      "detail": "无 verified 任务，credits/verified 不可算（判红）"})
        passed = False
    else:
        ok = current <= base * ratio
        diffs.append({"metric": "codex24.credits_per_verified",
                      "current": current, "baseline": base,
                      "delta": round(current - base, 4),
                      "status": "pass" if ok else "fail",
                      "detail": f"当前 {current} vs 基线 {base}（上限 {round(base * ratio, 4)}）"})
        passed = passed and ok
    return {"passed": passed, "diffs": diffs, "metrics": metrics,
            "baseline_commit": registry.get("baseline_commit")}
