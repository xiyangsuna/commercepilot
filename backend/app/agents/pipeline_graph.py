"""Pipeline 决策链图（LangGraph + interrupt 三审批门，checkpoint 与 team/run 同模式）。

阶段：选品分析 →[门1 选品Go]→ 货源确认 → 利润复核 → Listing 策略
→[门2 Listing定稿]→ 开店可行性 →[门3 开店计划]→ 完成。
拒绝：记录理由并回退重跑该阶段（advance 触发重跑后再次停门）。
"""
import os
import sqlite3, uuid
from datetime import datetime, timezone
from typing import TypedDict

# LangGraph 延迟导入：启动不得被重型框架导入阻塞，首次建图时加载
def _lg():
    from langgraph.graph import StateGraph, START, END
    return StateGraph, START, END
def _lg_types():
    from langgraph.types import interrupt, Command
    return interrupt, Command
def _lg_saver():
    from langgraph.checkpoint.sqlite import SqliteSaver
    return SqliteSaver

_saver_cache = {}

def _make_checkpointer():
    """PG 模式借用 langgraph-checkpoint-postgres 官方 PostgresSaver；否则 SqliteSaver。

    PostgresSaver 按 DATABASE_URL 缓存复用（其内部连接池不可反复创建，
    否则连接泄漏耗尽 PG 连接数）。
    """
    from ..config import database_url, is_postgres
    if is_postgres():
        url = database_url()
        if url not in _saver_cache:
            from langgraph.checkpoint.postgres import PostgresSaver
            from psycopg_pool import ConnectionPool
            pool = ConnectionPool(url, min_size=1, max_size=int(os.environ.get("CP_SAVER_POOL_MAX", "5")), open=True,
                                  kwargs={"autocommit": True})
            saver = PostgresSaver(pool)
            saver.setup()
            _saver_cache[url] = saver
        return _saver_cache[url]
    conn = sqlite3.connect(str(checkpoint_path()), check_same_thread=False)
    return _lg_saver()(conn)

from ..config import checkpoint_path, engine_mode
from .. import db
from ..services.selection import analyze as selection_analyze
from ..services import analysis as svc
from ..services import knowledge
from ..sources import domestic_price
from .listing import generate_listing
from .launch import build_launch_plan

GATES = {"selection_go": "选品 Go", "listing_final": "Listing 定稿", "launch_plan": "开店计划"}
MAX_STAGE_RERUNS = 3

def _now(): return datetime.now(timezone.utc).isoformat()

class PipelineState(TypedDict, total=False):
    pipeline_id: str; thread_id: str; category: str; market: str; budget_cny: float
    stage: str; status: str; current_gate: str
    artifacts: dict; approvals: list; reruns: dict
    candidate: dict; breakdown: dict; sensitivity: dict; listing: dict; launch: dict
    gate_decision: dict

def _trace(pid, event_type, payload, node=None):
    """Pipeline 轨迹落库（trace_events，与分析/团队图同表，供回放读取审批事件）。

    duration_ms 以与上一条同流水线轨迹的时间差派生（真实耗时口径，
    供回放五指标延迟样本；首条事件无前序则为 None）。
    """
    try:
        now = _now()
        duration_ms = None
        try:
            prev = db.last_trace_at(pid)
            if prev:
                from datetime import datetime
                delta = (datetime.fromisoformat(now)
                         - datetime.fromisoformat(prev)).total_seconds()
                duration_ms = max(0.0, delta * 1000.0)
        except Exception:
            duration_ms = None
        db.add_trace(pid, db.next_trace_seq(pid), event_type, "Pipeline", payload,
                     now, node=node or "pipeline", duration_ms=duration_ms)
    except Exception:
        pass  # 轨迹写入失败不阻断决策链

def _save_artifact(state, stage, kind, payload, status="completed"):
    db.save_artifact(f"art-{state['pipeline_id']}-{stage}", "pipeline", state["pipeline_id"],
                     stage, kind, status, payload, _now())
    _trace(state["pipeline_id"], "artifact_saved",
           {"stage": stage, "kind": kind, "status": status}, node=stage)
    arts = dict(state.get("artifacts", {}))
    arts[stage] = {"kind": kind, "status": status, "payload": payload}
    return arts

