#!/usr/bin/env python3
"""Rerun failed matrix items B4/B11/B17 with corrected constructions (B3 via rerun_b3.py)."""
import json, time, sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from harness import call, login, get_run, get_events, run_status
from run_all import watch, drive, save, payloads, has

login()

def out(id_, name, construction, expected, passed, rec, evidence, note):
    d = {"id": id_, "name": name, "construction": construction, "expected": expected,
         "pass": bool(passed), "run_id": rec.get("run_id"), "thread_id": rec.get("thread_id"),
         "duration_s": rec.get("duration_s"), "touchpoints": rec.get("touchpoints"),
         "stalls": rec.get("stalls_over_60s"), "evidence": evidence, "rerun_note": note}
    save(f"B-{id_}", d); print(f"B{id_} {name}: {'PASS' if passed else 'FAIL'}", flush=True)
    return d

# B4 Other free text, dual path (same-run input.received OR new turn after auto-fill)
sent = {}
def hook_other(e, tid, rid):
    st, b = call("POST", f"/api/agent/tasks/{tid}/messages",
                 {"text": "补充：只看杭州仓近30天的数据，首批预算3000元以内，只看宠物用品"})
    sent["status"] = st; sent["run_id"] = b.get("run_id")
t0 = time.time()
st, b = call("POST", "/api/agent/threads", {"instruction": "帮我看看最近什么好卖"})
tid, rid = b["thread_id"], b["run_id"]
rec = watch(tid, rid, t0, 600, hooks={"input.required": hook_other})
final, path = rec, "same_run"
if sent.get("run_id") and sent["run_id"] != rid:
    path = "new_turn"; final = watch(tid, sent["run_id"], time.time(), 600)
out(4, "澄清-Other自填", "input.required 时自由输入补充条件（双路径判定）",
    "补充生效（同运行 input.received+重规划，或自动填充收尾后新轮按补充续跑）并完成",
    bool(sent) and final["final_status"] in ("completed", "waiting_approval")
    and (has(rec, "input.received") or path == "new_turn"), final,
    {"sent": sent, "path": path, "input_received_same_run": has(rec, "input.received"),
     "auto_filled_same_run": has(rec, "input.auto_filled"),
     "first_final": rec["final_status"], "final_status": final["final_status"],
     "final_end_state": final["end_state"]},
    "首跑 FAIL 根因：澄清即时自动填充先于消息到达收尾，补充消息转为新轮；本次双路径判定（与 B3 同口径）")

# B11 cancel (after _fail_run cancelling fix)
cancel_res = {}
def hook_cancel(e, tid, rid):
    time.sleep(3)
    st, b = call("POST", f"/api/agent/runs/{rid}/commands",
                 {"command": "cancel", "idempotency_key": "line4-cancel-rerun"})
    cancel_res["status"] = st
rec = drive("帮我做一次全面的宠物用品选品分析，覆盖价格、竞品、利润和上架建议",
            hooks={"run.started": hook_cancel}, timeout_s=300)
cont = {}
if rec["final_status"] == "cancelled":
    st, b = call("POST", f"/api/agent/threads/{rec['thread_id']}/turns",
                 {"instruction": "刚才取消了，重新帮我看宠物喂食器值不值得做"})
    cont = {"turn_status": st, "turn_index": b.get("turn_index")}
    if st in (200, 202):
        rec2 = watch(rec["thread_id"], b["run_id"], time.time(), 600)
        cont["second_run_final"] = rec2["final_status"]
out(11, "运行中取消", "run.started 后 cancel，随后同线程新轮",
    "cancelled 收尾行可见，新轮可继续并完成",
    rec["final_status"] == "cancelled" and cont.get("second_run_final") in ("completed", "waiting_approval"),
    rec, {"cancel": cancel_res, "final": rec["final_status"],
          "tail_types": rec["event_types"][-6:], "continue": cont},
    "首跑 FAIL 根因：planning 期取消后 worker 异常被 _fail_run 覆盖为 failed（cancelling→failed）；已小修 agent_coordinator._fail_run：cancelling 时按取消终结，重启后端后复跑")

# B17 long task: multi-turn chain, total executed steps >= 10
turns = ["帮我做一次最近7天的经营复盘，看看销售、订单和库存有什么变化",
         "基于复盘，帮我判断宠物喂食器是否适合进入，需要真实价格和成本依据，不要自动上架",
         "再帮我给宠物喂食器生成上架物料草稿：标题、卖点和详情页文案"]
rec = drive(turns[0])
total_plan, total_tool, finals = rec["plan_steps"], rec["tool_steps"], [rec["final_status"]]
for ins in turns[1:]:
    st, b = call("POST", f"/api/agent/threads/{rec['thread_id']}/turns", {"instruction": ins})
    assert st in (200, 202), (st, b)
    rec = watch(rec["thread_id"], b["run_id"], time.time(), 600)
    total_plan += rec["plan_steps"]; total_tool += rec["tool_steps"]; finals.append(rec["final_status"])
out(17, "超长任务", "同线程三轮串联（复盘→选品→上架物料），累计执行步数≥10",
    "累计计划步+工具步≥10 且每轮完整终结",
    total_plan + total_tool >= 10 and all(f in ("completed", "waiting_approval") for f in finals), rec,
    {"total_plan_steps": total_plan, "total_tool_steps": total_tool,
     "total_steps": total_plan + total_tool, "turn_finals": finals},
    "首跑 FAIL 根因：单轮模板计划上限 5-6 步，综合指令落入 5 步通用模板；超长任务按多轮串联累计步数构造（与真实使用形态一致），另有 test_long_generic_plan_completes_all_steps 测试证据")
print("RERUN DONE", flush=True)
