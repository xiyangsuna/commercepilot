"""核心 Agent 分析链条（deep-analysis-chain 变更）：六阶段真实调查链。

understand → plan → gather → experts → critic → synthesize

- 计划先行：make_plan 只跑理解+计划（无副作用），用户确认/编辑
  子问题后 start 以确认计划驱动取证工具调度。
- 取证逐个真实工具调用：selection.analyze / selection_deep 分布 /
  hotspots+watchlist / brands SOV / knowledge.search /
  merchant_config+calc_profit；工具失败记录为缺失证据，不编造。
- 专家：选品/趋势/品牌/客服影响四专家并行；无 LLM key 用确定性
  规则专家（标注口径），有 LLM（桥接/DeepSeek）走 LLMClient 并
  用 guardrails 校验引用，失败降级规则专家并明示。
- Critic：复用 critic.critique + 链条扩展质疑 + selection_deep
  敏感度扰动；质疑与回应成对记录。
- 硬门槛：独立证据来源 <2，或 Critic 未跑完，或带价真实样本
  不足 → 结论「证据不足」（insufficient_evidence）并列缺失项，
  不得给出 go/watch/no_go。
- 阶段落库 analysis_chain_runs / analysis_stages，前端轮询真实
  状态（禁止假进度条）。
"""
import json
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from .. import db
from ..config import llm_config
from ..services import analysis as svc
from ..services import knowledge
from ..services.brands import list_brands
from ..services.hotspots import list_hotspots
from ..services.selection import MIN_PRICED_SAMPLES, analyze as selection_analyze, calc_profit
from ..services.selection_deep import price_distribution, sensitivity_for_candidate
from ..services import merchant_config
from ..services import watchlist as watchlist_svc
from ..sources import evidence_truth as truth
from .critic import critique
from .guardrails import validate_claims

STAGES = [
    ("understand", "任务理解"),
    ("plan", "调查计划"),
    ("gather", "取证"),
    ("experts", "多专家分析"),
    ("critic", "Critic 质疑"),
    ("synthesize", "结论合成"),
]
STAGE_KEYS = [s for s, _ in STAGES]
STAGE_LABELS = dict(STAGES)

# 阶段→执行 Agent（团队中心回放与成本归集口径）
STAGE_AGENTS = {
    "understand": "Supervisor",
    "plan": "Supervisor",
    "gather": "Scout",
    "experts": "Selector/Trend/Brand/Support",
    "critic": "Critic",
    "synthesize": "Reporter",
}

DECISION_RULES = [
    ("price_war", "价格战", ["价格战", "降价", "跟价", "打价格", "低价竞争", "降到多少"]),
    ("competitor_compare", "竞品对比", ["竞品", "对比", "对手", "头部", "集中度", "拆解", "卖点差异"]),
    ("category_entry", "类目进入", ["入场", "晚不晚", "时机", "能不能做", "能做吗", "值得做",
                                    "选品", "可行", "风口", "红海", "蓝海", "还来得及", "有没有市场"]),
]
DECISION_LABELS = {"category_entry": "类目进入", "competitor_compare": "竞品对比",
                   "price_war": "价格战", "general": "通用分析"}
SCENE_BY_DECISION = {"category_entry": "selection", "competitor_compare": "selection",
                     "price_war": "pricing", "general": "general"}

TOOL_CATALOG = {
    "selection.analyze": "选品数据（真实商品搜索+候选评分）",
    "selection_deep.price_distribution": "价格分布与空白带",
    "domestic_price.search": "国内商品价格搜索（回退链）",
    "hotspots.list_hotspots": "热点池匹配",
    "watchlist.rank_hotspots": "商家 watchlist 热点排序",
    "brands.list_brands": "品牌 SOV/情绪（种子口径明示）",
    "analysis.competitor_breakdown": "竞品拆解（价格带/集中度/卖点/VOC）",
    "knowledge.search": "知识库 playbook 检索",
    "merchant_config.calc_profit": "商家成本配置+利润测算",
    "analysis.risk_analysis": "风险分析（价格战/季节性/退货）",
    "analysis.trend_lifecycle": "趋势生命周期推断",
}
TOOLS_BY_EVIDENCE_KIND = {
    "product": ["selection.analyze"],
    "price": ["selection.analyze", "selection_deep.price_distribution"],
    "hotspot": ["hotspots.list_hotspots", "watchlist.rank_hotspots"],
    "trend": ["hotspots.list_hotspots", "analysis.trend_lifecycle"],
    "brand": ["brands.list_brands", "analysis.competitor_breakdown"],
    "playbook": ["knowledge.search"],
    "profit": ["merchant_config.calc_profit"],
    "risk": ["analysis.risk_analysis", "knowledge.search"],
    "support": ["analysis.risk_analysis", "knowledge.search"],
    "demand": ["selection.analyze"],
    "review": ["analysis.competitor_breakdown"],
}
EVIDENCE_NEEDED_BY_KIND = {
    "product": "真实商品样本（标题/价格/店铺/平台）",
    "price": "带价样本价格带统计（中位/P25/P75）",
    "hotspot": "类目相关热点（速度/佐证分/来源数）",
    "trend": "趋势阶段推断（热点速度与佐证）",
    "brand": "品牌 SOV 与店铺集中度",
    "playbook": "知识库经验条目（入场/定价/合规）",
    "profit": "成本测算（拿货价/费率/单件利润/回本）",
    "risk": "风险信号（价格战密度/季节性/退货率）",
    "support": "客服影响（退货/VOC 痛点/售后压力）",
    "demand": "需求信号（内容热度，非销量）",
    "review": "评价痛点（VOC 聚类，不可得时明示）",
}


def _now():
    return datetime.now(timezone.utc).isoformat()


def _jsonable(obj):
    return json.loads(json.dumps(obj, ensure_ascii=False, default=str))


# ---------------------------------------------------------------- 落库
def ensure_chain_schema():
    c = db.conn()
    c.execute("""
    CREATE TABLE IF NOT EXISTS analysis_chain_runs(
        id TEXT PRIMARY KEY, question TEXT, market TEXT, budget_cny REAL,
        status TEXT, decision_type TEXT, keyword TEXT,
        plan_json TEXT, conclusion_json TEXT,
        created_at TEXT, updated_at TEXT, finished_at TEXT)""")
    c.execute("""
    CREATE TABLE IF NOT EXISTS analysis_stages(
        id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, stage TEXT,
        seq INTEGER, status TEXT, started_at TEXT, finished_at TEXT,
        duration_ms INTEGER, input_json TEXT, output_json TEXT,
        evidence_refs_json TEXT, error TEXT, UNIQUE(run_id, stage))""")
    c.commit()
    c.close()


def _stage_write(run_id, stage, **kw):
    ensure_chain_schema()
    c = db.conn()
    sets, vals = [], []
    for k, v in kw.items():
        sets.append(f"{k}=?")
        vals.append(v)
    vals += [run_id, stage]
    c.execute(f"UPDATE analysis_stages SET {', '.join(sets)} WHERE run_id=? AND stage=?", vals)
    c.commit()
    c.close()


def _run_write(run_id, **kw):
    ensure_chain_schema()
    c = db.conn()
    sets, vals = [], []
    for k, v in kw.items():
        sets.append(f"{k}=?")
        vals.append(v)
    vals.append(run_id)
    c.execute(f"UPDATE analysis_chain_runs SET {', '.join(sets)} WHERE id=?", vals)
    c.commit()
    c.close()


