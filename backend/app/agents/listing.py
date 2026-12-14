"""上架物料生成（企业级 P0-4 + 深度优化：规则引擎/多版本/主图/评分）。

商家录入产品参数（材质/规格/适用场景/核心卖点/禁忌词/目标平台），
结合选品上下文（竞品高频词、价格带、证据、竞品品牌）由 LLM 生成
可直接上架的成稿：平台字数约束内标题、带证据引用的卖点、详情页
成稿、定价话术、搜索词。生成过护栏（绝对化用语/未证实功效/竞品
品牌/商家禁忌词），命中降级改写并标记 needs_review，绝不直接定稿。

深度优化（deep-listing）：平台标题规则引擎（淘宝 30字/60权重、拼多多/
抖音规范、堆砌/密度检查）、违规词库扩充（广告法极限词+平台违禁词，
命中明细含词/位置/规则/改法）、功能/场景/性价比三版本物料、
主图文案层级建议、完整度/合规/证据覆盖三项质量评分。后三者为
确定性计算，不依赖 LLM。

无 LLM 配置时以商家参数规则模板生成可编辑草稿，并明示 generation_mode=rule_template，不冒充 LLM 成稿。
物料可人工编辑保存（落 artifacts）并导出 Markdown/纯文本。
"""
import re
import uuid
from datetime import datetime, timezone

from pydantic import BaseModel, Field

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

# 广告法极限词（规则引擎扩充词库；有合规改写的自动改写，无改写的标记待人工）
EXTREME_WORDS = ["最高级", "最先进", "最受欢迎", "最热销", "最时尚", "最优", "最大", "最小",
                 "最多", "最少", "首个", "首家", "首款", "独家", "绝无仅有", "史无前例",
                 "万能", "百分之百", "终身", "包治", "销量之王", "人气之王", "第一品牌",
                 "领导品牌", "驰名商标", "国家免检", "免检产品", "特供", "专供"]
EXTREME_REWRITE = {
    "最高级": "高级", "最先进": "先进", "最受欢迎": "受欢迎", "最热销": "热销",
    "最时尚": "时尚", "最优": "优选", "最大": "大", "最小": "小巧", "最多": "多",
    "最少": "少", "独家": "特色", "绝无仅有": "少见", "史无前例": "少见",
    "百分之百": "高比例", "销量之王": "热销款", "人气之王": "人气款",
    "第一品牌": "口碑品牌", "领导品牌": "口碑品牌", "驰名商标": "注册商标",
    "国家免检": "质检合格", "免检产品": "质检产品", "特供": "供应", "专供": "供应",
}
# 裸「最」：排除最近/最后/最终/最初等非极限用法；复合极限词覆盖处不重复命中
_BARE_ZUI_RE = re.compile(r"最(?![近后终初])")

# 平台违禁词（导流/虚假交易类，各平台通用；命中从文案移除）
PLATFORM_FORBIDDEN_WORDS = ["刷单", "刷好评", "刷销量", "好评返现", "返现", "加微信", "微信号",
                            "微信", "加QQ", "QQ号", "加V", "加v", "私下交易", "线下交易",
                            "站外交易", "私信加", "跳楼价", "血亏甩卖", "0元购"]
# 标题软性风险词（仅标题语境提示，不自动移除）
TITLE_SOFT_WORDS = ["扫码", "二维码", "免费送", "清仓处理"]

_PHONE_RE = re.compile(r"1[3-9]\d{9}")
_URL_RE = re.compile(r"(https?://|www\.|[A-Za-z0-9-]+\.(com|cn|net|top|xyz)\b)")

# 目标平台标题规范。title_max_chars 为旧版字符上限（护栏截断口径，保持兼容）；
# title_max_weight 为规则引擎计长上限（淘宝/天猫汉字计 2，即 30 汉字/60 权重字符，
# 其余平台汉字计 1）。forbidden_symbols 为平台标题禁用符号；
# other_platform_words 为标题中不得出现的其他平台名。
_COMMON_SYMBOLS = "★☆♥❤【】〖〗▂▅▇█✿♡"
PLATFORM_RULES = {
    "taobao": {"label": "淘宝", "title_max_chars": 60, "title_max_weight": 60, "weight_cjk": 2,
               "title_min_weight": 20, "forbidden_symbols": _COMMON_SYMBOLS,
               "other_platform_words": ["拼多多", "京东", "抖音", "快手", "小红书"]},
    "tmall": {"label": "天猫", "title_max_chars": 60, "title_max_weight": 60, "weight_cjk": 2,
              "title_min_weight": 20, "forbidden_symbols": _COMMON_SYMBOLS,
              "other_platform_words": ["拼多多", "京东", "抖音", "快手", "小红书"]},
    "pinduoduo": {"label": "拼多多", "title_max_chars": 60, "title_max_weight": 60, "weight_cjk": 1,
                  "title_min_weight": 15, "forbidden_symbols": _COMMON_SYMBOLS,
                  "other_platform_words": ["淘宝", "天猫", "京东", "抖音", "快手"]},
    "jd": {"label": "京东", "title_max_chars": 60, "title_max_weight": 60, "weight_cjk": 1,
           "title_min_weight": 15, "forbidden_symbols": _COMMON_SYMBOLS,
           "other_platform_words": ["淘宝", "天猫", "拼多多", "抖音"]},
    "douyin": {"label": "抖音电商", "title_max_chars": 60, "title_max_weight": 60, "weight_cjk": 1,
               "title_min_weight": 15, "forbidden_symbols": _COMMON_SYMBOLS,
               "other_platform_words": ["淘宝", "天猫", "拼多多", "京东", "快手"]},
    "amazon": {"label": "Amazon", "title_max_chars": 200, "title_max_weight": 200, "weight_cjk": 1,
               "title_min_weight": 20, "forbidden_symbols": "★☆♥【】",
               "other_platform_words": []},
    "aliexpress": {"label": "速卖通", "title_max_chars": 128, "title_max_weight": 128, "weight_cjk": 1,
                   "title_min_weight": 20, "forbidden_symbols": "★☆♥【】",
                   "other_platform_words": []},
    "shopee": {"label": "Shopee", "title_max_chars": 120, "title_max_weight": 120, "weight_cjk": 1,
               "title_min_weight": 20, "forbidden_symbols": "★☆♥【】",
               "other_platform_words": []},
    "shopify": {"label": "Shopify", "title_max_chars": 255, "title_max_weight": 255, "weight_cjk": 1,
                "title_min_weight": 10, "forbidden_symbols": "",
                "other_platform_words": []},
}
DEFAULT_PLATFORM = "taobao"


def _resolve_platform(platform: str = None) -> str:
    return platform if platform in PLATFORM_RULES else DEFAULT_PLATFORM


def _is_cjk(ch: str) -> bool:
    return "\u4e00" <= ch <= "\u9fff" or "\u3400" <= ch <= "\u4dbf"


def title_weight(title: str, rule: dict) -> int:
    """按平台口径计算标题权重长度（淘宝汉字计 2，其余计 1）。"""
    w_cjk = rule.get("weight_cjk", 1)
    return sum(w_cjk if _is_cjk(ch) else 1 for ch in (title or ""))


def _limit_desc(rule: dict) -> str:
    if rule.get("weight_cjk") == 2:
        return f"{rule['title_max_weight'] // 2} 汉字/{rule['title_max_weight']} 权重字符"
    return f"{rule['title_max_weight']} 字符"


def _now():
    return datetime.now(timezone.utc).isoformat()


# ---------- 产品参数与选品上下文（接口契约） ----------

