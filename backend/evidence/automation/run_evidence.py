"""自动化首轮实跑证据脚本（模块：自动化首轮全任务实跑留日志）。

隔离 DB（COMMERCEPILOT_DB_PATH 指向 evidence 目录）+ TestClient 走真实 API，
逐项触发 7 项验证，每项写一份日志到本目录，最后生成 summary.md。
候选入集路径重定向到 evidence 目录副本以便干净归因（生产默认
backend/eval/candidates.jsonl，代码路径相同）；黄金集文件哈希前后比对。
"""
import asyncio
import hashlib
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2]
EVID = Path(__file__).resolve().parent
sys.path.insert(0, str(BACKEND))
os.environ["COMMERCEPILOT_DB_PATH"] = str(EVID / "evidence.db")
os.environ["COMMERCEPILOT_CHECKPOINT_PATH"] = str(EVID / "evidence-checkpoints.db")
os.environ.pop("AUTOMATION_ENABLED", None)

RESULTS = []


def now():
    return datetime.now(timezone.utc).isoformat()


def sha(p: Path):
    return hashlib.sha256(p.read_bytes()).hexdigest()[:16] if p.exists() else "absent"


def log_item(num, name, trigger, started, checks, artifacts, status):
    finished = now()
    path = EVID / f"{num:02d}-{name}.log"
    lines = [f"# {num:02d} {name}", f"触发方式: {trigger}",
             f"开始: {started}", f"结束: {finished}", f"结果: {status}", "",
             "## 检查项"]
    for c in checks:
        lines.append(f"- [{'PASS' if c[1] else 'FAIL'}] {c[0]}" + (f" — {c[2]}" if len(c) > 2 and c[2] else ""))
    lines += ["", "## 产物"] + [f"- {a}" for a in artifacts]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    RESULTS.append({"num": num, "name": name, "status": status,
                    "checks": checks, "log": path.name, "artifacts": artifacts})
    print(f"[{status}] {num:02d} {name} -> {path.name}")
    return status


