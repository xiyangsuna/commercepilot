"""Launch Agent：开店可行性分析。平台对比为静态策展数据（平台公开规则整理，
非实时抓取），推荐走确定性规则。系统不代替用户注册真实平台。"""

PLATFORM_COMPARISON = [
    {"platform": "拼多多", "market": "domestic", "fees": "个人店 0 保证金起步（类目差异），技术服务费约 0.6%",
     "threshold": "个人身份证即可开个人店", "fit_categories": "低价家居/日用/食品等价格敏感品类",
     "payout": "确认收货后结算，约 T+1~T+7", "traffic": "自然流量+活动流量，价格权重高"},
    {"platform": "淘宝", "market": "domestic", "fees": "个人店保证金 0-1000 元（类目差异，可先上架后缴），软件服务费约 0.6%",
     "threshold": "个人身份证可开个人店", "fit_categories": "全品类，长尾与品牌店并存",
     "payout": "确认收货后到账支付宝", "traffic": "搜索+推荐，需运营投入"},
    {"platform": "抖音小店", "market": "domestic", "fees": "保证金 2000 元起（类目差异），技术服务费 1%-5%",
     "threshold": "个人/个体户均可，类目资质要求较严", "fit_categories": "内容种草型品类（美妆/食品/家居）",
     "payout": "结算周期约 7-15 天", "traffic": "短视频/直播流量，内容能力决定成败"},
    {"platform": "Shopify", "market": "cross_border", "fees": "月租 $39 起（Basic），交易费 2.9%+$0.3（Shopify Payments）",
     "threshold": "邮箱注册建站，收款需 PayPal/第三方支付", "fit_categories": "品牌型独立站、复购品类",
     "payout": "支付通道结算 2-5 天", "traffic": "无自然流量，需自带广告/社媒流量"},
    {"platform": "速卖通", "market": "cross_border", "fees": "类目年费/保证金 1 万-3 万元（类目差异），佣金 5%-8%",
     "threshold": "企业/个体户营业执照", "fit_categories": "3C/家居/服饰等出口品类",
     "payout": "放款周期约 15-30 天", "traffic": "平台流量，需运营与物流时效达标"},
]
COMPARISON_SOURCE = "平台公开规则整理（静态策展数据，非实时抓取；开店前以平台最新规则为准）"

LOW_PRICE_KWS = ["收纳", "香薰", "夜灯", "小件", "日用", "清洁", "贴", "挂钩"]
CONTENT_KWS = ["美妆", "防晒", "香薰", "宠物", "零食", "穿搭"]
BRAND_KWS = ["品牌", "复购", "订阅", "高端", "设计"]

def recommend_platforms(category: str, budget_cny: float, market: str = "both") -> dict:
    scored = []
    for p in PLATFORM_COMPARISON:
        score = 50
        reasons = []
        if market in ("domestic", "both") and p["market"] == "domestic":
            score += 10; reasons.append("国内市场匹配")
        if market in ("cross_border", "both") and p["market"] == "cross_border":
            score += 10; reasons.append("跨境市场匹配")
        if market == "domestic" and p["market"] == "cross_border":
            score -= 30
        if market == "cross_border" and p["market"] == "domestic":
            score -= 30
        if budget_cny < 3000 and p["platform"] in ("拼多多", "淘宝"):
            score += 20; reasons.append("预算有限，低保证金起步")
        if budget_cny < 3000 and p["platform"] in ("速卖通", "抖音小店"):
            score -= 15; reasons.append("保证金门槛相对预算偏高")
        if any(k in category for k in LOW_PRICE_KWS) and p["platform"] == "拼多多":
            score += 15; reasons.append("低价小件与平台价格权重匹配")
        if any(k in category for k in CONTENT_KWS) and p["platform"] == "抖音小店":
            score += 15; reasons.append("内容种草型品类适配短视频流量")
        if any(k in category for k in BRAND_KWS) and p["platform"] == "Shopify":
            score += 15; reasons.append("品牌/复购定位适合独立站沉淀")
        if budget_cny >= 20000 and p["platform"] == "速卖通":
            score += 10; reasons.append("预算可覆盖类目保证金")
        scored.append({"platform": p["platform"], "score": score, "reasons": reasons or ["综合适配"],
                       "fees": p["fees"], "threshold": p["threshold"], "payout": p["payout"]})
    scored.sort(key=lambda x: -x["score"])
    return {"recommended": scored[0], "ranking": scored,
            "comparison": PLATFORM_COMPARISON, "comparison_source": COMPARISON_SOURCE,
            "note": "平台注册由用户本人完成，系统仅产出分析与清单"}

