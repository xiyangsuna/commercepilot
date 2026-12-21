#!/usr/bin/env python3
"""Harness 审计复现脚本（只诊断，不改产品代码）。

双路径真跑 3 类问题，全部打 systemd 试用后端 127.0.0.1:8000：
A 新路径（前端工作台真实入口）：POST /api/agent/tasks + SSE /api/agent/runs/{id}/events
B 旧路径（任务字面 + 前端 api.ts 仍在用）：POST /api/team/run + 轮询 /api/team/runs 可见性

凭据只从 trial.env 读取注入登录请求，不打印、不落盘。
产物：本目录下 timing.json + 每案 events/snapshot/response JSON。
"""
import json
import os
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import httpx

BASE = "http://127.0.0.1:8000"
OUT = Path(__file__).resolve().parent
ENV_PATH = Path.home() / "workspace/goals/commercepilot-agent/hidden_files/trial.env"

CASES = [
    ("selection", "猫砂现在值不值得做"),
    ("chitchat", "你好，你能做什么"),
    ("support", "客户说快递三天没到怎么回"),
]

TERMINAL_TYPES = {"run.completed", "run.failed", "run.cancelled"}


def load_env():
    env = {}
    for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            env[k] = v
    return env


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def login(client, env):
    r = client.post("/api/auth/login", json={
        "username": env.get("OWNER_USERNAME", "sang"),
        "password": env["OWNER_PASSWORD"],
    }, timeout=15)
    r.raise_for_status()
    return r.json()


def run_new_path(client, name, instruction):
    """新路径：受理计时 + SSE 全量事件到达时间。"""
    rec = {"case": name, "instruction": instruction, "path": "agent_tasks"}
    t0 = time.monotonic()
    rec["t0_wall"] = now_iso()
    r = client.post("/api/agent/tasks", json={
        "instruction": instruction,
        "idempotency_key": f"harness-audit-{name}-{uuid.uuid4().hex[:8]}",
    }, timeout=30)
    rec["accept_s"] = round(time.monotonic() - t0, 3)
    rec["accept_status"] = r.status_code
    body = r.json()
    rec["accept_body"] = body
    run_id = body.get("run_id")
    rec["run_id"] = run_id
    print(f"[{name}] new-path accept {rec['accept_s']}s status={r.status_code} run={run_id}", flush=True)
    if not run_id:
        return rec
    events = []
    heartbeats = 0
    first_event_s = None
    first_content_s = None
    content_types = {"plan.phase", "plan.preview", "plan.step_added", "plan.created",
                     "reasoning.delta", "message.delta", "tool.started",
                     "conclusion.delta", "conclusion.emitted", "message.status"}
    stream_deadline = time.monotonic() + 720
    terminal = None
    with client.stream("GET", f"/api/agent/runs/{run_id}/events",
                       params={"after_seq": 0}, timeout=httpx.Timeout(30, read=60)) as resp:
        rec["sse_status"] = resp.status_code
        for line in resp.iter_lines():
            if time.monotonic() > stream_deadline:
                rec["stream_timeout"] = True
                break
            if not line:
                continue
            if line.startswith(":"):
                heartbeats += 1
                continue
            if not line.startswith("data:"):
                continue
            try:
                ev = json.loads(line[5:].strip())
            except Exception:
                continue
            at = round(time.monotonic() - t0, 3)
            ev["_arrival_s"] = at
            events.append(ev)
            if first_event_s is None:
                first_event_s = at
            if first_content_s is None and ev.get("type") in content_types:
                first_content_s = at
            if ev.get("type") in TERMINAL_TYPES:
                terminal = ev.get("type")
                break
    rec["first_event_s"] = first_event_s
    rec["first_content_s"] = first_content_s
    rec["terminal_event"] = terminal
    rec["heartbeats"] = heartbeats
    rec["event_count"] = len(events)
    rec["last_event_s"] = events[-1]["_arrival_s"] if events else None
    # 静默间隔分析
    arrivals = [e["_arrival_s"] for e in events]
    gaps = [round(b - a, 3) for a, b in zip(arrivals, arrivals[1:])]
    rec["max_gap_s"] = max(gaps) if gaps else None
    rec["gaps_over_6s"] = sum(1 for g in gaps if g > 6)
    types = {}
    for e in events:
        types[e.get("type")] = types.get(e.get("type"), 0) + 1
    rec["event_types"] = types
    (OUT / f"new_{name}_events.json").write_text(
        json.dumps(events, ensure_ascii=False, indent=1), encoding="utf-8")
    # 快照
    try:
        snap = client.get(f"/api/agent/runs/{run_id}", timeout=20).json()
    except Exception as e:
        snap = {"snapshot_error": f"{type(e).__name__}: {e}"}
    (OUT / f"new_{name}_snapshot.json").write_text(
        json.dumps(snap, ensure_ascii=False, indent=1), encoding="utf-8")
    rec["final_status"] = snap.get("run_status") or snap.get("status")
    rec["result_quality"] = snap.get("result_quality")
    plan = snap.get("plan") or {}
    rec["plan_execution_mode"] = (plan.get("scope") or {}).get("execution_mode") or plan.get("execution_mode")
    rec["plan_scope_reason"] = (plan.get("scope") or {}).get("execution_mode_reason")
    print(f"[{name}] new-path done events={len(events)} first={first_event_s}s "
          f"first_content={first_content_s}s max_gap={rec['max_gap_s']}s final={rec['final_status']}", flush=True)
    return rec


