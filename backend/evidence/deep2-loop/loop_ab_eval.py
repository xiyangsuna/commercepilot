"""deep2-loop A/B 评测：自主循环 vs 固定六阶段链（同黄金集）。

三部分：
1. 黄金集双臂（A 线 chain_golden 只读引用，读取时样本数写入结果）：
   - 固定链臂：run_critic+synthesize 全量证据（与 chain_eval 同口径）。
   - 循环臂：LoopEngine 增量取证（黄金证据分片工具），反思决定轮次，
     结论过同一 run_critic+synthesize 门禁。
   指标：命中率（correct）、拦截率/误杀率、校准 ECE（原始/校准分）、
   延迟、成本；循环指标：平均步数、证据增量曲线、预算内完成率、
   Critic 拦截率。
2. 端到端子集：假源 multi/single/stale/needs_key，start_chain vs
   循环深度分析（真跑取证工具），比判定/延迟/工具调用数。
3. 桥接 LLM 子集（--bridge 时运行）：MUSE_BRIDGE=1 真跑 LLM 规划
   循环 1 例，记录步数/延迟/成本计量（桥接 token 计量如实报告）。

运行：cd backend && ../.venv/bin/python evidence/deep2-loop/loop_ab_eval.py
输出：evidence/deep2-loop/loop_ab_results.json
"""
import json
import os
import statistics
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(BACKEND))
EVIDENCE_DIR = BACKEND / "evidence" / "deep2-loop"


def setup_env(bridge=False):
    tmp = tempfile.mkdtemp(prefix="deep2-loop-ab-")
    os.environ["COMMERCEPILOT_DB_PATH"] = str(Path(tmp) / "eval.db")
    os.environ["SHOPME_OFFLINE"] = "1"
    for k in ("OPENAI_API_KEY", "DEEPSEEK_API_KEY", "DASHSCOPE_API_KEY",
              "LLM_API_KEY", "SHOPME_API_KEY"):
        os.environ.pop(k, None)
    if bridge:
        os.environ["MUSE_BRIDGE"] = "1"
    else:
        os.environ.pop("MUSE_BRIDGE", None)
    # deep2-perf 已知自死锁绕过（B 线待修，见 loop-ab-report 遗留问题）
    from app.services import perf_cache
    perf_cache.invalidate_table_set = lambda: None
    from app import db
    db.init_db()
    from app.services.knowledge import load_seed_playbooks
    load_seed_playbooks()
    from app.services import merchant_config
    merchant_config.upsert_config(
        platform="taobao", category="车载收纳", purchase_cost_cny=30.0,
        shipping_cny=6.0, platform_fee_rate=0.05, ad_rate=0.08,
        return_rate=0.08, return_loss_rate=0.5, source="manual")
    return tmp


def _correct(case, verdict):
    blocked = verdict == "insufficient_evidence"
    if case["expect"] == "block":
        return blocked
    return (not blocked) and (case["expect_verdict"] is None
                              or verdict == case["expect_verdict"])


# --------------------------------------------------------------- 黄金集双臂
def run_fixed_arm(cases):
    from app.agents.analysis_chain import run_critic, synthesize
    rows = []
    for case in cases:
        ctx, evidence, findings, critic_done = case["builder"]()
        t0 = time.perf_counter()
        critic = run_critic(ctx, evidence, findings)
        concl = synthesize(ctx, evidence, findings, critic,
                           critic_completed=critic_done)
        latency_ms = (time.perf_counter() - t0) * 1000
        rows.append({"id": case["id"], "expect": case["expect"],
                     "verdict": concl["verdict"],
                     "blocked": concl["verdict"] == "insufficient_evidence",
                     "correct": _correct(case, concl["verdict"]),
                     "confidence_raw": concl["confidence"]["score"],
                     "confidence_calibrated": concl["confidence"].get("calibrated_score"),
                     "latency_ms": round(latency_ms, 2), "cost_cny": 0.0,
                     "evidence_count": len(evidence)})
    return rows


def _golden_tools(case_ctx, case_evidence):
    from app.agents.loop_engine import LoopTool, ToolOutcome

    def fetch_products(state, **_a):
        evs = [e for e in case_evidence if e["kind"] == "product"]
        return ToolOutcome(ok=True, evidence=evs,
                           ctx_updates={"candidate": case_ctx.get("candidate")},
                           summary=f"商品证据 {len(evs)} 条")

    def fetch_price(state, **_a):
        evs = [e for e in case_evidence if e["kind"] in ("price", "distribution")]
        return ToolOutcome(ok=True, evidence=evs, summary=f"价格证据 {len(evs)} 条")

    def fetch_playbook(state, **_a):
        evs = [e for e in case_evidence if e["kind"] == "playbook"]
        return ToolOutcome(ok=True, evidence=evs, summary=f"playbook {len(evs)} 条")

    def fetch_rest(state, **_a):
        used = {"product", "price", "distribution", "playbook"}
        evs = [e for e in case_evidence if e["kind"] not in used]
        return ToolOutcome(ok=True, evidence=evs, summary=f"其余证据 {len(evs)} 条")

    return [
        LoopTool("fetch_products", "取商品样本证据", ("product",), fetch_products),
        LoopTool("fetch_price_band", "取价格带证据", ("price",), fetch_price),
        LoopTool("fetch_playbook", "取知识库证据", ("playbook",), fetch_playbook),
        LoopTool("fetch_rest", "取其余证据", ("brand", "risk"), fetch_rest),
    ]