def sku_plan(candidate: dict = None, band: dict = None) -> list:
    base = (candidate or {}).get("price_cny") or (band or {}).get("median") or 99
    p25 = (band or {}).get("p25") or round(base * 0.85, 2)
    p75 = (band or {}).get("p75") or round(base * 1.2, 2)
    return [
        {"sku": "引流款", "role": "低价拉新", "price_cny": round(p25, 2), "note": "价格带下沿，控制毛利下限"},
        {"sku": "主推款", "role": "销量主力", "price_cny": round(base, 2), "note": "价格带中位，主推卖点齐全"},
        {"sku": "利润款", "role": "高配利润", "price_cny": round(p75, 2), "note": "高配规格/组合装，锚点价拉升客单"},
    ]

def pricing_strategy(candidate: dict = None, sensitivity: dict = None) -> dict:
    be = (sensitivity or {}).get("breakeven_price")
    return {"breakeven_price_cny": be,
            "strategy": [
                f"售价不得低于盈亏平衡价 ¥{be}" if be else "盈亏平衡价待利润复核后给出",
                "三档 SKU 价格梯度（引流/主推/利润）",
                "首发 7 天优惠券测价，转化数据回流后定长期价",
                "广告费率红线：超过敏感度扫描的利润转负点即停投",
            ]}

def launch_checklist() -> list:
    return [
        {"item": "平台账号注册与实名（用户本人完成）", "owner": "user"},
        {"item": "类目资质与品牌授权确认", "owner": "user"},
        {"item": "店铺装修：店招/详情页模板", "owner": "agent_draft"},
        {"item": "首批 SKU 上架（标题/主图/详情）", "owner": "agent_draft"},
        {"item": "运费模板与发货时效设置", "owner": "user"},
        {"item": "客服话术与退换政策配置", "owner": "agent_draft"},
        {"item": "首单测试与评价引导", "owner": "user"},
    ]

def support_init() -> list:
    from ..services.support import DRAFTS
    from ..seed import POLICIES
    return [{"category": cat, "policy": POLICIES.get(pid, ""), "template": draft}
            for cat, pid, draft in [
                ("order_status", "POL-SHIP-01", DRAFTS["order_status"]),
                ("return", "POL-RETURN-01", DRAFTS["return"]),
                ("address_change", "POL-ADDR-01", DRAFTS["address_change"]),
                ("complaint", "POL-COMP-01", DRAFTS["complaint"]),
                ("pre_sale", "POL-PRESALE-01", DRAFTS["pre_sale"]),
            ]]

def calendar_30d() -> list:
    return [
        {"week": 1, "theme": "建店与上架", "tasks": ["完成平台注册与资质（用户本人）", "首批 3 SKU 上架", "客服话术配置", "首单自测下单全流程"]},
        {"week": 2, "theme": "测款与测价", "tasks": ["优惠券测价（3 档）", "小预算广告测款", "收集首批评价并修详情页"]},
        {"week": 3, "theme": "放量与优化", "tasks": ["主推款放量投放", "评价 VOC 复盘改卖点", "供应链补货节奏确认"]},
        {"week": 4, "theme": "复盘与迭代", "tasks": ["30 天利润复盘（对照敏感度模型）", "决定扩 SKU 或砍款", "下月运营计划"]},
    ]

def build_launch_plan(category: str, market: str, budget_cny: float,
                      candidate: dict = None, breakdown: dict = None, sensitivity: dict = None) -> dict:
    rec = recommend_platforms(category, budget_cny, market)
    band = (breakdown or {}).get("price_band")
    return {
        "category": category, "market": market, "budget_cny": budget_cny,
        "platform_recommendation": rec,
        "sku_plan": sku_plan(candidate, band),
        "pricing_strategy": pricing_strategy(candidate, sensitivity),
        "checklist": launch_checklist(),
        "support_templates": support_init(),
        "calendar_30d": calendar_30d(),
        "registration_note": "真实平台注册由用户本人完成，系统不代办注册/KYC",
    }