def run_legacy_path(client, name, goal):
    """旧路径：POST /api/team/run 同步等待 + 轮询 runs 可见性与健康延迟。"""
    rec = {"case": name, "instruction": goal, "path": "team_run"}
    base = client.get("/api/team/runs", timeout=20).json()
    baseline_ids = {i.get("run_id") for i in base.get("items", [])}
    rec["baseline_run_count"] = len(baseline_ids)
    result = {}

    def _post():
        t0 = time.monotonic()
        try:
            r = client.post("/api/team/run", json={"goal": goal, "market": "all"},
                            timeout=1200)
            result["accept_s"] = round(time.monotonic() - t0, 3)
            result["status"] = r.status_code
            result["body"] = r.json()
        except Exception as e:
            result["accept_s"] = round(time.monotonic() - t0, 3)
            result["error"] = f"{type(e).__name__}: {e}"

    t0 = time.monotonic()
    rec["t0_wall"] = now_iso()
    th = threading.Thread(target=_post, daemon=True)
    th.start()
    visible_at = None
    visible_id = None
    health_samples = []
    poll = 0
    while th.is_alive():
        time.sleep(2)
        poll += 1
        try:
            items = client.get("/api/team/runs", timeout=10).json().get("items", [])
            new_ids = [i.get("run_id") for i in items if i.get("run_id") not in baseline_ids]
            if new_ids and visible_at is None:
                visible_at = round(time.monotonic() - t0, 3)
                visible_id = new_ids[0]
        except Exception:
            pass
        if poll % 5 == 0:
            hs = time.monotonic()
            try:
                client.get("/api/health/ready", timeout=10)
                health_samples.append(round(time.monotonic() - hs, 3))
            except Exception:
                health_samples.append(None)
    th.join(timeout=5)
    rec.update(result)
    rec["run_visible_at_s"] = visible_at
    rec["run_visible_id"] = visible_id
    rec["health_ready_samples_s"] = health_samples
    body = result.get("body") or {}
    rec["run_id"] = body.get("run_id")
    rec["run_status"] = body.get("status")
    rec["executor"] = body.get("executor")
    rec["steps"] = [
        {"agent": s.get("agent"), "duration_ms": s.get("duration_ms"),
         "executor": s.get("executor"), "degraded": s.get("degraded"),
         "evidence_count": len(s.get("evidence", [])),
         "usage_calls": (s.get("usage") or {}).get("calls"),
         "usage_tool_calls": (s.get("usage") or {}).get("tool_calls"),
         "provider": (s.get("usage") or {}).get("provider"),
         "qoder_credits": (s.get("usage") or {}).get("qoder_credits"),
         "conclusion": str(s.get("conclusion", ""))[:120]}
        for s in body.get("steps", [])
    ]
    (OUT / f"legacy_{name}_response.json").write_text(
        json.dumps(body, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[{name}] legacy done accept={result.get('accept_s')}s visible_at={visible_at}s "
          f"run={rec['run_id']} steps={len(rec['steps'])}", flush=True)
    return rec


def main():
    env = load_env()
    timing = {"started_at": now_iso(), "base": BASE, "new_path": [], "legacy_path": []}
    with httpx.Client(base_url=BASE, trust_env=False) as client:
        me = login(client, env)
        timing["login_user"] = me.get("username")
        timing["login_role"] = me.get("role")
        print(f"login ok user={me.get('username')} role={me.get('role')}", flush=True)
        for name, instruction in CASES:
            timing["new_path"].append(run_new_path(client, name, instruction))
            (OUT / "timing.json").write_text(
                json.dumps(timing, ensure_ascii=False, indent=1), encoding="utf-8")
        for name, instruction in CASES:
            timing["legacy_path"].append(run_legacy_path(client, name, instruction))
            (OUT / "timing.json").write_text(
                json.dumps(timing, ensure_ascii=False, indent=1), encoding="utf-8")
    timing["finished_at"] = now_iso()
    (OUT / "timing.json").write_text(
        json.dumps(timing, ensure_ascii=False, indent=1), encoding="utf-8")
    print("ALL DONE", flush=True)


if __name__ == "__main__":
    main()
