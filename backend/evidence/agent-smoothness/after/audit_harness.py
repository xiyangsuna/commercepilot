#!/usr/bin/env python3
"""丝滑度审计 harness：试用栈真跑 4 个真实任务，逐条记录 SSE 事件到达。

与 resilience harness 的差异：本脚本用真 SSE 长连接（非 once=1 轮询），
记录每条事件的本地到达时刻（单调钟）与服务端 occurred_at，量化：
提交→首事件 / 首内容事件延迟、事件间隔分布、最大静默、批量到达峰值、
工具开始→结果间隔、澄清/自动填充打断、传输延迟（occurred→到达）。

用法：python3 audit_harness.py [task_id ...]   # 缺省跑全部 4 个
产物：同目录 <task_id>.json（原始事件）+ summary.json（量化汇总）
"""
import json
import os
import statistics
import sys
import threading
import time
import urllib.error
import urllib.request
import http.cookiejar
from datetime import datetime, timezone

BASE = "http://127.0.0.1:8000"
HERE = os.path.dirname(os.path.abspath(__file__))
ENV = {}
for line in open(os.path.expanduser(
        "~/workspace/goals/commercepilot-agent/hidden_files/trial.env")):
    line = line.strip()
    if "=" in line and not line.startswith("#"):
        k, v = line.split("=", 1)
        ENV[k.strip()] = v.strip().strip('"').strip("'")

cj = http.cookiejar.CookieJar()
opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))

TERMINAL = {"completed", "failed", "cancelled", "interrupted"}
# 「有内容」事件：用户能感知到实质进展的类型（排除纯心跳 message.status waiting）
CONTENT_TYPES = {
    "plan.created", "plan.revised", "plan.confirmed", "plan.round",
    "tool.started", "tool.progress", "tool.completed", "tool.failed",
    "message.delta", "reflection.round", "requery.started",
    "critic.challenge", "critic.revision", "critic.completed",
    "conclusion.emitted", "evidence.added", "evidence.gap_diagnosed",
    "evidence.repair_attempted", "evidence.repaired",
    "evidence.action_required", "route.planned", "route.switched",
    "route.attempted", "route.exhausted", "input.required",
    "input.auto_filled", "approval.required", "artifact.created",
    "artifact.revised", "agent.delegated", "agent.started",
    "agent.completed", "agent.handoff", "step.blocked", "step.skipped",
    "run.completed", "run.failed", "action.receipt", "decider.decision",
}

TASKS = [
    ("T1-selection", "选品类",
     "帮我看看宠物用品最近什么好卖，给选品建议"),
    ("T2-support", "客服类",
     "帮我生成一条客服回复草稿：顾客问宠物喂食器保修多久、能不能退换货"),
    ("T3-review", "经营复盘类",
     "帮我做经营复盘：看看最近订单、库存和退款情况，给改进建议"),
    ("T4-long", "长任务（多步综合）",
     "综合分析宠物用品：先判断宠物喂食器值不值得做，再测算利润，最后给上架文案草稿"),
]

TASK_CAP_S = 600          # 单任务总上限
STALL_LIMIT_S = 300       # 无事件超过此值记卡死并停
APPROVAL_GRACE_S = 20     # 进入 waiting_approval 后再观察的秒数


def call(method, path, body=None, timeout=30):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        BASE + path, data=data, method=method,
        headers={"Content-Type": "application/json"})
    try:
        with opener.open(req, timeout=timeout) as r:
            raw = r.read().decode()
            return r.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, {"raw": raw[:500]}


def login():
    st, b = call("POST", "/api/auth/login",
                 {"username": "sang", "password": ENV["OWNER_PASSWORD"]})
    assert st == 200, (st, b)
    return b


def get_run(run_id):
    st, b = call("GET", f"/api/agent/runs/{run_id}")
    return b if st == 200 else {}


