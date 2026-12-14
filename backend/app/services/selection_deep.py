"""选品深化（deep-selection）：价格分布/空白带、多关键词对比、
结论敏感度、历史结论联动。

口径纪律（与 selection.py 一致）：
- 全部结论由真实样本/商家参数确定性计算，不编造、不回退演示数据；
  带价样本<3、缺拿货价等情形返回 insufficient_data 并列明缺失项。
- 空白价格带是「样本内未观察到」的描述，必须带样本量口径，
  不得读作市场断言。
- 敏感度复用 selection.calc_profit 与既有 Go/No-Go 口径
  （总分≥70、毛利率≥25%、置信度≥0.5、成本口径齐全）。
- 历史联动只读查询 cases + case_outcomes，命中口径与
  review.hit_rate 一致（go 且回填实际毛利为正为命中）。
"""
import math

from .selection import (GO_CONFIDENCE_MIN, MIN_PRICED_SAMPLES, analyze,
                        calc_profit, margin_score, normalize_weights,
                        price_band)

SPARSE_SHARE_MAX = 0.05  # 稀疏带：有样本但占比 <5%
DEFAULT_BUCKET_COUNT = 8
SCORE_KEYS = ("demand", "competition", "margin", "trend", "risk")
VERDICT_TIER = {"go": 0, "watch": 1, "no_go": 2, "insufficient_data": 3}
GO_TOTAL_MIN = 70
GO_MARGIN_MIN = 0.25
WATCH_TOTAL_MIN = 55


# ---------------------------------------------------------------- 价格分布

def _bucket_edges(prices, bucket_count):
    lo, hi = prices[0], prices[-1]
    if hi <= lo:
        return [(lo, hi)]
    width = (hi - lo) / bucket_count
    edges = []
    for i in range(bucket_count):
        low = lo + i * width
        high = hi if i == bucket_count - 1 else lo + (i + 1) * width
        edges.append((round(low, 2), round(high, 2)))
    return edges


def _bucket_index(price, edges):
    for i, (low, high) in enumerate(edges):
        if i == len(edges) - 1:
            if low <= price <= high:
                return i
        elif low <= price < high:
            return i
    return len(edges) - 1