def selection_stage(state):
    sel = selection_analyze(state["category"], state.get("market", "both"),
                            state.get("budget_cny", 10000), use_real=True)
    candidate = sel["candidates"][0] if sel["candidates"] else None
    products = sel.get("real_products", [])
    breakdown = svc.competitor_breakdown(products)
    payload = {"selection": {k: sel[k] for k in ("keyword", "market", "data_status", "fallback_demo",
                                                 "price_band", "factory_price")},
               "candidate": candidate, "breakdown": breakdown,
               "real_product_count": len(products)}
    arts = _save_artifact(state, "selection", "selection_report", payload)
    return {"artifacts": arts, "candidate": candidate, "breakdown": breakdown,
            "stage": "selection", "status": "running"}

def sourcing_stage(state):
    fac = domestic_price.search_with_fallback(state["category"], platform="1688", limit=20)
    if fac["items"]:
        band = svc.price_band(fac["items"])
        payload = {"available": True, "quotes": fac["items"][:10], "median_price_cny": band["median"],
                   "price_note": "工厂价口径（1688 批发/工厂报价，非终端零售价）"}
    else:
        payload = {"available": False, "quotes": [], "median_price_cny": None,
                   "price_note": "1688 货源价不可得（真实源不支持 1688），成本沿用演示估算口径",
                   "error": fac["error"]}
    arts = _save_artifact(state, "sourcing", "sourcing_report", payload)
    return {"artifacts": arts, "stage": "sourcing"}

def profit_stage(state):
    candidate = state.get("candidate") or {}
    price = candidate.get("price_cny")
    cost = candidate.get("cost_cny")
    if price is None or cost is None:
        # 企业级语义：缺真实价格/拿货价时明示数据不足，不用演示默认值冒充敏感度分析
        payload = {"candidate_name": candidate.get("name"), "sensitivity": None,
                   "insufficient_data": True,
                   "missing_items": [n for n, v in (("真实售价", price), ("拿货价", cost)) if v is None],
                   "cost_basis": (candidate.get("provenance") or {}).get("cost_basis", "missing")}
        arts = _save_artifact(state, "profit", "profit_review", payload)
        return {"artifacts": arts, "sensitivity": None, "stage": "profit"}
    sens = svc.sensitivity(price, cost, fixed=state.get("budget_cny", 10000))
    payload = {"candidate_name": candidate.get("name"), "sensitivity": sens,
               "cost_basis": (candidate.get("provenance") or {}).get("cost_basis", "missing")}
    arts = _save_artifact(state, "profit", "profit_review", payload)
    return {"artifacts": arts, "sensitivity": sens, "stage": "profit"}

def listing_stage(state):
    sel_art = state.get("artifacts", {}).get("selection", {}).get("payload", {})
    products_ev = [{"id": f"ev-prod-{i+1}", "kind": "product"} for i in range(min(5, sel_art.get("real_product_count", 0)))]
    playbooks = knowledge.search(q=state["category"], scene="listing", market=state.get("market", "both"), limit=3)
    pb_ev = [knowledge.playbook_to_evidence(pb) for pb in playbooks]
    # 去 Mock 门控：经 build_brands 取品牌名（生产 profile 返回空，不注入演示品牌）。
    from ..seed import build_brands
    brand_names = [b["name"] for b in build_brands()]
    # 企业级物料生成：候选组装产品参数 + 选品上下文（竞品词/价格带）；
    # 无 LLM 配置时工件明示 needs_llm，审批门照常（人工可见需配置指引）
    from .listing import ProductParams
    cand = state.get("candidate") or {}
    params = ProductParams(
        product_name=cand.get("name") or state["category"],
        category=state["category"],
        core_selling_points=[w.get("word") for w in
                             (state.get("breakdown") or {}).get("selling_points", [])][:4],
        price_cny=cand.get("price_cny"))
    listing = generate_listing(state["category"], candidate=state.get("candidate"),
                               breakdown=state.get("breakdown"),
                               evidence=products_ev + pb_ev, playbooks=playbooks,
                               brand_names=brand_names, params=params)
    arts = _save_artifact(state, "listing", "listing_strategy", listing, status="draft")
    return {"artifacts": arts, "listing": listing, "stage": "listing"}

