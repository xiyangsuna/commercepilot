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
         "failure_intake", "evolution_proposals", "analysis_reports",
         "decision_sweep")

INTERVAL_ENV = {
    "hotspot_scan": ("HOTSPOT_SCAN_INTERVAL_S", 6 * 3600),
    "nightly_eval": ("NIGHTLY_EVAL_INTERVAL_S", 24 * 3600),
    "source_health": ("SOURCE_HEALTH_INTERVAL_S", 3600),
    "failure_intake": ("FAILURE_INTAKE_INTERVAL_S", 3600),
    "evolution_proposals": ("EVOLUTION_INTERVAL_S", 24 * 3600),
    "analysis_reports": ("ANALYSIS_REPORT_INTERVAL_S", 3600),
    # M2 决策结果到期回填 sweep：默认 6 小时（默认·待确认）
    "decision_sweep": ("DECISION_SWEEP_INTERVAL_S", 6 * 3600),
}

# 逐任务开关 env（与 /api/health 暴露的开关名一致；默认开，设 0 关闭调度）
TASK_SWITCH_ENV = {
    "hotspot_scan": "AUTOMATION_HOTSPOT_SCAN",
    "nightly_eval": "AUTOMATION_NIGHTLY_EVAL",
    "source_health": "AUTOMATION_SOURCE_HEALTH",
    "failure_intake": "AUTOMATION_FAILURE_INTAKE",
    "evolution_proposals": "AUTOMATION_EVOLUTION",
    "analysis_reports": "AUTOMATION_ANALYSIS_REPORTS",
    "decision_sweep": "AUTOMATION_DECISION_SWEEP",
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
    # 默认开启（默认配置包）；显式设 0/false 关闭。
    return os.environ.get("AUTOMATION_ENABLED", "1") in ("1", "true", "True")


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


# ---------------- 漂移告警阈值体系（deep2-automation） ----------------
# 逐指标规则：direction=有害方向（drop 下降有害 / rise 上升有害）；
# warn/critical=差分阈值；guard_warn/guard_critical=绝对地板（drop）或
# 天花板（rise）守卫。阈值按实测基线与小样本噪声校准：检索/Gold 均为
# 14 例，单例翻转 Δ≈0.0714，故 critical 差分均 >0.07，单例翻转至多 warn。
# 实测基线（2026-12-14）：Recall@5=1.0、引用精确率=0.2095、Top1=0.9286；
# hit_rate=1.0、Gold 原始一致率=0.9286、kappa=0.8571、校准误差=0.083。
DRIFT_RULES = {
    "retrieval.recall_at_5": {"label": "检索 Recall@5", "direction": "drop",
                              "warn": 0.06, "critical": 0.15,
                              "guard_warn": 0.95, "guard_critical": 0.85},
    "retrieval.citation_precision": {"label": "检索引用精确率", "direction": "drop",
                                     "warn": 0.03, "critical": 0.06,
                                     "guard_warn": 0.18, "guard_critical": 0.14},
    "retrieval.top1_hit_rate": {"label": "检索 Top1 命中率", "direction": "drop",
                                "warn": 0.08, "critical": 0.15,
                                "guard_warn": 0.85, "guard_critical": 0.70},
    "eval.hit_rate": {"label": "评估命中率", "direction": "drop",
                      "warn": 0.03, "critical": 0.08,
                      "guard_warn": 0.95, "guard_critical": 0.85},
    "eval.spearman": {"label": "排序 Spearman", "direction": "drop",
                      "warn": 0.05, "critical": 0.15,
                      "guard_warn": 0.90, "guard_critical": 0.70},
    "eval.citation_coverage": {"label": "引用覆盖率", "direction": "drop",
                               "warn": 0.05, "critical": 0.15,
                               "guard_warn": 0.90, "guard_critical": 0.75},
    "eval.gold_agreement": {"label": "Judge 一致率（Gold 原始）", "direction": "drop",
                            "warn": 0.08, "critical": 0.15,
                            "guard_warn": 0.85, "guard_critical": 0.70},
    "eval.gold_kappa": {"label": "Judge 一致率（Cohen's kappa）", "direction": "drop",
                        "warn": 0.10, "critical": 0.20,
                        "guard_warn": 0.60, "guard_critical": 0.40},
    "eval.violation_rate": {"label": "违规率", "direction": "rise",
                            "warn": 0.02, "critical": 0.05,
                            "guard_warn": 0.02, "guard_critical": 0.05},
    "eval.calibration_error": {"label": "置信度校准误差", "direction": "rise",
                               "warn": 0.05, "critical": 0.10,
                               "guard_warn": 0.15, "guard_critical": 0.25},
    "eval.hallucination_rate_approx": {"label": "幻觉率近似", "direction": "rise",
                                       "warn": 0.03, "critical": 0.08,
                                       "guard_warn": 0.05, "guard_critical": 0.15},
}

# 选品结论分布漂移（总变差距离 TVD）：warn 0.15 / critical 0.30。
# 实测：正常分布 go/watch/no_go=11/5/1（17 例）；评分整体 -15 的降级
# 分布 1/15/1，TVD≈0.59 → critical。
SELECTION_TVD_WARN = 0.15
SELECTION_TVD_CRITICAL = 0.30
SELECTION_VERDICTS = ("go", "watch", "no_go", "insufficient_data")


def _drift_severity(rule, prev, now):
    """单指标漂移判定：返回 (severity|None, reasons)。差分或守卫任一越线。"""
    reasons = []
    severity = None
    if rule["direction"] == "drop":
        delta = prev - now if prev is not None else None
        if delta is not None and delta >= rule["critical"]:
            severity = "critical"
            reasons.append(f"差分下降 {delta:.4f} ≥ critical 阈值 {rule['critical']}")
        elif delta is not None and delta >= rule["warn"]:
            severity = "warn"
            reasons.append(f"差分下降 {delta:.4f} ≥ warn 阈值 {rule['warn']}")
        if now < rule["guard_critical"]:
            severity = "critical"
            reasons.append(f"当前值 {now} < critical 地板 {rule['guard_critical']}")
        elif now < rule["guard_warn"] and severity != "critical":
            severity = "warn"
            reasons.append(f"当前值 {now} < warn 地板 {rule['guard_warn']}")
    else:
        delta = now - prev if prev is not None else None
        if delta is not None and delta >= rule["critical"]:
            severity = "critical"
            reasons.append(f"差分上升 {delta:.4f} ≥ critical 阈值 {rule['critical']}")
        elif delta is not None and delta >= rule["warn"]:
            severity = "warn"
            reasons.append(f"差分上升 {delta:.4f} ≥ warn 阈值 {rule['warn']}")
        if now > rule["guard_critical"]:
            severity = "critical"
            reasons.append(f"当前值 {now} > critical 天花板 {rule['guard_critical']}")
        elif now > rule["guard_warn"] and severity != "critical":
            severity = "warn"
            reasons.append(f"当前值 {now} > warn 天花板 {rule['guard_warn']}")
    return severity, reasons


def detect_drift(prev_metrics: dict, now_metrics: dict,
                 prev_alert_metrics=None) -> list:
    """漂移检测（纯函数）：逐指标比对上一轮与当前轮。

    prev_alert_metrics：上一轮已告警的指标集合；本轮同指标再 warn 时
    升级 critical（连续触发）。指标缺失（任一侧为 None）跳过不编造。
    返回告警列表，每条含 metric/prev/now/delta/severity/reasons/threshold。
    """
    prev_metrics = prev_metrics or {}
    now_metrics = now_metrics or {}
    prev_alert_metrics = set(prev_alert_metrics or ())
    alerts = []
    for key, rule in DRIFT_RULES.items():
        now = now_metrics.get(key)
        if not isinstance(now, (int, float)) or isinstance(now, bool):
            continue
        prev = prev_metrics.get(key)
        if not isinstance(prev, (int, float)) or isinstance(prev, bool):
            prev = None
        severity, reasons = _drift_severity(rule, prev, now)
        if severity is None:
            continue
        if severity == "warn" and key in prev_alert_metrics:
            severity = "critical"
            reasons.append("连续两轮 warn，升级 critical")
        alerts.append({
            "metric": key, "label": rule["label"], "prev": prev, "now": now,
            "delta": round(now - prev, 4) if prev is not None else None,
            "threshold": rule["warn"], "critical_threshold": rule["critical"],
            "severity": severity, "reasons": reasons,
        })
    return alerts


def _normalize_distribution(dist: dict) -> dict:
    total = sum((dist or {}).values()) or 0
    if not total:
        return {v: 0.0 for v in SELECTION_VERDICTS}
    return {v: round((dist.get(v, 0) or 0) / total, 4) for v in SELECTION_VERDICTS}


def selection_distribution_drift(prev_dist, now_dist) -> dict:
    """选品结论分布漂移：TVD + go 率位移。返回判定 dict（severity 可为 None）。"""
    prev_n = _normalize_distribution(prev_dist)
    now_n = _normalize_distribution(now_dist)
    tvd = round(0.5 * sum(abs(now_n[v] - prev_n[v]) for v in SELECTION_VERDICTS), 4)
    go_shift = round(now_n["go"] - prev_n["go"], 4)
    if tvd >= SELECTION_TVD_CRITICAL:
        severity = "critical"
    elif tvd >= SELECTION_TVD_WARN:
        severity = "warn"
    else:
        severity = None
    return {"metric": "selection.verdict_distribution", "label": "选品结论分布",
            "tvd": tvd, "go_rate_shift": go_shift,
            "prev": prev_n, "now": now_n,
            "threshold": SELECTION_TVD_WARN,
            "critical_threshold": SELECTION_TVD_CRITICAL,
            "severity": severity,
            "reasons": [f"TVD {tvd}（warn {SELECTION_TVD_WARN}/critical "
                        f"{SELECTION_TVD_CRITICAL}），go 率位移 {go_shift}"]}


def compute_selection_distribution() -> dict:
    """真执行黄金选品集，产出当前选品结论分布（计数+占比）。

    eval runner 缺席时返回 None（调用方明示跳过，不编造分布）。
    """
    try:
        from .eval import runner
    except Exception:
        return None
    counts = Counter()
    n = 0
    for case in runner.load_suite("selection"):
        out, _trace = runner.execute_case(case)
        verdict = out.get("verdict") or out.get("top1_verdict") or "insufficient_data"
        if verdict not in SELECTION_VERDICTS:
            verdict = "insufficient_data"
        counts[verdict] += 1
        n += 1
    dist = {v: counts.get(v, 0) for v in SELECTION_VERDICTS}
    return {"counts": dist, "n": n, "shares": _normalize_distribution(dist)}


def _canonical_eval_metrics(report: dict) -> dict:
    """评估报告 → 漂移规则的规范指标键（eval.*）。"""
    m = (report or {}).get("metrics", {}) or {}
    gold_rule = ((report or {}).get("gold_agreement", {}) or {}).get("rule", {}) or {}
    return {
        "eval.hit_rate": m.get("hit_rate"),
        "eval.spearman": m.get("spearman"),
        "eval.citation_coverage": m.get("citation_coverage"),
        "eval.gold_agreement": m.get("gold_agreement"),
        "eval.gold_kappa": gold_rule.get("kappa"),
        "eval.violation_rate": m.get("violation_rate"),
        "eval.calibration_error": m.get("calibration_error"),
        "eval.hallucination_rate_approx": m.get("hallucination_rate_approx"),
    }


def _latest_metrics_by_source(source: str):
    for h in db.list_eval_metrics(limit=50):
        if h["source"] == source:
            return h["metrics"]
    return None


def _nightly_eval():
    # 检索评估（B 组自有，始终可跑）写入趋势历史
    from .services.knowledge import evaluate_retrieval
    retrieval = evaluate_retrieval(k=5)
    retrieval_now = {"retrieval.recall_at_5": retrieval["recall_at_5"],
                     "retrieval.citation_precision": retrieval["citation_precision"],
                     "retrieval.top1_hit_rate": retrieval["top1_hit_rate"]}
    prev_retrieval = _latest_metrics_by_source("retrieval") or {}
    prev_retrieval_canonical = {
        "retrieval.recall_at_5": prev_retrieval.get("recall_at_5"),
        "retrieval.citation_precision": prev_retrieval.get("citation_precision"),
        "retrieval.top1_hit_rate": prev_retrieval.get("top1_hit_rate"),
    }
    db.add_eval_metrics("retrieval", {"recall_at_5": retrieval["recall_at_5"],
                                      "citation_precision": retrieval["citation_precision"],
                                      "top1_hit_rate": retrieval["top1_hit_rate"]}, _now())
    retrieval_alerts = detect_drift(prev_retrieval_canonical, retrieval_now)
    runner = _probe_eval_runner()
    if runner is None:
        return "skipped", {"reason": "eval runner 缺席（A 组未交付或未接线），黄金集评估跳过",
                           "retrieval": {"recall_at_5": retrieval["recall_at_5"],
                                         "citation_precision": retrieval["citation_precision"]},
                           "drift_alerts": retrieval_alerts}
    report = runner()
    if not isinstance(report, dict):
        report = {"result": str(report)}
    metrics = _flatten_metrics(report)
    canonical = _canonical_eval_metrics(report)
    sel_dist = compute_selection_distribution()
    # 漂移告警：与上一条 nightly 比对（逐指标规则 + 连续触发升级）
    prev_nightly = _latest_metrics_by_source("nightly") or {}
    prev_canonical = prev_nightly.get("canonical", {}) or {}
    prev_alert_metrics = {a.get("metric") for a in prev_nightly.get("drift_alerts", [])}
    alerts = list(retrieval_alerts)
    alerts.extend(detect_drift(prev_canonical, canonical,
                               prev_alert_metrics=prev_alert_metrics))
    dist_drift = None
    if sel_dist is not None:
        prev_dist = (prev_nightly.get("selection_distribution") or {}).get("counts")
        if prev_dist:
            dist_drift = selection_distribution_drift(prev_dist, sel_dist["counts"])
            if dist_drift["severity"] is not None:
                alerts.append({**dist_drift,
                               "prev": dist_drift["prev"], "now": dist_drift["now"],
                               "delta": dist_drift["tvd"]})
    db.add_eval_metrics("nightly", {"flat": metrics, "canonical": canonical,
                                    "selection_distribution": sel_dist,
                                    "drift_alerts": alerts,
                                    "report_keys": sorted(report.keys())}, _now())
    return "success", {"metrics": metrics, "canonical_metrics": canonical,
                       "drift_alerts": alerts,
                       "drift_summary": {
                           "total": len(alerts),
                           "critical": sum(1 for a in alerts if a["severity"] == "critical"),
                           "warn": sum(1 for a in alerts if a["severity"] == "warn")},
                       "selection_distribution": sel_dist,
                       "selection_drift": dist_drift,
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


# ---------------- 失败入集去重（deep2-automation） ----------------
# 旧去重仅精确指纹且同批不更新已见集，实证 candidates.jsonl 36 条中
# 31 条同指纹重复。新去重三层：①归一化指纹 v2（文本归一 + issue 排序
# + 剔除易变 status）②相似度判定（字符 bigram Dice + 序列比 + issue
# 重叠加权）③实体替换否决（同框架换商品名词 → 真新，防误杀）。
# 阈值经标注样本扫描选定（证据 backend/evidence/deep2-automation/）。
import re as _re
import difflib as _difflib

# 分 kind 阈值：support 文本短且类别强约束，阈值更低；env 可整体覆盖。
DEDUP_THRESHOLDS = {"analysis": 0.58, "support": 0.45}
DEDUP_THRESHOLD = float(os.environ.get("CANDIDATE_DEDUP_THRESHOLD", "0")) or None

# 问句框架 bigram：仅框架相同、内容词无交集 → 不同商品同问法，判真新。
FRAME_BIGRAMS = {"值得", "得做", "做吗", "现在", "在入", "入场", "场晚", "晚不",
                 "不晚", "能做", "能入", "入吗", "还来", "来得", "得及", "及吗",
                 "怎么", "么样", "是否", "值得做", "品类"}


def _normalize_text(s) -> str:
    """文本归一：小写、去空白与标点符号，仅保留字母数字与 CJK。"""
    s = str(s or "").lower()
    return _re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", s)


def _case_primary_text(kind, case) -> str:
    case = case or {}
    if kind == "support":
        return str(case.get("text") or "")
    return str(case.get("question") or case.get("keyword") or case.get("text") or "")


def _case_issue_set(kind, case) -> set:
    case = case or {}
    if kind == "support":
        cat = case.get("category")
        return {cat} if cat else set()
    return set(case.get("issue_types") or [])


def _candidate_fingerprint_v2(kind, case) -> str:
    """归一化指纹：kind + 归一文本 + 排序后 issue 集（剔除 status 等易变字段）。"""
    raw = "|".join([str(kind), _normalize_text(_case_primary_text(kind, case)),
                    ",".join(sorted(_case_issue_set(kind, case)))])
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _bigrams(s: str) -> set:
    return {s[i:i + 2] for i in range(len(s) - 1)} if len(s) >= 2 else ({s} if s else set())


def _dice(a: set, b: set) -> float:
    if not a or not b:
        return 0.0
    return 2 * len(a & b) / (len(a) + len(b))


def _entity_swap_veto(norm_a: str, norm_b: str) -> bool:
    """实体替换否决：共同前缀≥1 且共同后缀≥3、中间段均≥2 且不同
    → 同问句框架换了商品实体（如喂食器→饮水机），判真新防误杀。"""
    if not norm_a or not norm_b or norm_a == norm_b:
        return False
    prefix = 0
    while prefix < min(len(norm_a), len(norm_b)) and norm_a[prefix] == norm_b[prefix]:
        prefix += 1
    suffix = 0
    while (suffix < min(len(norm_a), len(norm_b)) - prefix
           and norm_a[len(norm_a) - 1 - suffix] == norm_b[len(norm_b) - 1 - suffix]):
        suffix += 1
    mid_a = norm_a[prefix:len(norm_a) - suffix if suffix else len(norm_a)]
    mid_b = norm_b[prefix:len(norm_b) - suffix if suffix else len(norm_b)]
    return prefix >= 1 and suffix >= 3 and len(mid_a) >= 2 and len(mid_b) >= 2 \
        and mid_a != mid_b


def _text_similarity(text_a: str, text_b: str) -> tuple:
    """文本相似度 = .5 bigram Dice + .3 unigram Dice + .2 序列比。

    unigram 项救同义改写（换说法但内容字重合高），bigram 项保词序信息。
    """
    if not text_a or not text_b:
        return 0.0, {"bigram_dice": 0.0, "unigram_dice": 0.0, "seq_ratio": 0.0,
                     "bigram_overlap": 0.0}
    bg_a, bg_b = _bigrams(text_a), _bigrams(text_b)
    bigram_dice = _dice(bg_a, bg_b)
    unigram_dice = _dice(set(text_a), set(text_b))
    seq = _difflib.SequenceMatcher(None, text_a, text_b).ratio()
    overlap = len(bg_a & bg_b) / min(len(bg_a), len(bg_b)) if bg_a and bg_b else 0.0
    sim = 0.5 * bigram_dice + 0.3 * unigram_dice + 0.2 * seq
    return sim, {"bigram_dice": round(bigram_dice, 4),
                 "unigram_dice": round(unigram_dice, 4),
                 "seq_ratio": round(seq, 4), "bigram_overlap": round(overlap, 4)}


def _frame_only_veto(text_a: str, text_b: str) -> bool:
    """仅问句框架相同、内容 bigram 无交集 → 不同商品同问法，判真新。"""
    content_a = _bigrams(text_a) - FRAME_BIGRAMS
    content_b = _bigrams(text_b) - FRAME_BIGRAMS
    return bool(content_a) and bool(content_b) and not (content_a & content_b)


def case_similarity(kind, case_a, case_b) -> dict:
    """两案例相似度（0-1）及分量。

    analysis: .65 文本相似 + .35 issue 重叠；support: .5 文本相似 +
    .25 bigram 包含度 + .25 类别一致（类别不一致时近乎全文相同才判重）。
    否决：实体替换（同框架换商品）/ 仅框架相同（内容词无交集）。
    """
    text_a = _normalize_text(_case_primary_text(kind, case_a))
    text_b = _normalize_text(_case_primary_text(kind, case_b))
    text_sim, detail = _text_similarity(text_a, text_b)
    issues_a, issues_b = _case_issue_set(kind, case_a), _case_issue_set(kind, case_b)
    if kind == "support":
        cat_match = 1.0 if issues_a and issues_a == issues_b else 0.0
        score = 0.5 * text_sim + 0.25 * detail["bigram_overlap"] + 0.25 * cat_match
        detail = {**detail, "text_sim": round(text_sim, 4), "category_match": cat_match}
        if issues_a and issues_b and issues_a != issues_b and score < 0.92:
            return {"score": round(score, 4), "veto": "category_mismatch", **detail}
    else:
        if not issues_a and not issues_b:
            issue_j = 1.0
        elif not issues_a or not issues_b:
            issue_j = 0.5
        else:
            issue_j = len(issues_a & issues_b) / len(issues_a | issues_b)
        score = 0.65 * text_sim + 0.35 * issue_j
        detail = {**detail, "text_sim": round(text_sim, 4),
                  "issue_jaccard": round(issue_j, 4)}
    veto = None
    if _entity_swap_veto(text_a, text_b):
        veto = "entity_swap"
    elif _frame_only_veto(text_a, text_b):
        veto = "frame_only"
    return {"score": round(score, 4), "veto": veto, **detail}


def _dedup_pool_entry(kind, case, cid=None):
    return {"id": cid, "kind": kind, "case": case,
            "fingerprint_v2": _candidate_fingerprint_v2(kind, case)}


def build_dedup_pool() -> list:
    """去重池：候选文件既有行（case/input 均可）→ 归一化条目。"""
    pool = []
    if CANDIDATES_PATH.exists():
        for line in CANDIDATES_PATH.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except Exception:
                continue
            kind = row.get("kind") or "analysis"
            case = row.get("case") or row.get("input") or {}
            pool.append(_dedup_pool_entry(kind, case,
                                          row.get("id") or row.get("candidate_id")))
    return pool


def dedup_decision(kind, case, pool, threshold=None) -> dict:
    """去重判定（纯函数）：归一化指纹相等 → 重复；否则取池中最高相似度，
    无否决且 ≥阈值 → 重复。返回 {duplicate, score, matched_id, reason, ...}。"""
    if threshold is None:
        threshold = DEDUP_THRESHOLD if DEDUP_THRESHOLD is not None \
            else DEDUP_THRESHOLDS.get(kind, 0.58)
    fp = _candidate_fingerprint_v2(kind, case)
    best = {"duplicate": False, "score": 0.0, "matched_id": None,
            "reason": "no_match", "threshold": threshold}
    for entry in pool or []:
        if entry["kind"] != kind:
            continue
        if entry["fingerprint_v2"] == fp:
            return {"duplicate": True, "score": 1.0, "matched_id": entry["id"],
                    "reason": "normalized_fingerprint", "threshold": threshold}
        sim = case_similarity(kind, case, entry["case"])
        if sim["score"] > best["score"]:
            best = {"duplicate": False, "score": sim["score"],
                    "matched_id": entry["id"], "reason": "similarity",
                    "threshold": threshold, "similarity_detail": sim}
    if best["matched_id"] is not None and best["score"] >= threshold \
            and not (best.get("similarity_detail") or {}).get("veto"):
        best["duplicate"] = True
    elif best.get("similarity_detail", {}).get("veto"):
        best["reason"] = f"veto:{best['similarity_detail']['veto']}"
    return best


def _make_candidate(cid, source, kind, case):
    """候选行同时满足 B 组约定字段 {id,source,case,created_at,status:pending}
    与 A 组审核队列字段 {candidate_id,fingerprint,kind,input,expected,tags}。"""
    fp = _candidate_fingerprint(kind, case)
    return {"id": cid, "candidate_id": cid, "fingerprint": fp,
            "fingerprint_v2": _candidate_fingerprint_v2(kind, case),
            "source": source, "source_case_id": None, "kind": kind,
            "case": case, "input": case, "expected": {},
            "tags": ["auto_generated", source],
            "created_at": _now(), "status": "pending"}


def _failure_intake():
    """失败分析（未决 high 质疑/失败状态）+ 被驳回工单 → 候选用例。

    去重：归一化指纹 + 相似度判定对去重池（候选文件既有行）比对，
    同批接受即时入池（修旧实现同批重复入集 31 条的根因）。
    """
    existing_ids = _existing_candidate_ids()
    pool = build_dedup_pool()
    incoming = []
    for a in db.list_analyses(limit=200):
        unresolved = (a.get("critic") or {}).get("unresolved", [])
        high = [c for c in unresolved if c.get("severity") == "high"]
        if a.get("status") == "failed" or high:
            incoming.append((f"cand-analysis-{a['id']}", "analysis_failure", "analysis",
                             {"question": a.get("question"), "keyword": a.get("keyword"),
                              "issue_types": [c["issue_type"] for c in high],
                              "status": a.get("status")}))
    for t in db.list_tickets():
        if t.get("status") == "rejected":
            incoming.append((f"cand-ticket-{t['id']}", "ticket_rejected", "support",
                             {"text": t.get("text"), "category": t.get("category")}))
    new_cases, deduped = [], []
    for cid, source, kind, case in incoming:
        if cid in existing_ids:
            deduped.append({"candidate_id": cid, "reason": "existing_id"})
            continue
        decision = dedup_decision(kind, case, pool)
        if decision["duplicate"]:
            deduped.append({"candidate_id": cid, "reason": decision["reason"],
                            "score": decision["score"],
                            "matched_id": decision["matched_id"]})
            continue
        cand = _make_candidate(cid, source, kind, case)
        new_cases.append(cand)
        pool.append(_dedup_pool_entry(kind, case, cid))  # 同批即时入池
        existing_ids.add(cid)
    if new_cases:
        CANDIDATES_PATH.parent.mkdir(parents=True, exist_ok=True)
        with CANDIDATES_PATH.open("a", encoding="utf-8") as f:
            for c in new_cases:
                f.write(json.dumps(c, ensure_ascii=False) + "\n")
    return "success", {"added": len(new_cases),
                       "candidate_ids": [c["id"] for c in new_cases],
                       "deduped": len(deduped), "deduped_detail": deduped[:20],
                       "dedup_thresholds": DEDUP_THRESHOLDS,
                       "path": str(CANDIDATES_PATH)}


def _mine_failure_patterns():
    """按归因/质疑类型聚类失败模式（含高严重度计数，供门禁证据量判定）。"""
    counter = Counter()
    high_counter = Counter()
    examples = {}
    for a in db.list_analyses(limit=200):
        for c in (a.get("critic") or {}).get("unresolved", []):
            key = c["issue_type"]
            counter[key] += 1
            if c.get("severity") == "high":
                high_counter[key] += 1
            examples.setdefault(key, []).append(
                {"analysis_id": a["id"], "detail": c["detail"][:120],
                 "severity": c.get("severity")})
    rejected = [t for t in db.list_tickets() if t.get("status") == "rejected"]
    if rejected:
        counter["ticket_rejected"] += len(rejected)
        examples["ticket_rejected"] = [{"ticket_id": t["id"], "category": t.get("category")}
                                       for t in rejected[:5]]
    return counter, examples, high_counter


# ---------------- 进化提案质量门禁（deep2-automation） ----------------
# 旧门禁仅「Recall@5≥0.8」一条系统健康线，与提案质量无关。新门禁八规则：
# 证据量/样本可追溯/修复具体性/自动评估多指标地板/模式已知/pending
# 去重/驳回冷却/类型完备性。通过才进 pending；拦截以 gate_blocked
# 落库并带逐条原因（可审计）。自动评估地板按实测校准：Recall 1.0 /
# 引用精确率 0.2095 / Top1 0.9286 → 地板 0.8 / 0.15 / 0.7。
GENERIC_FIX = "人工复盘后制定修复"
ACTION_VERBS = ("扩大", "提高", "配置", "标注", "复盘", "更新", "补查", "强制",
                "纳入", "触发", "覆盖", "重跑", "下调", "扩至", "增加", "限制",
                "校验", "拦截", "补齐", "明示", "禁用", "启用")
FIX_TYPE_BY_PATTERN = {
    "evidence_insufficient": "playbook", "survivor_bias": "playbook",
    "price_band_misread": "playbook", "caliber_mismatch": "playbook",
    "data_quality": "data", "ticket_rejected": "prompt",
}
AUTO_EVAL_FLOORS = {"recall_at_5": 0.8, "citation_precision": 0.15,
                    "top1_hit_rate": 0.7}


def classify_fix_type(pattern: str, fix: str) -> str:
    if pattern in FIX_TYPE_BY_PATTERN:
        return FIX_TYPE_BY_PATTERN[pattern]
    fix = fix or ""
    if any(k in fix for k in ("Skill", "提示", "模板", "话术")):
        return "prompt"
    if any(k in fix for k in ("数据源", "API", "配置", "key", "KEY")):
        return "data"
    return "process"


def draft_playbook_steps(fix: str) -> list:
    """由修复文本真生成 playbook 步骤草稿：按 ；/： 分段，再按 并 拆分。"""
    fix = (fix or "").strip()
    if not fix:
        return []
    parts = []
    for seg in _re.split(r"[；;。]", fix):
        seg = seg.strip()
        if not seg:
            continue
        if "：" in seg:
            head, tail = seg.split("：", 1)
            if len(head.strip()) >= 4 and len(tail.strip()) >= 6:
                parts.extend([head.strip(), tail.strip()])
                continue
        if "并" in seg:
            left, right = seg.split("并", 1)
            if len(left.strip()) >= 6 and len(right.strip()) >= 6:
                parts.extend([left.strip(), right.strip()])
                continue
        if "，" in seg:
            left, right = seg.split("，", 1)
            if len(left.strip()) >= 6 and len(right.strip()) >= 6:
                parts.extend([left.strip(), right.strip()])
                continue
        parts.append(seg)
    return [p for p in parts if len(p) >= 4][:5]


def _fix_specificity(fix: str) -> tuple:
    fix = (fix or "").strip()
    if not fix or fix == GENERIC_FIX or fix.startswith("人工复盘"):
        return False, "修复为通用兜底文本，无可执行内容"
    if len(fix) < 20:
        return False, f"修复文本过短（{len(fix)} 字 <20），具体性不足"
    if not any(v in fix for v in ACTION_VERBS):
        return False, "修复文本无动作动词，不可执行"
    return True, f"修复具体（{len(fix)} 字，含动作动词）"


def evaluate_proposal_gate(proposal: dict, context: dict = None) -> dict:
    """提案质量门禁（纯函数）：八规则逐条判定，全部通过才放行。

    proposal: {pattern, detail:{count, high_severity_count, examples,
    suggested_fix, fix_type, draft_playbook}, auto_eval:{status, ...}}
    context: {pending_patterns: set, rejected_counts: {pattern: count}}
    返回 {passed, checks:[{rule, passed, detail}], blocked_reasons:[...]}
    """
    context = context or {}
    detail = proposal.get("detail") or {}
    auto_eval = proposal.get("auto_eval") or {}
    pattern = proposal.get("pattern") or ""
    count = int(detail.get("count") or 0)
    high = int(detail.get("high_severity_count") or 0)
    examples = detail.get("examples") or []
    fix = detail.get("suggested_fix") or ""
    fix_type = detail.get("fix_type") or classify_fix_type(pattern, fix)
    checks = []

    def add(rule, passed, msg):
        checks.append({"rule": rule, "passed": bool(passed), "detail": msg})

    add("evidence_volume", count >= 2 or high >= 1,
        f"出现 {count} 次（高严重度 {high} 次）；需 ≥2 次或含高严重度样本")
    traceable = [e for e in examples if e.get("analysis_id") or e.get("ticket_id")]
    add("traceable_examples", len(traceable) >= 1,
        f"可追溯样本 {len(traceable)} 条（须 ≥1，带 analysis_id/ticket_id）")
    spec_ok, spec_msg = _fix_specificity(fix)
    add("fix_specificity", spec_ok, spec_msg)
    floor_fails = []
    if auto_eval.get("status") != "completed":
        floor_fails.append(f"自动评估状态 {auto_eval.get('status')} ≠ completed")
    for metric, floor in AUTO_EVAL_FLOORS.items():
        val = auto_eval.get(metric)
        if not isinstance(val, (int, float)) or val < floor:
            floor_fails.append(f"{metric}={val} < 地板 {floor}")
    add("auto_eval_floor", not floor_fails,
        "；".join(floor_fails) if floor_fails else "自动评估三指标均过地板")
    known = pattern in SUGGESTED_FIXES
    custom_ok = len(traceable) >= 2 and len(fix.strip()) >= 30 and spec_ok
    add("known_pattern", known or custom_ok,
        f"模式 {pattern} {'为已知失败模式' if known else '未知模式'}"
        + ("" if known else f"；未知模式需 ≥2 可追溯样本且修复 ≥30 字（当前 {len(traceable)}/{len(fix.strip())}）"))
    pending_patterns = context.get("pending_patterns") or set()
    add("no_duplicate_pending", pattern not in pending_patterns,
        f"模式 {pattern} {'已有 pending 提案' if pattern in pending_patterns else '无 pending 重复'}")
    rejected_counts = context.get("rejected_counts") or {}
    rej_count = rejected_counts.get(pattern)
    add("rejected_cooldown", rej_count is None or count > rej_count + 1,
        f"模式曾被驳回（驳回时证据 {rej_count} 次），当前 {count} 次；"
        f"需证据实质增长（>{(rej_count or 0) + 1}）才可重提" if rej_count is not None
        else "无驳回记录")
    if fix_type == "playbook":
        draft = detail.get("draft_playbook") or {}
        steps = draft.get("steps") or []
        ok = bool(draft.get("scene")) and len(steps) >= 2 \
            and all(len(str(s).strip()) >= 6 for s in steps)
        add("type_completeness", ok,
            f"playbook 类：场景={draft.get('scene')}，步骤 {len(steps)} 步（须 ≥2 且每步 ≥6 字）")
    elif fix_type == "prompt":
        ok = any(k in fix for k in ("Skill", "提示", "模板", "话术"))
        add("type_completeness", ok,
            "提示类：修复须指名改进目标（Skill/提示/模板/话术）" + ("，已指名" if ok else "，未指名"))
    elif fix_type == "data":
        ok = any(k in fix for k in ("配置", "数据源", "API", "key", "KEY", "接入"))
        add("type_completeness", ok,
            "数据类：修复须指明配置/接入动作" + ("，已指明" if ok else "，未指明"))
    else:
        add("type_completeness", True, f"类型 {fix_type} 无额外完备性要求")
    blocked = [f"{c['rule']}: {c['detail']}" for c in checks if not c["passed"]]
    return {"passed": not blocked, "checks": checks, "blocked_reasons": blocked,
            "fix_type": fix_type}


def _proposal_context() -> dict:
    pending_patterns = {p["pattern"] for p in db.list_proposals(status="pending")}
    rejected_counts = {}
    for p in db.list_proposals(status="rejected"):
        c = int((p.get("detail") or {}).get("count") or 0)
        rejected_counts[p["pattern"]] = max(rejected_counts.get(p["pattern"], 0), c)
    return {"pending_patterns": pending_patterns, "rejected_counts": rejected_counts}


def _evolution_proposals():
    counter, examples, high_counter = _mine_failure_patterns()
    context = _proposal_context()
    blocked_existing = {(p["pattern"], int((p.get("detail") or {}).get("count") or 0))
                        for p in db.list_proposals(status="gate_blocked")}
    created, blocked = [], []
    # 自动评估（真实跑检索评估作提案门禁证据，字段可被评估门禁复核）
    from .services.knowledge import evaluate_retrieval
    retrieval = evaluate_retrieval(k=5)
    auto_eval = {"status": "completed", "runner": "retrieval_eval",
                 "recall_at_5": retrieval["recall_at_5"],
                 "citation_precision": retrieval["citation_precision"],
                 "top1_hit_rate": retrieval["top1_hit_rate"],
                 "floors": AUTO_EVAL_FLOORS,
                 "gate_passed": all(retrieval[k] >= v for k, v in AUTO_EVAL_FLOORS.items()),
                 "note": "自动评估结果（检索评估三指标地板）；合并仍须人工批准（双门禁）"}
    for pattern, count in counter.most_common():
        if pattern in context["pending_patterns"]:
            continue
        if (pattern, count) in blocked_existing:
            continue  # 同模式同证据量已拦截落库，不重复生成
        fix = SUGGESTED_FIXES.get(pattern, GENERIC_FIX)
        fix_type = classify_fix_type(pattern, fix)
        detail = {"count": count, "high_severity_count": high_counter.get(pattern, 0),
                  "examples": examples.get(pattern, [])[:5],
                  "suggested_fix": fix, "fix_type": fix_type,
                  "mining": "按 Critic 质疑 issue_type 聚类未决失败"}
        if fix_type == "playbook":
            detail["draft_playbook"] = {
                "scene": "选品分析", "title": f"{pattern} 修复打法（提案草稿）",
                "steps": draft_playbook_steps(fix)}
        proposal = {"pattern": pattern, "detail": detail, "auto_eval": auto_eval}
        gate = evaluate_proposal_gate(proposal, context)
        detail["gate"] = gate
        status = "pending" if gate["passed"] else "gate_blocked"
        pid = f"prop-{hashlib.sha256((pattern + _now()).encode()).hexdigest()[:10]}"
        db.save_proposal(pid, f"改进提案：{pattern}（出现 {count} 次）", pattern,
                         detail, auto_eval, status, _now())
        if gate["passed"]:
            created.append(pid)
            context["pending_patterns"].add(pattern)
        else:
            blocked.append({"id": pid, "pattern": pattern, "count": count,
                            "blocked_reasons": gate["blocked_reasons"]})
    return "success", {"patterns": dict(counter), "created_proposals": created,
                       "blocked_proposals": blocked,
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


def _decision_sweep():
    """M2 决策到期 sweep：观察窗口到期回填 + 有效期到期失效（不删除）。

    失败隔离：异常由 run_once 捕获落 failed 日志，调度器其余任务与
    主链路不受影响；单条回填失败在 sweep 内部逐条隔离计数。
    """
    from . import decision_records
    return "success", decision_records.sweep_due_outcomes(
        actor="automation:decision_sweep")


_RUNNERS = {
    "hotspot_scan": lambda **kw: _hotspot_scan(),
    "nightly_eval": lambda **kw: _nightly_eval(),
    "source_health": lambda **kw: _source_health(refresh=kw.get("refresh", True)),
    "failure_intake": lambda **kw: _failure_intake(),
    "evolution_proposals": lambda **kw: _evolution_proposals(),
    "analysis_reports": lambda **kw: _analysis_reports(),
    "decision_sweep": lambda **kw: _decision_sweep(),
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
