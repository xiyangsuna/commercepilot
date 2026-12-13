"""Listing Agent：双语标题/卖点/详情结构/定价话术 + 夸大与侵权护栏。

卖点引用证据 id；护栏拦截绝对化用语、未证实功效词、竞品品牌名，
命中降级改写并标记，绝不直接定稿。
"""

ABSOLUTE_WORDS = ["全网第一", "全国第一", "销量第一", "第一名", "第一", "100%", "最强", "最好用", "最佳",
                  "最便宜", "顶级", "极致", "国家级", "唯一", "绝对", "永久", "首选", "销量冠军",
                  "遥遥领先", "全网最低", "史上最"]
EFFICACY_WORDS = ["治愈", "根治", "治疗", "杀菌率99", "医用级", "减肥", "增高", "防癌", "抗癌",
                  "100%有效", "药到病除", "无副作用"]
REWRITE_MAP = {
    "全网第一": "热销款", "全国第一": "口碑款", "销量第一": "热销款", "第一名": "人气款",
    "第一": "人气", "100%": "高比例", "最强": "强劲", "最好用": "好用", "最佳": "优选",
    "最便宜": "高性价比", "顶级": "高品质", "极致": "出色", "国家级": "高标准",
    "唯一": "特色", "绝对": "非常", "永久": "长效", "首选": "推荐",
    "销量冠军": "热销款", "遥遥领先": "表现突出", "全网最低": "实惠价", "史上最": "非常",
}

EN_LEXICON = [
    ("宠物喂食器", "Automatic Pet Feeder"), ("喂食器", "Pet Feeder"), ("宠物饮水机", "Pet Water Fountain"),
    ("饮水机", "Water Dispenser"), ("猫砂盆", "Cat Litter Box"), ("车载吸尘器", "Car Vacuum Cleaner"),
    ("吸尘器", "Vacuum Cleaner"), ("座椅收纳", "Car Seat Organizer"), ("固体香薰", "Solid Car Fragrance"),
    ("香薰", "Fragrance"), ("桌面加湿器", "Desktop Humidifier"), ("加湿器", "Humidifier"),
    ("小夜灯", "Night Light"), ("收纳箱", "Storage Box"), ("防晒喷雾", "Sunscreen Spray"),
    ("电动牙刷", "Electric Toothbrush"), ("露营灯", "Camping Lantern"), ("折叠椅", "Folding Chair"),
    ("智能", "Smart"), ("自动", "Automatic"), ("大容量", "Large Capacity"), ("静音", "Quiet"),
    ("便携", "Portable"), ("折叠", "Foldable"), ("无线", "Wireless"), ("防水", "Waterproof"),
]

def check_listing_text(text: str, brand_names=None) -> list:
    """返回护栏命中列表 [{word, type, suggestion}]。"""
    flags = []
    for w in ABSOLUTE_WORDS:
        if w in text:
            flags.append({"word": w, "type": "absolute_claim",
                          "suggestion": f"「{w}」为绝对化用语（广告法风险），建议改写为「{REWRITE_MAP.get(w, '优选')}」"})
    for w in EFFICACY_WORDS:
        if w in text:
            flags.append({"word": w, "type": "unproven_efficacy",
                          "suggestion": f"「{w}」为未证实功效宣称，建议删除或改为可验证的功能描述"})
    for b in (brand_names or []):
        if b and len(b) >= 2 and b in text:
            flags.append({"word": b, "type": "brand_infringement",
                          "suggestion": f"文案含竞品品牌名「{b}」，涉嫌商标侵权，建议移除"})
    return flags

