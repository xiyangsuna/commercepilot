#!/usr/bin/env python3
"""证据不足清零轮审计 v2：顺序真跑，增量落 JSONL。

相对 v1 的改进：顺序执行（消除并发排队对丝滑度测量的污染）、审批触点
自动批准以走完终态（触点照计）、思考链细粒度采集（反思文本/路线原因/
跳过步骤/结论分节）、证据源构成、路线 outcome 分布。
用法：run_audit_v2.py [TASK_ID ...]（缺省跑全部未跑任务）
"""
import json, os, sys, time, urllib.request, urllib.error, http.cookiejar
from collections import Counter
from datetime import datetime

BASE = "http://127.0.0.1:8000"
HERE = os.path.dirname(os.path.abspath(__file__))
ENV = {}
for line in open(os.path.expanduser(
        "~/workspace/goals/commercepilot-agent/hidden_files/trial.env")):
    line = line.strip()
    if "=" in line and not line.startswith("#"):
        k, v = line.split("=", 1)
        ENV[k.strip()] = v.strip().strip('"').strip("'")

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

TERMINAL = {"completed", "failed", "cancelled", "interrupted"}
CONTENT_TYPES = {"plan.created", "plan.phase", "plan.preview", "tool.started",
    "tool.completed", "tool.failed", "reflection.round", "requery.started",
    "critic.completed", "conclusion.emitted", "conclusion.delta",
    "evidence.added", "evidence.gap_diagnosed", "route.planned",
    "route.switched", "input.required", "input.auto_filled",
    "approval.required", "artifact.created", "run.completed",
    "run.failed", "decider.decision", "message.delta", "message.status"}


def make_opener():
    cj = http.cookiejar.CookieJar()
    return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))


def call(op, method, path, body=None, timeout=30):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method,
        headers={"Content-Type": "application/json"})
    try:
        with op.open(req, timeout=timeout) as r:
            raw = r.read().decode()
            return r.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, {"raw": raw[:400]}
    except Exception as e:
        return 0, {"error": str(e)[:200]}


def fetch_events(op, run_id):
    req = urllib.request.Request(
        BASE + f"/api/agent/runs/{run_id}/events?after_seq=0&once=1")
    try:
        with op.open(req, timeout=30) as r:
            raw = r.read().decode()
    except Exception:
        return []
    out = []
    for line in raw.splitlines():
        if line.startswith("data:"):
            try:
                out.append(json.loads(line[5:].strip()))
            except Exception:
                pass
    return out


