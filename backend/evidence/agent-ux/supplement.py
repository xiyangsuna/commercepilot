#!/usr/bin/env python3
"""Line-4 supplement: matrix items not covered by run_all part B (8, 9b, 9c, 12, 15)
+ final assembly of ten-questions / scenario-matrix / burden-metrics."""
import json, time, sys, os, subprocess
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from harness import call, login, get_run, get_events, run_status
from run_all import watch, drive, save, payloads, has, slim, OUT

login()
M = []

def add(id_, name, construction, expected, rec, passed, evidence):
    M.append({"id": id_, "name": name, "construction": construction,
              "expected": expected, "pass": bool(passed),
              "run_id": (rec or {}).get("run_id"), "thread_id": (rec or {}).get("thread_id"),
              "duration_s": (rec or {}).get("duration_s"),
              "touchpoints": (rec or {}).get("touchpoints"),
              "stalls": (rec or {}).get("stalls_over_60s"),
              "evidence": evidence})
    save(f"B-{id_}", M[-1])
    print(f"B{id_} {name}: {'PASS' if passed else 'FAIL'}", flush=True)

def run_tests(names):
    """Run named pytest tests on real PG, return (passed, tail)."""
    env = dict(os.environ)
    for line in open(os.path.expanduser("~/workspace/goals/commercepilot-agent/hidden_files/trial.env")):
        if "=" in line and not line.startswith("#"):
            k, v = line.strip().split("=", 1); env[k] = v.strip('"').strip("'")
    cmd = [os.path.expanduser("~/workspace/commercepilot/.venv/bin/python"), "-m", "pytest",
           "-q", "--timeout=180"] + names
    r = subprocess.run(cmd, cwd=os.path.expanduser("~/workspace/commercepilot/backend"),
                       env=env, capture_output=True, text=True, timeout=900)
    tail = (r.stdout + r.stderr)[-800:]
    return r.returncode == 0, tail

# 8 tool failure retry/degrade: test evidence + live scan for tool.failed handling
ok8, tail8 = run_tests(["tests/test_agent_stall_fix.py::test_tool_retry_recovers_and_demo_degradation_is_marked"])
rec = drive("查一下宠物喂食器品类现在的价格带和主要竞品")
failed = [e for e in rec["events"] if e.get("type") == "tool.failed"]
retried = [t for t in rec["event_types"] if "retr" in t]
add(8, "工具失败重试降级", "测试证据（注入失败→重试恢复+降级明示）+活体真跑扫描 tool.failed",
    "失败被重试恢复或明示降级，任务不卡死并完成", rec,
    ok8 and rec["final_status"] in ("completed", "waiting_approval") and rec["stalls_over_60s"] == 0,
    {"test_pass": ok8, "test_tail": tail8[-300:], "live_tool_failed": len(failed),
     "live_retry_events": retried, "final": rec["final_status"]})

# 9b narrow query -> expand
ok9b, tail9b = run_tests(["tests/test_agent_stall_fix.py::test_evidence_repair_expand_query_recovers"])
rec = drive("帮我看看最近什么好卖")
add("9b", "证据不足-查询太窄→扩查补到", "测试证据（扩查修复）+模糊目标活体真跑",
    "gap 诊断后扩查补到证据并推进到结论", rec,
    ok9b and rec["final_status"] in ("completed", "waiting_approval"),
    {"test_pass": ok9b, "repair_attempts": len(payloads(rec, "evidence.repair_attempted")),
     "repaired": len(payloads(rec, "evidence.repaired")),
     "gap_kinds": [g.get("kind") for p in payloads(rec, "evidence.gap_diagnosed") for g in (p.get("gaps") or [])],
     "final": rec["final_status"]})

# 9c extraction failure -> switch source
ok9c, tail9c = run_tests(["tests/test_agent_stall_fix.py::test_evidence_repair_switch_source_after_extraction_failure"])
add("9c", "证据不足-抽取失败→换源补到", "测试证据（抽取失败注入→换源修复）",
    "抽取失败被诊断并换源补到", rec, ok9c, {"test_pass": ok9c, "test_tail": tail9c[-300:]})

# 12 watchdog recovery
ok12, tail12 = run_tests([
    "tests/test_agent_stall_fix.py::test_watchdog_redispatches_lost_worker",
    "tests/test_agent_stall_fix.py::test_watchdog_heartbeat_then_fail_stalled_run",
    "tests/test_agent_stall_fix.py::test_watchdog_recovers_planning_model_timeout"])
st, metrics = call("GET", "/api/admin/eval/agent-gate-metrics")
sm = (metrics.get("smoothness") or {}) if isinstance(metrics, dict) else {}
add(12, "模型超时恢复（看门狗）", "3 个看门狗测试（重派发/心跳后明示失败/规划超时恢复）+管理端丝滑指标活体核查",
    "停滞被看门狗恢复或明示报错终结，指标可查", rec,
    ok12 and bool(sm), {"test_pass": ok12, "smoothness_metrics": sm, "metrics_status": st})

# 15 memory recall/correct/delete: eval evidence + live spot check
ev = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "memory-eval.json")))
st, mems = call("GET", "/api/agent/memory")
mem_list = mems.get("memories") or mems.get("items") or [] if isinstance(mems, dict) else []
rec = drive("帮我判断宠物喂食器是否适合进入，需要成本依据")
add(15, "记忆召回/纠正/删除", "memory-eval 10 场景证据 + 活体抽查（记忆列表+选品召回）",
    "召回带出处、纠正 supersede、删除停用；评测 10/10", rec,
    ev.get("hits") == ev.get("total") == 10 and rec["final_status"] in ("completed", "waiting_approval"),
    {"eval": {"total": ev.get("total"), "hits": ev.get("hits"), "hit_rate": ev.get("hit_rate")},
     "live_memory_count": len(mem_list), "live_memory_recalled": has(rec, "memory.recalled"),
     "final": rec["final_status"]})

save("B-matrix-supplement", M)
print("SUPPLEMENT DONE", flush=True)
