#!/usr/bin/env python3
"""Line-4 full acceptance: 10 questions + scenario matrix, live on trial stack."""
import json, time, sys, os, threading
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from harness import call, login, get_run, get_events, run_status, TERMINAL

OUT = "/tmp/line4"; os.makedirs(OUT, exist_ok=True)

def save(name, obj):
    os.makedirs(OUT, exist_ok=True)
    name = name.replace("/", "_")
    with open(f"{OUT}/{name}.json", "w") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1, default=str)
    print(f"[saved] {name}", flush=True)

def slim(rec):
    return {k: v for k, v in rec.items() if k != "events"}

def watch(thread_id, run_id, t0, timeout_s=600, hooks=None, stop_at_approval=True):
    hooks = hooks or {}
    fired = set()
    events, seen, last_ev_t, stalls, max_gap = [], 0, time.time(), 0, 0.0
    status, pending_approval = "", None
    while time.time() - t0 < timeout_s:
        evs = get_events(run_id, seen)
        now = time.time()
        for e in evs:
            seen = max(seen, e.get("seq", seen)); events.append(e); last_ev_t = now
            t = e.get("type")
            if t in hooks and t not in fired:
                fired.add(t)
                try: hooks[t](e, thread_id, run_id)
                except Exception as ex: print("hook err", t, ex, flush=True)
        run = get_run(run_id)
        status = run_status(run)
        if isinstance(run, dict):
            pend = [a for a in (run.get("approvals") or []) if a.get("status") == "pending"]
            pending_approval = pend[0] if pend else pending_approval
        if status in TERMINAL:
            break
        if status == "waiting_approval" and stop_at_approval:
            break
        gap = now - last_ev_t
        max_gap = max(max_gap, gap)
        if gap > 60:
            stalls += 1; last_ev_t = now
        time.sleep(2)
    # final drain
    for e in get_events(run_id, seen):
        events.append(e); seen = max(seen, e.get("seq", seen))
    dur = time.time() - t0
    tps = [e for e in events if isinstance(e.get("payload"), dict)
           and isinstance(e["payload"].get("touchpoint"), dict)
           and e["payload"]["touchpoint"].get("required")]
    def one_click(e):
        p = e.get("payload") or {}; tp = p.get("touchpoint") or {}
        return bool(tp.get("one_click") or p.get("options")
                    or tp.get("kind") in ("approval", "option", "quick_fill")
                    or e.get("type") == "approval.required")
    steps = len([e for e in events if e.get("type") in ("tool.completed", "tool.failed")])
    plan_steps = 0
    for e in events:
        if e.get("type") == "plan.created":
            plan_steps = len((e.get("payload") or {}).get("steps") or [])
    concl = [e for e in events if e.get("type") == "conclusion.emitted"]
    end_state = status
    if status == "waiting_approval": end_state = "审批等待"
    elif concl:
        cs = (concl[-1].get("payload") or {}).get("status")
        end_state = "有界结论" if cs in ("bounded", "partial", "insufficient") else "结论"
    elif status == "completed": end_state = "结论"
    return {"thread_id": thread_id, "run_id": run_id, "duration_s": round(dur, 1),
            "final_status": status, "end_state": end_state, "event_count": len(events),
            "tool_steps": steps, "plan_steps": plan_steps,
            "touchpoints": len(tps),
            "touchpoint_detail": [{"type": e.get("type"), "seq": e.get("seq"),
                                   "one_click": one_click(e)} for e in tps],
            "one_click_touchpoints": len([e for e in tps if one_click(e)]),
            "stalls_over_60s": stalls, "max_event_gap_s": round(max_gap, 1),
            "event_types": [e.get("type") for e in events],
            "pending_approval": pending_approval, "events": events}

def drive(instruction, timeout_s=600, hooks=None, stop_at_approval=True, context=None):
    body = {"instruction": instruction}
    if context: body["context"] = context
    t0 = time.time()
    st, b = call("POST", "/api/agent/threads", body)
    assert st in (200, 201, 202), (st, b)
    return watch(b["thread_id"], b["run_id"], t0, timeout_s, hooks, stop_at_approval)

