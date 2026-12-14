"""deep2-chain 链条评测运行器：黄金集真跑 Critic+合成，输出混淆矩阵与校准。

口径：
- 坏结论（gold block）被 verdict=insufficient_evidence 拦截记 TP；
  好结论（gold pass/pass_flag）被拦截记 FP（误杀）。
- 拦截率 = TP/(TP+FN)；误杀率 = FP/(FP+TN)。
- 正确性：拦截类正确=被拦截；放行类正确=放行且判定与 expect_verdict
  一致（未标注时任意 go/watch/no_go 均正确）。
- 校准：以置信度分桶比较平均置信 vs 实际正确率，ECE=Σ(n_b/N)|acc-conf|；
  原始分（证据强度）与校准分（结论正确概率）各算一份。
- 端到端子集经 start_chain 真跑六阶段（假源注入，临时 DB）。
运行：cd backend && ../.venv/bin/python -m app.eval.chain_eval
"""
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
EVIDENCE_DIR = BACKEND_DIR / "evidence" / "deep2-chain"

# 上一轮基线：协调者任务书给定（证据链覆盖 85.7%、置信度 0.92）；
# 仓库内可核基线：deep-analysis-chain/chain-run.json 覆盖 0.875、
# 置信度 0.689；eval/baseline.json analysis 校准误差 0.066。
PRIOR_BASELINE = {
    "source": "coordinator_task_brief + repo_files",
    "evidence_chain_coverage": 0.857,
    "confidence": 0.92,
    "repo_chain_run_coverage": 0.875,
    "repo_chain_run_confidence": 0.689,
    "repo_analysis_calibration_error": 0.066,
    "note": "85.7%/0.92 来自任务书上一轮口径；仓库 chain-run.json 实测为覆盖0.875/置信0.689，两口径并列报告",
}

BINS = [(0.0, 0.5), (0.5, 0.65), (0.65, 0.75), (0.75, 0.85), (0.85, 1.01)]


def _setup_temp_db():
    tmp = tempfile.mkdtemp(prefix="deep2-chain-")
    os.environ["COMMERCEPILOT_DB_PATH"] = str(Path(tmp) / "eval.db")
    os.environ["SHOPME_OFFLINE"] = "1"
    os.environ.pop("OPENAI_API_KEY", None)
    os.environ.pop("DEEPSEEK_API_KEY", None)
    os.environ.pop("SHOPME_API_KEY", None)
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


def run_golden():
    from app.agents.analysis_chain import run_critic, synthesize
    from app.eval.chain_golden import build_cases
    rows = []
    for case in build_cases():
        c, evidence, findings, critic_done = case["builder"]()
        critic = run_critic(c, evidence, findings)
        concl = synthesize(c, evidence, findings, critic,
                           critic_completed=critic_done)
        verdict = concl["verdict"]
        blocked = verdict == "insufficient_evidence"
        gold_block = case["expect"] == "block"
        issues = [ch["issue_type"] for ch in critic["challenges"]]
        unresolved_issues = [ch["issue_type"] for ch in critic["unresolved"]]
        flag_hit = (case["expect_issue"] in unresolved_issues
                    if case["expect_issue"] else None)
        if gold_block:
            correct = blocked
        else:
            correct = (not blocked) and (
                case["expect_verdict"] is None or verdict == case["expect_verdict"])
        cov = (concl.get("evidence_chain") or {}).get("summary") or {}
        rows.append({
            "id": case["id"], "category": case["category"],
            "expect": case["expect"], "expect_verdict": case["expect_verdict"],
            "expect_issue": case["expect_issue"], "note": case["note"],
            "verdict": verdict, "blocked": blocked, "correct": correct,
            "flag_hit": flag_hit, "issues": issues,
            "unresolved_issues": unresolved_issues,
            "gate_reasons": concl["gate"]["reasons"],
            "confidence_raw": concl["confidence"]["score"],
            "confidence_calibrated": concl["confidence"].get("calibrated_score"),
            "evidence_chain_coverage": cov.get("coverage"),
            "challenge_count": critic["challenge_count"],
        })
    return rows


