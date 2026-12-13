"""深度分析图（LangGraph 外层）：plan → gather → analyze → critic
→（replan → gather，≤2 轮）→ synthesize。

上下文隔离：专家节点间只传结构化结论 + 证据 ID（build_expert_inputs），
不传原始长文本/全量证据。重规划显式化：Critic 质疑触发补查时
Supervisor 生成 replan 事件（改了什么计划、补查什么、为什么）。

补查触发条件（常量）：
- REPLAN_MIN_REAL_PRODUCTS：真实商品样本 < 计划标准（20）
- 任一 severity=high 且 resolvable_by_refetch 的质疑
- 真实证据占比 < REPLAN_MIN_REAL_RATIO（0.5）且真实源可用
- 上限 MAX_REPLAN_ROUNDS=2 轮
"""
import time, uuid
from datetime import datetime, timezone
from typing import TypedDict

from langgraph.graph import StateGraph, START, END

from .. import db
from ..config import engine_mode
from ..services import analysis as svc
from ..services.selection import analyze as selection_analyze
from ..services.hotspots import list_hotspots
from ..services import knowledge
from ..sources import domestic_price
from .critic import critique
from .guardrails import validate_claims
from .. import context as ctx_layer
from .. import structured
from ..cases import find_similar_cases, save_case_from_analysis
from ..skills_registry import load_skill, skill_prompt
from ..tools_robust import ToolSpec, execute_tool, register_tool

DEFAULT_SKILLS = ("selection-scoring", "competitor-teardown")

def _domestic_price_spec():
    return register_tool(ToolSpec(
        name="domestic_price.search",
        fn=lambda **kw: domestic_price.search_with_fallback(**kw),
        description="国内商品价格搜索（Shopme/苏宁回退链）",
        timeout_s=30.0, max_retries=1, idempotent=False,
        permission_scope=("Supervisor", "Scout"), category="perception"))

MAX_REPLAN_ROUNDS = 2
REPLAN_MIN_REAL_RATIO = 0.5
REPLAN_HIGH_SEVERITY = True

SCENE_BY_TYPE = {"pricing": "pricing", "feasibility": "selection", "entry_timing": "selection",
                 "market_choice": "launch", "general": "general"}

def _now(): return datetime.now(timezone.utc).isoformat()

class TraceRecorder:
    """轨迹记录：落库 trace_events，含可观测字段（executor/model/duration/tokens/cost）。"""
    def __init__(self, run_id):
        self.run_id = run_id
        self.seq = 0
        self.events = []
    def emit(self, event_type, agent, payload, node=None, duration_ms=None):
        # 与工具审计事件共享 seq 空间：以 DB 当前最大 seq 为准防重号（SSE 续传依赖）
        self.seq = max(self.seq, db.next_trace_seq(self.run_id) - 1) + 1
        ev = {"seq": self.seq, "event_type": event_type, "agent": agent, "node": node or agent,
              "payload": payload, "duration_ms": duration_ms,
              "executor": "rule", "model": "rule-engine",
              "tokens_in": 0, "tokens_out": 0, "cost_usd": 0.0, "cost_note": "rule_zero",
              "created_at": _now()}
        self.events.append(ev)
        db.add_trace(self.run_id, self.seq, event_type, agent, payload, ev["created_at"],
                     node=ev["node"], duration_ms=duration_ms)
        return ev

class AnalysisState(TypedDict, total=False):
    analysis_id: str; question: str; market: str; parent_id: str; parent_keyword: str
    plan: dict; keyword: str
    products: list; evidence: list; hotspots: list; playbooks: list; reviews: list; demand: dict
    data_status: str; real_error: str
    breakdown: dict; trend: dict; risk: dict; candidate: dict
    claims: list; challenges: list; all_challenges: list
    rounds: int; gather_round: int
    confidence: dict; sensitivity: dict; result: dict
    skills: list; skill_prompt_text: str; context_info: dict; precedents: list

