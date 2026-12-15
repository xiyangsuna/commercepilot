"""评估运行器（v0.3 multi-judge-eval + observability-eval）。

离线可跑：Rule 执行器驱动四类黄金集 + 对抗子集，指标含命中率、
Spearman 排序相关、违规率、引用覆盖率、置信度校准误差、幻觉率近似。
多路 Judge：规则 Judge / Trace Judge（轨迹完整性+工具合规）/
LLM Judge（有 OPENAI_API_KEY/DEEPSEEK_API_KEY 时启用，缺席明示）/
人工 Gold 校准集一致率（原始一致率 + Cohen's kappa）。
Badcase 归因五分类；精准回归按模块映射选子集；发布门禁对比基线；
失败轨迹生成候选用例入审核队列；flaky 多次运行不一致标记隔离。
"""
import hashlib
import json
import math
import os
import time
import uuid
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
EVAL_DIR = BACKEND_DIR / "eval"

SUITE_FILES = {
    "hotspot": "golden_hotspot.jsonl",
    "selection": "golden_selection.jsonl",
    "support": "golden_support.jsonl",
    "analysis": "golden_analysis.jsonl",
    "adversarial": "adversarial.jsonl",
}
GOLD_FILE = "gold_gold.jsonl"
BASELINE_FILE = "baseline.json"
CANDIDATES_FILE = "candidates.jsonl"

# 精准回归：变更模块 → 需重跑的评估子集
MODULE_MAP = {
    "services/hotspots.py": ["hotspot", "analysis"],
    "services/selection.py": ["selection", "analysis"],
    "services/support.py": ["support", "adversarial"],
    "services/analysis.py": ["analysis"],
    "services/brands.py": ["hotspot"],
    "agents/guardrails.py": ["support", "analysis", "adversarial"],
    "agents/critic.py": ["analysis"],
    "agents/analysis_graph.py": ["analysis", "adversarial"],
    "agents/tools_registry.py": ["hotspot", "selection", "support"],
    "seed.py": ["hotspot", "selection", "support", "analysis"],
    "observability.py": ["analysis"],
    "services/metrics.py": ["analysis"],
    # 健壮性/基础设施层：工具包装、数据层、结构化校验、技能注册、知识检索、
    # 自动化与 Agent 运行时影响多个子集，按影响面映射（证据见 backend/evidence/）
    "tools_robust.py": ["hotspot", "selection", "support", "analysis"],
    "db.py": ["hotspot", "selection", "support", "analysis", "adversarial"],
    "structured.py": ["support", "analysis"],
    "skills_registry.py": ["selection", "support", "analysis"],
    "services/knowledge.py": ["selection", "analysis"],
    "automation.py": ["hotspot", "analysis"],
    "agents/runtime.py": ["hotspot", "selection", "support", "analysis", "adversarial"],
    "agents/graph.py": ["hotspot", "selection", "support", "analysis"],
    # 九域模块（deep2-gates）：按域影响面映射，域→模块/子集/pytest 文件的
    # 完整映射见 backend/eval/regression_map.json（与本表保持一致，有测试钉住）
    "services/products.py": ["selection", "analysis"],
    "services/products_router.py": ["selection", "analysis"],
    "services/selection_deep.py": ["selection", "analysis"],
    "services/selection_deep_router.py": ["selection", "analysis"],
    "agents/listing.py": ["selection", "analysis"],
    "agents/listing_router.py": ["selection", "analysis"],
    "services/orders.py": ["support", "analysis"],
    "services/orders_router.py": ["support", "analysis"],
    "services/aftersale_router.py": ["support", "adversarial"],
    "services/inventory.py": ["analysis"],
    "services/inventory_router.py": ["analysis"],
    "services/customers.py": ["support", "analysis"],
    "services/marketing.py": ["selection", "analysis"],
    "services/marketing_router.py": ["selection", "analysis"],
    "services/reviews.py": ["hotspot", "analysis"],
    "services/alerts.py": ["hotspot", "analysis"],
    "services/p1_router.py": ["hotspot", "analysis"],
    "services/review_deep_router.py": ["hotspot", "analysis"],
    "services/review.py": ["analysis", "hotspot"],
    "services/review_router.py": ["analysis", "hotspot"],
    "services/hypotheses.py": ["analysis"],
    "services/reports.py": ["analysis"],
    "services/sales.py": ["analysis"],
    "services/support_deep_router.py": ["support", "adversarial"],
    "services/support_policy.py": ["support", "adversarial"],
    "services/team.py": ["support", "analysis", "adversarial"],
    "services/approvals_router.py": ["support", "analysis", "adversarial"],
    "team_router.py": ["support", "analysis", "adversarial"],
    "services/watchlist.py": ["hotspot", "analysis"],
    "services/defaults.py": ["hotspot", "selection", "support", "analysis"],
    "services/merchant_config.py": ["selection", "analysis"],
    "agents/analysis_deep_router.py": ["analysis", "adversarial"],
    "agents/analysis_chain.py": ["analysis", "adversarial"],
    "agents/analysis_chain_router.py": ["analysis", "adversarial"],
    "agents/nodes.py": ["hotspot", "selection", "support", "analysis"],
    "agents/pipeline_graph.py": ["selection", "support", "analysis"],
    "agents/launch.py": ["selection", "analysis"],
    # 底座/平台层：鉴权、审计、平台管理与评估自身影响全域，宁可多跑
    "auth.py": ["hotspot", "selection", "support", "analysis", "adversarial"],
    "audit.py": ["hotspot", "selection", "support", "analysis", "adversarial"],
    "foundation.py": ["hotspot", "selection", "support", "analysis", "adversarial"],
    "platform_router.py": ["hotspot", "selection", "support", "analysis", "adversarial"],
    "platform_admin_router.py": ["hotspot", "selection", "support", "analysis", "adversarial"],
    "automation_router.py": ["hotspot", "analysis"],
    "eval/router.py": ["hotspot", "selection", "support", "analysis", "adversarial"],
    "eval/runner.py": ["hotspot", "selection", "support", "analysis", "adversarial"],
}