def price_distribution(products, bucket_count=DEFAULT_BUCKET_COUNT):
    """竞品价格分布：等宽分桶直方 + 空白/稀疏价格带识别。

    products 为真实商品列表（含 price_cny/shop/platform 字段）。
    带价样本<MIN_PRICED_SAMPLES 时拒绝分布结论。
    """
    products = products or []
    priced = [p for p in products if p.get("price_cny")]
    band = price_band(products) if products else None
    basis = {
        "sample_total": len(products),
        "priced_count": len(priced),
        "priced_ratio": round(len(priced) / len(products), 4) if products else 0.0,
        "price_band": band,
        "min_priced_samples": MIN_PRICED_SAMPLES,
        "sparse_share_max": SPARSE_SHARE_MAX,
        "note": "空白/稀疏判定基于当前真实样本的带价子集（样本内未观察到），"
                "样本量越小，空白带越可能只是采样未覆盖，不构成市场断言。",
    }
    if len(priced) < MIN_PRICED_SAMPLES:
        return {
            "status": "insufficient_data",
            "buckets": [],
            "blank_bands": [],
            "sparse_bands": [],
            "basis": basis,
            "missing_items": ["带价商品样本"],
            "insufficient_note": (
                f"带价样本 {len(priced)} 个（共 {len(products)} 个样本），"
                f"少于 {MIN_PRICED_SAMPLES} 个，拒绝价格分布与空白带结论；"
                "补齐带价样本后重跑。"),
        }

    prices = sorted(float(p["price_cny"]) for p in priced)
    edges = _bucket_edges(prices, max(1, int(bucket_count)))
    buckets = []
    for i, (low, high) in enumerate(edges):
        members = [p for p in priced if _bucket_index(float(p["price_cny"]), edges) == i]
        shops = {p.get("shop") for p in members if p.get("shop")}
        share = round(len(members) / len(priced), 4)
        if not members:
            kind = "blank"
        elif share < SPARSE_SHARE_MAX:
            kind = "sparse"
        else:
            kind = "occupied"
        width = round(high - low, 2)
        buckets.append({
            "index": i,
            "low": low,
            "high": high,
            "label": f"¥{low:g}–¥{high:g}",
            "count": len(members),
            "share": share,
            "shop_count": len(shops),
            "platforms": sorted({p.get("platform") for p in members if p.get("platform")}),
            "density_per_100cny": round(len(members) / width * 100, 4) if width > 0 else None,
            "kind": kind,
        })

    # 空白带：连续 blank 桶合并；内部空白 = 两侧均有非空白桶
    blank_bands = []
    i = 0
    while i < len(buckets):
        if buckets[i]["kind"] != "blank":
            i += 1
            continue
        j = i
        while j + 1 < len(buckets) and buckets[j + 1]["kind"] == "blank":
            j += 1
        interior = i > 0 and j < len(buckets) - 1
        blank_bands.append({
            "low": buckets[i]["low"],
            "high": buckets[j]["high"],
            "label": f"¥{buckets[i]['low']:g}–¥{buckets[j]['high']:g}",
            "bucket_indexes": list(range(i, j + 1)),
            "count": 0,
            "share": 0.0,
            "position": "interior" if interior else ("low_edge" if i == 0 else "high_edge"),
            "note": ("内部空白：两侧价格段均有竞品样本，该段样本内未观察到竞品，"
                     "可作定价切入候选（仍需补样本验证）" if interior else
                     "边缘空白：位于样本价格区间边缘，可能是采样未覆盖，"
                     "不宜直接读作切入机会"),
        })
        i = j + 1

    sparse_bands = [{
        "low": b["low"], "high": b["high"], "label": b["label"],
        "bucket_indexes": [b["index"]], "count": b["count"], "share": b["share"],
        "shop_count": b["shop_count"],
        "note": f"竞争稀疏：该段仅 {b['count']} 个带价样本（占比 {b['share']:.1%}）、"
                f"{b['shop_count']} 家店铺，样本口径下竞争密度低",
    } for b in buckets if b["kind"] == "sparse"]

    occupied = [b for b in buckets if b["kind"] == "occupied"]
    densest = max(buckets, key=lambda b: (b["count"], -b["index"])) if buckets else None
    summary_lines = [
        f"带价样本 {len(priced)} 个，价格区间 ¥{prices[0]:g}–¥{prices[-1]:g}，"
        f"中位 ¥{band['median']:g}，分 {len(buckets)} 桶。",
    ]
    if densest and densest["count"]:
        summary_lines.append(
            f"竞品最密集段 {densest['label']}：{densest['count']} 个样本"
            f"（占比 {densest['share']:.1%}）、{densest['shop_count']} 家店铺。")
    interior_blanks = [b for b in blank_bands if b["position"] == "interior"]
    if interior_blanks:
        summary_lines.append(
            "内部空白段：" + "、".join(b["label"] for b in interior_blanks)
            + "（样本内未观察到竞品，可作定价切入候选，需补样本验证）。")
    elif blank_bands:
        summary_lines.append("仅边缘空白段，样本内无内部价格空档。")
    else:
        summary_lines.append("样本内无空白价格段，各价格段均有竞品样本。")
    if sparse_bands:
        summary_lines.append(
            "稀疏段：" + "、".join(b["label"] for b in sparse_bands) + "。")

    return {
        "status": "ok",
        "buckets": buckets,
        "blank_bands": blank_bands,
        "sparse_bands": sparse_bands,
        "basis": basis,
        "occupied_bucket_count": len(occupied),
        "summary_lines": summary_lines,
    }


def distribution_for_keyword(keyword, market="both", budget_cny=10000,
                             weights=None, use_real=True, bucket_count=DEFAULT_BUCKET_COUNT,
                             analysis=None):
    """关键词价格分布：复用 analyze 的真实样本（real_products）。"""
    result = analysis if analysis is not None else analyze(
        keyword, market, budget_cny, weights, use_real=use_real)
    dist = price_distribution(result.get("real_products") or [], bucket_count)
    dist["keyword"] = keyword
    dist["market"] = market
    dist["selection_status"] = result.get("selection_status")
    dist["data_status"] = result.get("data_status")
    dist["data_notes"] = result.get("data_notes", [])
    if result.get("real_error"):
        dist["real_error"] = result["real_error"]
    if dist["status"] == "insufficient_data" and result.get("missing_items"):
        dist["missing_items"] = list(dict.fromkeys(
            dist["missing_items"] + list(result["missing_items"])))
    return dist


# ---------------------------------------------------------------- 多关键词对比