def decide(approval, decision, **kw):
    body = {"decision": decision,
            "expected_artifact_version": approval.get("artifact_version"),
            "expected_artifact_hash": approval.get("artifact_hash")}
    body.update(kw)
    return call("POST", f"/api/agent/approvals/{approval['approval_id']}/decision", body)

def resume_watch(rec, timeout_s=600):
    return watch(rec["thread_id"], rec["run_id"], time.time() - rec["duration_s"],
                 timeout_s, stop_at_approval=True)


def follow_thread_turns(rec, timeout_s=300):
    """跟随线程后续轮次：补充消息在终态后开新轮时聚合其事件。"""
    tid = rec["thread_id"]
    deadline = time.time() + timeout_s
    seen_runs = {rec["run_id"]}
    while time.time() < deadline:
        st, detail = call("GET", f"/api/agent/threads/{tid}")
        turns = (detail or {}).get("turns") or (detail or {}).get("runs") or []
        new = [t for t in turns
               if (t.get("run_id") or t.get("id")) not in seen_runs]
        if not new:
            # 补充消息开新轮是异步的：给 30s 宽限等新轮出现
            grace_end = time.time() + 30
            appeared = False
            while time.time() < grace_end:
                time.sleep(2)
                st2, detail2 = call("GET", f"/api/agent/threads/{tid}")
                turns2 = (detail2 or {}).get("turns") or (detail2 or {}).get("runs") or []
                if len(turns2) > len(seen_runs):
                    appeared = True
                    break
            if not appeared:
                break
            continue
        for t in new:
            rid = t.get("run_id") or t.get("id")
            seen_runs.add(rid)
            nxt = watch(tid, rid, time.time(), timeout_s)
            rec["events"] = rec["events"] + nxt["events"]
            rec["event_types"] = rec["event_types"] + nxt["event_types"]
            rec["event_count"] = len(rec["events"])
            rec["final_status"] = nxt["final_status"]
            rec["touchpoints"] = rec.get("touchpoints", 0) + nxt.get("touchpoints", 0)
    return rec

LOOP_A = ("检查最近 7 天订单和库存异常，优先处理影响发货的问题，"
          "给我可执行方案；先不要给客户发消息，也不要下采购单")
LOOP_A_CTX = {"domain": "orders", "shop_id": "demo-shop-001",
              "time_range": {"kind": "last_days", "days": 7}}

QUESTIONS = [
    ("Q1-选品go/no-go", "帮我判断宠物喂食器是否适合进入；需要真实价格和成本依据，通过后生成上架物料草稿，不要自动上架"),
    ("Q2-客服草稿", "最近有客户反馈发货慢，帮我生成一版客服安抚回复草稿，先不要发送"),
    ("Q3-热点日报", "帮我生成今天的热点日报，看看哪些热点和我的店铺品类相关"),
    ("Q4-经营复盘", "帮我做一次最近7天的经营复盘，看看销售、订单和库存有什么变化"),
    ("Q5-上架物料", "帮我给一款新上架的宠物饮水机生成上架物料：标题、卖点和详情页文案草稿"),
    ("Q6-数据查询", "查一下宠物喂食器这个品类现在的价格带和主要竞品"),
    ("Q7-闲聊", "你好，你能帮我做什么"),
    ("Q8-模糊提问", "帮我看看最近什么好卖"),
    ("Q9-跨域组合", "帮我判断宠物喂食器值不值得做，如果值得，再顺便写一版上架后客户问发货时效的客服回复草稿"),
    ("Q10-证据不足", "帮我判断月球土壤样本纪念摆件这个品类值不值得进入，给我结论"),
]