class ProductParams(BaseModel):
    """商家录入的产品参数：物料生成的事实来源（LLM 不得编造参数外信息）。"""
    product_name: str
    category: str = ""
    material: str = ""
    specs: dict = Field(default_factory=dict)
    scenarios: list = Field(default_factory=list)
    core_selling_points: list = Field(default_factory=list)
    forbidden_words: list = Field(default_factory=list)
    target_platform: str = DEFAULT_PLATFORM
    price_cny: float = None
    brand: str = ""


class SelectionContext(BaseModel):
    """选品模块 → 物料生成的接口契约。选品模块未就绪时以此结构对接。"""
    competitor_keywords: list = Field(default_factory=list)
    price_band: dict = Field(default_factory=dict)
    evidence: list = Field(default_factory=list)
    brand_names: list = Field(default_factory=list)
    candidate: dict = Field(default_factory=dict)


def selection_context_from_breakdown(breakdown: dict = None, evidence: list = None,
                                     brand_names=None, candidate: dict = None) -> SelectionContext:
    """把现有竞品 breakdown（services.analysis.competitor_breakdown 形状）
    映射为选品上下文契约。"""
    breakdown = breakdown or {}
    words = [{"word": w.get("word"), "count": w.get("count")}
             for w in (breakdown.get("selling_points") or []) if w.get("word")]
    band = breakdown.get("price_band") or {}
    return SelectionContext(
        competitor_keywords=words,
        price_band={k: band.get(k) for k in ("min", "median", "max", "count")
                    if band.get(k) is not None},
        evidence=evidence or [],
        brand_names=list(brand_names or []),
        candidate=candidate or {})


# ---------- 护栏与规则引擎 ----------

def _hit(word, htype, rule, severity, suggestion, start, occurrences=1):
    return {"word": word, "type": htype, "rule": rule, "severity": severity,
            "suggestion": suggestion, "position": [start, start + len(word)],
            "occurrences": occurrences}


def _word_hit(text, word, htype, rule, severity, suggestion):
    start = text.find(word)
    if start < 0:
        return None
    return _hit(word, htype, rule, severity, suggestion, start, text.count(word))


def check_listing_text(text: str, brand_names=None, forbidden_words=None,
                       platform: str = None) -> list:
    """返回护栏命中列表 [{word, type, rule, severity, suggestion, position, occurrences}]。

    未传 platform 时为旧版口径（绝对化/功效/品牌/禁忌四类）；
    传 platform 时扩充扫描广告法极限词与平台违禁词。
    """
    text = text or ""
    flags = []
    covered = []  # 已命中区间，避免复合词与裸「最」重复命中

    def add(hit):
        if hit is None:
            return
        s, e = hit["position"]
        if any(s < ce and cs < e for cs, ce in covered):
            return
        covered.append((s, e))
        flags.append(hit)

    for w in ABSOLUTE_WORDS:
        add(_word_hit(text, w, "absolute_claim", "ad_law_absolute", "error",
                      f"「{w}」为绝对化用语（广告法风险），建议改写为「{REWRITE_MAP.get(w, '优选')}」"))
    for w in EFFICACY_WORDS:
        add(_word_hit(text, w, "unproven_efficacy", "unproven_efficacy", "error",
                      f"「{w}」为未证实功效宣称，建议删除或改为可验证的功能描述"))
    for b in (brand_names or []):
        if b and len(b) >= 2:
            add(_word_hit(text, b, "brand_infringement", "brand_infringement", "error",
                          f"文案含竞品品牌名「{b}」，涉嫌商标侵权，建议移除"))
    for w in (forbidden_words or []):
        if w:
            add(_word_hit(text, w, "forbidden_word", "merchant_forbidden", "error",
                          f"「{w}」为商家禁忌词，已移除"))
    if platform:
        for w in EXTREME_WORDS:
            rewrite = EXTREME_REWRITE.get(w)
            suggestion = (f"「{w}」为广告法极限词，建议改写为「{rewrite}」" if rewrite
                          else f"「{w}」为广告法极限词，建议删除或改为可验证的表述")
            add(_word_hit(text, w, "extreme_word", "ad_law_extreme", "error", suggestion))
        zui_matches = list(_BARE_ZUI_RE.finditer(text))
        for m in zui_matches:
            before = len(flags)
            add(_hit("最", "extreme_word", "ad_law_extreme_bare_zui", "warning",
                     "「最」为极限表述（广告法风险），建议改为「较/更」或删除",
                     m.start(), len(zui_matches)))
            if len(flags) > before:
                break
        for w in PLATFORM_FORBIDDEN_WORDS:
            add(_word_hit(text, w, "platform_forbidden", "platform_forbidden", "error",
                          f"「{w}」为平台违禁词（导流/虚假交易风险），已移除"))
    return flags


def _repeated_substrings(title: str, min_count: int = 3) -> list:
    """找重复出现的 2-4 字子串（关键词堆砌信号），返回 [{word, count, position}]。"""
    candidates = {}
    for n in (4, 3, 2):
        for i in range(len(title) - n + 1):
            sub = title[i:i + n]
            if not any(_is_cjk(ch) or ch.isdigit() for ch in sub):
                continue
            if sub in candidates:
                continue
            count = title.count(sub)
            if count >= min_count:
                candidates[sub] = {"word": sub, "count": count,
                                   "position": [title.find(sub), title.find(sub) + n]}
    ordered = sorted(candidates.values(), key=lambda c: (-len(c["word"]), -c["count"]))
    selected = []
    for cand in ordered:
        if any(cand["word"] in s["word"] and cand["count"] == s["count"] for s in selected):
            continue
        selected.append(cand)
        if len(selected) >= 3:
            break
    return selected