def _best_candidate(candidates):
    """每词最佳候选：优先可下结论者中总分最高；全为 insufficient 时取总分最高者展示缺失。"""
    if not candidates:
        return None
    decidable = [c for c in candidates if c.get("verdict") in ("go", "watch", "no_go")]
    pool = decidable or candidates
    return max(pool, key=lambda c: (c.get("total_score") is not None,
                                    c.get("total_score") or 0))


def _compare_row(keyword, result):
    best = _best_candidate(result.get("candidates") or [])
    row = {
        "keyword": keyword,
        "selection_status": result.get("selection_status"),
        "data_status": result.get("data_status"),
        "missing_items": result.get("missing_items", []),
        "candidate_count": len(result.get("candidates") or []),
        "sample_total": sum(c.get("sample_count") or 0 for c in result.get("candidates") or []),
        "priced_total": sum(c.get("priced_count") or 0 for c in result.get("candidates") or []),
        "best_candidate": None,
        "rank": None,
        "rank_reason": None,
    }
    if best is not None:
        profit = best.get("profit") or {}
        row["best_candidate"] = {
            "id": best.get("id"),
            "name": best.get("name"),
            "verdict": best.get("verdict"),
            "scores": {k: (best.get("scores") or {}).get(k) for k in SCORE_KEYS},
            "total_score": best.get("total_score"),
            "confidence": best.get("confidence"),
            "price_cny": best.get("price_cny"),
            "cost_cny": best.get("cost_cny"),
            "unit_profit": profit.get("unit_profit"),
            "margin_rate": profit.get("margin_rate"),
            "breakeven_units": profit.get("breakeven_units"),
            "sample_count": best.get("sample_count"),
            "priced_count": best.get("priced_count"),
            "price_band": best.get("price_band"),
            "missing_signals": best.get("missing_signals", []),
        }
    return row


def _rank_key(row):
    best = row["best_candidate"]
    return (
        VERDICT_TIER.get(best["verdict"], 3),
        -(best["total_score"] if best["total_score"] is not None else -1),
        -(best["margin_rate"] if best["margin_rate"] is not None else -1),
        -(best["confidence"] if best["confidence"] is not None else -1),
        row["keyword"],
    )


def compare_keywords(keywords, market="both", budget_cny=10000, weights=None,
                     use_real=True, analyze_fn=None):
    """2-4 个关键词横向对比：对比表 + 确定性排序建议。

    校验失败抛 ValueError。analyze_fn 可注入（测试用），默认 selection.analyze。
    """
    cleaned = []
    for kw in keywords or []:
        kw = str(kw).strip()
        if kw and kw not in cleaned:
            cleaned.append(kw)
    if not 2 <= len(cleaned) <= 4:
        raise ValueError("多关键词对比需 2-4 个不重复关键词")
    short = [kw for kw in cleaned if len(kw) < 2]
    if short:
        raise ValueError(f"关键词至少 2 个字：{'、'.join(short)}")
    if market not in ("cross_border", "domestic", "both"):
        raise ValueError("market 必须是 cross_border/domestic/both")

    fn = analyze_fn or analyze
    rows = []
    for kw in cleaned:
        result = fn(kw, market, budget_cny, weights, use_real=use_real)
        rows.append(_compare_row(kw, result))

    ranked = sorted(
        [r for r in rows if r["best_candidate"]
         and r["best_candidate"]["verdict"] in ("go", "watch", "no_go")],
        key=_rank_key)
    for idx, row in enumerate(ranked, start=1):
        row["rank"] = idx
        best = row["best_candidate"]
        margin_txt = f"{best['margin_rate']:.1%}" if best["margin_rate"] is not None else "不可算"
        row["rank_reason"] = (
            f"第 {idx} 名：结论 {best['verdict']}，总分 {best['total_score']}，"
            f"毛利率 {margin_txt}，置信度 {best['confidence']}；"
            f"排序口径：结论等级→总分→毛利率→置信度→字典序。")
    for row in rows:
        if row["rank"] is None:
            miss = "、".join(row["missing_items"]) or "关键信号"
            row["rank_reason"] = f"未参与排序：数据不足（缺失：{miss}），补齐后重跑对比。"

    leaders = {}
    for key in SCORE_KEYS:
        scored = [(r["best_candidate"]["scores"].get(key), r["keyword"])
                  for r in ranked if r["best_candidate"]["scores"].get(key) is not None]
        if scored:
            value, kw = max(scored, key=lambda x: (x[0],))
            leaders[key] = {"keyword": kw, "score": value}
    profit_scored = [(r["best_candidate"]["margin_rate"], r["keyword"])
                     for r in ranked if r["best_candidate"]["margin_rate"] is not None]
    if profit_scored:
        value, kw = max(profit_scored, key=lambda x: x[0])
        leaders["margin_rate"] = {"keyword": kw, "margin_rate": value}

    recommendation = None
    if ranked:
        top = ranked[0]
        best = top["best_candidate"]
        action = {"go": "优先推进", "watch": "可观察跟进（结论为 watch，先补强短板）",
                  "no_go": "不建议推进（最佳候选亦为 no_go）"}[best["verdict"]]
        recommendation = {
            "keyword": top["keyword"],
            "candidate_name": best["name"],
            "verdict": best["verdict"],
            "action": action,
            "reason": top["rank_reason"],
        }

    return {
        "status": "ok" if ranked else "insufficient_data",
        "market": market,
        "budget_cny": budget_cny,
        "keywords": cleaned,
        "rows": rows,
        "ranking": [r["keyword"] for r in ranked],
        "dimension_leaders": leaders,
        "recommendation": recommendation,
        "ranking_basis": "结论等级（go>watch>no_go）→总分→毛利率→置信度→关键词字典序；"
                         "数据不足关键词排除名次并列明缺失项。",
        "insufficient_note": (None if ranked else
                              "全部关键词数据不足，无法排序；补齐带价样本与商家成本后重跑。"),
    }


