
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

def analyze(keyword, market="both", budget_cny=10000, weights=None):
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
    out=[]
    for i,(name,cat,mkt,platforms,price,cost,demand,comp,trend,risk) in enumerate(pool):
        shipping = round(price*0.06,2)
        profit = calc_profit(price, cost, shipping, 0.08, 0.10, 0.08, 0.5, budget_cny)
        scores={"demand":float(demand),"competition":float(comp),"margin":margin_score(profit["margin_rate"]),"trend":float(trend),"risk":float(risk)}
        total=round(sum(scores[k]*w[k] for k in scores),2)
        if total>=70 and profit["margin_rate"]>=0.25: verdict="go"
        elif total>=55: verdict="watch"
        else: verdict="no_go"
        reason=f"总分 {total}，毛利率 {profit['margin_rate']:.1%}，单件利润 ¥{profit['unit_profit']}，回本 {profit['breakeven_units']} 单；需求 {scores['demand']}、竞争优势 {scores['competition']}。"
        if not matched: reason += "（关键词未匹配种子品类，基于演示品类库给出通用候选）"
        out.append({"id":f"cand-{i+1}","name":name,"category":cat,"market":mkt,"platforms":platforms,
            "price_cny":float(price),"cost_cny":float(cost),"scores":scores,"total_score":total,
            "profit":{"unit_profit":profit["unit_profit"],"margin_rate":profit["margin_rate"],"breakeven_units":profit["breakeven_units"]},
            "verdict":verdict,"verdict_reason":reason,
            "approval_status":"pending_approval" if verdict=="go" else "not_required","is_demo":True})
    out.sort(key=lambda x: x["total_score"], reverse=True)
    return {"keyword":keyword,"market":market,"weights_used":w,"candidates":out}
