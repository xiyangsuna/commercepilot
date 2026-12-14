
# 演示种子数据，全部 is_demo=true。确定性生成，无随机。
#
# 去 Mock 门控（enterprise-pg-demock B 线）：演示种子只在开发 profile
# （CP_PROFILE 非 production）或显式 CP_SEED_DEMO=1 时进入产品路径；
# 生产 profile 默认关——build_hotspots/build_brands 返回空、trend_series
# 返回空、演示工单不播种、离线种子选品拒绝出候选（见 services/selection）。
# POLICIES / KEYWORD_MAP 是真实路径共用的参考数据（政策模板与类目映射），
# 不属于演示数据，不受门控。
from datetime import date, timedelta


def _demo_enabled() -> bool:
    from .config import seed_demo_enabled
    return seed_demo_enabled()

def _trend(base_cb, base_dom):
    today = date.today()
    out=[]
    for i in range(14):
        d = today - timedelta(days=13-i)
        out.append({"date": d.isoformat(), "cross_border": round(base_cb + i*1.7 + (i%3)*2.0,1), "domestic": round(base_dom + i*1.3 + (i%4)*1.5,1)})
    return out

TREND_SERIES = _trend(42.0, 55.0)


def trend_series():
    """演示趋势序列（门控）：生产 profile 返回空序列，前端呈现真实空状态。"""
    return TREND_SERIES if _demo_enabled() else []

def _sent_trend(p0):
    today=date.today(); out=[]
    for i in range(7):
        d=today-timedelta(days=6-i)
        out.append({"date":d.isoformat(),"positive":round(p0+i*0.01,2),"negative":round(max(0.05,0.3-i*0.01),2)})
    return out

# 热点：topic, market, category, heat(current), baseline_7d, brands
HOTSPOTS_RAW = [
    ("宠物智能喂食器走红", "cross_border", "宠物用品", 92, 40, ["宠乐派 PawJoy","汪喵工坊"]),
    ("宠物饮水机夏季热卖", "domestic", "宠物用品", 78, 52, ["宠乐派 PawJoy","喵星人"]),
    ("车载吸尘器成出行刚需", "domestic", "汽车用品", 85, 60, ["车小匠","路畅达"]),
    ("座椅收纳新品类爆发", "cross_border", "汽车用品", 70, 0, ["车小匠","AutoNest"]),
    ("固体香薰小红书种草潮", "domestic", "汽车用品", 66, 44, ["栖木家居","车小匠"]),
    ("桌面加湿器办公场景热", "cross_border", "家居小电", 74, 50, ["栖木家居","雾岛生活"]),
    ("感应小夜灯夜经济", "domestic", "家居小电", 61, 58, ["栖木家居","光感家"]),
    ("折叠收纳箱小户型热", "domestic", "家居小电", 58, 39, ["雾岛生活","栖木家居"]),
    ("防晒喷雾夏日刚需", "cross_border", "美妆个护", 88, 47, ["晴肤研究所","GlowLab"]),
    ("电动牙刷以旧换新", "domestic", "美妆个护", 64, 55, ["晴肤研究所","齿净派"]),
    ("露营灯户外周末热", "cross_border", "户外", 81, 36, ["野趣Camp","山外山"]),
    ("折叠椅轻量化趋势", "domestic", "户外", 69, 0, ["野趣Camp","栖木家居"]),
    ("猫砂盆智能化讨论", "domestic", "宠物用品", 72, 49, ["汪喵工坊","宠乐派 PawJoy"]),
    ("跨境 TikTok 宠物用品爆单", "cross_border", "宠物用品", 95, 61, ["PawJoy Global","宠乐派 PawJoy"]),
]

SOURCES_DEMO = ["演示源·电商观察","演示源·社媒热榜","演示源·行业周报"]