# ---------------------------------------------------------------- 结论敏感度

def _verdict_from(total, margin_rate, confidence, go_eligible):
    if total is None or margin_rate is None:
        return "insufficient_data"
    if (go_eligible and total >= GO_TOTAL_MIN and margin_rate >= GO_MARGIN_MIN
            and (confidence or 0) >= GO_CONFIDENCE_MIN):
        return "go"
    if total >= WATCH_TOTAL_MIN:
        return "watch"
    return "no_go"


def _total_with_margin(scores, weights, margin_rate):
    merged = dict(scores or {})
    merged["margin"] = margin_score(margin_rate) if margin_rate is not None else None
    avail = {k: v for k, v in merged.items() if k in SCORE_KEYS and v is not None}
    if not avail:
        return None
    wsum = sum(weights[k] for k in avail)
    if not wsum:
        return None
    return round(sum(avail[k] * weights[k] for k in avail) / wsum, 2)


def _scan(axis, values, base_params, scores, weights, confidence, go_eligible, base_verdict):
    points = []
    flip = None
    margin_gate_flip = None
    loss_flip = None
    for value in values:
        params = dict(base_params)
        params[axis] = value
        profit = calc_profit(params["price"], params["cost"], params["shipping"],
                             params["fee_rate"], params["ad_rate"], params["return_rate"],
                             params["return_loss_rate"], params["fixed"])
        total = _total_with_margin(scores, weights, profit["margin_rate"])
        verdict = _verdict_from(total, profit["margin_rate"], confidence, go_eligible)
        point = {
            "value": round(value, 4),
            "unit_profit": profit["unit_profit"],
            "margin_rate": profit["margin_rate"],
            "total_score": total,
            "verdict": verdict,
        }
        points.append(point)
        if flip is None and verdict != base_verdict:
            flip = {"value": point["value"], "from_verdict": base_verdict,
                    "to_verdict": verdict, "margin_rate": point["margin_rate"],
                    "total_score": total}
        if margin_gate_flip is None and profit["margin_rate"] is not None \
                and profit["margin_rate"] < GO_MARGIN_MIN:
            margin_gate_flip = {"value": point["value"], "margin_rate": point["margin_rate"]}
        if loss_flip is None and profit["unit_profit"] <= 0:
            loss_flip = {"value": point["value"], "unit_profit": profit["unit_profit"]}
    return {"points": points, "flip": flip,
            "margin_gate_flip": margin_gate_flip, "loss_flip": loss_flip}