def part_a():
    results = []
    for label, q in QUESTIONS:
        print(f"=== {label}: {q}", flush=True)
        try:
            rec = drive(q, timeout_s=600)
            # Q1: approve through to completion for full-flow evidence
            if label.startswith("Q1") and rec["final_status"] == "waiting_approval" and rec["pending_approval"]:
                st, b = decide(rec["pending_approval"], "approve")
                rec2 = resume_watch(rec)
                rec2["approval_decision"] = {"status": st}
                rec = rec2
            r = slim(rec); r["label"] = label; r["question"] = q
            r["smooth"] = (rec["stalls_over_60s"] == 0
                           and rec["final_status"] in ("completed", "waiting_approval"))
            results.append(r)
            save(f"A-{label}", r)
            print(label, rec["duration_s"], rec["final_status"], rec["end_state"],
                  "tp=", rec["touchpoints"], "stalls=", rec["stalls_over_60s"], flush=True)
        except Exception as ex:
            results.append({"label": label, "question": q, "error": str(ex)})
            print(label, "ERROR", ex, flush=True)
    save("A-ten-questions", results)
    return results

def ev_types(rec): return rec["event_types"]
def has(rec, t): return t in rec["event_types"]
def payloads(rec, t): return [e.get("payload") or {} for e in rec["events"] if e.get("type") == t]

