"""选品分析（企业级可信化）。

真实路径（use_real=True）：
- 候选由真实搜索结果按标题聚类聚合生成，无真实结果返回数据不足，
  不回退种子候选、不回退演示价格。
- 五维评分全部由真实信号计算；无信号维度明示缺失（null +
  missing_signals）并降低置信度，不填常数。
- 利润使用商家成本配置（merchant_config）；无带价样本或无拿货价
  时拒绝 go 结论，候选结论为 insufficient_data 并列明缺失项。

离线种子模式（use_real=False）：显式选择才启用，仅供评估确定性
用途，结论标注非真实市场数据。
"""
import hashlib
import math
import re
from collections import Counter

from ..seed import CANDIDATES_RAW, KEYWORD_MAP
from ..sources.evidence_truth import TIER_WEB_EXTRACTED, tier_for_product
from . import merchant_config

DEFAULT_WEIGHTS = {"demand": 0.25, "competition": 0.20, "margin": 0.25, "trend": 0.15, "risk": 0.15}
MIN_PRICED_SAMPLES = 3
GO_CONFIDENCE_MIN = 0.5
CLUSTER_JACCARD_MIN = 0.35

_TITLE_STOPWORDS = ("包邮", "新款", "热卖", "爆款", "厂家直销", "现货", "批发", "特价",
                    "促销", "官方", "正品", "旗舰", "同款", "网红", "升级款", "新品")


def calc_profit(price, cost, shipping=0, fee_rate=0, ad_rate=0, return_rate=0, return_loss_rate=0, fixed=0):
    platform_fee = price * fee_rate
    ad_cost = price * ad_rate
    return_loss = price * return_rate * return_loss_rate
    unit = price - cost - shipping - platform_fee - ad_cost - return_loss
    margin_rate = unit / price if price else 0
    breakeven = int(math.ceil(fixed / unit)) if unit > 0 else None
    return {"unit_profit": round(unit, 2), "margin_rate": round(margin_rate, 4),
            "breakeven_units": breakeven, "loss_warning": unit <= 0,
            "assumptions": {"shipping_cny": round(shipping, 2),
                            "platform_fee_rate": fee_rate, "ad_rate": ad_rate,
                            "return_rate": return_rate,
                            "return_loss_rate": return_loss_rate,
                            "fixed_cost_cny": fixed},
            "breakdown": {"price": round(price, 2), "cost": round(cost, 2), "shipping": round(shipping, 2),
                          "platform_fee": round(platform_fee, 2), "ad_cost": round(ad_cost, 2),
                          "return_loss": round(return_loss, 2)}}


def margin_score(margin_rate):
    return round(max(0.0, min(100.0, margin_rate * 200)), 2)


def normalize_weights(w):
    s = sum(w.values())
    if s <= 0:
        return dict(DEFAULT_WEIGHTS)
    return {k: round(v / s, 4) for k, v in w.items()}


def _percentile(sorted_vals, q):
    if not sorted_vals:
        return None
    idx = min(len(sorted_vals) - 1, max(0, math.ceil(q * len(sorted_vals)) - 1))
    return sorted_vals[idx]


def price_band(products):
    prices = sorted(p["price_cny"] for p in products if p.get("price_cny"))
    if not prices:
        return None
    return {"min": prices[0], "p25": _percentile(prices, 0.25), "median": _percentile(prices, 0.5),
            "p75": _percentile(prices, 0.75), "max": prices[-1], "count": len(prices)}


def _clean_title(title):
    t = title or ""
    for w in _TITLE_STOPWORDS:
        t = t.replace(w, "")
    # 去掉拉丁品牌名与型号编码（如 Chanyoung、CZ001），避免聚类被品牌打碎
    t = re.sub(r"[a-zA-Z][a-zA-Z0-9]*", "", t)
    t = re.sub(r"[^0-9a-zA-Z\u4e00-\u9fff]+", "", t)
    return t


def _title_tokens(title):
    t = _clean_title(title)
    if len(t) < 2:
        return {t} if t else set()
    return {t[i:i + 2] for i in range(len(t) - 1)}


