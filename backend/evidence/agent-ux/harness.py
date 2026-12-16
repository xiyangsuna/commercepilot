#!/usr/bin/env python3
"""Line-4 acceptance harness: drive trial stack Thread API, record metrics."""
import json, time, sys, urllib.request, urllib.error, http.cookiejar, os

BASE = "http://127.0.0.1:8000"
ENV = {}
for line in open(os.path.expanduser("~/workspace/goals/commercepilot-agent/hidden_files/trial.env")):
    line = line.strip()
    if "=" in line and not line.startswith("#"):
        k, v = line.split("=", 1); ENV[k.strip()] = v.strip().strip('"').strip("'")

cj = http.cookiejar.CookieJar()
opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))

def call(method, path, body=None, timeout=30):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method,
        headers={"Content-Type": "application/json"})
    try:
        with opener.open(req, timeout=timeout) as r:
            raw = r.read().decode()
            return r.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        try: return e.code, json.loads(raw)
        except Exception: return e.code, {"raw": raw[:500]}

def login():
    st, b = call("POST", "/api/auth/login",
                 {"username": "sang", "password": ENV["OWNER_PASSWORD"]})
    assert st == 200, (st, b)
    return b

TERMINAL = {"completed", "failed", "cancelled"}

def get_run(run_id):
    st, b = call("GET", f"/api/agent/runs/{run_id}")
    return b

def get_events(run_id, after=0):
    req = urllib.request.Request(
        BASE + f"/api/agent/runs/{run_id}/events?after_seq={after}&once=1",
        method="GET")
    try:
        with opener.open(req, timeout=30) as r:
            raw = r.read().decode()
    except urllib.error.HTTPError:
        return []
    out = []
    for line in raw.splitlines():
        if line.startswith("data: "):
            try: out.append(json.loads(line[6:]))
            except Exception: pass
    return out

def run_status(run):
    if isinstance(run, dict):
        r = run.get("run") or run
        return r.get("run_status") or r.get("status") or ""
    return ""

def drive(instruction, timeout_s=600, on_event=None, label=""):
    """Create thread, poll until terminal or approval-wait; return record."""
    t0 = time.time()
    st, b = call("POST", "/api/agent/threads", {"instruction": instruction})
    assert st in (200, 201, 202), (st, b)
    thread_id, run_id = b["thread_id"], b["run_id"]
    return watch(thread_id, run_id, t0, timeout_s, on_event, label)

def watch(thread_id, run_id, t0, timeout_s=600, on_event=None, label=""):
    events, seen, last_ev_t, stalls, max_gap = [], 0, time.time(), 0, 0.0
    status, approval_wait_since = "", None
    while time.time() - t0 < timeout_s:
        evs = get_events(run_id, seen)
        now = time.time()
        for e in evs:
            seen = max(seen, e.get("seq", seen))
            events.append(e)
            last_ev_t = now
            if on_event: on_event(e, thread_id, run_id)
        run = get_run(run_id)
        status = run_status(run)
        if status in TERMINAL:
            break
        # approval waiting: run in waiting_approval-ish status
        if "approval" in str(status):
            if approval_wait_since is None: approval_wait_since = now
            break
        gap = now - last_ev_t
        max_gap = max(max_gap, gap)
        if gap > 60:
            stalls += 1
            last_ev_t = now  # count each 60s window once
        time.sleep(2)
    dur = time.time() - t0
    tps = [e for e in events
           if isinstance(e.get("payload"), dict)
           and isinstance(e["payload"].get("touchpoint"), dict)
           and e["payload"]["touchpoint"].get("required")]
    one_click = [e for e in tps if _one_click(e)]
    steps = len([e for e in events if e.get("type") in
                 ("tool.completed", "tool.failed", "step.completed")])
    return {
        "label": label, "thread_id": thread_id, "run_id": run_id,
        "duration_s": round(dur, 1), "final_status": status,
        "event_count": len(events), "steps": steps,
        "touchpoints": len(tps), "one_click_touchpoints": len(one_click),
        "stalls_over_60s": stalls, "max_event_gap_s": round(max_gap, 1),
        "event_types": [e.get("type") for e in events],
        "events": events,
    }

def _one_click(e):
    p = e.get("payload") or {}
    tp = p.get("touchpoint") or {}
    if tp.get("one_click") or tp.get("kind") in ("approval", "option", "quick_fill"):
        return True
    if p.get("options"): return True
    return False

if __name__ == "__main__":
    login()
    rec = drive(sys.argv[1] if len(sys.argv) > 1 else "你好，你能帮我做什么",
                timeout_s=int(sys.argv[2]) if len(sys.argv) > 2 else 300)
    print(json.dumps({k: v for k, v in rec.items() if k != "events"},
                     ensure_ascii=False, indent=1))
    for e in rec["events"]:
        p = e.get("payload") or {}
        print(e.get("seq"), e.get("type"), str(p)[:220])
