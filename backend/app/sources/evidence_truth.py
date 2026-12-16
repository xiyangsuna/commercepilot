"""数据真实性硬门（数据拉取集成与真实性硬门线）。

证据按获取方式分置信等级（truth_tier）：
- api_direct      API 直连：官方联盟 API / 公开 API / RSS / 探针验证的
                  公开接口直连取数（既有源默认等级）。
- web_extracted   网页抽取·待核验：crawl4ai 等网页结构化抽取所得。
                  页面结构漂移、促销文案混入等风险使抽取数字不可
                  与 API 直连等同采信。
- merchant_config 商家配置：商家自填成本/费率（商家本人数据）。
- manual_import   手动导入·待核验：用户导入文件，内容未交叉核验。
- demo            演示数据：永不支撑真实结论。

硬门规则（evaluate_truth_gate）：
1. 无真实证据 → 拒绝结论（insufficient_evidence），列缺失项与接入入口。
2. 含关键数字的独立证据必须可溯源：来源 + 抓取时间齐全；网页抽取
   证据还必须带 source_url 与 content_hash。不可溯源的数字不予采信，
   拦截结论。
3. 「网页抽取·待核验」等未核验等级证据单独（无任何已核验独立源
   交叉）不足以支撑 go 结论：结论等级标注 pending_verification
   （待核验），go 被拦截；与 API 直连等已核验独立源交叉后等级为
   cross_verified，可放行。

本模块为纯函数层，不发网络请求；接入点：analysis_chain.synthesize
（链条与自主循环共用结论门）、selection 候选 go 资格、loop_engine
证据构造。
"""

TIER_API_DIRECT = "api_direct"
TIER_WEB_EXTRACTED = "web_extracted"
TIER_MERCHANT_CONFIG = "merchant_config"
TIER_MANUAL_IMPORT = "manual_import"
TIER_DEMO = "demo"

TIER_LABELS = {
    TIER_API_DIRECT: "API 直连",
    TIER_WEB_EXTRACTED: "网页抽取·待核验",
    TIER_MERCHANT_CONFIG: "商家配置",
    TIER_MANUAL_IMPORT: "手动导入·待核验",
    TIER_DEMO: "演示数据",
}

# 已核验等级：可与网页抽取证据交叉核验、支撑 go 的独立源等级。
VERIFIED_TIERS = {TIER_API_DIRECT, TIER_MERCHANT_CONFIG}
# 未核验等级：单独出现时结论最高为「待核验」，不得 go。
UNVERIFIED_TIERS = {TIER_WEB_EXTRACTED, TIER_MANUAL_IMPORT}

WEB_EXTRACTED_SOURCES = {"crawl4ai-web"}

GRADE_LABELS = {
    "verified": "已核验",
    "cross_verified": "已交叉核验（含网页抽取·待核验条目）",
    "pending_verification": "待核验",
    "insufficient_evidence": "证据不足",
}

# 接入入口提示（无真实数据时给缺失项 + 接入入口，沿用诚实空状态口径）
ACCESS_HINTS = [
    "淘宝联盟/京东联盟/多多进宝官方 API（管理后台数据源页配置密钥）",
    "公开 API 源（苏宁 DS/NewsNow/Open Prices 等，数据源页查看状态）",
    "Crawl4AI 公开网页抽取（配置 CRAWL4AI_ALLOWLIST_DOMAINS 与 "
    "CRAWL4AI_SEARCH_URL_TEMPLATES，证据为网页抽取·待核验，需直连源交叉）",
    "手动导入真实导出文件（POST /api/sources/import）",
]


def _extraction_of(ev):
    if not isinstance(ev, dict):
        return {}
    ext = ev.get("extraction")
    if isinstance(ext, dict):
        return ext
    detail = ev.get("detail")
    if isinstance(detail, dict) and isinstance(detail.get("extraction"), dict):
        return detail["extraction"]
    return {}


