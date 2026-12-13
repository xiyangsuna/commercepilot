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
         "failure_intake", "evolution_proposals")

INTERVAL_ENV = {
    "hotspot_scan": ("HOTSPOT_SCAN_INTERVAL_S", 6 * 3600),
    "nightly_eval": ("NIGHTLY_EVAL_INTERVAL_S", 24 * 3600),
    "source_health": ("SOURCE_HEALTH_INTERVAL_S", 3600),
    "failure_intake": ("FAILURE_INTAKE_INTERVAL_S", 3600),
    "evolution_proposals": ("EVOLUTION_INTERVAL_S", 24 * 3600),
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


def task_interval(task: str) -> int:
    env, default = INTERVAL_ENV[task]
    try:
        return max(1, int(os.environ.get(env, default)))
    except ValueError:
        return default


# ---------------- 各任务实现（返回 (status, detail)） ----------------

def _hotspot_scan():
    from .services.hotspots import top_hotspots
    from .services.reports import daily_report
    report = daily_report()
    rid = f"report-{report['date']}-{uuid.uuid4().hex[:6]}"
    hs = top_hotspots("all", 5)
    db.save_report(rid, "daily", report["date"], report["markdown"],
                   {"top_topics": [h["topic"] for h in hs]}, _now())
    return "success", {"report_id": rid, "date": report["date"],
                       "hotspot_count": len(hs),
                       "top_topics": [h["topic"] for h in hs]}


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


_RUNNERS = {
    "hotspot_scan": lambda **kw: _hotspot_scan(),
    "nightly_eval": lambda **kw: _nightly_eval(),
    "source_health": lambda **kw: _source_health(refresh=kw.get("refresh", True)),
    "failure_intake": lambda **kw: _failure_intake(),
    "evolution_proposals": lambda **kw: _evolution_proposals(),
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
        self._tasks = [asyncio.create_task(self._loop(t)) for t in TASKS]
        return {"started": True, "tasks": list(TASKS),
                "intervals": {t: task_interval(t) for t in TASKS}}

    async def stop(self):
        self.running = False
        for t in self._tasks:
            t.cancel()
        self._tasks = []
        return {"stopped": True}
