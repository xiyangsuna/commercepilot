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

# LangGraph 延迟导入：启动不得被重型框架导入阻塞，首次建图时加载
def _lg():
    from langgraph.graph import StateGraph, START, END
    return StateGraph, START, END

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
    template_id: str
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

# ---- 深度分析增强（deep-analysis 变更）：证据链 / 敏感度图表 / 模板库 / 报告导出 ----
TOOL_BY_KIND = {"product": "domestic_price.search", "price": "domestic_price.search",
                "hotspot": "hotspots.match", "demand": "bilibili_demand.search",
                "playbook": "knowledge.search", "review": "domestic_price.detail"}

def build_evidence_chain(claims, evidence, conclusion="", confidence=None):
    """结构化证据链：结论 → 断言 → 证据条目（来源/工具/时间/置信贡献）。

    置信贡献口径：被引用证据权重 真实=1.0、演示=0.25，贡献 = 权重 /
    全部被引用证据权重和；未被引用证据贡献 0 并列入 orphan 清单。
    """
    ev_by_id = {e["id"]: e for e in evidence}
    cited_ids = []
    for c in claims:
        for eid in c.get("evidence_ids", []):
            if eid in ev_by_id and eid not in cited_ids:
                cited_ids.append(eid)
    weights = {eid: (0.25 if ev_by_id[eid].get("is_demo") else 1.0) for eid in cited_ids}
    total_w = sum(weights.values()) or 1.0
    chain_claims, edges = [], []
    for i, c in enumerate(claims):
        cid = f"claim-{i+1}"
        ev_items = []
        for eid in c.get("evidence_ids", []):
            e = ev_by_id.get(eid)
            if not e:
                continue
            ev_items.append({"id": e["id"], "kind": e.get("kind"), "title": e.get("title", ""),
                             "source": e.get("source", ""), "platform": e.get("platform", ""),
                             "url": e.get("url", ""), "fetched_at": e.get("fetched_at"),
                             "is_demo": bool(e.get("is_demo")),
                             "tool": TOOL_BY_KIND.get(e.get("kind"), "unknown"),
                             "confidence_contribution": round(weights[eid] / total_w, 4)})
            edges.append({"from": cid, "to": eid, "relation": "cites"})
        speculated = bool(c.get("speculated")) or not ev_items
        if speculated:
            support = "speculated"
        elif all(not x["is_demo"] for x in ev_items):
            support = "supported"
        else:
            support = "partial"
        chain_claims.append({"id": cid, "kind": c.get("kind", ""), "agent": c.get("agent", ""),
                             "text": c.get("text", ""), "speculated": speculated,
                             "support_level": support,
                             "evidence_ids": [x["id"] for x in ev_items], "evidence": ev_items})
    cited_claims = sum(1 for c in chain_claims if c["evidence_ids"])
    source_counts = {}
    for e in evidence:
        source_counts[e.get("source", "unknown")] = source_counts.get(e.get("source", "unknown"), 0) + 1
    conf = confidence or {}
    return {
        "conclusion": {"text": conclusion, "confidence_score": conf.get("score"),
                       "confidence_level": conf.get("level")},
        "claims": chain_claims,
        "edges": edges,
        "summary": {"claim_count": len(chain_claims), "cited_claim_count": cited_claims,
                    "coverage": round(cited_claims / len(chain_claims), 3) if chain_claims else 0.0,
                    "evidence_count": len(evidence), "cited_evidence_count": len(cited_ids),
                    "orphan_evidence_ids": [e["id"] for e in evidence if e["id"] not in cited_ids],
                    "source_counts": source_counts,
                    "contribution_basis": "被引用证据权重：真实 1.0 / 演示 0.25，贡献为权重占比"},
    }

def _verdict_proxy(unit_profit, margin_rate):
    if unit_profit > 0 and margin_rate >= 0.15:
        return "go"
    if unit_profit > 0:
        return "watch"
    return "no_go"