def sensitivity_analysis(price, cost, shipping=0, fee_rate=0, ad_rate=0,
                         return_rate=0, return_loss_rate=0, fixed=0,
                         scores=None, weights=None, confidence=None,
                         go_eligible=True, missing_items=None):
    """结论敏感度：售价/拿货价/退货率三轴扰动扫描 + 翻转点 + 解析阈值。

    缺售价/拿货价（None 或售价≤0）返回 insufficient_data。
    go_eligible=False（如费率部分缺失）时结论最高 watch，与 selection 口径一致。
    """
    missing = list(missing_items or [])
    if price is None or (isinstance(price, (int, float)) and price <= 0):
        missing.append("售价")
    if cost is None:
        missing.append("拿货价")
    if missing:
        return {
            "status": "insufficient_data",
            "missing_items": list(dict.fromkeys(missing)),
            "insufficient_note": "缺失 " + "、".join(dict.fromkeys(missing))
                                 + "，拒绝敏感度结论；补齐后重跑。",
            "scans": None, "thresholds": None, "summary_lines": [],
        }
    for name, v in (("platform_fee_rate", fee_rate), ("ad_rate", ad_rate),
                    ("return_rate", return_rate), ("return_loss_rate", return_loss_rate)):
        if v is None or v < 0 or v > 1:
            raise ValueError(f"{name} 必须在 0-1 之间")
    if cost < 0 or shipping < 0 or fixed < 0:
        raise ValueError("拿货价/运费/固定投入不能为负")

    w = normalize_weights(weights) if weights else normalize_weights(
        {"demand": 0.25, "competition": 0.20, "margin": 0.25, "trend": 0.15, "risk": 0.15})
    base_params = {"price": float(price), "cost": float(cost), "shipping": float(shipping),
                   "fee_rate": float(fee_rate), "ad_rate": float(ad_rate),
                   "return_rate": float(return_rate), "return_loss_rate": float(return_loss_rate),
                   "fixed": float(fixed)}
    base_profit = calc_profit(base_params["price"], base_params["cost"], base_params["shipping"],
                              base_params["fee_rate"], base_params["ad_rate"],
                              base_params["return_rate"], base_params["return_loss_rate"],
                              base_params["fixed"])
    base_total = _total_with_margin(scores, w, base_profit["margin_rate"])
    base_verdict = _verdict_from(base_total, base_profit["margin_rate"], confidence, go_eligible)

    # 扫描轴：退货率 0→60% 步长 1%；售价 ×0.70→×1.30 步长 2%（降序找下限翻转需升序扫描）；
    # 拿货价 ×0.70→×1.50 步长 2%。翻转点取扫描方向上首次偏离基准结论的值。
    rr_values = [round(i * 0.01, 4) for i in range(0, 61)]
    price_values = [round(base_params["price"] * f, 2)
                    for f in [round(1.30 - i * 0.02, 4) for i in range(0, 31)]]
    cost_values = [round(base_params["cost"] * f, 2)
                   for f in [round(0.70 + i * 0.02, 4) for i in range(0, 41)]] \
        if base_params["cost"] > 0 else [0.0]

    scans = {
        "return_rate": {"axis_label": "退货率", "unit": "rate", "step": 0.01,
                        "range": [0.0, 0.60],
                        **_scan("return_rate", rr_values, base_params, scores, w,
                                confidence, go_eligible, base_verdict)},
        "price": {"axis_label": "售价", "unit": "cny", "step": "×0.02（自 ×1.30 向下）",
                  "range": [price_values[-1], price_values[0]],
                  **_scan("price", price_values, base_params, scores, w,
                          confidence, go_eligible, base_verdict)},
        "cost": {"axis_label": "拿货价", "unit": "cny", "step": "×0.02（自 ×0.70 向上）",
                 "range": [cost_values[0], cost_values[-1]],
                 **_scan("cost", cost_values, base_params, scores, w,
                         confidence, go_eligible, base_verdict)},
    }

    # 解析阈值：unit = P(1-fee-ad-rr*rlr) - C - S；margin = unit/P。
    # go 同时受毛利率≥25% 与总分≥70 约束：总分门槛经毛利维分
    # （margin_score=毛利率×200，上限100）折算为有效毛利下限，
    # 取两者较大值作为保 go 的有效门槛，解析阈值与扫描翻转点一致。
    p, c, s = base_params["price"], base_params["cost"], base_params["shipping"]
    fee, ad = base_params["fee_rate"], base_params["ad_rate"]
    rr, rlr = base_params["return_rate"], base_params["return_loss_rate"]

    others = {k: v for k, v in (scores or {}).items()
              if k in SCORE_KEYS and k != "margin" and v is not None}
    w_margin = w.get("margin", 0)
    wsum = w_margin + sum(w[k] for k in others)
    if w_margin > 0 and wsum > 0:
        margin_score_needed = (GO_TOTAL_MIN * wsum
                               - sum(others[k] * w[k] for k in others)) / w_margin
        margin_for_total = margin_score_needed / 200.0
    else:
        margin_for_total = GO_MARGIN_MIN
    effective_margin_floor = round(max(GO_MARGIN_MIN, margin_for_total), 4)

    def _rr_threshold(margin_target):
        if rlr <= 0 or p <= 0:
            return None
        return round((p * (1 - fee - ad - margin_target) - c - s) / (p * rlr), 4)

    def _price_floor(margin_target):
        denom = 1 - fee - ad - rr * rlr - margin_target
        return round((c + s) / denom, 2) if denom > 0 else None

    def _cost_ceiling(margin_target):
        return round(p * (1 - fee - ad - rr * rlr - margin_target) - s, 2)

    price_floor = _price_floor(effective_margin_floor)
    cost_ceiling = _cost_ceiling(effective_margin_floor)
    thresholds = {
        "effective_go_margin_floor": effective_margin_floor,
        "margin_floor_for_total_gate": round(margin_for_total, 4),
        "return_rate_max_for_go": _rr_threshold(effective_margin_floor),
        "return_rate_max_for_go_margin": _rr_threshold(GO_MARGIN_MIN),
        "return_rate_breakeven": _rr_threshold(0.0),
        "price_floor_for_go": price_floor,
        "price_floor_for_go_margin": _price_floor(GO_MARGIN_MIN),
        "cost_ceiling_for_go": cost_ceiling,
        "cost_ceiling_for_go_margin": _cost_ceiling(GO_MARGIN_MIN),
        "note": "保 go 阈值取毛利率门槛（≥25%）与总分门槛（≥70，经毛利维分折算）"
                "的较大者（effective_go_margin_floor）；置信度<0.5 或成本口径不齐时"
                "go 本就不可达，阈值仅作毛利数学参考。退货损失率=0 时退货率阈值不可算（null）。",
    }

    lines = [f"基准结论 {base_verdict}：售价 ¥{p:g}、拿货价 ¥{c:g}、退货率 {rr:.0%}，"
             f"毛利率 {base_profit['margin_rate']:.1%}、总分 {base_total}。"]
    rr_flip = scans["return_rate"]["flip"]
    if rr_flip:
        lines.append(f"退货率超 {rr_flip['value']:.0%} 就别做：结论 {rr_flip['from_verdict']}"
                     f"→{rr_flip['to_verdict']}（毛利率 {rr_flip['margin_rate']:.1%}）。")
    elif thresholds["return_rate_max_for_go"] is not None:
        lines.append(f"退货率扫描至 60% 结论未翻转；保 go 的退货率上限 "
                     f"{thresholds['return_rate_max_for_go']:.1%}。")
    price_flip = scans["price"]["flip"]
    if price_flip:
        lines.append(f"售价低于 ¥{price_flip['value']:g} 结论翻转 "
                     f"{price_flip['from_verdict']}→{price_flip['to_verdict']}。")
    if price_floor is not None:
        lines.append(f"保 go 的售价下限 ¥{price_floor:g}（当前 ¥{p:g}）。")
    cost_flip = scans["cost"]["flip"]
    if cost_flip:
        lines.append(f"拿货价高于 ¥{cost_flip['value']:g} 结论翻转 "
                     f"{cost_flip['from_verdict']}→{cost_flip['to_verdict']}。")
    lines.append(f"保 go 的拿货价上限 ¥{cost_ceiling:g}（当前 ¥{c:g}）。")

    return {
        "status": "ok",
        "base": {
            "price_cny": p, "cost_cny": c, "shipping_cny": s,
            "platform_fee_rate": fee, "ad_rate": ad,
            "return_rate": rr, "return_loss_rate": rlr, "fixed_cost_cny": base_params["fixed"],
            "profit": base_profit, "total_score": base_total,
            "confidence": confidence, "verdict": base_verdict,
            "go_eligible": go_eligible,
            "weights_used": w,
        },
        "scans": scans,
        "thresholds": thresholds,
        "summary_lines": lines,
        "verdict_basis": "go 需总分≥70、毛利率≥25%、置信度≥0.5 且成本口径齐全；"
                         "watch 需总分≥55；与 selection.analyze 口径一致，"
                         "扰动时毛利维分随毛利率重算、总分按可用维度权重归一化。",
    }