def evidence_tier(ev) -> str:
    """判定一条证据（链条/循环证据 dict）的置信等级。"""
    if not isinstance(ev, dict):
        return TIER_API_DIRECT
    if ev.get("is_demo"):
        return TIER_DEMO
    explicit = ev.get("truth_tier") or _extraction_of(ev).get("truth_tier")
    if explicit in TIER_LABELS:
        return explicit
    source = str(ev.get("source") or "")
    if source in WEB_EXTRACTED_SOURCES or source.startswith("crawl4ai"):
        return TIER_WEB_EXTRACTED
    if source == "merchant_config" or ev.get("kind") == "cost":
        return TIER_MERCHANT_CONFIG
    if source in ("manual-import", "manual_import"):
        return TIER_MANUAL_IMPORT
    # 既有源（官方联盟 API/公开 API/RSS/探针验证 SSR）均为直连取数。
    return TIER_API_DIRECT


def tier_for_product(item) -> str:
    """商品条目（provider 标准化 dict）的置信等级。"""
    if not isinstance(item, dict):
        return TIER_API_DIRECT
    if item.get("is_demo"):
        return TIER_DEMO
    explicit = item.get("truth_tier") or _extraction_of(item).get("truth_tier")
    if explicit in TIER_LABELS:
        return explicit
    source = str(item.get("source") or "")
    if source in WEB_EXTRACTED_SOURCES or source.startswith("crawl4ai"):
        return TIER_WEB_EXTRACTED
    if source in ("manual-import", "manual_import"):
        return TIER_MANUAL_IMPORT
    return TIER_API_DIRECT


def provenance_of(ev) -> dict:
    """证据溯源信息：来源 + 来源 URL + 抓取时间 + 内容哈希。"""
    ext = _extraction_of(ev)
    prov = ev.get("provenance") if isinstance(ev.get("provenance"), dict) else {}
    return {
        "source": ev.get("source") or "",
        "source_url": (prov.get("source_url") or ext.get("source_url")
                       or ev.get("url") or ""),
        "fetched_at": (prov.get("fetched_at") or ext.get("fetched_at")
                       or ev.get("fetched_at") or ""),
        "content_hash": (prov.get("content_hash") or ext.get("content_hash")
                         or ev.get("content_hash") or ""),
        "extraction_method": (prov.get("extraction_method")
                              or ext.get("extraction_method") or ""),
        "extraction_confidence": (prov.get("extraction_confidence")
                                  if prov.get("extraction_confidence") is not None
                                  else ext.get("extraction_confidence")),
    }


def annotate_evidence(ev, truth_tier=None, provenance=None) -> dict:
    """给证据 dict 附 truth_tier/标签/溯源（副本，不改原对象）。"""
    out = dict(ev or {})
    if truth_tier in TIER_LABELS:
        out["truth_tier"] = truth_tier
    if provenance:
        merged = {**(out.get("provenance") or {}), **provenance}
        out["provenance"] = {k: v for k, v in merged.items() if v not in (None, "")}
        ext = {**_extraction_of(out)}
        for k in ("source_url", "content_hash", "extraction_method",
                  "extraction_confidence", "fetched_at"):
            if provenance.get(k) not in (None, ""):
                ext.setdefault(k, provenance[k])
        if ext:
            out["extraction"] = ext
    tier = evidence_tier(out)
    out["truth_tier"] = tier
    out["truth_tier_label"] = TIER_LABELS[tier]
    out["provenance"] = provenance_of(out)
    return out


def _number_bearing(ev) -> bool:
    kn = ev.get("key_numbers") or {}
    return any(v is not None for v in kn.values()) if isinstance(kn, dict) else False


def is_traceable(ev) -> bool:
    """含关键数字的证据可否溯源：来源+时间齐全；网页抽取另需 URL+哈希。"""
    prov = provenance_of(ev)
    if not prov["source"] or not prov["fetched_at"]:
        return False
    if evidence_tier(ev) == TIER_WEB_EXTRACTED:
        return bool(prov["source_url"] and prov["content_hash"])
    return True


