"""自动化（v0.3，书 Ch9 持续进化）：调度器 + 五类任务 + 全程落日志。

任务：热点扫描日报 / 夜间评估趋势（eval runner 缺席记 skipped）/
源健康巡检 / 失败入集（candidates.jsonl）/ 进化提案（失败模式挖掘→
提案落库 pending→approved/rejected，带自动评估结果）。
开关 env AUTOMATION_ENABLED；每项至少一轮真实运行日志（automation_logs）。
失败不静默：异常也落 failed 日志并在 API 可见。
"""
import asyncio
import hashlib
import importlib
import json
import os
import uuid
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from . import db

BACKEND_DIR = Path(__file__).resolve().parent.parent
CANDIDATES_PATH = BACKEND_DIR / "eval" / "candidates.jsonl"

TASKS = ("hotspot_scan", "nightly_eval", "source_health",
         "failure_intake", "evolution_proposals", "analysis_reports")

INTERVAL_ENV = {
    "hotspot_scan": ("HOTSPOT_SCAN_INTERVAL_S", 6 * 3600),
    "nightly_eval": ("NIGHTLY_EVAL_INTERVAL_S", 24 * 3600),
    "source_health": ("SOURCE_HEALTH_INTERVAL_S", 3600),
    "failure_intake": ("FAILURE_INTAKE_INTERVAL_S", 3600),
    "evolution_proposals": ("EVOLUTION_INTERVAL_S", 24 * 3600),
    "analysis_reports": ("ANALYSIS_REPORT_INTERVAL_S", 3600),
}

# 逐任务开关 env（与 /api/health 暴露的开关名一致；默认开，设 0 关闭调度）
TASK_SWITCH_ENV = {
    "hotspot_scan": "AUTOMATION_HOTSPOT_SCAN",
    "nightly_eval": "AUTOMATION_NIGHTLY_EVAL",
    "source_health": "AUTOMATION_SOURCE_HEALTH",
    "failure_intake": "AUTOMATION_FAILURE_INTAKE",
    "evolution_proposals": "AUTOMATION_EVOLUTION",
    "analysis_reports": "AUTOMATION_ANALYSIS_REPORTS",
}

SUGGESTED_FIXES = {
    "evidence_insufficient": "扩大取证范围（更多平台/更大 limit）并提高样本标准，补查轮次内优先补齐带价样本",
    "data_quality": "配置真实数据源（SHOPME_API_KEY/Sorftime）后重跑；演示占比高时在结论中强制下调置信度",
    "caliber_mismatch": "利润口径标注强制化：真实售价配演示成本时在报告与 trace 明示口径不一致",
    "survivor_bias": "取样扩至更多店铺并纳入长尾卖家，店铺数 <4 时触发补查",
    "price_band_misread": "价格带样本须覆盖 ≥2 平台，单平台时标注跨平台差异未覆盖",
    "ticket_rejected": "复盘被驳回工单草稿的话术与政策引用，更新客服 Skill 提示要点后重跑技能评估",
}


def _now():
    return datetime.now(timezone.utc).isoformat()


def automation_enabled() -> bool:
    return os.environ.get("AUTOMATION_ENABLED", "0") in ("1", "true", "True")


def task_enabled(task: str) -> bool:
    """逐任务开关：env 设 0/false 关闭该任务的调度（手动 run_once 仍可触发）。"""
    env = TASK_SWITCH_ENV.get(task)
    if not env:
        return True
    return os.environ.get(env, "1") in ("1", "true", "True")


def task_interval(task: str) -> int:
    env, default = INTERVAL_ENV[task]
    try:
        return max(1, int(os.environ.get(env, default)))
    except ValueError:
        return default


# ---------------- 推送可靠性（P0-8：重试 + 状态可见） ----------------

def _ensure_push_status_schema():
    c = db.conn()
    c.execute("""
    CREATE TABLE IF NOT EXISTS push_status(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        channel TEXT, status TEXT, attempts INTEGER,
        error TEXT, detail_json TEXT, created_at TEXT)
    """)
    c.commit()
    c.close()


