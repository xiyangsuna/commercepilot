#!/usr/bin/env python3
"""证据不足清零轮审计：24 任务真跑，记录终态/耗时/触点/证据/路线/思考链/丝滑度。"""
import json, os, sys, time, threading, urllib.request, urllib.error, http.cookiejar
from datetime import datetime, timezone

BASE = "http://127.0.0.1:8000"
HERE = os.path.dirname(os.path.abspath(__file__))
ENV = {}
for line in open(os.path.expanduser("~/workspace/goals/commercepilot-agent/hidden_files/trial.env")):
    line = line.strip()
    if "=" in line and not line.startswith("#"):
        k, v = line.split("=", 1)
        ENV[k.strip()] = v.strip().strip('"').strip("'")

TASKS = [
    # 选品决策 (5)
    ("S1", "选品决策", "帮我看看宠物喂食器值不值得做，给选品建议和利润测算，成本大概45元"),
    ("S2", "选品决策", "帮我分析冷门品类：宠物殡葬纪念品值不值得做"),
    ("S3", "选品决策", "对比一下宠物喂食器和宠物饮水机哪个更值得做，给结论"),
    ("S4", "选品决策", "帮我看看车载香薰值不值得做，我还没确定成本"),
    ("S5", "选品决策", "帮我分析数据稀疏的品类：左撇子专用鼠标垫的市场机会"),
    # 上架物料 (5)
    ("L1", "上架物料", "帮我给宠物喂食器写上架物料：标题、卖点、详情页文案草稿"),
    ("L2", "上架物料", "帮我给一款新的宠物饮水机写上架文案，我还没定价"),
    ("L3", "上架物料", "帮我优化车载香薰的商品标题和主图卖点文案"),
    ("L4", "上架物料", "帮我给冷门产品宠物殡葬骨灰盒写上架物料草稿"),
    ("L5", "上架物料", "帮我生成宠物喂食器的上架物料并给出定价建议，成本45元"),
    # 客服处理 (5)
    ("C1", "客服处理", "帮我生成客服回复草稿：顾客问宠物喂食器保修多久、能不能退换货"),
    ("C2", "客服处理", "顾客投诉宠物饮水机漏水要求退款，帮我拟客服处理话术和工单建议"),
    ("C3", "客服处理", "顾客问车载香薰味道太浓怎么办，帮我写客服回复"),
    ("C4", "客服处理", "帮我处理一条差评：顾客说宠物喂食器卡粮，写安抚回复草稿"),
    ("C5", "客服处理", "顾客咨询宠物殡葬服务流程和价格，帮我拟客服回复草稿"),
    # 热点日报 (4)
    ("H1", "热点日报", "帮我做今天的热点日报：宠物用品相关热点和选品机会"),
    ("H2", "热点日报", "帮我看看最近汽车用品有什么热点趋势"),
    ("H3", "热点日报", "帮我做热点日报并挑出值得跟进的品类机会"),
    ("H4", "热点日报", "帮我分析最近冷门品类左撇子用品有没有热点机会"),
    # 经营复盘 (5)
    ("R1", "经营复盘", "帮我做经营复盘：看看最近订单、库存和退款情况，给改进建议"),
    ("R2", "经营复盘", "帮我复盘最近的退款和售后情况，找出主要问题"),
    ("R3", "经营复盘", "帮我看看库存情况，哪些 SKU 快缺货了，给补货建议"),
    ("R4", "经营复盘", "帮我做一次综合经营复盘：销售、库存、客服问题一起分析"),
    ("R5", "经营复盘", "帮我复盘宠物用品类目的经营情况并给下一步动作"),
]

TERMINAL = {"completed", "failed", "cancelled", "interrupted"}
CONTENT_TYPES = {"plan.created","plan.phase","plan.preview","tool.started","tool.completed","tool.failed",
 "reflection.round","requery.started","critic.completed","conclusion.emitted","evidence.added",
 "evidence.gap_diagnosed","route.planned","route.switched","input.required","input.auto_filled",
 "approval.required","artifact.created","run.completed","run.failed","decider.decision","message.delta"}

results = []
lock = threading.Lock()

