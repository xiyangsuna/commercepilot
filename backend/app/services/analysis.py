"""深度分析确定性服务层：调查计划、竞品拆解、趋势生命周期、风险、
机会评分解释、置信度、敏感度。全部纯 Python 规则计算，不进 LLM。"""
import math, re
from collections import Counter
from .selection import calc_profit, price_band

# ---- 分析类型识别 ----
TYPE_RULES = [
    ("entry_timing", "入场时机", ["入场", "晚不晚", "时机", "现在做", "还来得及", "风口", "红海", "蓝海"]),
    ("market_choice", "市场选择", ["哪个市场", "国内还是", "跨境还是", "市场选择", "去哪卖", "做国内", "做跨境", "哪个平台"]),
    ("pricing", "定价", ["定价", "卖多少钱", "价格定", "定价策略", "卖多少合适"]),
    ("feasibility", "选品可行性", ["值得做", "选品", "可行", "能不能做", "能做吗", "卖得动", "有没有市场", "赚钱"]),
]

QUESTION_STOP_PHRASES = [
    "现在入场晚不晚", "入场晚不晚", "晚不晚", "值得做吗", "值得做", "能不能做", "能做吗",
    "现在做", "还来得及吗", "还来得及", "有没有市场", "卖多少钱", "定价多少", "怎么样",
    "如何", "吗", "呢", "？", "?", "，", ",", "。", "请分析", "分析一下", "帮我看看", "看看",
    "这个", "现在", "入场", "选品", "可行性",
    # 指令性套话（perf-2026-12-14 链路修复）：不剥离会被误当品类词去拉源
    "请基于", "基于真实", "基于", "真实竞品", "竞品价格", "需求证据", "给出结论",
    "给出", "结论", "证据", "请给出", "帮我", "请问", "是否", "值得入场",
]

def detect_analysis_type(question: str) -> dict:
    for code, label, kws in TYPE_RULES:
        hits = [k for k in kws if k in question]
        if hits:
            return {"type": code, "label": label, "matched_keywords": hits}
    return {"type": "general", "label": "通用分析", "matched_keywords": []}

def extract_keyword(question: str) -> str:
    question = question or ""
    # 优先真实品类词表（种子类目映射 + 关注词）：问题里出现品类词时，
    # 取包含该词的最长片段作为检索词，避免指令套话被误当品类词
    # （perf-2026-12-14：规则模式曾以「请基于真实竞品…」拉源导致零证据）。
    vocab = set()
    try:
        from ..seed import KEYWORD_MAP
        vocab.update(KEYWORD_MAP.keys())
        for cats in KEYWORD_MAP.values():
            vocab.update(cats)
    except Exception:
        pass
    try:
        from .watchlist import list_items
        vocab.update(it.get("term") for it in list_items().get("items", []))
    except Exception:
        pass
    vocab.discard(None)
    hits = [v for v in vocab if v and len(v) >= 2 and v in question]
    kw = question
    for p in sorted(QUESTION_STOP_PHRASES, key=len, reverse=True):
        kw = kw.replace(p, " ")
    kw = re.sub(r"\s+", " ", kw).strip()
    parts = re.findall(r"[\u4e00-\u9fffA-Za-z0-9]{2,}", kw)
    if hits:
        containing = [p for p in parts if any(h in p for h in hits)]
        if containing:
            return max(containing, key=len)
        return max(hits, key=len)
    # 取最长的连续中文/字母片段作为品类词（确定性规则）
    if parts:
        return max(parts, key=len)
    return kw[:12] or question[:12]