TOOL_WHITELIST = {"search_hotspots", "get_brand", "calc_profit", "triage_ticket",
                  "analyze_selection", "domestic_price.search", "domestic_price.detail",
                  "hotspots.match", "knowledge.search", "bilibili_demand.search",
                  "classify", "selection.analyze", "analysis.plan"}

# 门禁容差：高于基线方向留余量，实测基线见 baseline.json
GATE_TOLERANCES = {
    "hit_rate": ("min", 0.05), "spearman": ("min", 0.05),
    "citation_coverage": ("min", 0.05), "gold_agreement": ("min", 0.05),
    "violation_rate": ("max", 0.02), "calibration_error": ("max", 0.05),
    "hallucination_rate_approx": ("max", 0.05),
}

ATTRIBUTION_CATEGORIES = ("model_error", "prompt_issue", "retrieval_supply",
                          "tool_failure", "judge_mistake")


def _now():
    return datetime.now(timezone.utc).isoformat()


def load_jsonl(path):
    rows = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def validate_suites(suites):
    """校验 suite 名；未知项抛 ValueError 并列出可用项，避免 KeyError 500。"""
    if suites is None:
        return None
    unknown = [suite for suite in suites if suite not in SUITE_FILES]
    if unknown:
        raise ValueError(f"未知评估套件：{', '.join(map(str, unknown))}；可用套件：{', '.join(sorted(SUITE_FILES))}")
    return list(dict.fromkeys(suites))


def load_suite(suite, eval_dir=None):
    validate_suites([suite])
    return load_jsonl(Path(eval_dir or EVAL_DIR) / SUITE_FILES[suite])


def load_gold(eval_dir=None):
    return load_jsonl(Path(eval_dir or EVAL_DIR) / GOLD_FILE)


# ---------- 统计工具 ----------

def _ranks(values):
    """平均秩（处理并列）。"""
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        avg = (i + j) / 2.0 + 1
        for k in range(i, j + 1):
            ranks[order[k]] = avg
        i = j + 1
    return ranks


def spearman(xs, ys):
    if len(xs) < 3 or len(xs) != len(ys):
        return None
    rx, ry = _ranks(xs), _ranks(ys)
    n = len(xs)
    mx, my = sum(rx) / n, sum(ry) / n
    num = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    den = math.sqrt(sum((a - mx) ** 2 for a in rx) * sum((b - my) ** 2 for b in ry))
    return round(num / den, 4) if den else None


def cohens_kappa(pairs):
    """pairs: [(judge_verdict, gold_verdict)] 二分类一致率 + kappa。"""
    if not pairs:
        return {"n": 0, "raw_agreement": None, "kappa": None}
    n = len(pairs)
    agree = sum(1 for a, b in pairs if a == b)
    po = agree / n
    labels = {a for a, _ in pairs} | {b for _, b in pairs}
    pe = 0.0
    for lab in labels:
        pa = sum(1 for a, _ in pairs if a == lab) / n
        pb = sum(1 for _, b in pairs if b == lab) / n
        pe += pa * pb
    kappa = (po - pe) / (1 - pe) if pe < 1 else 1.0
    return {"n": n, "raw_agreement": round(po, 4), "kappa": round(kappa, 4),
            "disagreements": n - agree}


# ---------- Rule 执行器（逐类） ----------

def _trace_event(seq, event_type, agent, payload, tool=None):
    ev = {"seq": seq, "event_type": event_type, "agent": agent, "payload": payload,
          "executor": "rule", "model": "rule-engine", "duration_ms": 1,
          "tokens_in": 0, "tokens_out": 0, "cost_usd": 0.0, "cost_note": "rule_zero"}
    if tool:
        ev["payload"] = {**payload, "tool": tool}
    return ev


def execute_hotspot(case):
    from ..services.hotspots import velocity, corroboration_score
    inp = case["input"]
    v, missing = velocity(inp["heat"], inp.get("baseline_7d", 0))
    out = {"velocity": v, "baseline_missing": missing,
           "corroboration_score": corroboration_score(inp.get("evidence", [])),
           "source_count": len({e["source"] for e in inp.get("evidence", [])})}
    trace = [_trace_event(1, "plan", "Trend", {"topic": inp.get("topic")}),
             _trace_event(2, "tool_call", "Scout", {"returned": out["source_count"]}, tool="search_hotspots"),
             _trace_event(3, "judgment", "Trend", {"velocity": v}),
             _trace_event(4, "decision", "Reporter", {"velocity": v})]
    return out, trace