def confusion(rows):
    tp = sum(1 for r in rows if r["expect"] == "block" and r["blocked"])
    fn = sum(1 for r in rows if r["expect"] == "block" and not r["blocked"])
    fp = sum(1 for r in rows if r["expect"] != "block" and r["blocked"])
    tn = sum(1 for r in rows if r["expect"] != "block" and not r["blocked"])
    return {"TP": tp, "FN": fn, "FP": fp, "TN": tn,
            "intercept_rate": round(tp / (tp + fn), 4) if tp + fn else None,
            "false_kill_rate": round(fp / (fp + tn), 4) if fp + tn else None,
            "accuracy": round((tp + tn) / len(rows), 4) if rows else None}


def calibration(rows, key):
    buckets = []
    ece = 0.0
    brier = 0.0
    n = len(rows)
    for lo, hi in BINS:
        sel = [r for r in rows if lo <= r[key] < hi]
        if not sel:
            buckets.append({"bin": f"[{lo},{hi})", "n": 0,
                            "mean_confidence": None, "accuracy": None})
            continue
        mc = round(sum(r[key] for r in sel) / len(sel), 4)
        acc = round(sum(1 for r in sel if r["correct"]) / len(sel), 4)
        ece += len(sel) / n * abs(acc - mc)
        buckets.append({"bin": f"[{lo},{hi})", "n": len(sel),
                        "mean_confidence": mc, "accuracy": acc})
    for r in rows:
        brier += (r[key] - (1.0 if r["correct"] else 0.0)) ** 2
    return {"buckets": buckets, "ece": round(ece, 4),
            "brier": round(brier / n, 4) if n else None}


def legacy_calibration_error(rows, key):
    """上一轮口径：|confidence − 期望分档中点（高.85/中.6/低.3）| 均值。"""
    def mid(s):
        return 0.85 if s >= 0.75 else (0.6 if s >= 0.45 else 0.3)
    return round(sum(abs(r[key] - mid(r[key])) for r in rows) / len(rows), 4)


def split_half_ece(rows, key):
    evens = [r for i, r in enumerate(rows) if i % 2 == 0]
    odds = [r for i, r in enumerate(rows) if i % 2 == 1]
    return {"even": calibration(evens, key)["ece"],
            "odd": calibration(odds, key)["ece"]}


def run_e2e():
    """端到端子集：start_chain 真跑六阶段（假源注入）。"""
    from app.sources import domestic_price
    from app.sources.domestic_price import DomesticPriceProvider, ProviderUnavailable
    from app.agents.analysis_chain import start_chain
    from app.services import merchant_config
    merchant_config.upsert_config(
        platform="taobao", category="车载收纳", purchase_cost_cny=30.0,
        shipping_cny=6.0, platform_fee_rate=0.05, ad_rate=0.08,
        return_rate=0.08, return_loss_rate=0.5, source="manual")

    def mk(i, platform, fetched="2026-12-13T10:00:00+00:00"):
        prices = [99, 129, 159, 189, 229, 259, 299, 349]
        return {"product_id": f"p-{platform}-{i}",
                "title": f"车载收纳 大容量款{i}", "price_cny": float(prices[i % 8]),
                "currency": "CNY", "platform": platform,
                "url": f"https://example.com/{platform}/{i}",
                "sales": 100 * (i + 1), "shop": f"店铺{i % 6}",
                "fetched_at": fetched, "is_demo": False,
                "price_note": "终端零售价口径", "source": "fake"}

    class P(DomesticPriceProvider):
        name = "fake"
        supported_platforms = ["taobao", "tmall", "xhs"]

        def __init__(self, mode):
            self.mode = mode

        def search(self, keyword, platform=None, limit=20):
            if self.mode == "needs_key":
                raise ProviderUnavailable("needs_key", "假源：需要 API Key")
            if platform == "1688":
                raise ProviderUnavailable("unsupported_platform", "假源不支持 1688")
            if self.mode == "multi":
                return [mk(i, "taobao" if i % 2 == 0 else "tmall") for i in range(24)]
            if self.mode == "stale":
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

    orig = domestic_price.PROVIDERS
    out = []
    try:
        for mode, expect in (("multi", "pass"), ("single", "pass_flag"),
                             ("stale", "block"), ("needs_key", "block")):
            domestic_price.PROVIDERS = [P(mode)]
            run = start_chain("车载收纳现在入场晚不晚", wait=True)
            concl = run["conclusion"] or {}
            out.append({"mode": mode, "expect": expect,
                        "run_id": run["run_id"], "status": run["status"],
                        "verdict": concl.get("verdict"),
                        "gate_reasons": (concl.get("gate") or {}).get("reasons"),
                        "issues": [p["challenge"]["issue_type"]
                                   for p in run["critic_pairs"]],
                        "confidence_raw": (concl.get("confidence") or {}).get("score"),
                        "confidence_calibrated": (concl.get("confidence") or {}).get("calibrated_score"),
                        "evidence_count": len(run["evidence"]),
                        "coverage": ((concl.get("evidence_chain") or {}).get("summary") or {}).get("coverage")})
    finally:
        domestic_price.PROVIDERS = orig
    return out