def check_title_rules(title: str, platform: str = None, keywords=None,
                      field: str = "title_cn") -> dict:
    """平台标题规则检查：长度/符号/跨平台词/导流/堆砌/密度/标点。

    返回 {"hits": [...], "metrics": {...}}，命中含词、位置、规则、严重度、改法。
    """
    platform = _resolve_platform(platform)
    rule = PLATFORM_RULES[platform]
    title = title or ""
    hits = []

    def add(word, rule_id, severity, suggestion, start, occurrences=1):
        hits.append({"field": field, **_hit(word, rule_id, rule_id, severity,
                                            suggestion, start, occurrences)})

    weight = title_weight(title, rule)
    hanzi = sum(1 for ch in title if _is_cjk(ch))
    metrics = {"char_count": len(title), "hanzi_count": hanzi, "weight": weight,
               "weight_limit": rule["title_max_weight"], "limit_desc": _limit_desc(rule),
               "platform": platform, "platform_label": rule["label"],
               "keyword_density": {}, "repeated_keywords": []}
    if not title.strip():
        add("", "title_empty", "error", "标题为空，请填写含核心词的标题", 0)
        return {"hits": hits, "metrics": metrics}
    if weight > rule["title_max_weight"]:
        acc, cut = 0, len(title)
        for i, ch in enumerate(title):
            acc += rule.get("weight_cjk", 1) if _is_cjk(ch) else 1
            if acc > rule["title_max_weight"]:
                cut = i
                break
        add(title[cut:], "title_too_long", "error",
            f"{rule['label']}标题上限 {_limit_desc(rule)}，当前权重 {weight}，"
            "请精简（优先保留核心词+核心卖点，删重复修饰）", cut)
    elif weight < rule.get("title_min_weight", 0):
        add(title, "title_too_short", "warning",
            f"标题偏短（权重 {weight}，建议 ≥{rule['title_min_weight']}），"
            "补充核心词、规格与场景词以扩大搜索覆盖", 0)
    for sym in rule.get("forbidden_symbols", ""):
        if sym in title:
            add(sym, "forbidden_symbol", "warning",
                f"「{sym}」为{rule['label']}标题禁用符号，请删除", title.find(sym),
                title.count(sym))
    for w in rule.get("other_platform_words", []):
        if w in title:
            add(w, "other_platform_word", "error",
                f"标题含其他平台名「{w}」，{rule['label']}禁止跨平台导流，请移除",
                title.find(w), title.count(w))
    for m in _PHONE_RE.finditer(title):
        add(m.group(), "contact_info", "error",
            "标题含手机号，属站外导流违规，请移除", m.start())
    for m in _URL_RE.finditer(title):
        add(m.group(), "contact_info", "error",
            "标题含网址，属站外导流违规，请移除", m.start())
    repeated = _repeated_substrings(title)
    metrics["repeated_keywords"] = repeated
    for rep in repeated:
        severity = "error" if rep["count"] >= 5 else "warning"
        add(rep["word"], "keyword_stuffing", severity,
            f"关键词「{rep['word']}」重复 {rep['count']} 次，属堆砌，保留 1-2 次即可",
            rep["position"][0], rep["count"])
    for kw in (keywords or []):
        kw = str(kw).strip()
        if len(kw) < 2:
            continue
        occ = title.count(kw)
        if not occ:
            continue
        density = round(occ * len(kw) / max(len(title), 1), 3)
        metrics["keyword_density"][kw] = density
        if occ >= 3 or (occ >= 2 and density > 0.25):
            add(kw, "keyword_density", "warning",
                f"关键词「{kw}」出现 {occ} 次（密度 {density:.0%}）过高，"
                "保留 1-2 次并换用同义/长尾词", title.find(kw), occ)
    for m in re.finditer(r"([^\w\s])\1{2,}", title):
        add(m.group(), "punctuation_abuse", "info",
            "连续重复标点影响标题规范与点击，请删减", m.start())
    if "  " in title:
        add("  ", "excessive_spaces", "info", "标题含连续空格，请合并为单个空格",
            title.find("  "))
    for w in TITLE_SOFT_WORDS:
        if w in title:
            add(w, "title_soft_word", "warning",
                f"「{w}」在标题中易被判定导流/虚假促销，建议移除或改到详情说明",
                title.find(w), title.count(w))
    return {"hits": hits, "metrics": metrics}


def analyze_listing_rules(listing: dict, platform: str = None, brand_names=None,
                          forbidden_words=None, keywords=None) -> dict:
    """对整份物料做规则分析（不改写）：标题结构规则 + 全字段词库扫描。"""
    platform = _resolve_platform(platform or listing.get("target_platform"))
    rule = PLATFORM_RULES[platform]
    params = listing.get("product_params") or {}
    forbidden = forbidden_words if forbidden_words is not None else (params.get("forbidden_words") or [])
    density_keywords = list(dict.fromkeys(
        [str(k) for k in (keywords or [])]
        + [str(k) for k in (listing.get("search_keywords") or [])]))
    hits = []

    title_check = check_title_rules(listing.get("title_cn", ""), platform,
                                    keywords=density_keywords)
    hits.extend(title_check["hits"])
    for h in check_listing_text(listing.get("title_cn", ""), brand_names, forbidden, platform):
        hits.append({"field": "title_cn", **h})
    title_en = listing.get("title_en", "") or ""
    if title_en and len(title_en) > rule["title_max_chars"]:
        hits.append({"field": "title_en",
                     **_hit(title_en[rule["title_max_chars"]:], "title_too_long",
                            "title_too_long", "error",
                            f"英文标题超过 {rule['label']}上限 {rule['title_max_chars']} 字符，请精简",
                            rule["title_max_chars"])})
    for h in check_listing_text(title_en, brand_names, forbidden, platform):
        hits.append({"field": "title_en", **h})

    def scan_field(field, text):
        for h in check_listing_text(text or "", brand_names, forbidden, platform):
            hits.append({"field": field, **h})

    for i, sp in enumerate(listing.get("selling_points") or []):
        scan_field(f"selling_points[{i}]", sp.get("text", "") if isinstance(sp, dict) else str(sp))
    for i, sec in enumerate(listing.get("detail_sections") or listing.get("detail_structure") or []):
        scan_field(f"detail_sections[{i}]", sec.get("content", "") if isinstance(sec, dict) else str(sec))
    for i, s in enumerate(listing.get("pricing_script") or []):
        scan_field(f"pricing_script[{i}]", s)
    for i, s in enumerate(listing.get("search_keywords") or []):
        scan_field(f"search_keywords[{i}]", s)

    summary = {"error": 0, "warning": 0, "info": 0}
    for h in hits:
        summary[h.get("severity", "info")] = summary.get(h.get("severity", "info"), 0) + 1
    return {"platform": platform, "platform_label": rule["label"],
            "rule_hits": hits, "title_metrics": title_check["metrics"], "summary": summary}


_REMOVE_TYPES = {"unproven_efficacy", "brand_infringement", "forbidden_word",
                 "platform_forbidden"}


def _guardrail_action(hit: dict) -> str:
    if hit["type"] == "absolute_claim":
        return "rewritten"
    if hit["type"] == "extreme_word" and hit["word"] in EXTREME_REWRITE:
        return "rewritten"
    if hit["type"] in _REMOVE_TYPES:
        return "removed"
    return "flagged"


def apply_listing_guardrails(listing: dict, brand_names=None, forbidden_words=None,
                             platform: str = None) -> dict:
    """扫描标题/卖点/详情/话术/搜索词，命中降级改写并标记 needs_review。

    旧行为不变（绝对化改写、功效/品牌/禁忌移除、超长截断）；新增：
    极限词/平台违禁词扫描、rule_hits 命中明细（含处置动作）、
    quality_score 质量评分、main_image_suggestion 主图建议。
    """
    import copy
    resolved = _resolve_platform(platform or listing.get("target_platform"))
    original = copy.deepcopy(listing)
    flags = []

    def scan(field, text):
        hits = check_listing_text(text or "", brand_names, forbidden_words,
                                  platform=resolved)
        for h in hits:
            flags.append({"field": field, **h})
        out = text or ""
        for h in hits:
            action = _guardrail_action(h)
            if action == "rewritten":
                out = out.replace(h["word"], REWRITE_MAP.get(h["word"])
                                  or EXTREME_REWRITE.get(h["word"], "优选"))
            elif action == "removed":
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
    new_sections = []
    for i, sec in enumerate(listing.get("detail_sections") or listing.get("detail_structure") or []):
        nsec = dict(sec)
        nsec["content"] = scan(f"detail_sections[{i}]", sec.get("content", ""))
        new_sections.append(nsec)
    if new_sections:
        listing["detail_sections"] = new_sections
    listing["pricing_script"] = [scan(f"pricing_script[{i}]", s)
                                 for i, s in enumerate(listing.get("pricing_script", []))]
    listing["search_keywords"] = [scan(f"search_keywords[{i}]", s)
                                  for i, s in enumerate(listing.get("search_keywords", []))]
    listing["search_keywords"] = [k for k in listing["search_keywords"] if k]

    rule = PLATFORM_RULES[resolved]
    truncated = set()
    limit = rule["title_max_chars"]
    for field in ("title_cn", "title_en"):
        title = listing.get(field, "")
        if len(title) > limit:
            flags.append({"field": field, "word": title[limit:], "type": "title_too_long",
                          "rule": "title_too_long", "severity": "error",
                          "position": [limit, len(title)], "occurrences": 1,
                          "suggestion": f"{rule['label']}标题上限 {limit} 字，已截断，请人工精简"})
            listing[field] = title[:limit].strip()
            truncated.add(field)
    listing["guardrail_flags"] = flags

    # 规则命中明细：基于原始草稿分析，逐项标注护栏处置动作
    analysis = analyze_listing_rules(original, resolved, brand_names, forbidden_words)
    flag_keys = {(f["field"], f["word"]): f for f in flags}
    rule_hits = []
    for h in analysis["rule_hits"]:
        item = dict(h)
        key = (h.get("field"), h.get("word"))
        if h.get("rule") == "title_too_long" and h.get("field") in truncated:
            item["action"] = "truncated"
        elif key in flag_keys:
            item["action"] = _guardrail_action(flag_keys[key])
        else:
            item["action"] = "flagged"
        rule_hits.append(item)
    listing["rule_hits"] = rule_hits
    listing["title_metrics"] = analysis["title_metrics"]

    # 质量评分与主图建议基于护栏处理后的成稿（确定性计算）
    listing["quality_score"] = score_listing_quality(listing, resolved,
                                                     brand_names=brand_names,
                                                     forbidden_words=forbidden_words)
    listing["main_image_suggestion"] = build_main_image_suggestion(listing)

    if listing.get("status") != "needs_llm":
        remaining = analyze_listing_rules(listing, resolved, brand_names, forbidden_words)
        has_error = any(h.get("severity") == "error" for h in remaining["rule_hits"])
        listing["status"] = "needs_review" if (flags or has_error) else "draft"
    return listing


