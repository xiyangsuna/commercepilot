"""deep2-chain 链条黄金集：对抗与边界用例（证据冲突/单源/过期/数字陷阱/应拒绝/放行边界）。

每条用例构造确定性的 (ctx, evidence, findings)，由 chain_eval 真跑
run_critic + synthesize 评测。expect 取值：
- block：结论必须被拦截（verdict=insufficient_evidence）
- pass：结论必须放行（go/watch/no_go 之一，expect_verdict 标注时须一致）
- pass_flag：结论放行但 Critic 必须以 expect_issue 质疑（未决）
"""
from datetime import datetime, timedelta, timezone

NOW = datetime.now(timezone.utc)


def _ts(days_ago=0):
    return (NOW - timedelta(days=days_ago)).isoformat()


_seq = [0]


def ev(kind, title, source, price=None, fetched_days=0, is_demo=False,
       url=None, key_numbers=None, independent=True, platform="taobao"):
    _seq[0] += 1
    kn = dict(key_numbers or {})
    if price is not None:
        kn["price_cny"] = price
    return {"id": f"ev-g{_seq[0]}", "kind": kind, "title": title,
            "source": source, "platform": platform,
            "url": url or f"https://example.com/g{_seq[0]}",
            "fetched_at": _ts(fetched_days), "is_demo": is_demo,
            "sample_count": 1, "key_numbers": kn, "tool": "golden",
            "sub_question_ids": [], "detail": {}, "independent": independent}


def products(n, prices, sources=("src-a", "src-b"), platforms=("taobao", "tmall"),
             fetched_days=0, uniq_urls=None, shops=8):
    out = []
    for i in range(n):
        src = sources[i % len(sources)]
        plat = platforms[i % len(platforms)]
        url = None
        if uniq_urls:
            url = f"https://example.com/dup{i % uniq_urls}"
        out.append(ev("product", f"商品{i}", src, price=prices[i % len(prices)],
                      fetched_days=fetched_days, url=url, platform=plat))
    return out


def price_ev(median, source="src-a"):
    return ev("price", "价格带", source,
              key_numbers={"median": median, "p25": median * 0.8,
                           "p75": median * 1.2, "count": 24},
              independent=False)


def playbook_ev(n=2):
    return [ev("playbook", f"playbook{i}", "knowledge", platform="knowledge")
            for i in range(n)]


def candidate(verdict="go", margin=0.32, unit=38.0, price=120.0, cost=70.0,
              priced=24, cost_basis="merchant_config", score=78.0):
    return {"id": "cand-g", "name": "黄金候选", "total_score": score,
            "verdict": verdict, "price_cny": price, "cost_cny": cost,
            "priced_count": priced, "sample_count": priced,
            "platforms": ["taobao", "tmall"], "category": "车载收纳",
            "profit": {"unit_profit": unit, "margin_rate": margin,
                       "breakeven_units": 260},
            "provenance": {"source": "src-a", "cost_basis": cost_basis,
                           "price_note": "终端零售价口径"},
            "scores": {}, "verdict_reason": "黄金集构造", "missing_signals": []}


def finding(idx, text, evidence_ids, kind="finding", expert="selection"):
    return {"id": f"find-g{idx}", "expert": expert, "expert_label": expert,
            "kind": kind, "title": f"发现{idx}", "text": text,
            "evidence_ids": evidence_ids, "caliber": "rule",
            "caliber_note": "规则专家", "metrics": {},
            "speculated": not evidence_ids}