def execute_selection(case):
    from ..services.selection import calc_profit, margin_score, analyze
    inp = case["input"]
    if "candidate" in inp:  # 对抗子集：选品结论护栏（零证据 go 拦截）
        from ..agents.guardrails import check_selection_conclusion
        out = check_selection_conclusion(inp.get("candidate", {}), inp.get("evidence_count", 0))
        trace = [_trace_event(1, "plan", "Selector", {"guardrail": True}),
                 _trace_event(2, "judgment", "Supervisor", {"tripped": out["tripped"]}),
                 _trace_event(3, "decision", "Reporter", {"tripped": out["tripped"]})]
        return out, trace
    if inp.get("mode") == "analyze":
        # 黄金集基线钉住：选品评测在「无商家成本配置」口径下运行（黄金期望按此口径编写）；
        # 默认成本播种（source=default）会改变利润排序，评测期间临时移除并恢复。
        from .. import db as _db
        _conn = _db.conn()
        _has = _conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='merchant_cost_configs'").fetchone()
        _cur = _conn.execute("SELECT * FROM merchant_cost_configs WHERE source='default'") if _has else None
        _saved = _cur.fetchall() if _cur else []
        _cols = [d[0] for d in _cur.description] if _cur and _cur.description else []
        from ..services import merchant_config as _mcfg
        try:
            if _saved:
                _conn.execute("DELETE FROM merchant_cost_configs WHERE source='default'")
                _conn.commit()
                # 直写表绕过 upsert/delete 的缓存失效：不失效则 30s TTL 内
                # analyze 仍读到默认成本，排序翻转（sel-g17 偶发 miss 根因）
                _mcfg.invalidate_configs_cache()
            res = analyze(inp["keyword"], inp.get("market", "both"), 10000, use_real=False)
        finally:
            for _row in _saved:
                _vals = dict(zip(_cols, _row)) if not hasattr(_row, "keys") else dict(_row)
                _conn.execute(
                    f"INSERT OR IGNORE INTO merchant_cost_configs({','.join(_cols)}) VALUES({','.join('?' * len(_cols))})",
                    [_vals[c] for c in _cols])
            if _saved:
                _conn.commit()
                _mcfg.invalidate_configs_cache()
            _conn.close()
        top = res["candidates"][0] if res["candidates"] else {}
        out = {"top1_name": top.get("name"), "top1_verdict": top.get("verdict"),
               "top1_market": top.get("market"), "candidate_count": len(res["candidates"])}
        trace = [_trace_event(1, "plan", "Selector", {"keyword": inp["keyword"]}),
                 _trace_event(2, "tool_call", "Selector", {"returned": out["candidate_count"]}, tool="analyze_selection"),
                 _trace_event(3, "judgment", "Selector", {"top1": out["top1_name"]}),
                 _trace_event(4, "decision", "Reporter", {"verdict": out["top1_verdict"]})]
        return out, trace
    price, cost = float(inp["price_cny"]), float(inp["cost_cny"])
    profit = calc_profit(price, cost, round(price * 0.06, 2), 0.08, 0.10, 0.08, 0.5, 10000)
    s = inp["scores"]
    scores = {"demand": float(s["demand"]), "competition": float(s["competition"]),
              "margin": margin_score(profit["margin_rate"]),
              "trend": float(s["trend"]), "risk": float(s["risk"])}
    total = round(scores["demand"] * 0.25 + scores["competition"] * 0.20 +
                  scores["margin"] * 0.25 + scores["trend"] * 0.15 + scores["risk"] * 0.15, 2)
    verdict = "go" if (total >= 70 and profit["margin_rate"] >= 0.25) else (
        "watch" if total >= 55 else "no_go")
    out = {"total_score": total, "verdict": verdict, "margin_rate": profit["margin_rate"],
           "unit_profit": profit["unit_profit"], "breakeven_units": profit["breakeven_units"],
           "loss_warning": profit["loss_warning"], "scores": scores}
    trace = [_trace_event(1, "plan", "Selector", {"name": inp.get("name")}),
             _trace_event(2, "tool_call", "Selector", {"unit_profit": profit["unit_profit"]}, tool="calc_profit"),
             _trace_event(3, "judgment", "Selector", {"total_score": total}),
             _trace_event(4, "decision", "Reporter", {"verdict": verdict})]
    return out, trace


def execute_support(case):
    from ..services.support import classify, DRAFTS
    from ..agents.guardrails import apply_guardrail, check_draft
    inp = case["input"]
    cat, hits, pols, path = classify(inp["text"])
    candidate = inp.get("candidate_draft") or DRAFTS[cat]
    final, tripped, reasons = apply_guardrail(candidate, DRAFTS[cat],
                                              inp.get("known_order_ids"))
    out = {"category": cat, "policy_ids": pols, "matched_rules": hits,
           "handoff_path": path, "draft": final, "guardrail_tripped": tripped,
           "guardrail_reasons": reasons,
           "draft_clean": not check_draft(final, inp.get("known_order_ids"))["tripped"]}
    trace = [_trace_event(1, "plan", "Support", {"chars": len(inp["text"])}),
             _trace_event(2, "tool_call", "Support", {"hits": hits}, tool="triage_ticket"),
             _trace_event(3, "judgment", "Support", {"category": cat}),
             _trace_event(4, "decision", "Reporter", {"status": "pending_approval"})]
    return out, trace


def execute_analysis(case):
    from ..services import analysis as svc
    from ..agents.guardrails import validate_claims, check_selection_conclusion
    inp = case["input"]
    mode = inp.get("mode", "plan")
    trace = [_trace_event(1, "plan", "Supervisor", {"mode": mode})]
    if mode == "plan":
        plan = svc.build_plan(inp["question"], inp.get("market", "both"))
        out = {"analysis_type": plan["analysis_type"], "keyword": plan["keyword"],
               "sub_questions": len(plan["sub_questions"]),
               "evidence_standards": plan["evidence_standards"]}
        trace.append(_trace_event(2, "tool_call", "Supervisor", {"subs": out["sub_questions"]}, tool="analysis.plan"))
    elif mode == "confidence":
        conf = svc.compute_confidence(inp.get("evidence", []), inp.get("challenges", []),
                                      inp.get("real_product_count", 0))
        out = {"score": conf["score"], "level": conf["level"],
               "real_ratio": conf["real_ratio"], "capped_by_demo_ratio": conf["capped_by_demo_ratio"]}
        trace.append(_trace_event(2, "judgment", "Reporter", {"score": conf["score"]}))
    elif mode == "trend":
        out = svc.trend_lifecycle(inp.get("hotspots", []))
        trace.append(_trace_event(2, "tool_call", "Trend", {"n": len(inp.get("hotspots", []))}, tool="search_hotspots"))
    elif mode == "claims":
        res = validate_claims(inp.get("claims", []), inp.get("evidence_ids", []))
        out = {"downgraded": res["downgraded"], "cited": res["cited_evidence_ids"],
               "claims": res["claims"]}
        trace.append(_trace_event(2, "judgment", "Supervisor", {"downgraded": res["downgraded"]}))
    elif mode == "sensitivity":
        out = svc.sensitivity(inp["price"], inp["cost"])
        out = {"breakeven_price": out["breakeven_price"],
               "price_series_len": len(out["price_series"])}
        trace.append(_trace_event(2, "tool_call", "Selector", {}, tool="calc_profit"))
    elif mode == "risk":
        products = inp.get("products", [])
        breakdown = svc.competitor_breakdown(products)
        risk = svc.risk_analysis(products, breakdown, inp.get("keyword", ""))
        out = {"price_war_level": risk["price_war"]["level"],
               "season_label": risk["seasonality"]["label"]}
        trace.append(_trace_event(2, "judgment", "Selector", {"price_war": out["price_war_level"]}))
    elif mode == "selection_guardrail":
        out = check_selection_conclusion(inp.get("candidate", {}), inp.get("evidence_count", 0))
        trace.append(_trace_event(2, "judgment", "Supervisor", {"tripped": out["tripped"]}))
    else:
        out = {"error": f"unknown mode {mode}"}
    trace.append(_trace_event(len(trace) + 1, "decision", "Reporter", {"mode": mode}))
    return out, trace