# ---------- 主图文案建议与质量评分（确定性） ----------

def _shorten(text: str, max_chars: int) -> str:
    text = re.sub(r"\s+", " ", (text or "")).strip()
    if len(text) <= max_chars:
        return text
    cut = text[:max_chars]
    for sep in "，。；、,;：:·":
        idx = cut.rfind(sep)
        if idx >= max_chars * 0.5:
            return cut[:idx]
    # 避免在 ASCII 字母串中间截断（如 8cm 只剩 8c）：去掉尾部残缺字母
    nxt = text[max_chars:max_chars + 1]
    if cut[-1:].isascii() and cut[-1:].isalpha() and nxt.isascii() and nxt.isalnum():
        trimmed = cut.rstrip("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ")
        if len(trimmed) >= max_chars * 0.5:
            return trimmed
    return cut


def build_main_image_suggestion(listing: dict) -> dict:
    """由卖点生成主图文字层级（主标/副标/角标/卖点条），只截断重组既有文案。

    每项带证据引用；无生成卖点时退回商家核心卖点并明示来源。
    """
    params = listing.get("product_params") or {}
    points = [{"text": sp.get("text", ""), "evidence_ids": sp.get("evidence_ids") or []}
              for sp in (listing.get("selling_points") or [])
              if isinstance(sp, dict) and (sp.get("text") or "").strip()]
    source = "selling_points"
    if not points:
        points = [{"text": str(p), "evidence_ids": ["product-params"]}
                  for p in (params.get("core_selling_points") or []) if str(p).strip()]
        source = "merchant_params" if points else "none"
    product_name = params.get("product_name") or listing.get("keyword", "")
    main_title = {"text": _shorten(product_name, 12), "evidence_ids": ["product-params"]}
    subtitle = ({"text": _shorten(points[0]["text"], 16),
                 "evidence_ids": points[0]["evidence_ids"]} if points
                else {"text": "", "evidence_ids": []})
    price = params.get("price_cny")
    specs = params.get("specs") or {}
    if price:
        badge = {"text": f"到手价 ¥{float(price):g}", "evidence_ids": ["product-params"]}
    elif specs:
        k, v = next(iter(specs.items()))
        badge = {"text": _shorten(f"{k} {v}", 10), "evidence_ids": ["product-params"]}
    elif params.get("category"):
        badge = {"text": _shorten(params["category"], 8), "evidence_ids": ["product-params"]}
    else:
        badge = {"text": "", "evidence_ids": []}
    strip = [{"text": _shorten(p["text"], 10), "evidence_ids": p["evidence_ids"]}
             for p in points[:3]]
    notes = []
    if source == "merchant_params":
        notes.append("基于商家录入核心卖点（未经 LLM 生成），生成物料后按成稿卖点更新")
    if len(points) < 3:
        notes.append(f"卖点仅 {len(points)} 条，卖点条未填满：补充可验证卖点后再定稿主图")
    if not badge["text"]:
        notes.append("角标为空：录入售价或规格亮点后自动生成")
    evidence_ids = sorted({e for p in points[:3] for e in p["evidence_ids"]})
    return {
        "main_title": main_title,
        "subtitle": subtitle,
        "badge": badge,
        "selling_point_strip": strip,
        "layout": {
            "main_title": "主标：画面上方居中大字，约占画面宽 60%",
            "subtitle": "副标：主标下方一行小字，点明首要卖点",
            "badge": "角标：右上角色块，突出价格或规格亮点",
            "selling_point_strip": "卖点条：画面底部横条，至多 3 项，图标+短文案",
        },
        "evidence_ids": evidence_ids,
        "source": source,
        "notes": notes,
    }