def build_expert_inputs(products, hotspots, breakdown, candidate, evidence):
    """多 Agent 上下文隔离：专家只接收结构化结论 + 证据 ID，不含原始长文本。

    - Trend：热点结构化指标（topic/velocity/corroboration）+ 证据 ID
    - Brand：价格带/集中度/卖点词频等结构化统计 + 证据 ID（不含商品标题原文）
    - Selector：候选评分摘要 + 价格带 + 证据 ID
    """
    ev_by_kind = {}
    for e in evidence:
        ev_by_kind.setdefault(e.get("kind"), []).append(e["id"])
    trend_input = {
        "hotspots": [{"topic": h["topic"], "velocity": h["velocity"],
                      "corroboration_score": h["corroboration_score"],
                      "evidence_ids": [f"ev-hot-{h['id']}"]} for h in hotspots[:5]],
        "evidence_ids": ev_by_kind.get("hotspot", []),
    }
    brand_input = {
        "price_band": (breakdown or {}).get("price_band"),
        "concentration": (breakdown or {}).get("concentration"),
        "selling_point_words": (breakdown or {}).get("selling_points", []),
        "sample_count": (breakdown or {}).get("sample_count", 0),
        "evidence_ids": ev_by_kind.get("product", []) + ev_by_kind.get("price", []),
    }
    selector_input = {
        "candidate": ({"name": candidate["name"], "scores": candidate["scores"],
                       "total_score": candidate["total_score"], "verdict": candidate["verdict"],
                       "profit": candidate["profit"], "provenance": candidate.get("provenance")}
                      if candidate else None),
        "price_band": (breakdown or {}).get("price_band"),
        "evidence_ids": ev_by_kind.get("product", []) + ev_by_kind.get("playbook", []),
    }
    return {"Trend": trend_input, "Brand": brand_input, "Selector": selector_input}

def _product_evidence(products, start=1):
    ev = []
    for i, p in enumerate(products):
        ev.append({"id": f"ev-prod-{start+i}", "kind": "product",
                   "title": p.get("title", ""), "value": p.get("price_cny"),
                   "source": p.get("source", "shopme"), "platform": p.get("platform", ""),
                   "url": p.get("url", ""), "fetched_at": p.get("fetched_at"),
                   "is_demo": False, "price_note": p.get("price_note")})
    return ev

def _match_hotspots(keyword, market):
    items = list_hotspots("all", 1, 50)["items"]
    kws = [keyword] + [c for c in keyword if len(keyword) >= 2]
    matched = [h for h in items if keyword in h["topic"] or any(k in h["topic"] for k in keyword.split())]
    if not matched:
        from ..seed import KEYWORD_MAP
        cats = []
        for kw, cs in KEYWORD_MAP.items():
            if kw in keyword:
                cats.extend(cs)
        matched = [h for h in items if h["category"] in cats]
    return matched[:5]

def _needs_replan(challenges, state):
    """补查触发判定（见模块头常量说明）。返回 (bool, reasons)。"""
    reasons = []
    real_n = sum(1 for p in state.get("products", []) if p.get("price_cny") is not None)
    min_real = state["plan"]["evidence_standards"]["price_band_min_real_samples"]
    if real_n < min_real and state.get("data_status") == "real":
        reasons.append(f"带价样本 {real_n} < 标准 {min_real}")
    resolvable_high = [c for c in challenges if c.get("resolvable_by_refetch") and c.get("severity") == "high"]
    if REPLAN_HIGH_SEVERITY and resolvable_high:
        reasons.append(f"存在 {len(resolvable_high)} 条 high 严重度可补查质疑")
    ev = state.get("evidence", [])
    if ev and state.get("data_status") == "real":
        real_ratio = sum(1 for e in ev if not e.get("is_demo")) / len(ev)
        if real_ratio < REPLAN_MIN_REAL_RATIO:
            reasons.append(f"真实证据占比 {real_ratio:.0%} < {REPLAN_MIN_REAL_RATIO:.0%}")
    resolvable = [c for c in challenges if c.get("resolvable_by_refetch")]
    return bool(resolvable and reasons), reasons

