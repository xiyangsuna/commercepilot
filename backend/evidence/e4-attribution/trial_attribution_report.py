"""E4 真实存量归因分布（试用库只读统计，零 credits、零写入）。

口径：
- 数据源：试用 PG（15433）只读事务（default_transaction_read_only=on），
  仅 SELECT；不写归因表（落表由集成线部署后 backfill 触发）。
- 分母：终态 codex 运行（codex_run_map.engine='codex' 或事件含
  agent_role='codex_kernel'，与 E1 覆盖率同口径）。
- 归因：observability_attribution 纯规则引擎内存计算（与线上落表
  同一代码路径 attribute_signals），模型未开启。
- 回流候选：从真实失败/低分样本按环节多样性+置信度选 ≥5 条，
  写入 backend/eval/attribution_candidates.jsonl（指纹去重，
  pending_review，标注来源 run）。
输出 JSON 到 stdout 并落 trial-attribution-report.json。
"""
import hashlib
import json
import os
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

ENV_FILE = Path.home() / "workspace/goals/commercepilot-agent" \
    / "hidden_files/trial.env"
for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
    line = line.strip()
    if line and not line.startswith("#") and "=" in line:
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import psycopg  # noqa: E402
from psycopg.rows import dict_row  # noqa: E402

from app.observability_attribution import (  # noqa: E402
    CATEGORIES, EXPECTED_BY_CATEGORY, attribute_signals, eligibility,
    extract_signals)

conn = psycopg.connect(os.environ["DATABASE_URL"], autocommit=True,
                       row_factory=dict_row)
conn.execute("SET default_transaction_read_only = on")
cur = conn.cursor()

runs = cur.execute(
    "SELECT r.* FROM runs r"
    " LEFT JOIN codex_run_map m ON m.run_id = r.run_id"
    " WHERE r.run_status IN ('completed','failed','cancelled',"
    " 'interrupted','waiting_approval')"
    " AND (m.engine = 'codex' OR EXISTS ("
    "   SELECT 1 FROM agent_run_events e WHERE e.run_id = r.run_id"
    "   AND e.agent_role = 'codex_kernel'))"
    " ORDER BY r.created_at ASC").fetchall()

attributed = []
for run in runs:
    run_id = run["run_id"]
    events = []
    for e in cur.execute(
            "SELECT seq, type, agent_role, step_id, payload_json,"
            " occurred_at FROM agent_run_events WHERE run_id=%s"
            " ORDER BY seq ASC", (run_id,)).fetchall():
        payload = e["payload_json"]
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except Exception:
                payload = {}
        events.append({"seq": int(e["seq"]), "type": e["type"],
                       "agent_role": e["agent_role"],
                       "step_id": e["step_id"],
                       "payload": payload if isinstance(payload, dict)
                       else {"value": payload},
                       "occurred_at": str(e["occurred_at"] or "")})
    evidence = cur.execute(
        "SELECT evidence_id, source FROM agent_evidence WHERE run_id=%s",
        (run_id,)).fetchall()
    ledger = cur.execute(
        "SELECT * FROM codex_cost_ledger WHERE run_id=%s",
        (run_id,)).fetchone() or {}
    approvals = cur.execute(
        "SELECT status, decided_by FROM agent_approvals WHERE run_id=%s",
        (run_id,)).fetchall()
    scores = {r["name"]: r["value"] for r in cur.execute(
        "SELECT name, value FROM trace_scores WHERE run_id=%s",
        (run_id,)).fetchall()}
    bundle = {"run": {k: (str(v) if v is not None else None)
                      for k, v in run.items()},
              "events": events, "evidence": evidence,
              "ledger": ledger, "approvals": approvals,
              "scores": scores}
    sig = extract_signals(bundle)
    result = attribute_signals(sig)
    if result is None:
        continue
    attributed.append({
        "run_id": run_id,
        "created_at": str(run.get("created_at") or ""),
        "run_status": sig["run_status"],
        "result_quality": sig["result_quality"],
        "stop_reason": sig["stop_reason"],
        "goal": sig["goal"][:200],
        "category": result["category"],
        "tags": result["tags"],
        "confidence": result["confidence"],
        "basis": result["basis"],
        "eligibility_reasons": result["eligibility_reasons"],
    })
conn.close()