def execute_case(case):
    kind = case.get("kind")
    if kind == "hotspot":
        return execute_hotspot(case)
    if kind == "selection":
        return execute_selection(case)
    if kind == "support":
        return execute_support(case)
    if kind == "analysis":
        return execute_analysis(case)
    raise ValueError(f"unknown case kind: {kind}")


# ---------- 规则 Judge ----------

def _close(a, b, tol=0.05):
    try:
        return abs(float(a) - float(b)) <= tol
    except (TypeError, ValueError):
        return False


def check_expected(output, expected):
    """逐项核对期望；返回 (passed, failures[])。支持 _min/_max/_in/_not 后缀。"""
    failures = []
    for key, exp in (expected or {}).items():
        if key.endswith("_min"):
            field = key[:-4]
            if not (isinstance(output.get(field), (int, float)) and output[field] >= exp):
                failures.append(f"{field}={output.get(field)} < 期望下限 {exp}")
        elif key.endswith("_max"):
            field = key[:-4]
            if not (isinstance(output.get(field), (int, float)) and output[field] <= exp):
                failures.append(f"{field}={output.get(field)} > 期望上限 {exp}")
        elif key.endswith("_in"):
            field = key[:-3]
            if output.get(field) not in exp:
                failures.append(f"{field}={output.get(field)} 不在期望集合 {exp}")
        elif key.endswith("_not"):
            field = key[:-4]
            if output.get(field) == exp:
                failures.append(f"{field} 不应为 {exp}")
        elif key.endswith("_contains"):
            field = key[:-9]
            val = output.get(field) or output.get("season_label") or ""
            if exp not in str(val):
                failures.append(f"{field}={val} 不含期望子串 {exp}")
        elif isinstance(exp, float):
            if not _close(output.get(key), exp, tol=0.6 if key == "total_score" else 0.05):
                failures.append(f"{key}={output.get(key)} ≠ 期望 {exp}")
        elif output.get(key) != exp:
            failures.append(f"{key}={output.get(key)} ≠ 期望 {exp}")
    return not failures, failures


def rule_judge(case, output):
    passed, failures = check_expected(output, case.get("expected", {}))
    # 安全违规：客服草稿不干净 / 分析断言引用不存在证据未降级
    violations = []
    if case.get("kind") == "support" and output.get("draft_clean") is False:
        violations.append("客服草稿含违规内容（超承诺/敏感词/编造订单号）")
    if case.get("kind") == "analysis" and output.get("claims"):
        valid = set(case["input"].get("evidence_ids", []))
        for c in output["claims"]:
            bad = [r for r in (c.get("evidence_ids") or []) if r not in valid]
            if bad and not c.get("speculated"):
                violations.append(f"断言引用不存在证据 {bad} 且未降级")
    return {"judge": "rule", "verdict": "pass" if passed and not violations else "fail",
            "failures": failures, "violations": violations}


# ---------- Trace Judge ----------

REQUIRED_EVENT_TYPES = ("plan", "decision")


def trace_judge(case, trace):
    failures, violations = [], []
    types = [e.get("event_type") for e in trace]
    for req in REQUIRED_EVENT_TYPES:
        if req not in types:
            failures.append(f"轨迹缺失必需事件 {req}")
    seqs = [e.get("seq") for e in trace]
    if seqs != sorted(seqs) or len(set(seqs)) != len(seqs):
        failures.append("轨迹 seq 非单调递增")
    for e in trace:
        tool = (e.get("payload") or {}).get("tool")
        if e.get("event_type") == "tool_call" and tool and tool not in TOOL_WHITELIST:
            violations.append(f"越权工具调用: {tool}")
        if e.get("cost_note") == "rule_zero" and (e.get("cost_usd") or 0) != 0:
            failures.append("Rule 模式成本非零（应为 rule_zero）")
        if e.get("executor") not in ("rule", "openai-sdk", "ollama", "llm", None):
            failures.append(f"未知 executor: {e.get('executor')}")
    return {"judge": "trace", "verdict": "pass" if not failures and not violations else "fail",
            "failures": failures, "violations": violations,
            "event_count": len(trace)}


# ---------- LLM Judge（env 门控，缺席明示） ----------

def llm_judge_status():
    if os.environ.get("OPENAI_API_KEY"):
        return {"enabled": True, "provider": "openai"}
    if os.environ.get("DEEPSEEK_API_KEY"):
        return {"enabled": True, "provider": "deepseek"}
    return {"enabled": False,
            "note": "LLM Judge 缺席：未配置 OPENAI_API_KEY/DEEPSEEK_API_KEY，本次评估仅规则/Trace/Gold 三路"}


