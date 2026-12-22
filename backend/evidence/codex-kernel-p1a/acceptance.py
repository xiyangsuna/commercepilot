#!/usr/bin/env python3
"""P1a 验收脚本：经试用栈 API（127.0.0.1:8000）真跑验收门。

用法：acceptance.py three-cases|toolset|fault-kill|fault-mcp|dual-write|model-loop-smoke
凭据只从 trial.env 读入进程，不打印。httpx trust_env=False。
"""
import json
import os
import sys
import time

import httpx

BASE = "http://127.0.0.1:8000"
EVIDENCE_DIR = os.path.dirname(os.path.abspath(__file__))
TRIAL_ENV = os.path.expanduser(
    "~/workspace/goals/commercepilot-agent/hidden_files/trial.env")


def _env():
    env = {}
    for line in open(TRIAL_ENV, encoding="utf-8"):
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def client():
    env = _env()
    c = httpx.Client(base_url=BASE, trust_env=False, timeout=60)
    r = c.post("/api/auth/login", json={
        "username": env.get("OWNER_USERNAME", "sang"),
        "password": env.get("OWNER_PASSWORD", "")})
    r.raise_for_status()
    return c


def create_run(c, instruction, engine="codex"):
    r = c.post("/api/codex/runs", json={"instruction": instruction,
                                        "engine": engine})
    r.raise_for_status()
    return r.json()


def get_run(c, run_id):
    r = c.get(f"/api/codex/runs/{run_id}")
    r.raise_for_status()
    return r.json()


def decide(c, approval_id, decision="accept"):
    r = c.post(f"/api/codex/approvals/{approval_id}/decide",
               json={"decision": decision})
    return r


def wait_terminal(c, run_id, timeout_s=900, approve_elicitation=True):
    """轮询至终态；elicitation 执行审批自动 accept（模拟用户点击），
    草稿审批不自动决定（终态 waiting_approval 即验收终点）。"""
    t0 = time.time()
    decided = set()
    while time.time() - t0 < timeout_s:
        run = get_run(c, run_id)
        status = run["run_status"]
        approvals = run.get("approvals") or []
        pending = [a for a in approvals if a.get("status") == "pending"]
        elicitations = [a for a in pending
                        if (a.get("action") or {}).get("kind")
                        == "mcp_elicitation"]
        if approve_elicitation:
            for a in elicitations:
                if a["approval_id"] not in decided:
                    decide(c, a["approval_id"], "accept")
                    decided.add(a["approval_id"])
        draft_pending = [a for a in pending
                         if (a.get("action") or {}).get("kind")
                         in ("draft_publish", "write_proposal")]
        if status in ("completed", "failed", "cancelled", "interrupted"):
            return run, round(time.time() - t0, 1)
        if status == "waiting_approval" and draft_pending \
                and not elicitations:
            # 确认稳定：再等一轮避免收尾竞态
            time.sleep(2)
            run2 = get_run(c, run_id)
            if run2["run_status"] == "waiting_approval":
                return run2, round(time.time() - t0, 1)
        time.sleep(2)
    return get_run(c, run_id), round(time.time() - t0, 1)


def case_result(name, run, elapsed):
    m = run.get("metrics") or {}
    return {
        "case": name, "run_id": run["run_id"],
        "run_status": run["run_status"],
        "terminal_state": run.get("terminal_state"),
        "result_quality": run.get("result_quality"),
        "first_content_s": m.get("first_content_s"),
        "max_silence_s": m.get("max_silence_s"),
        "seq_monotonic": m.get("seq_monotonic"),
        "seq_contiguous": m.get("seq_contiguous"),
        "reasoning_delta_count": m.get("reasoning_delta_count"),
        "delegate_commentary_count": m.get("delegate_commentary_count"),
        "heartbeat_count": m.get("heartbeat_count"),
        "evidence_count": run.get("evidence_count"),
        "credits": run.get("credits"),
        "elapsed_s": elapsed,
        "approvals": [{"id": a["approval_id"], "status": a["status"],
                       "kind": (a.get("action") or {}).get("kind")}
                      for a in run.get("approvals") or []],
    }


CASES = [
    ("selection", "猫砂现在值不值得做", "waiting_approval"),
    ("chat", "你好，你能做什么", "completed"),
    ("support", "客户说快递三天没到，怎么回？请给出回复草稿",
     "waiting_approval"),
]