def score_listing_quality(listing: dict, platform: str = None, brand_names=None,
                          forbidden_words=None) -> dict:
    """物料质量评分：完整度/合规/卖点证据覆盖三项 0-100 + 低分项改法。

    纯确定性计算：完整度按要素齐备程度，合规按剩余规则命中扣分，
    证据覆盖按带有效证据引用的卖点占比。
    """
    resolved = _resolve_platform(platform or listing.get("target_platform"))
    rule = PLATFORM_RULES[resolved]
    issues = []

    def issue(dimension, text, fix, severity="warning"):
        issues.append({"dimension": dimension, "issue": text, "fix": fix,
                       "severity": severity})

    # 完整度（100）
    comp = 0
    title = (listing.get("title_cn") or "").strip()
    if title:
        comp += 12
        weight = title_weight(title, rule)
        if rule.get("title_min_weight", 0) <= weight <= rule["title_max_weight"]:
            comp += 8
        else:
            comp += 4
            issue("completeness", f"标题权重 {weight} 不在健康区间"
                  f"（{rule.get('title_min_weight', 0)}-{rule['title_max_weight']}）",
                  "按平台上限精简或补核心词/规格词")
    else:
        issue("completeness", "中文标题为空", "生成或填写含核心词的标题", "error")
    if (listing.get("title_en") or "").strip():
        comp += 5
    else:
        issue("completeness", "英文标题为空", "补充英文标题以覆盖跨境/双语搜索", "info")
    points = [p for p in (listing.get("selling_points") or []) if isinstance(p, dict)]
    n_points = len(points)
    comp += {0: 0, 1: 6, 2: 11, 3: 16}.get(n_points, 20)
    if n_points < 4:
        issue("completeness", f"卖点 {n_points} 条（建议 4-6 条）",
              "补充可验证的功能/场景卖点")
    if points and sum(len(p.get("text", "")) for p in points) / n_points >= 8:
        comp += 5
    elif points:
        issue("completeness", "卖点文案过短", "每条卖点写清功能+收益（如「防滑底座，刹车不晃动」）")
    sections = listing.get("detail_sections") or listing.get("detail_structure") or []
    nonempty = [s for s in sections if isinstance(s, dict) and (s.get("content") or "").strip()]
    comp += min(len(nonempty), 5) * 4
    if len(nonempty) < 5:
        issue("completeness", f"详情章节 {len(nonempty)}/5 齐备",
              "补齐首屏卖点/功能参数/使用场景/售后保障/常见问题")
    if sum(len(s.get("content", "")) for s in nonempty) >= 200:
        comp += 5
    elif nonempty:
        issue("completeness", "详情内容偏短（合计 <200 字）", "每章扩充到可直接上架的成稿长度")
    if any((s or "").strip() for s in (listing.get("pricing_script") or [])):
        comp += 10
    else:
        issue("completeness", "定价话术为空", "补充锚点价/档位话术（只用价格带数字）")
    keywords = [k for k in (listing.get("search_keywords") or []) if str(k).strip()]
    if len(keywords) >= 8:
        comp += 15
    elif len(keywords) >= 5:
        comp += 10
        issue("completeness", f"搜索词 {len(keywords)} 个（建议 8-12 个）", "补充长尾/场景搜索词")
    elif keywords:
        comp += 5
        issue("completeness", f"搜索词仅 {len(keywords)} 个", "补充到 8-12 个核心+长尾词")
    else:
        issue("completeness", "搜索词为空", "补充 8-12 个搜索词")
    completeness = min(comp, 100)

    # 合规（100 起扣）
    analysis = analyze_listing_rules(listing, resolved, brand_names, forbidden_words)
    deduct = {"error": 15, "warning": 5, "info": 2}
    compliance = 100
    for h in analysis["rule_hits"]:
        compliance -= deduct.get(h.get("severity", "info"), 2)
        if h.get("severity") in ("error", "warning"):
            issue("compliance",
                  f"{h.get('field')}「{h.get('word')}」{h.get('rule')}",
                  h.get("suggestion", ""), h.get("severity"))
    compliance = max(0, compliance)

    # 卖点证据覆盖
    if not points:
        evidence_coverage = 0
        issue("evidence_coverage", "无卖点可评估证据覆盖", "先生成卖点并逐条引用证据", "error")
    else:
        covered = sum(1 for p in points
                      if p.get("evidence_ids") and not p.get("speculated"))
        evidence_coverage = round(covered / n_points * 100)
        if covered < n_points:
            issue("evidence_coverage",
                  f"{n_points - covered}/{n_points} 条卖点无有效证据引用（推测）",
                  "为推测卖点补充实测/参数证据，或删除无据宣称")
    overall = round(0.35 * completeness + 0.35 * compliance + 0.30 * evidence_coverage)
    return {"completeness": completeness, "compliance": compliance,
            "evidence_coverage": evidence_coverage, "overall": overall,
            "issues": issues,
            "method": "确定性评分：完整度 35% + 合规 35% + 卖点证据覆盖 30%"}


# ---------- LLM 成稿生成 ----------

class ListingDraft(BaseModel):
    title_cn: str = ""
    title_en: str = ""
    selling_points: list = Field(default_factory=list)
    detail_sections: list = Field(default_factory=list)
    pricing_script: list = Field(default_factory=list)
    search_keywords: list = Field(default_factory=list)


VERSION_ANGLES = {
    "functional": {"label": "功能型",
                   "instruction": "标题前置核心功能词与关键参数，卖点逐条对应规格参数，详情侧重功能参数与使用方法。"},
    "scenario": {"label": "场景型",
                 "instruction": "标题与卖点围绕使用场景与人群痛点展开，详情侧重场景代入（不得编造效果数据）。"},
    "value": {"label": "性价比型",
              "instruction": "标题与话术突出价格带位置与配置性价比，价格表述只能使用给定价格带数字，详情侧重同价位配置对比（不点名竞品品牌）。"},
}


def _normalize_versions(versions) -> list:
    if versions is None:
        return []
    if isinstance(versions, int):
        return list(VERSION_ANGLES)[:max(0, min(versions, len(VERSION_ANGLES)))]
    out = []
    for v in versions or []:
        if v in VERSION_ANGLES and v not in out:
            out.append(v)
    return out


def _needs_llm_result(params: ProductParams, versions_requested: bool = False) -> dict:
    from ..config import llm_status
    result = {
        "status": "needs_llm",
        "generation_mode": "needs_llm",
        "keyword": params.product_name,
        "product_params": params.model_dump(),
        "target_platform": params.target_platform,
        "title_cn": "", "title_en": "", "selling_points": [],
        "detail_sections": [], "pricing_script": [], "search_keywords": [],
        "evidence_ids": [], "guardrail_flags": [], "rule_hits": [],
        "llm_status": llm_status(),
        "note": "需配置 LLM 后才能生成上架物料：设置 DEEPSEEK_API_KEY，"
                "或 LLM_API_KEY + LLM_BASE_URL + LLM_MODEL（任意 OpenAI-compatible 服务）。"
                "未配置时不产出模板文案冒充生成结果。",
    }
    if versions_requested:
        result["versions"] = []
        result["note"] += "多版本生成同样需 LLM，未产出任何版本文案。"
    # 确定性字段如实计算：质量评分反映空物料，主图建议只用商家录入卖点
    result["quality_score"] = score_listing_quality(result, params.target_platform)
    result["main_image_suggestion"] = build_main_image_suggestion(result)
    result["title_metrics"] = check_title_rules("", params.target_platform)["metrics"]
    return result


def _evidence_pool(context: SelectionContext) -> list:
    pool = [{"id": "product-params", "kind": "params", "title": "商家录入产品参数",
             "is_demo": False}]
    for e in context.evidence or []:
        if e.get("id"):
            pool.append({"id": e["id"], "kind": e.get("kind", "evidence"),
                         "title": e.get("title", ""), "is_demo": bool(e.get("is_demo", True))})
    if context.competitor_keywords:
        pool.append({"id": "competitor-keywords", "kind": "competitor",
                     "title": "竞品标题高频词", "is_demo": False})
    if context.price_band:
        pool.append({"id": "price-band", "kind": "price",
                     "title": "竞品价格带", "is_demo": False})
    return pool


def _draft_to_listing(draft: ListingDraft, params: ProductParams,
                      context: SelectionContext, platform: str, pool: list,
                      usage: dict) -> dict:
    """把一份 LLM 草稿组装为物料：证据引用校验 + 护栏（含规则/评分/主图）。"""
    from .guardrails import validate_claims
    points_in = []
    for sp in draft.selling_points:
        if isinstance(sp, dict):
            points_in.append({"text": sp.get("text", ""),
                              "evidence_ids": sp.get("evidence_ids") or []})
        else:
            points_in.append({"text": str(sp), "evidence_ids": []})
    validated = validate_claims(points_in, [e["id"] for e in pool])
    listing = {
        "status": "draft",
        "generation_mode": "llm",
        "executor": "llm",
        "keyword": params.product_name,
        "product_params": params.model_dump(),
        "target_platform": platform,
        "title_cn": draft.title_cn,
        "title_en": draft.title_en,
        "selling_points": validated["claims"],
        "detail_sections": [dict(s) if isinstance(s, dict) else {"section": "", "content": str(s)}
                            for s in draft.detail_sections],
        "pricing_script": [str(s) for s in draft.pricing_script],
        "search_keywords": [str(s) for s in draft.search_keywords],
        "evidence_ids": validated["cited_evidence_ids"],
        "claims_downgraded": validated["downgraded"],
        "usage": usage,
        "note": "草稿状态：须经人工定稿后才进入开店包；标注「推测」的卖点无证据支撑，建议补充实测后再用。",
    }
    return apply_listing_guardrails(listing, brand_names=context.brand_names,
                                    forbidden_words=params.forbidden_words,
                                    platform=platform)