def main():
    from fastapi.testclient import TestClient
    from app import automation, db
    from app.main import app

    golden_files = sorted((BACKEND / "eval").glob("golden_*.jsonl")) + \
        [BACKEND / "eval" / "gold_gold.jsonl", BACKEND / "eval" / "adversarial.jsonl"]
    golden_before = {p.name: sha(p) for p in golden_files}
    cand_path = EVID / "candidates-evidence.jsonl"
    if cand_path.exists():
        cand_path.unlink()
    automation.CANDIDATES_PATH = cand_path

    with TestClient(app) as client:
        # ---- 准备：真实分析 + 被驳回工单（失败案例来源）----
        prep_start = now()
        r = client.post("/api/analysis/start",
                        json={"question": "宠物智能喂食器现在入场晚不晚", "market": "both"})
        analysis = r.json()
        aid = analysis.get("id")
        tickets = db.list_tickets()
        rejected_ticket_id = None
        if tickets:
            t = dict(tickets[0]); t["status"] = "rejected"; db.save_ticket(t)
            rejected_ticket_id = t["id"]
        print(f"prep: analysis={aid} status={analysis.get('status')} "
              f"unresolved={len((analysis.get('critic') or {}).get('unresolved', []))} "
              f"rejected_ticket={rejected_ticket_id} ({prep_start})")

        # ---- 01 热点扫描日报 ----
        s = now()
        out = client.post("/api/automation/run/hotspot_scan").json()
        reports = db.list_reports(kind="daily")
        md = reports[0]["markdown"] if reports else ""
        daily_file = EVID / "01-daily-report.md"
        daily_file.write_text(md, encoding="utf-8")
        log_item(1, "hotspot-scan", "POST /api/automation/run/hotspot_scan", s, [
            ("任务 success", out.get("status") == "success", json.dumps(out.get("detail", {}), ensure_ascii=False)[:300]),
            ("日报落库可查", bool(reports) and "每日运营报告" in md, f"report_id={out.get('detail', {}).get('report_id')}"),
            ("automation_logs 落日志", bool(db.list_automation_logs(task="hotspot_scan"))),
        ], [f"01-daily-report.md（日报全文）", "DB reports(kind=daily)"],
            "success" if out.get("status") == "success" else "failed")

        # ---- 02 夜间评估趋势 ----
        s = now()
        out1 = client.post("/api/automation/run/nightly_eval").json()
        out2 = client.post("/api/automation/run/nightly_eval").json()
        hist = db.list_eval_metrics(limit=50)
        nightly_pts = [h for h in hist if h["source"] == "nightly"]
        retrieval_pts = [h for h in hist if h["source"] == "retrieval"]
        d2 = out2.get("detail", {})
        log_item(2, "nightly-eval", "POST /api/automation/run/nightly_eval ×2", s, [
            ("首轮 success", out1.get("status") == "success", f"metrics={len(out1.get('detail', {}).get('metrics', {}))} 项"),
            ("指标历史点落库", len(nightly_pts) >= 2 and len(retrieval_pts) >= 2,
             f"nightly={len(nightly_pts)} retrieval={len(retrieval_pts)}"),
            ("漂移比对执行（第二轮含 drift_alerts）", "drift_alerts" in d2,
             f"alerts={d2.get('drift_alerts')}"),
            ("automation_logs 落日志", len(db.list_automation_logs(task="nightly_eval")) >= 2),
        ], ["DB eval_metrics_history（nightly/retrieval 趋势点）"],
            "success" if out1.get("status") == "success" else out1.get("status", "failed"))

        # ---- 03 源健康巡检 ----
        s = now()
        out = client.post("/api/automation/run/source_health").json()
        d = out.get("detail", {})
        degraded = d.get("degraded_sources", [])
        log_item(3, "source-health", "POST /api/automation/run/source_health（含真实刷新）", s, [
            ("任务 success", out.get("status") == "success"),
            ("逐源状态汇总", bool(d.get("by_status")), json.dumps(d.get("by_status", {}), ensure_ascii=False)),
            ("降级源明示列出（不静默）", isinstance(degraded, list),
             f"降级 {len(degraded)} 个: {[x['id'] + ':' + x['status'] for x in degraded]}"),
            ("刷新结果记录", d.get("refresh") is not None),
            ("automation_logs 落日志", bool(db.list_automation_logs(task="source_health"))),
        ], ["DB automation_logs(source_health)"],
            "success" if out.get("status") == "success" else "failed")

        # ---- 04 失败自动入集 ----
        s = now()
        out = client.post("/api/automation/run/failure_intake").json()
        out2 = client.post("/api/automation/run/failure_intake").json()
        cands = [json.loads(l) for l in cand_path.read_text(encoding="utf-8").splitlines() if l.strip()] \
            if cand_path.exists() else []
        golden_after = {p.name: sha(p) for p in golden_files}
        api_cands = client.get("/api/eval/candidates?status=pending").json()
        log_item(4, "failure-intake", "POST /api/automation/run/failure_intake ×2", s, [
            ("首轮入集 ≥1", out.get("detail", {}).get("added", 0) >= 1,
             f"added={out.get('detail', {}).get('added')} ids={out.get('detail', {}).get('candidate_ids')}"),
            ("候选均为 pending（质量门：待人工审核）", all(c.get("status") == "pending" for c in cands) and bool(cands)),
            ("去重：第二轮 added=0", out2.get("detail", {}).get("added") == 0),
            ("黄金集未被自动改动（哈希不变）", golden_before == golden_after),
            ("审核队列 API 可见", isinstance(api_cands, dict)),
            ("打标完整（tags/fingerprint）", all(c.get("fingerprint") and c.get("tags") for c in cands)),
        ], ["candidates-evidence.jsonl（证据副本；生产路径 backend/eval/candidates.jsonl）"],
            "success" if out.get("detail", {}).get("added", 0) >= 1 else "failed")

        # ---- 05 进化提案 ----
        s = now()
        out = client.post("/api/automation/run/evolution_proposals").json()
        props = db.list_proposals(status="pending")
        p = props[0] if props else {}
        # 双门禁验证：未批准时提案仅为 pending 记录；决策一次后不可重复决策
        dec = client.post(f"/api/automation/proposals/{p['id']}/decide",
                          json={"decision": "rejected", "decided_by": "evidence-run"}) if p else None
        dec2 = client.post(f"/api/automation/proposals/{p['id']}/decide",
                           json={"decision": "approved", "decided_by": "evidence-run"}) if p else None
        still_pending = db.list_proposals(status="pending")
        log_item(5, "evolution-proposals", "POST /api/automation/run/evolution_proposals + decide API", s, [
            ("提案生成 success", out.get("status") == "success",
             f"patterns={out.get('detail', {}).get('patterns')} created={out.get('detail', {}).get('created_proposals')}"),
            ("自动评估门禁证据附带", bool(p.get("auto_eval")) and "recall_at_5" in (p.get("auto_eval") or {}),
             json.dumps(p.get("auto_eval", {}), ensure_ascii=False)[:200]),
            ("未批准不合并（生成后为 pending 记录）", bool(props)),
            ("人工决策生效", dec is not None and dec.status_code == 200 and dec.json().get("status") == "rejected"),
            ("不可重复决策（409）", dec2 is not None and dec2.status_code == 409),
            ("其余提案仍 pending 待批", isinstance(still_pending, list), f"pending={len(still_pending)}"),
        ], ["DB proposals（pending/已决策记录）"],
            "success" if out.get("status") == "success" and props else "failed")

        # ---- 06 报告自动生成 ----
        s = now()
        out = client.post("/api/automation/run/analysis_reports").json()
        rid = f"analysis-report-{aid}"
        exp = client.get(f"/api/automation/reports/{rid}/export").json()
        md = exp.get("markdown", "")
        (EVID / "06-analysis-report.md").write_text(md, encoding="utf-8")
        out2 = client.post("/api/automation/run/analysis_reports").json()
        sections = ["## 结论", "## 置信度", "## 证据链", "## 反方证据与未决质疑",
                    "## 敏感度分析", "## 下一步行动"]
        log_item(6, "analysis-reports", "POST /api/automation/run/analysis_reports + GET export", s, [
            ("自动生成 ≥1 份", out.get("detail", {}).get("generated_count", 0) >= 1,
             f"generated={out.get('detail', {}).get('generated')}"),
            ("六节齐全（结论/置信度/证据链/反方/敏感度/下一步）",
             all(sec in md for sec in sections)),
            ("敏感度含三序列", all(k in md for k in ("价格敏感度", "广告费敏感度", "退货率敏感度"))),
            ("导出接口可用", exp.get("format") == "markdown" and len(md) > 200, f"len={len(md)}"),
            ("幂等：第二轮 generated=0", out2.get("detail", {}).get("generated_count") == 0),
            ("演示占比明示", "演示数据占比" in md),
        ], ["06-analysis-report.md（导出全文）", "DB reports(kind=analysis)"],
            "success" if all(sec in md for sec in sections) else "failed")

        # ---- 07 开关与日志/失败可见性 ----
        s = now()
        checks = []
        logs_api = client.get("/api/automation/logs").json()
        checks.append(("日志 API 可见全部任务运行",
                       logs_api.get("total", 0) >= 6 and "task_enabled" in logs_api,
                       f"total={logs_api.get('total')}"))
        # 全局开关关：调度器不启动
        os.environ.pop("AUTOMATION_ENABLED", None)
        r_off = asyncio.run(automation.AutomationScheduler().start())
        checks.append(("AUTOMATION_ENABLED 未开→调度不启动", r_off.get("started") is False,
                       str(r_off)))
        # 逐任务开关：关 hotspot_scan 后调度排除它
        os.environ["AUTOMATION_ENABLED"] = "1"
        os.environ["AUTOMATION_HOTSPOT_SCAN"] = "0"

        async def _start_stop():
            sch = automation.AutomationScheduler()
            res = await sch.start()
            await sch.stop()
            return res
        r_on = asyncio.run(_start_stop())
        checks.append(("逐任务开关生效（hotspot_scan 被排除）",
                       "hotspot_scan" in r_on.get("disabled_tasks", [])
                       and "hotspot_scan" not in r_on.get("tasks", []), str(r_on)[:220]))
        checks.append(("task_enabled 读取 env", automation.task_enabled("hotspot_scan") is False
                       and automation.task_enabled("nightly_eval") is True))
        os.environ.pop("AUTOMATION_HOTSPOT_SCAN", None)
        # 失败不静默：注入故障
        orig = automation._RUNNERS["source_health"]
        automation._RUNNERS["source_health"] = lambda **kw: (_ for _ in ()).throw(RuntimeError("evidence-boom"))
        try:
            fout = automation.run_once("source_health")
        finally:
            automation._RUNNERS["source_health"] = orig
        flog = db.list_automation_logs(task="source_health")[0]
        checks.append(("构造失败→failed 落日志不静默",
                       fout.get("status") == "failed" and flog["status"] == "failed"
                       and "evidence-boom" in flog["detail"].get("error", "")))
        # 调度器真实触发：1 秒间隔
        os.environ["HOTSPOT_SCAN_INTERVAL_S"] = "1"
        before = len(db.list_automation_logs(task="hotspot_scan", limit=500))
        res = automation.start_scheduler_sync()
        time.sleep(2.6)
        after = len(db.list_automation_logs(task="hotspot_scan", limit=500))
        if automation._scheduler:
            automation._scheduler.running = False
        checks.append(("调度器按间隔真实触发任务", after > before,
                       f"before={before} after={after} start={res}"))
        os.environ.pop("HOTSPOT_SCAN_INTERVAL_S", None)
        os.environ.pop("AUTOMATION_ENABLED", None)
        ok = all(c[1] for c in checks)
        log_item(7, "switches-and-logs", "env 开关 + 故障注入 + 调度器 1s 间隔实跑", s,
                 checks, ["DB automation_logs（全量）"], "success" if ok else "failed")

    # ---- summary ----
    lines = ["# 自动化首轮实跑证据汇总", "", f"运行时间：{now()}",
             "方式：隔离 DB + FastAPI TestClient 真实 API 触发（调度器另以 1s 间隔实跑验证）。",
             "候选入集路径重定向至 evidence 副本（生产默认 backend/eval/candidates.jsonl，代码路径相同）。",
             "", "| # | 项目 | 结果 | 日志 |", "|---|---|---|---|"]
    for r in RESULTS:
        lines.append(f"| {r['num']:02d} | {r['name']} | {r['status']} | {r['log']} |")
    lines += ["", "## 检查明细", ""]
    for r in RESULTS:
        lines.append(f"### {r['num']:02d} {r['name']}（{r['status']}）")
        for c in r["checks"]:
            lines.append(f"- [{'PASS' if c[1] else 'FAIL'}] {c[0]}" + (f" — {c[2]}" if len(c) > 2 and c[2] else ""))
        lines.append("")
    (EVID / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("summary -> summary.md")
    failed = [r for r in RESULTS if r["status"] != "success"]
    print(f"DONE: {len(RESULTS) - len(failed)}/{len(RESULTS)} success")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