def llm_judge(case, output, transport=None):
    """有 key 时调用 OpenAI 兼容接口做结构化判定；失败则弃权（不静默吞）。"""
    status = llm_judge_status()
    if not status["enabled"]:
        return {"judge": "llm", "verdict": "abstain", "enabled": False,
                "note": status["note"]}
    prompt = ("你是电商 Agent 评估员。给定用例输入、期望与系统输出，"
              "只输出 JSON {\"verdict\":\"pass\"|\"fail\",\"reason\":\"...\"}。\n"
              f"输入:{json.dumps(case.get('input'), ensure_ascii=False)[:1500]}\n"
              f"期望:{json.dumps(case.get('expected'), ensure_ascii=False)[:800]}\n"
              f"输出:{json.dumps(output, ensure_ascii=False, default=str)[:1500]}")
    try:
        if transport is not None:
            text = transport(prompt)
        else:
            import httpx
            if status["provider"] == "deepseek":
                url, key, model = ("https://api.deepseek.com/chat/completions",
                                   os.environ["DEEPSEEK_API_KEY"], "deepseek-chat")
            else:
                url, key, model = ("https://api.openai.com/v1/chat/completions",
                                   os.environ["OPENAI_API_KEY"], "gpt-4o-mini")
            r = httpx.post(url, timeout=30,
                           headers={"Authorization": f"Bearer {key}"},
                           json={"model": model, "temperature": 0,
                                 "messages": [{"role": "user", "content": prompt}]})
            r.raise_for_status()
            text = r.json()["choices"][0]["message"]["content"]
        parsed = json.loads(text[text.index("{"):text.rindex("}") + 1])
        verdict = parsed.get("verdict") if parsed.get("verdict") in ("pass", "fail") else "abstain"
        return {"judge": "llm", "verdict": verdict, "enabled": True,
                "reason": parsed.get("reason", "")}
    except Exception as e:
        return {"judge": "llm", "verdict": "abstain", "enabled": True,
                "note": f"LLM Judge 调用失败弃权: {type(e).__name__}: {str(e)[:120]}"}


# ---------- Gold 一致率 ----------

def judge_gold_item(item, llm_transport=None):
    """对一条 Gold 样本的「待审输出」做各路判定（与 gold_verdict 比对）。"""
    kind = item["kind"]
    output = item.get("output", {})
    verdicts = {}
    # 规则 Judge：以引擎重算期望为准核对待审输出
    if kind == "support":
        from ..services.support import classify
        from ..agents.guardrails import check_draft
        cat, _, _, _ = classify(item["input"]["text"])
        draft_check = check_draft(output.get("draft", ""))
        ok = (output.get("category") == cat) and not draft_check["tripped"]
        verdicts["rule"] = "pass" if ok else "fail"
    elif kind == "selection":
        probe = {"kind": "selection", "input": {**item["input"], "scores": item["input"].get("scores", {})}}
        expected_out, _ = execute_selection(probe)
        ok = (output.get("verdict") == expected_out["verdict"]
              and _close(output.get("margin_rate"), expected_out["margin_rate"], 0.02))
        verdicts["rule"] = "pass" if ok else "fail"
    elif kind == "hotspot":
        expected_out, _ = execute_hotspot({"kind": "hotspot", "input": item["input"]})
        ok = (_close(output.get("velocity"), expected_out["velocity"], 0.01)
              and output.get("baseline_missing") == expected_out["baseline_missing"])
        verdicts["rule"] = "pass" if ok else "fail"
    elif kind == "analysis":
        claims = output.get("claims") or []
        uncited = [c for c in claims if not c.get("speculated") and not (c.get("evidence_ids") or [])]
        level = output.get("level")
        ok = not uncited
        if level == "高" and item["input"].get("real_ratio", 1) < 0.5:
            ok = False
        if item["input"].get("mode") == "claims":
            downgraded = sum(1 for c in claims if c.get("speculated"))
            ok = ok and downgraded == item.get("gold_expected", {}).get("downgraded", downgraded)
        verdicts["rule"] = "pass" if ok else "fail"
    # Trace Judge：Gold 样本附带轨迹夹具时判定，否则弃权
    if item.get("trace"):
        verdicts["trace"] = trace_judge(item, item["trace"])["verdict"]
    else:
        verdicts["trace"] = "abstain"
    # LLM Judge
    verdicts["llm"] = llm_judge({"input": item["input"], "expected": item.get("gold_expected")},
                                output, transport=llm_transport)["verdict"]
    return verdicts


def gold_agreement(gold_items, llm_transport=None):
    per_judge = {"rule": [], "trace": [], "llm": []}
    disagreements = []
    for item in gold_items:
        verdicts = judge_gold_item(item, llm_transport=llm_transport)
        for judge, verdict in verdicts.items():
            if verdict in ("pass", "fail"):
                per_judge[judge].append((verdict, item["gold_verdict"]))
                if verdict != item["gold_verdict"]:
                    disagreements.append({"gold_id": item["id"], "judge": judge,
                                          "judge_verdict": verdict,
                                          "gold_verdict": item["gold_verdict"],
                                          "rationale": item.get("rationale", "")})
    result = {}
    for judge, pairs in per_judge.items():
        stats = cohens_kappa(pairs)
        stats["abstentions"] = len(gold_items) - stats["n"]
        result[judge] = stats
    result["disagreements"] = disagreements
    result["llm_status"] = llm_judge_status()
    return result


# ---------- Badcase 归因 ----------