def launch_stage(state):
    plan = build_launch_plan(state["category"], state.get("market", "both"),
                             state.get("budget_cny", 10000),
                             candidate=state.get("candidate"), breakdown=state.get("breakdown"),
                             sensitivity=state.get("sensitivity"))
    arts = _save_artifact(state, "launch", "launch_plan", plan, status="draft")
    cal = {"calendar_30d": plan["calendar_30d"]}
    arts = _save_artifact({**state, "artifacts": arts}, "calendar", "ops_calendar", cal)
    return {"artifacts": arts, "launch": plan, "stage": "launch"}

def _make_gate(gate_name, stage_name, next_stage):
    def gate(state):
        interrupt, _Command = _lg_types()
        decision = interrupt({"gate": gate_name, "gate_label": GATES[gate_name],
                              "stage": stage_name, "message": f"等待审批：{GATES[gate_name]}"})
        dec = decision.get("decision") if isinstance(decision, dict) else str(decision)
        reason = decision.get("reason") if isinstance(decision, dict) else None
        _trace(state["pipeline_id"], "approval_decided",
               {"gate": gate_name, "gate_label": GATES[gate_name], "stage": stage_name,
                "decision": dec, "reason": reason}, node=stage_name)
        approvals = list(state.get("approvals", []))
        approvals.append({"gate": gate_name, "decision": dec, "reason": reason, "decided_at": _now()})
        reruns = dict(state.get("reruns", {}))
        if dec != "approve":
            reruns[stage_name] = reruns.get(stage_name, 0) + 1
        return {"approvals": approvals, "gate_decision": {"gate": gate_name, "decision": dec, "reason": reason},
                "reruns": reruns, "current_gate": gate_name,
                "status": "running" if dec == "approve" else "stage_rejected"}
    return gate

def _route_after_gate(stage_name, next_node):
    def route(state):
        dec = (state.get("gate_decision") or {}).get("decision")
        if dec == "approve":
            return next_node
        if state.get("reruns", {}).get(stage_name, 0) > MAX_STAGE_RERUNS:
            return "finalize_rejected"
        return stage_name  # 回退重跑该阶段后再次停门
    return route

def finalize(state):
    arts = dict(state.get("artifacts", {}))
    for stage in ("listing", "launch"):
        if stage in arts:
            arts[stage] = {**arts[stage], "status": "finalized"}
            db.save_artifact(f"art-{state['pipeline_id']}-{stage}", "pipeline", state["pipeline_id"],
                             stage, arts[stage]["kind"], "finalized", arts[stage]["payload"], _now())
    return {"artifacts": arts, "status": "completed", "stage": "completed", "current_gate": None}

def finalize_rejected(state):
    return {"status": "rejected", "stage": state.get("stage"), "current_gate": state.get("current_gate")}

def build_pipeline_graph(checkpointer=None):
    StateGraph, START, END = _lg()
    g = StateGraph(PipelineState)
    g.add_node("selection", selection_stage)
    g.add_node("gate_selection", _make_gate("selection_go", "selection", "sourcing"))
    g.add_node("sourcing", sourcing_stage)
    g.add_node("profit", profit_stage)
    g.add_node("listing", listing_stage)
    g.add_node("gate_listing", _make_gate("listing_final", "listing", "launch"))
    g.add_node("launch", launch_stage)
    g.add_node("gate_launch", _make_gate("launch_plan", "launch", "finalize"))
    g.add_node("finalize", finalize)
    g.add_node("finalize_rejected", finalize_rejected)
    g.add_edge(START, "selection")
    g.add_edge("selection", "gate_selection")
    g.add_conditional_edges("gate_selection", _route_after_gate("selection", "sourcing"),
                            {"sourcing": "sourcing", "selection": "selection", "finalize_rejected": "finalize_rejected"})
    g.add_edge("sourcing", "profit")
    g.add_edge("profit", "listing")
    g.add_edge("listing", "gate_listing")
    g.add_conditional_edges("gate_listing", _route_after_gate("listing", "launch"),
                            {"launch": "launch", "listing": "listing", "finalize_rejected": "finalize_rejected"})
    g.add_edge("launch", "gate_launch")
    g.add_conditional_edges("gate_launch", _route_after_gate("launch", "finalize"),
                            {"finalize": "finalize", "launch": "launch", "finalize_rejected": "finalize_rejected"})
    g.add_edge("finalize", END)
    g.add_edge("finalize_rejected", END)
    if checkpointer is None:
        checkpointer = _make_checkpointer()
    return g.compile(checkpointer=checkpointer)