def build_analysis_graph(recorder: TraceRecorder):
    def plan_node(state):
        t0 = time.time()
        plan = svc.build_plan(state["question"], state.get("market", "both"))
        # 追问复用：追问未给出新品类词时沿用原分析关键词（证据池复用）
        parent_kw = state.get("parent_keyword")
        if parent_kw and parent_kw not in state["question"] and plan["keyword"] not in parent_kw:
            plan["keyword"] = parent_kw
            plan["keyword_reused_from_parent"] = True
        recorder.emit("plan", "Supervisor",
                      {"plan": plan, "followup_of": state.get("parent_id")},
                      node="plan", duration_ms=int((time.time()-t0)*1000))
        # Skill 按需加载（v0.3）：默认选品评分+竞品拆解，trace 记录名+版本
        skills, prompts = [], []
        for sname in DEFAULT_SKILLS:
            sk = load_skill(sname)
            if sk and sk.get("valid"):
                skills.append({"name": sk["name"], "version": sk["version"]})
                prompts.append(skill_prompt(sk))
                recorder.emit("skill_loaded", "Supervisor",
                              {"skill": sk["name"], "version": sk["version"],
                               "tools": sk.get("tools", [])}, node="plan")
        return {"plan": plan, "keyword": plan["keyword"], "rounds": 0, "gather_round": 0,
                "products": state.get("products", []), "evidence": state.get("evidence", []),
                "all_challenges": [], "skills": skills,
                "skill_prompt_text": " ".join(prompts)}

    def gather_node(state):
        t0 = time.time()
        keyword = state["keyword"]; market = state.get("market", "both")
        rnd = state.get("gather_round", 0)
        products = list(state.get("products", []))
        seen = {(p.get("product_id"), p.get("url")) for p in products}
        data_status = state.get("data_status"); real_error = state.get("real_error")
        if market in ("domestic", "both"):
            limit = 30 if rnd == 0 else 50
            # 经工具健壮包装器执行（超时/重试/审计）；包装器失败时明示降级
            tres = execute_tool(_domestic_price_spec(), agent="Scout",
                                run_id=state["analysis_id"],
                                keyword=keyword, platform=None, limit=limit)
            if tres.ok:
                res = tres.value
                if tres.degraded:
                    res = {**res, "data_notes": list(res.get("data_notes", [])) +
                           [f"工具降级（{tres.degradation}）：{tres.degradation_reason}"]}
            else:
                res = {"items": [], "priced_count": 0, "data_status": "unreachable_fallback",
                       "provider": None, "error": f"工具执行失败：{tres.error}",
                       "data_notes": [f"工具健壮层降级失败：{tres.degradation_reason}"]}
            recorder.emit("tool_call", "Scout",
                          {"tool": "domestic_price.search", "limit": limit,
                           "round": rnd, "returned": len(res["items"]),
                           "priced": res.get("priced_count", 0), "data_status": res["data_status"],
                           "provider": res.get("provider"), "error": res["error"],
                           "data_notes": res.get("data_notes", [])}, node="gather")
            data_status = res["data_status"]; real_error = res["error"]
            for p in res["items"]:
                key = (p.get("product_id"), p.get("url"))
                if key not in seen:
                    seen.add(key); products.append(p)
        else:
            data_status = "unreachable_fallback"
            real_error = "跨境真实商品源未接入（Sorftime needs_key），覆盖有限"
            recorder.emit("tool_call", "Scout",
                          {"tool": "domestic_price.search", "platform": "cross_border",
                           "returned": 0, "data_status": data_status, "error": real_error}, node="gather")
        # 评价取证（VOC 原料）：取首个真实商品详情
        reviews = list(state.get("reviews", []))
        if products and not reviews and products[0].get("product_id"):
            dres = domestic_price.detail_with_fallback(product_id=products[0]["product_id"],
                                                       platform=products[0].get("platform"))
            recorder.emit("tool_call", "Scout",
                          {"tool": "domestic_price.detail", "returned_reviews": len((dres["detail"] or {}).get("reviews", [])),
                           "data_status": dres["data_status"]}, node="gather")
            if dres["detail"]:
                reviews = dres["detail"].get("reviews", [])
        hotspots = _match_hotspots(keyword, market)
        recorder.emit("tool_call", "Scout", {"tool": "hotspots.match", "returned": len(hotspots)}, node="gather")
        # B站需求证据（kind=demand）：内容热度非销量
        demand = state.get("demand")
        if market in ("domestic", "both") and not demand:
            try:
                from ..sources import bilibili_demand
                demand = bilibili_demand.search_demand(keyword, limit=5)
                recorder.emit("tool_call", "Scout",
                              {"tool": "bilibili_demand.search", "returned": len(demand["videos"]),
                               "num_results": demand["num_results"], "capped": demand["num_results_capped"]},
                              node="gather")
            except Exception as e:
                recorder.emit("tool_call", "Scout",
                              {"tool": "bilibili_demand.search", "returned": 0, "error": str(e)[:160]},
                              node="gather")
        scene = SCENE_BY_TYPE.get(state["plan"]["analysis_type"], "general")
        playbooks = knowledge.search(q=keyword, scene=scene, market=market, limit=5)
        if not playbooks:
            playbooks = knowledge.search(q=keyword, market=market, limit=5)
        if not playbooks:
            playbooks = knowledge.search(scene=scene, market=market, limit=3)
        recorder.emit("tool_call", "Scout", {"tool": "knowledge.search", "scene": scene, "returned": len(playbooks)}, node="gather")
        # 证据组装（去重：产品证据按 product_id 重建序号）
        evidence = [e for e in state.get("evidence", []) if e.get("kind") not in ("product", "hotspot", "playbook", "demand")]
        evidence.extend(_product_evidence(products))
        if demand:
            for i, v in enumerate(demand["videos"][:5]):
                evidence.append({"id": f"ev-demand-{i+1}", "kind": "demand", "title": v["title"],
                                 "value": v["play"], "source": "bilibili-demand", "platform": "bilibili",
                                 "url": v["url"], "fetched_at": demand["fetched_at"], "is_demo": False})
        for h in hotspots:
            evidence.append({"id": f"ev-hot-{h['id']}", "kind": "hotspot", "title": h["topic"],
                             "value": h["velocity"], "source": "热点池", "platform": h["market"],
                             "url": (h["evidence"][0]["url"] if h.get("evidence") else ""),
                             "fetched_at": _now(), "is_demo": h.get("is_demo", True)})
        for pb in playbooks:
            evidence.append(knowledge.playbook_to_evidence(pb))
        if not products:
            evidence.append({"id": "ev-demo-selection", "kind": "price", "title": "演示品类价格（回退）",
                             "value": None, "source": "demo_seed", "platform": "demo",
                             "url": "https://example.com/demo/selection", "fetched_at": _now(), "is_demo": True})
        recorder.emit("judgment", "Scout",
                      {"summary": f"取证完成：真实商品 {len(products)} 个，热点 {len(hotspots)} 条，playbook {len(playbooks)} 条，data_status={data_status}",
                       "round": rnd}, node="gather", duration_ms=int((time.time()-t0)*1000))
        return {"products": products, "evidence": evidence, "hotspots": hotspots,
                "playbooks": playbooks, "reviews": reviews, "demand": demand,
                "data_status": data_status, "real_error": real_error}

    def analyze_node(state):
        t0 = time.time()
        products = state.get("products", [])
        breakdown = svc.competitor_breakdown(products, state.get("reviews", []))
        trend = svc.trend_lifecycle(state.get("hotspots", []))
        risk = svc.risk_analysis(products, breakdown, state["keyword"], state.get("playbooks", []))
        sel = selection_analyze(state["keyword"], state.get("market", "both"), 10000, use_real=False)
        candidate = sel["candidates"][0] if sel["candidates"] else None
        if candidate and breakdown.get("price_band"):
            # 以真实价格带中位重算候选利润（成本口径沿用候选 provenance 标注）
            from ..services.selection import calc_profit, margin_score
            band = breakdown["price_band"]
            candidate = dict(candidate)
            candidate["price_cny"] = float(band["median"])
            profit = calc_profit(candidate["price_cny"], candidate["cost_cny"],
                                 round(candidate["price_cny"]*0.06, 2), 0.08, 0.10, 0.08, 0.5, 10000)
            candidate["profit"] = {"unit_profit": profit["unit_profit"], "margin_rate": profit["margin_rate"],
                                   "breakeven_units": profit["breakeven_units"]}
            candidate["scores"] = {**candidate["scores"], "margin": margin_score(profit["margin_rate"])}
            candidate["provenance"] = {"source": "shopme", "is_demo": False, "sample_count": band["count"],
                                       "price_basis": "real_median", "cost_basis": "demo_estimate",
                                       "price_note": "售价为真实价格带中位；1688 工厂价不可得，成本为演示估算口径"}
            candidate["is_demo"] = False
        inputs = build_expert_inputs(products, state.get("hotspots", []), breakdown, candidate, state.get("evidence", []))
        prod_ids = inputs["Brand"]["evidence_ids"][:5]
        hot_ids = inputs["Trend"]["evidence_ids"][:3]
        pb_ids = [e["id"] for e in state.get("evidence", []) if e.get("kind") == "playbook"][:3]
        claims = []
        claims.append({"kind": "trend", "agent": "Trend",
                       "text": f"趋势阶段「{trend['stage']}」：{trend['basis']}", "evidence_ids": hot_ids})
        demand = state.get("demand")
        if demand:
            demand_ids = [e["id"] for e in state.get("evidence", []) if e.get("kind") == "demand"][:3]
            capped = "（1000 封顶量级）" if demand.get("num_results_capped") else ""
            claims.append({"kind": "demand", "agent": "Trend",
                           "text": f"B站需求证据：相关视频 {demand['num_results']} 条{capped}，Top 视频播放合计 {demand['total_play_top']}（内容热度非销量）",
                           "evidence_ids": demand_ids})
        if breakdown.get("price_band"):
            b = breakdown["price_band"]
            claims.append({"kind": "price_band", "agent": "Brand",
                           "text": f"真实价格带：中位 ¥{b['median']}，P25 ¥{b['p25']}，P75 ¥{b['p75']}，样本 {b['count']} 个",
                           "evidence_ids": prod_ids})
            conc = breakdown["concentration"]
            if conc.get("top3_share") is not None:
                claims.append({"kind": "brand", "agent": "Brand",
                               "text": f"Top3 店铺集中度 {conc['top3_share']:.0%}（{conc['basis']} 口径）",
                               "evidence_ids": prod_ids})
            words = breakdown.get("selling_points", [])[:5]
            if words:
                claims.append({"kind": "selling_points", "agent": "Brand",
                               "text": "竞品高频卖点词：" + "、".join(f"{w['word']}×{w['count']}" for w in words),
                               "evidence_ids": prod_ids})
        else:
            claims.append({"kind": "price_band", "agent": "Brand",
                           "text": "真实价格带不可得（真实源未返回商品），价格结论基于演示数据",
                           "evidence_ids": ["ev-demo-selection"]})
        if breakdown["voc"].get("status") == "available" and breakdown["voc"]["clusters"]:
            top = breakdown["voc"]["clusters"][0]
            claims.append({"kind": "voc", "agent": "Brand",
                           "text": f"评价痛点首位「{top['pain_point']}」占 {top['share']:.0%}（{breakdown['voc']['review_count']} 条评价）",
                           "evidence_ids": prod_ids})
        if candidate:
            claims.append({"kind": "profit", "agent": "Selector",
                           "text": f"候选「{candidate['name']}」总分 {candidate['total_score']}，毛利率 {candidate['profit']['margin_rate']:.1%}，回本 {candidate['profit']['breakeven_units']} 单，判定 {candidate['verdict']}",
                           "evidence_ids": prod_ids or ["ev-demo-selection"]})
        claims.append({"kind": "risk", "agent": "Selector",
                       "text": f"价格战信号「{risk['price_war']['level']}」：{risk['price_war']['basis']}；季节性：{risk['seasonality']['label']}；退货率估计 {risk['return_risk']['estimated_rate']:.0%}（估计值）",
                       "evidence_ids": (prod_ids + pb_ids) or ["ev-demo-selection"]})
        if state.get("playbooks"):
            pb = state["playbooks"][0]
            claims.append({"kind": "playbook", "agent": "Selector",
                           "text": f"经验引用《{pb['title']}》：{pb['steps'][0][:60] if pb['steps'] else ''}",
                           "evidence_ids": [f"ev-pb-{pb['id']}"]})
        checked = validate_claims(claims, [e["id"] for e in state.get("evidence", [])])
        # 结构化输出校验（v0.3）：每条断言过 Claim schema，失败规则修正（计数落库）；
        # 校验结果写轨迹事件，运行指标的结构化失败率由此真实产出（首次校验口径）
        for c in checked["claims"]:
            sr = structured.validate_and_repair(c, structured.Claim, schema_name="Claim")
            recorder.emit("structured_output", c.get("agent", "Supervisor"),
                          {"structured": True, "schema": "Claim",
                           "structured_valid": bool(sr.ok and sr.attempts == 1),
                           "final_ok": bool(sr.ok), "repaired": bool(sr.repaired),
                           "attempts": sr.attempts,
                           "claim_kind": c.get("kind", "")}, node="analyze")
        # 上下文工程组装层（v0.3）：静态前缀/状态栏/证据压缩/注入防御
        assembled = ctx_layer.assemble_context(
            state["question"], state.get("evidence", []),
            state={"rounds": state.get("rounds", 0), "data_status": state.get("data_status"),
                   "challenges": state.get("challenges", [])},
            skill_prompt=state.get("skill_prompt_text", ""))
        coverage = ctx_layer.citation_coverage(checked["claims"], assembled)
        recorder.emit("context_assembled", "Supervisor",
                      {"kept": len(assembled["compression"]["kept"]),
                       "truncated": len(assembled["compression"]["truncated"]),
                       "chars_used": assembled["compression"]["chars_used"],
                       "char_budget": assembled["compression"]["char_budget"],
                       "injection_flagged_ids": assembled["compression"]["injection_flagged_ids"],
                       "citation_coverage": coverage,
                       "skills": state.get("skills", [])}, node="analyze")
        for agent in ("Trend", "Brand", "Selector"):
            agent_claims = [c for c in checked["claims"] if c["agent"] == agent]
            recorder.emit("judgment", agent,
                          {"claims": agent_claims, "input_evidence_ids": inputs[agent]["evidence_ids"],
                           "downgraded": sum(1 for c in agent_claims if c.get("speculated"))},
                          node="analyze")
        recorder.emit("judgment", "Supervisor",
                      {"summary": f"三专家分析完成，断言 {len(checked['claims'])} 条，护栏降级 {checked['downgraded']} 条"},
                      node="analyze", duration_ms=int((time.time()-t0)*1000))
        return {"breakdown": breakdown, "trend": trend, "risk": risk, "candidate": candidate,
                "claims": checked["claims"],
                "context_info": {"kept": len(assembled["compression"]["kept"]),
                                 "truncated": len(assembled["compression"]["truncated"]),
                                 "citation_coverage": coverage,
                                 "injection_flagged_ids": assembled["compression"]["injection_flagged_ids"]}}

    def critic_node(state):
        t0 = time.time()
        ev = state.get("evidence", [])
        demo_ratio = round(sum(1 for e in ev if e.get("is_demo")) / len(ev), 3) if ev else 1.0
        priced_n = sum(1 for p in state.get("products", []) if p.get("price_cny") is not None)
        context = {"real_product_count": priced_n,
                   "total_product_count": len(state.get("products", [])),
                   "min_real_products": state["plan"]["evidence_standards"]["price_band_min_real_samples"],
                   "platforms": state["breakdown"].get("platforms", []),
                   "distinct_shops": state["breakdown"].get("distinct_shops", 0),
                   "demo_ratio": demo_ratio, "data_status": state.get("data_status", "real"),
                   "candidate": state.get("candidate"), "breakdown": state.get("breakdown")}
        challenges = critique(state.get("claims", []), ev, context)
        for ch in challenges:
            recorder.emit("critic_challenge", "Critic", ch, node="critic")
        all_ch = list(state.get("all_challenges", []))
        for ch in challenges:
            key = (ch["issue_type"], ch["target_claim"])
            if not any((c["issue_type"], c["target_claim"]) == key for c in all_ch):
                all_ch.append(ch)
        recorder.emit("judgment", "Critic",
                      {"summary": f"Critic 提出 {len(challenges)} 条质疑（第 {state.get('rounds',0)+1} 轮审查）",
                       "challenge_count": len(challenges)}, node="critic",
                      duration_ms=int((time.time()-t0)*1000))
        return {"challenges": challenges, "all_challenges": all_ch}

    def route_after_critic(state):
        need, _ = _needs_replan(state.get("challenges", []), state)
        if need and state.get("rounds", 0) < MAX_REPLAN_ROUNDS:
            return "replan"
        return "synthesize"

    def replan_node(state):
        t0 = time.time()
        _, reasons = _needs_replan(state.get("challenges", []), state)
        rnd = state.get("rounds", 0) + 1
        plan = dict(state["plan"])
        revision = {"round": rnd, "reasons": reasons,
                    "changes": ["扩大商品搜索：limit 30→50，平台扩展至 taobao/tmall/xhs",
                                "补查目标：真实样本量与平台多样性"],
                    "triggered_by": [c["issue_type"] for c in state.get("challenges", []) if c.get("resolvable_by_refetch")]}
        plan["revisions"] = list(plan.get("revisions", [])) + [revision]
        recorder.emit("replan", "Supervisor", revision, node="replan",
                      duration_ms=int((time.time()-t0)*1000))
        recorder.emit("response", "Supervisor",
                      {"summary": f"第 {rnd} 轮补查启动：{'；'.join(reasons)}"}, node="replan")
        return {"plan": plan, "rounds": rnd, "gather_round": rnd}

    def synthesize_node(state):
        t0 = time.time()
        ev = state.get("evidence", [])
        final_challenges = state.get("challenges", [])
        # 历史质疑中本轮未再触发的视为已解决
        final_keys = {(c["issue_type"], c["target_claim"]) for c in final_challenges}
        all_ch = []
        for c in state.get("all_challenges", []):
            nc = dict(c)
            nc["resolved"] = (c["issue_type"], c["target_claim"]) not in final_keys
            all_ch.append(nc)
        priced_n = sum(1 for p in state.get("products", []) if p.get("price_cny") is not None)
        confidence = svc.compute_confidence(ev, final_challenges, priced_n,
                                            state["plan"]["evidence_standards"]["price_band_min_real_samples"])
        candidate = state.get("candidate")
        sens = None
        if candidate:
            sens = svc.sensitivity(candidate["price_cny"], candidate["cost_cny"])
        explanations = svc.opportunity_explanations(candidate, state.get("breakdown"), state.get("trend"),
                                                    [e["id"] for e in ev if e.get("kind") == "product"][:3]) if candidate else []
        verdict = candidate["verdict"] if candidate else "watch"
        conclusion = (f"「{state['keyword']}」{state['plan']['analysis_type_label']}结论："
                      f"趋势「{state['trend']['stage']}」，候选判定 {verdict}，"
                      f"置信度 {confidence['score']}（{confidence['level']}）。"
                      + ("真实数据不足，结论以演示数据为主，须谨慎引用。" if confidence["demo_ratio"] > 0.5 else ""))
        next_actions = []
        if state.get("data_status") != "real":
            next_actions.append("配置 SHOPME_API_KEY（或替代真实源）后重跑分析以获得真实价格带")
        if any(c["issue_type"] == "caliber_mismatch" for c in final_challenges):
            next_actions.append("取得 1688/供应端真实报价，复核利润口径")
        if verdict == "go":
            next_actions.append("进入 Pipeline 决策链：选品审批 → Listing 策略 → 开店计划")
        elif verdict == "watch":
            next_actions.append("持续观察趋势与价格带，样本达标后复评")
        else:
            next_actions.append("暂缓入场，转向其他品类或等待趋势信号改善")
        if state["breakdown"]["voc"].get("status") == "unavailable":
            next_actions.append("补充评价数据以完成 VOC 痛点分析")
        # 案例记忆（v0.3）：检索相似先例并在报告中引用先例 id
        precedents = find_similar_cases(state["question"], state["keyword"],
                                        limit=3, exclude_analysis_id=state["analysis_id"])
        if precedents:
            recorder.emit("precedents", "Reporter",
                          {"precedent_ids": [p["id"] for p in precedents],
                           "similarities": [p["similarity"] for p in precedents]},
                          node="synthesize")
            conclusion += f"（参考先例：{'、'.join(p['id'] for p in precedents)}）"
        recorder.emit("decision", "Reporter",
                      {"conclusion": conclusion, "confidence": confidence, "verdict": verdict},
                      node="synthesize", duration_ms=int((time.time()-t0)*1000))
        result = {
            "id": state["analysis_id"], "question": state["question"], "market": state.get("market", "both"),
            "parent_id": state.get("parent_id"), "status": "completed", "engine_mode": engine_mode(),
            "plan": state["plan"], "keyword": state["keyword"], "rounds": state.get("rounds", 0),
            "data_status": state.get("data_status"), "real_error": state.get("real_error"),
            "fallback_demo": priced_n == 0,
            "demand": state.get("demand"),
            "claims": state.get("claims", []), "evidence": ev,
            "products": state.get("products", []),
            "breakdown": state.get("breakdown"), "trend": state.get("trend"), "risk": state.get("risk"),
            "candidate": candidate, "opportunity_explanations": explanations,
            "critic": {"challenges": all_ch, "unresolved": final_challenges},
            "confidence": confidence, "sensitivity": sens,
            "conclusion": conclusion, "next_actions": next_actions,
            "limitations": [c["detail"] for c in final_challenges],
            "skills": state.get("skills", []),
            "context_info": state.get("context_info", {}),
            "precedents": precedents,
            "created_at": _now(),
        }
        return {"result": result, "confidence": confidence, "sensitivity": sens,
                "precedents": precedents}

    g = StateGraph(AnalysisState)
    g.add_node("plan", plan_node)
    g.add_node("gather", gather_node)
    g.add_node("analyze", analyze_node)
    g.add_node("critic", critic_node)
    g.add_node("replan", replan_node)
    g.add_node("synthesize", synthesize_node)
    g.add_edge(START, "plan")
    g.add_edge("plan", "gather")
    g.add_edge("gather", "analyze")
    g.add_edge("analyze", "critic")
    g.add_conditional_edges("critic", route_after_critic, {"replan": "replan", "synthesize": "synthesize"})
    g.add_edge("replan", "gather")
    g.add_edge("synthesize", END)
    return g.compile()