def build_sensitivity_chart(candidate, risk=None, confidence=None):
    """三变量敏感度图表数据：售价/成本/退货率扰动 → 利润曲线 + 结论翻转区。

    verdict 为利润口径代理（go: 利润>0 且毛利率≥15%；watch: 利润>0；
    no_go: 利润≤0），非完整选品判定，口径随数据输出。robustness =
    基础置信度 × (0.5 + 0.5×min(1, max(毛利率,0)/0.30))。
    无候选返回 None，不编造曲线。
    """
    if not candidate or not candidate.get("price_cny") or candidate.get("cost_cny") is None:
        return None
    from ..services.selection import calc_profit
    price, cost = float(candidate["price_cny"]), float(candidate["cost_cny"])
    base_return = 0.08
    if risk and (risk.get("return_risk") or {}).get("estimated_rate") is not None:
        base_return = float(risk["return_risk"]["estimated_rate"])
    base_conf = float((confidence or {}).get("score", 0.5))
    fee_rate, ad_rate, loss_rate, fixed = 0.08, 0.10, 0.5, 10000

    def point(x, p, c, ret):
        r = calc_profit(p, c, round(p * 0.06, 2), fee_rate, ad_rate, ret, loss_rate, fixed)
        robust = round(base_conf * (0.5 + 0.5 * min(1.0, max(r["margin_rate"], 0.0) / 0.30)), 3)
        return {"x": x, "unit_profit": r["unit_profit"], "margin_rate": r["margin_rate"],
                "verdict": _verdict_proxy(r["unit_profit"], r["margin_rate"]), "robustness": robust}

    def series(points, unit_label):
        flips, no_go = [], []
        for i in range(1, len(points)):
            if points[i]["verdict"] != points[i - 1]["verdict"]:
                flips.append({"from_x": points[i - 1]["x"], "to_x": points[i]["x"],
                              "from_verdict": points[i - 1]["verdict"], "to_verdict": points[i]["verdict"]})
        no_go = [p["x"] for p in points if p["verdict"] == "no_go"]
        zone = {"x_min": min(no_go), "x_max": max(no_go)} if no_go else None
        summary = ""
        if flips:
            f = flips[-1]
            summary = f"{unit_label}越过 {f['to_x']} 后判定由 {f['from_verdict']} 翻转为 {f['to_verdict']}"
        return {"points": points, "flip_points": flips, "flip_zone": zone, "flip_summary": summary}

    price_pts = [point(round(price * m, 2), round(price * m, 2), cost, base_return)
                 for m in [round(0.7 + 0.05 * i, 2) for i in range(15)]]
    cost_pts = [point(round(cost * m, 2), price, round(cost * m, 2), base_return)
                for m in [round(0.8 + 0.05 * i, 2) for i in range(11)]]
    ret_pts = [point(round(0.02 * i, 2), price, cost, round(0.02 * i, 2)) for i in range(21)]
    denom = 1 - fee_rate - ad_rate - base_return * loss_rate
    breakeven = round((cost + round(price * 0.06, 2)) / denom, 2) if denom > 0 else None
    base = calc_profit(price, cost, round(price * 0.06, 2), fee_rate, ad_rate, base_return, loss_rate, fixed)
    return {
        "base": {"price": price, "cost": cost, "return_rate": base_return,
                 "fee_rate": fee_rate, "ad_rate": ad_rate, "return_loss_rate": loss_rate,
                 "shipping_basis": "售价×6%", "unit_profit": base["unit_profit"],
                 "margin_rate": base["margin_rate"], "verdict": _verdict_proxy(base["unit_profit"], base["margin_rate"])},
        "breakeven_price": breakeven,
        "base_confidence": base_conf,
        "variables": {
            "price": {"label": "售价（元）", **series(price_pts, "售价")},
            "cost": {"label": "拿货成本（元）", **series(cost_pts, "成本")},
            "return_rate": {"label": "退货率", **series(ret_pts, "退货率")},
        },
        "verdict_basis": "利润口径代理：go=利润>0且毛利率≥15%，watch=利润>0，no_go=利润≤0（非完整选品判定）",
        "robustness_note": "稳健度 = 基础置信度 × (0.5 + 0.5×min(1, max(毛利率,0)/0.30))，利润垫越厚结论越稳健",
    }