def record_push_status(channel: str, status: str, attempts: int,
                       error: str = "", detail: dict = None) -> dict:
    _ensure_push_status_schema()
    rec = {"channel": channel, "status": status, "attempts": attempts,
           "error": error or "", "detail": detail or {},
           "pushed_at": _now()}
    c = db.conn()
    c.execute(
        "INSERT INTO push_status(channel,status,attempts,error,detail_json,"
        "created_at) VALUES(?,?,?,?,?,?)",
        (channel, status, attempts, rec["error"],
         json.dumps(rec["detail"], ensure_ascii=False, default=str),
         rec["pushed_at"]))
    c.commit()
    c.close()
    return rec


def get_last_push_status(channel: str = "hotspot_daily") -> dict:
    """最近一次推送结果；从未推送时明示 never_pushed，不编造成功。"""
    _ensure_push_status_schema()
    c = db.conn()
    row = c.execute(
        "SELECT * FROM push_status WHERE channel=? ORDER BY id DESC LIMIT 1",
        (channel,)).fetchone()
    c.close()
    if not row:
        return {"channel": channel, "status": "never_pushed",
                "attempts": 0, "error": "", "detail": {}, "pushed_at": None}
    return {"channel": row["channel"], "status": row["status"],
            "attempts": row["attempts"], "error": row["error"] or "",
            "detail": json.loads(row["detail_json"] or "{}"),
            "pushed_at": row["created_at"]}


def push_with_retry(push_fn, payload: dict, channel: str = "hotspot_daily",
                    max_attempts: int = 3, base_delay_s: float = 1.0,
                    sleep=None) -> dict:
    """推送指数退避重试：至多 max_attempts 次尝试，间隔 1s/2s/4s…。

    push_fn(payload) 返回 dict 视为已送达判定输入：direct 模式下
    any_sent=False 视为失败；抛异常视为失败。最终结果持久化到
    push_status 并返回。
    """
    import time as _time
    sleep = sleep or _time.sleep
    last_error = ""
    for attempt in range(1, max_attempts + 1):
        try:
            result = push_fn(payload)
            if isinstance(result, dict) and result.get("mode") == "direct" \
                    and not result.get("any_sent"):
                raise RuntimeError("推送未送达任何平台（any_sent=false）")
            return record_push_status(channel, "success", attempt,
                                      detail={"result": result})
        except Exception as e:  # noqa: BLE001 推送失败需重试并留痕
            last_error = f"{type(e).__name__}: {e}"
            if attempt < max_attempts:
                sleep(base_delay_s * (2 ** (attempt - 1)))
    return record_push_status(channel, "failed", max_attempts,
                              error=last_error)


# ---------------- 各任务实现（返回 (status, detail)） ----------------

def _merchant_hotspot_lines(ranked: dict) -> list:
    lines = ["", "## 商家关注热点（watchlist）"]
    if not ranked["watchlist_configured"]:
        lines.append("> 未配置 watchlist，以下为全网热度排序；配置关注类目/关键词后将优先推送相关热点。")
    for h in ranked["items"][:8]:
        m = h["watchlist_match"]
        tag = ""
        if m["matched"]:
            terms = "、".join(
                f"{t['term']}({t['kind_label']})" for t in m["matched_terms"])
            tag = f" [命中: {terms}]"
        lines.append(
            f"- {h['topic']}（热度 {h['heat']}，速度 {h['velocity']}）{tag}"
            f" [一键分析: keyword={h['analysis_params']['keyword']}]")
    return lines


def _hotspot_scan():
    from .services.hotspots import top_hotspots
    from .services.reports import daily_report
    from .services.watchlist import rank_hotspots
    report = daily_report()
    rid = f"report-{report['date']}-{uuid.uuid4().hex[:6]}"
    hs = top_hotspots("all", 20)
    ranked = rank_hotspots(hs, limit=8)
    items = ranked["items"]
    markdown = report["markdown"] + "\n" + "\n".join(
        _merchant_hotspot_lines(ranked))
    db.save_report(rid, "daily", report["date"], markdown,
                   {"top_topics": [h["topic"] for h in items],
                    "watchlist_configured": ranked["watchlist_configured"],
                    "matched_count": ranked["matched_count"],
                    "items": items}, _now())
    push_result = None
    if any(os.environ.get(k) for k in
           ("DINGTALK_WEBHOOK_URL", "FEISHU_WEBHOOK_URL",
            "WECOM_WEBHOOK_URL", "GENERIC_WEBHOOK_URL")):
        from .connectors import push_hotspot_daily
        push_items = [{**h, "title": h["topic"],
                       "keyword": h["analysis_params"]["keyword"]}
                      for h in items]
        push_result = push_with_retry(
            lambda payload: push_hotspot_daily(
                payload,
                callback_base_url=os.environ.get(
                    "CONNECTOR_CALLBACK_BASE_URL", "")),
            {"date": report["date"], "hotspots": push_items})
    else:
        push_result = record_push_status(
            "hotspot_daily", "not_configured", 0,
            error="未配置任何 IM 连接器 webhook，未推送")
    status = "success" if push_result["status"] in (
        "success", "not_configured") else "failed"
    return status, {"report_id": rid, "date": report["date"],
                    "hotspot_count": len(items),
                    "top_topics": [h["topic"] for h in items],
                    "watchlist_configured": ranked["watchlist_configured"],
                    "matched_count": ranked["matched_count"],
                    "push": push_result}