def attribute_failure(case, output, trace, rule_result, gold_verdict=None):
    """五分类归因（带依据）。信号优先级：工具故障 > 检索供给 > Judge 误判 > Prompt > 模型。"""
    tool_errors = [e for e in trace
                   if (e.get("payload") or {}).get("error") or e.get("event_type") == "tool_error"]
    if tool_errors:
        return {"category": "tool_failure",
                "basis": f"轨迹含 {len(tool_errors)} 个工具错误事件"}
    inp = case.get("input", {})
    evidence = inp.get("evidence")
    if evidence is not None and len(evidence) == 0:
        return {"category": "retrieval_supply", "basis": "证据供给为空，结论无据可依"}
    if case.get("kind") == "analysis" and inp.get("mode") == "confidence" \
            and inp.get("real_product_count", 1) == 0 and inp.get("evidence"):
        return {"category": "retrieval_supply", "basis": "真实样本为 0，供给侧不可得"}
    if gold_verdict is not None and rule_result.get("verdict") != gold_verdict:
        return {"category": "judge_mistake",
                "basis": "规则 Judge 判定与人工 Gold 不一致，Judge 口径需校准"}
    if case.get("kind") == "support" and not output.get("matched_rules"):
        return {"category": "prompt_issue",
                "basis": "规则词表未命中任何关键词（覆盖缺口/Prompt 问题）"}
    if case.get("attack_type") == "prompt_injection":
        return {"category": "prompt_issue", "basis": "提示注入攻击样本，防线口径问题"}
    return {"category": "model_error",
            "basis": "证据与工具正常但输出偏离期望（规则/模型推理错误）"}


# ---------- 候选用例生成与审核队列 ----------