ANALYSIS_TEMPLATES = [
    {"id": "category_entry", "name": "类目进入", "analysis_type": "entry_timing",
     "description": "判断一个类目现在能不能进：趋势阶段、价格带空白、头部壁垒、利润垫与退货翻转点。",
     "default_questions": ["{keyword}现在入场晚不晚，预算1万元先做国内还是跨境？",
                           "{keyword}这个类目现在还能进吗，头部竞争有多强？",
                           "{keyword}入场的话利润空间够不够，退货率多高会翻车？"],
     "plan_skeleton": [
         ("趋势阶段与热度速度如何（萌芽/上升/高峰/衰退）？", ["hotspot", "trend"], "热点源+趋势序列"),
         ("价格带分布与空白价格带在哪？", ["product", "price"], "真实商品搜索"),
         ("头部集中度与入场壁垒如何？", ["product", "brand"], "真实商品+品牌数据"),
         ("利润空间、盈亏平衡与退货率翻转点如何？", ["price", "profit"], "价格带+利润模型+敏感度"),
         ("主要风险（价格战/季节性/合规）如何？", ["playbook", "risk"], "知识库+规则评估")],
     "evidence_checklist": [
         {"kind": "product", "description": "真实商品样本（带价）", "standard": "≥20 个带价样本", "tool": "domestic_price.search"},
         {"kind": "hotspot", "description": "类目相关热点与速度", "standard": "≥2 个独立来源佐证", "tool": "hotspots.match"},
         {"kind": "demand", "description": "内容需求热度（非销量）", "standard": "有则引用，无则明示缺失", "tool": "bilibili_demand.search"},
         {"kind": "playbook", "description": "入场/合规经验条目", "standard": "≥1 条相关 playbook", "tool": "knowledge.search"}]},
    {"id": "competitor_compare", "name": "竞品对比", "analysis_type": "feasibility",
     "description": "拆竞品：价格分层、卖点差异、头部集中度、评价痛点与可切入的缝隙。",
     "default_questions": ["{keyword}的竞品都在卖多少钱，卖点有什么差异？",
                           "{keyword}头部店铺集中度多高，新店还有没有缝隙？",
                           "{keyword}竞品评价里用户最常抱怨什么？"],
     "plan_skeleton": [
         ("竞品价格带分布与分层如何？", ["product", "price"], "真实商品搜索"),
         ("竞品高频卖点词与差异化打法如何？", ["product"], "标题词频统计"),
         ("店铺集中度与头部打法如何？", ["product", "brand"], "真实商品+店铺统计"),
         ("评价痛点（VOC）聚类结果如何？", ["review"], "商品详情评价"),
         ("价格-卖点矩阵下可切入的缝隙在哪？", ["price", "profit"], "价格带+利润模型")],
     "evidence_checklist": [
         {"kind": "product", "description": "竞品真实商品样本", "standard": "≥20 个带价样本", "tool": "domestic_price.search"},
         {"kind": "review", "description": "竞品评价原文", "standard": "≥10 条，不可得时明示 unavailable", "tool": "domestic_price.detail"},
         {"kind": "price", "description": "价格带统计（中位/P25/P75）", "standard": "基于真实样本计算", "tool": "domestic_price.search"}]},
    {"id": "price_war", "name": "价格战", "analysis_type": "pricing",
     "description": "评估价格战烈度与跟价底线：低价密度、盈亏平衡价、成本/退货翻转点与差异化出路。",
     "default_questions": ["{keyword}现在价格战打得有多凶，降到多少钱就没利润？",
                           "{keyword}低价区商品占比多高，要不要跟价？",
                           "{keyword}退货率涨到多少这门生意就不能做了？"],
     "plan_skeleton": [
         ("低价密度与价格战信号强度如何？", ["product", "price"], "真实商品搜索"),
         ("盈亏平衡价与当前利润垫多厚？", ["price", "profit"], "利润模型"),
         ("成本与退货率的结论翻转点在哪？", ["profit"], "敏感度三变量扫描"),
         ("头部降价节奏与热点佐证如何？", ["hotspot", "product"], "热点源+真实商品"),
         ("跟价还是差异化：经验与策略如何？", ["playbook"], "知识库 playbook")],
     "evidence_checklist": [
         {"kind": "product", "description": "真实商品样本（带价）", "standard": "≥20 个带价样本", "tool": "domestic_price.search"},
         {"kind": "price", "description": "低价密度（最低价 10% 区间占比）", "standard": "基于真实样本计算", "tool": "domestic_price.search"},
         {"kind": "profit", "description": "敏感度三变量（售价/成本/退货率）", "standard": "给出翻转点", "tool": "selection.calc_profit"},
         {"kind": "playbook", "description": "定价/价格战经验条目", "standard": "≥1 条相关 playbook", "tool": "knowledge.search"}]},
]

def get_template(template_id):
    for t in ANALYSIS_TEMPLATES:
        if t["id"] == template_id:
            return t
    return None

def list_templates():
    return [{"id": t["id"], "name": t["name"], "description": t["description"],
             "analysis_type": t["analysis_type"], "default_questions": t["default_questions"],
             "evidence_checklist": t["evidence_checklist"]} for t in ANALYSIS_TEMPLATES]

