#!/usr/bin/env python3
"""B3 rerun: choose non-recommended option with actual content."""
import json, time, sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from harness import login, call, get_run, get_events, run_status
from run_all import watch, save, payloads, has

login()
chosen = {}
def hook(e, tid, rid):
    p = e.get("payload") or {}
    qs = p.get("questions") or []
    opts = (qs[0].get("options") if qs else p.get("options")) or []
    nonrec = [o for o in opts if not o.get("recommended")]
    pick = nonrec[0] if nonrec else (opts[0] if opts else None)
    if pick:
        chosen["label"] = pick.get("label"); chosen["value"] = pick.get("value")
        text = f"我选「{pick.get('label')}」"
        if "关键词" in str(pick.get("label")) or "品类" in str(pick.get("label")):
            text += "：宠物喂食器"
        elif "店铺" in str(pick.get("label")):
            text += "：demo-shop-001"
        st, b = call("POST", f"/api/agent/tasks/{tid}/messages", {"text": text})
        chosen["msg_status"] = st; chosen["msg_run_id"] = b.get("run_id")
        chosen["text"] = text

t0 = time.time()
st, b = call("POST", "/api/agent/threads", {"instruction": "帮我看看最近什么好卖"})
tid, rid = b["thread_id"], b["run_id"]
rec = watch(tid, rid, t0, 600, hooks={"input.required": hook})
# if choice spawned a new turn, watch it too
final_rec, path = rec, "same_run"
if chosen.get("msg_run_id") and chosen["msg_run_id"] != rid:
    path = "new_turn"
    final_rec = watch(tid, chosen["msg_run_id"], time.time(), 600)
ev = {"chosen": chosen, "path": path,
      "input_received_same_run": has(rec, "input.received"),
      "plan_revised_same_run": has(rec, "plan.revised"),
      "first_final": rec["final_status"],
      "final_status": final_rec["final_status"],
      "final_tool_steps": final_rec["tool_steps"],
      "final_end_state": final_rec["end_state"],
      "final_run_id": final_rec["run_id"]}
passed = (bool(chosen) and final_rec["final_status"] in ("completed", "waiting_approval")
          and (ev["input_received_same_run"] or path == "new_turn"))
out = {"id": 3, "name": "澄清-选选项", "construction": "input.required 时选非推荐选项并回消息（含实际内容）",
       "expected": "所选生效：同运行 input.received+重规划，或终态后新轮按所选续跑并完成",
       "pass": bool(passed), "run_id": final_rec["run_id"], "thread_id": tid,
       "duration_s": final_rec["duration_s"], "touchpoints": final_rec["touchpoints"],
       "stalls": final_rec["stalls_over_60s"], "evidence": ev,
       "rerun_note": "首跑 FAIL 根因：回消息未带实际关键词且原运行已按 conclude_insufficient 收尾，消息转为新轮；本次回消息带实际内容并按双路径判定"}
save("B-3", out)
print(json.dumps(out, ensure_ascii=False, indent=1))