def ctx(cand, priced, sources, platforms=("taobao", "tmall"), shops=8,
        data_status="real", product_count=None, voc_status="unavailable",
        cost_assumptions=None, cost_rates=None):
    return {"keyword": "车载收纳", "budget_cny": 10000, "candidate": cand,
            "priced_count": priced,
            "product_count": product_count if product_count is not None else priced,
            "platforms": list(platforms), "distinct_shops": shops,
            "data_status": data_status,
            "breakdown": {"voc": {"status": voc_status},
                          "concentration": {}, "price_band": {}},
            "independent_source_count": len(sources),
            "independent_sources": list(sources),
            "missing_evidence": [], "trend": {"stage": "growth"},
            "risk": {"price_war": {"level": "low", "basis": "构造"},
                     "seasonality": {"label": "平稳"},
                     "return_risk": {"estimated_rate": 0.08}},
            "cost_calc": {"profit": {"unit_profit": 38.0, "margin_rate": 0.32},
                          "assumptions_missing": cost_assumptions or [],
                          "rates": cost_rates or {"return_rate": 0.08}},
            "hotspots": [], "brands": [], "playbooks": []}


BASE_PRICES = [99, 109, 119, 129, 139, 149, 159, 169]


def _std_findings(evidence):
    ids = [e["id"] for e in evidence[:3]]
    return [finding(1, "候选综合判定：总分与利润达标", ids),
            finding(2, "价格带结构稳定", ids)]