def run_analysis(question: str, market: str = "both", parent: dict = None,
                 analysis_id: str = None) -> dict:
    aid = analysis_id or f"ana-{uuid.uuid4().hex[:10]}"
    recorder = TraceRecorder(aid)
    graph = build_analysis_graph(recorder)
    init = {"analysis_id": aid, "question": question, "market": market,
            "parent_id": parent["id"] if parent else None,
            "parent_keyword": parent.get("keyword") if parent else None,
            "products": list(parent.get("products", [])) if parent else [],
            "evidence": list(parent.get("evidence", [])) if parent else []}
    created = _now()
    final = graph.invoke(init)
    result = final["result"]
    result["trace_summary"] = [{"seq": e["seq"], "event_type": e["event_type"], "agent": e["agent"],
                                "node": e["node"], "duration_ms": e["duration_ms"]} for e in recorder.events]
    db.save_analysis(aid, question, market, "completed", result["parent_id"], result, created, _now())
    db.save_artifact(f"art-{aid}", "analysis", aid, "report", "analysis_report", "completed",
                     {"conclusion": result["conclusion"], "confidence": result["confidence"]}, _now())
    # 案例记忆沉淀（v0.3）：分析完成写入 cases 表供后续先例检索
    result["case_id"] = save_case_from_analysis(result)
    db.save_analysis(aid, question, market, "completed", result["parent_id"], result, created, _now())
    return result

def followup_analysis(parent_id: str, question: str):
    parent = db.get_analysis(parent_id)
    if not parent:
        return None
    return run_analysis(question, parent.get("market", "both"), parent=parent)