def sensitivity_for_candidate(candidate, budget_cny=10000, weights=None):
    """对 analyze 候选做敏感度：售价/拿货价取候选值，费率取商家成本配置。

    费率缺失按 0 计算但 go_eligible=False（结论最高 watch），与 selection 一致。
    """
    if not candidate:
        return {"status": "insufficient_data", "missing_items": ["候选"],
                "insufficient_note": "无候选，拒绝敏感度结论。", "scans": None,
                "thresholds": None, "summary_lines": []}
    missing = []
    if candidate.get("price_cny") is None:
        missing.append("售价")
    if candidate.get("cost_cny") is None:
        missing.append("拿货价")
    if (candidate.get("priced_count") or 0) < MIN_PRICED_SAMPLES:
        missing.append("带价商品样本")
    if missing:
        return {"status": "insufficient_data",
                "missing_items": list(dict.fromkeys(missing)),
                "insufficient_note": "候选数据不足（缺失 " + "、".join(dict.fromkeys(missing))
                                     + "），拒绝敏感度结论。",
                "candidate_id": candidate.get("id"), "candidate_name": candidate.get("name"),
                "scans": None, "thresholds": None, "summary_lines": []}

    from . import merchant_config
    cfg = None
    for pf in (candidate.get("platforms") or [""]):
        res = merchant_config.resolve(pf, candidate.get("category", ""), candidate.get("name", ""))
        if res["config"] is not None:
            cfg = res["config"]
            break
    shipping = merchant_config.shipping_for(cfg, float(candidate["price_cny"]))
    rate_missing = []
    rates = {}
    for f in merchant_config.RATE_FIELDS:
        v = cfg.get(f) if cfg else None
        if v is None:
            rates[f] = 0.0
            rate_missing.append(merchant_config.FIELD_LABELS[f])
        else:
            rates[f] = float(v)
    if shipping is None:
        shipping = 0.0
        rate_missing.append("运费")

    result = sensitivity_analysis(
        price=float(candidate["price_cny"]), cost=float(candidate["cost_cny"]),
        shipping=shipping, fee_rate=rates["platform_fee_rate"], ad_rate=rates["ad_rate"],
        return_rate=rates["return_rate"], return_loss_rate=rates["return_loss_rate"],
        fixed=budget_cny, scores=candidate.get("scores"), weights=weights,
        confidence=candidate.get("confidence"), go_eligible=not rate_missing)
    result["candidate_id"] = candidate.get("id")
    result["candidate_name"] = candidate.get("name")
    result["candidate_verdict"] = candidate.get("verdict")
    result["assumptions_missing"] = rate_missing
    if rate_missing:
        result["summary_lines"] = result.get("summary_lines", []) + [
            "费率口径缺失（" + "、".join(rate_missing) + "）按 0 计算，结论最高 watch；"
            "补齐商家成本配置后重跑敏感度。"]
    return result