def summarize(evidence) -> dict:
    """证据真实性汇总（供 ctx/前端/审计呈现）。"""
    evidence = evidence or []
    tier_counts = {}
    for e in evidence:
        tier_counts[evidence_tier(e)] = tier_counts.get(evidence_tier(e), 0) + 1
    independent_real = [e for e in evidence
                        if e.get("independent") and not e.get("is_demo")
                        and e.get("source")]
    verified_sources = sorted({e["source"] for e in independent_real
                               if evidence_tier(e) in VERIFIED_TIERS})
    web_sources = sorted({e["source"] for e in independent_real
                          if evidence_tier(e) == TIER_WEB_EXTRACTED})
    unverified_sources = sorted({e["source"] for e in independent_real
                                 if evidence_tier(e) in UNVERIFIED_TIERS})
    return {
        "tier_counts": tier_counts,
        "real_evidence_count": sum(1 for e in evidence if not e.get("is_demo")),
        "verified_independent_sources": verified_sources,
        "verified_independent_source_count": len(verified_sources),
        "web_extracted_sources": web_sources,
        "unverified_independent_sources": unverified_sources,
    }


def evaluate_truth_gate(evidence, candidate_verdict=None) -> dict:
    """真实性硬门判定。

    返回 {passed, conclusion_grade, conclusion_grade_label, reasons,
    missing_items, access_hints, summary, traceable_numbers,
    untraceable_evidence_ids}。passed=False 时调用方必须拒绝
    go（链条口径：结论降为证据不足并列缺失项）。
    """
    evidence = evidence or []
    summary = summarize(evidence)
    reasons, missing = [], []

    real = [e for e in evidence if not e.get("is_demo")]
    independent_real = [e for e in evidence
                        if e.get("independent") and not e.get("is_demo")
                        and e.get("source")]

    traceable_numbers = []
    untraceable_ids = []
    for e in independent_real:
        if not _number_bearing(e):
            continue
        prov = provenance_of(e)
        if is_traceable(e):
            traceable_numbers.append({
                "evidence_id": e.get("id"),
                "source": prov["source"],
                "truth_tier": evidence_tier(e),
                "truth_tier_label": TIER_LABELS[evidence_tier(e)],
                "source_url": prov["source_url"],
                "fetched_at": prov["fetched_at"],
                "content_hash": prov["content_hash"],
                "numbers": sorted(k for k, v in (e.get("key_numbers") or {}).items()
                                  if v is not None),
            })
        else:
            untraceable_ids.append(e.get("id"))

    if not real:
        reasons.append("无真实证据（真实证据 0 条），拒绝下结论")
        missing.append("真实数据源证据（配置真实源后重跑）")
        grade = "insufficient_evidence"
        return {"passed": False, "conclusion_grade": grade,
                "conclusion_grade_label": GRADE_LABELS[grade],
                "reasons": reasons, "missing_items": missing,
                "access_hints": ACCESS_HINTS, "summary": summary,
                "traceable_numbers": traceable_numbers[:50],
                "untraceable_evidence_ids": untraceable_ids}

    if untraceable_ids:
        reasons.append(
            f"证据 {','.join(str(i) for i in untraceable_ids)} 含关键数字但不可溯源"
            "（缺来源 URL/抓取时间/内容哈希），相关数字不予采信")
        missing.append("可溯源证据（来源+抓取时间+内容哈希齐全）")

    verified = summary["verified_independent_sources"]
    unverified = summary["unverified_independent_sources"]
    web_only = bool(unverified) and not verified
    if web_only:
        labels = "、".join(sorted({TIER_LABELS[evidence_tier(e)]
                                   for e in independent_real
                                   if evidence_tier(e) in UNVERIFIED_TIERS}))
        if candidate_verdict == "go":
            reasons.append(
                f"仅{labels}证据（来源：{','.join(unverified)}），无 API 直连等"
                "已核验独立源交叉核验，单独不足以支撑 go 结论（待核验）")
            missing.append("API 直连独立源交叉核验（如淘宝/京东/拼多多联盟 API 或公开 API 源）")
        grade = "pending_verification"
    elif summary["web_extracted_sources"] and verified:
        grade = "cross_verified"
    else:
        grade = "verified"

    passed = not reasons
    return {"passed": passed, "conclusion_grade": grade,
            "conclusion_grade_label": GRADE_LABELS[grade],
            "reasons": reasons, "missing_items": missing,
            "access_hints": ACCESS_HINTS if not passed else [],
            "summary": summary,
            "traceable_numbers": traceable_numbers[:50],
            "untraceable_evidence_ids": untraceable_ids}