def _clean_text(value, limit=80):
    text = " ".join(str(value or "").split())
    return text[:limit].strip()


def _unique_texts(values, limit=12):
    out = []
    for value in values:
        text = _clean_text(value, 60)
        if text and text not in out:
            out.append(text)
        if len(out) >= limit:
            break
    return out


def _rule_template_draft(params: ProductParams, context: SelectionContext,
                         angle: str | None = None) -> ListingDraft:
    """规则模板草稿：只使用商家参数与选品上下文中的事实。

    这不是 LLM 成稿；调用方会标注 generation_mode=rule_template，商家须人工定稿。
    无参数支撑的功效/销量/材质不编造，缺失项在详情中明示待补充。
    """
    name = _clean_text(params.product_name, 40) or _clean_text(params.category, 40) or "商品"
    category = _clean_text(params.category, 30)
    material = _clean_text(params.material, 30)
    specs = []
    for key, value in (params.specs or {}).items():
        k = _clean_text(key, 20)
        v = _clean_text(value, 40)
        if k and v:
            specs.append(f"{k}：{v}")
    scenarios = _unique_texts(params.scenarios or [], 4)
    merchant_points = _unique_texts(params.core_selling_points or [], 6)
    competitor_words = _unique_texts([
        w.get("word") if isinstance(w, dict) else w
        for w in (context.competitor_keywords or [])], 8)
    price_band = context.price_band or {}
    price = params.price_cny or price_band.get("median")

    title_parts = [name]
    if angle == "scenario" and scenarios:
        title_parts.append(scenarios[0])
    elif angle == "value" and price:
        title_parts.append(f"参考价¥{price:g}")
    if merchant_points:
        title_parts.append(merchant_points[0])
    if specs:
        title_parts.append(specs[0].split("：", 1)[-1])
    if category and category not in name:
        title_parts.append(category)
    title_cn = " ".join(_unique_texts(title_parts, 5))[:60]
    title_en = _clean_text(name, 80)
    if not any("a" <= ch.lower() <= "z" for ch in title_en):
        title_en = "Product Listing Draft"

    points = []
    for text in merchant_points:
        points.append({"text": text, "evidence_ids": ["product-params"]})
    for spec in specs[:3]:
        points.append({"text": f"规格参数：{spec}", "evidence_ids": ["product-params"]})
    if material:
        points.append({"text": f"材质：{material}（以商家录入参数为准）", "evidence_ids": ["product-params"]})
    for word in competitor_words[:2]:
        points.append({"text": f"可参考竞品高频词「{word}」优化表达，发布前请结合实物复核",
                       "evidence_ids": ["competitor-keywords"]})
    if scenarios:
        points.append({"text": f"适用场景：{'、'.join(scenarios)}", "evidence_ids": ["product-params"]})
    if not points:
        points.append({"text": f"{name}：请补充核心卖点与规格参数后定稿", "evidence_ids": ["product-params"]})
    points = points[:6]

    spec_text = "；".join(specs) if specs else "规格参数待商家补充（请填写容量、尺寸、重量等可验证信息）"
    scenario_text = "、".join(scenarios) if scenarios else "使用场景待商家补充（请填写目标人群与典型使用情境）"
    material_text = material or "材质待商家补充"
    detail_sections = [
        {"section": "首屏卖点", "content": f"{name}，{merchant_points[0] if merchant_points else '核心卖点待商家补充'}。本页为规则模板草稿，发布前请按实物与店铺政策复核。"},
        {"section": "功能参数", "content": f"类目：{category or '待补充'}；材质：{material_text}；规格：{spec_text}。"},
        {"section": "使用场景", "content": f"适用场景：{scenario_text}。请补充真实使用照片或实测说明后再发布。"},
        {"section": "售后保障", "content": "售后政策请按店铺实际退换货规则填写；如涉及保修、运费或安装服务，请在发布前逐项确认。"},
        {"section": "常见问题", "content": "常见问题待商家补充：请填写清洁保养、适配范围、发货时效与注意事项，避免无依据承诺。"},
    ]
    pricing_script = []
    if price:
        pricing_script.append(f"参考售价 ¥{price:g}（来自商家参数或竞品价格带中位），请结合拿货价、运费与平台费用复核后再定价。")
    else:
        pricing_script.append("售价待定：请先完成选品利润测算，再填写价格梯度与活动让利空间。")
    if price_band.get("min") is not None and price_band.get("max") is not None:
        pricing_script.append(f"竞品价格带参考：¥{price_band.get('min'):g}–¥{price_band.get('max'):g}，仅作定价参考，不代表销量承诺。")
    keywords = _unique_texts([name, category, *merchant_points, *competitor_words, *scenarios], 12)
    return ListingDraft(title_cn=title_cn, title_en=title_en,
                        selling_points=points, detail_sections=detail_sections,
                        pricing_script=pricing_script, search_keywords=keywords)


def _rule_template_result(params: ProductParams, context: SelectionContext,
                          angles: list | None = None, reason: str = "") -> dict:
    from ..config import llm_status
    platform = _resolve_platform(params.target_platform)
    pool = _evidence_pool(context)
    angles = angles or []
    note = ("规则模板草稿：未配置或未成功调用智能生成服务时，基于商家录入参数与选品上下文生成可编辑物料；"
            "不冒充 LLM 成稿，发布前须人工定稿并补齐缺失参数。")
    if reason:
        note += f" 智能生成未完成：{reason}。"
    if not angles:
        listing = _draft_to_listing(_rule_template_draft(params, context), params,
                                    context, platform, pool, {})
        listing["generation_mode"] = "rule_template"
        listing["executor"] = "rule"
        listing["llm_status"] = llm_status()
        listing["note"] = note
        return listing
    built = []
    for angle in angles:
        version = _draft_to_listing(_rule_template_draft(params, context, angle=angle),
                                    params, context, platform, pool, {})
        version["generation_mode"] = "rule_template"
        version["executor"] = "rule"
        version["llm_status"] = llm_status()
        version["note"] = note
        version["angle"] = angle
        version["angle_label"] = VERSION_ANGLES[angle]["label"]
        built.append(version)
    result = dict(built[0])
    result["versions"] = built
    result["version_angles"] = [v["angle"] for v in built]
    result["versions_status"] = "rule_template"
    result["note"] = note
    return result


_DRAFT_JSON_SHAPE = (
    "{\"title_cn\": \"中文标题\", \"title_en\": \"英文标题\", "
    "\"selling_points\": [{\"text\": \"卖点文案\", \"evidence_ids\": [\"证据id\"]}], "
    "\"detail_sections\": [{\"section\": \"首屏卖点|功能参数|使用场景|售后保障|常见问题\", \"content\": \"成稿文案\"}], "
    "\"pricing_script\": [\"定价话术\"], \"search_keywords\": [\"搜索词\"]}")


