import math
from ..seed import CANDIDATES_RAW, KEYWORD_MAP

DEFAULT_WEIGHTS = {"demand":0.25,"competition":0.20,"margin":0.25,"trend":0.15,"risk":0.15}

def calc_profit(price, cost, shipping=0, fee_rate=0, ad_rate=0, return_rate=0, return_loss_rate=0, fixed=0):
    platform_fee = price*fee_rate; ad_cost = price*ad_rate; return_loss = price*return_rate*return_loss_rate
    unit = price - cost - shipping - platform_fee - ad_cost - return_loss
    margin_rate = unit/price if price else 0
    breakeven = int(math.ceil(fixed/unit)) if unit>0 else None
    return {"unit_profit": round(unit,2), "margin_rate": round(margin_rate,4),
            "breakeven_units": breakeven, "loss_warning": unit<=0,
            "breakdown": {"price":round(price,2),"cost":round(cost,2),"shipping":round(shipping,2),
                          "platform_fee":round(platform_fee,2),"ad_cost":round(ad_cost,2),"return_loss":round(return_loss,2)}}

def margin_score(margin_rate: float) -> float:
    return round(max(0.0, min(100.0, margin_rate*200)), 2)

def normalize_weights(w):
    s=sum(w.values())
    if s<=0: return dict(DEFAULT_WEIGHTS)
    return {k: round(v/s,4) for k,v in w.items()}

def _percentile(sorted_vals, q):
    if not sorted_vals: return None
    idx = min(len(sorted_vals)-1, max(0, math.ceil(q*len(sorted_vals))-1))
    return sorted_vals[idx]

def price_band(products):
    prices = sorted(p["price_cny"] for p in products if p.get("price_cny"))
    if not prices: return None
    return {"min": prices[0], "p25": _percentile(prices,0.25), "median": _percentile(prices,0.5),
            "p75": _percentile(prices,0.75), "max": prices[-1], "count": len(prices)}

def _fetch_real(keyword, market):
    """经 DomesticPriceProvider 回退链取真实商品。
    返回 (products, data_status, error, factory, data_notes, demand)。"""
    from ..sources import domestic_price
    factory = {"available": False, "median_price_cny": None, "count": 0,
               "price_note": "1688 工厂价不可得（当前真实源不支持 1688），成本为演示估算口径"}
    demand = None
    if market in ("domestic", "both"):
        try:
            from ..sources import bilibili_demand
            demand = bilibili_demand.search_demand(keyword, limit=5)
        except Exception:
            demand = None
    if market == "cross_border":
        return [], "unreachable_fallback", "跨境真实商品源未接入（Sorftime needs_key），覆盖有限", factory, ["跨境真实商品源未接入"], demand
    res = domestic_price.search_with_fallback(keyword, platform=None, limit=50)
    products = res["items"]
    # 1688 工厂价：当前真实源不支持，如实记录不可得，不编造
    fac = domestic_price.search_with_fallback(keyword, platform="1688", limit=20)
    if fac["items"]:
        band = price_band(fac["items"])
        factory = {"available": True, "median_price_cny": band["median"] if band else None,
                   "count": len(fac["items"]), "price_note": "工厂价口径（1688 批发/工厂报价，非终端零售价）"}
        products.extend(fac["items"])
    return products, res["data_status"], res["error"], factory, res.get("data_notes", []), demand