def _golden_conclude(case_ctx, case_findings, critic_done):
    from app.agents.analysis_chain import run_critic, synthesize

    def conclude(state):
        ev = state.evidence
        products = [e for e in ev if e["kind"] == "product"]
        priced = [e for e in products if (e.get("key_numbers") or {}).get("price_cny")]
        ctx = dict(case_ctx)
        ctx["priced_count"] = len(priced)
        ctx["product_count"] = len(products)
        ctx["platforms"] = sorted({e.get("platform") for e in products if e.get("platform")})
        ctx["distinct_shops"] = len({(e.get("key_numbers") or {}).get("shop")
                                      for e in products
                                      if (e.get("key_numbers") or {}).get("shop")}) \
            or case_ctx.get("distinct_shops", 0)
        sources = state.independent_sources()
        ctx["independent_sources"] = sources
        ctx["independent_source_count"] = len(sources)
        ctx["candidate"] = state.ctx.get("candidate", case_ctx.get("candidate"))
        critic = run_critic(ctx, ev, case_findings)
        concl = synthesize(ctx, ev, case_findings, critic,
                           critic_completed=critic_done)
        # 与真实循环结论路径同口径：findings 随结论承载（loop_engine
        # _conclude_analysis 同样 attach findings），供引用硬门校验断言引用
        concl["findings"] = case_findings
        gate = concl.get("gate") or {}
        return concl, gate, "completed" if gate.get("passed") else "blocked_by_critic"

    return conclude


def run_loop_arm(cases):
    from app.agents.loop_engine import (LoopConfig, RulePlanner,
                                        make_reflect_fn, run_loop_custom)
    rows = []
    for case in cases:
        ctx, evidence, findings, critic_done = case["builder"]()
        tools = _golden_tools(ctx, evidence)

        def extra_check(state, _tools, _ctx=ctx):
            blockers, notes = [], []
            priced = sum(1 for e in state.evidence
                         if e["kind"] == "product"
                         and (e.get("key_numbers") or {}).get("price_cny"))
            sources = len(state.independent_sources())
            notes.append(f"带价 {priced}，来源 {sources}")
            if sources < 2 and "fetch_playbook" not in state.tools_exhausted \
                    and "fetch_rest" not in state.tools_exhausted:
                blockers.append("独立来源不足，可补源")
            return blockers, "；".join(notes)

        reflect = make_reflect_fn(["product", "price", "playbook"], tools,
                                  extra_check=extra_check)
        t0 = time.perf_counter()
        run = run_loop_custom(
            tools, RulePlanner(tools, priority=["fetch_products", "fetch_price_band",
                                                "fetch_playbook", "fetch_rest"]),
            reflect, _golden_conclude(ctx, findings, critic_done),
            config=LoopConfig(mode="rule"), task_kind="analysis",
            question=f"黄金集 {case['id']}")
        latency_ms = (time.perf_counter() - t0) * 1000
        concl = run["conclusion"]
        rows.append({"id": case["id"], "expect": case["expect"],
                     "verdict": concl["verdict"],
                     "blocked": concl["verdict"] == "insufficient_evidence",
                     "correct": _correct(case, concl["verdict"]),
                     "confidence_raw": concl["confidence"]["score"],
                     "confidence_calibrated": concl["confidence"].get("calibrated_score"),
                     "latency_ms": round(latency_ms, 2),
                     "cost_cny": run["cost_cny"], "steps": run["steps"],
                     "stop_reason": run["stop_reason"],
                     "within_budget": run["stop_reason"] in ("sufficient", "planner_finish"),
                     "evidence_count": len(run["evidence"]),
                     "deltas": [r["evidence_delta"] for r in run["rounds"]],
                     "cumulative": [r["evidence_total"] for r in run["rounds"]]})
    return rows