# ---------------------------------------------------------------- 历史结论联动

def _load_cases():
    from ..cases import list_cases_with_outcomes
    return list_cases_with_outcomes(limit=500)


def _match_tier(keyword, case):
    kw = (keyword or "").strip()
    if not kw:
        return None
    case_kw = (case.get("keyword") or "").strip()
    if case_kw and case_kw == kw:
        return 0  # 精确命中
    if kw in (case.get("keywords") or []):
        return 1  # 关键词表命中
    if case_kw and len(kw) >= 2 and len(case_kw) >= 2 and (kw in case_kw or case_kw in kw):
        return 2  # 子串命中
    return None


def _outcome_status(case):
    outcome = case.get("outcome")
    if not outcome:
        return "pending_outcome", None
    profit = outcome.get("actual_gross_profit")
    if profit is None:
        return "filled_no_profit", None
    if case.get("verdict") == "go":
        return ("hit", True) if profit > 0 else ("miss", False)
    return "filled_non_go", None


def history_linkage(keyword, cases=None):
    """该关键词历史结论的复盘回填状态（只读）。

    cases 可注入（测试用）；默认读 cases+case_outcomes。
    命中口径与 review.hit_rate 一致。
    """
    kw = (keyword or "").strip()
    if len(kw) < 2:
        raise ValueError("关键词至少 2 个字")
    all_cases = cases if cases is not None else _load_cases()
    matched = []
    for case in all_cases:
        tier = _match_tier(kw, case)
        if tier is None:
            continue
        status, hit = _outcome_status(case)
        outcome = case.get("outcome") or {}
        conclusion = case.get("conclusion") or ""
        matched.append({
            "case_id": case.get("id"),
            "keyword": case.get("keyword"),
            "match_tier": tier,
            "verdict": case.get("verdict"),
            "confidence": case.get("confidence"),
            "created_at": case.get("created_at"),
            "conclusion_excerpt": conclusion[:120],
            "outcome_status": status,
            "hit": hit,
            "outcome": {
                "listed": outcome.get("listed"),
                "listed_at": outcome.get("listed_at"),
                "product": outcome.get("product"),
                "actual_units": outcome.get("actual_units"),
                "actual_gross_profit": outcome.get("actual_gross_profit"),
                "updated_at": outcome.get("updated_at"),
            } if case.get("outcome") else None,
        })
    matched.sort(key=lambda x: (x["match_tier"], x["created_at"] or ""), reverse=False)
    # 同层内按时间倒序：先按时间倒序再按层级稳定排序
    matched.sort(key=lambda x: x["created_at"] or "", reverse=True)
    matched.sort(key=lambda x: x["match_tier"])

    hits = sum(1 for m in matched if m["outcome_status"] == "hit")
    misses = sum(1 for m in matched if m["outcome_status"] == "miss")
    pending = sum(1 for m in matched if m["outcome_status"] == "pending_outcome")
    filled = len(matched) - pending
    sampled = hits + misses
    hit_rate = round(hits / sampled, 4) if sampled else None

    if not matched:
        badge = {"label": "无历史结论", "tone": "muted",
                 "detail": "该关键词尚无历史选品/分析结论沉淀。"}
    elif hit_rate is not None:
        badge = {"label": f"历史命中率 {hit_rate:.0%}（{hits}/{sampled}）",
                 "tone": "success" if hit_rate >= 0.5 else "warning",
                 "detail": f"命中=go 结论回填实际毛利为正；另有 {pending} 条待回填。"}
    elif pending == len(matched):
        badge = {"label": f"历史结论 {len(matched)} 条待回填", "tone": "warning",
                 "detail": "已有历史结论但尚无实际毛利回填，命中率不可算；去经营复盘回填。"}
    else:
        badge = {"label": f"历史结论 {len(matched)} 条（命中率样本不足）", "tone": "info",
                 "detail": "已回填案例无 go 结论毛利样本，命中率不可算。"}

    return {
        "status": "ok",
        "keyword": kw,
        "matched_count": len(matched),
        "pending_count": pending,
        "filled_count": filled,
        "hit_count": hits,
        "miss_count": misses,
        "hit_rate": hit_rate,
        "hit_rate_sample": sampled,
        "hit_rate_note": ("命中=go 结论回填后实际毛利为正（与经营复盘 hit_rate 口径一致）"
                          if sampled else "样本不足：尚无 go 结论回填实际毛利，命中率不可算"),
        "badge": badge,
        "cases": matched,
        "latest_case": matched[0] if matched else None,
        "source": "cases + case_outcomes（只读）",
    }