_graph = None
def get_pipeline_graph():
    global _graph
    if _graph is None:
        _graph = build_pipeline_graph()
    return _graph

def reset_pipeline_graph():
    global _graph
    _graph = None

def _payload_from_state(state, created):
    return {"id": state["pipeline_id"], "category": state["category"], "market": state.get("market", "both"),
            "budget_cny": state.get("budget_cny", 10000), "status": state.get("status", "running"),
            "stage": state.get("stage"), "current_gate": state.get("current_gate"),
            "thread_id": state["thread_id"], "engine_mode": engine_mode(),
            "artifacts": state.get("artifacts", {}), "approvals": state.get("approvals", []),
            "reruns": state.get("reruns", {}), "created_at": created, "updated_at": _now()}

def _persist(state, created):
    payload = _payload_from_state(state, created)
    db.save_pipeline(payload["id"], payload["category"], payload["market"], payload["budget_cny"],
                     payload["status"], payload["current_gate"], payload["thread_id"],
                     payload, created, payload["updated_at"])
    return payload

def _sync_after_invoke(graph, config, pid, created):
    snap = graph.get_state(config)
    state = dict(snap.values) if snap.values else {}
    interrupted = bool(snap.next)
    if interrupted:
        nxt = snap.next[0] if snap.next else None
        gate_by_node = {"gate_selection": "selection_go", "gate_listing": "listing_final", "gate_launch": "launch_plan"}
        state["status"] = "awaiting_approval"
        state["current_gate"] = gate_by_node.get(nxt, state.get("current_gate"))
        _trace(pid, "approval_requested",
               {"gate": state["current_gate"], "gate_label": GATES.get(state["current_gate"], ""),
                "stage": state.get("stage"), "message": "等待人工审批"},
               node=state.get("stage") or "pipeline")
        try:
            import os as _os
            if any(_os.environ.get(k) for k in
                   ("DINGTALK_WEBHOOK_URL", "FEISHU_WEBHOOK_URL",
                    "WECOM_WEBHOOK_URL", "GENERIC_WEBHOOK_URL")):
                from ..connectors import request_pipeline_approval
                request_pipeline_approval(
                    pid, state["current_gate"],
                    f"开店流水线到达审批门：{GATES.get(state['current_gate'], state['current_gate'])}",
                    detail=str(state.get("stage") or ""),
                    callback_base_url=_os.environ.get("CONNECTOR_CALLBACK_BASE_URL", ""))
        except Exception:
            pass
    elif state.get("status") in ("completed", "rejected"):
        _trace(pid, "run_completed", {"status": state["status"],
               "approvals": state.get("approvals", [])}, node="pipeline")
    return _persist(state, created)

def start_pipeline(category: str, market: str = "both", budget_cny: float = 10000) -> dict:
    graph = get_pipeline_graph()
    pid = f"pipe-{uuid.uuid4().hex[:10]}"
    thread_id = f"thread-{uuid.uuid4().hex[:10]}"
    created = _now()
    init = {"pipeline_id": pid, "thread_id": thread_id, "category": category, "market": market,
            "budget_cny": budget_cny, "artifacts": {}, "approvals": [], "reruns": {}, "status": "running"}
    config = {"configurable": {"thread_id": thread_id}}
    _trace(pid, "pipeline_started", {"category": category, "market": market,
           "budget_cny": budget_cny}, node="pipeline")
    graph.invoke(init, config)
    return _sync_after_invoke(graph, config, pid, created)

def approve_pipeline(pid: str, gate: str, decision: str, reason: str = None):
    payload = db.get_pipeline(pid)
    if not payload:
        return None, "not_found"
    if payload["status"] != "awaiting_approval":
        return None, "conflict"
    if payload.get("current_gate") != gate:
        return None, "gate_mismatch"
    graph = get_pipeline_graph()
    config = {"configurable": {"thread_id": payload["thread_id"]}}
    _interrupt, Command = _lg_types()
    graph.invoke(Command(resume={"decision": decision, "reason": reason}), config)
    from ..observability import record_approval
    record_approval("pipeline_gate", pid, decision == "approve", "operator",
                    run_id=pid, detail={"gate": gate, "reason": reason})
    return _sync_after_invoke(graph, config, pid, payload["created_at"]), None