def _confusion(rows):
    tp = sum(1 for r in rows if r["expect"] == "block" and r["blocked"])
    fn = sum(1 for r in rows if r["expect"] == "block" and not r["blocked"])
    fp = sum(1 for r in rows if r["expect"] != "block" and r["blocked"])
    tn = sum(1 for r in rows if r["expect"] != "block" and not r["blocked"])
    return {"TP": tp, "FN": fn, "FP": fp, "TN": tn,
            "intercept_rate": round(tp / (tp + fn), 4) if tp + fn else None,
            "false_kill_rate": round(fp / (fp + tn), 4) if fp + tn else None,
            "hit_rate": round(sum(1 for r in rows if r["correct"]) / len(rows), 4)}


BINS = [(0.0, 0.5), (0.5, 0.65), (0.65, 0.75), (0.75, 0.85), (0.85, 1.01)]


def _ece(rows, key):
    n = len(rows)
    ece = 0.0
    for lo, hi in BINS:
        sel = [r for r in rows if r[key] is not None and lo <= r[key] < hi]
        if not sel:
            continue
        mc = sum(r[key] for r in sel) / len(sel)
        acc = sum(1 for r in sel if r["correct"]) / len(sel)
        ece += len(sel) / n * abs(acc - mc)
    return round(ece, 4)


def _arm_summary(rows):
    return {"confusion": _confusion(rows),
            "ece_raw": _ece(rows, "confidence_raw"),
            "ece_calibrated": _ece(rows, "confidence_calibrated"),
            "latency_ms_mean": round(statistics.mean(r["latency_ms"] for r in rows), 2),
            "latency_ms_median": round(statistics.median(r["latency_ms"] for r in rows), 2),
            "cost_cny_total": round(sum(r["cost_cny"] for r in rows), 6)}


def _loop_metrics(rows):
    max_rounds = max(len(r["cumulative"]) for r in rows)
    curve = []
    for i in range(max_rounds):
        vals = [r["cumulative"][i] if i < len(r["cumulative"]) else r["cumulative"][-1]
                for r in rows]
        curve.append(round(statistics.mean(vals), 2))
    delta_curve = []
    for i in range(max_rounds):
        vals = [r["deltas"][i] if i < len(r["deltas"]) else 0 for r in rows]
        delta_curve.append(round(statistics.mean(vals), 2))
    return {"avg_steps": round(statistics.mean(r["steps"] for r in rows), 2),
            "steps_min": min(r["steps"] for r in rows),
            "steps_max": max(r["steps"] for r in rows),
            "within_budget_rate": round(
                sum(1 for r in rows if r["within_budget"]) / len(rows), 4),
            "critic_intercept_rate": round(
                sum(1 for r in rows if r["blocked"]) / len(rows), 4),
            "stop_reasons": {s: sum(1 for r in rows if r["stop_reason"] == s)
                             for s in sorted({r["stop_reason"] for r in rows})},
            "evidence_cumulative_curve": curve,
            "evidence_delta_curve": delta_curve}


# --------------------------------------------------------------- 端到端子集
def _fake_provider(mode):
    from app.sources.domestic_price import DomesticPriceProvider, ProviderUnavailable

    def mk(i, platform, fetched="2026-12-13T10:00:00+00:00"):
        prices = [99, 129, 159, 189, 229, 259, 299, 349]
        return {"product_id": f"p-{platform}-{i}", "title": f"车载收纳 大容量款{i}",
                "price_cny": float(prices[i % 8]), "currency": "CNY",
                "platform": platform, "url": f"https://example.com/{platform}/{i}",
                "sales": 100 * (i + 1), "shop": f"店铺{i % 6}",
                "fetched_at": fetched, "is_demo": False,
                "price_note": "终端零售价口径", "source": "fake"}

    class P(DomesticPriceProvider):
        name = "fake"
        supported_platforms = ["taobao", "tmall", "xhs"]

        def search(self, keyword, platform=None, limit=20):
            if mode == "needs_key":
                raise ProviderUnavailable("needs_key", "假源：需要 API Key")
            if platform == "1688":
                raise ProviderUnavailable("unsupported_platform", "假源不支持 1688")
            if mode == "multi":
                return [mk(i, "taobao" if i % 2 == 0 else "tmall") for i in range(24)]
            if mode == "stale":
                return [mk(i, platform or "taobao",
                           fetched="2026-06-01T10:00:00+00:00") for i in range(24)]
            return [mk(i, platform or "taobao") for i in range(24)]

        def detail(self, product_id=None, url=None, platform=None):
            it = mk(0, platform or "taobao")
            it.update({"description": "假详情", "skus": [], "reviews": [],
                       "reviews_available": False})
            return it

        def health(self):
            return {"status": "ok", "detail": "fake"}

    return P()