def run_status(run):
    if isinstance(run, dict):
        r = run.get("run") or run
        return r.get("run_status") or r.get("status") or ""
    return ""


def payload_summary(p):
    if not isinstance(p, dict):
        return str(p)[:160]
    keys = [k for k in ("status", "tool", "note", "human_summary", "phase",
                        "round", "decision", "verdict", "question",
                        "streaming", "elapsed_s", "duration_ms",
                        "first_token_latency_ms", "delta_index")
            if k in p]
    bits = []
    for k in keys:
        v = p[k]
        bits.append(f"{k}={str(v)[:60]}")
    txt = p.get("text") or ""
    if txt:
        bits.append(f"text[{len(txt)}字]={txt[:40]!r}")
    return "; ".join(bits)[:300] or f"keys={sorted(p)[:8]}"


class SSEReader(threading.Thread):
    """真 SSE 长连接逐行读取，记录到达时刻（含心跳注释行）。"""

    def __init__(self, run_id, t_submit_mono):
        super().__init__(daemon=True)
        self.run_id = run_id
        self.t0 = t_submit_mono
        self.events = []       # {arrival_s, wall, type, seq, occurred_at, payload_bytes, summary, payload}
        self.heartbeats = []   # arrival_s list
        self.stop_flag = threading.Event()
        self.error = None
        self.connected_s = None

    def run(self):
        url = f"{BASE}/api/agent/runs/{self.run_id}/events?after_seq=0"
        req = urllib.request.Request(url, method="GET",
                                     headers={"Accept": "text/event-stream"})
        try:
            resp = opener.open(req, timeout=10)
        except Exception as ex:
            self.error = f"connect: {ex}"
            return
        self.connected_s = round(time.monotonic() - self.t0, 3)
        buf = b""
        cur = {}
        try:
            while not self.stop_flag.is_set():
                try:
                    chunk = resp.read1(65536)
                except Exception:
                    # socket timeout 等：检查停止标志后继续
                    if self.stop_flag.is_set():
                        break
                    continue
                if not chunk:
                    break  # 服务端关闭（终态收尾）
                buf += chunk
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    line = line.decode("utf-8", "replace").rstrip("\r")
                    now = time.monotonic() - self.t0
                    if line.startswith(":"):
                        self.heartbeats.append(round(now, 3))
                    elif line.startswith("data:"):
                        cur["data"] = line[5:].strip()
                    elif line.startswith("event:"):
                        cur["event"] = line[6:].strip()
                    elif line == "" and "data" in cur:
                        try:
                            ev = json.loads(cur["data"])
                        except Exception:
                            cur = {}
                            continue
                        raw = cur["data"].encode()
                        self.events.append({
                            "arrival_s": round(now, 3),
                            "wall": datetime.now(timezone.utc).isoformat(),
                            "type": ev.get("type") or cur.get("event") or "",
                            "seq": ev.get("seq"),
                            "occurred_at": ev.get("occurred_at"),
                            "step_id": ev.get("step_id"),
                            "agent_role": ev.get("agent_role"),
                            "payload_bytes": len(raw),
                            "summary": payload_summary(ev.get("payload") or {}),
                            "payload": ev.get("payload") or {},
                        })
                        cur = {}
        except Exception as ex:
            self.error = str(ex)
        finally:
            try:
                resp.close()
            except Exception:
                pass


def pct(vals, q):
    if not vals:
        return None
    s = sorted(vals)
    idx = min(len(s) - 1, max(0, int(round(q / 100 * (len(s) - 1)))))
    return round(s[idx], 2)


def parse_ts(s):
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except Exception:
        return None


