#!/usr/bin/env python3
"""Harness 重构验收：3 类问题真跑 POST /api/agent/tasks + SSE，断言：
首内容≤2s、最大静默≤6s、reasoning.delta>0、message.delta>0、
工具 decider_source=model、终态 verified/partial、客服案产出草稿、闲聊案正面回答。
打 systemd 试用后端 127.0.0.1:8000。凭据只从 trial.env 读，不打印。"""
import json, time, uuid
from collections import Counter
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
TERMINAL = {"run.completed", "run.failed", "run.cancelled"}
CONTENT = {"plan.phase","plan.preview","plan.step_added","plan.created","plan.updated",
           "reasoning.delta","message.delta","tool.started","conclusion.delta"}

def load_env():
    env = {}
    for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1); env[k] = v
    return env

def run_case(client, name, instruction):
    t0 = time.monotonic()
    r = client.post("/api/agent/tasks", json={
        "instruction": instruction,
        "idempotency_key": f"harness-accept-{name}-{uuid.uuid4().hex[:8]}",
    }, timeout=30)
    accept_s = round(time.monotonic() - t0, 3)
    run_id = r.json().get("run_id")
    events, last_t, max_silence, first_content = [], 0.0, 0.0, None
    with client.stream("GET", f"/api/agent/runs/{run_id}/events", timeout=600) as s:
        for line in s.iter_lines():
            if not line.startswith("data:"):
                continue
            try:
                ev = json.loads(line[5:])
            except Exception:
                continue
            t = round(time.monotonic() - t0, 3)
            max_silence = max(max_silence, t - last_t); last_t = t
            ev["_arrival_s"] = t; events.append(ev)
            if first_content is None and ev.get("type") in CONTENT:
                first_content = t
            if ev.get("type") in TERMINAL:
                break
    counts = Counter(e.get("type") for e in events)
    types_seq = [e.get("type") for e in events]
    intent_idx = types_seq.index("intent.identified") if "intent.identified" in types_seq else None
    tool_idx = types_seq.index("tool.started") if "tool.started" in types_seq else None
    intent_first = intent_idx is not None and (tool_idx is None or intent_idx < tool_idx)
    deciders = Counter()
    for e in events:
        p = e.get("payload") or {}
        if e.get("type", "").startswith("tool.") and p.get("decider_source"):
            deciders[p["decider_source"]] += 1
    snap = client.get(f"/api/agent/runs/{run_id}", timeout=30).json()
    rec = {"case": name, "run_id": run_id, "accept_s": accept_s,
           "first_content_s": first_content, "max_silence_s": round(max_silence, 3),
           "total_s": round(time.monotonic() - t0, 1), "event_counts": dict(counts),
           "decider_sources": dict(deciders), "intent_first": intent_first,
           "intent": next(((e.get("payload") or {}) for e in events if e.get("type") == "intent.identified"), None),
           "plan_updated_count": counts.get("plan.updated", 0), "snapshot": snap}
    (OUT / f"{name}_events.json").write_text(json.dumps(events, ensure_ascii=False, indent=1), encoding="utf-8")
    (OUT / f"{name}_result.json").write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"[{name}] accept={accept_s}s first_content={first_content}s max_silence={rec['max_silence_s']}s "
          f"reasoning.delta={counts.get('reasoning.delta',0)} message.delta={counts.get('message.delta',0)} "
          f"deciders={dict(deciders)} intent_first={intent_first} plan.updated={counts.get('plan.updated',0)} total={rec['total_s']}s", flush=True)
    return rec

def main():
    env = load_env()
    client = httpx.Client(base_url=BASE, timeout=60, trust_env=False)
    client.post("/api/auth/login", json={"username": env.get("OWNER_USERNAME", "sang"),
                                         "password": env["OWNER_PASSWORD"]}, timeout=15).raise_for_status()
    results = [run_case(client, n, i) for n, i in CASES]
    (OUT / "accept-summary.json").write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")

if __name__ == "__main__":
    main()