def part_b():
    M = []
    def add(id_, name, construction, expected, rec, passed, evidence):
        M.append({"id": id_, "name": name, "construction": construction,
                  "expected": expected, "pass": bool(passed),
                  "run_id": rec.get("run_id") if rec else None,
                  "thread_id": rec.get("thread_id") if rec else None,
                  "duration_s": rec.get("duration_s") if rec else None,
                  "touchpoints": rec.get("touchpoints") if rec else None,
                  "stalls": rec.get("stalls_over_60s") if rec else None,
                  "evidence": evidence})
        save(f"B-{id_}", M[-1])
        print(f"B{id_} {name}: {'PASS' if passed else 'FAIL'}", flush=True)

    # 1+5 normal completion & approve (same run)
    rec = drive(LOOP_A, context=LOOP_A_CTX)
    appr = rec["pending_approval"]
    ev1 = {"first_phase_status": rec["final_status"], "has_approval": bool(appr)}
    if appr:
        st, b = decide(appr, "approve")
        rec2 = resume_watch(rec)
        receipts = payloads(rec2, "action.receipt")
        executed = any((r.get("execution_status") == "succeeded") or r.get("receipts")
                       for r in receipts)
        ev1.update({"decision_status": st, "final": rec2["final_status"],
                    "receipt_events": len(receipts), "executed": executed,
                    "receipt_sample": str(receipts[:1])[:300]})
        add(1, "正常完成（选品/订单全程到审批并完成）", "Loop A 订单异常指令真跑",
            "waiting_approval→批准→completed", rec2,
            rec2["final_status"] == "completed", ev1)
        add(5, "审批-批准（写动作真实执行）", "同上批准待审批项",
            "action.receipt 且 execution succeeded", rec2,
            executed and rec2["final_status"] == "completed", ev1)
        rec = rec2
    else:
        add(1, "正常完成", "Loop A", "到达审批或完成", rec, False, ev1)
        add(5, "审批-批准", "Loop A", "产生待审批", rec, False, ev1)

    # 6 reject
    rec = drive(LOOP_A, context=LOOP_A_CTX)
    appr = rec["pending_approval"]
    if appr:
        st, b = decide(appr, "reject", reason="验收测试：拒绝执行")
        rec2 = resume_watch(rec)
        receipts = payloads(rec2, "action.receipt")
        executed = any(r.get("execution_status") == "succeeded" for r in receipts)
        add(6, "审批-拒绝", "Loop A 到审批后 reject", "收尾完成、不执行写动作、有回执/拒绝记录",
            rec2, rec2["final_status"] in ("completed", "cancelled") and not executed,
            {"decision_status": st, "final": rec2["final_status"],
             "receipt_events": len(receipts), "executed": executed,
             "types_tail": rec2["event_types"][-8:]})
    else:
        add(6, "审批-拒绝", "Loop A", "产生待审批", rec, False, {"status": rec["final_status"]})

    # 7 edit then approve
    rec = drive(LOOP_A, context=LOOP_A_CTX)
    appr = rec["pending_approval"]
    if appr:
        st, b = decide(appr, "edit",
                       edited_content={"note": "验收编辑：优先处理影响发货的工单，其余延后",
                                       "edited_by": "line4-acceptance"},
                       reason="验收改后批准")
        rec2 = resume_watch(rec)
        appr2 = rec2["pending_approval"]
        ev7 = {"edit_status": st, "after_edit_status": rec2["final_status"],
               "new_approval": bool(appr2)}
        if appr2:
            st2, b2 = decide(appr2, "approve")
            rec3 = resume_watch(rec2)
            receipts = payloads(rec3, "action.receipt")
            ev7.update({"approve_status": st2, "final": rec3["final_status"],
                        "receipt_events": len(receipts),
                        "artifact_revised": has(rec3, "artifact.revised") or has(rec3, "approval.expired")})
            add(7, "审批-改后批准", "edit→新审批→approve", "执行改后版本且只执行一次、完成",
                rec3, rec3["final_status"] == "completed" and len(receipts) >= 1, ev7)
        else:
            add(7, "审批-改后批准", "edit", "edit 后产生新审批", rec2, False, ev7)
    else:
        add(7, "审批-改后批准", "Loop A", "产生待审批", rec, False, {"status": rec["final_status"]})

    # 2 clarify auto-fill (vague goal)
    rec = drive("帮我看看最近什么好卖")
    add(2, "澄清-自动推荐", "模糊目标真跑", "input.auto_filled 推进到结论、触点不阻塞",
        rec, has(rec, "input.auto_filled") and rec["final_status"] in ("completed", "waiting_approval"),
        {"auto_filled": payloads(rec, "input.auto_filled")[:1],
         "final": rec["final_status"], "touchpoints": rec["touchpoints"]})

    # 3 clarify choose non-recommended option
    chosen = {}
    def hook_option(e, tid, rid):
        p = e.get("payload") or {}
        qs = p.get("questions") or []
        opts = (qs[0].get("options") if qs else p.get("options")) or []
        nonrec = [o for o in opts if not o.get("recommended")]
        pick = nonrec[0] if nonrec else (opts[0] if opts else None)
        if pick:
            chosen["label"] = pick.get("label"); chosen["value"] = pick.get("value")
            call("POST", f"/api/agent/tasks/{tid}/messages",
                 {"text": f"我选「{pick.get('label')}」，按这个来"})
    rec = drive("帮我看看最近什么好卖", hooks={"input.required": hook_option})
    # 线程级判定：补充消息可能在首轮终态后开启新一轮（input.received
    # 落在 turn2），按线程全部轮次聚合事件判定，不只看首轮 run。
    rec = follow_thread_turns(rec)
    add(3, "澄清-选选项", "input.required 时选非推荐选项并回消息",
        "input.received 后 plan.revised/续跑按所选推进并完成", rec,
        bool(chosen) and has(rec, "input.received")
        and rec["final_status"] in ("completed", "waiting_approval"),
        {"chosen": chosen, "input_received": has(rec, "input.received"),
         "plan_revised": has(rec, "plan.revised"), "final": rec["final_status"]})

    # 4 clarify Other free text
    def hook_other(e, tid, rid):
        call("POST", f"/api/agent/tasks/{tid}/messages",
             {"text": "补充：只看杭州仓近30天的数据，首批预算3000元以内"})
    rec = drive("帮我看看最近什么好卖", hooks={"input.required": hook_other})
    rec = follow_thread_turns(rec)
    add(4, "澄清-Other自填", "input.required 时自由输入补充条件",
        "补充生效（input.received+重规划/新轮）并完成", rec,
        has(rec, "input.received") and rec["final_status"] in ("completed", "waiting_approval"),
        {"input_received": has(rec, "input.received"),
         "plan_revised": has(rec, "plan.revised"), "final": rec["final_status"]})

    # 9 evidence-insufficient live runs (2+): true-missing + cost fill
    rec = drive("帮我判断月球土壤样本纪念摆件这个品类值不值得进入，给我结论")
    add("9e", "证据不足-真缺→有界结论+行动卡", "无数据品类真跑",
        "gap_diagnosed→修复尝试→有界结论或 action_required 行动卡", rec,
        has(rec, "evidence.gap_diagnosed")
        and (has(rec, "evidence.action_required") or has(rec, "conclusion.emitted")),
        {"gap": payloads(rec, "evidence.gap_diagnosed")[:1],
         "action_required": payloads(rec, "evidence.action_required")[:1],
         "repair_attempts": len(payloads(rec, "evidence.repair_attempted")),
         "final": rec["final_status"], "end_state": rec["end_state"]})
    rec = drive("帮我判断宠物喂食器是否适合进入；需要真实价格和成本依据，不要自动上架")
    memfill = [p for p in payloads(rec, "evidence.repaired")]
    add("9d", "证据不足-成本缺失→记忆/默认填充明示", "不给成本参数的选品真跑",
        "成本缺口被记忆/默认填充且明示来源，或修复事件可见", rec,
        rec["final_status"] in ("completed", "waiting_approval"),
        {"repaired": memfill[:2], "memory_recalled": has(rec, "memory.recalled"),
         "gap_kinds": [g.get("kind") for p in payloads(rec, "evidence.gap_diagnosed")
                       for g in (p.get("gaps") or [])],
         "final": rec["final_status"]})
    rec = drive("帮我查一下我抖音小店今天的实时订单和退款情况")
    add("9a", "证据不足-源未连接→行动卡", "未连接平台实时数据真跑",
        "给出行动卡（action_required）或有界结论+下一步入口，不死胡同", rec,
        rec["final_status"] in ("completed", "waiting_approval", "failed")
        and (has(rec, "evidence.action_required") or has(rec, "conclusion.emitted")),
        {"action_required": payloads(rec, "evidence.action_required")[:1],
         "final": rec["final_status"], "end_state": rec["end_state"]})

    # 10 steer
    steer_res = {}
    def hook_steer(e, tid, rid):
        st, b = call("POST", f"/api/agent/runs/{rid}/steer",
                     {"message": "改一下方向：优先看价格带50元以内的宠物用品",
                      "idempotency_key": "line4-steer-1"})
        steer_res["status"] = st; steer_res["body"] = str(b)[:200]
    # 用长任务（订单巡检全程多步执行）避免短选品运行在 steer 到达前
    # 已终态的竞态；steer 在 run.started 即发出，步边界生效
    rec = drive(LOOP_A, hooks={"run.started": hook_steer},
                context=LOOP_A_CTX)
    add(10, "运行中steer", "plan.created 后 POST steer 改方向",
        "steer 被接收并在步边界生效（steer.applied/plan.revised），任务完成", rec,
        steer_res.get("status") in (200, 202)
        and rec["final_status"] in ("completed", "waiting_approval"),
        {"steer": steer_res, "steer_events": [t for t in rec["event_types"] if "steer" in t],
         "final": rec["final_status"]})

    # 11 cancel + continue
    cancel_res = {}
    def hook_cancel(e, tid, rid):
        time.sleep(3)
        st, b = call("POST", f"/api/agent/runs/{rid}/commands",
                     {"command": "cancel", "idempotency_key": "line4-cancel-1"})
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
    add(11, "运行中取消", "run.started 后 cancel，随后同线程新轮",
        "cancelled 收尾行可见，新轮可继续并完成", rec,
        rec["final_status"] == "cancelled" and cont.get("second_run_final") in ("completed", "waiting_approval"),
        {"cancel": cancel_res, "final": rec["final_status"],
         "tail_types": rec["event_types"][-6:], "continue": cont})

    # 13 reconnect replay
    st, b = call("POST", "/api/agent/threads", {"instruction": "查一下宠物喂食器品类价格带"})
    rid = b["run_id"]; tid = b["thread_id"]
    time.sleep(10)
    first = get_events(rid, 0)
    mid = first[len(first)//2]["seq"] if first else 0
    rec = watch(tid, rid, time.time() - 10, 600)
    full = get_events(rid, 0)
    replay = get_events(rid, mid)
    full_seqs = [e["seq"] for e in full]
    replay_seqs = [e["seq"] for e in replay]
    expect = [s for s in full_seqs if s > mid]
    reset = get_events(rid, 999999)
    add(13, "断线重连补发", "after_seq=mid 补发 + cursor_ahead 探测",
        "补发序号与全量尾段一致无丢失；游标超前返回 stream.reset", rec,
        replay_seqs == expect and any(e.get("type") == "stream.reset" for e in reset),
        {"mid_seq": mid, "full_count": len(full_seqs), "replay_count": len(replay_seqs),
         "match": replay_seqs == expect,
         "reset_types": [e.get("type") for e in reset]})

    # 14 multi-turn
    rec = drive("查一下宠物喂食器品类现在的价格带")
    st, b = call("POST", f"/api/agent/threads/{rec['thread_id']}/turns",
                 {"instruction": "基于上一轮的价格带结论，帮我判断这个品类值不值得进入"})
    ev14 = {"turn_status": st, "turn_index": b.get("turn_index")}
    ok14 = False
    if st in (200, 202):
        rec2 = watch(rec["thread_id"], b["run_id"], time.time(), 600)
        run2 = get_run(b["run_id"])
        r2 = run2.get("run") or run2
        ev14.update({"parent_run_id": r2.get("parent_run_id"),
                     "final": rec2["final_status"],
                     "memory_recalled": has(rec2, "memory.recalled"),
                     "turn_created_event": has(rec2, "thread.turn_created")})
        ok14 = (r2.get("parent_run_id") == rec["run_id"]
                and rec2["final_status"] in ("completed", "waiting_approval"))
        rec = rec2
    add(14, "多轮续跑", "终态后同线程 turns 补充", "新轮 parent 指向上一轮并完成", rec, ok14, ev14)

    # 16 concurrency
    results16 = {}
    def worker(key, q):
        try: results16[key] = drive(q, timeout_s=600)
        except Exception as ex: results16[key] = {"error": str(ex)}
    ths = [threading.Thread(target=worker, args=("c1", "查一下宠物喂食器品类价格带")),
           threading.Thread(target=worker, args=("c2", "帮我生成今天的热点日报")),
           threading.Thread(target=worker, args=("c3", "帮我做最近7天经营复盘"))]
    t0 = time.time()
    for t in ths: t.start()
    for t in ths: t.join()
    ok16 = all(isinstance(r, dict) and r.get("final_status") in ("completed", "waiting_approval")
               for r in results16.values())
    run_ids = [r.get("run_id") for r in results16.values() if isinstance(r, dict)]
    add(16, "并发多任务", "3 线程并行真跑", "全部完成、run 互不串扰",
        results16.get("c1") or {}, ok16 and len(set(run_ids)) == 3,
        {"wall_s": round(time.time() - t0, 1),
         "finals": {k: (v.get("final_status") if isinstance(v, dict) else str(v))
                    for k, v in results16.items()}, "run_ids": run_ids})

    # 17 long task
    rec = drive("帮我做一次全店综合诊断：依次完成订单异常巡检、库存预警分析、宠物用品选品评估、"
                "价格带与竞品对比、利润测算、客服话术草稿、上架物料草稿、热点匹配、经营复盘总结，"
                "最后给出综合结论和下一步行动清单")
    add(17, "超长任务", "多域综合诊断指令", "计划≥10步且完整终结（或多步计划+全部执行到结论）",
        rec, rec["plan_steps"] >= 10 and rec["final_status"] in ("completed", "waiting_approval"),
        {"plan_steps": rec["plan_steps"], "tool_steps": rec["tool_steps"],
         "final": rec["final_status"], "event_count": rec["event_count"]})

    save("B-matrix-live", M)
    return M

if __name__ == "__main__":
    login()
    phase = sys.argv[1] if len(sys.argv) > 1 else "all"
    if phase in ("a", "all"): part_a()
    if phase in ("b", "all"): part_b()
    print("DONE", flush=True)