def run_e2e():
    from app.sources import domestic_price
    from app.agents.analysis_chain import start_chain
    from app.agents.loop_engine import LoopConfig, run_loop_task
    orig = domestic_price.PROVIDERS
    out = []
    try:
        for mode, expect in (("multi", "pass"), ("single", "pass_flag"),
                             ("stale", "block"), ("needs_key", "block")):
            domestic_price.PROVIDERS = [_fake_provider(mode)]
            t0 = time.perf_counter()
            chain = start_chain("车载收纳现在入场晚不晚", wait=True)
            chain_ms = (time.perf_counter() - t0) * 1000
            t0 = time.perf_counter()
            loop = run_loop_task("analysis",
                                 {"question": "车载收纳现在入场晚不晚",
                                  "market": "both", "budget_cny": 10000},
                                 config=LoopConfig(mode="rule"))
            loop_ms = (time.perf_counter() - t0) * 1000
            out.append({
                "mode": mode, "expect": expect,
                "chain": {"verdict": (chain["conclusion"] or {}).get("verdict"),
                          "latency_ms": round(chain_ms, 1),
                          "tool_calls": len(chain["tool_calls"]),
                          "evidence_count": len(chain["evidence"])},
                "loop": {"verdict": loop["conclusion"]["verdict"],
                         "status": loop["status"], "steps": loop["steps"],
                         "stop_reason": loop["stop_reason"],
                         "latency_ms": round(loop_ms, 1),
                         "tool_calls": loop["conclusion"]["loop"]["tool_calls"],
                         "evidence_count": len(loop["evidence"]),
                         "tools": [r["plan"]["tool_calls"][0] for r in loop["rounds"]]},
            })
    finally:
        domestic_price.PROVIDERS = orig
    return out


def run_bridge():
    """桥接 LLM 真跑 1 例（multi 假源）：记录步数/延迟/成本计量。"""
    from app.sources import domestic_price
    from app.agents.loop_engine import LoopConfig, run_loop_task
    orig = domestic_price.PROVIDERS
    try:
        domestic_price.PROVIDERS = [_fake_provider("multi")]
        t0 = time.perf_counter()
        run = run_loop_task("analysis",
                            {"question": "车载收纳现在入场晚不晚",
                             "market": "both", "budget_cny": 10000},
                            config=LoopConfig(mode="llm", max_steps=10))
        ms = (time.perf_counter() - t0) * 1000
        from app.agents.llm_client import cost_ledger
        ledger = cost_ledger(run["run_id"])
        return {"status": run["status"], "mode": run["mode"],
                "stop_reason": run["stop_reason"], "steps": run["steps"],
                "verdict": run["conclusion"]["verdict"],
                "latency_ms": round(ms, 1), "cost_cny": run["cost_cny"],
                "ledger_total": ledger["total"],
                "degraded": run["conclusion"]["loop"]["degraded"],
                "degrade_reason": run["conclusion"]["loop"]["degrade_reason"],
                "tools": [r["plan"]["tool_calls"] for r in run["rounds"]]}
    except Exception as e:
        return {"error": f"{type(e).__name__}: {str(e)[:300]}"}
    finally:
        domestic_price.PROVIDERS = orig


def main():
    bridge = "--bridge" in sys.argv
    setup_env(bridge=bridge)
    result = {"generated_at": datetime.now(timezone.utc).isoformat()}
    if bridge:
        result["bridge"] = run_bridge()
        out = EVIDENCE_DIR / "loop_bridge_result.json"
        out.write_text(json.dumps(result, ensure_ascii=False, indent=2),
                       encoding="utf-8")
        print(json.dumps(result["bridge"], ensure_ascii=False, indent=2))
        return result
    from app.eval.chain_golden import build_cases
    cases = build_cases()
    fixed = run_fixed_arm(cases)
    loop = run_loop_arm(cases)
    result.update({
        "executor": "rule（无 LLM key；黄金集双臂均规则口径，LLM 子集见 bridge 结果）",
        "golden_cases": len(cases),
        "golden_source": "backend/app/eval/chain_golden.py build_cases()（A 线，只读引用）",
        "fixed_arm": _arm_summary(fixed),
        "loop_arm": _arm_summary(loop),
        "loop_metrics": _loop_metrics(loop),
        "fixed_rows": fixed, "loop_rows": loop,
        "e2e": run_e2e(),
    })
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    (EVIDENCE_DIR / "loop_ab_results.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: result[k] for k in
                      ("golden_cases", "fixed_arm", "loop_arm", "loop_metrics")},
                     ensure_ascii=False, indent=2))
    for e in result["e2e"]:
        print("E2E", e["mode"], "chain", e["chain"]["verdict"],
              e["chain"]["latency_ms"], "ms tools", e["chain"]["tool_calls"],
              "| loop", e["loop"]["verdict"], e["loop"]["latency_ms"],
              "ms steps", e["loop"]["steps"], "tools", e["loop"]["tool_calls"])
    bad = [r["id"] for r in loop if not r["correct"]]
    print("loop incorrect cases:", bad)
    return result


if __name__ == "__main__":
    main()