def analyze(rec):
    evs = rec["events"]
    t_submit = 0.0  # arrival_s 以提交开始为 0
    m = {}
    m["event_count"] = len(evs)
    m["heartbeat_count"] = len(rec["heartbeats"])
    m["sse_connect_s"] = rec.get("sse_connect_s")
    m["submit_latency_s"] = rec.get("submit_latency_s")
    if not evs:
        m["note"] = "无事件到达"
        return m
    arrivals = [e["arrival_s"] for e in evs]
    m["first_event_s"] = arrivals[0]
    content = [e for e in evs if e["type"] in CONTENT_TYPES]
    m["first_content_s"] = content[0]["arrival_s"] if content else None
    m["first_content_type"] = content[0]["type"] if content else None
    for label, types in (("first_delta", {"message.delta"}),
                         ("first_plan", {"plan.created", "plan.round"}),
                         ("first_tool_started", {"tool.started"}),
                         ("first_tool_result", {"tool.completed", "tool.failed"}),
                         ("first_conclusion", {"conclusion.emitted"})):
        hit = [e for e in evs if e["type"] in types]
        m[f"{label}_s"] = hit[0]["arrival_s"] if hit else None
    # 到达间隔
    gaps = [round(b - a, 3) for a, b in zip(arrivals, arrivals[1:])]
    m["arrival_gap_p50_s"] = pct(gaps, 50)
    m["arrival_gap_p95_s"] = pct(gaps, 95)
    m["arrival_gap_max_s"] = round(max(gaps), 2) if gaps else None
    m["arrival_gap_mean_s"] = round(statistics.mean(gaps), 2) if gaps else None
    # 最大静默（含提交→首事件）
    silences = [{"from_s": 0.0, "to_s": arrivals[0],
                 "dur_s": round(arrivals[0], 2), "after_type": "(提交)"}]
    for a, b, e in zip(arrivals, arrivals[1:], evs):
        silences.append({"from_s": a, "to_s": b, "dur_s": round(b - a, 2),
                         "after_type": e["type"],
                         "after_summary": e["summary"][:120]})
    silences.sort(key=lambda x: -x["dur_s"])
    m["max_silence_s"] = silences[0]["dur_s"]
    m["top_silences"] = silences[:5]
    m["silence_over_10s"] = sum(1 for s in silences if s["dur_s"] > 10)
    m["silence_over_30s"] = sum(1 for s in silences if s["dur_s"] > 30)
    m["silence_over_60s"] = sum(1 for s in silences if s["dur_s"] > 60)
    # 批量到达：任意 1s 窗口内事件数峰值 + 同 occurred 秒事件数
    peak = 0
    j = 0
    for i, a in enumerate(arrivals):
        while arrivals[j] < a - 1.0:
            j += 1
        peak = max(peak, i - j + 1)
    m["burst_peak_1s"] = peak
    occ_secs = [int(parse_ts(e["occurred_at"]) or 0) for e in evs]
    from collections import Counter
    m["same_occurred_second_peak"] = max(Counter(occ_secs).values()) if occ_secs else 0
    # 传输延迟 occurred→到达（同机时钟，arrival 墙钟 - occurred_at）
    delays = []
    for e in evs:
        occ = parse_ts(e["occurred_at"])
        wall = parse_ts(e["wall"])
        if occ and wall:
            delays.append(round(wall - occ, 3))
    m["transport_delay_p50_s"] = pct(delays, 50)
    m["transport_delay_p95_s"] = pct(delays, 95)
    m["transport_delay_max_s"] = round(max(delays), 2) if delays else None
    # 生产间隔（occurred_at 差）：后端真实产出节奏
    occ = [parse_ts(e["occurred_at"]) for e in evs]
    occ = [o for o in occ if o]
    ogaps = [round(b - a, 3) for a, b in zip(occ, occ[1:])]
    m["produce_gap_p50_s"] = pct(ogaps, 50)
    m["produce_gap_p95_s"] = pct(ogaps, 95)
    m["produce_gap_max_s"] = round(max(ogaps), 2) if ogaps else None
    # 工具间隔
    starts = {}
    tools = []
    for e in evs:
        p = e["payload"]
        cid = p.get("tool_call_id") or ""
        if e["type"] == "tool.started":
            starts[cid] = e
        elif e["type"] in ("tool.completed", "tool.failed") and cid in starts:
            s = starts.pop(cid)
            prog = sum(1 for x in evs
                       if x["type"] == "tool.progress"
                       and (x["payload"].get("tool_call_id") == cid))
            tools.append({
                "tool": p.get("tool") or s["payload"].get("tool"),
                "observed_s": round(e["arrival_s"] - s["arrival_s"], 2),
                "duration_ms": p.get("duration_ms"),
                "progress_events": prog,
                "result_payload_bytes": e["payload_bytes"],
                "status": e["type"],
            })
    m["tools"] = tools
    m["tool_count"] = len(tools)
    m["tool_observed_max_s"] = max((t["observed_s"] for t in tools), default=None)
    m["tools_without_progress"] = sum(1 for t in tools if t["progress_events"] == 0)
    # 流式与心跳
    deltas = [e for e in evs if e["type"] == "message.delta"]
    m["delta_count"] = len(deltas)
    m["delta_chars"] = sum(len((e["payload"].get("text") or "")) for e in deltas)
    status_evs = [e for e in evs if e["type"] == "message.status"]
    m["message_status_count"] = len(status_evs)
    m["message_status_waiting"] = sum(
        1 for e in status_evs if e["payload"].get("status") == "waiting")
    ftl = [e["payload"].get("first_token_latency_ms") for e in status_evs
           if e["payload"].get("first_token_latency_ms") is not None]
    m["first_token_latency_ms"] = ftl
    # 打断类
    m["input_required"] = sum(1 for e in evs if e["type"] == "input.required")
    m["input_auto_filled"] = sum(1 for e in evs if e["type"] == "input.auto_filled")
    m["clarification_timeout"] = sum(1 for e in evs if e["type"] == "clarification.timeout")
    m["approval_required"] = sum(1 for e in evs if e["type"] == "approval.required")
    m["route_events"] = sum(1 for e in evs if e["type"].startswith("route."))
    m["evidence_repair_events"] = sum(
        1 for e in evs if e["type"].startswith("evidence."))
    m["watchdog_events"] = sum(1 for e in evs if e["type"].startswith("watchdog."))
    m["retry_like_events"] = sum(
        1 for e in evs if "retry" in e["type"] or "requery" in e["type"])
    # 载荷体积
    m["max_payload_bytes"] = max(e["payload_bytes"] for e in evs)
    big = max(evs, key=lambda e: e["payload_bytes"])
    m["max_payload_type"] = big["type"]
    m["total_payload_bytes"] = sum(e["payload_bytes"] for e in evs)
    # 类型直方图
    m["type_histogram"] = dict(Counter(e["type"] for e in evs).most_common())
    m["duration_s"] = rec.get("duration_s")
    m["final_status"] = rec.get("final_status")
    m["stop_reason"] = rec.get("stop_reason")
    return m