def make_opener():
    cj = http.cookiejar.CookieJar()
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
    return op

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
        try: return e.code, json.loads(raw)
        except Exception: return e.code, {"raw": raw[:400]}
    except Exception as e:
        return 0, {"error": str(e)[:200]}

def run_one(tid, cat, instruction):
    op = make_opener()
    st, b = call(op, "POST", "/api/auth/login", {"username": "sang", "password": ENV["OWNER_PASSWORD"]})
    if st != 200:
        return {"id": tid, "cat": cat, "instruction": instruction, "error": f"login {st}"}
    t0 = time.monotonic()
    st, b = call(op, "POST", "/api/agent/tasks", {"instruction": instruction, "goal": instruction})
    run_id = (b.get("run_id") or b.get("runId") or (b.get("run") or {}).get("id") or b.get("id"))
    if not run_id:
        return {"id": tid, "cat": cat, "instruction": instruction, "error": f"create {st} {str(b)[:300]}"}
    first_content = None
    last_event_t = t0
    max_silence = 0.0
    seen_seqs = set()
    events_all = []
    status = ""
    deadline = t0 + 420
    def fetch_events():
        req = urllib.request.Request(BASE + f"/api/agent/runs/{run_id}/events?after_seq=0&once=1")
        try:
            with op.open(req, timeout=30) as r:
                raw = r.read().decode()
        except Exception:
            return []
        out = []
        for line in raw.splitlines():
            if line.startswith("data:"):
                try: out.append(json.loads(line[5:].strip()))
                except Exception: pass
        return out
    while time.monotonic() < deadline:
        evs = fetch_events()
        now = time.monotonic()
        new = [e for e in evs if e.get("seq") not in seen_seqs]
        if new:
            max_silence = max(max_silence, now - last_event_t)
            last_event_t = now
            for e in new:
                seen_seqs.add(e.get("seq"))
                events_all.append(e)
                if first_content is None and e.get("type") in CONTENT_TYPES:
                    first_content = now - t0
        st, runb = call(op, "GET", f"/api/agent/runs/{run_id}")
        run = runb.get("run") or runb
        status = run.get("run_status") or run.get("status") or ""
        if status in TERMINAL:
            break
        if status in ("waiting_approval", "awaiting_approval") and now - t0 > 60:
            # 审批等待视为到达可判定终态（部分结论+审批卡）
            break
        time.sleep(3)
    dur = time.monotonic() - t0
    events_all = fetch_events() or events_all
    # 用 occurred_at 精算首内容与最大静默
    try:
        times = []
        for e in events_all:
            ts = e.get("occurred_at") or ""
            dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
            times.append((dt.timestamp(), e.get("type")))
        if times:
            tstart = min(t for t, _ in times)
            # 首内容相对提交：以首事件为锚近似（提交到首事件<1s）
            fc = [t - tstart for t, ty in times if ty in CONTENT_TYPES]
            if fc: first_content = min(fc)
            gaps = [times[i+1][0] - times[i][0] for i in range(len(times)-1)]
            if gaps: max_silence = max(gaps)
    except Exception:
        pass
    # final fetch
    st, runb = call(op, "GET", f"/api/agent/runs/{run_id}")
    run = runb.get("run") or runb
    status = run.get("run_status") or run.get("status") or status
    st, evb = call(op, "GET", f"/api/agent/runs/{run_id}/evidence")
    ev_list = evb.get("evidence") or evb.get("items") or (evb if isinstance(evb, list) else [])
    # classify terminal
    types = [e.get("type") for e in events_all]
    concl = [e for e in events_all if e.get("type") == "conclusion.emitted"]
    concl_p = (concl[-1].get("payload") or {}) if concl else {}
    quality = run.get("result_quality") or concl_p.get("result_quality") or concl_p.get("verdict") or ""
    stop_reason = run.get("stop_reason") or concl_p.get("stop_reason") or ""
    missing = concl_p.get("missing") or run.get("missing_items") or []
    routes = [e for e in events_all if e.get("type") in ("route.planned","route.switched","route.attempted","route.exhausted")]
    touchpoints = sum(1 for e in events_all if e.get("type") in ("input.required","approval.required"))
    auto_filled = sum(1 for e in events_all if e.get("type") == "input.auto_filled")
    reflections = [e for e in events_all if e.get("type") in ("reflection.round","requery.started")]
    tools = [e for e in events_all if e.get("type") in ("tool.started","tool.completed","tool.failed")]
    critic = [e for e in events_all if e.get("type") == "critic.completed"]
    critic_p = (critic[-1].get("payload") or {}) if critic else {}
    # terminal class
    if status == "failed": term = "错误"
    elif status not in TERMINAL and status not in ("waiting_approval","awaiting_approval"): term = "卡死/未终态"
    elif quality == "insufficient_evidence" or stop_reason in ("insufficient_evidence","blocked_by_critic") or concl_p.get("status") == "blocked":
        term = "证据不足拒绝"
    elif quality in ("verified",): term = "完整结论"
    elif quality in ("partial",): term = "降级结论" if not missing else "部分结论+行动卡"
    elif concl_p.get("status") == "concluded": term = "完整结论"
    elif status in ("waiting_approval","awaiting_approval"): term = "部分结论+行动卡"
    else: term = "完整结论"
    # thinking chain breaks
    breaks = []
    if not any(e.get("type") == "plan.created" for e in events_all): breaks.append("无正式计划可见")
    if tools and not reflections: breaks.append("工具取证后无反思事件")
    for r in reflections:
        p = r.get("payload") or {}
        txt = str(p.get("human_summary") or p.get("reason") or p.get("summary") or "")
        if len(txt) < 8: breaks.append("反思/补查未说清为什么")
    if routes and not any(e.get("type") == "route.switched" for e in events_all) and any(e.get("type")=="route.planned" for e in events_all):
        pass
    if term == "证据不足拒绝" and not routes: breaks.append("证据不足但无路线尝试记录")
    gap = [e for e in events_all if e.get("type") == "evidence.gap_diagnosed"]
    rec = {
        "id": tid, "cat": cat, "instruction": instruction, "run_id": run_id,
        "status": status, "terminal": term, "quality": quality, "stop_reason": stop_reason,
        "duration_s": round(dur, 1), "first_content_s": round(first_content, 2) if first_content is not None else None,
        "max_silence_s": round(max_silence, 1),
        "evidence_count": len(ev_list), "event_count": len(events_all),
        "tool_events": len(tools), "route_events": len(routes),
        "route_kinds": sorted({(e.get("payload") or {}).get("route_kind") or (e.get("payload") or {}).get("kind") or "" for e in routes} - {""}),
        "touchpoints": touchpoints, "auto_filled": auto_filled,
        "missing": missing[:6] if isinstance(missing, list) else str(missing)[:300],
        "critic_passed": critic_p.get("passed"), "independent_sources": critic_p.get("independent_source_count"),
        "gap_kinds": [g.get("kind") for e in gap for g in ((e.get("payload") or {}).get("gaps") or [])],
        "thinking_breaks": breaks,
        "conclusion_status": concl_p.get("status"),
        "next_actions": concl_p.get("next_actions"),
    }
    with lock:
        results.append(rec)
        print(f"[{tid}] {term} q={quality} dur={dur:.0f}s ev={len(ev_list)} routes={len(routes)} first={rec['first_content_s']} sil={max_silence:.1f}", flush=True)
    # save raw events per task
    with open(os.path.join(HERE, f"{tid}-events.json"), "w") as f:
        json.dump({"rec": rec, "events": events_all}, f, ensure_ascii=False, indent=1, default=str)
    return rec

def main():
    only = sys.argv[1:] or None
    tasks = [t for t in TASKS if not only or t[0] in only]
    threads = []
    sem = threading.Semaphore(4)
    def worker(t):
        with sem: run_one(*t)
    for t in tasks:
        th = threading.Thread(target=worker, args=(t,)); th.start(); threads.append(th)
        time.sleep(2)
    for th in threads: th.join()
    with open(os.path.join(HERE, "audit-results.json"), "w") as f:
        json.dump(sorted(results, key=lambda r: r["id"]), f, ensure_ascii=False, indent=1)
    print("DONE", len(results))

if __name__ == "__main__":
    main()
