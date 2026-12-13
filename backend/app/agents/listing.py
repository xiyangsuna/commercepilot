"""上架物料生成（企业级 P0-4）。

商家录入产品参数（材质/规格/适用场景/核心卖点/禁忌词/目标平台），
结合选品上下文（竞品高频词、价格带、证据、竞品品牌）由 LLM 生成
可直接上架的成稿：平台字数约束内标题、带证据引用的卖点、详情页
成稿、定价话术、搜索词。生成过护栏（绝对化用语/未证实功效/竞品
品牌/商家禁忌词），命中降级改写并标记 needs_review，绝不直接定稿。

无 LLM 配置时明确返回 needs_llm，不以模板拼接文案冒充生成。
物料可人工编辑保存（落 artifacts）并导出 Markdown/纯文本。
"""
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

# 目标平台标题字数约束（字符数，中文每字计 1）
PLATFORM_RULES = {
    "taobao": {"label": "淘宝", "title_max_chars": 60},
    "tmall": {"label": "天猫", "title_max_chars": 60},
    "pinduoduo": {"label": "拼多多", "title_max_chars": 60},
    "jd": {"label": "京东", "title_max_chars": 60},
    "douyin": {"label": "抖音电商", "title_max_chars": 60},
    "amazon": {"label": "Amazon", "title_max_chars": 200},
    "aliexpress": {"label": "速卖通", "title_max_chars": 128},
    "shopee": {"label": "Shopee", "title_max_chars": 120},
    "shopify": {"label": "Shopify", "title_max_chars": 255},
}
DEFAULT_PLATFORM = "taobao"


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


# ---------- 护栏 ----------

def check_listing_text(text: str, brand_names=None, forbidden_words=None) -> list:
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
    for w in (forbidden_words or []):
        if w and w in text:
            flags.append({"word": w, "type": "forbidden_word",
                          "suggestion": f"「{w}」为商家禁忌词，已移除"})
    return flags


def apply_listing_guardrails(listing: dict, brand_names=None, forbidden_words=None,
                             platform: str = None) -> dict:
    """扫描标题/卖点/详情/话术/搜索词，命中降级改写并标记 needs_review。

    platform 给定时校验标题字数约束，超限截断并标记。
    """
    flags = []

    def scan(field, text):
        hits = check_listing_text(text or "", brand_names, forbidden_words)
        for h in hits:
            flags.append({"field": field, **h})
        out = text or ""
        for h in hits:
            if h["type"] == "absolute_claim":
                out = out.replace(h["word"], REWRITE_MAP.get(h["word"], "优选"))
            else:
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

    rule = PLATFORM_RULES.get(platform or listing.get("target_platform") or DEFAULT_PLATFORM)
    if rule:
        limit = rule["title_max_chars"]
        for field in ("title_cn", "title_en"):
            title = listing.get(field, "")
            if len(title) > limit:
                flags.append({"field": field, "word": title[limit:], "type": "title_too_long",
                              "suggestion": f"{rule['label']}标题上限 {limit} 字，已截断，请人工精简"})
                listing[field] = title[:limit].strip()
    listing["guardrail_flags"] = flags
    if listing.get("status") != "needs_llm":
        listing["status"] = "needs_review" if flags else "draft"
    return listing


# ---------- LLM 成稿生成 ----------

class ListingDraft(BaseModel):
    title_cn: str = ""
    title_en: str = ""
    selling_points: list = Field(default_factory=list)
    detail_sections: list = Field(default_factory=list)
    pricing_script: list = Field(default_factory=list)
    search_keywords: list = Field(default_factory=list)


def _needs_llm_result(params: ProductParams) -> dict:
    from ..config import llm_status
    return {
        "status": "needs_llm",
        "generation_mode": "needs_llm",
        "keyword": params.product_name,
        "product_params": params.model_dump(),
        "target_platform": params.target_platform,
        "title_cn": "", "title_en": "", "selling_points": [],
        "detail_sections": [], "pricing_script": [], "search_keywords": [],
        "evidence_ids": [], "guardrail_flags": [],
        "llm_status": llm_status(),
        "note": "需配置 LLM 后才能生成上架物料：设置 DEEPSEEK_API_KEY，"
                "或 LLM_API_KEY + LLM_BASE_URL + LLM_MODEL（任意 OpenAI-compatible 服务）。"
                "未配置时不产出模板文案冒充生成结果。",
    }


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


