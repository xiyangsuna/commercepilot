"""Critic Agent：专职质疑专家结论，输出结构化质疑，不直接改写结论。

质疑结构：{target_claim, issue_type, severity, detail, suggested_evidence,
           resolvable_by_refetch, resolved}
规则（确定性）：
- 样本量 < 计划标准 → evidence_insufficient（可补查）
- 1688/工厂价未标口径 → caliber_mismatch
- 样本仅头部卖家（店铺数过少）→ survivor_bias
- 价格带样本集中单一平台 → price_band_misread（可补查）
- 演示数据占比高 → data_quality（真实源不可用时不可补查，须进报告局限）
- VOC 不可得却有痛点断言 → evidence_insufficient
"""

def _ch(target, issue, severity, detail, suggested, resolvable):
    return {"target_claim": target, "issue_type": issue, "severity": severity,
            "detail": detail, "suggested_evidence": suggested,
            "resolvable_by_refetch": resolvable, "resolved": False}

def critique(claims, evidence, context) -> list:
    """context: {real_product_count, min_real_products, platforms, distinct_shops,
    demo_ratio, data_status, candidate, breakdown}"""
    out = []
    real_n = context.get("real_product_count", 0)
    min_real = context.get("min_real_products", 20)
    platforms = context.get("platforms") or []
    demo_ratio = context.get("demo_ratio", 0)
    data_status = context.get("data_status", "real")
    candidate = context.get("candidate") or {}
    breakdown = context.get("breakdown") or {}

    price_claims = [c for c in claims if c.get("kind") in ("price_band", "profit", "selection")]
    target_price = price_claims[0]["text"] if price_claims else "价格带/利润结论"

    if real_n < min_real:
        sev = "high" if real_n < min_real / 2 else "medium"
        out.append(_ch(target_price, "evidence_insufficient", sev,
                       f"带价真实样本 {real_n} 个，低于计划标准 {min_real} 个，价格带统计不稳健",
                       f"扩大搜索（更多平台/更大 limit）补足至 {min_real} 个带价样本",
                       resolvable=(data_status == "real")))
    total_n = context.get("total_product_count", real_n)
    if data_status == "real_partial" and total_n > real_n:
        out.append(_ch(target_price, "data_quality", "high" if real_n == 0 else "medium",
                       f"真实标题 {total_n} 条但带价样本仅 {real_n} 条（价格异步加载未取到），价格结论证据不足",
                       "补齐价格源（浏览器抓包定位价格接口/配置 Shopme Key）后重跑价格分析",
                       resolvable=False))
    prov = candidate.get("provenance") or {}
    if prov.get("cost_basis") == "factory_1688" and "工厂价" not in (prov.get("price_note") or ""):
        out.append(_ch("利润测算", "caliber_mismatch", "high",
                       "成本取 1688 工厂价但未标注口径，毛利会被高估",
                       "利润复核标注「工厂价口径」并加运费/损耗修正", resolvable=False))
    if prov.get("cost_basis") == "demo_estimate" and real_n > 0:
        out.append(_ch("利润测算", "caliber_mismatch", "medium",
                       "售价为真实价格带但成本为演示估算（1688 工厂价不可得），毛利口径不一致",
                       "取得 1688/供应端真实报价后复核利润", resolvable=False))
    shops = context.get("distinct_shops", 0)
    if real_n >= 10 and shops and shops <= 3:
        out.append(_ch(target_price, "survivor_bias", "medium",
                       f"样本仅来自 {shops} 家店铺，疑似只采到头部卖家，存在幸存者偏差",
                       "扩大样本至更多店铺，纳入长尾卖家", resolvable=(data_status == "real")))
    if real_n >= 5 and len(platforms) == 1:
        out.append(_ch(target_price, "price_band_misread", "medium",
                       f"价格带样本全部来自单一平台 {platforms[0]}，跨平台价格差异未覆盖",
                       "补充其他平台（天猫/小红书）商品样本", resolvable=(data_status == "real")))
    if demo_ratio > 0.5:
        out.append(_ch("整体结论", "data_quality", "high" if demo_ratio > 0.8 else "medium",
                       f"演示证据占比 {demo_ratio:.0%}，结论主要建立在演示数据上",
                       "配置真实数据源（Shopme/Sorftime Key）后重跑分析",
                       resolvable=False))
    if data_status in ("needs_key_fallback", "unreachable_fallback"):
        out.append(_ch("整体结论", "data_quality", "high",
                       f"真实商品源不可用（{data_status}），已回退演示数据，结论置信度须下调",
                       "配置 SHOPME_API_KEY 或替代真实源后重跑", resolvable=False))
    voc = breakdown.get("voc") or {}
    voc_claims = [c for c in claims if c.get("kind") == "voc"]
    if voc.get("status") == "unavailable" and voc_claims:
        out.append(_ch(voc_claims[0]["text"], "evidence_insufficient", "medium",
                       "评价数据不可得，却存在用户痛点断言",
                       "取得商品评价后做 VOC 聚类，或撤回痛点断言", resolvable=False))
    return out