def create_run(question, market="both", budget_cny=10000, sub_questions=None,
               decision_type=None):
    """落 run + 六阶段 pending 记录，返回 run_id（不执行）。"""
    ensure_chain_schema()
    run_id = f"chain-{uuid.uuid4().hex[:12]}"
    understanding = understand(question, market, budget_cny)
    if decision_type in DECISION_LABELS:
        understanding["decision_type"] = decision_type
        understanding["decision_label"] = DECISION_LABELS[decision_type]
    plan = build_chain_plan(understanding, question, market, budget_cny)
    if sub_questions is not None:
        plan["sub_questions"] = normalize_sub_questions(sub_questions)
        plan["confirmed_by_user"] = True
    now = _now()
    c = db.conn()
    c.execute(
        "INSERT INTO analysis_chain_runs(id,question,market,budget_cny,status,"
        "decision_type,keyword,plan_json,conclusion_json,created_at,updated_at,"
        "finished_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        (run_id, question, market, float(budget_cny or 10000), "running",
         understanding["decision_type"], understanding["keyword"],
         json.dumps(_jsonable(plan), ensure_ascii=False), None, now, now, None))
    for i, (stage, _label) in enumerate(STAGES):
        c.execute(
            "INSERT INTO analysis_stages(run_id,stage,seq,status,started_at,"
            "finished_at,duration_ms,input_json,output_json,evidence_refs_json,"
            "error) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (run_id, stage, i + 1, "pending", None, None, None, None, None, None, None))
    c.commit()
    c.close()
    return run_id


def get_run(run_id):
    ensure_chain_schema()
    c = db.conn()
    row = c.execute("SELECT * FROM analysis_chain_runs WHERE id=?", (run_id,)).fetchone()
    if not row:
        c.close()
        return None
    srows = c.execute(
        "SELECT * FROM analysis_stages WHERE run_id=? ORDER BY seq", (run_id,)).fetchall()
    c.close()

    def _load(v):
        try:
            return json.loads(v) if v else None
        except Exception:
            return None

    stages = []
    outputs = {}
    for r in srows:
        out = _load(r["output_json"])
        outputs[r["stage"]] = out
        stages.append({
            "stage": r["stage"], "label": STAGE_LABELS.get(r["stage"], r["stage"]),
            "agent": STAGE_AGENTS.get(r["stage"], "Supervisor"),
            "tool_calls": (out or {}).get("tool_calls") or [],
            "seq": r["seq"], "status": r["status"],
            "started_at": r["started_at"], "finished_at": r["finished_at"],
            "duration_ms": r["duration_ms"],
            "input": _load(r["input_json"]), "output": out,
            "evidence_refs": _load(r["evidence_refs_json"]) or [],
            "error": r["error"],
        })
    gather = outputs.get("gather") or {}
    experts = outputs.get("experts") or {}
    critic = outputs.get("critic") or {}
    conclusion = _load(row["conclusion_json"])
    return {
        "run_id": row["id"], "question": row["question"], "market": row["market"],
        "budget_cny": row["budget_cny"], "status": row["status"],
        "decision_type": row["decision_type"], "keyword": row["keyword"],
        "created_at": row["created_at"], "updated_at": row["updated_at"],
        "finished_at": row["finished_at"],
        "understanding": outputs.get("understand"),
        "plan": _load(row["plan_json"]),
        "stages": stages,
        "evidence": gather.get("evidence", []),
        "tool_calls": gather.get("tool_calls", []),
        "findings": experts.get("findings", []),
        "critic_pairs": critic.get("pairs", []),
        "sensitivity": critic.get("sensitivity"),
        "conclusion": conclusion,
    }


def list_runs(limit=20):
    ensure_chain_schema()
    c = db.conn()
    rows = c.execute(
        "SELECT id,question,market,budget_cny,status,decision_type,keyword,"
        "conclusion_json,created_at,finished_at FROM analysis_chain_runs "
        "ORDER BY created_at DESC LIMIT ?", (int(limit),)).fetchall()
    c.close()
    out = []
    for r in rows:
        concl = None
        try:
            concl = json.loads(r["conclusion_json"]) if r["conclusion_json"] else None
        except Exception:
            concl = None
        out.append({
            "run_id": r["id"], "question": r["question"], "market": r["market"],
            "budget_cny": r["budget_cny"], "status": r["status"],
            "decision_type": r["decision_type"], "keyword": r["keyword"],
            "verdict": (concl or {}).get("verdict"),
            "verdict_label": (concl or {}).get("verdict_label"),
            "created_at": r["created_at"], "finished_at": r["finished_at"],
        })
    return {"runs": out, "total": len(out)}


# ---------------------------------------------------------------- 阶段1 理解
def understand(question, market="both", budget_cny=10000):
    question = (question or "").strip()
    decision_type, matched = "general", []
    for code, _label, kws in DECISION_RULES:
        hits = [k for k in kws if k in question]
        if hits:
            decision_type, matched = code, hits
            break
    legacy = svc.detect_analysis_type(question)
    keyword = svc.extract_keyword(question)
    missing = []
    if not any(k in question for k in ("预算", "元", "万", "￥", "¥")):
        missing.append({"item": f"预算未明确，默认 ¥{int(budget_cny or 10000)}（可在启动时改）",
                        "impact": "影响回本单数与备货规模判断"})
    if market == "both":
        missing.append({"item": "目标市场未锁定（国内/跨境）",
                        "impact": "价格带与热点按双市场口径汇总，跨境真实源覆盖有限"})
    if not any(k in question for k in ("淘宝", "天猫", "拼多多", "小红书", "抖音", "京东", "亚马逊", "TikTok", "tiktok")):
        missing.append({"item": "目标平台未指定",
                        "impact": "价格带为跨平台样本，平台费率按商家配置默认口径"})
    if not any(k in question for k in ("拿货", "成本", "供货", "进货")):
        missing.append({"item": "自有拿货价未提供",
                        "impact": "利润测算依赖商家成本配置，缺失时标注默认参数待确认"})
    if not any(k in question for k in ("月", "季", "年内", "年底", "大促", "双11", "618")):
        missing.append({"item": "决策时间窗口未指定",
                        "impact": "季节性只做类目词规则标记，不做时点预测"})
    restated = (f"经营决策：{DECISION_LABELS[decision_type]}——「{keyword}」"
                f"（市场：{market}，预算：¥{int(budget_cny or 10000)}）。"
                f"原问题：{question}")
    return {
        "question": question, "restated": restated, "keyword": keyword,
        "decision_type": decision_type, "decision_label": DECISION_LABELS[decision_type],
        "matched_keywords": matched,
        "legacy_analysis_type": legacy["type"], "legacy_label": legacy["label"],
        "market": market, "budget_cny": float(budget_cny or 10000),
        "missing_info": missing,
        "assumptions": ["售价口径为终端零售价（真实样本价格带中位）",
                        "退货率为类目经验估计值（非实测），敏感度中扰动验证"],
    }


# ---------------------------------------------------------------- 阶段2 计划
def _enrich_sub_question(idx, sq):
    kinds = sq.get("evidence_types") or sq.get("evidence_kinds") or []
    tools = []
    for k in kinds:
        for t in TOOLS_BY_EVIDENCE_KIND.get(k, []):
            if t not in tools:
                tools.append(t)
    if not tools:
        tools = ["selection.analyze"]
    needed = [EVIDENCE_NEEDED_BY_KIND[k] for k in kinds if k in EVIDENCE_NEEDED_BY_KIND] \
        or ["真实商品样本（标题/价格/店铺/平台）"]
    std = sq.get("evidence_standard") or {}
    return {
        "id": sq.get("id") or f"sq-{idx + 1}",
        "question": sq.get("question", ""),
        "evidence_needed": needed,
        "evidence_types": kinds,
        "tools": [{"name": t, "description": TOOL_CATALOG.get(t, t)} for t in tools],
        "evidence_standard": {
            "min_real_samples": std.get("min_real_products", svc.MIN_REAL_PRODUCTS if "product" in kinds else 0),
            "min_independent_sources": std.get("min_sources", svc.MIN_SOURCES),
        },
        "rationale": sq.get("sources") or "支撑该子问题的证据来源与标准",
    }


def build_chain_plan(understanding, question, market="both", budget_cny=10000):
    base = svc.build_plan(question, market)
    subs = list(base["sub_questions"])
    seen = {s["question"] for s in subs}
    # 决策模板骨架补强（与 analysis_graph 模板一致，不重复引入）
    from .analysis_graph import apply_template
    tpl_id = {"category_entry": "category_entry", "competitor_compare": "competitor_compare",
              "price_war": "price_war"}.get(understanding["decision_type"])
    checklist = []
    if tpl_id:
        applied = apply_template(tpl_id, understanding["keyword"], market)
        if applied:
            checklist = applied["evidence_checklist"]
            seen_kinds = {tuple(sorted(s.get("evidence_types") or [])) for s in subs}
            for s in applied["plan_skeleton"]:
                kinds_key = tuple(sorted(s.get("evidence_types") or []))
                # 与基线子问题证据面完全相同的模板子问题不重复加入（避免计划膨胀）
                if s["question"] not in seen and kinds_key not in seen_kinds:
                    subs.append(s)
                    seen.add(s["question"])
                    seen_kinds.add(kinds_key)
    enriched = [_enrich_sub_question(i, s) for i, s in enumerate(subs)]
    # 客服影响子问题（四专家之一需要对应取证面）
    enriched.append(_enrich_sub_question(len(enriched), {
        "id": "sq-support", "question": "入场后客服/售后压力如何（退货、差评痛点、咨询量）？",
        "evidence_types": ["support", "review"],
        "sources": "退货率规则估计+VOC+知识库售后条目"}))
    return {
        "decision_type": understanding["decision_type"],
        "decision_label": understanding["decision_label"],
        "keyword": understanding["keyword"], "market": market,
        "budget_cny": float(budget_cny or 10000),
        "sub_questions": enriched,
        "evidence_checklist": checklist,
        "evidence_standards": base["evidence_standards"],
        "stop_conditions": base["stop_conditions"],
        "confirmed_by_user": False,
        "editable_note": "计划可编辑：增删改子问题后确认执行；取证只调用确认计划引用的工具",
    }


def normalize_sub_questions(raw):
    """用户确认计划归一化：保留文本/工具，补齐 id/证据需求/标准。"""
    out = []
    for i, s in enumerate(raw or []):
        if isinstance(s, str):
            s = {"question": s}
        q = (s.get("question") or "").strip()
        if not q:
            continue
        kinds = s.get("evidence_types") or s.get("evidence_kinds") or []
        tools_raw = s.get("tools") or []
        tool_names = [t.get("name") if isinstance(t, dict) else t for t in tools_raw]
        tool_names = [t for t in tool_names if t in TOOL_CATALOG]
        enriched = _enrich_sub_question(i, {**s, "question": q, "evidence_types": kinds})
        if tool_names:
            enriched["tools"] = [{"name": t, "description": TOOL_CATALOG.get(t, t)} for t in tool_names]
        if s.get("evidence_needed"):
            enriched["evidence_needed"] = list(s["evidence_needed"])
        if s.get("id"):
            enriched["id"] = s["id"]
        out.append(enriched)
    return out


def make_plan(question, market="both", budget_cny=10000):
    understanding = understand(question, market, budget_cny)
    plan = build_chain_plan(understanding, question, market, budget_cny)
    return {"understanding": understanding, "plan": plan}


# ---------------------------------------------------------------- 阶段3 取证
def _match_hotspots(keyword):
    items = list_hotspots("all", 1, 50)["items"]
    matched = [h for h in items if keyword in h["topic"]
               or any(k in h["topic"] for k in keyword.split() if k)]
    if not matched:
        from ..seed import KEYWORD_MAP
        cats = []
        for kw, cs in KEYWORD_MAP.items():
            if kw in keyword:
                cats.extend(cs)
        matched = [h for h in items if h["category"] in cats]
    return matched[:5]


def _ev(idx, kind, title, source, platform="", url="", fetched_at=None,
        is_demo=False, sample_count=None, key_numbers=None, tool="",
        sub_question_ids=None, detail=None, independent=True,
        truth_tier=None, provenance=None):
    # 后端单一事实源：证据卡中文标签由 knowledge.label_evidence 产出（deep2-rag）。
    # 真实性等级（truth_tier）与溯源（来源+时间+哈希）由 evidence_truth
    # 统一标注：网页抽取证据为 web_extracted，结论层硬门据此拦截单源 go。
    from ..services import knowledge as _knowledge
    ev = truth.annotate_evidence({
        "id": f"ev-chain-{idx}", "kind": kind, "title": title, "source": source,
        "platform": platform, "url": url, "fetched_at": fetched_at or _now(),
        "is_demo": bool(is_demo), "sample_count": sample_count,
        "key_numbers": key_numbers or {}, "tool": tool,
        "sub_question_ids": sub_question_ids or [],
        "detail": detail or {}, "independent": bool(independent),
    }, truth_tier=truth_tier, provenance=provenance)
    return _knowledge.label_evidence(ev)


def gather(plan, understanding):
    keyword = understanding["keyword"]
    market = understanding["market"]
    budget = understanding["budget_cny"]
    subs = plan.get("sub_questions") or []
    tool_to_subs = {}
    for s in subs:
        for t in s.get("tools") or []:
            name = t.get("name") if isinstance(t, dict) else t
            tool_to_subs.setdefault(name, []).append(s["id"])
    requested = set(tool_to_subs)

    evidence, tool_calls, missing_evidence = [], [], []
    ctx = {"keyword": keyword, "market": market, "budget_cny": budget}
    seq = [0]

    def next_idx():
        seq[0] += 1
        return seq[0]

    def run_tool(name, fn):
        t0 = time.time()
        started = _now()
        try:
            value = fn()
            tool_calls.append({"tool": name, "status": "ok", "started_at": started,
                               "duration_ms": int((time.time() - t0) * 1000),
                               "sub_question_ids": tool_to_subs.get(name, [])})
            return value
        except Exception as e:  # 工具失败记录为缺失证据，不编造
            tool_calls.append({"tool": name, "status": "failed", "started_at": started,
                               "duration_ms": int((time.time() - t0) * 1000),
                               "error": f"{type(e).__name__}: {str(e)[:200]}",
                               "sub_question_ids": tool_to_subs.get(name, [])})
            missing_evidence.append({"tool": name, "reason": f"工具执行失败：{type(e).__name__}: {str(e)[:160]}"})
            return None

    # --- 商品数据：selection.analyze 优先，否则回退链直取 ---
    products, candidate, sel = [], None, None
    needs_products = bool(requested & {"selection.analyze", "selection_deep.price_distribution",
                                       "analysis.competitor_breakdown", "analysis.risk_analysis",
                                       "merchant_config.calc_profit", "domestic_price.search"})
    if "selection.analyze" in requested:
        sel = run_tool("selection.analyze",
                       lambda: selection_analyze(keyword, market, budget, use_real=True))
        if sel:
            products = sel.get("real_products") or []
            cands = sel.get("candidates") or []
            candidate = cands[0] if cands else None
            ctx["data_status"] = sel.get("data_status")
            ctx["real_error"] = sel.get("real_error")
            ctx["selection_missing"] = sel.get("missing_items") or []
            band = sel.get("price_band")
            if band:
                evidence.append(_ev(
                    next_idx(), "price", f"真实价格带（{keyword}）",
                    (candidate or {}).get("provenance", {}).get("source") or "real",
                    platform=",".join(sorted({p.get("platform") for p in products if p.get("platform")})),
                    sample_count=band.get("count"),
                    key_numbers={"median": band.get("median"), "p25": band.get("p25"),
                                 "p75": band.get("p75"), "min": band.get("min"), "max": band.get("max")},
                    tool="selection.analyze",
                    sub_question_ids=tool_to_subs.get("selection.analyze", []),
                    detail={"price_band": band, "data_status": sel.get("data_status"),
                            "data_notes": sel.get("data_notes", [])}, independent=False))
            if candidate:
                evidence.append(_ev(
                    next_idx(), "selection", f"选品候选「{candidate.get('name')}」",
                    (candidate.get("provenance") or {}).get("source") or "real",
                    sample_count=candidate.get("sample_count"),
                    key_numbers={"total_score": candidate.get("total_score"),
                                 "verdict": candidate.get("verdict"),
                                 "margin_rate": (candidate.get("profit") or {}).get("margin_rate"),
                                 "unit_profit": (candidate.get("profit") or {}).get("unit_profit"),
                                 "priced_count": candidate.get("priced_count")},
                    tool="selection.analyze",
                    sub_question_ids=tool_to_subs.get("selection.analyze", []),
                    detail={"candidate": {k: candidate.get(k) for k in
                            ("id", "name", "price_cny", "cost_cny", "scores", "total_score",
                             "verdict", "verdict_reason", "provenance", "missing_signals")}},
                    independent=False))
    elif needs_products:
        from ..sources import domestic_price
        res = run_tool("domestic_price.search",
                       lambda: domestic_price.search_with_fallback(keyword, platform=None, limit=50))
        if res:
            products = res.get("items") or []
            ctx["data_status"] = res.get("data_status")
            ctx["real_error"] = res.get("error")

    for p in products[:30]:
        ext = p.get("extraction") or {}
        evidence.append(_ev(
            next_idx(), "product", p.get("title", ""), p.get("source") or "real",
            platform=p.get("platform", ""), url=p.get("url", ""),
            fetched_at=p.get("fetched_at"), is_demo=bool(p.get("is_demo")),
            sample_count=1,
            key_numbers={"price_cny": p.get("price_cny"), "sales": p.get("sales"),
                         "shop": p.get("shop")},
            tool="selection.analyze" if sel else "domestic_price.search",
            sub_question_ids=tool_to_subs.get("selection.analyze", []),
            detail={"price_note": p.get("price_note")}, independent=True,
            truth_tier=truth.tier_for_product(p),
            provenance={"source_url": ext.get("source_url") or p.get("url", ""),
                        "fetched_at": p.get("fetched_at"),
                        "content_hash": ext.get("content_hash") or p.get("content_hash", ""),
                        "extraction_method": ext.get("extraction_method", ""),
                        "extraction_confidence": ext.get("extraction_confidence")}))

    priced = [p for p in products if p.get("price_cny")]
    ctx["priced_count"] = len(priced)
    ctx["product_count"] = len(products)
    ctx["platforms"] = sorted({p.get("platform") for p in products if p.get("platform")})
    ctx["distinct_shops"] = len({p.get("shop") for p in products if p.get("shop")})
    ctx["candidate"] = candidate
    if needs_products and not products:
        missing_evidence.append({"tool": "selection.analyze",
                                 "reason": f"真实商品样本为 0（data_status={ctx.get('data_status')}，{ctx.get('real_error') or '真实源未返回'}）"})
    elif needs_products and not priced:
        missing_evidence.append({"tool": "selection.analyze",
                                 "reason": f"商品样本 {len(products)} 条但带价样本为 0，价格结论证据不足"})

    # --- 价格分布 ---
    distribution = None
    if "selection_deep.price_distribution" in requested:
        distribution = run_tool("selection_deep.price_distribution",
                                lambda: price_distribution(products))
        if distribution:
            basis = distribution.get("basis") or {}
            evidence.append(_ev(
                next_idx(), "distribution", "竞品价格分布与空白带",
                (candidate or {}).get("provenance", {}).get("source") or "real",
                sample_count=basis.get("priced_count"),
                key_numbers={"status": distribution.get("status"),
                             "priced_count": basis.get("priced_count"),
                             "blank_bands": len(distribution.get("blank_bands") or []),
                             "sparse_bands": len(distribution.get("sparse_bands") or [])},
                tool="selection_deep.price_distribution",
                sub_question_ids=tool_to_subs.get("selection_deep.price_distribution", []),
                detail={"summary_lines": distribution.get("summary_lines", []),
                        "insufficient_note": distribution.get("insufficient_note"),
                        "buckets": distribution.get("buckets", [])[:10]},
                independent=False))
    ctx["distribution"] = distribution

    # --- 竞品拆解 ---
    breakdown = None
    if "analysis.competitor_breakdown" in requested:
        breakdown = run_tool("analysis.competitor_breakdown",
                             lambda: svc.competitor_breakdown(products, []))
        if breakdown:
            conc = breakdown.get("concentration") or {}
            evidence.append(_ev(
                next_idx(), "breakdown", "竞品拆解（集中度/卖点/VOC）",
                (candidate or {}).get("provenance", {}).get("source") or "real",
                sample_count=breakdown.get("sample_count"),
                key_numbers={"top3_share": conc.get("top3_share"),
                             "concentration_basis": conc.get("basis"),
                             "distinct_shops": breakdown.get("distinct_shops"),
                             "voc_status": (breakdown.get("voc") or {}).get("status")},
                tool="analysis.competitor_breakdown",
                sub_question_ids=tool_to_subs.get("analysis.competitor_breakdown", []),
                detail={"selling_points": breakdown.get("selling_points", [])[:8],
                        "histogram": breakdown.get("histogram", []),
                        "voc": breakdown.get("voc")}, independent=False))
    ctx["breakdown"] = breakdown

    # --- 热点 + watchlist ---
    hotspots = []
    if "hotspots.list_hotspots" in requested:
        hotspots = run_tool("hotspots.list_hotspots", lambda: _match_hotspots(keyword)) or []
    ranked = None
    if "watchlist.rank_hotspots" in requested:
        def _rank():
            items = hotspots or _match_hotspots(keyword)
            return watchlist_svc.rank_hotspots(items, limit=5)
        ranked = run_tool("watchlist.rank_hotspots", _rank)
        if ranked and ranked.get("items"):
            hotspots = ranked["items"]
    for h in hotspots[:5]:
        srcs = {e.get("source") for e in (h.get("evidence") or []) if e.get("source")}
        evidence.append(_ev(
            next_idx(), "hotspot", h.get("topic", ""),
            ",".join(sorted(srcs)) or "热点池", platform=h.get("market", ""),
            url=(h["evidence"][0].get("url") if h.get("evidence") else ""),
            is_demo=bool(h.get("is_demo", True)), sample_count=h.get("source_count"),
            key_numbers={"velocity": h.get("velocity"), "heat": h.get("heat"),
                         "corroboration_score": h.get("corroboration_score"),
                         "watchlist_matched": bool((h.get("watchlist_match") or {}).get("matched"))},
            tool="watchlist.rank_hotspots" if ranked else "hotspots.list_hotspots",
            sub_question_ids=(tool_to_subs.get("hotspots.list_hotspots", [])
                              + tool_to_subs.get("watchlist.rank_hotspots", [])),
            detail={"category": h.get("category"), "baseline_missing": h.get("baseline_missing"),
                    "sources": sorted(srcs)}, independent=not h.get("is_demo", True)))
    ctx["hotspots"] = hotspots
    ctx["watchlist_configured"] = bool(ranked and ranked.get("watchlist_configured"))

    trend = None
    if "analysis.trend_lifecycle" in requested:
        trend = run_tool("analysis.trend_lifecycle", lambda: svc.trend_lifecycle(hotspots))
    ctx["trend"] = trend

    # --- 品牌 SOV ---
    brands = []
    if "brands.list_brands" in requested:
        def _brands():
            items = list_brands("all")["items"]
            rel = [b for b in items if keyword in (b.get("category") or "")
                   or any(k in (b.get("category") or "") for k in keyword.split() if k)
                   or keyword in (b.get("name") or "")]
            return (rel or items)[:5]
        brands = run_tool("brands.list_brands", _brands) or []
        if brands:
            evidence.append(_ev(
                next_idx(), "brand", "品牌 SOV（类目相关品牌）", "brand_seed",
                sample_count=len(brands),
                key_numbers={"top_brand": brands[0].get("name"),
                             "top_sov": brands[0].get("sov"),
                             "brand_count": len(brands)},
                tool="brands.list_brands",
                sub_question_ids=tool_to_subs.get("brands.list_brands", []),
                detail={"brands": [{"name": b.get("name"), "sov": b.get("sov"),
                                    "volume": b.get("volume"),
                                    "sentiment": b.get("sentiment"),
                                    "price_band": b.get("price_band")} for b in brands],
                        "caliber_note": "品牌 SOV 来自种子品牌库（演示口径），仅作结构参考，不计入独立来源门槛"},
                is_demo=True, independent=False))
    ctx["brands"] = brands

    # --- 知识库 playbook ---
    playbooks = []
    if "knowledge.search" in requested:
        scene = SCENE_BY_DECISION.get(understanding["decision_type"], "general")

        def _kb():
            hits = knowledge.search(q=keyword, scene=scene, market=market, limit=5)
            if not hits:
                hits = knowledge.search(q=keyword, market=market, limit=5)
            if not hits:
                hits = knowledge.search(scene=scene, market=market, limit=3)
            return hits
        playbooks = run_tool("knowledge.search", _kb) or []
        for pb in playbooks[:5]:
            base = knowledge.playbook_to_evidence(pb)
            evidence.append(_ev(
                next_idx(), "playbook", base["title"], base["source"],
                platform="knowledge", url=base.get("url", ""),
                fetched_at=base.get("fetched_at"), is_demo=False,
                sample_count=1,
                key_numbers={"scene": pb.get("scene"), "steps": len(pb.get("steps") or [])},
                tool="knowledge.search",
                sub_question_ids=tool_to_subs.get("knowledge.search", []),
                detail={"steps": (pb.get("steps") or [])[:3], "playbook_id": pb.get("id")},
                independent=True))
        if not playbooks:
            missing_evidence.append({"tool": "knowledge.search",
                                     "reason": "知识库无相关 playbook 命中"})
    ctx["playbooks"] = playbooks

    # --- 风险 ---
    risk = None
    if "analysis.risk_analysis" in requested:
        risk = run_tool("analysis.risk_analysis",
                        lambda: svc.risk_analysis(products, breakdown or {}, keyword, playbooks))
        if risk:
            evidence.append(_ev(
                next_idx(), "risk", "风险信号（价格战/季节性/退货）",
                (candidate or {}).get("provenance", {}).get("source") or "rule",
                sample_count=len(priced),
                key_numbers={"price_war_level": (risk.get("price_war") or {}).get("level"),
                             "low_price_density": (risk.get("price_war") or {}).get("low_price_density"),
                             "return_rate_est": (risk.get("return_risk") or {}).get("estimated_rate"),
                             "seasonality": (risk.get("seasonality") or {}).get("label")},
                tool="analysis.risk_analysis",
                sub_question_ids=tool_to_subs.get("analysis.risk_analysis", []),
                detail={"risk": risk}, independent=False))
    ctx["risk"] = risk

    # --- 成本测算 ---
    cost_calc = None
    if "merchant_config.calc_profit" in requested:
        def _cost():
            band = (sel or {}).get("price_band") or (breakdown or {}).get("price_band")
            price = float(band["median"]) if band and band.get("median") else (
                float(candidate["price_cny"]) if candidate and candidate.get("price_cny") else None)
            res = merchant_config.resolve("", keyword, (candidate or {}).get("name", ""))
            cfg = res.get("config")
            cost = (cfg or {}).get("purchase_cost_cny")
            cost_basis = "merchant_config" if cost is not None else None
            if cost is None and candidate and candidate.get("cost_cny") is not None:
                cost = float(candidate["cost_cny"])
                cost_basis = (candidate.get("provenance") or {}).get("cost_basis") or "candidate"
            missing_fields = list(res.get("missing_fields") or [])
            out = {"price_cny": price, "cost_cny": cost, "cost_basis": cost_basis,
                   "matched_by": res.get("matched_by"), "missing_fields": missing_fields,
                   "config_id": (cfg or {}).get("id"), "profit": None,
                   "assumptions_missing": []}
            if price is None:
                out["assumptions_missing"].append("售价（无真实价格带中位）")
                return out
            if cost is None:
                out["assumptions_missing"].append("拿货价")
                return out
            shipping = merchant_config.shipping_for(cfg, price)
            rates, rate_missing = {}, []
            for f in merchant_config.RATE_FIELDS:
                v = (cfg or {}).get(f)
                if v is None:
                    rates[f] = 0.0
                    rate_missing.append(merchant_config.FIELD_LABELS[f])
                else:
                    rates[f] = float(v)
            if shipping is None:
                shipping = round(price * 0.06, 2)
                rate_missing.append("运费（按售价6%估算）")
            profit = calc_profit(price, float(cost), shipping, rates["platform_fee_rate"],
                                 rates["ad_rate"], rates["return_rate"],
                                 rates["return_loss_rate"], budget)
            out["profit"] = {"unit_profit": profit["unit_profit"],
                             "margin_rate": profit["margin_rate"],
                             "breakeven_units": profit["breakeven_units"]}
            out["shipping_cny"] = shipping
            out["rates"] = rates
            out["assumptions_missing"] = rate_missing
            return out
        cost_calc = run_tool("merchant_config.calc_profit", _cost)
        if cost_calc:
            evidence.append(_ev(
                next_idx(), "cost", "成本测算（商家配置+利润模型）", "merchant_config",
                sample_count=len(priced),
                key_numbers={"price_cny": cost_calc.get("price_cny"),
                             "cost_cny": cost_calc.get("cost_cny"),
                             "unit_profit": (cost_calc.get("profit") or {}).get("unit_profit"),
                             "margin_rate": (cost_calc.get("profit") or {}).get("margin_rate"),
                             "cost_basis": cost_calc.get("cost_basis")},
                tool="merchant_config.calc_profit",
                sub_question_ids=tool_to_subs.get("merchant_config.calc_profit", []),
                detail={"cost_calc": cost_calc,
                        "caliber_note": "费率缺失项按 0 计算并逐项列入 assumptions_missing，不冒充真实费率"},
                independent=False))
            if cost_calc.get("assumptions_missing"):
                missing_evidence.append({"tool": "merchant_config.calc_profit",
                                         "reason": "成本测算假设缺失：" + "、".join(cost_calc["assumptions_missing"])})
    ctx["cost_calc"] = cost_calc

    independent_sources = sorted({e["source"] for e in evidence
                                  if e.get("independent") and not e.get("is_demo") and e.get("source")})
    ctx["independent_sources"] = independent_sources
    ctx["independent_source_count"] = len(independent_sources)
    # 真实性汇总：已核验独立源（API 直连等）与网页抽取源分开计数，
    # 供 Critic/结论硬门判定抽取证据是否已有交叉核验。
    _tsum = truth.summarize(evidence)
    ctx["truth_summary"] = _tsum
    ctx["verified_independent_sources"] = _tsum["verified_independent_sources"]
    ctx["verified_independent_source_count"] = _tsum["verified_independent_source_count"]
    ctx["web_extracted_sources"] = _tsum["web_extracted_sources"]
    ctx["missing_evidence"] = missing_evidence
    ctx["requested_tools"] = sorted(requested)
    return {"evidence": evidence, "tool_calls": tool_calls, "context": ctx}


# ---------------------------------------------------------------- 阶段4 专家
EXPERTS = [
    ("selection", "选品专家"), ("trend", "趋势专家"),
    ("brand", "品牌专家"), ("support_impact", "客服影响专家"),
]
EXPERT_LABELS = dict(EXPERTS)


def _ev_ids(evidence, kinds, limit=5):
    return [e["id"] for e in evidence if e["kind"] in kinds][:limit]


def _finding(idx, expert, title, text, evidence_ids, caliber="rule",
             metrics=None, kind="finding", speculated=False):
    return {"id": f"find-{idx}", "expert": expert,
            "expert_label": EXPERT_LABELS.get(expert, expert),
            "kind": kind, "title": title, "text": text,
            "evidence_ids": evidence_ids, "caliber": caliber,
            "caliber_note": "规则专家：基于证据数字确定性生成" if caliber == "rule"
                            else "LLM 专家：引用经校验，数字以证据为准",
            "metrics": metrics or {}, "speculated": bool(speculated or not evidence_ids)}


def _rule_expert(expert, ctx, evidence):
    idx0 = {"selection": 1, "trend": 11, "brand": 21, "support_impact": 31}[expert]
    out = []
    candidate = ctx.get("candidate")
    breakdown = ctx.get("breakdown") or {}
    band = breakdown.get("price_band") or {}
    if expert == "selection":
        if candidate:
            ids = _ev_ids(evidence, ("selection", "price", "product", "cost"))
            profit = candidate.get("profit") or {}
            out.append(_finding(idx0, expert, "候选综合判定",
                f"候选「{candidate.get('name')}」总分 {candidate.get('total_score')}，"
                f"判定 {candidate.get('verdict')}；毛利率 "
                f"{(profit.get('margin_rate') if profit.get('margin_rate') is not None else '不可得')}，"
                f"带价样本 {candidate.get('priced_count')} 个（样本 {candidate.get('sample_count')} 个）。",
                ids, metrics={"total_score": candidate.get("total_score"),
                              "verdict": candidate.get("verdict"),
                              "priced_count": candidate.get("priced_count")}))
        if band:
            out.append(_finding(idx0 + 1, expert, "价格带结构",
                f"真实价格带中位 ¥{band.get('median')}（P25 ¥{band.get('p25')}，P75 ¥{band.get('p75')}，"
                f"样本 {band.get('count')} 个）；价格带宽度决定定价切入空间。",
                _ev_ids(evidence, ("price", "distribution", "product")),
                metrics={"median": band.get("median"), "count": band.get("count")}))
        dist = ctx.get("distribution") or {}
        if dist.get("status") == "ok":
            blanks = [b for b in dist.get("blank_bands") or [] if b.get("position") == "interior"]
            if blanks:
                out.append(_finding(idx0 + 2, expert, "空白价格带",
                    "内部空白段：" + "、".join(b["label"] for b in blanks)
                    + "（样本内未观察到竞品，可作定价切入候选，需补样本验证）。",
                    _ev_ids(evidence, ("distribution",)),
                    metrics={"blank_bands": [b["label"] for b in blanks]}))
        cost_calc = ctx.get("cost_calc") or {}
        if cost_calc.get("profit"):
            p = cost_calc["profit"]
            out.append(_finding(idx0 + 3, expert, "利润垫",
                f"按售价 ¥{cost_calc.get('price_cny')}、成本 ¥{cost_calc.get('cost_cny')}"
                f"（{cost_calc.get('cost_basis')} 口径）测算：单件利润 ¥{p.get('unit_profit')}，"
                f"毛利率 {p.get('margin_rate')}，回本 {p.get('breakeven_units')} 单。",
                _ev_ids(evidence, ("cost", "selection")),
                metrics={"unit_profit": p.get("unit_profit"), "margin_rate": p.get("margin_rate")}))
        if not out:
            out.append(_finding(idx0, expert, "选品证据缺失",
                f"带价真实样本 {ctx.get('priced_count', 0)} 个，选品结论证据不足："
                + "；".join(m["reason"] for m in ctx.get("missing_evidence", [])[:2]),
                _ev_ids(evidence, ("product",)), kind="evidence_gap"))
    elif expert == "trend":
        trend = ctx.get("trend") or {}
        hot = ctx.get("hotspots") or []
        if trend.get("stage") and trend["stage"] != "unknown":
            out.append(_finding(idx0, expert, "趋势阶段",
                f"趋势阶段「{trend['stage']}」：{trend.get('basis')}；匹配热点 {len(hot)} 条。",
                _ev_ids(evidence, ("hotspot",)),
                metrics={"stage": trend["stage"], "velocity": trend.get("velocity"),
                         "corroboration": trend.get("corroboration")}))
        if hot:
            top = max(hot, key=lambda h: h.get("velocity") or 0)
            out.append(_finding(idx0 + 1, expert, "热点强度",
                f"最强热点「{top.get('topic')}」速度 {top.get('velocity')}，"
                f"佐证分 {top.get('corroboration_score')}，独立来源 {top.get('source_count')} 个"
                + ("（演示口径）" if top.get("is_demo") else "。"),
                _ev_ids(evidence, ("hotspot",)),
                metrics={"velocity": top.get("velocity"), "is_demo": bool(top.get("is_demo"))}))
        if not out:
            out.append(_finding(idx0, expert, "趋势证据缺失",
                "无匹配热点证据，趋势阶段不可推断（不编造趋势结论）。",
                [], kind="evidence_gap"))
    elif expert == "brand":
        conc = breakdown.get("concentration") or {}
        if conc.get("top3_share") is not None:
            shops_n = breakdown.get("distinct_shops") or 0
            sample_n = breakdown.get("sample_count") or 0
            caveat = (f"；注意仅 {shops_n} 家店铺有店铺信息（样本 {sample_n} 条），"
                      "集中度为有店铺信息子集口径，壁垒判断需谨慎"
                      if shops_n and sample_n and shops_n < sample_n * 0.5 else "")
            out.append(_finding(idx0, expert, "头部集中度",
                f"Top3 店铺集中度 {conc['top3_share']:.0%}（{conc.get('basis')} 口径，"
                f"店铺 {shops_n} 家）；集中度越高头部壁垒越强{caveat}。",
                _ev_ids(evidence, ("breakdown", "product")),
                metrics={"top3_share": conc["top3_share"], "basis": conc.get("basis"),
                         "distinct_shops": shops_n, "sample_count": sample_n}))
        words = breakdown.get("selling_points") or []
        if words:
            out.append(_finding(idx0 + 1, expert, "竞品卖点格局",
                "高频卖点词：" + "、".join(f"{w['word']}×{w['count']}" for w in words[:5])
                + "；差异化需避开同质卖点或在价格带缝隙切入。",
                _ev_ids(evidence, ("breakdown",)),
                metrics={"selling_points": words[:5]}))
        brands = ctx.get("brands") or []
        if brands:
            out.append(_finding(idx0 + 2, expert, "品牌 SOV 结构",
                f"类目相关品牌 {len(brands)} 个，头部「{brands[0].get('name')}」SOV "
                f"{brands[0].get('sov')}（种子品牌库演示口径，仅作结构参考）。",
                _ev_ids(evidence, ("brand",)),
                metrics={"top_sov": brands[0].get("sov"), "is_demo": True}))
        if not out:
            out.append(_finding(idx0, expert, "品牌证据缺失",
                "无真实商品样本，集中度与卖点不可得；品牌 SOV 为演示口径不作结论依据。",
                _ev_ids(evidence, ("brand",)), kind="evidence_gap"))
    else:  # support_impact
        risk = ctx.get("risk") or {}
        ret = (risk.get("return_risk") or {}).get("estimated_rate")
        voc = breakdown.get("voc") or {}
        if ret is not None:
            out.append(_finding(idx0, expert, "退货与售后压力",
                f"退货率估计 {ret:.0%}（{(risk.get('return_risk') or {}).get('basis')}）；"
                "退货率上升对利润的侵蚀由 Critic 敏感度扰动量化翻转点。"
                "客服需预备退货/换货话术与质检拦截。",
                _ev_ids(evidence, ("risk", "cost")),
                metrics={"return_rate_est": ret}))
        if voc.get("status") == "available" and voc.get("clusters"):
            top = voc["clusters"][0]
            out.append(_finding(idx0 + 1, expert, "评价痛点",
                f"评价痛点首位「{top.get('pain_point')}」占 {top.get('share')}，"
                f"上架物料与客服话术应预先回应该痛点。",
                _ev_ids(evidence, ("breakdown",)),
                metrics={"pain_point": top.get("pain_point")}))
        else:
            out.append(_finding(idx0 + 1, expert, "评价数据缺口",
                "评价（VOC）数据不可得，客服痛点预判只能依赖退货率估计与 playbook，"
                "上线后需以真实工单复核。",
                _ev_ids(evidence, ("breakdown", "playbook")), kind="evidence_gap"))
        pb_ids = _ev_ids(evidence, ("playbook",), 2)
        if pb_ids:
            out.append(_finding(idx0 + 2, expert, "售后经验引用",
                "知识库售后/合规条目可直接转为客服政策与上架说明，降低咨询量。",
                pb_ids, metrics={}))
    return out


def _llm_expert(expert, ctx, evidence, question):
    """LLM 专家：基于证据归纳，引用经 guardrails 校验；失败抛异常由调用方降级。"""
    from .llm_client import LLMClient
    client = LLMClient(llm_config())
    if not client.enabled:
        raise RuntimeError("LLM 未启用")
    ev_subset = [{"id": e["id"], "kind": e["kind"], "title": e["title"],
                  "source": e["source"], "is_demo": e["is_demo"],
                  "key_numbers": e["key_numbers"]} for e in evidence[:25]]
    messages = [
        {"role": "system", "content":
         f"你是电商运营团队的{EXPERT_LABELS[expert]}。只能基于给定证据归纳发现，"
         "数字必须来自证据 key_numbers，禁止编造。每条发现必须引用证据 id。"
         "只输出 JSON：{\"findings\":[{\"title\":\"\",\"text\":\"\",\"evidence_ids\":[]}]}"},
        {"role": "user", "content": json.dumps(
            {"question": question, "expert": expert, "evidence": ev_subset,
             "context": {k: ctx.get(k) for k in ("priced_count", "platforms",
                         "independent_source_count", "data_status")}},
            ensure_ascii=False)},
    ]
    out = client.chat_json(messages)
    parsed = out.get("json") or {}
    raw = parsed.get("findings") or []
    if not raw:
        raise RuntimeError("LLM 未产出 findings")
    claims = [{"text": f.get("text", ""), "evidence_ids": f.get("evidence_ids") or []}
              for f in raw]
    validated = validate_claims(claims, [e["id"] for e in evidence])
    findings = []
    idx0 = {"selection": 1, "trend": 11, "brand": 21, "support_impact": 31}[expert]
    for i, (f, c) in enumerate(zip(raw, validated["claims"])):
        findings.append(_finding(idx0 + i, expert, f.get("title") or "专家发现",
                                 c["text"], c.get("evidence_ids") or [],
                                 caliber="llm", speculated=bool(c.get("speculated"))))
    return findings


def run_experts(ctx, evidence, question):
    llm_enabled = llm_config().enabled
    degraded = {}
    # actor 传播（桥接守卫）：线程池 worker 不继承 contextvar，
    # 须显式把发起者 actor 带入，否则非 owner 的专家调用以 system 绕过守卫
    from ..config import current_actor
    _actor = current_actor.get()

    def one(expert):
        if _actor:
            current_actor.set(_actor)
        if llm_enabled:
            try:
                return _llm_expert(expert, ctx, evidence, question)
            except Exception as e:
                degraded[expert] = f"LLM 专家失败降级规则：{type(e).__name__}: {str(e)[:160]}"
        return _rule_expert(expert, ctx, evidence)

    findings = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        for expert_findings in pool.map(one, [e for e, _ in EXPERTS]):
            findings.extend(expert_findings)
    findings.sort(key=lambda f: f["id"])
    return {"findings": findings,
            "expert_mode": "llm" if llm_enabled and not degraded else "rule",
            "llm_enabled": bool(llm_enabled),
            "llm_degraded": degraded,
            "finding_count": len(findings),
            "caliber_note": ("LLM 专家（引用经校验）" if llm_enabled and not degraded
                             else "规则专家（确定性，基于证据数字）")}


# ---------------------------------------------------------------- 阶段5 Critic
# deep2-chain：证据深度质疑与门槛扩展
STALE_DAYS = 90
BLOCKING_ISSUES = ("stale_evidence", "evidence_conflict", "numeric_trap")


def _parse_ts(v):
    if not v:
        return None
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except Exception:
        return None


def _median(nums):
    vals = sorted(nums)
    if not vals:
        return None
    n = len(vals)
    return vals[n // 2] if n % 2 else (vals[n // 2 - 1] + vals[n // 2]) / 2


def _depth_challenges(ctx, evidence, candidate):
    """deep2-chain 三类证据深度质疑：过期 / 冲突 / 数字陷阱。"""
    out = []
    now = datetime.now(timezone.utc)
    products = [e for e in evidence if e.get("kind") == "product"]
    # --- 过期证据 ---
    def _stale(e):
        ts = _parse_ts(e.get("fetched_at"))
        return ts is not None and (now - ts).days > STALE_DAYS
    if products and all(_stale(e) for e in products):
        out.append({
            "target_claim": "整体结论", "issue_type": "stale_evidence",
            "severity": "high",
            "detail": f"全部 {len(products)} 条商品证据抓取时间距今 >{STALE_DAYS} 天，"
                      "价格带可能已失效",
            "suggested_evidence": "重新取证获取新鲜商品样本后重跑",
            "resolvable_by_refetch": True, "resolved": False})
    else:
        real_ev = [e for e in evidence if not e.get("is_demo") and _parse_ts(e.get("fetched_at"))]
        stale_n = sum(1 for e in real_ev if _stale(e))
        if real_ev and stale_n / len(real_ev) > 0.5:
            out.append({
                "target_claim": "整体结论", "issue_type": "stale_evidence",
                "severity": "medium",
                "detail": f"非演示证据 {stale_n}/{len(real_ev)} 条过期（>{STALE_DAYS} 天），"
                          "结论时效性受限",
                "suggested_evidence": "刷新过期证据后复评",
                "resolvable_by_refetch": True, "resolved": False})
    # --- 证据冲突：价格带中位 vs 商品价中位 ---
    price_med = None
    for e in evidence:
        if e.get("kind") == "price" and (e.get("key_numbers") or {}).get("median"):
            price_med = float(e["key_numbers"]["median"])
            break
    prod_prices = [float(e["key_numbers"]["price_cny"]) for e in products
                   if (e.get("key_numbers") or {}).get("price_cny")]
    prod_med = _median(prod_prices)
    if price_med and prod_med:
        dev = abs(prod_med - price_med) / price_med
        if dev > 0.25:
            out.append({
                "target_claim": "价格带结论", "issue_type": "evidence_conflict",
                "severity": "high" if dev > 0.4 else "medium",
                "detail": f"价格带证据中位 ¥{price_med} 与商品证据价格中位 ¥{prod_med} "
                          f"偏离 {dev:.0%}（>25%），证据互相矛盾",
                "suggested_evidence": "核对两路价格来源口径（平台/时间/含税）后重新取证",
                "resolvable_by_refetch": True, "resolved": False})
    # --- 证据冲突：趋势衰退却判定 go ---
    trend_stage = (ctx.get("trend") or {}).get("stage")
    if (candidate or {}).get("verdict") == "go" and trend_stage == "衰退":
        out.append({
            "target_claim": "选品判定", "issue_type": "evidence_conflict",
            "severity": "medium",
            "detail": "趋势阶段为「衰退」但候选判定为 go，入场时机与趋势证据冲突",
            "suggested_evidence": "复核趋势窗口或下调判定为 watch 后观察",
            "resolvable_by_refetch": False, "resolved": False})
    # --- 证据冲突：判定与利润符号矛盾 ---
    profit = (candidate or {}).get("profit") or {}
    margin = profit.get("margin_rate")
    unit = profit.get("unit_profit")
    if (candidate or {}).get("verdict") == "go" and (
            (margin is not None and margin < 0) or (unit is not None and unit < 0)):
        out.append({
            "target_claim": "选品判定", "issue_type": "evidence_conflict",
            "severity": "high",
            "detail": f"候选判定为 go 但利润为负（毛利率 {margin}，单件利润 {unit}），判定与利润证据矛盾",
            "suggested_evidence": "复核评分与利润测算口径后重新判定",
            "resolvable_by_refetch": False, "resolved": False})
    # --- 数字陷阱：毛利率越界 ---
    if margin is not None and (margin > 1 or margin < -1):
        out.append({
            "target_claim": "利润测算", "issue_type": "numeric_trap",
            "severity": "high",
            "detail": f"毛利率 {margin} 越界（应在 [-1,1] 内），利润数字不可信",
            "suggested_evidence": "核对售价/成本原始数字与单位后重算",
            "resolvable_by_refetch": False, "resolved": False})
    # --- 数字陷阱：重复样本虚增带价数 ---
    priced_ev = [e for e in products if (e.get("key_numbers") or {}).get("price_cny")]
    if len(priced_ev) >= MIN_PRICED_SAMPLES:
        uniq = {e.get("url") or e.get("title") for e in priced_ev}
        if len(uniq) < MIN_PRICED_SAMPLES:
            out.append({
                "target_claim": "价格带结论", "issue_type": "numeric_trap",
                "severity": "high",
                "detail": f"带价样本 {len(priced_ev)} 条去重后仅 {len(uniq)} 个独立商品，"
                          f"有效样本 <{MIN_PRICED_SAMPLES}，带价数被重复样本虚增",
                "suggested_evidence": "扩大搜索获取独立商品样本后重跑",
                "resolvable_by_refetch": True, "resolved": False})
        elif len(priced_ev) >= 6 and len(uniq) < len(priced_ev) * 0.5:
            out.append({
                "target_claim": "价格带结论", "issue_type": "numeric_trap",
                "severity": "medium",
                "detail": f"带价样本 {len(priced_ev)} 条去重后 {len(uniq)} 个，重复占比过半，"
                          "价格带统计被重复样本加权",
                "suggested_evidence": "去重后复算价格带或扩样",
                "resolvable_by_refetch": True, "resolved": False})
    # --- 数字陷阱：异常价 ---
    all_prices = [float(e["key_numbers"]["price_cny"]) for e in products
                  if (e.get("key_numbers") or {}).get("price_cny") is not None]
    pos_med = _median([p for p in all_prices if p > 0])
    if all_prices and pos_med:
        absurd = [p for p in all_prices
                  if p <= 0 or p > pos_med * 20 or p < pos_med / 20]
        if absurd:
            ratio = len(absurd) / len(all_prices)
            out.append({
                "target_claim": "价格带结论", "issue_type": "numeric_trap",
                "severity": "high" if ratio > 0.3 else "medium",
                "detail": f"异常价 {len(absurd)}/{len(all_prices)} 条（≤0 或偏离中位 "
                          f"¥{pos_med} 达 20 倍以上），价格带统计受污染",
                "suggested_evidence": "清洗异常价（核对单位/规格）后复算价格带",
                "resolvable_by_refetch": False, "resolved": False})
    return out


def _critic_response(ch, ctx, evidence):
    issue = ch.get("issue_type")
    ev_ids = _ev_ids(evidence, ("product", "price", "cost", "distribution", "hotspot"), 3)
    if issue == "stale_evidence":
        return {"stance": "accepted",
                "text": "接受质疑：证据时效不足，过期证据不支撑当前价格结论，刷新后重跑。",
                "evidence_ids": ev_ids, "effect": "结论下调/证据不足（high 时门槛拦截）"}
    if issue == "evidence_conflict":
        return {"stance": "accepted",
                "text": "接受质疑：证据互相矛盾时不得取其一作结论，须核对口径后重新取证。",
                "evidence_ids": ev_ids, "effect": "结论下调/证据不足（high 时门槛拦截）"}
    if issue == "numeric_trap":
        return {"stance": "accepted",
                "text": "接受质疑：数字陷阱（重复/异常/越界）已污染统计口径，清洗或扩样后复评。",
                "evidence_ids": ev_ids, "effect": "结论下调/证据不足（high 时门槛拦截）"}
    if issue == "price_band_misread" and len(ctx.get("platforms") or []) >= 2:
        return {"stance": "refuted",
                "text": f"实际样本覆盖 {len(ctx['platforms'])} 个平台（{','.join(ctx['platforms'])}），"
                        "单平台偏差质疑不成立，但跨平台价格差异仍应在结论中标注。",
                "evidence_ids": ev_ids, "effect": "维持结论，标注跨平台口径"}
    if issue == "evidence_insufficient":
        return {"stance": "accepted",
                "text": "接受质疑：样本/来源不足已列入结论缺失项，门槛不通过时结论降为「证据不足」。",
                "evidence_ids": ev_ids, "effect": "结论下调/证据不足"}
    if issue == "caliber_mismatch":
        return {"stance": "accepted",
                "text": "接受质疑：成本口径已在证据中明示，利润结论标注待商家确认真实拿货价后复核。",
                "evidence_ids": _ev_ids(evidence, ("cost", "selection"), 2),
                "effect": "置信度扣减，行动项含成本复核"}
    if issue == "sensitivity_fragile":
        return {"stance": "accepted",
                "text": "接受质疑：敏感度翻转点距基准过近，结论稳健度下调并写入风险项。",
                "evidence_ids": _ev_ids(evidence, ("cost",), 2),
                "effect": "置信度扣减，风险项标注翻转点"}
    if issue == "data_quality":
        return {"stance": "accepted",
                "text": "接受质疑：演示/回退数据占比已计入置信度封顶，结论引用时明示口径。",
                "evidence_ids": ev_ids, "effect": "置信度封顶"}
    if issue == "survivor_bias":
        return {"stance": "needs_evidence",
                "text": "需补证：当前店铺覆盖有限，结论标注头部样本偏差，扩样后复评。",
                "evidence_ids": ev_ids, "effect": "结论标注偏差风险"}
    return {"stance": "needs_evidence", "text": "需补证后复评该质疑。",
            "evidence_ids": ev_ids, "effect": "结论标注未决风险"}


def run_critic(ctx, evidence, findings):
    candidate = ctx.get("candidate")
    claims = [{"kind": f["kind"], "agent": f["expert"], "text": f["text"],
               "evidence_ids": f["evidence_ids"]} for f in findings]
    demo_ratio = round(sum(1 for e in evidence if e.get("is_demo")) / len(evidence), 3) if evidence else 1.0
    context = {
        "real_product_count": ctx.get("priced_count", 0),
        "total_product_count": ctx.get("product_count", 0),
        "min_real_products": svc.MIN_REAL_PRODUCTS,
        "platforms": ctx.get("platforms") or [],
        "distinct_shops": ctx.get("distinct_shops", 0),
        "demo_ratio": demo_ratio,
        "data_status": ctx.get("data_status") or "real",
        "candidate": candidate, "breakdown": ctx.get("breakdown") or {},
    }
    challenges = critique(claims, evidence, context)
    # 链条不回退演示数据：修正复用 Critic 中「已回退演示」口径为链条真实口径
    for ch in challenges:
        if "已回退演示数据" in (ch.get("detail") or ""):
            ch["detail"] = (f"真实商品源不可用（{context['data_status']}），"
                            "链条未回退演示数据，价格结论证据不足")

    # 链条扩展质疑
    if ctx.get("independent_source_count", 0) < 2:
        challenges.append({
            "target_claim": "整体结论", "issue_type": "evidence_insufficient",
            "severity": "high",
            "detail": f"独立证据来源仅 {ctx.get('independent_source_count', 0)} 个"
                      f"（{','.join(ctx.get('independent_sources') or []) or '无'}），低于硬门槛 2 个",
            "suggested_evidence": "补充独立来源（其他平台商品/真实热点/知识库条目）后重跑",
            "resolvable_by_refetch": True, "resolved": False})
    # 真实性硬门质疑：网页抽取·待核验证据无已核验独立源交叉 / 数字不可溯源
    _tg = truth.evaluate_truth_gate(
        evidence, candidate_verdict=(candidate or {}).get("verdict"))
    if _tg["conclusion_grade"] == "pending_verification" and \
            (candidate or {}).get("verdict") == "go":
        challenges.append({
            "target_claim": "整体结论", "issue_type": "web_extracted_unverified",
            "severity": "high",
            "detail": "候选 go 仅由网页抽取·待核验证据支撑（来源："
                      + ",".join(_tg["summary"]["unverified_independent_sources"])
                      + "），无 API 直连等已核验独立源交叉核验",
            "suggested_evidence": "配置淘宝/京东/拼多多联盟 API 或公开 API 源取数交叉核验后重跑",
            "resolvable_by_refetch": True, "resolved": False})
    if _tg["untraceable_evidence_ids"]:
        challenges.append({
            "target_claim": "关键数字", "issue_type": "untraceable_numbers",
            "severity": "high",
            "detail": "证据 " + ",".join(str(i) for i in _tg["untraceable_evidence_ids"])
                      + " 含关键数字但不可溯源（缺来源 URL/抓取时间/内容哈希）",
            "suggested_evidence": "以带来源+时间+哈希的可溯源证据替换后复评",
            "resolvable_by_refetch": True, "resolved": False})
    demo_only = [f for f in findings if f["evidence_ids"] and all(
        next((e for e in evidence if e["id"] == eid), {}).get("is_demo")
        for eid in f["evidence_ids"])]
    for f in demo_only[:2]:
        challenges.append({
            "target_claim": f["text"][:60], "issue_type": "data_quality",
            "severity": "medium",
            "detail": "该发现引用的证据全部为演示口径，不能支撑真实结论",
            "suggested_evidence": "以真实源证据替换演示引用后复评",
            "resolvable_by_refetch": False, "resolved": False})
    cost_calc = ctx.get("cost_calc") or {}
    if cost_calc.get("assumptions_missing"):
        challenges.append({
            "target_claim": "利润测算", "issue_type": "caliber_mismatch",
            "severity": "medium",
            "detail": "成本测算假设缺失：" + "、".join(cost_calc["assumptions_missing"])
                      + "（缺失费率按 0 计算，毛利可能被高估）",
            "suggested_evidence": "在商家成本配置补齐拿货价/费率后重跑成本测算",
            "resolvable_by_refetch": False, "resolved": False})
    # deep2-chain：证据深度质疑（过期/冲突/数字陷阱）
    challenges.extend(_depth_challenges(ctx, evidence, candidate))

    # 敏感度扰动（selection_deep 翻转点）
    sensitivity = None
    if candidate:
        try:
            sensitivity = sensitivity_for_candidate(candidate, budget_cny=ctx.get("budget_cny", 10000))
        except Exception as e:
            sensitivity = {"status": "insufficient_data",
                           "insufficient_note": f"敏感度计算失败：{type(e).__name__}: {str(e)[:120]}",
                           "scans": None, "thresholds": None, "summary_lines": []}
        thresholds = (sensitivity or {}).get("thresholds") or {}
        cost_rates = (cost_calc.get("rates") or {})
        base_ret = cost_rates.get("return_rate")
        # deep2-chain 修复：敏感度阈值键名为 return_rate_breakeven /
        # return_rate_max_for_go（旧键名 return_rate_flip 从未命中）
        rr_flip = (thresholds.get("return_rate_breakeven")
                   or thresholds.get("return_rate_max_for_go")
                   or thresholds.get("return_rate_flip")
                   or thresholds.get("return_rate_threshold"))
        if rr_flip is not None and base_ret is not None and rr_flip - base_ret <= 0.05:
            challenges.append({
                "target_claim": "利润结论", "issue_type": "sensitivity_fragile",
                "severity": "high",
                "detail": f"退货率翻转点 {rr_flip:.0%} 距基准 {base_ret:.0%} 不足 5pp，结论脆弱",
                "suggested_evidence": "以真实退货数据校准退货率后复评",
                "resolvable_by_refetch": False, "resolved": False})
        price_floor = thresholds.get("price_floor_for_go")
        cand_price = candidate.get("price_cny")
        if (candidate.get("verdict") == "go" and price_floor and cand_price
                and float(cand_price) < float(price_floor) * 1.05):
            challenges.append({
                "target_claim": "利润结论", "issue_type": "sensitivity_fragile",
                "severity": "high",
                "detail": f"售价 ¥{cand_price} 距保 go 价格下限 ¥{price_floor} 不足 5%，结论脆弱",
                "suggested_evidence": "以真实成交价复核定价后复评",
                "resolvable_by_refetch": False, "resolved": False})

    pairs = []
    for i, ch in enumerate(challenges):
        cid = f"ch-{i + 1}"
        resp = _critic_response(ch, ctx, evidence)
        pairs.append({"challenge_id": cid, "challenge": {**ch, "id": cid},
                      "response": {"challenge_id": cid, **resp}})
    unresolved = [p["challenge"] for p in pairs
                  if p["response"]["stance"] in ("accepted", "needs_evidence")]
    return {"pairs": pairs, "challenges": [p["challenge"] for p in pairs],
            "unresolved": unresolved, "sensitivity": sensitivity,
            "challenge_count": len(pairs),
            "note": "质疑与回应成对记录；accepted/needs_evidence 计入未决并进入结论局限"}


# ---------------------------------------------------------------- 阶段6 合成
VERDICT_LABELS = {"go": "GO（可入场）", "watch": "WATCH（观察）",
                  "no_go": "NO-GO（暂缓）", "insufficient_evidence": "证据不足"}


def synthesize(ctx, evidence, findings, critic_out, critic_completed=True):
    candidate = ctx.get("candidate")
    unresolved = critic_out.get("unresolved") or []
    confidence = svc.compute_confidence(evidence, unresolved, ctx.get("priced_count", 0))

    missing_items = []
    gate_reasons = []
    # 真实性硬门（与独立源/Critic/样本门并列）：无真实证据不结论；
    # 网页抽取·待核验证据无已核验独立源交叉时不支撑 go；不可溯源
    # 数字不予采信。判定基于证据本身，链条与自主循环共用此门。
    cand_verdict_pre = (candidate or {}).get("verdict")
    truth_gate = truth.evaluate_truth_gate(evidence, candidate_verdict=cand_verdict_pre)
    if not truth_gate["passed"]:
        for r in truth_gate["reasons"]:
            if r not in gate_reasons:
                gate_reasons.append(r)
        for m in truth_gate["missing_items"]:
            missing_items.append(m)
    if ctx.get("independent_source_count", 0) < 2:
        gate_reasons.append(f"独立证据来源 {ctx.get('independent_source_count', 0)} 个 < 2")
        missing_items.append("独立证据来源（需 ≥2 个非演示独立来源）")
    if not critic_completed:
        gate_reasons.append("Critic 阶段未跑完")
        missing_items.append("Critic 质疑阶段完成记录")
    if ctx.get("priced_count", 0) < MIN_PRICED_SAMPLES:
        gate_reasons.append(f"带价真实样本 {ctx.get('priced_count', 0)} 个 < {MIN_PRICED_SAMPLES}")
        missing_items.append(f"带价真实商品样本（需 ≥{MIN_PRICED_SAMPLES} 个）")
    # deep2-chain 门槛扩展：未决 high 级证据深度质疑拦截结论
    for ch in unresolved:
        if ch.get("severity") == "high" and ch.get("issue_type") in BLOCKING_ISSUES:
            gate_reasons.append(f"未决高严重度证据深度质疑（{ch.get('issue_type')}）：{ch.get('detail')}")
            missing_items.append(f"解决证据深度质疑：{ch.get('suggested_evidence') or ch.get('detail')}")
    # deep2-chain 复合风险门槛：≥3 类未决质疑且含 high → 叠加拦截
    unresolved_types = {ch.get("issue_type") for ch in unresolved}
    if len(unresolved_types) >= 3 and any(
            ch.get("severity") == "high" for ch in unresolved):
        gate_reasons.append(
            f"复合风险叠加：{len(unresolved_types)} 类未决质疑"
            f"（{','.join(sorted(t for t in unresolved_types if t))}）且含 high 级")
        missing_items.append("逐项解决未决质疑（至少降至 2 类以下）后重跑")
    for m in ctx.get("missing_evidence") or []:
        missing_items.append(m["reason"])
    # 选品层算出的缺失项（如拿货价未确认）必须透传到结论缺失清单，
    # 否则结论被门禁拦截时用户看不到「缺什么」（bugsweep 线4 观察项1）
    for m in ctx.get("selection_missing") or []:
        missing_items.append(str(m))
    for ch in unresolved:
        if ch.get("severity") == "high":
            missing_items.append(f"未决高严重度质疑：{ch.get('detail')}")
    missing_items = list(dict.fromkeys(missing_items))

    gate_passed = not gate_reasons
    cand_verdict = (candidate or {}).get("verdict")
    if not gate_passed or cand_verdict in (None, "insufficient_data"):
        verdict = "insufficient_evidence"
        if cand_verdict == "insufficient_data" and gate_passed:
            gate_reasons.append("选品候选判定为数据不足（insufficient_data）")
            gate_passed = False
    else:
        verdict = cand_verdict

    # deep2-chain 置信度校准：原始分=证据强度；校准分=结论正确概率口径
    raw_score = confidence["score"]
    if verdict == "insufficient_evidence":
        # 参数由 deep2-chain 修复前轮次（35 例含 1 例误放）校准：单原因
        # 拦截 0.88、多原因 0.95（见 docs/eval/chain-eval-report.md）
        calibrated = 0.95 if len(gate_reasons) >= 2 else 0.88
        calib_note = ("校准口径：拦截结论的置信度按门槛失败决定性计算"
                      f"（失败原因 {len(gate_reasons)} 项），原始分 {raw_score} 为证据强度")
    else:
        high_unres = sum(1 for ch in unresolved if ch.get("severity") == "high")
        calibrated = round(max(0.05, min(0.97,
                               0.5 + (raw_score - 0.5) * 0.95 - min(0.09, 0.03 * high_unres))), 3)
        calib_note = ("校准口径：放行结论的置信度为原始证据强度分向 0.5 收缩"
                      "（过度自信修正）并扣减未决 high 质疑")
    confidence = {**confidence, "calibrated_score": calibrated,
                  "calibration_note": calib_note}

    trend_stage = (ctx.get("trend") or {}).get("stage", "unknown")
    if verdict == "insufficient_evidence":
        conclusion_text = (f"「{ctx['keyword']}」证据不足，暂不下入场结论："
                           + "；".join(gate_reasons or ["候选数据不足"])
                           + "。补齐缺失项后重跑深度链条。")
    else:
        conclusion_text = (f"「{ctx['keyword']}」深度链条结论：趋势「{trend_stage}」，"
                           f"候选判定 {verdict}，置信度 {confidence['score']}（{confidence['level']}）；"
                           f"独立来源 {ctx.get('independent_source_count')} 个，"
                           f"带价样本 {ctx.get('priced_count')} 个，Critic 未决质疑 {len(unresolved)} 条；"
                           f"结论真实性等级：{truth_gate['conclusion_grade_label']}。")

    claims = [{"kind": f["kind"], "agent": f["expert"], "text": f["text"],
               "evidence_ids": f["evidence_ids"], "speculated": f["speculated"]}
              for f in findings]
    from .analysis_graph import build_evidence_chain, build_sensitivity_chart
    evidence_chain = build_evidence_chain(claims, evidence, conclusion_text, confidence)
    sensitivity_chart = build_sensitivity_chart(candidate, ctx.get("risk"), confidence) \
        if candidate else None

    actions = []
    if verdict == "insufficient_evidence":
        actions.append("按缺失项补证：配置真实数据源/补齐商家成本/扩大样本后重跑深度链条")
        for hint in truth_gate.get("access_hints") or []:
            actions.append(f"数据接入入口：{hint}")
    elif verdict == "go":
        actions.append("进入 Pipeline 决策链：选品审批 → Listing 策略 → 开店计划")
    elif verdict == "watch":
        actions.append("持续观察趋势与价格带，样本与来源达标后复评")
    else:
        actions.append("暂缓入场，转向其他品类或等待趋势信号改善")
    for ch in unresolved[:3]:
        if ch.get("suggested_evidence"):
            actions.append(f"补证（{ch.get('issue_type')}）：{ch['suggested_evidence']}")
    cost_calc = ctx.get("cost_calc") or {}
    if cost_calc.get("assumptions_missing"):
        actions.append("在管理后台确认真实拿货价与费率后重跑成本测算")

    risks = []
    risk = ctx.get("risk") or {}
    if risk:
        risks.append(f"价格战信号「{(risk.get('price_war') or {}).get('level')}」："
                     f"{(risk.get('price_war') or {}).get('basis')}")
        risks.append(f"季节性：{(risk.get('seasonality') or {}).get('label')}")
        risks.append(f"退货率估计 {(risk.get('return_risk') or {}).get('estimated_rate')}（经验值，非实测）")
    for ch in unresolved:
        _sev = {"high": "高风险", "medium": "中风险", "low": "低风险"}.get(
            ch.get("severity"), "待评估")
        _issue = {"evidence_insufficient": "证据不足", "price_conflict": "价格冲突",
                  "stale_evidence": "证据过期", "evidence_conflict": "证据冲突",
                  "numeric_trap": "数字陷阱", "sensitivity_fragile": "敏感度脆弱",
                  "trend_conflict": "趋势冲突"}.get(
            ch.get("issue_type"), "其他质疑")
        risks.append(f"未决质疑（{_sev}·{_issue}）：{ch.get('detail')}")
    sens = critic_out.get("sensitivity") or {}
    for line in (sens.get("summary_lines") or [])[:3]:
        risks.append(f"敏感度：{line}")

    return {
        "verdict": verdict, "verdict_label": VERDICT_LABELS[verdict],
        "conclusion": conclusion_text,
        "confidence": confidence,
        "gate": {"passed": gate_passed, "reasons": gate_reasons,
                 "independent_source_count": ctx.get("independent_source_count", 0),
                 "independent_sources": ctx.get("independent_sources") or [],
                 "priced_count": ctx.get("priced_count", 0),
                 "critic_completed": bool(critic_completed),
                 "truth_gate_passed": truth_gate["passed"],
                 "verified_independent_source_count":
                     truth_gate["summary"]["verified_independent_source_count"],
                 "verified_independent_sources":
                     truth_gate["summary"]["verified_independent_sources"],
                 "web_extracted_sources":
                     truth_gate["summary"]["web_extracted_sources"],
                 "rule": "独立来源<2 或 Critic 未跑完 或 带价样本不足 或 未决 high 证据深度质疑（过期/冲突/数字陷阱）或 真实性硬门未过（无真实证据/网页抽取·待核验证据无已核验独立源交叉/数字不可溯源）→ 证据不足"},
        "conclusion_grade": truth_gate["conclusion_grade"],
        "conclusion_grade_label": truth_gate["conclusion_grade_label"],
        "truth_gate": {"passed": truth_gate["passed"],
                       "conclusion_grade": truth_gate["conclusion_grade"],
                       "conclusion_grade_label": truth_gate["conclusion_grade_label"],
                       "reasons": truth_gate["reasons"],
                       "access_hints": truth_gate["access_hints"],
                       "summary": truth_gate["summary"],
                       "traceable_numbers": truth_gate["traceable_numbers"],
                       "untraceable_evidence_ids": truth_gate["untraceable_evidence_ids"]},
        "missing_items": missing_items,
        "evidence_chain": evidence_chain,
        "sensitivity": sens, "sensitivity_chart": sensitivity_chart,
        "next_actions": actions,
        "risks_and_unknowns": risks,
        "candidate": ({k: candidate.get(k) for k in
                       ("id", "name", "total_score", "verdict", "price_cny", "cost_cny",
                        "profit", "provenance")} if candidate else None),
        "data_status": ctx.get("data_status"),
        "analysis_mode": "deep_chain", "mode_label": "深度分析（六阶段链条）",
    }


# ---------------------------------------------------------------- 编排
def _stage_input(stage, state):
    if stage == "understand":
        return {"question": state["question"], "market": state["market"],
                "budget_cny": state["budget_cny"]}
    if stage == "plan":
        return {"decision_type": state["understanding"]["decision_type"],
                "keyword": state["understanding"]["keyword"],
                "confirmed_sub_questions": len((state.get("confirmed_plan") or {}).get("sub_questions") or [])}
    if stage == "gather":
        return {"keyword": state["understanding"]["keyword"],
                "tools": sorted({t["name"] for s in state["plan"]["sub_questions"]
                                 for t in s.get("tools") or []})}
    if stage == "experts":
        return {"evidence_count": len(state["evidence"]),
                "experts": [e for e, _ in EXPERTS]}
    if stage == "critic":
        return {"finding_count": len(state["findings"]),
                "evidence_count": len(state["evidence"])}
    return {"finding_count": len(state.get("findings") or []),
            "challenge_count": (state.get("critic") or {}).get("challenge_count", 0)}


def run_chain(run_id):
    """执行六阶段并逐阶段落库。返回最终 run 视图。"""
    run = get_run(run_id)
    if not run:
        raise ValueError(f"chain run 不存在: {run_id}")
    state = {"question": run["question"], "market": run["market"],
             "budget_cny": run["budget_cny"], "confirmed_plan": run["plan"]}
    critic_completed = False
    try:
        for stage in STAGE_KEYS:
            _stage_write(run_id, stage, status="running", started_at=_now(),
                         input_json=json.dumps(_jsonable(_stage_input(stage, state)),
                                               ensure_ascii=False))
            t0 = time.time()
            try:
                if stage == "understand":
                    out = understand(state["question"], state["market"], state["budget_cny"])
                    state["understanding"] = out
                    refs = []
                elif stage == "plan":
                    out = state["confirmed_plan"]
                    state["plan"] = out
                    refs = []
                elif stage == "gather":
                    gout = gather(state["plan"], state["understanding"])
                    state["evidence"] = gout["evidence"]
                    state["context"] = gout["context"]
                    out = {"evidence": gout["evidence"], "tool_calls": gout["tool_calls"],
                           "context_summary": {
                               k: gout["context"].get(k) for k in
                               ("priced_count", "product_count", "platforms",
                                "distinct_shops", "data_status", "real_error",
                                "independent_sources", "independent_source_count",
                                "missing_evidence", "trend", "risk")},
                           "evidence_count": len(gout["evidence"])}
                    refs = [e["id"] for e in gout["evidence"]]
                elif stage == "experts":
                    out = run_experts(state["context"], state["evidence"], state["question"])
                    state["findings"] = out["findings"]
                    refs = sorted({eid for f in out["findings"] for eid in f["evidence_ids"]})
                elif stage == "critic":
                    out = run_critic(state["context"], state["evidence"], state["findings"])
                    state["critic"] = out
                    critic_completed = True
                    refs = sorted({eid for p in out["pairs"]
                                   for eid in p["response"]["evidence_ids"]})
                else:  # synthesize
                    out = synthesize(state["context"], state["evidence"],
                                     state["findings"], state["critic"],
                                     critic_completed=critic_completed)
                    state["conclusion"] = out
                    refs = sorted({eid for f in state["findings"] for eid in f["evidence_ids"]})
            except Exception as e:
                _stage_write(run_id, stage, status="failed", finished_at=_now(),
                             duration_ms=max(1, int((time.time() - t0) * 1000)),
                             error=f"{type(e).__name__}: {str(e)[:300]}")
                for later in STAGE_KEYS[STAGE_KEYS.index(stage) + 1:]:
                    _stage_write(run_id, later, status="skipped")
                _run_write(run_id, status="failed", updated_at=_now(), finished_at=_now())
                return get_run(run_id)
            _stage_write(run_id, stage, status="completed", finished_at=_now(),
                         duration_ms=max(1, int((time.time() - t0) * 1000)),
                         output_json=json.dumps(_jsonable(out), ensure_ascii=False),
                         evidence_refs_json=json.dumps(refs, ensure_ascii=False))
            _run_write(run_id, updated_at=_now())
        # 终态语义与自主循环一致：门禁未通过 → blocked_by_critic，
        # 不再无条件 completed（bugsweep 线4 观察项2）
        _gate = (state.get("conclusion") or {}).get("gate") or {}
        _final_status = "completed" if _gate.get("passed") else "blocked_by_critic"
        _run_write(run_id, status=_final_status, updated_at=_now(), finished_at=_now(),
                   conclusion_json=json.dumps(_jsonable(state["conclusion"]),
                                              ensure_ascii=False))
    except Exception:
        _run_write(run_id, status="failed", updated_at=_now(), finished_at=_now())
        raise
    return get_run(run_id)


def start_chain(question, market="both", budget_cny=10000, sub_questions=None,
                decision_type=None, wait=False):
    """创建 run 并执行（wait=True 同步；否则后台线程）。返回 run 视图/摘要。"""
    run_id = create_run(question, market, budget_cny, sub_questions, decision_type)
    if wait:
        return run_chain(run_id)
    import threading
    # actor 传播（桥接守卫）：后台链执行继承发起请求的操作者
    from ..config import current_actor
    _actor = current_actor.get()

    def _bg_with_actor():
        if _actor:
            current_actor.set(_actor)
        _run_bg(run_id)

    threading.Thread(target=_bg_with_actor, daemon=True).start()
    return {"run_id": run_id, "status": "running", "question": question,
            "market": market, "budget_cny": float(budget_cny or 10000)}


def _run_bg(run_id):
    try:
        run_chain(run_id)
    except Exception:
        pass  # 失败状态已落库，前端轮询可见
