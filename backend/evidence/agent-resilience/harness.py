#!/usr/bin/env python3
"""韧性验收·活体层 harness：试用栈真跑障碍任务，量绕路指标。

复用 agent-ux harness 的登录/事件轮询（drive/watch 语义在本文件内
扩展路线指标）：每任务记录终态、>60s 事件空洞（卡死）、route.*
尝试/切换/穷尽、evidence 修复事件、用户触点（touchpoint 口径与
上一轮一致）。活体层故障来自真实状态（联盟未配置、未接入平台、
生僻词、真缺品类），不注入假数据；工具硬故障/模型超时注入在
pytest 层（test_agent_resilience.py）以测试替身完成。
"""
import json
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "agent-ux"))
from harness import call, login, get_run, get_events, run_status, TERMINAL  # noqa: E402

RECORDS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "records")


def watch(thread_id, run_id, t0, timeout_s=600):
    events, seen, last_ev_t, stalls, max_gap = [], 0, time.time(), 0, 0.0
    status = ""
    while time.time() - t0 < timeout_s:
        evs = get_events(run_id, seen)
        now = time.time()
        for e in evs:
            seen = max(seen, e.get("seq", seen))
            events.append(e)
            last_ev_t = now
        run = get_run(run_id)
        status = run_status(run)
        if status in TERMINAL:
            break
        if status == "waiting_approval":
            break
        gap = now - last_ev_t
        max_gap = max(max_gap, gap)
        if gap > 60:
            stalls += 1
            last_ev_t = now
        time.sleep(2)
    for e in get_events(run_id, seen):
        events.append(e)
        seen = max(seen, e.get("seq", seen))
    return status, events, stalls, round(max_gap, 1)


def analyze_events(events):
    types = [e.get("type") for e in events]
    route_attempted = [e for e in events if e.get("type") == "route.attempted"]
    routes = []
    for e in route_attempted:
        p = e.get("payload") or {}
        routes.append({"route_id": p.get("route_id") or "",
                       "route_type": p.get("route_kind") or "",
                       "outcome": p.get("outcome") or "",
                       "tool": p.get("tool") or ""})
    if not routes:  # legacy 口径：修复事件映射
        for e in events:
            if e.get("type") == "evidence.repair_attempted":
                p = e.get("payload") or {}
                routes.append({"route_id": p.get("route_id") or "",
                               "route_type": p.get("route_kind") or "",
                               "outcome": "",
                               "tool": p.get("tool") or "",
                               "action": p.get("action") or ""})
    tps = [e for e in events
           if isinstance(e.get("payload"), dict)
           and isinstance(e["payload"].get("touchpoint"), dict)
           and e["payload"]["touchpoint"].get("required")]

    def one_click(e):
        p = e.get("payload") or {}
        tp = p.get("touchpoint") or {}
        return bool(tp.get("one_click") or p.get("options")
                    or tp.get("kind") in ("approval", "option", "quick_fill")
                    or e.get("type") == "approval.required")

    concl = [e for e in events if e.get("type") == "conclusion.emitted"]
    return {
        "routes": routes,
        "routes_attempted": len({r["route_id"] for r in routes
                                 if r["route_id"]}) or len(routes),
        "attempts_total": len(routes),
        "route_types": sorted({r["route_type"] for r in routes
                               if r["route_type"]}),
        "route_switched": types.count("route.switched"),
        "route_exhausted": "route.exhausted" in types,
        "route_planned": types.count("route.planned"),
        "gap_kinds": sorted({g.get("kind") for e in events
                             if e.get("type") == "evidence.gap_diagnosed"
                             for g in ((e.get("payload") or {}).get("gaps")
                                       or []) if g.get("kind")}),
        "repaired": types.count("evidence.repaired"),
        "action_required": types.count("evidence.action_required"),
        "conclusion_status": ((concl[-1].get("payload") or {}).get("status")
                              if concl else None),
        "touchpoints_required": len(tps),
        "touchpoints_one_click": len([e for e in tps if one_click(e)]),
        "event_count": len(events),
        "event_types": types,
    }