def drive(task_id, label, instruction):
    print(f"\n=== {task_id} {label} ===", flush=True)
    print(f"指令：{instruction}", flush=True)
    t0 = time.monotonic()
    st, b = call("POST", "/api/agent/threads", {"instruction": instruction})
    submit_latency = round(time.monotonic() - t0, 3)
    assert st in (200, 201, 202), (st, b)
    run_id, thread_id = b["run_id"], b["thread_id"]
    print(f"run={run_id} 提交耗时 {submit_latency}s", flush=True)
    reader = SSEReader(run_id, t0)
    reader.start()
    status, stop_reason = "", ""
    approval_since = None
    last_status_print = 0
    while True:
        elapsed = time.monotonic() - t0
        run = get_run(run_id)
        status = run_status(run)
        last_arr = reader.events[-1]["arrival_s"] if reader.events else 0.0
        silence = elapsed - last_arr
        if elapsed - last_status_print >= 20:
            last_status_print = elapsed
            print(f"  [{elapsed:.0f}s] status={status} events={len(reader.events)} "
                  f"静默={silence:.0f}s", flush=True)
        if status in TERMINAL:
            # 等 SSE 收尾事件排空
            time.sleep(3)
            stop_reason = "terminal"
            break
        if status == "waiting_approval":
            if approval_since is None:
                approval_since = elapsed
                print(f"  [{elapsed:.0f}s] 进入 waiting_approval", flush=True)
            elif elapsed - approval_since > APPROVAL_GRACE_S:
                stop_reason = "waiting_approval"
                break
        if silence > STALL_LIMIT_S and elapsed > STALL_LIMIT_S:
            stop_reason = f"stall_over_{STALL_LIMIT_S}s"
            print(f"  卡死：{silence:.0f}s 无事件", flush=True)
            break
        if elapsed > TASK_CAP_S:
            stop_reason = "cap_timeout"
            break
        time.sleep(2)
    reader.stop_flag.set()
    time.sleep(1)
    duration = round(time.monotonic() - t0, 1)
    run = get_run(run_id)
    rec = {
        "task_id": task_id, "label": label, "instruction": instruction,
        "thread_id": thread_id, "run_id": run_id,
        "submit_latency_s": submit_latency,
        "sse_connect_s": reader.connected_s,
        "sse_error": reader.error,
        "duration_s": duration,
        "final_status": run_status(run) or status,
        "stop_reason": stop_reason,
        "run_snapshot_status": {
            "result_quality": (run.get("run") or run).get("result_quality"),
            "stop_reason": (run.get("run") or run).get("stop_reason"),
            "last_event_seq": (run.get("run") or run).get("last_event_seq"),
        },
        "heartbeats": reader.heartbeats,
        "events": reader.events,
    }
    rec["metrics"] = analyze(rec)
    path = os.path.join(HERE, f"{task_id}.json")
    with open(path, "w") as f:
        json.dump(rec, f, ensure_ascii=False, indent=1)
    m = rec["metrics"]
    print(f"完成：status={rec['final_status']} 时长={duration}s "
          f"事件={m.get('event_count')} 首事件={m.get('first_event_s')}s "
          f"首内容={m.get('first_content_s')}s 最大静默={m.get('max_silence_s')}s "
          f"停止={stop_reason}", flush=True)
    return rec