now = datetime.now(timezone.utc)
week_ago = (now - timedelta(days=7)).isoformat()
week = [a for a in attributed if a["created_at"] >= week_ago]


def distribution(rows):
    counts = Counter(a["category"] for a in rows)
    total = len(rows)
    return [{"category": code, "label": meta["label"],
             "count": counts.get(code, 0),
             "rate": round(counts.get(code, 0) / total, 4) if total else None}
            for code, meta in CATEGORIES.items()]


def tag_counts(rows):
    counts = Counter(t for a in rows for t in a["tags"])
    return dict(counts)


# 回流候选：环节多样性优先（每环节先取置信度最高 1 条），再按置信度补足
by_cat = {}
for a in sorted(attributed, key=lambda x: -x["confidence"]):
    by_cat.setdefault(a["category"], []).append(a)
picked, seen = [], set()
for code in CATEGORIES:
    if by_cat.get(code):
        a = by_cat[code][0]
        picked.append(a)
        seen.add(a["run_id"])
picked_goals = {a["goal"] for a in picked}
for a in sorted(attributed, key=lambda x: -x["confidence"]):
    if len(picked) >= 8:
        break
    if a["run_id"] not in seen and a["goal"] not in picked_goals:
        picked.append(a)
        seen.add(a["run_id"])
        picked_goals.add(a["goal"])
for a in sorted(attributed, key=lambda x: -x["confidence"]):
    if len(picked) >= 8:
        break
    if a["run_id"] not in seen:
        picked.append(a)
        seen.add(a["run_id"])

candidates = []
for a in picked:
    fp = hashlib.sha256(
        f"{a['run_id']}|{a['category']}".encode()).hexdigest()[:16]
    candidates.append({
        "candidate_id": f"attr-cand-{fp}", "fingerprint": fp,
        "source_run_id": a["run_id"], "category": a["category"],
        "category_label": CATEGORIES[a["category"]]["label"],
        "tags": a["tags"], "goal": a["goal"],
        "expected": EXPECTED_BY_CATEGORY[a["category"]],
        "basis": a["basis"], "confidence": a["confidence"],
        "run_status": a["run_status"],
        "result_quality": a["result_quality"],
        "status": "pending_review",
        "created_at": now.isoformat(),
        "source": "trial_stock_readonly_2026-12-23",
    })

eval_path = Path(__file__).resolve().parents[2] / "eval" \
    / "attribution_candidates.jsonl"
known = set()
if eval_path.exists():
    for line in eval_path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            known.add(json.loads(line).get("fingerprint"))
added = 0
with open(eval_path, "a", encoding="utf-8") as fh:
    for cand in candidates:
        if cand["fingerprint"] not in known:
            fh.write(json.dumps(cand, ensure_ascii=False) + "\n")
            added += 1

report = {
    "generated_at": now.isoformat(),
    "caliber": "试用 PG 只读事务 SELECT；终态 codex 运行为分母；"
               "纯规则归因内存计算（与线上落表同一 attribute_signals）；"
               "模型未开启，零 credits，零写入试用库",
    "terminal_codex_runs": len(runs),
    "run_created_range": [str(runs[0]["created_at"]) if runs else None,
                          str(runs[-1]["created_at"]) if runs else None],
    "attributed_total": len(attributed),
    "distribution_all_stock": distribution(attributed),
    "tag_counts_all_stock": tag_counts(attributed),
    "last_7d": {
        "window_start": week_ago,
        "attributed": len(week),
        "distribution": distribution(week),
        "tag_counts": tag_counts(week),
    },
    "candidates": {
        "picked": len(candidates),
        "newly_written_to_eval_file": added,
        "file": "backend/eval/attribution_candidates.jsonl",
        "items": candidates,
    },
    "samples": attributed,
}
out_path = Path(__file__).parent / "trial-attribution-report.json"
out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2),
                    encoding="utf-8")
print(json.dumps({k: report[k] for k in (
    "generated_at", "caliber", "terminal_codex_runs",
    "run_created_range", "attributed_total", "distribution_all_stock",
    "tag_counts_all_stock", "last_7d")}, ensure_ascii=False, indent=2))
print("candidates picked:", len(candidates), "newly written:", added)
for cand in candidates:
    print("-", cand["category_label"], cand["confidence"],
          cand["source_run_id"][:12], cand["goal"][:60])
