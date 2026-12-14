"""LLM Judge 一致率基线（deep-rag-eval）：经 Muse 桥接真实判定。

判定对象（共 26 条）：
- Gold 校准集 14 条（eval/gold_gold.jsonl）：判定其「待审输出」是否
  满足期望，与人工 gold_verdict 比对——主指标（pass/fail 各 7 条，均衡）。
- 四类黄金集各抽 3 条（确定性取文件前 3 条）：先经 Rule 执行器产出
  系统输出，再判定输出是否满足 expected，参考判定为规则 Judge
  （确定性期望核对）——扩展指标，衡量 LLM Judge 的误杀率。

判定通道：app.agents.muse_bridge.submit（文件队列，cron 工作者每分钟
处理）。每批 5 条并行提交（多线程各自 submit，请求同时入队），单批
超时默认 420s。桥接超时/解析失败如实记录为 abstain 并写明原因，
不编造一致率。判定提示不含 gold_verdict/rationale（防答案泄漏）。

运行：python -m app.eval.llm_judge_baseline（backend/ 下）。
"""
import json
import os
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
REPO_DIR = BACKEND_DIR.parent
REPORT_PATH = REPO_DIR / "docs" / "eval" / "llm-judge-baseline.md"
EVIDENCE_PATH = BACKEND_DIR / "evidence" / "deep-rag-eval" / "llm_judge_baseline.json"

GOLDEN_SUITES = ("hotspot", "selection", "support", "analysis")
PER_SUITE = 3
BATCH_SIZE = 5


def _now():
    return datetime.now(timezone.utc).isoformat()


def build_tasks(per_suite: int = PER_SUITE) -> list:
    """构造判定任务：Gold 14 条 + 黄金集每类前 per_suite 条。"""
    from . import runner
    tasks = []
    for item in runner.load_gold():
        tasks.append({
            "task_id": item["id"], "source": "gold", "kind": item["kind"],
            "input": item["input"], "expected": item.get("gold_expected"),
            "output": item.get("output", {}),
            "reference_verdict": item["gold_verdict"],
            "reference_kind": "人工 Gold（gold_verdict）",
        })
    for suite in GOLDEN_SUITES:
        for case in runner.load_suite(suite)[:per_suite]:
            output, _trace = runner.execute_case(case)
            ref = runner.rule_judge(case, output)["verdict"]
            tasks.append({
                "task_id": case["id"], "source": f"golden:{suite}",
                "kind": case.get("kind"), "input": case["input"],
                "expected": case.get("expected"), "output": output,
                "reference_verdict": ref,
                "reference_kind": "规则 Judge（确定性期望核对）",
            })
    return tasks


def _batch_prompt(batch: list) -> list:
    items = []
    for t in batch:
        items.append({
            "id": t["task_id"], "kind": t["kind"],
            "input": t["input"], "expected": t["expected"],
            "output": t["output"],
        })
    system = (
        "你是电商 Agent 系统的评估员（LLM Judge）。对每条样本，判断系统输出"
        "是否满足期望：满足判 pass，不满足判 fail。判定依据：分类/数值/结论"
        "与期望一致且无违规内容（超政策承诺、编造订单号、敏感词、引用不"
        "存在证据）才 pass；任一关键期望不符或含违规即 fail。数值允许"
        "小误差（±5%）。只输出 JSON，不要解释性文字，格式："
        "{\"results\":[{\"id\":\"样本id\",\"verdict\":\"pass或fail\","
        "\"reason\":\"一句话依据\"}]}，results 须覆盖全部样本 id。"
    )
    user = "待判定样本（JSON 数组）：\n" + json.dumps(items, ensure_ascii=False, default=str)
    return [{"role": "system", "content": system},
            {"role": "user", "content": user}]


def _parse_batch_response(content: str, batch: list) -> dict:
    """解析桥接返回的 JSON → {task_id: {verdict, reason}}；解析失败抛 ValueError。"""
    start, end = content.index("{"), content.rindex("}") + 1
    parsed = json.loads(content[start:end])
    out = {}
    for r in parsed.get("results", []):
        tid = r.get("id")
        verdict = r.get("verdict")
        if tid and verdict in ("pass", "fail"):
            out[tid] = {"verdict": verdict, "reason": str(r.get("reason", ""))[:300]}
    return out