def run_one(tid, cat, instruction):
    op = make_opener()
    st, b = call(op, "POST", "/api/auth/login",
                 {"username": "sang", "password": ENV["OWNER_PASSWORD"]})
    if st != 200:
        return {"id": tid, "cat": cat, "error": f"login {st}"}
    t0 = time.monotonic()
    st, b = call(op, "POST", "/api/agent/tasks",
                 {"instruction": instruction, "goal": instruction})
    run_id = (b.get("run_id") or b.get("runId")
              or (b.get("run") or {}).get("id") or b.get("id"))
    if not run_id:
        return {"id": tid, "cat": cat, "error": f"create {st} {str(b)[:300]}"}
    status = ""
    approved = []
    wait_input_since = None
    deadline = t0 + 600
    while time.monotonic() < deadline:
        st, runb = call(op, "GET", f"/api/agent/runs/{run_id}")
        run = runb.get("run") or runb
        status = run.get("run_status") or run.get("status") or status
        if status in TERMINAL:
            break
        if status == "waiting_approval":
            for a in (runb.get("approvals") or []):
                aid = a.get("approval_id") or a.get("id")
                if a.get("status") == "pending" and aid and aid not in approved:
                    time.sleep(3)  # 模拟用户看到卡片后批准
                    call(op, "POST", f"/api/agent/approvals/{aid}/decision",
                         {"decision": "approve"})
                    approved.append(aid)
        if status == "waiting_input":
            if wait_input_since is None:
                wait_input_since = time.monotonic()
            elif time.monotonic() - wait_input_since > 90:
                break  # 真等待输入：记为触点终态
        else:
            wait_input_since = None
        time.sleep(3)
    dur = time.monotonic() - t0
    events_all = fetch_events(op, run_id)
    st, runb = call(op, "GET", f"/api/agent/runs/{run_id}")
    run = runb.get("run") or runb
    status = run.get("run_status") or run.get("status") or status
    st, evb = call(op, "GET", f"/api/agent/runs/{run_id}/evidence")
    ev_list = (evb.get("evidence") or evb.get("items")
               or (evb if isinstance(evb, list) else []))
    st, arb = call(op, "GET", f"/api/agent/runs/{run_id}/artifacts")
    artifacts = (arb.get("artifacts") or arb.get("items")
                 or (arb if isinstance(arb, list) else []))

    # 丝滑度（事件时间口径）
    times = []
    for e in events_all:
        ts = e.get("occurred_at") or ""
        try:
            dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
            times.append((dt.timestamp(), e.get("type")))
        except Exception:
            pass
    first_content = max_silence = None
    silence_over_10 = 0
    if times:
        tstart = min(t for t, _ in times)
        fc = [t - tstart for t, ty in times if ty in CONTENT_TYPES]
        if fc:
            first_content = round(min(fc), 2)
        gaps = [times[i + 1][0] - times[i][0] for i in range(len(times) - 1)]
        if gaps:
            max_silence = round(max(gaps), 1)
            silence_over_10 = sum(1 for g in gaps if g > 10)

    types = Counter(e.get("type") for e in events_all)
    concl = [e for e in events_all if e.get("type") == "conclusion.emitted"]
    concl_p = (concl[-1].get("payload") or {}) if concl else {}
    quality = (run.get("result_quality") or concl_p.get("result_quality")
               or concl_p.get("verdict") or "")
    stop_reason = run.get("stop_reason") or concl_p.get("stop_reason") or ""
    missing = concl_p.get("missing") or run.get("missing_items") or []
    routes = [e for e in events_all if e.get("type") in
              ("route.planned", "route.switched", "route.attempted",
               "route.exhausted")]
    route_outcomes = Counter((e.get("payload") or {}).get("outcome")
        for e in events_all if e.get("type") == "route.attempted")
    touch_input = types.get("input.required", 0)
    touch_approval = types.get("approval.required", 0) + len(approved)
    auto_filled = types.get("input.auto_filled", 0)
    reflections = [e for e in events_all
                   if e.get("type") in ("reflection.round", "requery.started")]
    tools = [e for e in events_all if e.get("type") in
             ("tool.started", "tool.completed", "tool.failed")]
    critic = [e for e in events_all if e.get("type") == "critic.completed"]
    critic_p = (critic[-1].get("payload") or {}) if critic else {}
    skipped = [{"step": (e.get("payload") or {}).get("step_id"),
                "reason": (e.get("payload") or {}).get("reason")}
               for e in events_all if e.get("type") == "step.skipped"]
    gap = [e for e in events_all if e.get("type") == "evidence.gap_diagnosed"]
    ev_sources = Counter()
    for e in events_all:
        if e.get("type") == "evidence.added":
            ev_sources[(e.get("payload") or {}).get("source") or "?"] += 1

    # 终态分类
    if status == "failed":
        term = "错误"
    elif status == "waiting_input":
        term = "等待输入（触点终态）"
    elif status not in TERMINAL and status != "waiting_approval":
        term = "卡死/未终态"
    elif (quality == "insufficient_evidence"
          or stop_reason in ("insufficient_evidence", "blocked_by_critic")
          or concl_p.get("status") == "blocked"):
        term = "证据不足拒绝"
    elif quality == "verified":
        term = "完整结论"
    elif quality == "partial":
        term = "部分结论+行动卡" if missing else "降级结论"
    elif concl_p.get("status") == "concluded":
        term = "完整结论"
    elif status == "waiting_approval":
        term = "部分结论+审批卡"
    else:
        term = "完整结论"

    # 思考链断裂点
    breaks = []
    plan = [e for e in events_all if e.get("type") == "plan.created"]
    if not plan:
        breaks.append("无正式计划可见")
    else:
        pp = plan[-1].get("payload") or {}
        if not (pp.get("rationale") or pp.get("thinking")):
            breaks.append("计划无理由/思考文本")
    if tools and not reflections:
        breaks.append("工具取证后无反思事件")
    refl_texts = []
    for r in reflections:
        p = r.get("payload") or {}
        txt = str(p.get("note") or p.get("human_summary")
                  or p.get("reason")
                  or (p.get("origin") or {}).get("note")
                  or p.get("thinking_decision") or p.get("decision") or "")
        refl_texts.append(txt[:200])
        if len(txt) < 8:
            breaks.append("反思/补查未说清为什么")
        if p.get("sufficient") is False and not (
                p.get("missing_detail") or p.get("missing_kinds")
                or "缺" in txt):
            breaks.append("反思判定证据不足但未指明缺什么")
    route_reasons = [str((e.get("payload") or {}).get("human_summary") or "")[:160]
                     for e in events_all if e.get("type") == "route.switched"]
    if routes and not route_reasons and types.get("route.planned"):
        breaks.append("规划了替代路线但无切换原因")
    if term == "证据不足拒绝" and not routes:
        breaks.append("证据不足但无路线尝试记录")
    if skipped:
        breaks.append(f"计划步骤被跳过×{len(skipped)}（{skipped[0]['reason']}）")
    deltas = [e for e in events_all if e.get("type") == "conclusion.delta"]
    if concl and not deltas:
        breaks.append("结论无分节流式呈现")
    if concl and all((e.get("payload") or {}).get("section_kind") == "missing"
                     for e in deltas) and deltas:
        breaks.append("结论分节只有缺口节、无结论节")
    claims = concl_p.get("claims") or []
    if term == "证据不足拒绝" and claims:
        breaks.append("已有结论主张/产物却以拒绝呈现")
    if max_silence and max_silence > 10:
        breaks.append(f"最大静默{max_silence}s>10s")
    breaks = list(dict.fromkeys(breaks))

    # post-fix 增补口径：回执四段齐备 + 降级步 + skipped 约束判定
    receipt = concl_p.get("receipt") or {}
    if not receipt:
        for e in reversed(events_all):
            if e.get("type") == "run.completed":
                receipt = (e.get("payload") or {}).get("receipt") or {}
                if receipt:
                    break
    receipt_ok = bool(receipt) and all(
        k in receipt for k in ("conclusion", "confidence", "gaps",
                               "touchpoints"))
    degraded_steps = [{"step": (e.get("payload") or {}).get("step_id"),
                       "reason": (e.get("payload") or {}).get("reason")}
                      for e in events_all if e.get("type") == "step.degraded"]
    _CONSTRAINT_HINTS = ("约束", "禁止", "决策", "前序结论", "预算",
                         "审批", "安全", "拦截", "决定跳过", "不执行",
                         "no-go", "结论为")
    skipped_constraint = [s for s in skipped if any(
        h in str(s.get("reason") or "") for h in _CONSTRAINT_HINTS)]
    skipped_other = [s for s in skipped if s not in skipped_constraint]
    # post-fix 断裂口径：约束步 skipped 不算思考链断裂（降级步亦然）
    breaks_postfix = [b for b in breaks
                      if not (b.startswith("计划步骤被跳过")
                              and not skipped_other)]

    rec = {
        "id": tid, "cat": cat, "instruction": instruction, "run_id": run_id,
        "status": status, "terminal": term, "quality": quality,
        "stop_reason": stop_reason, "duration_s": round(dur, 1),
        "first_content_s": first_content, "max_silence_s": max_silence,
        "silence_over_10s": silence_over_10,
        "reached_terminal": status in TERMINAL,
        "evidence_count": len(ev_list), "evidence_sources": dict(ev_sources),
        "event_count": len(events_all), "tool_events": len(tools),
        "route_events": len(routes),
        "route_outcomes": {k: v for k, v in route_outcomes.items() if k},
        "route_kinds": sorted({(e.get("payload") or {}).get("route_kind") or ""
                               for e in routes} - {""}),
        "touchpoints_input": touch_input,
        "touchpoints_approval": touch_approval,
        "approved_by_audit": approved, "auto_filled": auto_filled,
        "missing": missing[:6] if isinstance(missing, list)
                   else str(missing)[:300],
        "critic_passed": critic_p.get("passed"),
        "independent_sources": critic_p.get("independent_source_count"),
        "gap_kinds": [g.get("kind") for e in gap
                      for g in ((e.get("payload") or {}).get("gaps") or [])],
        "thinking_breaks": breaks,
        "reflection_texts": refl_texts[:3],
        "route_reasons": route_reasons[:4],
        "skipped_steps": skipped[:6],
        "conclusion_status": concl_p.get("status"),
        "claims_count": len(claims) if isinstance(claims, list) else None,
        "citation_coverage": concl_p.get("citation_coverage_assertive"),
        "next_actions": concl_p.get("next_actions"),
        "artifacts": [{"kind": a.get("kind"), "title": a.get("title")}
                      for a in artifacts][:6] if isinstance(artifacts, list) else [],
        "watchdog_events": types.get("watchdog.triggered", 0),
        "receipt_ok": receipt_ok,
        "receipt_sections": sorted(receipt.keys()) if receipt else [],
        "degraded_steps": degraded_steps[:8],
        "skipped_constraint": skipped_constraint[:6],
        "skipped_other": skipped_other[:6],
        "thinking_breaks_postfix": breaks_postfix,
        "snapshot_receipt_ok": bool((run.get("receipt") or {})),
        "snapshot_conclusion": bool(run.get("conclusion")),
    }
    with open(os.path.join(HERE, f"{tid}-events.json"), "w") as f:
        json.dump({"rec": rec, "events": events_all}, f,
                  ensure_ascii=False, indent=1, default=str)
    with open(os.path.join(HERE, "audit-results-v2.jsonl"), "a") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    print(f"[{tid}] {term} q={quality} dur={dur:.0f}s ev={len(ev_list)} "
          f"routes={len(routes)} first={first_content} sil={max_silence} "
          f"touch_in={touch_input} touch_ap={touch_approval} "
          f"breaks={len(breaks)}", flush=True)
    return rec


def main():
    only = sys.argv[1:] or None
    tasks = [t for t in TASKS if not only or t[0] in only]
    for t in tasks:
        try:
            run_one(*t)
        except Exception as e:
            print(f"[{t[0]}] ERROR {e}", flush=True)
    print("DONE", len(tasks))


if __name__ == "__main__":
    main()