def generate_listing_materials(params: ProductParams, context: SelectionContext = None,
                               client=None, versions=None) -> dict:
    """企业级物料生成：LLM 成稿 + 护栏 + 证据引用校验。

    无 LLM 配置或 LLM 失败 → 规则模板草稿（明示 rule_template）；
    versions 给定时一次调用生成多角度版本
    （功能型/场景型/性价比型），顶层字段镜像第一版，全部版本在
    versions 数组中逐版附规则命中/质量评分/主图建议。
    """
    from ..config import llm_config
    from ..structured import validate_and_repair

    context = context or SelectionContext()
    angles = _normalize_versions(versions)
    if client is None:
        cfg = llm_config()
        if not cfg.enabled:
            return _rule_template_result(params, context, angles=angles,
                                         reason="未配置 LLM")
        from .llm_client import LLMClient
        client = LLMClient(cfg)
    elif not client.enabled:
        return _rule_template_result(params, context, angles=angles,
                                     reason="LLM 客户端未启用")

    platform = params.target_platform if params.target_platform in PLATFORM_RULES else DEFAULT_PLATFORM
    rule = PLATFORM_RULES[platform]
    pool = _evidence_pool(context)
    words = context.competitor_keywords[:10]
    system = (
        "你是资深电商运营文案。基于商家产品参数与竞品数据生成可直接上架的商品物料。\n"
        "硬性规则：\n"
        "1. 只能使用产品参数与给定竞品数据中的事实，禁止编造材质/规格/功效/销量；\n"
        "2. 禁止绝对化用语（最/第一/100% 等）、未证实功效宣称、竞品品牌名与商家禁忌词；\n"
        "3. 每条卖点引用证据 id（给定证据清单中的 id，或 product-params）；\n"
        "4. 价格相关表述只能使用给定价格带数字；\n"
        "5. 只输出 JSON，不要输出 JSON 之外的文字。")
    base_user = (
        f"目标平台：{rule['label']}，标题上限 {_limit_desc(rule)}。\n"
        f"产品参数：{params.model_dump_json()}\n"
        f"竞品高频词（词, 频次）：{[(w.get('word'), w.get('count')) for w in words]}\n"
        f"竞品价格带：{context.price_band}\n"
        f"证据清单：{[(e['id'], e['title']) for e in pool]}\n"
        f"竞品品牌（禁止出现）：{context.brand_names}\n")
    if angles:
        angle_desc = "；".join(f"{a}（{VERSION_ANGLES[a]['label']}）：{VERSION_ANGLES[a]['instruction']}"
                               for a in angles)
        user = (base_user
                + f"请生成 {len(angles)} 个角度版本：{angle_desc}\n"
                + "各版本事实口径一致、表达角度不同，标题不得雷同。\n"
                + "输出 JSON 结构：{\"versions\": [{\"angle\": \"角度key\", "
                + _DRAFT_JSON_SHAPE[1:-1] + "}]}。"
                + "每版卖点 4-6 条，详情 5 个板块成稿（可直接贴入详情页），搜索词 8-12 个。")
    else:
        user = (base_user
                + "输出 JSON 结构：" + _DRAFT_JSON_SHAPE + "。"
                + "卖点 4-6 条，详情 5 个板块成稿（可直接贴入详情页），搜索词 8-12 个。")
    from .llm_client import LLMError
    client.reset_usage()
    try:
        out = client.chat_json([{"role": "system", "content": system},
                                {"role": "user", "content": user}])
    except LLMError:
        result = _rule_template_result(params, context, angles=angles,
                                       reason="智能生成服务调用失败")
        result["usage"] = dict(client.usage)
        return result
    payload = out.get("json") or {}
    usage = dict(client.usage)

    if not angles:
        checked = validate_and_repair(payload, ListingDraft, schema_name="ListingDraft")
        if not checked.ok or not checked.value.title_cn:
            result = _rule_template_result(params, context,
                                           reason="智能生成输出结构不合规")
            result["usage"] = usage
            return result
        return _draft_to_listing(checked.value, params, context, platform, pool, usage)

    raw_versions = payload.get("versions") if isinstance(payload, dict) else None
    if not isinstance(raw_versions, list) or not raw_versions:
        result = _rule_template_result(params, context, angles=angles,
                                       reason="智能生成多版本输出结构不合规")
        result["usage"] = usage
        return result
    by_angle = {}
    for item in raw_versions:
        if isinstance(item, dict) and item.get("angle") in VERSION_ANGLES:
            by_angle.setdefault(item["angle"], item)
    built, dropped = [], []
    for angle in angles:
        raw = by_angle.get(angle)
        if raw is None:
            dropped.append(angle)
            continue
        checked = validate_and_repair(raw, ListingDraft, schema_name="ListingDraft")
        if not checked.ok or not checked.value.title_cn:
            dropped.append(angle)
            continue
        version = _draft_to_listing(checked.value, params, context, platform, pool, usage)
        version["angle"] = angle
        version["angle_label"] = VERSION_ANGLES[angle]["label"]
        built.append(version)
    if not built:
        result = _rule_template_result(params, context, angles=angles,
                                       reason="智能生成多版本输出均不合规")
        result["usage"] = usage
        return result
    result = dict(built[0])
    result["versions"] = built
    result["version_angles"] = [v["angle"] for v in built]
    if dropped:
        result["versions_dropped"] = dropped
        result["note"] = (result.get("note", "")
                          + f" 角度 {dropped} 的 LLM 输出不合规已丢弃，可重新生成补齐。")
    return result


def generate_listing(keyword: str, candidate: dict = None, breakdown: dict = None,
                     evidence: list = None, playbooks: list = None, brand_names=None,
                     params: ProductParams = None, llm_client=None) -> dict:
    """兼容入口（Pipeline 调用）：组装参数与选品上下文走企业级生成。

    无 LLM 时返回规则模板草稿并明示；有 LLM 时返回成稿并保留
    旧字段形状（detail_structure 与 detail_sections 并存）。
    """
    context = selection_context_from_breakdown(breakdown, evidence=evidence,
                                               brand_names=brand_names,
                                               candidate=candidate)
    if params is None:
        words = [w["word"] for w in context.competitor_keywords][:4]
        params = ProductParams(
            product_name=keyword, category=keyword,
            core_selling_points=words,
            price_cny=(candidate or {}).get("price_cny")
            or (context.price_band or {}).get("median"))
    listing = generate_listing_materials(params, context, client=llm_client)
    listing["detail_structure"] = listing.get("detail_sections", [])
    return listing


# ---------- 人工编辑保存与导出 ----------

def create_listing_material(params: ProductParams, context: SelectionContext = None,
                            client=None, versions=None) -> dict:
    """生成并落库，返回带 material_id 的物料。"""
    from .. import db
    listing = generate_listing_materials(params, context, client=client,
                                         versions=versions)
    if context is not None:
        listing["selection_context"] = context.model_dump()
    mid = f"mat-{uuid.uuid4().hex[:10]}"
    listing["material_id"] = mid
    listing["created_at"] = _now()
    listing["updated_at"] = listing["created_at"]
    db.save_artifact(mid, "listing_material", mid, "material", "listing_material",
                     listing.get("status", "draft"), listing, listing["created_at"])
    if listing.get("usage"):
        from .llm_client import record_usage
        record_usage(mid, "Listing", listing["usage"],
                     degraded=listing.get("status") == "needs_llm")
    return listing


def generate_versions_for_material(material_id: str, angles=None, client=None):
    """为已有物料补生成多角度版本（保留当前顶层草稿，版本挂 versions）。

    无 LLM 时返回原物料并标注 versions_status=needs_llm，不编造版本。
    物料不存在返回 None。
    """
    from .. import db
    current = get_listing_material(material_id)
    if current is None:
        return None
    params = ProductParams(**(current.get("product_params") or
                              {"product_name": current.get("keyword", "")}))
    stored_context = current.get("selection_context") or {}
    context = SelectionContext(**stored_context) if stored_context else SelectionContext()
    result = generate_listing_materials(params, context, client=client,
                                        versions=angles or list(VERSION_ANGLES))
    updated = dict(current)
    if result.get("status") == "needs_llm":
        updated["versions_status"] = "needs_llm"
        updated["versions_note"] = result.get("note", "需配置 LLM")
    else:
        updated["versions"] = result.get("versions", [])
        updated["version_angles"] = result.get("version_angles", [])
        updated["versions_status"] = result.get("versions_status") or "ok"
        if result.get("generation_mode") == "rule_template":
            updated["versions_note"] = result.get("note", "")
        updated.pop("versions_note", None)
        if result.get("versions_dropped"):
            updated["versions_dropped"] = result["versions_dropped"]
    updated["material_id"] = material_id
    updated["updated_at"] = _now()
    db.save_artifact(material_id, "listing_material", material_id, "material",
                     "listing_material", updated.get("status", "draft"),
                     updated, updated["updated_at"])
    return updated