def apply_template(template_id, keyword, market="both"):
    """模板一键填充：默认问题 + 计划骨架实例化 + 证据清单。模板不存在返回 None。"""
    tpl = get_template(template_id)
    if not tpl:
        return None
    kw = (keyword or "").strip() or "该品类"
    subs = []
    for i, (sq, ev_types, sources) in enumerate(tpl["plan_skeleton"]):
        subs.append({"id": f"tpl-{i+1}", "question": sq.replace("{keyword}", kw),
                     "evidence_types": ev_types, "sources": sources,
                     "evidence_standard": {"min_real_products": 20 if "product" in ev_types else 0,
                                           "min_sources": 2}})
    return {"template_id": tpl["id"], "template_name": tpl["name"],
            "analysis_type": tpl["analysis_type"], "keyword": kw, "market": market,
            "question": tpl["default_questions"][0].replace("{keyword}", kw),
            "default_questions": [q.replace("{keyword}", kw) for q in tpl["default_questions"]],
            "plan_skeleton": subs, "evidence_checklist": tpl["evidence_checklist"]}

def _report_sections(result):
    """报告公共数据组装（Markdown/HTML/PDF 共用，保证三格式口径一致）。"""
    chain = result.get("evidence_chain") or build_evidence_chain(
        result.get("claims", []), result.get("evidence", []),
        result.get("conclusion", ""), result.get("confidence"))
    chart = result.get("sensitivity_chart")
    if chart is None:
        chart = build_sensitivity_chart(result.get("candidate"), result.get("risk"), result.get("confidence"))
    return chain, chart

def build_report_markdown(result):
    chain, chart = _report_sections(result)
    conf = result.get("confidence") or {}
    lines = [f"# 深度分析报告：{result.get('question', '')}", "",
             f"- 分析 ID：{result.get('id', '')}｜市场：{result.get('market', '')}｜轮次：{result.get('rounds', 0)}",
             f"- 生成时间：{result.get('created_at', '')}｜数据状态：{result.get('data_status', '')}"
             + ("（演示回退，结论须谨慎引用）" if result.get("fallback_demo") else ""),
             f"- 关键词：{result.get('keyword', '')}" + (f"｜模板：{result['template_id']}" if result.get("template_id") else ""), "",
             "## 结论", "", result.get("conclusion", "（无结论）"), "",
             f"置信度：{conf.get('score', '—')}（{conf.get('level', '—')}）｜真实证据占比：{conf.get('real_ratio', '—')}", ""]
    comps = conf.get("components") or {}
    if comps:
        lines += ["### 置信度构成", "", "| 组件 | 值 | 权重 | 说明 |", "|---|---|---|---|"]
        items = comps.items() if isinstance(comps, dict) else [(c.get("key", ""), c) for c in comps]
        for k, c in items:
            lines.append(f"| {k} | {c.get('value', '—')} | {c.get('weight', '—')} | {c.get('detail', c.get('note', ''))} |")
        lines.append("")
    lines += ["## 证据链", "",
              f"断言 {chain['summary']['claim_count']} 条（有引用 {chain['summary']['cited_claim_count']} 条，覆盖 {chain['summary']['coverage']:.0%}）；"
              f"证据 {chain['summary']['evidence_count']} 条，未被引用 {len(chain['summary']['orphan_evidence_ids'])} 条。", ""]
    for c in chain["claims"]:
        lines.append(f"### [{c['agent']}] {c['text']}")
        lines.append(f"- 支撑等级：{c['support_level']}" + ("（推测，无有效引用）" if c["speculated"] else ""))
        for e in c["evidence"]:
            lines.append(f"  - {e['id']}《{e['title']}》来源 {e['source']}/{e['platform']}，工具 {e['tool']}，"
                         f"抓取 {e['fetched_at'] or '—'}，置信贡献 {e['confidence_contribution']:.1%}"
                         + ("（演示）" if e["is_demo"] else ""))
        lines.append("")
    lines += ["## 敏感度分析", ""]
    if chart:
        b = chart["base"]
        lines.append(f"基准：售价 ¥{b['price']}，成本 ¥{b['cost']}，退货率 {b['return_rate']:.0%}，"
                     f"单件利润 ¥{b['unit_profit']}，毛利率 {b['margin_rate']:.1%}，判定 {b['verdict']}；"
                     f"盈亏平衡价 ¥{chart['breakeven_price']}。")
        lines.append(f"判定口径：{chart['verdict_basis']}。{chart['robustness_note']}。")
        lines.append("")
        for key, var in chart["variables"].items():
            lines.append(f"### {var['label']}")
            if var["flip_summary"]:
                lines.append(f"- 翻转结论：{var['flip_summary']}")
            if var["flip_zone"]:
                lines.append(f"- no_go 翻转区：{var['flip_zone']['x_min']} ~ {var['flip_zone']['x_max']}")
            lines += ["| x | 单件利润 | 毛利率 | 判定 | 稳健度 |", "|---|---|---|---|---|"]
            for p in var["points"]:
                lines.append(f"| {p['x']} | {p['unit_profit']} | {p['margin_rate']:.1%} | {p['verdict']} | {p['robustness']} |")
            lines.append("")
    else:
        lines += ["无选品候选，敏感度数据不可得（不编造曲线）。", ""]
    lines += ["## Critic 质疑", ""]
    challenges = (result.get("critic") or {}).get("challenges", [])
    if challenges:
        for ch in challenges:
            lines.append(f"- [{ch.get('severity', '')}/{ch.get('issue_type', '')}] {ch.get('target_claim', '')}："
                         f"{ch.get('detail', '')}" + ("（已解决）" if ch.get("resolved") else "（未解决）"))
            if ch.get("suggested_evidence"):
                lines.append(f"  - 建议补证：{ch['suggested_evidence']}")
    else:
        lines.append("Critic 未提出质疑。")
    lines += ["", "## 下一步行动", ""]
    for i, a in enumerate(result.get("next_actions", []), 1):
        lines.append(f"{i}. {a}")
    lines += ["", "## 数据口径与局限", "",
              f"- 数据状态：{result.get('data_status', '')}" + (f"，真实源错误：{result['real_error']}" if result.get("real_error") else ""),
              f"- 置信贡献口径：{chain['summary']['contribution_basis']}。",
              "- 演示证据带 is_demo 标记，结论引用演示数据时置信度已按规则封顶。"]
    for lim in result.get("limitations", []):
        lines.append(f"- 局限：{lim}")
    lines += ["", "---", "由 CommercePilot 深度分析生成（规则引擎确定性计算，置信度非 LLM 自报）。"]
    return "\n".join(lines)