PLAN_TEMPLATES = {
    "entry_timing": [
        ("市场热度与趋势阶段如何？", ["hotspot", "trend"], "热点源+趋势序列"),
        ("当前竞争格局与价格带如何？", ["product", "price"], "真实商品搜索"),
        ("头部集中度与入场壁垒如何？", ["product", "brand"], "真实商品+品牌数据"),
        ("利润空间与盈亏平衡如何？", ["price", "profit"], "价格带+利润模型"),
        ("主要风险（价格战/季节性/合规）如何？", ["playbook", "risk"], "知识库+规则评估"),
    ],
    "market_choice": [
        ("国内市场需求与价格带如何？", ["product", "price"], "国内真实商品"),
        ("跨境市场需求与价格带如何？", ["product", "hotspot"], "跨境热点+公开源（覆盖有限时明示）"),
        ("两市场竞争与利润差异如何？", ["price", "profit"], "利润模型对比"),
        ("平台门槛与回款差异如何？", ["playbook"], "知识库 playbook"),
    ],
    "pricing": [
        ("竞品价格带分布如何？", ["product", "price"], "真实商品搜索"),
        ("成本结构与盈亏平衡价如何？", ["price", "profit"], "利润模型+敏感度"),
        ("主流卖点与定价话术如何？", ["product", "playbook"], "标题词频+知识库"),
    ],
    "feasibility": [
        ("需求信号（热度/趋势）如何？", ["hotspot", "trend"], "热点源"),
        ("竞品价格带与集中度如何？", ["product", "price"], "真实商品搜索"),
        ("利润空间与敏感度如何？", ["price", "profit"], "利润模型"),
        ("风险与合规要点如何？", ["playbook", "risk"], "知识库+规则评估"),
    ],
    "general": [
        ("需求与趋势如何？", ["hotspot", "trend"], "热点源"),
        ("竞品与价格带如何？", ["product", "price"], "真实商品搜索"),
        ("利润与风险如何？", ["profit", "playbook"], "利润模型+知识库"),
    ],
}

MIN_REAL_PRODUCTS = 20
MIN_SOURCES = 2

def build_plan(question: str, market: str = "both") -> dict:
    atype = detect_analysis_type(question)
    keyword = extract_keyword(question)
    subs = []
    for i, (sq, ev_types, sources) in enumerate(PLAN_TEMPLATES[atype["type"]]):
        subs.append({"id": f"sq-{i+1}", "question": sq, "evidence_types": ev_types,
                     "sources": sources,
                     "evidence_standard": {"min_real_products": MIN_REAL_PRODUCTS if "product" in ev_types else 0,
                                           "min_sources": MIN_SOURCES}})
    return {
        "analysis_type": atype["type"], "analysis_type_label": atype["label"],
        "matched_keywords": atype["matched_keywords"],
        "keyword": keyword, "market": market, "question": question,
        "sub_questions": subs,
        "evidence_standards": {"price_band_min_real_samples": MIN_REAL_PRODUCTS,
                               "min_independent_sources": MIN_SOURCES,
                               "real_ratio_target": 0.5},
        "stop_conditions": [
            f"真实商品样本达到 {MIN_REAL_PRODUCTS} 且来源 ≥{MIN_SOURCES} 个独立源",
            "补查轮次达到上限 2 轮",
            "真实源不可用（needs_key/unreachable）且已记录回退原因",
        ],
        "revisions": [],
    }

# ---- 竞品拆解 ----
SELLING_LEXICON = ["智能", "自动", "定时", "远程", "大容量", "静音", "防水", "便携", "折叠", "无线",
                   "快充", "续航", "杀菌", "除臭", "恒温", "感应", "磁吸", "防漏", "易清洗", "不锈钢",
                   "大屏", "语音", "APP", "app", "WiFi", "wifi", "双频", "变频", "节能", "轻量", "多功能"]
STOP_BIGRAMS = {"的", "了", "和", "与", "及", "款", "新款", "包邮", "正品", "专用", "通用", "家用"}

def _title_words(titles):
    counter = Counter()
    for t in titles:
        for w in SELLING_LEXICON:
            if w in t:
                counter[w] += 1
        chars = re.findall(r"[\u4e00-\u9fff]", t)
        for i in range(len(chars) - 1):
            bg = chars[i] + chars[i+1]
            if bg not in STOP_BIGRAMS and bg not in SELLING_LEXICON:
                counter[bg] += 1
    # 词表词优先，其次高频二元词；过滤低频噪声
    lex_hits = [(w, c) for w, c in counter.most_common() if w in SELLING_LEXICON]
    others = [(w, c) for w, c in counter.most_common() if w not in SELLING_LEXICON and c >= 2]
    merged = lex_hits + others
    return [{"word": w, "count": c} for w, c in merged[:10]]

VOC_LEXICON = {
    "质量/故障": ["坏", "故障", "质量", "做工", "破损", "裂"],
    "噪音": ["噪音", "吵", "声音大", "嗡嗡"],
    "续航/电池": ["续航", "电池", "充电", "没电"],
    "漏水/密封": ["漏", "渗水", "密封"],
    "异味": ["味道", "异味", "臭"],
    "安装/易用": ["安装", "难用", "复杂", "说明书"],
    "物流/客服": ["物流", "快递", "客服", "售后", "发货慢"],
    "价格": ["贵", "不值", "性价比低", "降价"],
}