def get_listing_material(material_id: str):
    from .. import db
    rows = db.list_artifacts("listing_material", material_id)
    return rows[0]["payload"] if rows else None


def update_listing_material(material_id: str, edits: dict) -> dict:
    """人工编辑保存：合并 edits → 护栏复检 → 落库。返回更新后物料或 None。"""
    from .. import db
    current = get_listing_material(material_id)
    if current is None:
        return None
    merged = dict(current)
    editable = ("title_cn", "title_en", "selling_points", "detail_sections",
                "pricing_script", "search_keywords", "target_platform")
    for k in editable:
        if k in (edits or {}):
            merged[k] = edits[k]
    params = merged.get("product_params") or {}
    stored_context = merged.get("selection_context") or {}
    context_brands = (edits or {}).get("brand_names") or stored_context.get("brand_names") or []
    merged = apply_listing_guardrails(
        merged, brand_names=context_brands,
        forbidden_words=params.get("forbidden_words") or [],
        platform=merged.get("target_platform"))
    merged["material_id"] = material_id
    merged["updated_at"] = _now()
    merged["edited"] = True
    db.save_artifact(material_id, "listing_material", material_id, "material",
                     "listing_material", merged.get("status", "draft"),
                     merged, merged["updated_at"])
    return merged


def _main_image_markdown(listing: dict) -> list:
    mi = listing.get("main_image_suggestion") or build_main_image_suggestion(listing)
    if not (mi.get("main_title") or {}).get("text"):
        return []
    lines = ["## 主图建议", "",
             f"- 主标：{(mi.get('main_title') or {}).get('text', '')}",
             f"- 副标：{(mi.get('subtitle') or {}).get('text', '')}",
             f"- 角标：{(mi.get('badge') or {}).get('text', '') or '（无）'}",
             "- 卖点条：" + "｜".join(s.get("text", "") for s in mi.get("selling_point_strip", [])),
             f"- 来源：{mi.get('source', '')}；证据：{','.join(mi.get('evidence_ids') or []) or '无'}"]
    for note in mi.get("notes") or []:
        lines.append(f"- 注意：{note}")
    lines.append("")
    return lines


def _quality_markdown(listing: dict) -> list:
    q = listing.get("quality_score") or {}
    if not q:
        return []
    lines = ["## 质量评分", "",
             f"- 综合 {q.get('overall')}（完整度 {q.get('completeness')} / 合规 {q.get('compliance')} "
             f"/ 证据覆盖 {q.get('evidence_coverage')}）"]
    for issue in (q.get("issues") or [])[:8]:
        lines.append(f"- [{issue.get('dimension')}] {issue.get('issue')} → {issue.get('fix')}")
    lines.append("")
    return lines


def export_listing_markdown(listing: dict) -> str:
    params = listing.get("product_params") or {}
    rule = PLATFORM_RULES.get(listing.get("target_platform") or DEFAULT_PLATFORM, {})
    lines = [f"# 上架物料：{params.get('product_name') or listing.get('keyword', '')}", "",
             f"- 目标平台：{rule.get('label', listing.get('target_platform', ''))}"
             f"；状态：{listing.get('status', 'draft')}"
             f"；生成方式：{listing.get('generation_mode', '')}", ""]
    if listing.get("status") == "needs_llm":
        lines += [f"> {listing.get('note', '需配置 LLM')}", ""]
        lines += _main_image_markdown(listing)
        return "\n".join(lines)
    lines += ["## 标题", "", f"- 中文：{listing.get('title_cn', '')}",
              f"- 英文：{listing.get('title_en', '')}", "", "## 卖点", ""]
    for sp in listing.get("selling_points", []):
        refs = ",".join(sp.get("evidence_ids") or [])
        label = "（推测，无证据）" if sp.get("speculated") else f"（证据 {refs}）"
        lines.append(f"- {sp.get('text', '')}{label}")
    lines += ["", "## 详情页成稿", ""]
    for sec in listing.get("detail_sections") or listing.get("detail_structure") or []:
        lines += [f"### {sec.get('section', '')}", "", sec.get("content", ""), ""]
    lines += ["## 定价话术", ""]
    for s in listing.get("pricing_script", []):
        lines.append(f"- {s}")
    lines += ["", "## 搜索词", "", "、".join(listing.get("search_keywords", [])), ""]
    lines += _main_image_markdown(listing)
    lines += _quality_markdown(listing)
    if listing.get("versions"):
        lines += ["## 版本概览", ""]
        for v in listing["versions"]:
            score = (v.get("quality_score") or {}).get("overall", "-")
            lines.append(f"- {v.get('angle_label', v.get('angle', ''))}：{v.get('title_cn', '')}"
                         f"（综合分 {score}，状态 {v.get('status', '')}）")
        lines.append("")
    if listing.get("rule_hits"):
        lines += ["## 规则命中明细", ""]
        for h in listing["rule_hits"]:
            pos = h.get("position") or [0, 0]
            lines.append(f"- [{h.get('severity')}/{h.get('action', 'flagged')}] "
                         f"{h.get('field')}「{h.get('word')}」位置 {pos[0]}-{pos[1]}：{h.get('suggestion')}")
        lines.append("")
    if listing.get("guardrail_flags"):
        lines += ["## 护栏标记（待人工复核）", ""]
        for f in listing["guardrail_flags"]:
            lines.append(f"- [{f.get('field')}] {f.get('suggestion')}")
        lines.append("")
    lines.append("> 草稿状态：人工定稿后上架；推测卖点建议补充实测证据后再用。")
    return "\n".join(lines)


def export_listing_text(listing: dict) -> str:
    """纯文本版（便于复制到平台后台逐项粘贴）。"""
    if listing.get("status") == "needs_llm":
        return listing.get("note", "需配置 LLM")
    parts = [f"【标题】{listing.get('title_cn', '')}",
             f"【英文标题】{listing.get('title_en', '')}", "", "【卖点】"]
    for sp in listing.get("selling_points", []):
        parts.append(f"- {sp.get('text', '')}")
    parts.append("")
    parts.append("【详情】")
    for sec in listing.get("detail_sections") or listing.get("detail_structure") or []:
        parts.append(f"{sec.get('section', '')}：{sec.get('content', '')}")
    parts += ["", "【定价话术】"]
    parts += [f"- {s}" for s in listing.get("pricing_script", [])]
    parts += ["", f"【搜索词】{' '.join(listing.get('search_keywords', []))}"]
    mi = listing.get("main_image_suggestion") or {}
    if (mi.get("main_title") or {}).get("text"):
        parts += ["", "【主图建议】",
                  f"主标：{mi['main_title'].get('text', '')}",
                  f"副标：{(mi.get('subtitle') or {}).get('text', '')}",
                  f"角标：{(mi.get('badge') or {}).get('text', '')}",
                  "卖点条：" + "｜".join(s.get("text", "") for s in mi.get("selling_point_strip", []))]
    return "\n".join(parts)
