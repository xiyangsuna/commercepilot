#!/usr/bin/env python3
"""汇总 audit-results-v2.jsonl（同 id 取最后一条）→ markdown 表 + 分布统计。"""
import json, os, collections, statistics

HERE = os.path.dirname(os.path.abspath(__file__))
ORDER = ["S1", "S2", "S3", "S4", "S5", "L1", "L2", "L3", "L4", "L5",
         "C1", "C2", "C3", "C4", "C5", "H1", "H2", "H3", "H4",
         "R1", "R2", "R3", "R4", "R5"]
recs = {}
for line in open(os.path.join(HERE, "audit-results-v2.jsonl")):
    line = line.strip()
    if not line:
        continue
    r = json.loads(line)
    if r.get("id"):
        recs[r["id"]] = r

rows = [recs[i] for i in ORDER if i in recs]
print(f"tasks: {len(rows)}/24  missing: {[i for i in ORDER if i not in recs]}")
dist = collections.Counter(r["terminal"] for r in rows)
print("terminal dist:", dict(dist))
print()
print("| 任务 | 类别 | 终态 | 耗时s | 证据 | 独立源 | 路线 | 触点(输入/审批) | 首内容s | 最大静默s | 断裂点 |")
print("|---|---|---|---|---|---|---|---|---|---|---|")
for r in rows:
    print(f"| {r['id']} {r['instruction'][:18]} | {r['cat']} | {r['terminal']} "
          f"| {r['duration_s']} | {r['evidence_count']} | {r.get('independent_sources')} "
          f"| {r['route_events']} | {r['touchpoints_input']}/{r['touchpoints_approval']} "
          f"| {r['first_content_s']} | {r['max_silence_s']} "
          f"| {'；'.join(r['thinking_breaks']) or '无'} |")
print()
fc = [r["first_content_s"] for r in rows if r["first_content_s"] is not None]
sil = [r["max_silence_s"] for r in rows if r["max_silence_s"] is not None]
print(f"first_content: median={statistics.median(fc):.2f} max={max(fc):.2f} n={len(fc)}")
print(f"max_silence: median={statistics.median(sil):.1f} max={max(sil):.1f} "
      f">10s tasks={sum(1 for s in sil if s > 10)}")
print(f"reached_terminal: {sum(1 for r in rows if r.get('reached_terminal'))}/{len(rows)}")
brk = collections.Counter()
for r in rows:
    for b in r["thinking_breaks"]:
        brk[b.split("×")[0]] += 1
print("breaks:", dict(brk.most_common()))
print()
for r in rows:
    if r["terminal"] in ("证据不足拒绝", "错误", "卡死/未终态"):
        print(f"{r['id']} {r['terminal']} q={r['quality']} stop={r['stop_reason']} "
              f"missing={str(r['missing'])[:200]} gap={r['gap_kinds']} "
              f"critic={r['critic_passed']} srcs={r['independent_sources']} "
              f"cov={r['citation_coverage']} artifacts={[a.get('kind') for a in r['artifacts']]}")
with open(os.path.join(HERE, "audit-summary.json"), "w") as f:
    json.dump({"dist": dict(dist), "rows": rows}, f, ensure_ascii=False, indent=1)