def build_hotspots():
    # 门控：生产 profile 不产出演示热点，热点页只呈现真实源/导入证据条目。
    if not _demo_enabled():
        return []
    out=[]
    for i,(topic,market,cat,heat,base,brands) in enumerate(HOTSPOTS_RAW):
        ev=[]
        n_ev = 3 if i%3==0 else 2
        for j in range(n_ev):
            ev.append({"source": SOURCES_DEMO[j % len(SOURCES_DEMO)], "title": f"{topic} 相关报道{j+1}", "url": f"https://example.com/demo/hotspot/{i+1}/{j+1}", "excerpt": f"演示摘录：{topic} 热度上升，多平台提及量增长。", "ts": "2026-12-13T00:00:00", "is_demo": True})
        out.append({"id": f"hs-{i+1}", "topic": topic, "market": market, "category": cat, "heat": float(heat), "baseline_7d": float(base), "brands": brands, "evidence": ev, "is_demo": True})
    return out

BRANDS_RAW = [
    ("宠乐派 PawJoy","宠物用品","domestic",9200,0.62,0.23,0.15,"¥99-299"),
    ("汪喵工坊","宠物用品","domestic",6100,0.55,0.30,0.15,"¥69-199"),
    ("喵星人","宠物用品","domestic",4300,0.50,0.32,0.18,"¥49-149"),
    ("PawJoy Global","宠物用品","cross_border",7800,0.60,0.25,0.15,"$19-49"),
    ("车小匠","汽车用品","domestic",8400,0.58,0.27,0.15,"¥39-159"),
    ("路畅达","汽车用品","domestic",5200,0.52,0.30,0.18,"¥29-129"),
    ("AutoNest","汽车用品","cross_border",6600,0.57,0.28,0.15,"$12-39"),
    ("栖木家居","家居小电","domestic",8900,0.64,0.22,0.14,"¥59-249"),
    ("雾岛生活","家居小电","cross_border",5400,0.53,0.30,0.17,"$15-45"),
    ("光感家","家居小电","domestic",3800,0.51,0.31,0.18,"¥29-99"),
    ("晴肤研究所","美妆个护","domestic",7600,0.59,0.26,0.15,"¥49-199"),
    ("GlowLab","美妆个护","cross_border",7100,0.61,0.24,0.15,"$14-42"),
    ("野趣Camp","户外","cross_border",6900,0.63,0.23,0.14,"$16-59"),
    ("山外山","户外","domestic",4100,0.54,0.29,0.17,"¥59-259"),
]

def build_brands():
    # 门控：生产 profile 不产出演示品牌库，品牌页呈现真实空状态。
    if not _demo_enabled():
        return []
    hs = build_hotspots()
    total = sum(b[3] for b in BRANDS_RAW)
    out=[]
    for name,cat,market,vol,pos,neu,neg,band in BRANDS_RAW:
        related=[h for h in hs if name in h["brands"]]
        out.append({"name":name,"category":cat,"market":market,"volume":vol,"sov":round(vol/total,4),
            "sentiment":{"positive":pos,"neutral":neu,"negative":neg},"hotspot_count":len(related),
            "price_band":band,"sentiment_trend":_sent_trend(pos),
            "related_hotspots":[{"topic":h["topic"],"cooccurrence":len(h["evidence"])} for h in related],
            "is_demo":True})
    return out