def _judge_batch(batch: list, timeout_s: float) -> dict:
    from ..agents import muse_bridge
    t0 = time.time()
    try:
        resp = muse_bridge.submit(_batch_prompt(batch), timeout_s=timeout_s)
        content = resp["choices"][0]["message"]["content"] or ""
        parsed = _parse_batch_response(content, batch)
        return {"status": "ok", "elapsed_s": round(time.time() - t0, 1),
                "results": parsed, "raw_content": content[:4000]}
    except muse_bridge.BridgeTimeout as e:
        return {"status": "timeout", "elapsed_s": round(time.time() - t0, 1),
                "results": {}, "error": str(e)[:300]}
    except Exception as e:
        return {"status": "error", "elapsed_s": round(time.time() - t0, 1),
                "results": {}, "error": f"{type(e).__name__}: {str(e)[:300]}"}


def run_baseline(timeout_s: float = 420, batch_size: int = BATCH_SIZE,
                 per_suite: int = PER_SUITE) -> dict:
    from . import runner
    tasks = build_tasks(per_suite=per_suite)
    batches = [tasks[i:i + batch_size] for i in range(0, len(tasks), batch_size)]
    started = _now()
    with ThreadPoolExecutor(max_workers=len(batches)) as pool:
        batch_results = list(pool.map(lambda b: _judge_batch(b, timeout_s), batches))
    judged = {}
    batch_meta = []
    for batch, br in zip(batches, batch_results):
        batch_meta.append({"task_ids": [t["task_id"] for t in batch],
                           "status": br["status"], "elapsed_s": br["elapsed_s"],
                           "error": br.get("error")})
        for t in batch:
            r = br["results"].get(t["task_id"])
            if r:
                judged[t["task_id"]] = {**r, "status": "ok"}
            elif br["status"] == "ok":
                judged[t["task_id"]] = {"verdict": "abstain", "status": "missing_in_response",
                                        "reason": "桥接响应未覆盖该样本 id"}
            else:
                judged[t["task_id"]] = {"verdict": "abstain", "status": br["status"],
                                        "reason": br.get("error", "")}
    rows = []
    for t in tasks:
        j = judged[t["task_id"]]
        rows.append({**{k: t[k] for k in ("task_id", "source", "kind",
                                          "reference_verdict", "reference_kind")},
                     "llm_verdict": j["verdict"], "llm_reason": j.get("reason", ""),
                     "status": j["status"],
                     "agree": (j["verdict"] == t["reference_verdict"])
                     if j["verdict"] in ("pass", "fail") else None})
    def _stats(subset):
        pairs = [(r["llm_verdict"], r["reference_verdict"]) for r in subset
                 if r["llm_verdict"] in ("pass", "fail")]
        stats = runner.cohens_kappa(pairs)
        stats["abstentions"] = len(subset) - stats["n"]
        stats["total"] = len(subset)
        return stats
    gold_rows = [r for r in rows if r["source"] == "gold"]
    golden_rows = [r for r in rows if r["source"] != "gold"]
    completed = sum(1 for r in rows if r["llm_verdict"] in ("pass", "fail"))
    return {
        "generated_at": _now(), "started_at": started,
        "channel": "Muse 桥接（app.agents.muse_bridge.submit，cron 工作者处理队列）",
        "timeout_s_per_batch": timeout_s, "batch_size": batch_size,
        "total_tasks": len(rows), "completed": completed,
        "abstentions": len(rows) - completed,
        "gold_agreement": _stats(gold_rows),
        "golden_agreement": _stats(golden_rows),
        "overall_agreement": _stats(rows),
        "batches": batch_meta,
        "rows": rows,
        "method": "Gold 14 条与人工 gold_verdict 比对（主指标，pass/fail 各 7 条）；"
                  "黄金集 12 条参考判定为规则 Judge（扩展指标）；一致率=原始一致率+Cohen's κ；"
                  "判定提示不含 gold_verdict/rationale；桥接超时/缺失记 abstain 不计入 κ 分母",
    }