def _jaccard(a, b):
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def cluster_products(products):
    """真实商品按标题相似度贪心聚类。返回簇列表（每簇含 products/tokens）。"""
    clusters = []
    for p in products:
        toks = _title_tokens(p.get("title", ""))
        best, best_sim = None, 0.0
        for cl in clusters:
            sim = _jaccard(toks, cl["tokens"])
            if sim > best_sim:
                best, best_sim = cl, sim
        if best is not None and best_sim >= CLUSTER_JACCARD_MIN:
            best["products"].append(p)
            best["tokens"] |= toks
        else:
            clusters.append({"products": [p], "tokens": set(toks)})
    return clusters


def _cluster_name(cluster):
    titles = [(_clean_title(p.get("title", "")), p) for p in cluster["products"]]
    titles = [(t, p) for t, p in titles if t]
    if not titles:
        return "未命名商品簇"
    priced = [(t, p) for t, p in titles if p.get("price_cny")]
    pool = priced or titles
    pool.sort(key=lambda x: x[1].get("price_cny") or 0)
    rep = pool[len(pool) // 2][0]
    return rep[:24]


def _cluster_stats(cluster):
    ps = cluster["products"]
    priced = [p for p in ps if p.get("price_cny")]
    shops = [p.get("shop") for p in ps if p.get("shop")]
    platforms = sorted({p.get("platform") for p in ps if p.get("platform")})
    sales_vals = [p["sales"] for p in ps if p.get("sales") is not None]
    return {
        "count": len(ps),
        "priced_count": len(priced),
        "priced_ratio": round(len(priced) / len(ps), 4) if ps else 0.0,
        "shop_count": len(set(shops)),
        "shop_coverage": round(len(shops) / len(ps), 4) if ps else 0.0,
        "platforms": platforms,
        "sales_total": sum(sales_vals) if sales_vals else None,
        "price_band": price_band(ps),
        "shops": shops,
    }


def _demand_signal(stats, demand_ev):
    comps, missing = {}, []
    comps["sample"] = (min(1.0, stats["count"] / 20.0), 0.40)
    if stats["sales_total"] is not None:
        comps["sales"] = (min(1.0, math.log10(1 + stats["sales_total"]) / 4.0), 0.35)
    else:
        missing.append("销量数据")
    if demand_ev:
        play = demand_ev.get("total_play_top") or 0
        num = demand_ev.get("num_results") or 0
        comps["bilibili"] = (0.5 * min(1.0, math.log10(1 + play) / 6.0) + 0.5 * min(1.0, num / 1000.0), 0.25)
    else:
        missing.append("需求证据（B站）")
    wsum = sum(w for _, w in comps.values())
    score = round(100 * sum(v * w for v, w in comps.values()) / wsum, 2)
    return score, missing, {k: round(v, 4) for k, (v, _) in comps.items()}


def _competition_signal(stats):
    shops = stats["shops"]
    if len(shops) < 2:
        return None, ["店铺数据"], {}
    counts = Counter(shops)
    total = sum(counts.values())
    top3 = sum(n for _, n in counts.most_common(3)) / total
    distinct_ratio = len(counts) / stats["count"] if stats["count"] else 0
    score = round(100 * (0.55 * (1 - top3) + 0.45 * min(1.0, distinct_ratio)), 2)
    return score, [], {"top3_shop_share": round(top3, 4), "distinct_shops": len(counts),
                        "distinct_ratio": round(distinct_ratio, 4)}


def _trend_signal(keyword, demand_ev):
    try:
        from .hotspots import list_hotspots
        kw_tokens = _title_tokens(keyword)
        matched = []
        for h in list_hotspots("all", 1, 100)["items"]:
            if h.get("is_demo"):
                continue
            if _jaccard(kw_tokens, _title_tokens(h.get("topic", ""))) >= 0.2 or keyword in (h.get("topic") or ""):
                matched.append(h)
        if matched:
            v = sum(h["velocity"] for h in matched) / len(matched)
            return round(max(0.0, min(100.0, 50 + (v - 1) * 30)), 2), [], \
                {"source": "hotspot_velocity", "velocity": round(v, 3), "matched": len(matched)}
    except Exception:
        pass
    if demand_ev:
        play = demand_ev.get("total_play_top") or 0
        num = demand_ev.get("num_results") or 0
        score = round(100 * (0.6 * min(1.0, math.log10(1 + play) / 6.0) + 0.4 * min(1.0, num / 1000.0)), 2)
        return score, [], {"source": "bilibili_demand", "num_results": num, "total_play_top": play}
    return None, ["趋势信号（热点/需求）"], {}


def _risk_signal(stats):
    completeness = 0.5 * stats["priced_ratio"] + 0.5 * stats["shop_coverage"]
    band = stats["price_band"]
    missing = []
    if band and band["count"] >= 3 and band["median"]:
        iqr_ratio = (band["p75"] - band["p25"]) / band["median"]
        disp_score = 1 - min(1.0, iqr_ratio)
        score = round(100 * (0.5 * disp_score + 0.5 * completeness), 2)
        detail = {"iqr_ratio": round(iqr_ratio, 4), "completeness": round(completeness, 4)}
    else:
        missing.append("价格离散度（带价样本<3）")
        score = round(100 * completeness * 0.7, 2)
        detail = {"completeness": round(completeness, 4)}
    return score, missing, detail


def _resolve_cost(candidate_name, category, platforms, factory):
    """返回 (cost, cost_basis, cost_detail, cfg, rate_missing_labels)。"""
    cfg, matched_by = None, None
    missing_fields = [f for f in merchant_config.COST_FIELDS if f != "shipping_rate"]
    for pf in (platforms or [""]):
        res = merchant_config.resolve(pf, category, candidate_name)
        if res["config"] is not None:
            cfg, matched_by, missing_fields = res["config"], res["matched_by"], res["missing_fields"]
            break
    labels = merchant_config.FIELD_LABELS
    rate_missing = [labels[f] for f in missing_fields]
    if cfg is not None and cfg.get("purchase_cost_cny") is not None:
        src = cfg.get("source")
        basis = ("merchant_csv" if src == "csv_import"
                 else "merchant_default" if src == "default"
                 else "merchant_manual")
        detail = {"source": cfg.get("source"), "matched_by": matched_by,
                  "config_id": cfg.get("id"), "supplier": cfg.get("supplier"),
                  "platform": cfg.get("platform"), "category": cfg.get("category")}
        return float(cfg["purchase_cost_cny"]), basis, detail, cfg, rate_missing
    if factory and factory.get("available") and factory.get("median_price_cny"):
        detail = {"source": "1688", "matched_by": "factory_median", "count": factory.get("count")}
        return float(factory["median_price_cny"]), "factory_1688", detail, cfg, rate_missing
    detail = {"source": None, "matched_by": matched_by,
              "config_id": cfg.get("id") if cfg else None}
    return None, "missing", detail, cfg, rate_missing


def _profit_with_config(price, cost, cfg, budget_cny):
    """按商家配置算利润；缺失费率按 0 计算但列入 assumptions_missing 并封顶结论。"""
    missing = []
    shipping = merchant_config.shipping_for(cfg, price)
    if shipping is None:
        shipping = 0.0
        missing.append("运费")
    rates = {}
    for f in merchant_config.RATE_FIELDS:
        v = cfg.get(f) if cfg else None
        if v is None:
            rates[f] = 0.0
            missing.append(merchant_config.FIELD_LABELS[f])
        else:
            rates[f] = float(v)
    profit = calc_profit(price, cost, shipping, rates["platform_fee_rate"], rates["ad_rate"],
                         rates["return_rate"], rates["return_loss_rate"], budget_cny)
    profit["assumptions_missing"] = missing
    return profit, missing


def _confidence(stats, scores, cost_basis, rate_missing):
    avail = sum(1 for v in scores.values() if v is not None)
    signal_cov = avail / len(scores)
    sample_adq = min(1.0, stats["priced_count"] / 10.0)
    cost_comp = 0.0 if cost_basis == "missing" else max(0.0, 1 - 0.15 * len(rate_missing))
    if cost_basis == "merchant_default":
        # 默认成本未经商家确认：成本完整度打六折，结论置信度相应下调。
        cost_comp *= 0.6
    conf = 0.30 * sample_adq + 0.25 * signal_cov + 0.25 * cost_comp + 0.20 * stats["priced_ratio"]
    return round(conf, 3)


def _fetch_real(keyword, market, force_refresh=False):
    """经 DomesticPriceProvider 回退链取真实商品（perf-2026-12-14 三路并行）。
    返回 (retail_products, data_status, error, factory, data_notes, demand, provider, source_status)。
    零售源/1688 工厂源/B站需求证据互不依赖，并行拉取；单路失败降级为该路缺失。"""
    from concurrent.futures import ThreadPoolExecutor

    from ..sources import domestic_price
    factory = {"available": False, "median_price_cny": None, "count": 0,
               "price_note": "1688 工厂价不可得（官方 API 需企业认证，needs_license；批发价走商家成本配置）"}

    def _demand():
        if market not in ("domestic", "both"):
            return None
        try:
            from ..sources import bilibili_demand
            return bilibili_demand.search_demand(keyword, limit=5)
        except Exception:
            return None

    if market == "cross_border":
        return [], "unreachable_fallback", "跨境真实商品源未接入（Sorftime needs_key），覆盖有限", \
            factory, ["跨境真实商品源未接入"], _demand(), None, []

    from concurrent.futures import TimeoutError as _FuturesTimeout
    pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix="cp-sel-fetch")
    try:
        f_retail = pool.submit(domestic_price.search_with_fallback, keyword, platform=None, limit=50, force_refresh=force_refresh)
        f_factory = pool.submit(domestic_price.search_with_fallback, keyword, platform="1688", limit=20, force_refresh=force_refresh)
        f_demand = pool.submit(_demand)
        res = f_retail.result()
        fac = f_factory.result()
        try:
            # 需求证据是辅助信号：等待上限 6 秒，超时降级为缺失，不拖住选品结论
            demand = f_demand.result(timeout=6.0)
        except _FuturesTimeout:
            demand = None
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    products = [p for p in res["items"] if p.get("platform") != "1688"]
    if fac["items"]:
        band = price_band(fac["items"])
        factory = {"available": True, "median_price_cny": band["median"] if band else None,
                   "count": len(fac["items"]), "price_note": "工厂价口径（1688 批发/工厂报价，非终端零售价）"}
    return products, res["data_status"], res["error"], factory, res.get("data_notes", []), \
        demand, res.get("provider"), res.get("source_status", [])