def voc_cluster(reviews):
    if not reviews:
        return {"status": "unavailable", "reason": "评价数据不可得（详情未返回评价内容）", "clusters": []}
    clusters = []
    for label, kws in VOC_LEXICON.items():
        hits = sum(1 for r in reviews if any(k in str(r) for k in kws))
        if hits:
            clusters.append({"pain_point": label, "count": hits,
                             "share": round(hits / len(reviews), 3)})
    clusters.sort(key=lambda x: -x["count"])
    return {"status": "available", "review_count": len(reviews), "clusters": clusters}

def competitor_breakdown(products, reviews=None):
    prices = sorted(p["price_cny"] for p in products if p.get("price_cny"))
    band = price_band(products)
    histogram = []
    if prices:
        lo, hi = prices[0], prices[-1]
        width = (hi - lo) / 5 if hi > lo else 1
        for i in range(5):
            b_lo = round(lo + i * width, 2); b_hi = round(lo + (i + 1) * width, 2)
            cnt = sum(1 for p in prices if (b_lo <= p < b_hi) or (i == 4 and p == hi))
            histogram.append({"range": [b_lo, b_hi], "count": cnt})
    # Top3 集中度：有销量按销量份额，否则按店铺商品数份额（口径明示）
    shops = [p.get("shop") for p in products if p.get("shop")]
    sales_pairs = [(p.get("shop"), p["sales"]) for p in products if p.get("shop") and p.get("sales")]
    if sales_pairs:
        by_shop = Counter()
        for s, v in sales_pairs: by_shop[s] += v
        total = sum(by_shop.values()) or 1
        top3 = sum(v for _, v in by_shop.most_common(3))
        concentration = {"top3_share": round(top3 / total, 3), "basis": "sales",
                         "top_shops": [{"shop": s, "sales": v} for s, v in by_shop.most_common(3)]}
    elif shops:
        by_shop = Counter(shops)
        top3 = sum(v for _, v in by_shop.most_common(3))
        concentration = {"top3_share": round(top3 / len(shops), 3), "basis": "listing_count",
                         "top_shops": [{"shop": s, "listings": v} for s, v in by_shop.most_common(3)]}
    else:
        concentration = {"top3_share": None, "basis": "unavailable", "top_shops": []}
    return {
        "sample_count": len(products),
        "priced_count": len(prices),
        "price_band": band,
        "histogram": histogram,
        "concentration": concentration,
        "selling_points": _title_words([p.get("title", "") for p in products]),
        "voc": voc_cluster(reviews or []),
        "platforms": sorted({p.get("platform") for p in products if p.get("platform")}),
        "distinct_shops": len(set(shops)),
    }

# ---- 趋势生命周期 ----
def trend_lifecycle(hotspots):
    if not hotspots:
        return {"stage": "unknown", "velocity": None, "corroboration": None,
                "basis": "无匹配热点证据，趋势阶段不可推断"}
    vels = [h["velocity"] for h in hotspots]
    corrs = [h["corroboration_score"] for h in hotspots]
    avg_v = round(sum(vels) / len(vels), 3)
    avg_c = round(sum(corrs) / len(corrs), 3)
    missing = any(h.get("baseline_missing") for h in hotspots)
    if missing and avg_v >= 1.5:
        stage, basis = "萌芽", f"基线缺失但热度速度 {avg_v} 较高，新品类信号初现"
    elif avg_v >= 2.0 and avg_c >= 0.5:
        stage, basis = "上升", f"速度 {avg_v}（≥2）且佐证分 {avg_c}（≥0.5，多源扩散）"
    elif avg_v >= 2.0:
        stage, basis = "上升（佐证弱）", f"速度 {avg_v} 较高但佐证分仅 {avg_c}，扩散面待验证"
    elif avg_v >= 1.2:
        stage, basis = "高峰", f"速度 {avg_v} 接近 1-2 区间，热度高位运行"
    elif avg_v >= 0.8:
        stage, basis = "高峰转稳", f"速度 {avg_v} 回落至 1 附近，热度趋稳"
    else:
        stage, basis = "衰退", f"速度 {avg_v}（<0.8），热度低于 7 日基线"
    return {"stage": stage, "velocity": avg_v, "corroboration": avg_c, "basis": basis,
            "hotspot_count": len(hotspots), "baseline_missing": missing}

