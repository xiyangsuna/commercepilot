#!/usr/bin/env python3
"""Assemble final ten-questions.json / scenario-matrix.json / burden-metrics.json from /tmp/line4."""
import json, os, glob
OUT = "/tmp/line4"
HERE = os.path.dirname(os.path.abspath(__file__))

def load(p):
    with open(p) as f: return json.load(f)

# ten questions
tq = load(f"{OUT}/A-ten-questions.json")
questions = []
for r in tq:
    if "error" in r:
        questions.append({**r, "pass": False}); continue
    questions.append({
        "label": r["label"], "question": r["question"],
        "run_id": r["run_id"], "thread_id": r["thread_id"],
        "duration_s": r["duration_s"], "tool_steps": r["tool_steps"],
        "plan_steps": r["plan_steps"], "event_count": r["event_count"],
        "touchpoints": r["touchpoints"], "one_click_touchpoints": r["one_click_touchpoints"],
        "touchpoint_detail": r["touchpoint_detail"],
        "stalls_over_60s": r["stalls_over_60s"], "max_event_gap_s": r["max_event_gap_s"],
        "final_status": r["final_status"], "end_state": r["end_state"],
        "you_only_click": r["touchpoints"],
        "pass": bool(r["smooth"]),
    })
ten = {"generated_from": "trial stack 127.0.0.1:8000 live runs (run_all.py part A)",
       "standard": "0 卡死（>60s 无事件且无状态文案）、0 无声等待、除审批外触点=0 或全一键",
       "questions": questions,
       "summary": {"total": len(questions),
                   "passed": sum(1 for q in questions if q.get("pass")),
                   "total_stalls": sum(q.get("stalls_over_60s", 0) for q in questions),
                   "total_touchpoints": sum(q.get("touchpoints", 0) for q in questions),
                   "total_one_click": sum(q.get("one_click_touchpoints", 0) for q in questions)}}
with open(f"{HERE}/ten-questions.json", "w") as f: json.dump(ten, f, ensure_ascii=False, indent=1)
print("ten:", ten["summary"])

# scenario matrix: merge B-*.json (B-3 overwritten by rerun if present)
items = {}
for p in glob.glob(f"{OUT}/B-*.json"):
    if "matrix" in p: continue
    d = load(p)
    if isinstance(d, dict) and "id" in d: items[str(d["id"])] = d
order = ["1","2","3","4","5","6","7","8","9a","9b","9c","9d","9e","10","11","12","13","14","15","16","17"]
matrix = [items[k] for k in order if k in items]
missing = [k for k in order if k not in items]
sm = {"generated_from": "trial stack live runs (run_all.py part B + rerun_b3.py + supplement.py); 证据不足五场景含线1测试证据+活体真跑",
      "standard": "逐项 pass/fail+证据（run_id/事件要点）；任一项不过如实记录根因",
      "known_partials": ["审批无独立「建议替代」按钮（拒绝反馈文本等价）",
                          "步级恢复为 steer 形态（后端无步级重跑命令）"],
      "items": matrix,
      "summary": {"total": len(matrix), "passed": sum(1 for m in matrix if m["pass"]),
                  "failed": [m["id"] for m in matrix if not m["pass"]], "missing": missing}}
with open(f"{HERE}/scenario-matrix.json", "w") as f: json.dump(sm, f, ensure_ascii=False, indent=1)
print("matrix:", sm["summary"])

# burden metrics
tp_total = sum(q.get("touchpoints", 0) for q in questions)
oc_total = sum(q.get("one_click_touchpoints", 0) for q in questions)
bm = {"generated_from": "ten-questions.json 活体真跑 touchpoint.required 计数",
      "total_touchpoints": tp_total, "one_click_touchpoints": oc_total,
      "one_click_rate": round(oc_total / tp_total, 4) if tp_total else 1.0,
      "non_approval_blocking_touchpoints": sum(
          1 for q in questions for t in q.get("touchpoint_detail", [])
          if t["type"] != "approval.required" and not t["one_click"]),
      "per_question": [{"label": q["label"], "you_only_click": q.get("you_only_click"),
                        "touchpoints": q.get("touchpoints"),
                        "one_click": q.get("one_click_touchpoints")} for q in questions],
      "standard": "除审批外触点=0 或全一键；每题「你只需点 N 次」= touchpoints"}
with open(f"{HERE}/burden-metrics.json", "w") as f: json.dump(bm, f, ensure_ascii=False, indent=1)
print("burden:", bm["total_touchpoints"], bm["one_click_rate"])