def _analyze_real(keyword, market, budget_cny, w, force_refresh=False):
    products, data_status, real_error, factory, data_notes, demand_ev, provider, source_status = _fetch_real(keyword, market, force_refresh=force_refresh)
    band = price_band(products) if products else None
    fetched_at = products[0]["fetched_at"] if products else None
    clusters = cluster_products(products) if products else []
    trend_score, trend_missing, trend_detail = _trend_signal(keyword, demand_ev)

    out = []
    missing_union = []
    for cl in clusters:
        stats = _cluster_stats(cl)
        name = _cluster_name(cl)
        price = float(stats["price_band"]["median"]) if stats["price_band"] else None
        cost, cost_basis, cost_detail, cfg, rate_missing = _resolve_cost(
            name, keyword, stats["platforms"], factory)

        d_score, d_missing, d_detail = _demand_signal(stats, demand_ev)
        c_score, c_missing, c_detail = _competition_signal(stats)
        r_score, r_missing, r_detail = _risk_signal(stats)
        missing_signals = d_missing + c_missing + trend_missing + r_missing

        profit = {"unit_profit": None, "margin_rate": None, "breakeven_units": None,
                  "loss_warning": None, "assumptions_missing": []}
        m_score = None
        if price is not None and cost is not None:
            profit, rate_missing = _profit_with_config(price, cost, cfg, budget_cny)
            m_score = margin_score(profit["margin_rate"])
        elif cost is None:
            missing_signals.append("拿货价")
        if stats["priced_count"] < MIN_PRICED_SAMPLES:
            missing_signals.append("带价商品样本")

        scores = {"demand": d_score, "competition": c_score, "margin": m_score,
                  "trend": trend_score, "risk": r_score}
        avail = {k: v for k, v in scores.items() if v is not None}
        if avail:
            wsum = sum(w[k] for k in avail)
            total = round(sum(avail[k] * w[k] for k in avail) / wsum, 2) if wsum else None
        else:
            total = None
        conf = _confidence(stats, scores, cost_basis, rate_missing)

        if stats["priced_count"] < MIN_PRICED_SAMPLES or cost is None or total is None:
            verdict = "insufficient_data"
            approval = "not_required"
        elif total >= 70 and profit["margin_rate"] is not None and profit["margin_rate"] >= 0.25 \
                and conf >= GO_CONFIDENCE_MIN and not rate_missing:
            verdict, approval = "go", "pending_approval"
        elif total >= 55:
            verdict, approval = "watch", "not_required"
        else:
            verdict, approval = "no_go", "not_required"

        # 真实性硬门（候选层）：带价样本全部为网页抽取·待核验时，
        # 价格数字未经 API 直连源交叉核验，go 不可达，最高 watch
        # （待核验）；与直连源样本混合时等级为已交叉核验。
        _priced_items = [p for p in cl["products"] if p.get("price_cny")]
        _web_priced = sum(1 for p in _priced_items
                          if tier_for_product(p) == TIER_WEB_EXTRACTED)
        _verified_priced = len(_priced_items) - _web_priced
        _truth_capped = False
        if verdict == "go" and _priced_items and _verified_priced == 0:
            verdict, approval = "watch", "not_required"
            _truth_capped = True
        _conclusion_grade = ("pending_verification"
                             if _priced_items and _verified_priced == 0
                             else "cross_verified" if _web_priced else "verified")

        miss_txt = "、".join(sorted(set(missing_signals + rate_missing)))
        if verdict == "insufficient_data":
            reason = (f"数据不足，拒绝结论：带价样本 {stats['priced_count']} 个、样本共 {stats['count']} 个；"
                      f"缺失：{miss_txt or '关键信号'}。补齐后重跑分析。")
        else:
            reason = (f"总分 {total}，毛利率 {profit['margin_rate']:.1%}，单件利润 ¥{profit['unit_profit']}，"
                      f"回本 {profit['breakeven_units']} 单；置信度 {conf}；样本 {stats['count']} 个"
                      f"（带价 {stats['priced_count']}），售价取簇价格带中位 ¥{price}；"
                      f"成本口径：{cost_basis}。")
            if cost_basis == "merchant_default":
                reason += " 使用默认成本参数（待确认），置信度已下调；请在管理后台确认真实拿货价后重跑。"
            if _truth_capped:
                reason += (f" 价格样本全部为网页抽取·待核验（crawl4ai，{_web_priced} 条），"
                           "未经 API 直连源交叉核验，结论最高 watch（待核验）；"
                           "配置联盟 API 等直连源取数后重跑可复评 go。")
            elif _web_priced:
                reason += (f" 价格样本含网页抽取·待核验 {_web_priced} 条，"
                           f"已与 API 直连样本 {_verified_priced} 条交叉核验。")
            if miss_txt:
                reason += f" 缺失信号：{miss_txt}。"
        for m in missing_signals + rate_missing:
            if m not in missing_union:
                missing_union.append(m)

        cid = "cand-" + hashlib.md5((" ".join(sorted(cl["tokens"]))).encode()).hexdigest()[:8]
        out.append({
            "id": cid, "name": name, "category": keyword, "market": "domestic",
            "platforms": stats["platforms"], "price_cny": price, "cost_cny": cost,
            "scores": scores, "total_score": total, "confidence": conf,
            "cost_note": "使用默认成本参数（待确认）" if cost_basis == "merchant_default" else None,
            "missing_signals": sorted(set(missing_signals)),
            "signal_detail": {"demand": d_detail, "competition": c_detail,
                              "trend": trend_detail, "risk": r_detail},
            "sample_count": stats["count"], "priced_count": stats["priced_count"],
            "shop_count": stats["shop_count"], "price_band": stats["price_band"],
            "profit": {"unit_profit": profit["unit_profit"], "margin_rate": profit["margin_rate"],
                       "breakeven_units": profit["breakeven_units"],
                       "assumptions": profit.get("assumptions", {}),
                       "assumptions_missing": profit.get("assumptions_missing", [])},
            "verdict": verdict, "verdict_reason": reason, "approval_status": approval,
            "is_demo": False,
            "conclusion_grade": _conclusion_grade,
            "provenance": {"source": provider or "real", "is_demo": False, "fetched_at": fetched_at,
                           "sample_count": stats["count"], "priced_count": stats["priced_count"],
                           "price_basis": "real_median" if price is not None else "missing",
                           "cost_basis": cost_basis, "cost_detail": cost_detail,
                           "truth_tiers": sorted({tier_for_product(p) for p in cl["products"]}),
                           "web_extracted_priced": _web_priced,
                           "verified_priced": _verified_priced,
                           "conclusion_grade": _conclusion_grade,
                           "price_note": "簇内真实商品价格带中位（终端零售价口径）" if price is not None else "无带价样本"},
        })
    out.sort(key=lambda x: (x["total_score"] is None, -(x["total_score"] or 0)))

    priced_total = sum(1 for p in products if p.get("price_cny"))
    if not products:
        missing_union = ["真实商品样本"] + [m for m in missing_union if m != "真实商品样本"]
        if real_error:
            missing_union.append(f"真实源状态：{real_error}")
    elif priced_total == 0 and "带价商品样本" not in missing_union:
        missing_union.insert(0, "带价商品样本")
    selection_status = "ok" if any(c["verdict"] in ("go", "watch", "no_go") for c in out) else "insufficient_data"

    result = {"keyword": keyword, "market": market, "weights_used": w, "candidates": out,
              "use_real": True, "data_status": data_status, "fallback_demo": False,
              "selection_status": selection_status, "missing_items": missing_union,
              "real_products": products[:30], "price_band": band, "factory_price": factory,
              "data_notes": data_notes, "source_status": source_status,
              "demand_evidence": ({"num_results": demand_ev["num_results"],
                                   "num_results_capped": demand_ev["num_results_capped"],
                                   "total_play_top": demand_ev["total_play_top"],
                                   "top_videos": demand_ev["videos"][:3],
                                   "note": demand_ev["note"]} if demand_ev else None)}
    # 快拉数据时间：全部真实样本最旧 fetched_at（诚实下限）+ 逐源缓存命中汇总
    _times = [str(p.get("fetched_at")) for p in products if p.get("fetched_at")]
    result["data_time"] = min(_times) if _times else None
    result["source_cache"] = {
        "hit_sources": [s["source"] for s in source_status if s.get("cached")],
        "live_sources": [s["source"] for s in source_status
                         if s.get("status") == "ok" and not s.get("cached")],
    }
    if real_error:
        result["real_error"] = real_error
    if selection_status == "insufficient_data":
        result["insufficient_note"] = ("真实数据不足以支撑选品结论（不回退演示）：缺失 "
                                       + "、".join(missing_union) + "。补齐后重跑分析。")
    return result