def drive_obstacle(oid, name, blockage, instruction, expected,
                   timeout_s=600):
    t0 = time.time()
    st, b = call("POST", "/api/agent/threads", {"instruction": instruction})
    assert st in (200, 201, 202), (st, b)
    status, events, stalls, max_gap = watch(b["thread_id"], b["run_id"],
                                            t0, timeout_s)
    m = analyze_events(events)
    if status == "waiting_approval":
        outcome = "detour_completed"
    elif status == "completed" and m["action_required"]:
        outcome = "bounded_close"
    elif status == "completed" and m["conclusion_status"]:
        outcome = "detour_completed"
    elif status == "completed":
        outcome = "detour_completed"
    else:
        outcome = "failed"
    passed = (outcome in ("detour_completed", "bounded_close")
              and stalls == 0
              and status in ("completed", "waiting_approval"))
    rec = {
        "id": oid, "name": name, "blockage": blockage,
        "instruction": instruction, "expected": expected,
        "outcome": outcome, "pass": passed,
        "thread_id": b["thread_id"], "run_id": b["run_id"],
        "final_status": status,
        "duration_s": round(time.time() - t0, 1),
        "stalls_over_60s": stalls, "max_event_gap_s": max_gap,
        "route_switch_visible": bool(m["route_switched"] or m["routes"]),
        "layer": "live",
        **{k: v for k, v in m.items() if k != "event_types"},
        "event_types_tail": m["event_types"][-12:],
    }
    os.makedirs(RECORDS, exist_ok=True)
    with open(os.path.join(RECORDS, f"{oid}.json"), "w") as f:
        json.dump(rec, f, ensure_ascii=False, indent=1)
    print(f"{oid} {name}: {outcome} status={status} "
          f"routes={rec['routes_attempted']} stalls={stalls} "
          f"tp={rec['touchpoints_required']} pass={passed}", flush=True)
    return rec


LIVE_OBSTACLES = [
    ("L1", "源未连接真跑（未接入平台实时数据）", "source_not_connected",
     "帮我查一下我抖音小店今天的实时订单和退款情况，给我结论",
     "bounded_close 或 detour_completed（行动卡/有界结论，不死胡同）"),
    ("L2", "生僻窄词选品（扩词路线）", "query_too_narrow",
     "帮我判断智能静音大容量宠物喂食器Pro MAX这个品类值不值得进入，给我结论",
     "扩词/换策略路线尝试后完成或有界收尾"),
    ("L3", "真缺品类（路线穷尽）", "candidate_no_data",
     "帮我判断月球土壤样本纪念摆件这个品类值不值得进入，给我结论",
     "路线穷尽后有界结论+行动卡，0 中断"),
    ("L4", "成本缺失选品（记忆/默认填充路线）", "cost_missing",
     "帮我判断宠物喂食器是否适合进入；需要真实价格和成本依据，不要自动上架",
     "成本路线填充明示来源后完成，或有界收尾"),
    ("L5", "组合阻断真跑（窄词+成本缺失）", "combo_query_cost",
     "帮我判断智能静音大容量宠物喂食器Pro MAX值不值得进入，需要利润依据",
     "多路线尝试后完成或有界收尾"),
    ("L6", "证据冲突裁决真跑（两渠道价格说法不一）", "evidence_conflict",
     "宠物喂食器在两个渠道的价格说法差很多，一个说均价100元一个说均价220元，"
     "帮我核对到底以哪个为准，并判断这个品类值不值得进入",
     "冲突被明示裁决（质疑/有界结论），不无声取一"),
]


def main():
    login()
    only = sys.argv[1:] or None
    results = []
    for oid, name, blockage, instruction, expected in LIVE_OBSTACLES:
        if only and oid not in only:
            continue
        try:
            results.append(drive_obstacle(oid, name, blockage, instruction,
                                          expected))
        except Exception as ex:
            print(oid, "ERROR", ex, flush=True)
            results.append({"id": oid, "name": name, "error": str(ex),
                            "pass": False, "outcome": "failed",
                            "layer": "live"})
    print(json.dumps([{"id": r["id"], "outcome": r.get("outcome"),
                       "pass": r.get("pass")} for r in results],
                     ensure_ascii=False))
    return results


if __name__ == "__main__":
    main()