def analyze(keyword, market="both", budget_cny=10000, weights=None, use_real=True):
    w = normalize_weights(weights or dict(DEFAULT_WEIGHTS))
    cats=[]; matched=False
    for kw, cs in KEYWORD_MAP.items():
        if kw in keyword:
            matched=True
            for c in cs:
                if c not in cats: cats.append(c)
    pool = CANDIDATES_RAW if not matched else [c for c in CANDIDATES_RAW if c[1] in cats]
    if market in ("cross_border","domestic"):
        pool=[c for c in pool if c[2]==market]

    real_products=[]; data_status="demo_only"; real_error=None; factory=None; band=None
    data_notes=[]; demand_ev=None
    if use_real:
        real_products, data_status, real_error, factory, data_notes, demand_ev = _fetch_real(keyword, market)
        band = price_band([p for p in real_products if p.get("platform") != "1688"]) if real_products else None
    # 价格结论是否回退演示：无带价样本（band 为空）即价格侧回退，标题/需求证据仍为真实
    fallback_demo = bool(use_real and not band)
    fetched_at = real_products[0]["fetched_at"] if real_products else None

    out=[]
    for i,(name,cat,mkt,platforms,price,cost,demand,comp,trend,risk) in enumerate(pool):
        eff_price, eff_cost = float(price), float(cost)
        cost_basis = "demo_estimate"
        if band and mkt == "domestic":
            eff_price = float(band["median"])
            if factory and factory["available"] and factory["median_price_cny"]:
                eff_cost = float(factory["median_price_cny"]); cost_basis = "factory_1688"
        shipping = round(eff_price*0.06,2)
        profit = calc_profit(eff_price, eff_cost, shipping, 0.08, 0.10, 0.08, 0.5, budget_cny)
        scores={"demand":float(demand),"competition":float(comp),"margin":margin_score(profit["margin_rate"]),"trend":float(trend),"risk":float(risk)}
        total=round(sum(scores[k]*w[k] for k in scores),2)
        if total>=70 and profit["margin_rate"]>=0.25: verdict="go"
        elif total>=55: verdict="watch"
        else: verdict="no_go"
        reason=f"总分 {total}，毛利率 {profit['margin_rate']:.1%}，单件利润 ¥{profit['unit_profit']}，回本 {profit['breakeven_units']} 单；需求 {scores['demand']}、竞争优势 {scores['competition']}。"
        if not matched: reason += "（关键词未匹配种子品类，基于演示品类库给出通用候选）"
        if band and mkt == "domestic":
            reason += f" 售价取真实价格带中位 ¥{band['median']}（{band['count']} 个真实样本）；成本口径：{factory['price_note'] if factory else cost_basis}。"
            provenance={"source":"shopme","is_demo":False,"fetched_at":fetched_at,"sample_count":band["count"],
                        "price_basis":"real_median","cost_basis":cost_basis,
                        "price_note": factory["price_note"] if factory else "终端零售价口径"}
            is_demo=False
        else:
            provenance={"source":"demo_seed","is_demo":True,"fetched_at":None,"sample_count":0,
                        "price_basis":"demo","cost_basis":"demo_estimate","price_note":"演示价格，非真实市场数据"}
            is_demo=True
        out.append({"id":f"cand-{i+1}","name":name,"category":cat,"market":mkt,"platforms":platforms,
            "price_cny":eff_price,"cost_cny":eff_cost,"scores":scores,"total_score":total,
            "profit":{"unit_profit":profit["unit_profit"],"margin_rate":profit["margin_rate"],"breakeven_units":profit["breakeven_units"]},
            "verdict":verdict,"verdict_reason":reason,
            "approval_status":"pending_approval" if verdict=="go" else "not_required","is_demo":is_demo,
            "provenance":provenance})
    out.sort(key=lambda x: x["total_score"], reverse=True)
    result={"keyword":keyword,"market":market,"weights_used":w,"candidates":out,
            "use_real":use_real,"data_status":data_status,"fallback_demo":fallback_demo,
            "real_products":real_products[:30],"price_band":band,"factory_price":factory,
            "data_notes":data_notes,
            "demand_evidence": ({"num_results": demand_ev["num_results"], "num_results_capped": demand_ev["num_results_capped"],
                                 "total_play_top": demand_ev["total_play_top"], "top_videos": demand_ev["videos"][:3],
                                 "note": demand_ev["note"]} if demand_ev else None)}
    if real_error: result["real_error"]=real_error
    if fallback_demo:
        result["fallback_note"]=("真实价格样本不可得，价格/利润结论回退演示（fallback_demo=true）；"
                                 "真实标题与需求证据仍为真实，见 data_notes")
    return result