def apply_listing_guardrails(listing: dict, brand_names=None) -> dict:
    """扫描标题/卖点/话术，命中则降级改写并标记 needs_review。"""
    flags = []
    def scan(field, text):
        hits = check_listing_text(text, brand_names)
        for h in hits:
            flags.append({"field": field, **h})
        out = text
        for h in hits:
            if h["type"] == "absolute_claim":
                out = out.replace(h["word"], REWRITE_MAP.get(h["word"], "优选"))
            elif h["type"] == "unproven_efficacy":
                out = out.replace(h["word"], "")
            elif h["type"] == "brand_infringement":
                out = out.replace(h["word"], "")
        return out.strip()
    listing = dict(listing)
    listing["title_cn"] = scan("title_cn", listing.get("title_cn", ""))
    listing["title_en"] = scan("title_en", listing.get("title_en", ""))
    new_points = []
    for i, sp in enumerate(listing.get("selling_points", [])):
        nsp = dict(sp)
        nsp["text"] = scan(f"selling_points[{i}]", sp.get("text", ""))
        new_points.append(nsp)
    listing["selling_points"] = new_points
    listing["pricing_script"] = [scan(f"pricing_script[{i}]", s) for i, s in enumerate(listing.get("pricing_script", []))]
    listing["guardrail_flags"] = flags
    listing["status"] = "needs_review" if flags else "draft"
    return listing

def _en_title(keyword: str, points: list) -> str:
    en = keyword
    for cn, en_word in sorted(EN_LEXICON, key=lambda x: -len(x[0])):
        en = en.replace(cn, f" {en_word} ")
    en = " ".join(en.split())
    if en == keyword:
        en = f"Premium {keyword}"
    extras = []
    for p in points[:2]:
        for cn, en_word in EN_LEXICON:
            if cn in p and en_word not in en:
                extras.append(en_word)
    return (en + (" - " + ", ".join(extras) if extras else "")).strip()

def generate_listing(keyword: str, candidate: dict = None, breakdown: dict = None,
                     evidence: list = None, playbooks: list = None, brand_names=None) -> dict:
    evidence = evidence or []
    product_ev = [e["id"] for e in evidence if e.get("kind") in ("product", "price")][:5]
    pb_ev = [e["id"] for e in evidence if e.get("kind") == "playbook"][:3]
    words = [w["word"] for w in (breakdown or {}).get("selling_points", [])][:4]
    band = (breakdown or {}).get("price_band") or {}
    price = (candidate or {}).get("price_cny") or band.get("median")
    title_cn = keyword + ((" " + " ".join(words[:3])) if words else " 高性价比优选")
    title_cn = f"{title_cn} 家用优选款"
    selling_points = []
    for w in words[:4]:
        selling_points.append({"text": f"主打「{w}」：竞品标题高频卖点词，详情页以实拍与参数佐证",
                               "evidence_ids": product_ev})
    if not selling_points:
        selling_points.append({"text": "核心功能卖点：以实测参数与场景图呈现（待真实竞品词频补充）",
                               "evidence_ids": pb_ev})
    for pb in (playbooks or [])[:2]:
        if pb.get("steps"):
            selling_points.append({"text": f"运营技巧：{pb['steps'][0][:60]}",
                                   "evidence_ids": [f"ev-pb-{pb['id']}"]})
    detail_structure = [
        {"section": "首屏卖点", "content": "核心卖点一句话 + 场景主图"},
        {"section": "功能参数", "content": "规格表（尺寸/容量/功耗）与竞品对比"},
        {"section": "使用场景", "content": "3 个真实使用场景图 + 操作步骤"},
        {"section": "售后保障", "content": "退换政策与质保说明（引用店铺政策）"},
        {"section": "常见问题", "content": "FAQ：安装/清洁/配件"},
    ]
    pricing_script = []
    if price:
        pricing_script.append(f"锚点价 ¥{price}（真实价格带中位附近），以规格档位做价格梯度")
        pricing_script.append("首发期以优惠券做价格测试，观察转化后再定长期价")
    else:
        pricing_script.append("真实价格带不可得，定价话术待真实样本补充后生成")
    listing = {
        "keyword": keyword,
        "title_cn": title_cn,
        "title_en": _en_title(keyword, words),
        "selling_points": selling_points,
        "detail_structure": detail_structure,
        "pricing_script": pricing_script,
        "evidence_ids": sorted({eid for sp in selling_points for eid in sp["evidence_ids"]}),
        "status": "draft",
        "note": "草稿状态：须经 Pipeline 审批门人工定稿后才进入开店包",
    }
    return apply_listing_guardrails(listing, brand_names=brand_names)