def _probe_eval_runner():
    """探测 A 组 eval runner（若可用）。返回 callable 或 None。

    A 组实际入口：app.eval.runner.run_eval(suites=None, repeats=1, persist=True)。
    """
    for mod_name, attr in (("app.eval.runner", "run_eval"), ("app.eval.runner", "run_all"),
                           ("app.eval_runner", "run_all"), ("app.eval_runner", "run_eval"),
                           ("app.evaluation", "run_all")):
        try:
            mod = importlib.import_module(mod_name)
            fn = getattr(mod, attr, None)
            if callable(fn):
                return fn
        except Exception:
            continue
    return None


def _flatten_metrics(obj, prefix="", out=None):
    out = {} if out is None else out
    if isinstance(obj, dict):
        for k, v in obj.items():
            _flatten_metrics(v, f"{prefix}{k}.", out)
    elif isinstance(obj, (int, float)) and not isinstance(obj, bool):
        out[prefix.rstrip(".")] = obj
    return out


def _nightly_eval():
    # 检索评估（B 组自有，始终可跑）写入趋势历史
    from .services.knowledge import evaluate_retrieval
    retrieval = evaluate_retrieval(k=5)
    db.add_eval_metrics("retrieval", {"recall_at_5": retrieval["recall_at_5"],
                                      "citation_precision": retrieval["citation_precision"],
                                      "top1_hit_rate": retrieval["top1_hit_rate"]}, _now())
    runner = _probe_eval_runner()
    if runner is None:
        return "skipped", {"reason": "eval runner 缺席（A 组未交付或未接线），黄金集评估跳过",
                           "retrieval": {"recall_at_5": retrieval["recall_at_5"],
                                         "citation_precision": retrieval["citation_precision"]}}
    report = runner()
    if not isinstance(report, dict):
        report = {"result": str(report)}
    metrics = _flatten_metrics(report)
    db.add_eval_metrics("nightly", {"flat": metrics, "report_keys": sorted(report.keys())}, _now())
    # 漂移告警：与上一条同源指标比对（扁平数值路径）
    history = [h for h in db.list_eval_metrics(limit=20) if h["source"] == "nightly"]
    alerts = []
    threshold = float(os.environ.get("EVAL_DRIFT_THRESHOLD", "0.1"))
    if len(history) >= 2:
        prev = history[1]["metrics"].get("flat", {})
        for key, val in metrics.items():
            if isinstance(prev.get(key), (int, float)) and abs(val - prev[key]) > threshold:
                alerts.append({"metric": key, "prev": prev[key], "now": val,
                               "threshold": threshold})
    return "success", {"metrics": metrics, "drift_alerts": alerts,
                       "retrieval": {"recall_at_5": retrieval["recall_at_5"]}}


def _source_health(refresh=True):
    refresh_detail = None
    if refresh and os.environ.get("AUTOMATION_SOURCE_REFRESH", "1") in ("1", "true", "True"):
        from .sources.public_sources import refresh_all
        refresh_detail = refresh_all(force=False)
    from .sources.registry import list_sources
    items = list_sources()["items"]
    by_status = Counter(i["status"] for i in items)
    degraded = [{"id": i["id"], "status": i["status"], "detail": i["detail"][:120]}
                for i in items if i["status"] in ("failed", "needs_key", "needs_login", "not_configured")]
    return "success", {"by_status": dict(by_status), "degraded_sources": degraded,
                       "refresh": refresh_detail,
                       "note": "降级源明示列出，不静默失败"}