# ---------------------------------------------------------------- 组合包

def deep_bundle(keyword, market="both", budget_cny=10000, weights=None,
                use_real=True, candidate_id=None):
    """单关键词深度包：分析摘要 + 价格分布 + 最佳候选敏感度 + 历史联动。"""
    result = analyze(keyword, market, budget_cny, weights, use_real=use_real)
    dist = distribution_for_keyword(keyword, market, budget_cny, weights,
                                    use_real=use_real, analysis=result)
    candidates = result.get("candidates") or []
    target = None
    if candidate_id:
        target = next((c for c in candidates if c.get("id") == candidate_id), None)
    if target is None:
        go_candidates = [c for c in candidates if c.get("verdict") == "go"]
        target = _best_candidate(go_candidates or candidates)
    sens = sensitivity_for_candidate(target, budget_cny=budget_cny, weights=weights) \
        if target else {"status": "insufficient_data", "missing_items": ["候选"],
                        "insufficient_note": "无候选，拒绝敏感度结论。",
                        "scans": None, "thresholds": None, "summary_lines": []}
    try:
        history = history_linkage(keyword)
    except Exception as e:  # 历史联动失败不拖垮整包，明示不可用
        history = {"status": "unavailable", "keyword": keyword,
                   "note": f"历史结论查询不可用：{type(e).__name__}"}
    return {
        "keyword": keyword,
        "market": market,
        "selection_status": result.get("selection_status"),
        "data_status": result.get("data_status"),
        "missing_items": result.get("missing_items", []),
        "data_notes": result.get("data_notes", []),
        "real_error": result.get("real_error"),
        "candidate_count": len(candidates),
        "best_candidate": _compare_row(keyword, result)["best_candidate"],
        "distribution": dist,
        "sensitivity": sens,
        "history": history,
    }