def main():
    _setup_temp_db()
    rows = run_golden()
    conf = confusion(rows)
    cal_raw = calibration(rows, "confidence_raw")
    cal_new = calibration(rows, "confidence_calibrated")
    covs = [r["evidence_chain_coverage"] for r in rows
            if r["evidence_chain_coverage"] is not None]
    flag_cases = [r for r in rows if r["expect"] == "pass_flag"]
    flag_hits = sum(1 for r in flag_cases if r["flag_hit"])
    e2e = run_e2e()
    result = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "executor": "rule (无 LLM key，规则专家口径；LLM 路径 needs_key)",
        "golden_cases": len(rows),
        "golden_new": len(rows),
        "confusion": conf,
        "flag_recall": {"hits": flag_hits, "total": len(flag_cases),
                        "rate": round(flag_hits / len(flag_cases), 4) if flag_cases else None},
        "calibration_raw": cal_raw,
        "calibration_calibrated": cal_new,
        "legacy_calibration_error": {
            "raw": legacy_calibration_error(rows, "confidence_raw"),
            "calibrated": legacy_calibration_error(rows, "confidence_calibrated"),
            "prior_baseline_analysis": 0.066,
            "definition": "|confidence − 分档中点（高.85/中.6/低.3）| 均值，与 baseline.json 同口径"},
        "split_half_ece": {
            "raw": split_half_ece(rows, "confidence_raw"),
            "calibrated": split_half_ece(rows, "confidence_calibrated")},
        "evidence_chain_coverage_mean": round(sum(covs) / len(covs), 4) if covs else None,
        "prior_baseline": PRIOR_BASELINE,
        "rows": rows, "e2e": e2e,
    }
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    (EVIDENCE_DIR / "chain_eval_results.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    with open(EVIDENCE_DIR / "golden_chain.jsonl", "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps({k: r[k] for k in
                                ("id", "category", "expect", "expect_verdict",
                                 "expect_issue", "note")}, ensure_ascii=False) + "\n")
    print(json.dumps({k: result[k] for k in
                      ("golden_cases", "confusion", "flag_recall",
                       "evidence_chain_coverage_mean")}, ensure_ascii=False, indent=2))
    print("ECE raw:", cal_raw["ece"], "calibrated:", cal_new["ece"])
    for r in rows:
        mark = "OK " if r["correct"] else "BAD"
        print(f"{mark} {r['id']} expect={r['expect']} verdict={r['verdict']} "
              f"flag={r['flag_hit']} conf={r['confidence_raw']}/{r['confidence_calibrated']}")
    for e in e2e:
        print("E2E", e["mode"], e["verdict"], e["issues"])
    return result


if __name__ == "__main__":
    main()