# 选品候选：name, category, market, platforms, price, cost, demand, competition, trend, risk(安全分)
CANDIDATES_RAW = [
    ("自动喂食器","宠物用品","cross_border",["Amazon","TikTok Shop","Shopee"],299,120,88,72,85,78),
    ("自动喂食器","宠物用品","domestic",["淘宝","京东","抖音"],259,115,84,58,80,75),
    ("宠物饮水机","宠物用品","cross_border",["Amazon","TEMU"],189,70,82,66,78,80),
    ("宠物饮水机","宠物用品","domestic",["淘宝","拼多多","小红书"],159,68,80,60,76,79),
    ("猫砂盆","宠物用品","cross_border",["Amazon","Shopee"],229,95,76,68,72,74),
    ("猫砂盆","宠物用品","domestic",["京东","淘宝"],199,90,74,62,70,73),
    ("车载吸尘器","汽车用品","cross_border",["Amazon","TEMU"],179,65,85,64,79,77),
    ("车载吸尘器","汽车用品","domestic",["淘宝","抖音","拼多多"],149,60,86,55,82,76),
    ("座椅收纳","汽车用品","cross_border",["TikTok Shop","Amazon"],129,42,79,70,84,81),
    ("座椅收纳","汽车用品","domestic",["小红书","淘宝"],99,38,77,63,81,80),
    ("固体香薰","汽车用品","cross_border",["Shopee","TEMU"],79,22,72,75,77,85),
    ("固体香薰","汽车用品","domestic",["小红书","抖音"],69,20,75,68,79,84),
    ("桌面加湿器","家居小电","cross_border",["Amazon","TikTok Shop"],169,58,81,67,80,78),
    ("桌面加湿器","家居小电","domestic",["淘宝","京东"],139,55,79,59,77,77),
    ("感应小夜灯","家居小电","cross_border",["TEMU","Amazon"],89,28,73,71,74,86),
    ("感应小夜灯","家居小电","domestic",["拼多多","淘宝"],69,25,71,64,72,85),
    ("折叠收纳箱","家居小电","cross_border",["Amazon","Shopee"],119,45,70,69,71,82),
    ("折叠收纳箱","家居小电","domestic",["淘宝","拼多多"],89,40,68,61,69,81),
    ("防晒喷雾","美妆个护","cross_border",["TikTok Shop","Amazon"],119,38,87,57,83,66),
    ("防晒喷雾","美妆个护","domestic",["小红书","抖音","淘宝"],99,35,88,52,84,64),
    ("电动牙刷","美妆个护","cross_border",["Amazon"],249,110,74,60,70,72),
    ("电动牙刷","美妆个护","domestic",["京东","淘宝"],199,100,72,54,68,71),
    ("露营灯","户外","cross_border",["Amazon","TikTok Shop"],159,52,83,73,86,79),
    ("露营灯","户外","domestic",["淘宝","小红书"],129,50,80,65,83,78),
    ("折叠椅","户外","cross_border",["Amazon","TEMU"],199,78,76,70,75,80),
    ("折叠椅","户外","domestic",["京东","淘宝"],169,72,73,63,72,79),
]

KEYWORD_MAP = {
    "宠物":["宠物用品"], "喂食":["宠物用品"], "饮水":["宠物用品"], "猫":["宠物用品"], "狗":["宠物用品"],
    "汽车":["汽车用品"], "车载":["汽车用品"], "车":["汽车用品"], "香薰":["汽车用品"],
    "家居":["家居小电"], "加湿":["家居小电"], "夜灯":["家居小电"], "收纳":["家居小电","汽车用品"],
    "美妆":["美妆个护"], "防晒":["美妆个护"], "牙刷":["美妆个护"], "个护":["美妆个护"],
    "户外":["户外"], "露营":["户外"], "折叠椅":["户外"],
}

POLICIES = {
    "POL-RETURN-01": "七天无理由退货：签收后 7 天内可申请无理由退货，退款原路返回。",
    "POL-ADDR-01": "发货前可改地址：订单未发货时可修改收货地址，发货后需联系快递转寄。",
    "POL-SHIP-01": "物流时效 48h：下单后 48 小时内发货，物流轨迹实时更新。",
    "POL-COMP-01": "投诉 24h 回访：投诉工单 24 小时内专人回访处理。",
    "POL-PRESALE-01": "售前咨询：商品规格、库存与活动以详情页为准，咨询 2 小时内回复。",
}

SEED_TICKETS = [
    ("我的包裹到哪了？下单三天了还没动静", "order_status"),
    ("where is my tracking? package not moving", "order_status"),
    ("收到货不合适，想退货退款", "return"),
    ("I want a refund and return this item", "return"),
    ("地址写错了，能帮我改地址吗", "address_change"),
    ("please change my shipping address", "address_change"),
    ("我要投诉，客服态度太差了，太差劲", "complaint"),
    ("这个多少钱？还有货吗，想咨询一下", "pre_sale"),
    ("what is the price? is it in stock?", "pre_sale"),
    ("物流显示已签收但我没收到包裹", "order_status"),
]