def generate_listing_materials(params: ProductParams, context: SelectionContext = None,
                               client=None) -> dict:
    """企业级物料生成：LLM 成稿 + 护栏 + 证据引用校验。

    无 LLM 配置 → needs_llm 明示；LLM 失败 → needs_llm 附失败原因
    （不回退模板文案）。
    """
    from ..config import llm_config
    from .guardrails import validate_claims
    from ..structured import validate_and_repair

    context = context or SelectionContext()
    if client is None:
        cfg = llm_config()
        if not cfg.enabled:
            return _needs_llm_result(params)
        from .llm_client import LLMClient
        client = LLMClient(cfg)
    elif not client.enabled:
        return _needs_llm_result(params)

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
    user = (
        f"目标平台：{rule['label']}，标题上限 {rule['title_max_chars']} 字。\n"
        f"产品参数：{params.model_dump_json()}\n"
        f"竞品高频词（词, 频次）：{[(w.get('word'), w.get('count')) for w in words]}\n"
        f"竞品价格带：{context.price_band}\n"
        f"证据清单：{[(e['id'], e['title']) for e in pool]}\n"
        f"竞品品牌（禁止出现）：{context.brand_names}\n"
        "输出 JSON 结构：{\"title_cn\": \"中文标题\", \"title_en\": \"英文标题\", "
        "\"selling_points\": [{\"text\": \"卖点文案\", \"evidence_ids\": [\"证据id\"]}], "
        "\"detail_sections\": [{\"section\": \"首屏卖点|功能参数|使用场景|售后保障|常见问题\", \"content\": \"成稿文案\"}], "
        "\"pricing_script\": [\"定价话术\"], \"search_keywords\": [\"搜索词\"]}。"
        "卖点 4-6 条，详情 5 个板块成稿（可直接贴入详情页），搜索词 8-12 个。")
    from .llm_client import LLMError
    client.reset_usage()
    try:
        out = client.chat_json([{"role": "system", "content": system},
                                {"role": "user", "content": user}])
    except LLMError as e:
        result = _needs_llm_result(params)
        result["note"] = f"LLM 生成失败：{e}。未产出模板文案，请检查 LLM 配置后重试。"
        result["usage"] = dict(client.usage)
        return result
    checked = validate_and_repair(out.get("json") or {}, ListingDraft,
                                  schema_name="ListingDraft")
    if not checked.ok or not checked.value.title_cn:
        result = _needs_llm_result(params)
        result["note"] = f"LLM 输出结构不合规（修正后仍失败）：{checked.errors[:2]}"
        result["usage"] = dict(client.usage)
        return result
    draft = checked.value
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
        "usage": dict(client.usage),
        "note": "草稿状态：须经人工定稿后才进入开店包；标注「推测」的卖点无证据支撑，建议补充实测后再用。",
    }
    return apply_listing_guardrails(listing, brand_names=context.brand_names,
                                    forbidden_words=params.forbidden_words,
                                    platform=platform)


def generate_listing(keyword: str, candidate: dict = None, breakdown: dict = None,
                     evidence: list = None, playbooks: list = None, brand_names=None,
                     params: ProductParams = None, llm_client=None) -> dict:
    """兼容入口（Pipeline 调用）：组装参数与选品上下文走企业级生成。

    无 LLM 时返回 needs_llm（不再模板拼字）；有 LLM 时返回成稿并保留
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
                            client=None) -> dict:
    """生成并落库，返回带 material_id 的物料。"""
    from .. import db
    listing = generate_listing_materials(params, context, client=client)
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
    context_brands = (edits or {}).get("brand_names") or []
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


def export_listing_markdown(listing: dict) -> str:
    params = listing.get("product_params") or {}
    rule = PLATFORM_RULES.get(listing.get("target_platform") or DEFAULT_PLATFORM, {})
    lines = [f"# 上架物料：{params.get('product_name') or listing.get('keyword', '')}", "",
             f"- 目标平台：{rule.get('label', listing.get('target_platform', ''))}"
             f"；状态：{listing.get('status', 'draft')}"
             f"；生成方式：{listing.get('generation_mode', '')}", ""]
    if listing.get("status") == "needs_llm":
        lines += [f"> {listing.get('note', '需配置 LLM')}", ""]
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
    return "\n".join(parts)