def advance_pipeline(pid: str):
    """推进到下一审批门：awaiting_approval 时无可推进（须先审批）；
    stage_rejected 时图已自动回退重跑并停门，advance 返回当前状态。"""
    payload = db.get_pipeline(pid)
    if not payload:
        return None, "not_found"
    if payload["status"] == "awaiting_approval":
        return payload, None
    if payload["status"] in ("completed", "rejected"):
        return payload, None
    return payload, None

def export_markdown(payload: dict) -> str:
    arts = payload.get("artifacts", {})
    lines = [f"# 开店包：{payload['category']}", "",
             f"- 市场：{payload['market']}；预算：¥{payload['budget_cny']}；状态：{payload['status']}",
             f"- 生成时间：{payload['updated_at']}；引擎：{payload['engine_mode']}", ""]
    sel = arts.get("selection", {}).get("payload", {})
    cand = sel.get("candidate") or {}
    lines += ["## 1. 选品分析", "",
              f"- 候选：{cand.get('name','—')}，总分 {cand.get('total_score','—')}，判定 {cand.get('verdict','—')}",
              f"- 数据状态：{sel.get('selection',{}).get('data_status','—')}（fallback_demo={sel.get('selection',{}).get('fallback_demo')})",
              f"- 真实样本：{sel.get('real_product_count', 0)} 个", ""]
    src = arts.get("sourcing", {}).get("payload", {})
    lines += ["## 2. 货源确认", "", f"- {src.get('price_note','—')}",
              f"- 1688 中位价：{src.get('median_price_cny')}", ""]
    prof = arts.get("profit", {}).get("payload", {})
    sens = prof.get("sensitivity") or {}
    if prof.get("insufficient_data"):
        lines += ["## 3. 利润复核", "",
                  f"- 数据不足：缺{'、'.join(prof.get('missing_items', []))}，未做敏感度分析（不以演示默认值冒充）",
                  f"- 成本口径：{prof.get('cost_basis','—')}", ""]
    else:
        lines += ["## 3. 利润复核", "", f"- 盈亏平衡价：¥{sens.get('breakeven_price')}",
                  f"- 成本口径：{prof.get('cost_basis','—')}", ""]
    lst = arts.get("listing", {})
    lp = lst.get("payload", {})
    lines += ["## 4. Listing 策略", "", f"- 状态：{'定稿' if lst.get('status')=='finalized' else '草稿（未定稿）'}",
              f"- 中文标题：{lp.get('title_cn','—')}", f"- 英文标题：{lp.get('title_en','—')}"]
    for sp in lp.get("selling_points", []):
        lines.append(f"- 卖点：{sp.get('text','')}（证据 {','.join(sp.get('evidence_ids', []))}）")
    if lp.get("guardrail_flags"):
        lines.append(f"- 护栏标记：{len(lp['guardrail_flags'])} 处（已降级改写，待人工复核）")
    lines.append("")
    launch = arts.get("launch", {})
    lpl = launch.get("payload", {})
    rec = (lpl.get("platform_recommendation") or {}).get("recommended") or {}
    lines += ["## 5. 开店可行性", "", f"- 状态：{'定稿' if launch.get('status')=='finalized' else '草稿（未定稿）'}",
              f"- 推荐平台：{rec.get('platform','—')}（{'；'.join(rec.get('reasons', []))}）",
              f"- 平台对比来源：{(lpl.get('platform_recommendation') or {}).get('comparison_source','—')}"]
    for sku in lpl.get("sku_plan", []):
        lines.append(f"- SKU {sku['sku']}：¥{sku['price_cny']}（{sku['role']}）")
    lines += ["", "### 上架检查表", ""]
    for item in lpl.get("checklist", []):
        lines.append(f"- [ ] {item['item']}（{item['owner']}）")
    lines += ["", "## 6. 30 天运营日历", ""]
    for wk in lpl.get("calendar_30d", []):
        lines.append(f"- 第 {wk['week']} 周（{wk['theme']}）：" + "；".join(wk["tasks"]))
    lines += ["", "## 审批记录", ""]
    for a in payload.get("approvals", []):
        lines.append(f"- {a['gate']}：{a['decision']}" + (f"（理由：{a['reason']}）" if a.get("reason") else "") + f" @ {a['decided_at']}")
    lines += ["", "> 真实平台注册由用户本人完成，系统不代办注册/KYC。演示数据均已明示，真实结论以 provenance 为准。"]
    return "\n".join(lines)
