#!/usr/bin/env python3
"""P1b 验收脚本：经试用栈 API（127.0.0.1:8000）真跑验收门。

用法：acceptance.py three-cases|toolset|fault-kill|fault-mcp|
fault-approval-timeout|fault-delegate-hang|domain-toggle|model-loop-smoke
凭据只从 trial.env 读入进程，不打印。httpx trust_env=False。
事件核查经试用 PG 只读查询 agent_run_events（同机证据口径）。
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
    return c.post(f"/api/codex/approvals/{approval_id}/decide",
                  json={"decision": decision})


def events_of(run_id):
    import psycopg
    url = _env().get("DATABASE_URL", "")
    c = psycopg.connect(url, autocommit=True)
    try:
        rows = c.execute(
            "SELECT seq, type, payload_json, occurred_at"
            " FROM agent_run_events"
            " WHERE run_id=%s ORDER BY seq", (run_id,)).fetchall()
        out = []
        for seq, etype, payload, occurred_at in rows:
            if isinstance(payload, str):
                try:
                    payload = json.loads(payload)
                except Exception:
                    payload = {"raw": payload[:200]}
            out.append({"seq": seq, "type": etype,
                        "payload": payload or {},
                        "occurred_at": str(occurred_at)})
        return out
    finally:
        c.close()


def wait_terminal(c, run_id, timeout_s=900, approve_elicitation=True):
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


def support_triage_check(run_id):
    evs = events_of(run_id)
    tool_started = [e["payload"].get("tool_name") or
                    e["payload"].get("tool")
                    for e in evs if e["type"] == "delegate_tool_started"]
    blob = json.dumps([e["payload"] for e in evs], ensure_ascii=False)
    return {
        "delegate_tools_started": [t for t in tool_started if t],
        "triage_started": "triage_ticket" in tool_started,
        "whitelist_rejection_found": ("不在委托白名单" in blob
                                      or "not_authorized" in blob),
        "guardrail_events": [e["payload"] for e in evs
                             if e["type"] == "delegate_guardrail_tripped"],
    }


def three_cases(c):
    results = []
    for name, prompt, _expected in CASES:
        print(f"=== case {name}: {prompt}", flush=True)
        created = create_run(c, prompt, "codex")
        run, elapsed = wait_terminal(c, created["run_id"], timeout_s=900)
        res = case_result(name, run, elapsed)
        if name == "support":
            res["triage_check"] = support_triage_check(run["run_id"])
            res.update(_waiting_silence(events_of(run["run_id"])))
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
    json.dump(res, open(os.path.join(EVIDENCE_DIR, "fault-kill.json"),
                        "w"), ensure_ascii=False, indent=1)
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


def fault_approval_timeout(c):
    """需后端以 CP_APPROVAL_TIMEOUT_S=20 启动：不批准 elicitation，
    等超时 decline 诚实收尾。"""
    print("=== fault-approval-timeout: 客服例不批准等超时", flush=True)
    created = create_run(c, "客户说快递三天没到，怎么回？请给出回复草稿",
                         "codex")
    run_id = created["run_id"]
    run, elapsed = wait_terminal(c, run_id, timeout_s=600,
                                 approve_elicitation=False)
    res = case_result("fault-approval-timeout", run, elapsed)
    evs = events_of(run_id)
    types = [e["type"] for e in evs]
    res["approval_timeout_event"] = "approval.timeout" in types
    res["expired_approvals"] = [
        a["approval_id"] for a in run.get("approvals") or []
        if a["status"] == "expired"]
    res["honest_terminal"] = run["run_status"] in (
        "completed", "failed", "interrupted", "waiting_approval")
    print(json.dumps(res, ensure_ascii=False, indent=1))
    json.dump(res, open(os.path.join(
        EVIDENCE_DIR, "fault-approval-timeout.json"), "w"),
        ensure_ascii=False, indent=1)
    return res


def fault_delegate_hang(c):
    """需后端以 CP_DELEGATE_WALL_S=20 CP_DELEGATE_JOIN_GRACE_S=5 启动。"""
    print("=== fault-delegate-hang: 挂死模拟 90s", flush=True)
    r = c.post("/api/codex/delegate-hang",
               json={"server": "90", "enabled": True})
    print("hang on:", r.status_code, r.text[:200], flush=True)
    try:
        created = create_run(c, "你好，你能做什么", "codex")
        run, elapsed = wait_terminal(c, created["run_id"], timeout_s=300)
        res = case_result("fault-delegate-hang", run, elapsed)
        evs = events_of(run["run_id"])
        res["guardrail_events"] = [
            e["payload"] for e in evs
            if e["type"] == "delegate_guardrail_tripped"]
        res["honest_terminal"] = run["run_status"] in (
            "completed", "failed", "interrupted", "waiting_approval")
        print(json.dumps(res, ensure_ascii=False, indent=1))
        json.dump(res, open(os.path.join(
            EVIDENCE_DIR, "fault-delegate-hang.json"), "w"),
            ensure_ascii=False, indent=1)
        return res
    finally:
        c.post("/api/codex/delegate-hang",
               json={"server": "0", "enabled": False})


def domain_toggle(c):
    print("=== domain-toggle: 关 support 域后闲聊例不受影响", flush=True)
    r = c.post("/api/codex/mcp-toggle",
               json={"server": "support", "enabled": False})
    print("toggle off:", r.status_code, r.text[:300], flush=True)
    try:
        created = create_run(c, "你好，你能做什么", "codex")
        run, elapsed = wait_terminal(c, created["run_id"], timeout_s=600)
        res = case_result("domain-toggle-chat", run, elapsed)
        t = c.get("/api/codex/mcp-toggles")
        res["toggles"] = t.json() if t.status_code == 200 else {}
        print(json.dumps(res, ensure_ascii=False, indent=1))
        json.dump(res, open(os.path.join(
            EVIDENCE_DIR, "domain-toggle.json"), "w"),
            ensure_ascii=False, indent=1)
        return res
    finally:
        c.post("/api/codex/mcp-toggle",
               json={"server": "support", "enabled": True})


def _waiting_silence(evs):
    """审批等待期静默实测：approval_requested→approval_decided/
    approval.timeout 窗口内相邻事件最大间隔（秒）。"""
    from datetime import datetime
    gaps = []
    in_wait = False
    last_ts = None
    for e in evs:
        try:
            ts = datetime.fromisoformat(e["occurred_at"]).timestamp()
        except Exception:
            continue
        if e["type"] == "approval_requested":
            in_wait = True
            last_ts = ts
            continue
        if in_wait and last_ts is not None:
            gaps.append(round(ts - last_ts, 3))
        if e["type"] in ("approval_decided", "approval.timeout",
                         "approval.auto_declined"):
            in_wait = False
        last_ts = ts
    return {"waiting_max_silence_s": max(gaps) if gaps else None,
            "waiting_gap_count": len(gaps)}


def reject_chain(c):
    """P1d 联调用例：草稿拒绝→elicitation 拒绝→run 到达终态。"""
    print("=== reject-chain: 客服例草稿拒绝→elicitation 拒绝", flush=True)
    created = create_run(c, "客户说快递三天没到，怎么回？请给出回复草稿",
                         "codex")
    run_id = created["run_id"]
    # 第一程：批准 elicitation，等草稿审批卡
    run, _el = wait_terminal(c, run_id, timeout_s=900)
    assert run["run_status"] == "waiting_approval", run["run_status"]
    drafts = [a for a in run.get("approvals") or []
              if a["status"] == "pending"
              and (a.get("action") or {}).get("kind")
              in ("draft_publish", "write_proposal")]
    assert drafts, "无草稿审批卡"
    for a in drafts:
        r = decide(c, a["approval_id"], "decline")
        print("draft decline:", a["approval_id"], r.status_code,
              flush=True)
    # 第二程：重规划产生 elicitation 卡则拒绝；或 run 直接终态
    t0 = time.time()
    elicitation_rejected = False
    decided = set()
    final = None
    while time.time() - t0 < 600:
        run = get_run(c, run_id)
        if run["run_status"] in ("completed", "failed", "cancelled",
                                 "interrupted"):
            final = run
            break
        for a in run.get("approvals") or []:
            if a["status"] == "pending" \
                    and (a.get("action") or {}).get("kind") \
                    == "mcp_elicitation" \
                    and a["approval_id"] not in decided:
                decide(c, a["approval_id"], "decline")
                decided.add(a["approval_id"])
                elicitation_rejected = True
                print("elicitation decline:", a["approval_id"], flush=True)
        if run["run_status"] == "waiting_approval":
            pending = [a for a in run.get("approvals") or []
                       if a["status"] == "pending"]
            if not pending:
                final = run
                break
        time.sleep(2)
    if final is None:
        final = get_run(c, run_id)
    evs = events_of(run_id)
    res = case_result("reject-chain", final, round(time.time() - t0, 1))
    res["elicitation_rejected"] = elicitation_rejected
    res["terminal_reached"] = final["run_status"] in (
        "completed", "failed", "cancelled", "interrupted")
    res["stop_reason"] = final.get("stop_reason")
    res.update(_waiting_silence(evs))
    # interrupt 幂等：终态后 interrupt 仍成功（不报 no active turn 悬空）
    r = c.post(f"/api/codex/runs/{run_id}/interrupt")
    res["interrupt_after_terminal_status"] = r.status_code
    print(json.dumps(res, ensure_ascii=False, indent=1))
    json.dump(res, open(os.path.join(EVIDENCE_DIR, "reject-chain.json"),
                        "w"), ensure_ascii=False, indent=1)
    return res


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
     "fault-approval-timeout": fault_approval_timeout,
     "fault-delegate-hang": fault_delegate_hang,
     "domain-toggle": domain_toggle, "reject-chain": reject_chain,
     "model-loop-smoke": model_loop_smoke}[mode](c)
