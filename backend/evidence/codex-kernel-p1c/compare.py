#!/usr/bin/env python3
"""P1c 24 任务对照：Codex 复跑 vs Harness 轮（同口径逐项）。

- Codex 侧：audit24-results.jsonl（同 id 取最后一条）+ 成本账本。
- Harness 侧：evidence-gap/audit-summary.json + 父/子运行 credits
  总和（evidence_sources 的 child_run:* 一并计入，Harness 证据条数
  含子运行聚合与 case_precedent，口径差异在归因中明示）。
- 输出 compare-24.json + compare-24.md（终态分布/逐项对照/成本归因）。
凭据只从 trial.env 读入进程，不打印。
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, BACKEND)

env = {}
for line in open(os.path.expanduser(
        "~/workspace/goals/commercepilot-agent/hidden_files/trial.env")):
    if "=" in line and not line.startswith("#"):
        k, v = line.strip().split("=", 1)
        env[k] = v.strip('"').strip("'")
os.environ.update(env)

from app import agent_run_store as store  # noqa: E402
from app.codex_kernel import cost_ledger  # noqa: E402


def harness_credits(row):
    total = 0.0
    ids = [row["run_id"]]
    for src in (row.get("evidence_sources") or {}):
        if src.startswith("child_run:"):
            ids.append(src.split(":", 1)[1])
    for rid in ids:
        try:
            b = store.get_budget(rid) or {}
            total += float((b.get("used") or {}).get("credits_used") or 0)
        except Exception:
            pass
    return round(total, 4), len(ids) - 1


def main():
    harness = {r["id"]: r for r in json.load(open(os.path.join(
        BACKEND, "evidence/evidence-gap/audit-summary.json")))["rows"]}
    codex = {}
    for line in open(os.path.join(HERE, "audit24-results.jsonl")):
        r = json.loads(line)
        codex[r["id"]] = r  # 同 id 取最后一条（复跑覆盖）
    rows = []
    for tid in sorted(harness, key=lambda x: (x[0], int(x[1:]))):
        h = harness[tid]
        cx = codex.get(tid) or {}
        h_credits, h_children = harness_credits(h)
        cx_cost = cost_ledger.run_cost(cx.get("run_id") or "") or {}
        cx_credits = float(cx_cost.get("credits")
                           or cx.get("credits") or 0)
        rows.append({
            "id": tid, "cat": h["cat"],
            "harness_terminal": h["terminal"],
            "harness_quality": h["quality"],
            "harness_evidence": h["evidence_count"],
            "harness_credits_total": h_credits,
            "harness_child_runs": h_children,
            "harness_duration_s": h["duration_s"],
            "codex_terminal": cx.get("terminal"),
            "codex_quality": cx.get("quality"),
            "codex_status": cx.get("status"),
            "codex_evidence": cx.get("evidence_count"),
            "codex_cited_evidence": cx.get("cited_evidence_count"),
            "codex_credits": round(cx_credits, 4),
            "codex_tokens_total": cx_cost.get("tokens_total"),
            "codex_duration_s": cx.get("duration_s"),
            "codex_first_content_s": cx.get("first_content_s"),
            "codex_max_silence_s": cx.get("max_silence_s"),
            "codex_run_id": cx.get("run_id"),
            "harness_run_id": h["run_id"],
            "quality_regression": (
                h["quality"] == "verified"
                and cx.get("quality") == "partial"),
            "missing": cx.get("missing") or [],
        })
    dist_h = {}
    dist_c = {}
    for r in rows:
        dist_h[r["harness_quality"]] = dist_h.get(r["harness_quality"], 0) + 1
        dist_c[r["codex_quality"]] = dist_c.get(r["codex_quality"], 0) + 1
    refusals = [r["id"] for r in rows
                if r["codex_terminal"] == "证据不足拒绝"]
    summary = {
        "harness_quality_dist": dist_h, "codex_quality_dist": dist_c,
        "codex_refusals": refusals,
        "codex_credits_total": round(sum(r["codex_credits"]
                                         for r in rows), 4),
        "harness_credits_total": round(sum(r["harness_credits_total"]
                                           for r in rows), 4),
        "codex_evidence_total": sum(r["codex_evidence"] or 0 for r in rows),
        "harness_evidence_total": sum(r["harness_evidence"] for r in rows),
        "regressions": [r["id"] for r in rows if r["quality_regression"]],
    }
    out = {"summary": summary, "rows": rows}
    json.dump(out, open(os.path.join(HERE, "compare-24.json"), "w"),
              ensure_ascii=False, indent=1)
    lines = [
        "# P1c 24 任务对照（Codex vs Harness 轮）", "",
        f"- Harness 质量分布：{dist_h}",
        f"- Codex 质量分布：{dist_c}",
        f"- Codex 证据不足拒绝：{refusals or '0'}",
        f"- credits 总账：Codex {summary['codex_credits_total']} vs "
        f"Harness（父+子运行）{summary['harness_credits_total']}",
        f"- 证据条数总计：Codex {summary['codex_evidence_total']} vs "
        f"Harness {summary['harness_evidence_total']}（口径差异见归因）",
        f"- 质量回退项（verified→partial）：{summary['regressions'] or '无'}",
        "",
        "| ID | 类别 | Harness 终态/质量 | Codex 终态/质量 | H 证据 | "
        "C 证据（引用） | H credits | C credits |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        lines.append(
            f"| {r['id']} | {r['cat']} | {r['harness_terminal']}/"
            f"{r['harness_quality']} | {r['codex_terminal']}/"
            f"{r['codex_quality']} | {r['harness_evidence']} | "
            f"{r['codex_evidence']}（{r['codex_cited_evidence']}） | "
            f"{r['harness_credits_total']} | {r['codex_credits']} |")
    open(os.path.join(HERE, "compare-24.md"), "w").write(
        "\n".join(lines) + "\n")
    print(json.dumps(summary, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