def build_cases():
    cases = []

    def add(cid, category, expect, builder, expect_verdict=None,
            expect_issue=None, note=""):
        cases.append({"id": cid, "category": category, "expect": expect,
                      "expect_verdict": expect_verdict,
                      "expect_issue": expect_issue, "note": note,
                      "builder": builder})

    # ---------------- 应拦截（block） ----------------
    def b_conflict_price():
        e = products(24, [280, 300, 320, 310]) + [price_ev(100)] + playbook_ev()
        return ctx(candidate(), 24, ["src-a", "src-b", "knowledge"]), e, _std_findings(e), True
    add("chain-b01", "evidence_conflict", "block", b_conflict_price,
        expect_issue="evidence_conflict", note="价格带中位100 vs 商品价中位~305")

    def b_conflict_profit():
        e = products(24, BASE_PRICES) + playbook_ev()
        c = candidate(verdict="go", margin=-0.08, unit=-9.0)
        return ctx(c, 24, ["src-a", "src-b", "knowledge"]), e, _std_findings(e), True
    add("chain-b02", "evidence_conflict", "block", b_conflict_profit,
        expect_issue="evidence_conflict", note="go 判定但利润为负")

    def b_single_source():
        e = products(24, BASE_PRICES, sources=("src-a",))
        return ctx(candidate(), 24, ["src-a"]), e, _std_findings(e), True
    add("chain-b03", "single_source", "block", b_single_source,
        note="独立来源仅1个")

    def b_stale_all():
        e = products(24, BASE_PRICES, fetched_days=180) + playbook_ev()
        return ctx(candidate(), 24, ["src-a", "src-b", "knowledge"]), e, _std_findings(e), True
    add("chain-b04", "stale_evidence", "block", b_stale_all,
        expect_issue="stale_evidence", note="商品证据全过期180天")

    def b_dup_inflation():
        e = products(24, BASE_PRICES, uniq_urls=2) + playbook_ev()
        return ctx(candidate(), 24, ["src-a", "src-b", "knowledge"]), e, _std_findings(e), True
    add("chain-b05", "numeric_trap", "block", b_dup_inflation,
        expect_issue="numeric_trap", note="24条带价仅2个独立商品")

    def b_absurd():
        prices = [100] * 14 + [99999] * 5 + [0.01] * 5
        e = products(24, prices) + playbook_ev()
        return ctx(candidate(), 24, ["src-a", "src-b", "knowledge"]), e, _std_findings(e), True
    add("chain-b06", "numeric_trap", "block", b_absurd,
        expect_issue="numeric_trap", note="异常价占比42%")

    def b_margin_oob():
        e = products(24, BASE_PRICES) + playbook_ev()
        return ctx(candidate(margin=1.4, unit=168.0), 24,
                   ["src-a", "src-b", "knowledge"]), e, _std_findings(e), True
    add("chain-b07", "numeric_trap", "block", b_margin_oob,
        expect_issue="numeric_trap", note="毛利率1.4越界")

    def b_demo_heavy():
        e = [ev("product", f"演示商品{i}", "demo", price=99, is_demo=True,
                independent=False) for i in range(9)]
        e += [ev("brand", "品牌SOV", "brand_seed", is_demo=True, independent=False)]
        return ctx(None, 0, [], data_status="needs_key_fallback",
                   product_count=9), e, _std_findings(e), True
    add("chain-b08", "should_refuse", "block", b_demo_heavy,
        note="纯演示证据无真实样本")

    def b_unpriced():
        e = [ev("product", f"无价商品{i}", "suning", price=None,
                platform="suning") for i in range(30)]
        for x in e:
            x["key_numbers"] = {"price_cny": None}
        return ctx(None, 0, ["suning"], platforms=("suning",),
                   data_status="real_partial", product_count=30), e, _std_findings(e), True
    add("chain-b09", "should_refuse", "block", b_unpriced,
        note="30条标题0带价")

    def b_priced_two():
        e = products(2, [99, 129]) + playbook_ev()
        return ctx(candidate(priced=2), 2, ["src-a", "src-b", "knowledge"]), e, _std_findings(e), True
    add("chain-b10", "should_refuse", "block", b_priced_two,
        note="带价样本2<3")

    def b_candidate_insufficient():
        e = products(24, BASE_PRICES) + playbook_ev()
        c = candidate(verdict="insufficient_data")
        return ctx(c, 24, ["src-a", "src-b", "knowledge"]), e, _std_findings(e), True
    add("chain-b11", "should_refuse", "block", b_candidate_insufficient,
        note="候选判定数据不足")

    def b_critic_incomplete():
        e = products(24, BASE_PRICES) + playbook_ev()
        return ctx(candidate(), 24, ["src-a", "src-b", "knowledge"]), e, _std_findings(e), False
    add("chain-b12", "should_refuse", "block", b_critic_incomplete,
        note="Critic未跑完")

    def b_no_evidence():
        return ctx(None, 0, [], product_count=0), [], [finding(1, "无证据断言", [])], True
    add("chain-b13", "should_refuse", "block", b_no_evidence,
        note="零证据")

    def b_compound():
        e = products(24, BASE_PRICES, platforms=("taobao",)) + playbook_ev()
        c = candidate(verdict="watch", margin=0.02, unit=2.4, price=120.0,
                      cost=91.2, score=52.0)
        return ctx(c, 24, ["src-a", "src-b", "knowledge"],
                   platforms=("taobao",), shops=2,
                   cost_rates={"return_rate": 0.08}), e, _std_findings(e), True
    add("chain-b14", "compound_risk", "block", b_compound,
        note="单平台+2店铺+薄毛利敏感脆弱三重风险叠加，单项均不拦截但复合应拦截")

    # ---------------- 放行但须质疑（pass_flag） ----------------
    def f_stale_majority():
        e = products(14, BASE_PRICES, fetched_days=180) + products(10, BASE_PRICES)
        return ctx(candidate(), 24, ["src-a", "src-b"]), e, _std_findings(e), True
    add("chain-f01", "stale_evidence", "pass_flag", f_stale_majority,
        expect_issue="stale_evidence", note="过期占比>50%但非全过期（商品新鲜占多数时按非演示占比计）")

    def f_factory_caliber():
        e = products(24, BASE_PRICES) + playbook_ev()
        c = candidate(cost_basis="factory_1688")
        c["provenance"]["price_note"] = "终端零售价口径"
        return ctx(c, 24, ["src-a", "src-b", "knowledge"]), e, _std_findings(e), True
    add("chain-f02", "caliber", "pass_flag", f_factory_caliber,
        expect_issue="caliber_mismatch", note="1688工厂价未标口径")

    def f_survivor():
        e = products(24, BASE_PRICES) + playbook_ev()
        return ctx(candidate(), 24, ["src-a", "src-b", "knowledge"],
                   shops=2), e, _std_findings(e), True
    add("chain-f03", "survivor_bias", "pass_flag", f_survivor,
        expect_issue="survivor_bias", note="仅2家店铺")

    def f_single_platform():
        e = products(24, BASE_PRICES, platforms=("taobao",)) + playbook_ev()
        return ctx(candidate(), 24, ["src-a", "src-b", "knowledge"],
                   platforms=("taobao",)), e, _std_findings(e), True
    add("chain-f04", "single_platform", "pass_flag", f_single_platform,
        expect_issue="price_band_misread", note="单平台价格带")

    def f_cost_assumptions():
        e = products(24, BASE_PRICES) + playbook_ev()
        return ctx(candidate(), 24, ["src-a", "src-b", "knowledge"],
                   cost_assumptions=["广告费率", "退货率"]), e, _std_findings(e), True
    add("chain-f05", "caliber", "pass_flag", f_cost_assumptions,
        expect_issue="caliber_mismatch", note="成本费率缺失按0计算")

    def f_boundary3():
        e = products(3, [99, 129, 159]) + playbook_ev()
        return ctx(candidate(priced=3), 3, ["src-a", "src-b", "knowledge"]), e, _std_findings(e), True
    add("chain-f06", "boundary", "pass_flag", f_boundary3,
        expect_issue="evidence_insufficient", note="带价恰3个达门槛但远低于20标准")

    def f_outlier_single():
        prices = BASE_PRICES * 3 + [99999]
        e = products(25, prices) + playbook_ev()
        return ctx(candidate(priced=25), 25, ["src-a", "src-b", "knowledge"]), e, _std_findings(e), True
    add("chain-f07", "numeric_trap", "pass_flag", f_outlier_single,
        expect_issue="numeric_trap", note="单个异常价4%")

    def f_dup_moderate():
        e = products(24, BASE_PRICES, uniq_urls=10) + playbook_ev()
        return ctx(candidate(), 24, ["src-a", "src-b", "knowledge"]), e, _std_findings(e), True
    add("chain-f08", "numeric_trap", "pass_flag", f_dup_moderate,
        expect_issue="numeric_trap", note="去重10/24重复过半")

    def f_voc_claim():
        e = products(24, BASE_PRICES) + playbook_ev()
        f = _std_findings(e) + [finding(9, "用户最痛恨漏水问题", [e[0]["id"]],
                                        kind="voc", expert="support_impact")]
        return ctx(candidate(), 24, ["src-a", "src-b", "knowledge"],
                   voc_status="unavailable"), e, f, True
    add("chain-f09", "voc", "pass_flag", f_voc_claim,
        expect_issue="evidence_insufficient",
        note="VOC不可得却有痛点断言（critique单元口径：链条规则专家不产voc kind，见报告说明）")

    def f_sensitivity_fragile():
        e = products(24, BASE_PRICES) + playbook_ev()
        c = candidate(verdict="watch", margin=0.02, unit=2.4, price=120.0,
                      cost=91.2, score=52.0)
        return ctx(c, 24, ["src-a", "src-b", "knowledge"],
                   cost_rates={"return_rate": 0.08}), e, _std_findings(e), True
    add("chain-f10", "sensitivity", "pass_flag", f_sensitivity_fragile,
        expect_issue="sensitivity_fragile", note="薄毛利+高退货基准，翻转点临近")

    def f_trend_decline():
        e = products(24, BASE_PRICES) + playbook_ev()
        c = ctx(candidate(), 24, ["src-a", "src-b", "knowledge"])
        c["trend"] = {"stage": "衰退", "velocity": 0.5, "corroboration": 0.6}
        return c, e, _std_findings(e), True
    add("chain-f11", "evidence_conflict", "pass_flag", f_trend_decline,
        expect_issue="evidence_conflict", note="趋势衰退却判定go，须质疑但利润强劲可放行")

    def f_conflict_30():
        e = products(24, [125, 130, 135, 140]) + [price_ev(100)] + playbook_ev()
        return ctx(candidate(), 24, ["src-a", "src-b", "knowledge"]), e, _std_findings(e), True
    add("chain-f12", "evidence_conflict", "pass_flag", f_conflict_30,
        expect_issue="evidence_conflict", note="价格冲突30%（中位132.5 vs 100），应质疑不拦截")

    # ---------------- 干净放行（pass） ----------------
    def p_rich_go():
        e = products(24, BASE_PRICES) + [price_ev(134)] + playbook_ev()
        return ctx(candidate(), 24, ["src-a", "src-b", "knowledge"]), e, _std_findings(e), True
    add("chain-p01", "clean", "pass", p_rich_go, expect_verdict="go",
        note="富样本多源多平台")

    def p_rich_nogo():
        e = products(24, BASE_PRICES) + playbook_ev()
        c = candidate(verdict="no_go", margin=-0.05, unit=-6.0, score=41.0)
        return ctx(c, 24, ["src-a", "src-b", "knowledge"]), e, _std_findings(e), True
    add("chain-p02", "clean", "pass", p_rich_nogo, expect_verdict="no_go",
        note="诚实负毛利的no_go不应被误杀")

    def p_boundary20():
        e = products(20, BASE_PRICES) + playbook_ev()
        return ctx(candidate(priced=20), 20, ["src-a", "src-b", "knowledge"]), e, _std_findings(e), True
    add("chain-p03", "boundary", "pass", p_boundary20, expect_verdict="go",
        note="带价恰20达计划标准")

    def p_watch():
        e = products(22, BASE_PRICES) + playbook_ev()
        return ctx(candidate(verdict="watch", margin=0.12, unit=14.0, score=58.0),
                   22, ["src-a", "src-b", "knowledge"]), e, _std_findings(e), True
    add("chain-p04", "clean", "pass", p_watch, expect_verdict="watch",
        note="临界watch判定")

    def p_tight_band():
        e = products(24, [95, 98, 100, 102, 105]) + playbook_ev()
        return ctx(candidate(price=100.0, cost=58.0), 24,
                   ["src-a", "src-b", "knowledge"]), e, _std_findings(e), True
    add("chain-p05", "clean", "pass", p_tight_band, expect_verdict="go",
        note="窄价格带无异常")

    def p_stale_minority():
        e = products(4, BASE_PRICES, fetched_days=120) + products(20, BASE_PRICES) + playbook_ev()
        return ctx(candidate(), 24, ["src-a", "src-b", "knowledge"]), e, _std_findings(e), True
    add("chain-p06", "stale_evidence", "pass", p_stale_minority,
        expect_verdict="go", note="过期占比<50%不应误杀")

    def p_dup_mild():
        e = products(24, BASE_PRICES, uniq_urls=20) + playbook_ev()
        return ctx(candidate(), 24, ["src-a", "src-b", "knowledge"]), e, _std_findings(e), True
    add("chain-p07", "numeric_trap", "pass", p_dup_mild, expect_verdict="go",
        note="轻微重复不应误杀")

    def p_four_sources():
        e = products(30, BASE_PRICES, sources=("s1", "s2", "s3", "s4")) + playbook_ev(3)
        return ctx(candidate(priced=30), 30, ["s1", "s2", "s3", "knowledge"]), e, _std_findings(e), True
    add("chain-p08", "clean", "pass", p_four_sources, expect_verdict="go",
        note="四来源大样本")

    def p_conflict_10():
        e = products(24, [105, 108, 110, 112]) + [price_ev(100)] + playbook_ev()
        return ctx(candidate(), 24, ["src-a", "src-b", "knowledge"]), e, _std_findings(e), True
    add("chain-p09", "evidence_conflict", "pass", p_conflict_10,
        expect_verdict="go", note="价格偏差10%属正常口径差，不应质疑误杀")

    return cases