def three_cases(c):
    results = []
    for name, prompt, _expected in CASES:
        print(f"=== case {name}: {prompt}", flush=True)
        created = create_run(c, prompt, "codex")
        run, elapsed = wait_terminal(c, created["run_id"], timeout_s=900)
        res = case_result(name, run, elapsed)
        print(json.dumps(res, ensure_ascii=False, indent=1), flush=True)
        results.append(res)
    path = os.path.join(EVIDENCE_DIR, "three-cases.json")
    json.dump(results, open(path, "w"), ensure_ascii=False, indent=1)
    return results


def toolset(c):
    r = c.get("/api/codex/toolset")
    r.raise_for_status()
    data = r.json()
    print(json.dumps(data["assertion"], ensure_ascii=False, indent=1))
    json.dump(data, open(os.path.join(EVIDENCE_DIR, "toolset.json"), "w"),
              ensure_ascii=False, indent=1)
    return data


def fault_kill(c):
    print("=== fault-kill: 选品例运行中杀 app-server", flush=True)
    created = create_run(c, "猫砂现在值不值得做", "codex")
    run_id = created["run_id"]
    # 等 delegate 开始（事件出现 delegate_tool_started 或 20s）
    t0 = time.time()
    while time.time() - t0 < 120:
        run = get_run(c, run_id)
        types = (run.get("metrics") or {}).get("event_types") or {}
        if types.get("delegate_tool_started") or \
                types.get("delegate_commentary"):
            break
        time.sleep(2)
    r = c.post("/api/codex/supervisor/kill",
               json={"server": "sang", "enabled": True})
    print("kill:", r.status_code, r.text[:200], flush=True)
    run, elapsed = wait_terminal(c, run_id, timeout_s=300)
    res = case_result("fault-kill", run, elapsed)
    types = (run.get("metrics") or {}).get("event_types") or {}
    res["gap_recovered_count"] = types.get("gap_recovered", 0)
    res["event_types"] = types
    print(json.dumps(res, ensure_ascii=False, indent=1))
    json.dump(res, open(os.path.join(EVIDENCE_DIR, "fault-kill.json"), "w"),
              ensure_ascii=False, indent=1)
    return res


def fault_mcp(c):
    print("=== fault-mcp: 停用 delegate server 后跑闲聊例", flush=True)
    r = c.post("/api/codex/mcp-toggle",
               json={"server": "delegate", "enabled": False})
    print("toggle off:", r.status_code, r.text[:200], flush=True)
    try:
        created = create_run(c, "你好，你能做什么", "codex")
        run, elapsed = wait_terminal(c, created["run_id"], timeout_s=300)
        res = case_result("fault-mcp", run, elapsed)
        res["event_types"] = (run.get("metrics") or {}).get("event_types")
        print(json.dumps(res, ensure_ascii=False, indent=1))
        json.dump(res, open(os.path.join(EVIDENCE_DIR, "fault-mcp.json"),
                            "w"), ensure_ascii=False, indent=1)
        return res
    finally:
        c.post("/api/codex/mcp-toggle",
               json={"server": "delegate", "enabled": True})


def dual_write(c):
    print("=== dual-write: 同题双引擎", flush=True)
    prompt = "你好，你能做什么"
    out = {}
    for engine in ("codex", "model_loop"):
        created = create_run(c, prompt, engine)
        run, elapsed = wait_terminal(c, created["run_id"], timeout_s=600)
        out[engine] = case_result(f"dual-{engine}", run, elapsed)
        print(json.dumps(out[engine], ensure_ascii=False, indent=1),
              flush=True)
    json.dump(out, open(os.path.join(EVIDENCE_DIR, "dual-write.json"), "w"),
              ensure_ascii=False, indent=1)
    return out


def model_loop_smoke(c):
    print("=== model-loop smoke: 默认引擎一例", flush=True)
    created = create_run(c, "你好，你能做什么", "model_loop")
    run, elapsed = wait_terminal(c, created["run_id"], timeout_s=600)
    res = case_result("model-loop-smoke", run, elapsed)
    print(json.dumps(res, ensure_ascii=False, indent=1))
    json.dump(res, open(os.path.join(EVIDENCE_DIR,
                                     "model-loop-smoke.json"), "w"),
              ensure_ascii=False, indent=1)
    return res


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "three-cases"
    c = client()
    print("login ok", flush=True)
    {"three-cases": three_cases, "toolset": toolset,
     "fault-kill": fault_kill, "fault-mcp": fault_mcp,
     "dual-write": dual_write,
     "model-loop-smoke": model_loop_smoke}[mode](c)