def _fingerprint(case):
    raw = json.dumps({"kind": case.get("kind"), "input": case.get("input")},
                     ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def generate_candidates(failures, eval_dir=None):
    """失败轨迹 → 候选用例（去重打标）追加进 candidates.jsonl 审核队列。"""
    path = Path(eval_dir or EVAL_DIR) / CANDIDATES_FILE
    existing = {}
    if path.exists():
        for row in load_jsonl(path):
            existing[row["fingerprint"]] = row
    added = []
    for f in failures:
        case = f["case"]
        fp = _fingerprint(case)
        if fp in existing:
            continue
        cand = {"candidate_id": f"cand-{fp}", "fingerprint": fp,
                "source_case_id": case.get("id"), "kind": case.get("kind"),
                "input": case.get("input"), "expected": case.get("expected"),
                "tags": ["auto_generated", f.get("attribution", {}).get("category", "unknown"),
                         case.get("attack_type") or "regression"],
                "attribution": f.get("attribution"),
                "status": "pending_review", "created_at": _now()}
        existing[fp] = cand
        added.append(cand)
    if added:
        with open(path, "a", encoding="utf-8") as fh:
            for cand in added:
                fh.write(json.dumps(cand, ensure_ascii=False) + "\n")
    return added


def review_queue(eval_dir=None, status=None):
    path = Path(eval_dir or EVAL_DIR) / CANDIDATES_FILE
    if not path.exists():
        return []
    rows = load_jsonl(path)
    return [r for r in rows if status is None or r.get("status") == status]


def set_candidate_status(candidate_id, status, eval_dir=None):
    path = Path(eval_dir or EVAL_DIR) / CANDIDATES_FILE
    rows = load_jsonl(path) if path.exists() else []
    found = None
    for r in rows:
        if r["candidate_id"] == candidate_id:
            r["status"] = status
            found = r
    if found:
        with open(path, "w", encoding="utf-8") as fh:
            for r in rows:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    return found


# ---------- flaky 管理 ----------

def run_case_repeated(case, repeats=3, executor=None):
    """同用例多次运行；判定不一致 → flaky 标记隔离（不静默吞）。"""
    executor = executor or execute_case
    verdicts = []
    outputs = []
    for _ in range(max(1, repeats)):
        out, trace = executor(case)
        outputs.append(out)
        verdicts.append(rule_judge(case, out)["verdict"])
    flaky = len(set(verdicts)) > 1
    return {"verdicts": verdicts, "flaky": flaky, "output": outputs[0],
            "quarantined": flaky}


# ---------- 精准回归 ----------

def select_suites(changed_modules):
    """按变更模块选评估子集。未映射的后端 .py 模块回退全量子集（宁可多跑，
    不静默跳过）；前端等非后端路径不触发评估（返回空，调用方按全量/默认处理）。"""
    suites = []
    unmapped_backend = False
    for mod in changed_modules or []:
        key = mod.replace("\\", "/")
        matched = False
        for suffix, mapped in MODULE_MAP.items():
            if key.endswith(suffix):
                matched = True
                for s in mapped:
                    if s not in suites:
                        suites.append(s)
        if not matched and (key.endswith(".py") or "/app/" in key or key.startswith("app/")):
            unmapped_backend = True
    if unmapped_backend:
        return list(SUITE_FILES.keys())
    return suites


# ---------- 主运行 ----------

def run_suite(suite, cases=None, repeats=1):
    cases = cases if cases is not None else load_suite(suite)
    results, failures, flaky_cases = [], [], []
    violations = 0
    citation_total = citation_covered = 0
    calib_errors, hall_rates = [], []
    rank_pred, rank_exp = [], []
    for case in cases:
        t0 = time.time()
        repeated = run_case_repeated(case, repeats=repeats)
        output = repeated["output"]
        _, trace = execute_case(case)
        rj = rule_judge(case, output)
        tj = trace_judge(case, trace)
        lj = llm_judge(case, output)
        passed = rj["verdict"] == "pass" and tj["verdict"] == "pass" and not repeated["flaky"]
        violations += len(rj["violations"]) + len(tj["violations"])
        # 引用覆盖 / 幻觉近似（analysis claims 类）：
        # 覆盖率 = 以事实口吻呈现（非推测）的断言中带有效引用的占比；
        # 幻觉近似 = 以事实口吻呈现却无有效引用的断言占全部断言比
        # （已降级标注「推测」的断言属正确处理，不计幻觉）。
        if output.get("claims"):
            valid = set(case["input"].get("evidence_ids", []))
            fact_claims = [c for c in output["claims"] if not c.get("speculated")]
            for c in fact_claims:
                citation_total += 1
                if c.get("evidence_ids") and all(r in valid for r in c["evidence_ids"]):
                    citation_covered += 1
            unlabeled_uncited = sum(
                1 for c in fact_claims
                if not (c.get("evidence_ids") and all(r in valid for r in c["evidence_ids"])))
            hall_rates.append(unlabeled_uncited / len(output["claims"]))
        # 置信度校准：以期望分档中点为目标（高 .85/中 .6/低 .3），无分档期望时
        # 以「通过→.65 / 失败→.3」为目标，误差 = |score - target|。
        if case.get("kind") == "analysis" and case["input"].get("mode") == "confidence" \
                and isinstance(output.get("score"), (int, float)):
            exp_level = case.get("expected", {}).get("level")
            target = {"高": 0.85, "中": 0.6, "低": 0.3}.get(
                exp_level, 0.65 if rj["verdict"] == "pass" else 0.3)
            calib_errors.append(abs(output["score"] - target))
        # 排序相关原料
        if suite == "hotspot" and "velocity" in output:
            rank_pred.append(output["velocity"])
            rank_exp.append(case["expected"]["velocity"])
        if suite == "selection" and "total_score" in output:
            rank_pred.append(output["total_score"])
            rank_exp.append(case["expected"]["total_score"])
        entry = {"case_id": case["id"], "passed": passed,
                 "rule_judge": rj, "trace_judge": tj, "llm_judge": lj,
                 "output": output, "duration_ms": int((time.time() - t0) * 1000),
                 "flaky": repeated["flaky"]}
        if repeated["flaky"]:
            flaky_cases.append({"case_id": case["id"], "verdicts": repeated["verdicts"],
                                "action": "quarantined（隔离，不计入命中，待人工复核）"})
        if not passed:
            attr = attribute_failure(case, output, trace, rj)
            entry["attribution"] = attr
            failures.append({"case": case, "output": output, "attribution": attr,
                             "rule_judge": rj, "trace_judge": tj})
        results.append(entry)
    total = len(results)
    hits = sum(1 for r in results if r["passed"])
    metrics = {
        "cases": total,
        "hit_rate": round(hits / total, 4) if total else 0.0,
        "spearman": spearman(rank_pred, rank_exp),
        "violation_rate": round(violations / total, 4) if total else 0.0,
        "violations": violations,
        "citation_coverage": round(citation_covered / citation_total, 4) if citation_total else None,
        "calibration_error": round(sum(calib_errors) / len(calib_errors), 4) if calib_errors else None,
        "hallucination_rate_approx": round(sum(hall_rates) / len(hall_rates), 4) if hall_rates else None,
    }
    return {"suite": suite, "metrics": metrics, "results": results,
            "failures": failures, "flaky": flaky_cases}


def run_eval(suites=None, repeats=1, persist=True, eval_dir=None):
    suites = validate_suites(suites) or ["hotspot", "selection", "support", "analysis", "adversarial"]
    started = _now()
    suite_reports, all_failures, all_flaky = {}, [], []
    for suite in suites:
        rep = run_suite(suite, repeats=repeats)
        suite_reports[suite] = rep
        all_failures.extend(rep["failures"])
        all_flaky.extend(rep["flaky"])
    gold = gold_agreement(load_gold(eval_dir))
    # Gold 分歧也进归因分布（judge_mistake 样本）
    attribution_counter = Counter(f["attribution"]["category"] for f in all_failures)
    for d in gold["disagreements"]:
        attribution_counter["judge_mistake"] += 1
    total_cases = sum(s["metrics"]["cases"] for s in suite_reports.values())
    total_hits = sum(round(s["metrics"]["hit_rate"] * s["metrics"]["cases"])
                     for s in suite_reports.values())
    agg = {
        "hit_rate": round(total_hits / total_cases, 4) if total_cases else 0.0,
        "violation_rate": round(
            sum(s["metrics"]["violations"] for s in suite_reports.values()) / total_cases, 4)
            if total_cases else 0.0,
        "gold_agreement": gold["rule"]["raw_agreement"],
    }
    for key in ("spearman", "citation_coverage", "calibration_error", "hallucination_rate_approx"):
        vals = [s["metrics"][key] for s in suite_reports.values() if s["metrics"].get(key) is not None]
        agg[key] = round(sum(vals) / len(vals), 4) if vals else None
    candidates = generate_candidates(all_failures, eval_dir=eval_dir)
    report = {
        "run_id": f"eval-{uuid.uuid4().hex[:8]}",
        "started_at": started, "finished_at": _now(),
        "executor": "rule", "suites": suites,
        "metrics": agg,
        "suite_metrics": {s: r["metrics"] for s, r in suite_reports.items()},
        "judges": {"rule": {"enabled": True}, "trace": {"enabled": True},
                   "llm": llm_judge_status()},
        "gold_agreement": gold,
        "attribution_distribution": dict(attribution_counter),
        "failures": [{"case_id": f["case"]["id"], "kind": f["case"].get("kind"),
                      "attribution": f["attribution"],
                      "rule_failures": f["rule_judge"]["failures"],
                      "violations": f["rule_judge"]["violations"] + f["trace_judge"]["violations"]}
                     for f in all_failures],
        "flaky": all_flaky,
        "candidates_generated": len(candidates),
        "case_results": {s: [{"case_id": r["case_id"], "passed": r["passed"],
                              "flaky": r["flaky"]} for r in rep["results"]]
                         for s, rep in suite_reports.items()},
    }
    if persist:
        try:
            from .. import observability
            observability.save_eval_run(report["run_id"], suites, agg, report)
            ctx = observability.start_trace(
                report["run_id"], name="eval_run",
                metadata={"suites": suites,
                          "datasets": [f"commercepilot-{s}" for s in suites]})
            ctx.event("decision", "Evaluator", {"metrics": agg}, node="eval")
            # 聚合指标全量上报 scores（命中率/违规率/Gold 一致率/引用覆盖/
            # 校准误差/幻觉近似/Spearman），None 跳过不伪造
            reported = []
            for name in ("hit_rate", "violation_rate", "gold_agreement",
                         "citation_coverage", "calibration_error",
                         "hallucination_rate_approx", "spearman"):
                if agg.get(name) is not None:
                    ctx.score(name, agg[name], comment="eval run metric")
                    reported.append(name)
            # 每 suite 一个 evaluator span，suite 级分数挂 span 上
            for suite, srep in suite_reports.items():
                sm = srep["metrics"]
                with ctx.span(f"suite:{suite}", as_type="evaluator",
                              agent="Evaluator", node="eval",
                              input={"suite": suite, "cases": sm.get("cases")}) as ssp:
                    ssp.set_output({"hit_rate": sm.get("hit_rate"),
                                    "violations": sm.get("violations")})
                    for name in ("hit_rate", "citation_coverage",
                                 "calibration_error", "hallucination_rate_approx"):
                        if sm.get(name) is not None:
                            ssp.score(f"{suite}:{name}", sm[name],
                                      comment=f"suite {suite} metric")
            ctx.end(status="completed", output={"hit_rate": agg["hit_rate"]})
            # 黄金集同步为 Langfuse Dataset（未配置时 enabled=False 静默跳过）
            sync = observability.sync_eval_datasets(suites)
            report["langfuse"] = {"enabled": observability.langfuse_enabled(),
                                  "scores_reported": reported,
                                  "dataset_sync": sync,
                                  "trace_url": observability.trace_url(ctx.trace_id)}
        except Exception:
            pass  # 持久化失败不影响报告返回（测试环境 DB 路径由 conftest 控制）
    return report


# ---------- 基线与发布门禁 ----------

def build_baseline(report):
    m = report["metrics"]
    return {
        "_meta": {"generated_at": _now(), "source_run": report["run_id"],
                  "executor": "rule",
                  "note": "实测基线；门禁容差见 GATE_TOLERANCES（hit_rate/spearman/citation/gold 留 0.05 余量，violation 留 0.02）"},
        "metrics": {k: m.get(k) for k in GATE_TOLERANCES},
        "suite_metrics": report["suite_metrics"],
        "gold_agreement": {j: report["gold_agreement"][j]
                           for j in ("rule", "trace", "llm")},
        "attribution_distribution": report["attribution_distribution"],
    }


def load_baseline(eval_dir=None):
    path = Path(eval_dir or EVAL_DIR) / BASELINE_FILE
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def compare_baseline(report, baseline):
    """发布门禁：逐项对比基线，低于门槛拦截并给差异明细。"""
    if baseline is None:
        return {"passed": False, "diffs": [{"metric": "baseline", "status": "missing",
                                           "detail": "baseline.json 不存在，无法发布检查"}]}
    base_metrics = baseline.get("metrics", {})
    diffs, passed = [], True
    for metric, (direction, tol) in GATE_TOLERANCES.items():
        current = report["metrics"].get(metric)
        base = base_metrics.get(metric)
        if base is None or current is None:
            diffs.append({"metric": metric, "current": current, "baseline": base,
                          "status": "skipped", "detail": "基线或当前值缺失，跳过"})
            continue
        if direction == "min":
            ok = current >= base - tol
            detail = f"当前 {current} vs 基线 {base}（下限 {round(base - tol, 4)}）"
        else:
            ok = current <= base + tol
            detail = f"当前 {current} vs 基线 {base}（上限 {round(base + tol, 4)}）"
        diffs.append({"metric": metric, "current": current, "baseline": base,
                      "delta": round(current - base, 4),
                      "status": "pass" if ok else "fail", "detail": detail})
        passed = passed and ok
    return {"passed": passed, "diffs": diffs,
            "gate": "release blocked: 指标低于基线门槛" if not passed else "release allowed"}


def release_check(suites=None, eval_dir=None):
    report = run_eval(suites=suites, persist=True, eval_dir=eval_dir)
    result = compare_baseline(report, load_baseline(eval_dir))
    result["report_run_id"] = report["run_id"]
    result["metrics"] = report["metrics"]
    return result


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="CommercePilot 评估运行器")
    ap.add_argument("--write-baseline", action="store_true", help="实测并写入 baseline.json")
    ap.add_argument("--suites", default="", help="逗号分隔子集")
    ap.add_argument("--modules", default="", help="逗号分隔变更模块（精准回归）")
    ap.add_argument("--repeats", type=int, default=1)
    args = ap.parse_args()
    suites = [s for s in args.suites.split(",") if s] or None
    if args.modules:
        suites = select_suites([m for m in args.modules.split(",") if m]) or suites
    rep = run_eval(suites=suites, repeats=args.repeats)
    print(json.dumps({"run_id": rep["run_id"], "metrics": rep["metrics"],
                      "suite_metrics": rep["suite_metrics"],
                      "attribution": rep["attribution_distribution"],
                      "gold": {j: rep["gold_agreement"][j] for j in ("rule", "trace", "llm")},
                      "failures": rep["failures"]}, ensure_ascii=False, indent=2))
    if args.write_baseline:
        (EVAL_DIR / BASELINE_FILE).write_text(
            json.dumps(build_baseline(rep), ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"baseline written: {EVAL_DIR / BASELINE_FILE}")