def _analyze_seed(keyword, market, budget_cny, w):
    """use_real=False 显式离线模式：种子候选仅供评估确定性，标注非真实结论。

    去 Mock 门控（enterprise-pg-demock B 线）：生产 profile（演示种子关）下
    离线种子模式直接拒绝出候选，返回 insufficient_data 并明示缺失真实样本，
    产品路径不出现任何种子候选。
    """
    from ..config import seed_demo_enabled
    if not seed_demo_enabled():
        return {"keyword": keyword, "market": market, "weights_used": w, "candidates": [],
                "use_real": False, "data_status": "insufficient_data", "fallback_demo": False,
                "selection_status": "insufficient_data", "missing_items": ["真实商品样本"],
                "insufficient_note": "生产环境已禁用离线种子模式：真实数据不足以支撑选品结论，缺失 真实商品样本。补齐后重跑分析。",
                "real_products": [], "price_band": None, "factory_price": None,
                "data_notes": ["生产 profile 下离线种子模式已禁用（CP_SEED_DEMO 关），请接通真实商品数据源或录入供应商报价"],
                "demand_evidence": None}
    cats, matched = [], False
    for kw, cs in KEYWORD_MAP.items():
        if kw in keyword:
            matched = True
            for c in cs:
                if c not in cats:
                    cats.append(c)
    pool = CANDIDATES_RAW if not matched else [c for c in CANDIDATES_RAW if c[1] in cats]
    if market in ("cross_border", "domestic"):
        pool = [c for c in pool if c[2] == market]
    out = []
    for i, (name, cat, mkt, platforms, price, cost, demand, comp, trend, risk) in enumerate(pool):
        eff_price, eff_cost = float(price), float(cost)
        cfg_cost, cost_basis, cost_detail, cfg, rate_missing = _resolve_cost(name, cat, platforms, None)
        if cfg_cost is not None:
            eff_cost = cfg_cost
            profit, rate_missing = _profit_with_config(eff_price, eff_cost, cfg, budget_cny)
        else:
            cost_basis = "demo_estimate"
            profit = calc_profit(eff_price, eff_cost, round(eff_price * 0.06, 2), 0.08, 0.10, 0.08, 0.5, budget_cny)
            profit["assumptions_missing"] = ["拿货价", "运费", "平台扣点", "广告占比", "退货率"]
        scores = {"demand": float(demand), "competition": float(comp),
                  "margin": margin_score(profit["margin_rate"]), "trend": float(trend), "risk": float(risk)}
        total = round(sum(scores[k] * w[k] for k in scores), 2)
        if total >= 70 and profit["margin_rate"] >= 0.25:
            verdict = "go"
        elif total >= 55:
            verdict = "watch"
        else:
            verdict = "no_go"
        reason = (f"总分 {total}，毛利率 {profit['margin_rate']:.1%}，单件利润 ¥{profit['unit_profit']}，"
                  f"回本 {profit['breakeven_units']} 单；需求 {scores['demand']}、竞争优势 {scores['competition']}。"
                  "（离线种子模式：演示品类库，非真实市场结论）")
        out.append({"id": f"cand-{i + 1}", "name": name, "category": cat, "market": mkt,
                    "platforms": platforms, "price_cny": eff_price, "cost_cny": eff_cost,
                    "scores": scores, "total_score": total, "confidence": 0.0,
                    "missing_signals": ["真实商品样本", "真实信号"],
                    "profit": {"unit_profit": profit["unit_profit"], "margin_rate": profit["margin_rate"],
                               "breakeven_units": profit["breakeven_units"],
                               "assumptions": profit.get("assumptions", {}),
                               "assumptions_missing": profit.get("assumptions_missing", [])},
                    "verdict": verdict, "verdict_reason": reason,
                    "approval_status": "pending_approval" if verdict == "go" else "not_required",
                    "is_demo": True,
                    "provenance": {"source": "seed_offline", "is_demo": True, "fetched_at": None,
                                   "sample_count": 0, "price_basis": "demo", "cost_basis": cost_basis,
                                   "cost_detail": cost_detail,
                                   "price_note": "离线种子模式（use_real=false 显式选择），非真实市场数据"}})
    out.sort(key=lambda x: x["total_score"], reverse=True)
    return {"keyword": keyword, "market": market, "weights_used": w, "candidates": out,
            "use_real": False, "data_status": "demo_only", "fallback_demo": False,
            "selection_status": "offline_seed", "missing_items": ["真实商品样本"],
            "real_products": [], "price_band": None, "factory_price": None,
            "data_notes": ["离线种子模式（use_real=false）：候选与分数来自演示品类库，仅供评估确定性用途"],
            "demand_evidence": None}