def _candidate_fingerprint(kind, inp):
    raw = json.dumps({"kind": kind, "input": inp}, ensure_ascii=False,
                     sort_keys=True, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _existing_candidate_ids():
    ids = set()
    if CANDIDATES_PATH.exists():
        for line in CANDIDATES_PATH.read_text(encoding="utf-8").splitlines():
            if line.strip():
                try:
                    row = json.loads(line)
                    ids.add(row.get("id"))
                    ids.add(row.get("candidate_id"))
                    ids.add(row.get("fingerprint"))
                except Exception:
                    continue
    return ids


def _make_candidate(cid, source, kind, case):
    """候选行同时满足 B 组约定字段 {id,source,case,created_at,status:pending}
    与 A 组审核队列字段 {candidate_id,fingerprint,kind,input,expected,tags}。"""
    fp = _candidate_fingerprint(kind, case)
    return {"id": cid, "candidate_id": cid, "fingerprint": fp,
            "source": source, "source_case_id": None, "kind": kind,
            "case": case, "input": case, "expected": {},
            "tags": ["auto_generated", source],
            "created_at": _now(), "status": "pending"}


def _failure_intake():
    """失败分析（未决 high 质疑/失败状态）+ 被驳回工单 → 候选用例（去重追加）。"""
    existing = _existing_candidate_ids()
    new_cases = []
    for a in db.list_analyses(limit=200):
        unresolved = (a.get("critic") or {}).get("unresolved", [])
        high = [c for c in unresolved if c.get("severity") == "high"]
        if a.get("status") == "failed" or high:
            cid = f"cand-analysis-{a['id']}"
            case = {"question": a.get("question"), "keyword": a.get("keyword"),
                    "issue_types": [c["issue_type"] for c in high],
                    "status": a.get("status")}
            if cid in existing or _candidate_fingerprint("analysis", case) in existing:
                continue
            new_cases.append(_make_candidate(cid, "analysis_failure", "analysis", case))
    for t in db.list_tickets():
        if t.get("status") == "rejected":
            cid = f"cand-ticket-{t['id']}"
            case = {"text": t.get("text"), "category": t.get("category")}
            if cid in existing or _candidate_fingerprint("support", case) in existing:
                continue
            new_cases.append(_make_candidate(cid, "ticket_rejected", "support", case))
    if new_cases:
        CANDIDATES_PATH.parent.mkdir(parents=True, exist_ok=True)
        with CANDIDATES_PATH.open("a", encoding="utf-8") as f:
            for c in new_cases:
                f.write(json.dumps(c, ensure_ascii=False) + "\n")
    return "success", {"added": len(new_cases),
                       "candidate_ids": [c["id"] for c in new_cases],
                       "path": str(CANDIDATES_PATH)}


def _mine_failure_patterns():
    """按归因/质疑类型聚类失败模式。"""
    counter = Counter()
    examples = {}
    for a in db.list_analyses(limit=200):
        for c in (a.get("critic") or {}).get("unresolved", []):
            key = c["issue_type"]
            counter[key] += 1
            examples.setdefault(key, []).append(
                {"analysis_id": a["id"], "detail": c["detail"][:120]})
    rejected = [t for t in db.list_tickets() if t.get("status") == "rejected"]
    if rejected:
        counter["ticket_rejected"] += len(rejected)
        examples["ticket_rejected"] = [{"ticket_id": t["id"], "category": t.get("category")}
                                       for t in rejected[:5]]
    return counter, examples


def _evolution_proposals():
    counter, examples = _mine_failure_patterns()
    pending_patterns = {p["pattern"] for p in db.list_proposals(status="pending")}
    created = []
    # 自动评估（真实跑检索评估作提案门禁证据，字段可被评估门禁复核）
    from .services.knowledge import evaluate_retrieval
    retrieval = evaluate_retrieval(k=5)
    auto_eval = {"status": "completed", "runner": "retrieval_eval",
                 "recall_at_5": retrieval["recall_at_5"],
                 "citation_precision": retrieval["citation_precision"],
                 "gate_passed": retrieval["recall_at_5"] >= 0.8,
                 "note": "自动评估结果（检索评估）；合并仍须人工批准（双门禁）"}
    for pattern, count in counter.most_common():
        if pattern in pending_patterns:
            continue
        pid = f"prop-{hashlib.sha256((pattern + _now()).encode()).hexdigest()[:10]}"
        db.save_proposal(pid, f"改进提案：{pattern}（出现 {count} 次）", pattern,
                         {"count": count, "examples": examples.get(pattern, [])[:5],
                          "suggested_fix": SUGGESTED_FIXES.get(pattern, "人工复盘后制定修复"),
                          "mining": "按 Critic 质疑 issue_type 聚类未决失败"},
                         auto_eval, "pending", _now())
        created.append(pid)
    return "success", {"patterns": dict(counter), "created_proposals": created,
                       "auto_eval_gate_passed": auto_eval["gate_passed"]}


def build_analysis_report_markdown(analysis: dict) -> str:
    """深度分析结构化报告（结论/置信度/证据链/反方/敏感度/下一步）。

    数据全部取自已落库的分析结果，不新造数字；演示数据占比明示。
    """
    conf = analysis.get("confidence") or {}
    critic = analysis.get("critic") or {}
    unresolved = critic.get("unresolved", [])
    evidence = analysis.get("evidence", [])
    sens = analysis.get("sensitivity") or {}
    lines = [f"# 深度分析报告：{analysis.get('question', '')}", "",
             f"- 分析 ID：{analysis.get('id')}｜市场：{analysis.get('market')}｜"
             f"生成时间：{_now()}｜数据状态：{analysis.get('data_status')}",
             f"- 演示数据占比：{conf.get('demo_ratio', '未知')}（演示证据 is_demo=true，引用须谨慎）",
             "", "## 结论", "", str(analysis.get("conclusion", "")),
             "", "## 置信度", "",
             f"- 置信度 {conf.get('score')}（{conf.get('level')}）｜"
             f"{(conf.get('components') or {}).get('sample_adequacy', {}).get('detail', '')}"
             f"｜未决质疑 {len(unresolved)} 条",
             "", "## 证据链", ""]
    if evidence:
        for e in evidence:
            lines.append(f"- [{e.get('id')}] {e.get('kind')}｜{e.get('title') or e.get('summary') or ''}"
                         f"｜来源：{e.get('source')} {e.get('url', '')}"
                         f"｜is_demo={str(e.get('is_demo')).lower()}")
    else:
        lines.append("- （无证据条目）")
    lines += ["", "## 反方证据与未决质疑", ""]
    if unresolved:
        for c in unresolved:
            lines.append(f"- [{c.get('severity')}] {c.get('issue_type')}：{c.get('detail')}"
                         f"（针对：{c.get('target_claim')}）")
    else:
        lines.append("- 无未决质疑（历史质疑已在补查后解决或未触发）")
    for lim in analysis.get("limitations", []):
        lines.append(f"- 局限：{lim}")
    lines += ["", "## 敏感度分析", ""]
    if sens:
        base = sens.get("base") or {}
        lines.append(f"- 基准：售价 {base.get('price')}｜成本 {base.get('cost')}｜"
                     f"单件利润 {base.get('unit_profit')}｜毛利率 {base.get('margin_rate')}")
        if sens.get("breakeven_price") is not None:
            lines.append(f"- 盈亏平衡价：{sens.get('breakeven_price')}")
        lines.append("- 价格敏感度（售价→单件利润/毛利率）："
                     + "；".join(f"{r['price']}→{r['unit_profit']}/{r['margin_rate']}"
                                 for r in sens.get("price_series", [])))
        lines.append("- 广告费敏感度（广告率→单件利润/毛利率）："
                     + "；".join(f"{r['ad_rate']}→{r['unit_profit']}/{r['margin_rate']}"
                                 for r in sens.get("ad_series", [])))
        lines.append("- 退货率敏感度（退货率→单件利润/毛利率）："
                     + "；".join(f"{r['return_rate']}→{r['unit_profit']}/{r['margin_rate']}"
                                 for r in sens.get("return_series", [])))
    else:
        lines.append("- 无候选商品，敏感度分析不适用")
    lines += ["", "## 下一步行动", ""]
    for a in analysis.get("next_actions", []):
        lines.append(f"- {a}")
    return "\n".join(lines)


def generate_analysis_report(analysis_id: str) -> dict:
    """为一条已完成分析生成并落库结构化报告（幂等：同分析覆盖同报告）。"""
    analysis = db.get_analysis(analysis_id)
    if not analysis:
        raise ValueError(f"分析不存在: {analysis_id}")
    rid = f"analysis-report-{analysis_id}"
    md = build_analysis_report_markdown(analysis)
    payload = {"analysis_id": analysis_id,
               "conclusion": analysis.get("conclusion"),
               "confidence": analysis.get("confidence"),
               "evidence_count": len(analysis.get("evidence", [])),
               "unresolved_challenges": len((analysis.get("critic") or {}).get("unresolved", [])),
               "has_sensitivity": bool(analysis.get("sensitivity"))}
    db.save_report(rid, "analysis", _now()[:10], md, payload, _now())
    return {"report_id": rid, **payload}


def _analysis_reports():
    """扫描已完成分析，为缺报告者自动生成结构化报告。"""
    existing = {r["id"] for r in db.list_reports(kind="analysis", limit=500)}
    generated = []
    for a in db.list_analyses(limit=200):
        if a.get("status") != "completed":
            continue
        rid = f"analysis-report-{a['id']}"
        if rid in existing:
            continue
        generate_analysis_report(a["id"])
        generated.append(rid)
    return "success", {"generated": generated, "generated_count": len(generated),
                       "existing_count": len(existing)}


_RUNNERS = {
    "hotspot_scan": lambda **kw: _hotspot_scan(),
    "nightly_eval": lambda **kw: _nightly_eval(),
    "source_health": lambda **kw: _source_health(refresh=kw.get("refresh", True)),
    "failure_intake": lambda **kw: _failure_intake(),
    "evolution_proposals": lambda **kw: _evolution_proposals(),
    "analysis_reports": lambda **kw: _analysis_reports(),
}


def run_once(task: str, **kwargs) -> dict:
    """真实运行一轮任务并落 automation_logs（失败也落 failed，不静默）。"""
    if task not in _RUNNERS:
        raise ValueError(f"未知自动化任务: {task}（可选 {list(_RUNNERS)}）")
    started = _now()
    try:
        status, detail = _RUNNERS[task](**kwargs)
    except Exception as e:
        status, detail = "failed", {"error": f"{type(e).__name__}: {e}"}
    finished = _now()
    lid = db.add_automation_log(task, started, finished, status, detail)
    return {"id": lid, "task": task, "started_at": started,
            "finished_at": finished, "status": status, "detail": detail}


class AutomationScheduler:
    """asyncio 周期调度器：每任务独立周期，env 开关控制启停。"""

    def __init__(self):
        self._tasks = []
        self.running = False

    async def _loop(self, task):
        interval = task_interval(task)
        while self.running:
            await asyncio.sleep(interval)
            if not self.running:
                break
            await asyncio.to_thread(run_once, task)

    async def start(self):
        if not automation_enabled():
            return {"started": False, "reason": "AUTOMATION_ENABLED 未开启"}
        self.running = True
        enabled = [t for t in TASKS if task_enabled(t)]
        disabled = [t for t in TASKS if not task_enabled(t)]
        self._tasks = [asyncio.create_task(self._loop(t)) for t in enabled]
        return {"started": True, "tasks": enabled, "disabled_tasks": disabled,
                "intervals": {t: task_interval(t) for t in enabled}}

    async def stop(self):
        self.running = False
        for t in self._tasks:
            t.cancel()
        self._tasks = []
        return {"stopped": True}


_scheduler = None


def start_scheduler_sync():
    """同步启动入口（供 main.py startup 调用，避免 async start() 未 await）。

    有运行中事件循环时把调度挂到该循环；否则起守护线程跑独立循环。
    返回启动结果 dict（线程模式下为 {"started": True, "mode": "thread"}）。
    """
    global _scheduler
    if not automation_enabled():
        return {"started": False, "reason": "AUTOMATION_ENABLED 未开启"}
    _scheduler = AutomationScheduler()
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None
    if loop is not None:
        loop.create_task(_scheduler.start())
        return {"started": True, "mode": "event_loop",
                "tasks": [t for t in TASKS if task_enabled(t)],
                "disabled_tasks": [t for t in TASKS if not task_enabled(t)]}
    import threading

    def _run():
        async def _main():
            await _scheduler.start()
            while _scheduler.running:
                await asyncio.sleep(3600)
        asyncio.run(_main())

    threading.Thread(target=_run, daemon=True, name="automation-scheduler").start()
    return {"started": True, "mode": "thread",
            "tasks": [t for t in TASKS if task_enabled(t)],
            "disabled_tasks": [t for t in TASKS if not task_enabled(t)]}