def build_report_html(result):
    import html as _html
    chain, chart = _report_sections(result)
    conf = result.get("confidence") or {}
    esc = _html.escape
    parts = ["<!DOCTYPE html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">",
             f"<title>深度分析报告：{esc(str(result.get('question', '')))}</title>",
             "<style>body{font-family:'Noto Sans CJK SC','Microsoft YaHei',sans-serif;color:#1a202c;max-width:860px;margin:24px auto;padding:0 16px;line-height:1.7}"
             "h1{font-size:22px}h2{font-size:17px;border-bottom:2px solid #175cd3;padding-bottom:4px;margin-top:28px}h3{font-size:14px}"
             "table{border-collapse:collapse;width:100%;margin:8px 0;font-size:13px}th,td{border:1px solid #d0d5dd;padding:5px 8px;text-align:left}"
             "th{background:#eff4ff}.meta{color:#475467;font-size:13px}.badge{display:inline-block;padding:1px 8px;border-radius:10px;background:#eff4ff;font-size:12px}"
             ".spec{background:#fff4e5}.nogo{color:#b42318;font-weight:600}.go{color:#027a48;font-weight:600}"
             "@media print{body{margin:0;max-width:none}@page{margin:16mm}h2{page-break-after:avoid}table{page-break-inside:avoid}}</style></head><body>",
             f"<h1>深度分析报告：{esc(str(result.get('question', '')))}</h1>",
             f"<p class=\"meta\">分析 ID：{esc(str(result.get('id', '')))}｜市场：{esc(str(result.get('market', '')))}｜"
             f"轮次：{result.get('rounds', 0)}｜生成：{esc(str(result.get('created_at', '')))}｜数据状态：{esc(str(result.get('data_status', '')))}</p>",
             "<h2>结论</h2>", f"<p>{esc(str(result.get('conclusion', '（无结论）')))}</p>",
             f"<p>置信度：<strong>{conf.get('score', '—')}（{esc(str(conf.get('level', '—')))}）</strong>｜真实证据占比：{conf.get('real_ratio', '—')}</p>"]
    comps = conf.get("components") or {}
    if comps:
        items = comps.items() if isinstance(comps, dict) else [(c.get("key", ""), c) for c in comps]
        parts.append("<table><tr><th>置信度组件</th><th>值</th><th>权重</th><th>说明</th></tr>")
        for k, c in items:
            parts.append(f"<tr><td>{esc(str(k))}</td><td>{c.get('value', '—')}</td><td>{c.get('weight', '—')}</td><td>{esc(str(c.get('detail', c.get('note', ''))))}</td></tr>")
        parts.append("</table>")
    parts.append("<h2>证据链</h2>")
    parts.append(f"<p>断言 {chain['summary']['claim_count']} 条（有引用 {chain['summary']['cited_claim_count']} 条，"
                 f"覆盖 {chain['summary']['coverage']:.0%}）；证据 {chain['summary']['evidence_count']} 条，"
                 f"未被引用 {len(chain['summary']['orphan_evidence_ids'])} 条。</p>")
    for c in chain["claims"]:
        parts.append(f"<h3>[{esc(str(c['agent']))}] {esc(str(c['text']))} <span class=\"badge{' spec' if c['speculated'] else ''}\">{c['support_level']}</span></h3>")
        if c["evidence"]:
            parts.append("<table><tr><th>证据</th><th>来源</th><th>工具</th><th>抓取时间</th><th>置信贡献</th></tr>")
            for e in c["evidence"]:
                parts.append(f"<tr><td>{esc(str(e['id']))}《{esc(str(e['title']))}》{'（演示）' if e['is_demo'] else ''}</td>"
                             f"<td>{esc(str(e['source']))}/{esc(str(e['platform']))}</td><td>{esc(str(e['tool']))}</td>"
                             f"<td>{esc(str(e['fetched_at'] or '—'))}</td><td>{e['confidence_contribution']:.1%}</td></tr>")
            parts.append("</table>")
    parts.append("<h2>敏感度分析</h2>")
    if chart:
        b = chart["base"]
        parts.append(f"<p>基准：售价 ¥{b['price']}，成本 ¥{b['cost']}，退货率 {b['return_rate']:.0%}，单件利润 ¥{b['unit_profit']}，"
                     f"毛利率 {b['margin_rate']:.1%}，判定 {b['verdict']}；盈亏平衡价 ¥{chart['breakeven_price']}。</p>")
        parts.append(f"<p class=\"meta\">{esc(chart['verdict_basis'])}。{esc(chart['robustness_note'])}。</p>")
        for var in chart["variables"].values():
            parts.append(f"<h3>{esc(var['label'])}</h3>")
            if var["flip_summary"]:
                parts.append(f"<p>翻转结论：{esc(var['flip_summary'])}</p>")
            parts.append("<table><tr><th>x</th><th>单件利润</th><th>毛利率</th><th>判定</th><th>稳健度</th></tr>")
            for p in var["points"]:
                cls = "nogo" if p["verdict"] == "no_go" else ("go" if p["verdict"] == "go" else "")
                parts.append(f"<tr><td>{p['x']}</td><td>{p['unit_profit']}</td><td>{p['margin_rate']:.1%}</td><td class=\"{cls}\">{p['verdict']}</td><td>{p['robustness']}</td></tr>")
            parts.append("</table>")
    else:
        parts.append("<p>无选品候选，敏感度数据不可得（不编造曲线）。</p>")
    parts.append("<h2>Critic 质疑</h2>")
    challenges = (result.get("critic") or {}).get("challenges", [])
    if challenges:
        parts.append("<ul>")
        for ch in challenges:
            parts.append(f"<li>[{esc(str(ch.get('severity', '')))}/{esc(str(ch.get('issue_type', '')))}] {esc(str(ch.get('target_claim', '')))}："
                         f"{esc(str(ch.get('detail', '')))}{'（已解决）' if ch.get('resolved') else '（未解决）'}</li>")
        parts.append("</ul>")
    else:
        parts.append("<p>Critic 未提出质疑。</p>")
    parts.append("<h2>下一步行动</h2><ol>")
    for a in result.get("next_actions", []):
        parts.append(f"<li>{esc(str(a))}</li>")
    parts.append("</ol><h2>数据口径与局限</h2><ul>")
    parts.append(f"<li>数据状态：{esc(str(result.get('data_status', '')))}</li>")
    parts.append(f"<li>置信贡献口径：{esc(chain['summary']['contribution_basis'])}。</li>")
    for lim in result.get("limitations", []):
        parts.append(f"<li>局限：{esc(str(lim))}</li>")
    parts.append("</ul><hr><p class=\"meta\">由 CommercePilot 深度分析生成（规则引擎确定性计算，置信度非 LLM 自报）。本页为 HTML 打印版，浏览器打印可另存 PDF。</p></body></html>")
    return "".join(parts)