def main():
    login()
    print("登录成功", flush=True)
    only = set(sys.argv[1:])
    results = []
    for task_id, label, instruction in TASKS:
        if only and task_id not in only:
            continue
        try:
            results.append(drive(task_id, label, instruction))
        except Exception as ex:
            print(task_id, "ERROR", ex, flush=True)
            results.append({"task_id": task_id, "label": label,
                            "error": str(ex)})
    summary = [{
        "task_id": r["task_id"], "label": r.get("label"),
        "instruction": r.get("instruction"),
        "final_status": r.get("final_status"),
        "stop_reason": r.get("stop_reason"),
        "duration_s": r.get("duration_s"),
        "metrics": r.get("metrics"),
        "error": r.get("error"),
    } for r in results]
    with open(os.path.join(HERE, "summary.json"), "w") as f:
        json.dump(summary, f, ensure_ascii=False, indent=1)
    print("\n=== 汇总 ===", flush=True)
    for s in summary:
        m = s.get("metrics") or {}
        print(f"{s['task_id']}: status={s.get('final_status')} "
              f"dur={s.get('duration_s')}s ev={m.get('event_count')} "
              f"first={m.get('first_event_s')} content={m.get('first_content_s')} "
              f"silence_max={m.get('max_silence_s')} burst={m.get('burst_peak_1s')} "
              f"delta={m.get('delta_count')} tools={m.get('tool_count')}",
              flush=True)
    return results


if __name__ == "__main__":
    main()