# ---- 选品结果缓存（perf-2026-12-14）：缓存优先 + 过期后台刷新（SWR）----
# 新鲜期（默认 120s）直接出缓存；过期但未超陈旧上限（默认 1800s）先出旧结果并
# 标注 stale + 后台单飞刷新；force_refresh 强制重算。结果带 cache.data_time
# 供前端明示数据时间，绝不把旧数据冒充实时。
import copy as _copy
import json as _json
import os as _os
import threading as _threading
import time as _time
from datetime import datetime as _datetime, timezone as _timezone

_cache_lock = _threading.Lock()
_result_cache = {}   # key -> (computed_at_epoch, result)
_refreshing = set()  # 正在后台刷新的 key（单飞）


def _cache_fresh_s():
    try:
        return max(0.0, float(_os.environ.get("CP_SELECTION_CACHE_FRESH_S", "120")))
    except ValueError:
        return 120.0


def _cache_stale_s():
    try:
        return max(_cache_fresh_s(), float(_os.environ.get("CP_SELECTION_CACHE_STALE_S", "1800")))
    except ValueError:
        return 1800.0


def _cache_key(keyword, market, budget_cny, w):
    # 按 DB 路径隔离（与 perf_cache 同口径）：商家成本配置随库变化，
    # 不同库的同词结果不可混用；测试 tmp 库互不污染。
    from ..config import db_path, db_identity
    from .. import db as _db
    return _json.dumps({"db": db_identity(), "g": _db.schema_generation(),
                        "k": keyword, "m": market,
                        "b": budget_cny, "w": w},
                       ensure_ascii=False, sort_keys=True)