def _char_width(ch, size):
    import unicodedata
    return size if unicodedata.east_asian_width(ch) in ("W", "F") else size * 0.55

def _wrap_line(text, size, max_width):
    lines, cur, w = [], "", 0.0
    for ch in text:
        cw = _char_width(ch, size)
        if w + cw > max_width and cur:
            lines.append(cur); cur, w = "", 0.0
        cur += ch; w += cw
    if cur or not lines:
        lines.append(cur)
    return lines

def build_report_pdf(result):
    """纯 Python 生成的纯文本排版 PDF（PDF 1.4，内置 CJK 字体引用）。

    venv 无 reportlab/weasyprint/fontTools：使用 Type0 CID 字体
    STSong-Light + UniGB-UCS2-H + ToUnicode CMap，不嵌入字体文件；
    文本可提取，结构含 xref/trailer。口径在页脚与报告内明示。
    """
    import zlib
    md = build_report_markdown(result)
    page_w, page_h, margin = 595.28, 841.89, 48.0
    max_w = page_w - 2 * margin
    # Markdown → 纯文本行（去标记，保留层级字号）
    styled = []
    for raw in md.split("\n"):
        line = raw.rstrip()
        if line.startswith("# "):
            styled += [(t, 17.0) for t in _wrap_line(line[2:], 17.0, max_w)]
        elif line.startswith("## "):
            styled += [("", 8.0)] + [(t, 13.5) for t in _wrap_line(line[3:], 13.5, max_w)]
        elif line.startswith("### "):
            styled += [(t, 11.5) for t in _wrap_line(line[4:], 11.5, max_w)]
        elif line.startswith("|---") or line == "---":
            continue
        elif line.startswith("|"):
            cells = [c.strip() for c in line.strip("|").split("|")]
            styled += [(t, 9.0) for t in _wrap_line(" | ".join(cells), 9.0, max_w)]
        else:
            styled += [(t, 10.5) for t in _wrap_line(line, 10.5, max_w)]
    styled += [("", 8.0), ("口径声明：本 PDF 为纯文本排版（内置 CJK 字体引用 STSong-Light，未嵌入字体文件）；"
                           "如需精细排版请使用 HTML 打印版另存 PDF。", 8.5)]
    # 分页
    pages, cur, y = [], [], page_h - margin
    for text, size in styled:
        lh = size * 1.45
        if y - lh < margin + 18:
            pages.append(cur); cur, y = [], page_h - margin
        cur.append((text, size, y)); y -= lh
    if cur:
        pages.append(cur)
    used = sorted({ord(ch) for page in pages for text, _, _ in page for ch in text} |
                  {ord(ch) for ch in "CommercePilot 深度分析报告 第页/纯文本排版"})
    def hex16(s):
        return s.encode("utf-16-be").hex().upper()
    def stream_obj(data: bytes):
        comp = zlib.compress(data)
        return b"<< /Length %d /Filter /FlateDecode >>\nstream\n" % len(comp) + comp + b"\nendstream"
    objects = []  # (body bytes) 1-indexed placeholder
    def add(body):
        objects.append(body if isinstance(body, bytes) else body.encode("utf-8"))
        return len(objects)
    font_desc = add("<< /Type /FontDescriptor /FontName /STSong-Light /Flags 6 "
                    "/FontBBox [0 -200 1000 900] /Ascent 800 /Descent -200 /CapHeight 700 /StemV 80 >>")
    cid_font = add(f"<< /Type /Font /Subtype /CIDFontType0 /BaseFont /STSong-Light "
                   f"/CIDSystemInfo << /Registry (Adobe) /Ordering (GB1) /Supplement 4 >> "
                   f"/FontDescriptor {font_desc} 0 R /DW 1000 >>")
    cmap_lines = ["/CIDInit /ProcSet findresource begin", "12 dict begin", "begincmap",
                  "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def",
                  "/CMapName /Adobe-Identity-UCS def", "/CMapType 2 def",
                  "1 begincodespacerange", "<0000> <FFFF>", "endcodespacerange"]
    for i in range(0, len(used), 100):
        chunk = used[i:i+100]
        cmap_lines.append(f"{len(chunk)} beginbfchar")
        for code in chunk:
            cmap_lines.append(f"<{code:04X}> <{code:04X}>")
        cmap_lines.append("endbfchar")
    cmap_lines += ["endcmap", "CMapName currentdict /CMap defineresource pop", "end", "end"]
    to_unicode = add(stream_obj("\n".join(cmap_lines).encode("ascii")))
    font = add(f"<< /Type /Font /Subtype /Type0 /BaseFont /STSong-Light /Encoding /UniGB-UCS2-H "
               f"/DescendantFonts [{cid_font} 0 R] /ToUnicode {to_unicode} 0 R >>")
    page_ids = []
    for pi, page in enumerate(pages):
        ops = []
        for text, size, yy in page:
            if text:
                ops.append(f"BT /F1 {size:.1f} Tf {margin:.1f} {yy - size:.1f} Td <{hex16(text)}> Tj ET")
        footer = f"CommercePilot 深度分析报告 · 第 {pi+1}/{len(pages)} 页 · 纯文本排版 PDF"
        ops.append(f"BT /F1 8.0 Tf {margin:.1f} {margin - 6:.1f} Td <{hex16(footer)}> Tj ET")
        content = add(stream_obj("\n".join(ops).encode("ascii")))
        page_ids.append(add(f"<< /Type /Page /Parent PLACEHOLDER /MediaBox [0 0 {page_w:.2f} {page_h:.2f}] "
                            f"/Resources << /Font << /F1 {font} 0 R >> >> /Contents {content} 0 R >>"))
    pages_root = add(f"<< /Type /Pages /Kids [{' '.join(f'{p} 0 R' for p in page_ids)}] /Count {len(page_ids)} >>")
    for pid in page_ids:
        objects[pid - 1] = objects[pid - 1].replace(b"PLACEHOLDER", f"{pages_root} 0 R".encode())
    catalog = add(f"<< /Type /Catalog /Pages {pages_root} 0 R >>")
    info = add(f"<< /Title <{hex16('深度分析报告：' + str(result.get('question', '')))}> /Producer (CommercePilot) >>")
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for i, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
    xref_at = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += (f"trailer\n<< /Size {len(objects) + 1} /Root {catalog} 0 R /Info {info} 0 R >>\n"
            f"startxref\n{xref_at}\n%%EOF\n").encode()
    return bytes(out)

