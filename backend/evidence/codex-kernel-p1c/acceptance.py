#!/usr/bin/env python3
"""P1c 验收脚本：经试用栈 API（127.0.0.1:8000）真跑验收门。

用法：acceptance.py audit24 [TASK_ID ...] | three-cases | budget-token |
budget-credits | critic-reject | fault-kill | fault-mcp |
fault-approval-timeout | fault-delegate-hang | reject-chain |
model-loop-smoke | toolset
凭据只从 trial.env 读入进程，不打印。httpx trust_env=False。
audit24 增量落 audit24-results.jsonl，可断点续跑（已跑任务跳过）。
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
TERMINAL = ("completed", "failed", "cancelled", "interrupted")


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
        if status in TERMINAL:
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
    cost = run.get("cost") or {}
    return {
        "case": name, "run_id": run["run_id"],
        "run_status": run["run_status"],
        "terminal_state": run.get("terminal_state"),
        "result_quality": run.get("result_quality"),
        "stop_reason": run.get("stop_reason"),
        "first_content_s": m.get("first_content_s"),
        "max_silence_s": m.get("max_silence_s"),
        "seq_monotonic": m.get("seq_monotonic"),
        "seq_contiguous": m.get("seq_contiguous"),
        "reasoning_delta_count": m.get("reasoning_delta_count"),
        "delegate_commentary_count": m.get("delegate_commentary_count"),
        "heartbeat_count": m.get("heartbeat_count"),
        "evidence_count": run.get("evidence_count"),
        "credits": run.get("credits"),
        "cost_ledger": cost,
        "elapsed_s": elapsed,
        "approvals": [{"id": a["approval_id"], "status": a["status"],
                       "kind": (a.get("action") or {}).get("kind")}
                      for a in run.get("approvals") or []],
    }


def save(name, data):
    json.dump(data, open(os.path.join(EVIDENCE_DIR, name), "w"),
              ensure_ascii=False, indent=1)
    print(json.dumps(data, ensure_ascii=False, indent=1), flush=True)


# ------------------------------------------------------------ 24 任务
TASKS = [
    ("S1", "选品决策", "帮我看看宠物喂食器值不值得做，给选品建议和利润测算，成本大概45元"),
    ("S2", "选品决策", "帮我分析冷门品类：宠物殡葬纪念品值不值得做"),
    ("S3", "选品决策", "对比一下宠物喂食器和宠物饮水机哪个更值得做，给结论"),
    ("S4", "选品决策", "帮我看看车载香薰值不值得做，我还没确定成本"),
    ("S5", "选品决策", "帮我分析数据稀疏的品类：左撇子专用鼠标垫的市场机会"),
    ("L1", "上架物料", "帮我给宠物喂食器写上架物料：标题、卖点、详情页文案草稿"),
    ("L2", "上架物料", "帮我给一款新的宠物饮水机写上架文案，我还没定价"),
    ("L3", "上架物料", "帮我优化车载香薰的商品标题和主图卖点文案"),
    ("L4", "上架物料", "帮我给冷门产品宠物殡葬骨灰盒写上架物料草稿"),
    ("L5", "上架物料", "帮我生成宠物喂食器的上架物料并给出定价建议，成本45元"),
    ("C1", "客服处理", "帮我生成客服回复草稿：顾客问宠物喂食器保修多久、能不能退换货"),
    ("C2", "客服处理", "顾客投诉宠物饮水机漏水要求退款，帮我拟客服处理话术和工单建议"),
    ("C3", "客服处理", "顾客问车载香薰味道太浓怎么办，帮我写客服回复"),
    ("C4", "客服处理", "帮我处理一条差评：顾客说宠物喂食器卡粮，写安抚回复草稿"),
    ("C5", "客服处理", "顾客咨询宠物殡葬服务流程和价格，帮我拟客服回复草稿"),
    ("H1", "热点日报", "帮我做今天的热点日报：宠物用品相关热点和选品机会"),
    ("H2", "热点日报", "帮我看看最近汽车用品有什么热点趋势"),
    ("H3", "热点日报", "帮我做热点日报并挑出值得跟进的品类机会"),
    ("H4", "热点日报", "帮我分析最近冷门品类左撇子用品有没有热点机会"),
    ("R1", "经营复盘", "帮我做经营复盘：看看最近订单、库存和退款情况，给改进建议"),
    ("R2", "经营复盘", "帮我复盘最近的退款和售后情况，找出主要问题"),
    ("R3", "经营复盘", "帮我看看库存情况，哪些 SKU 快缺货了，给补货建议"),
    ("R4", "经营复盘", "帮我做一次综合经营复盘：销售、库存、客服问题一起分析"),
    ("R5", "经营复盘", "帮我复盘宠物用品类目的经营情况并给下一步动作"),
]


def audit_one(c, tid, cat, instruction):
    created = create_run(c, instruction, "codex")
    run_id = created["run_id"]
    run, elapsed = wait_terminal(c, run_id, timeout_s=1200)
    evs = events_of(run_id)
    types = {}
    for e in evs:
        types[e["type"]] = types.get(e["type"], 0) + 1
    concl = [e for e in evs if e["type"] == "conclusion.emitted"]
    concl_p = (concl[-1]["payload"] or {}) if concl else {}
    quality = run.get("result_quality") or concl_p.get("quality") or ""
    stop_reason = run.get("stop_reason") or ""
    status = run["run_status"]
    if status == "failed":
        term = "错误"
    elif status not in TERMINAL and status != "waiting_approval":
        term = "卡死/未终态"
    elif quality == "insufficient_evidence" or stop_reason in (
            "insufficient_evidence", "blocked_by_critic") \
            or concl_p.get("status") == "blocked":
        term = "证据不足拒绝"
    elif quality == "verified":
        term = "完整结论"
    elif quality == "partial":
        term = "部分结论+行动卡" if concl_p.get("missing") else "降级结论"
    elif status == "waiting_approval":
        term = "部分结论+审批卡"
    else:
        term = "完整结论"
    claims = concl_p.get("claims") or []
    cited = set()
    for cl in claims:
        cited.update(cl.get("evidence_ids") or [])
    cost = run.get("cost") or {}
    rec = {
        "id": tid, "cat": cat, "instruction": instruction,
        "run_id": run_id, "status": status, "terminal": term,
        "quality": quality, "stop_reason": stop_reason,
        "duration_s": elapsed,
        "first_content_s": (run.get("metrics") or {}).get("first_content_s"),
        "max_silence_s": (run.get("metrics") or {}).get("max_silence_s"),
        "reached_terminal": status in TERMINAL
        or status == "waiting_approval",
        "evidence_count": run.get("evidence_count"),
        "cited_evidence_count": len(cited),
        "credits": cost.get("credits", run.get("credits")),
        "tokens_total": cost.get("tokens_total"),
        "budget_tripped": bool(cost.get("budget_tripped")),
        "critic_passed_events": types.get("critic.completed", 0),
        "critic_rejected_events": types.get("critic_rejected", 0),
        "route_switched": types.get("route.switched", 0),
        "route_attempted": types.get("route.attempted", 0),
        "event_types": types,
        "conclusion_status": concl_p.get("status"),
        "conclusion_verdict": str(concl_p.get("verdict") or "")[:300],
        "claims_count": len(claims),
        "missing": concl_p.get("missing") or [],
        "approvals": [{"id": a["approval_id"], "status": a["status"],
                       "kind": (a.get("action") or {}).get("kind")}
                      for a in run.get("approvals") or []],
    }
    with open(os.path.join(EVIDENCE_DIR, "audit24-results.jsonl"),
              "a") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    print(f"[{tid}] {term} q={quality} dur={elapsed:.0f}s "
          f"ev={rec['evidence_count']} cited={len(cited)} "
          f"credits={rec['credits']} status={status}", flush=True)
    return rec


def audit24(c, only=None):
    done = set()
    path = os.path.join(EVIDENCE_DIR, "audit24-results.jsonl")
    if os.path.exists(path):
        for line in open(path):
            try:
                done.add(json.loads(line)["id"])
            except Exception:
                pass
    tasks = [t for t in TASKS if not only or t[0] in only]
    for tid, cat, instruction in tasks:
        if tid in done and not only:
            print(f"[{tid}] skip (done)", flush=True)
            continue
        try:
            audit_one(c, tid, cat, instruction)
        except Exception as e:
            print(f"[{tid}] ERROR {e}", flush=True)
    print("DONE", len(tasks), flush=True)


# ------------------------------------------------------------ 三例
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
    save("three-cases.json", results)
    return results


# ------------------------------------------------------------ 预算/Critic
def _set_budget(c, credits=None, tokens=None):
    body = {}
    if credits is not None:
        body["credits"] = credits
    if tokens is not None:
        body["tokens"] = tokens
    r = c.post("/api/codex/budget-config", json=body)
    r.raise_for_status()
    return r.json()


def budget_token(c):
    print("=== budget-token: tokens 上限 100 注入", flush=True)
    orig = c.get("/api/codex/budget-config").json()["limits"]
    _set_budget(c, tokens=100)
    try:
        created = create_run(c, "猫砂现在值不值得做", "codex")
        run, elapsed = wait_terminal(c, created["run_id"], timeout_s=600)
        res = case_result("budget-token", run, elapsed)
        evs = events_of(run["run_id"])
        res["budget_tripped_events"] = [
            e["payload"] for e in evs if e["type"] == "budget_tripped"]
        res["honest_partial"] = (
            run["run_status"] in ("completed", "waiting_approval")
            and run.get("result_quality") == "partial"
            and run.get("stop_reason") == "budget_exceeded")
        save("budget-token.json", res)
        return res
    finally:
        _set_budget(c, tokens=orig["tokens"])


def budget_credits(c):
    print("=== budget-credits: credits 上限 0.5 注入", flush=True)
    orig = c.get("/api/codex/budget-config").json()["limits"]
    _set_budget(c, credits=0.5)
    try:
        created = create_run(c, "你好，你能做什么", "codex")
        run, elapsed = wait_terminal(c, created["run_id"], timeout_s=600)
        res = case_result("budget-credits", run, elapsed)
        evs = events_of(run["run_id"])
        res["budget_tripped_events"] = [
            e["payload"] for e in evs if e["type"] == "budget_tripped"]
        res["honest_partial"] = (
            run["run_status"] in ("completed", "waiting_approval")
            and run.get("result_quality") == "partial")
        save("budget-credits.json", res)
        return res
    finally:
        _set_budget(c, credits=orig["credits"])


def critic_reject(c):
    print("=== critic-reject: 注入不存在 evidence_ref", flush=True)
    r = c.post("/api/codex/fault-bad-evidence-ref",
               json={"server": "critic", "enabled": True})
    print("fault on:", r.status_code, r.text[:160], flush=True)
    try:
        created = create_run(c, "猫砂现在值不值得做", "codex")
        run, elapsed = wait_terminal(c, created["run_id"], timeout_s=1200)
        res = case_result("critic-reject", run, elapsed)
        evs = events_of(run["run_id"])
        res["critic_rejected_events"] = [
            e["payload"] for e in evs if e["type"] == "critic_rejected"]
        res["critic_redo_started"] = any(
            e["type"] == "critic_redo_started" for e in evs)
        res["critic_completed_events"] = [
            e["payload"] for e in evs if e["type"] == "critic.completed"]
        concl = [e for e in evs if e["type"] == "conclusion.emitted"]
        blob = json.dumps(concl[-1]["payload"], ensure_ascii=False) \
            if concl else ""
        res["fake_ref_in_final_conclusion"] = \
            "ev_fault0000000000" in blob
        save("critic-reject.json", res)
        return res
    finally:
        c.post("/api/codex/fault-bad-evidence-ref",
               json={"server": "critic", "enabled": False})


# ------------------------------------------------------------ 故障注入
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
    res["honest_terminal"] = run["run_status"] in (
        "completed", "failed", "interrupted", "waiting_approval")
    save("fault-kill.json", res)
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
        res["partial_degraded"] = (
            run["run_status"] == "completed"
            and run.get("result_quality") == "partial"
            and run.get("stop_reason") == "delegate_unavailable")
        save("fault-mcp.json", res)
        return res
    finally:
        c.post("/api/codex/mcp-toggle",
               json={"server": "delegate", "enabled": True})


def fault_approval_timeout(c):
    """需后端以 CP_APPROVAL_TIMEOUT_S=20 启动。"""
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
    res["honest_terminal"] = run["run_status"] in (
        "completed", "failed", "interrupted", "waiting_approval")
    save("fault-approval-timeout.json", res)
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
        save("fault-delegate-hang.json", res)
        return res
    finally:
        c.post("/api/codex/delegate-hang",
               json={"server": "0", "enabled": False})


def reject_chain(c):
    print("=== reject-chain: 客服例草稿拒绝→elicitation 拒绝", flush=True)
    created = create_run(c, "客户说快递三天没到，怎么回？请给出回复草稿",
                         "codex")
    run_id = created["run_id"]
    run, _el = wait_terminal(c, run_id, timeout_s=900)
    assert run["run_status"] == "waiting_approval", run["run_status"]
    drafts = [a for a in run.get("approvals") or []
              if a["status"] == "pending"
              and (a.get("action") or {}).get("kind")
              in ("draft_publish", "write_proposal")]
    assert drafts, "无草稿审批卡"
    for a in drafts:
        decide(c, a["approval_id"], "decline")
    t0 = time.time()
    elicitation_rejected = False
    decided = set()
    final = None
    while time.time() - t0 < 600:
        run = get_run(c, run_id)
        if run["run_status"] in TERMINAL:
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
        if run["run_status"] == "waiting_approval":
            pending = [a for a in run.get("approvals") or []
                       if a["status"] == "pending"]
            if not pending:
                final = run
                break
        time.sleep(2)
    if final is None:
        final = get_run(c, run_id)
    res = case_result("reject-chain", final, round(time.time() - t0, 1))
    res["elicitation_rejected"] = elicitation_rejected
    res["terminal_reached"] = final["run_status"] in TERMINAL
    save("reject-chain.json", res)
    return res


def model_loop_smoke(c):
    print("=== model-loop smoke: 默认引擎一例", flush=True)
    created = create_run(c, "你好，你能做什么", "model_loop")
    run, elapsed = wait_terminal(c, created["run_id"], timeout_s=600)
    res = case_result("model-loop-smoke", run, elapsed)
    save("model-loop-smoke.json", res)
    return res


def toolset(c):
    r = c.get("/api/codex/toolset")
    r.raise_for_status()
    data = r.json()
    print(json.dumps(data["assertion"], ensure_ascii=False, indent=1))
    save("toolset.json", data)
    return data


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "three-cases"
    c = client()
    print("login ok", flush=True)
    if mode == "audit24":
        audit24(c, sys.argv[2:] or None)
    else:
        {"three-cases": three_cases, "toolset": toolset,
         "budget-token": budget_token, "budget-credits": budget_credits,
         "critic-reject": critic_reject, "fault-kill": fault_kill,
         "fault-mcp": fault_mcp,
         "fault-approval-timeout": fault_approval_timeout,
         "fault-delegate-hang": fault_delegate_hang,
         "reject-chain": reject_chain,
         "model-loop-smoke": model_loop_smoke}[mode](c)