# ---- 风险分析 ----
SEASONALITY = [
    (["防晒", "凉席", "风扇", "泳", "冰"], "夏季强季节（5-8 月峰值，淡季需求骤降）"),
    (["暖", "加热", "羽绒", "保暖"], "冬季强季节（11-2 月峰值）"),
    (["露营", "户外", "帐篷", "折叠椅"], "春秋/夏季周末季节性（节假日峰值）"),
    (["年货", "礼盒", "红包"], "节日强季节（春节/中秋峰值）"),
]
RETURN_RISK = [
    (["鞋", "服装", "衣", "裤"], 0.25, "服饰鞋帽尺码退货高"),
    (["美妆", "护肤", "防晒"], 0.12, "美妆个护退货中等"),
    (["宠物"], 0.10, "宠物用品退货中等偏低"),
    (["汽车", "车载"], 0.08, "汽车用品退货较低"),
    (["家居", "收纳", "灯", "加湿"], 0.10, "家居小件退货中等偏低"),
]

def risk_analysis(products, breakdown, keyword, playbook_hits=None):
    prices = sorted(p["price_cny"] for p in products if p.get("price_cny"))
    if prices:
        lo = prices[0]
        low_density = round(sum(1 for p in prices if p <= lo * 1.1) / len(prices), 3)
        pw_level = "高" if low_density >= 0.3 else ("中" if low_density >= 0.15 else "低")
        price_war = {"level": pw_level, "low_price_density": low_density,
                     "basis": f"最低价 ¥{lo} 的 10% 区间内商品占比 {low_density:.0%}（{len(prices)} 个样本）"}
    else:
        price_war = {"level": "unknown", "low_price_density": None, "basis": "无真实价格样本，价格战信号不可评估"}
    season = "全年型（未命中强季节类目词）"
    for kws, label in SEASONALITY:
        if any(k in keyword for k in kws):
            season = label; break
    ret_rate, ret_note = 0.10, "通用类目经验值"
    for kws, rate, note in RETURN_RISK:
        if any(k in keyword for k in kws):
            ret_rate, ret_note = rate, note; break
    compliance = []
    for pb in (playbook_hits or []):
        if pb.get("scene") in ("compliance", "risk") or "合规" in pb.get("title", ""):
            compliance.append({"playbook_id": pb["id"], "title": pb["title"], "source_url": pb["source_url"]})
    return {
        "price_war": price_war,
        "seasonality": {"label": season, "basis": "类目词季节标记（规则）"},
        "return_risk": {"estimated_rate": ret_rate, "estimate": True, "basis": f"{ret_note}（经验估计值，非实测）"},
        "compliance_refs": compliance,
    }

# ---- 机会评分逐项解释 ----
def opportunity_explanations(candidate, breakdown=None, trend=None, evidence_ids=None):
    s = candidate["scores"]; ev = evidence_ids or []
    band = (breakdown or {}).get("price_band") or {}
    conc = (breakdown or {}).get("concentration") or {}
    def item(dim, label, reason):
        return {"dimension": dim, "label": label, "score": s[dim], "reason": reason, "evidence_ids": ev}
    return [
        item("demand", "需求", f"需求分 {s['demand']}：种子品类需求基线" + (f"；真实样本 {band.get('count')} 个" if band.get("count") else "（无真实样本佐证）")),
        item("competition", "竞争", f"竞争优势分 {s['competition']}" + (f"；Top3 集中度 {conc.get('top3_share')}（{conc.get('basis')} 口径）" if conc.get("top3_share") is not None else "；集中度不可得")),
        item("margin", "毛利", f"毛利分 {s['margin']}：毛利率 {candidate['profit']['margin_rate']:.1%}，售价 ¥{candidate['price_cny']} 成本 ¥{candidate['cost_cny']}（{candidate.get('provenance',{}).get('cost_basis','demo')} 口径）"),
        item("trend", "趋势", f"趋势分 {s['trend']}" + (f"；生命周期「{trend.get('stage')}」速度 {trend.get('velocity')}" if trend else "")),
        item("risk", "风险（安全分）", f"风险安全分 {s['risk']}：分越高风险越低"),
    ]

# ---- 置信度 ----
CONFIDENCE_WEIGHTS = {"evidence_volume": 0.20, "source_diversity": 0.20, "real_ratio": 0.25,
                      "sample_adequacy": 0.20, "challenge_penalty": 0.15}