def _with_cache_meta(result, computed_at, hit, stale, refreshing):
    out = _copy.deepcopy(result)
    out["cache"] = {
        "hit": hit, "stale": stale, "refreshing": refreshing,
        "data_time": _datetime.fromtimestamp(computed_at, _timezone.utc).isoformat(),
        "age_s": round(max(0.0, _time.time() - computed_at), 1),
    }
    return out


def _compute_and_store(key, keyword, market, budget_cny, w, force_refresh=False):
    result = _analyze_real(keyword, market, budget_cny, w, force_refresh=force_refresh)
    computed_at = _time.time()
    with _cache_lock:
        _result_cache[key] = (computed_at, result)
        _refreshing.discard(key)
    return computed_at, result


def _background_refresh(key, keyword, market, budget_cny, w):
    with _cache_lock:
        if key in _refreshing:
            return
        _refreshing.add(key)

    def _run():
        try:
            _compute_and_store(key, keyword, market, budget_cny, w)
        except Exception:
            with _cache_lock:
                _refreshing.discard(key)

    _threading.Thread(target=_run, daemon=True, name="cp-sel-refresh").start()


_inflight = {}  # key -> threading.Event（冷计算单飞：并发同词共享一次拉源）


def _compute_single_flight(key, keyword, market, budget_cny, w, force_refresh=False):
    with _cache_lock:
        event = _inflight.get(key)
        if event is None:
            event = _threading.Event()
            _inflight[key] = event
            owner = True
        else:
            owner = False
    if not owner:
        # 已有同词计算在途：等它落缓存后直接复用，不重复拉源
        event.wait(timeout=60)
        with _cache_lock:
            hit = _result_cache.get(key)
        if hit is not None:
            computed_at, result = hit
            return _with_cache_meta(result, computed_at, True,
                                    _time.time() - computed_at > _cache_fresh_s(),
                                    False)
    try:
        computed_at, result = _compute_and_store(key, keyword, market, budget_cny, w, force_refresh=force_refresh)
        return _with_cache_meta(result, computed_at, False, False, False)
    finally:
        with _cache_lock:
            _inflight.pop(key, None)
        event.set()