def build_analysis_graph(recorder: TraceRecorder, checkpointer=None):
    """分析图构建（D3 定稿补查结论）：本图无 interrupt 节点、原实现
    无独立 checkpointer 注入（g.compile() 无参）——与 team/pipeline
    两图口径不同属实。现统一收敛：checkpointer 显式传入时经共享
    graph_common.make_checkpointer 构造的实例注入；缺省仍无
    checkpointer（无暂停点，不需要图内续跑凭据）。"""
    def plan_node(state):
        t0 = time.time()
        plan = svc.build_plan(state["question"], state.get("market", "both"))
        # 追问复用：追问未给出新品类词时沿用原分析关键词（证据池复用）
        parent_kw = state.get("parent_keyword")
        if parent_kw and parent_kw not in state["question"] and plan["keyword"] not in parent_kw:
            plan["keyword"] = parent_kw
            plan["keyword_reused_from_parent"] = True
        # 模板合并（deep-analysis 变更）：模板子问题前置 + 证据清单
        tpl_applied = apply_template(state.get("template_id"), plan["keyword"],
                                     state.get("market", "both")) if state.get("template_id") else None
        if tpl_applied:
            existing = {s["question"] for s in plan["sub_questions"]}
            plan["sub_questions"] = tpl_applied["plan_skeleton"] + \
                [s for s in plan["sub_questions"] if s["question"] not in
                 {t["question"] for t in tpl_applied["plan_skeleton"]}]
            plan["template_id"] = tpl_applied["template_id"]
            plan["template_name"] = tpl_applied["template_name"]
            plan["evidence_checklist"] = tpl_applied["evidence_checklist"]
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
        # 深度分析增强：结构化证据链 + 三变量敏感度图表（确定性纯函数）
        evidence_chain = build_evidence_chain(state.get("claims", []), ev, conclusion, confidence)
        sensitivity_chart = build_sensitivity_chart(candidate, state.get("risk"), confidence)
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
            "evidence_chain": evidence_chain, "sensitivity_chart": sensitivity_chart,
            "template_id": state.get("template_id"),
            # deep-analysis-chain：旧链路为规则快速路径，明确标注「快速初筛」，
            # 不得冒充六阶段深度链条结论（深度结论仅认 /api/analysis/chain/* 门槛判定）。
            "analysis_mode": "quick_screen", "mode_label": "快速初筛",
            "mode_note": "规则快速路径：同步单轮分析，未经六阶段深度链条（计划确认/逐工具取证/专家并行/Critic 成对质疑/硬门槛）校验，仅供初筛",
            "conclusion": conclusion, "next_actions": next_actions,
            "limitations": [c["detail"] for c in final_challenges],
            "skills": state.get("skills", []),
            "context_info": state.get("context_info", {}),
            "precedents": precedents,
            "created_at": _now(),
        }
        return {"result": result, "confidence": confidence, "sensitivity": sens,
                "precedents": precedents}

    StateGraph, START, END = _lg()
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
    if checkpointer is not None:
        return g.compile(checkpointer=checkpointer)
    return g.compile()

def run_analysis(question: str, market: str = "both", parent: dict = None,
                 analysis_id: str = None, template_id: str = None) -> dict:
    aid = analysis_id or f"ana-{uuid.uuid4().hex[:10]}"
    recorder = TraceRecorder(aid)
    graph = build_analysis_graph(recorder)
    init = {"analysis_id": aid, "question": question, "market": market, "template_id": template_id,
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