def compute_confidence(evidence, challenges, real_product_count, min_real=MIN_REAL_PRODUCTS):
    total = len(evidence)
    real = sum(1 for e in evidence if not e.get("is_demo"))
    real_ratio = round(real / total, 3) if total else 0.0
    sources = {e.get("source") for e in evidence if e.get("source")}
    unresolved = [c for c in challenges if not c.get("resolved")]
    high_unresolved = sum(1 for c in unresolved if c.get("severity") == "high")
    med_unresolved = sum(1 for c in unresolved if c.get("severity") == "medium")
    comps = {
        "evidence_volume": {"value": round(min(1.0, total / 20), 3), "weight": CONFIDENCE_WEIGHTS["evidence_volume"],
                            "detail": f"证据 {total} 条（满分基准 20 条）"},
        "source_diversity": {"value": round(min(1.0, len(sources) / 4), 3), "weight": CONFIDENCE_WEIGHTS["source_diversity"],
                             "detail": f"独立来源 {len(sources)} 个（满分基准 4 个）"},
        "real_ratio": {"value": real_ratio, "weight": CONFIDENCE_WEIGHTS["real_ratio"],
                       "detail": f"真实证据占比 {real_ratio:.0%}（真实 {real}/{total}）"},
        "sample_adequacy": {"value": round(min(1.0, real_product_count / min_real), 3) if min_real else 1.0,
                            "weight": CONFIDENCE_WEIGHTS["sample_adequacy"],
                            "detail": f"真实商品样本 {real_product_count}/{min_real}"},
        "challenge_penalty": {"value": round(max(0.0, 1 - 0.25 * high_unresolved - 0.1 * med_unresolved), 3),
                              "weight": CONFIDENCE_WEIGHTS["challenge_penalty"],
                              "detail": f"未决质疑 {len(unresolved)} 条（高风险 {high_unresolved} 条）"},
    }
    score = round(sum(c["value"] * c["weight"] for c in comps.values()), 3)
    level = "高" if score >= 0.75 else ("中" if score >= 0.45 else "低")
    capped = False
    if real_ratio < 0.5 and level == "高":
        level = "中"; capped = True
    return {"score": score, "level": level, "components": comps,
            "real_ratio": real_ratio, "demo_ratio": round(1 - real_ratio, 3) if total else 1.0,
            "capped_by_demo_ratio": capped,
            "note": "演示数据占比过半，置信度分档封顶为「中」" if capped else "规则计算，非 LLM 自报"}

# ---- 敏感度 ----
def sensitivity(price, cost, shipping=None, fee_rate=0.08, ad_rate=0.10, return_rate=0.08,
                return_loss_rate=0.5, fixed=10000):
    shipping = round(price * 0.06, 2) if shipping is None else shipping
    denom = 1 - fee_rate - ad_rate - return_rate * return_loss_rate
    breakeven_price = round((cost + shipping) / denom, 2) if denom > 0 else None
    price_series = []
    for mult in (0.8, 0.9, 1.0, 1.1, 1.2, 1.3):
        p = round(price * mult, 2)
        r = calc_profit(p, cost, round(p * 0.06, 2), fee_rate, ad_rate, return_rate, return_loss_rate, fixed)
        price_series.append({"price": p, "unit_profit": r["unit_profit"], "margin_rate": r["margin_rate"]})
    ad_series = []
    for ad in (0.0, 0.05, 0.10, 0.15, 0.20, 0.25, 0.30):
        r = calc_profit(price, cost, shipping, fee_rate, ad, return_rate, return_loss_rate, fixed)
        ad_series.append({"ad_rate": ad, "unit_profit": r["unit_profit"], "margin_rate": r["margin_rate"]})
    ret_series = []
    for ret in (0.0, 0.05, 0.10, 0.15, 0.20, 0.25, 0.30):
        r = calc_profit(price, cost, shipping, fee_rate, ad_rate, ret, return_loss_rate, fixed)
        ret_series.append({"return_rate": ret, "unit_profit": r["unit_profit"], "margin_rate": r["margin_rate"]})
    base = calc_profit(price, cost, shipping, fee_rate, ad_rate, return_rate, return_loss_rate, fixed)
    return {"base": {"price": price, "cost": cost, "shipping": shipping, "fee_rate": fee_rate,
                     "ad_rate": ad_rate, "return_rate": return_rate, "unit_profit": base["unit_profit"],
                     "margin_rate": base["margin_rate"]},
            "breakeven_price": breakeven_price,
            "price_series": price_series, "ad_series": ad_series, "return_series": ret_series}