def analyze(keyword, market="both", budget_cny=10000, weights=None, use_real=True,
            force_refresh=False):
    w = normalize_weights(weights or dict(DEFAULT_WEIGHTS))
    if not use_real:
        return _analyze_seed(keyword, market, budget_cny, w)
    key = _cache_key(keyword, market, budget_cny, w)
    if not force_refresh:
        with _cache_lock:
            hit = _result_cache.get(key)
        if hit is not None:
            computed_at, result = hit
            age = _time.time() - computed_at
            if age <= _cache_fresh_s():
                return _with_cache_meta(result, computed_at, True, False, False)
            if age <= _cache_stale_s():
                _background_refresh(key, keyword, market, budget_cny, w)
                return _with_cache_meta(result, computed_at, True, True, True)
    return _compute_single_flight(key, keyword, market, budget_cny, w, force_refresh=force_refresh)


def prewarm_selection(keywords, market="both", budget_cny=10000):
    """预热关注词候选池：后台逐词重算并写入缓存（启动/定时调用，不阻塞请求）。"""
    w = normalize_weights(dict(DEFAULT_WEIGHTS))

    def _run():
        for kw in keywords:
            kw = (kw or "").strip()
            if len(kw) < 2:
                continue
            try:
                _compute_and_store(_cache_key(kw, market, budget_cny, w),
                                   kw, market, budget_cny, w)
            except Exception:
                continue

    _threading.Thread(target=_run, daemon=True, name="cp-sel-prewarm").start()