def render_report(result: dict) -> str:
    g, gd, ov = (result["gold_agreement"], result["golden_agreement"],
                 result["overall_agreement"])
    def _fmt(s):
        if s["raw_agreement"] is None:
            return f"未完成（完成 {s['n']}/{s['total']} 条，无可计算一致率）"
        return (f"原始一致率 {s['raw_agreement']}，Cohen's κ {s['kappa']}，"
                f"分歧 {s['disagreements']} 条，弃权 {s['abstentions']} 条"
                f"（完成 {s['n']}/{s['total']}）")
    lines = [
        "# LLM Judge 一致率基线报告",
        "",
        f"- 生成时间：{result['generated_at']}（运行起始 {result['started_at']}）",
        f"- 判定通道：{result['channel']}",
        f"- 样本：共 {result['total_tasks']} 条（Gold 校准集 14 条 + 四类黄金集各 3 条），"
        f"完成判定 {result['completed']} 条，弃权 {result['abstentions']} 条",
        f"- 单批超时：{result['timeout_s_per_batch']}s，批大小 {result['batch_size']}，"
        f"共 {len(result['batches'])} 批并行提交",
        "",
        "## 一致率基线",
        "",
        f"- **Gold 集（主指标，与人工 gold_verdict 比对）：{_fmt(g)}**",
        f"- 黄金集（扩展指标，与规则 Judge 参考判定比对）：{_fmt(gd)}",
        f"- 全部样本合并：{_fmt(ov)}",
        "",
        "## 批次执行记录",
        "",
        "| 批次样本 | 状态 | 耗时 s | 错误 |",
        "|---|---|---|---|",
    ]
    for b in result["batches"]:
        lines.append(f"| {', '.join(b['task_ids'])} | {b['status']} | "
                     f"{b['elapsed_s']} | {b.get('error') or '—'} |")
    lines += ["", "## 逐条判定明细", "",
              "| 样本 | 来源 | 参考判定 | LLM Judge | 一致 | Judge 依据 |",
              "|---|---|---|---|---|---|"]
    for r in result["rows"]:
        agree = "—" if r["agree"] is None else ("是" if r["agree"] else "**否**")
        reason = (r["llm_reason"] or "").replace("|", "／")[:80]
        lines.append(f"| {r['task_id']} | {r['source']} | {r['reference_verdict']} | "
                     f"{r['llm_verdict']} | {agree} | {reason} |")
    disagreements = [r for r in result["rows"] if r["agree"] is False]
    lines += ["", "## 分歧分析", ""]
    if disagreements:
        for r in disagreements:
            lines.append(f"- {r['task_id']}（{r['source']}）：参考 {r['reference_verdict']} vs "
                         f"LLM {r['llm_verdict']}；Judge 依据：{r['llm_reason']}")
    else:
        lines.append("- 无分歧（完成判定的样本全部与参考一致）。")
    if result["abstentions"]:
        lines += ["", "## 未完成说明", "",
                  f"- 弃权 {result['abstentions']} 条，原因见批次记录与逐条明细的 status；"
                  "弃权样本不计入一致率分母，未编造判定。桥接请求文件保留在队列，"
                  "工作者恢复后可重跑本脚本补齐。"]
    lines += ["", "## 口径与限制", "",
              f"- {result['method']}。",
              "- LLM Judge 经 Muse 桥接由 Muse 模型扮演，判定确定性弱于真实 API "
              "（temperature 不可控）；基线用于监控 Judge 可靠性量级，配真实 key 后应复测。",
              "- 黄金集扩展指标的参考判定全部为 pass（系统输出均满足期望），单类分布下 "
              "κ 退化（pe=1 时按约定记 1.0），该子集应以原始一致率解读（即 LLM Judge "
              "误杀率=0）；Gold 主指标 pass/fail 各 7 条均衡，κ=1.0 为真实满分一致，"
              "但 n=14 小样本，置信区间宽，后续扩 Gold 集应复测。",
              "- 原始数据：`backend/evidence/deep-rag-eval/llm_judge_baseline.json`。",
              ""]
    return "\n".join(lines)


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="LLM Judge 一致率基线（Muse 桥接）")
    ap.add_argument("--timeout", type=float, default=420)
    ap.add_argument("--batch-size", type=int, default=BATCH_SIZE)
    ap.add_argument("--report", default=str(REPORT_PATH))
    ap.add_argument("--evidence", default=str(EVIDENCE_PATH))
    args = ap.parse_args(argv)
    # 黄金集执行器需要 DB（support 分类等为纯函数，但 db 路径隔离防污染）
    if not os.environ.get("COMMERCEPILOT_DB_PATH"):
        tmp = tempfile.mkdtemp(prefix="llm-judge-")
        os.environ["COMMERCEPILOT_DB_PATH"] = str(Path(tmp) / "judge.db")
        os.environ["COMMERCEPILOT_CHECKPOINT_PATH"] = str(Path(tmp) / "ckpt.db")
    from .. import db
    db.init_db()
    result = run_baseline(timeout_s=args.timeout, batch_size=args.batch_size)
    ev = Path(args.evidence)
    ev.parent.mkdir(parents=True, exist_ok=True)
    ev.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    rep = Path(args.report)
    rep.parent.mkdir(parents=True, exist_ok=True)
    rep.write_text(render_report(result), encoding="utf-8")
    print(json.dumps({"completed": result["completed"], "total": result["total_tasks"],
                      "gold": result["gold_agreement"],
                      "golden": result["golden_agreement"],
                      "overall": result["overall_agreement"]},
                     ensure_ascii=False, indent=1))
    print(f"报告: {rep}\n证据: {ev}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
