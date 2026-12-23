"""E4 失败归因闭环：线上失败/低分运行 → 环节归因落表 → 聚合 → 回流候选。

设计（docs/design-eval-observability-and-memory-2026-12-22.md §3.3/§3.4/§3.7 E4）：
- 分类轴 = 任务链路环节（意图/拆解/工具/证据/结论+未知），与前端可见
  链路一一对应；budget_tripped/approval_rejected/evidence_gap 按 §3.3
  作叠加标签。离线五分类（eval runner）只服务金标失败，本模块服务
  线上 Codex 运行，两者信号优先级思想一致、不互相替代。
- 输入复用 E1 已落数据：事件真源 agent_run_events（trace span 树同源）、
  trace_scores、agent_evidence 证据账本、codex_cost_ledger、agent_approvals。
  不侵入 supervisor 主链路：E1 观测消费成功后同链路触发，失败隔离计数。
- 规则优先、模型可选：CP_ATTRIBUTION_MODEL=1 且配置模型 key 时才调用
  OpenAI 兼容端点复核分类（默认关，零 credits）；无 key/未开启诚实
  标注 model_status，绝不 mock 模型结论。
- 命名延续 Langfuse/OTel GenAI 口径（score 名复用 E1），不新引框架。
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path

from . import db

CATEGORIES = {
    "intent": {"label": "意图", "desc": "意图识别/澄清环节：目标未对齐或澄清超时"},
    "decomposition": {"label": "拆解", "desc": "问题拆解/计划环节：计划校验失败或未拆解执行"},
    "tool": {"label": "工具", "desc": "工具调用环节：工具/委托通道失败或执行停滞"},
    "evidence": {"label": "证据", "desc": "证据环节：证据供给不足、缺口未补齐或引用失效"},
    "conclusion": {"label": "结论", "desc": "结论环节：有证据但结论未收敛/未引用/被打回或审批未过"},
    "unknown": {"label": "未知", "desc": "信号不足以定位根因环节，待人工标注"},
}
TAGS = {
    "budget_tripped": "预算熔断",
    "approval_rejected": "审批驳回",
    "approval_timeout": "审批超时",
    "evidence_gap": "证据缺口",
    "delegate_unavailable": "委托不可用",
}
FINAL_STATUSES = ("completed", "failed", "cancelled", "interrupted")
HALLUCINATION_THRESHOLD = 0.5
TOOL_ERROR_THRESHOLD = 0.5

_schema_ready = None
_schema_lock = threading.Lock()
_stats = {"attributed": 0, "skipped": 0, "errors": 0, "last_error": None}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _loads(v, default=None):
    if isinstance(v, (dict, list)):
        return v
    try:
        return json.loads(v) if v else default
    except Exception:
        return default


def stats() -> dict:
    return dict(_stats)


# ---------------------------------------------------------------- schema
def ensure_attribution_schema() -> None:
    """E4 migration（幂等，SQLite/PG 双兼容；归本模块）。"""
    global _schema_ready
    from .config import db_identity
    key = (db_identity(), db.schema_generation())
    if _schema_ready == key:
        c = db.conn()
        try:
            c.execute("SELECT 1 FROM run_failure_attribution LIMIT 0")
            c.execute("SELECT 1 FROM attribution_golden_candidates LIMIT 0")
            return
        except Exception:
            try:
                c.rollback()
            except Exception:
                pass
        finally:
            c.close()
        _schema_ready = None
    with _schema_lock:
        if _schema_ready == key:
            return
        from . import agent_run_store as store
        db.init_db()
        store.ensure_schema()
        c = db.conn()
        try:
            c.executescript("""
            CREATE TABLE IF NOT EXISTS run_failure_attribution(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT NOT NULL UNIQUE REFERENCES runs(run_id),
                category TEXT NOT NULL,
                tags_json TEXT DEFAULT '[]',
                confidence REAL DEFAULT 0,
                basis TEXT DEFAULT '',
                signals_json TEXT DEFAULT '{}',
                evidence_refs_json TEXT DEFAULT '[]',
                method TEXT DEFAULT 'auto_rule',
                model_status TEXT DEFAULT 'not_configured',
                run_status TEXT DEFAULT '',
                result_quality TEXT DEFAULT '',
                source_last_seq INTEGER DEFAULT 0,
                candidate_generated INTEGER DEFAULT 0,
                created_at TEXT, updated_at TEXT);
            CREATE INDEX IF NOT EXISTS idx_run_attribution_category
                ON run_failure_attribution(category, updated_at);
            CREATE TABLE IF NOT EXISTS attribution_golden_candidates(
                candidate_id TEXT PRIMARY KEY,
                fingerprint TEXT UNIQUE,
                run_id TEXT REFERENCES runs(run_id),
                category TEXT DEFAULT '',
                goal TEXT DEFAULT '',
                expected TEXT DEFAULT '',
                basis TEXT DEFAULT '',
                status TEXT DEFAULT 'pending_review',
                created_at TEXT);
            CREATE INDEX IF NOT EXISTS idx_attr_candidates_run
                ON attribution_golden_candidates(run_id);
            """)
            c.commit()
        finally:
            c.close()
        _schema_ready = key


# ---------------------------------------------------------------- 信号
def extract_signals(bundle: dict) -> dict:
    """run bundle（E1 _load_run_bundle 形状 + scores）→ 归因信号。纯函数。"""
    run = bundle.get("run") or {}
    events = bundle.get("events") or []
    evidence = bundle.get("evidence") or []
    ledger = bundle.get("ledger") or {}
    approvals = bundle.get("approvals") or []
    scores = bundle.get("scores") or {}

    counts: dict = {}
    for e in events:
        counts[e["type"]] = counts.get(e["type"], 0) + 1

    def payloads(*types):
        return [(e["seq"], e.get("payload") or {}) for e in events
                if e["type"] in types]

    tool_events = [(e["seq"], e.get("payload") or {}) for e in events
                   if e["type"] == "item_completed"
                   and (e.get("payload") or {}).get("item_type")
                   == "mcpToolCall"]
    tool_errors = [(seq, p) for seq, p in tool_events
                   if p.get("status") in ("failed", "error")]
    conclusion_seq, conclusion = (payloads("conclusion.emitted") or
                                  [(None, {})])[-1]
    critic_rejected = payloads("critic_rejected")
    invalid_refs = sum(len(p.get("invalid_refs") or [])
                       for _, p in critic_rejected)
    downgrade = any(p.get("action") == "downgrade"
                    for _, p in critic_rejected)
    gap_events = payloads("evidence.gap_diagnosed")
    missing = conclusion.get("missing") or []
    cited = conclusion.get("evidence_ids") or []
    quality = run.get("result_quality") or conclusion.get("quality") or ""
    stop_reason = str(run.get("stop_reason") or "")

    def score(name):
        v = scores.get(name)
        return float(v) if v is not None else None

    return {
        "run_id": run.get("run_id"),
        "goal": str(run.get("goal") or "")[:500],
        "run_status": run.get("run_status") or run.get("status") or "",
        "result_quality": quality,
        "stop_reason": stop_reason[:300],
        "event_count": len(events),
        "last_seq": events[-1]["seq"] if events else 0,
        "has_intent": counts.get("intent.identified", 0) > 0,
        "input_required": counts.get("input.required", 0),
        "has_plan": counts.get("plan_updated", 0) > 0
        or counts.get("plan.updated", 0) > 0,
        "tool_calls": len(tool_events),
        "tool_errors": len(tool_errors),
        "tool_error_rate": (round(len(tool_errors) / len(tool_events), 4)
                            if tool_events else 0.0),
        "delegate_tool_started": counts.get("delegate_tool_started", 0),
        "evidence_count": len(evidence),
        "evidence_ids": [e.get("evidence_id") for e in evidence][:50],
        "cited_count": len(cited),
        "conclusion_present": conclusion_seq is not None,
        "missing_count": len(missing) if isinstance(missing, list) else 0,
        "gap_diagnosed": len(gap_events),
        "critic_rejected": len(critic_rejected),
        "critic_downgrade": downgrade,
        "critic_passed": counts.get("critic.completed", 0) > 0,
        "invalid_refs": invalid_refs,
        "approvals_approved": sum(1 for a in approvals
                                  if a.get("status") == "approved"),
        "approvals_rejected": sum(1 for a in approvals
                                  if a.get("status") == "rejected"),
        "approvals_expired": sum(1 for a in approvals
                                 if a.get("status") == "expired"),
        "approvals_pending": sum(1 for a in approvals
                                 if a.get("status") == "pending"),
        "budget_tripped": bool(ledger.get("budget_tripped"))
        or stop_reason == "budget_exceeded",
        "credits": float(ledger.get("credits") or 0),
        "hallucination_rate": score("hallucination_rate_approx"),
        "structured_failure_rate": score(
            "structured_validation_failure_rate"),
        "_seqs": {
            "tool_error": [seq for seq, _ in tool_errors][:10],
            "critic_rejected": [seq for seq, _ in critic_rejected][:10],
            "gap_diagnosed": [seq for seq, _ in gap_events][:10],
            "conclusion": conclusion_seq,
        },
    }


def eligibility(sig: dict) -> tuple[bool, list]:
    """失败/低分判定（归因分母口径）。返回 (是否归因, 触发原因)。"""
    reasons = []
    status, quality = sig["run_status"], sig["result_quality"]
    if status not in FINAL_STATUSES:
        return False, ["非终态（待审批/运行中）不归因"]
    if status in ("failed", "interrupted"):
        reasons.append(f"运行{status}")
    elif status == "cancelled" and quality != "verified":
        reasons.append("运行 cancelled 且质量非 verified")
    if quality in ("partial", "insufficient_evidence"):
        reasons.append(f"结论质量 {quality}")
    elif status == "completed" and not quality:
        reasons.append("completed 但无质量分级")
    if sig["budget_tripped"]:
        reasons.append("预算熔断")
    if sig["approvals_rejected"]:
        reasons.append("审批驳回")
    if sig["critic_downgrade"]:
        reasons.append("Critic 打回降级")
    if (sig["hallucination_rate"] or 0) >= HALLUCINATION_THRESHOLD:
        reasons.append("幻觉率近似越阈")
    if sig["tool_error_rate"] >= TOOL_ERROR_THRESHOLD and sig["tool_calls"]:
        reasons.append("工具错误率越阈")
    return bool(reasons), reasons


# ---------------------------------------------------------------- 规则
def attribute_signals(sig: dict) -> dict | None:
    """纯规则归因：信号 → {category,tags,confidence,basis,evidence_refs}。

    优先级：最早断裂环节优先（意图→拆解→工具→证据→结论），
    强信号（明确 stop_reason/账本标记）优先于弱推断。
    """
    ok, reasons = eligibility(sig)
    if not ok:
        return None
    stop = sig["stop_reason"]
    tags = []
    if sig["budget_tripped"]:
        tags.append("budget_tripped")
    if sig["approvals_rejected"] or stop in ("approval_declined",
                                              "approval_rejected"):
        tags.append("approval_rejected")
    if stop == "approval_timeout" or (
            sig["approvals_expired"] and sig["result_quality"] == "partial"):
        tags.append("approval_timeout")
    if (sig["result_quality"] == "insufficient_evidence"
            or sig["missing_count"] or sig["gap_diagnosed"]
            or stop in ("insufficient_evidence", "evidence_gap_downgraded")):
        tags.append("evidence_gap")
    if stop in ("delegate_unavailable", "delegate_failed"):
        tags.append("delegate_unavailable")

    refs = []

    def ref(kind, value, note):
        refs.append({"kind": kind, "value": value, "note": note})

    def done(category, confidence, basis):
        return {"category": category, "tags": tags,
                "confidence": confidence, "basis": basis,
                "evidence_refs": refs, "eligibility_reasons": reasons}

    if stop == "clarification_timeout" or (
            sig["input_required"] and not sig["has_plan"]
            and not sig["tool_calls"] and not sig["evidence_count"]):
        ref("stop_reason", stop or "input.required", "澄清未决即终结")
        return done("intent", 0.8,
                    "意图澄清未完成（澄清超时/待输入未决），任务未进入拆解执行")
    if stop == "plan_validation_failed":
        ref("stop_reason", stop, "计划校验失败")
        return done("decomposition", 0.85, "拆解计划未通过校验，执行未展开")
    if stop in ("delegate_unavailable", "delegate_failed") or \
            stop.startswith("execution_error"):
        ref("stop_reason", stop[:160], "委托/执行通道异常")
        return done("tool", 0.85,
                    "委托通道不可用或执行异常，工具链未正常跑通")
    if sig["tool_calls"] and sig["tool_error_rate"] >= TOOL_ERROR_THRESHOLD \
            and not sig["evidence_count"]:
        for seq in sig["_seqs"]["tool_error"]:
            ref("event_seq", seq, "工具调用失败事件")
        ref("score", "tool_error_rate", f"{sig['tool_error_rate']}")
        return done("tool", 0.8,
                    f"工具调用 {sig['tool_calls']} 次失败 "
                    f"{sig['tool_errors']} 次且无证据入账，工具环节断裂")
    if not sig["has_plan"] and not sig["tool_calls"] \
            and not sig["evidence_count"] \
            and sig["run_status"] in ("failed", "interrupted"):
        ref("event_count", sig["event_count"], "无计划/工具/证据事件")
        return done("decomposition", 0.6,
                    "运行失败且无计划、工具与证据事件，疑似拆解/启动环节未展开")
    if sig["critic_downgrade"] and sig["invalid_refs"]:
        for seq in sig["_seqs"]["critic_rejected"]:
            ref("event_seq", seq, "Critic 打回降级事件")
        ref("invalid_refs", sig["invalid_refs"], "结论引用不存在的证据")
        if "evidence_gap" not in tags:
            tags.append("evidence_gap")
        return done("evidence", 0.85,
                    f"Critic 终检发现 {sig['invalid_refs']} 条无效引用并降级，"
                    "证据链与结论引用脱节")
    if sig["result_quality"] == "insufficient_evidence" or stop in (
            "insufficient_evidence", "evidence_gap_downgraded"):
        ref("result_quality", sig["result_quality"] or stop, "证据不足分级")
        ref("evidence_count", sig["evidence_count"], "证据账本条数")
        return done("evidence", 0.9,
                    "结论质量为证据不足，证据供给未满足结论门槛")
    if not sig["evidence_count"] and sig["tool_calls"]:
        ref("evidence_count", 0, "工具已调用但证据账本为空")
        ref("tool_calls", sig["tool_calls"], "工具调用数")
        if "evidence_gap" not in tags:
            tags.append("evidence_gap")
        return done("evidence", 0.75,
                    "工具已调用但无证据入账，证据供给/入账环节断裂")
    if sig["budget_tripped"]:
        ref("score", "budget_tripped", "成本账本熔断标记")
        ref("credits", sig["credits"], "已消耗 credits")
        if sig["evidence_count"]:
            return done("conclusion", 0.7,
                        "预算熔断时已有证据但结论未收敛到 verified，"
                        "结论环节未在预算内完成")
        if "evidence_gap" not in tags:
            tags.append("evidence_gap")
        return done("evidence", 0.7, "预算熔断且证据未取齐，取证环节未完成")
    if "approval_rejected" in tags:
        ref("approvals_rejected", sig["approvals_rejected"], "审批驳回数")
        return done("conclusion", 0.8,
                    "结论/草稿被审批驳回，结论质量或口径未达商家预期")
    if "approval_timeout" in tags:
        ref("stop_reason", stop or "approval_expired", "审批超时未决")
        ref("approvals_expired", sig["approvals_expired"], "过期审批数")
        return done("conclusion", 0.65,
                    "结论/草稿已产出但审批超时未决（非取证失败），"
                    "质量停留在 partial")
    if sig["critic_rejected"]:
        for seq in sig["_seqs"]["critic_rejected"]:
            ref("event_seq", seq, "Critic 打回事件")
        return done("conclusion", 0.75,
                    "Critic 打回后结论仍未通过终检，结论环节质量不足")
    if (sig["hallucination_rate"] or 0) >= HALLUCINATION_THRESHOLD:
        ref("score", "hallucination_rate_approx",
            f"{sig['hallucination_rate']}")
        return done("conclusion", 0.7,
                    "无引用断言占比越阈，结论断言与证据引用脱节")
    if sig["missing_count"] or sig["gap_diagnosed"]:
        for seq in sig["_seqs"]["gap_diagnosed"]:
            ref("event_seq", seq, "证据缺口诊断事件")
        ref("missing_count", sig["missing_count"], "结论声明缺口数")
        return done("evidence", 0.7,
                    "结论声明证据缺口且未补齐，证据环节未闭环")
    if sig["evidence_count"] and not sig["cited_count"] \
            and sig["conclusion_present"]:
        ref("evidence_count", sig["evidence_count"], "证据账本条数")
        ref("cited_count", 0, "结论引用证据数")
        return done("conclusion", 0.65,
                    "已有证据入账但结论未引用，结论环节未使用证据链")
    if stop == "watchdog_stall":
        ref("stop_reason", stop, "看门狗停滞终止")
        return done("tool", 0.55, "运行静默停滞被看门狗终止，执行/工具环节挂起")
    if sig["result_quality"] == "partial":
        ref("result_quality", "partial", "质量分级")
        ref("evidence_count", sig["evidence_count"], "证据账本条数")
        ref("cited_count", sig["cited_count"], "结论引用证据数")
        return done("conclusion", 0.5,
                    "结论为 partial 且无更强断裂信号，暂归结论环节待人工复核")
    ref("run_status", sig["run_status"], "终态")
    ref("stop_reason", stop or "—", "终止原因")
    return done("unknown", 0.35,
                "失败/低分但信号不足以定位根因环节，待人工标注")


# ---------------------------------------------------------------- 模型可选
def model_status() -> dict:
    enabled = os.environ.get("CP_ATTRIBUTION_MODEL", "0") == "1"
    has_key = bool(os.environ.get("OPENAI_API_KEY")
                   or os.environ.get("DEEPSEEK_API_KEY"))
    if enabled and has_key:
        state, label = "enabled", "模型复核已启用"
    elif enabled:
        state, label = "not_configured", "模型复核已开启但未配置 key（规则归因）"
    else:
        state, label = "disabled", "模型复核未开启（规则归因，零 credits）"
    return {"state": state, "label": label, "enabled": enabled,
            "has_key": has_key}


def _model_refine(sig: dict, rule: dict) -> dict:
    """可选模型复核：仅 CP_ATTRIBUTION_MODEL=1 且有 key 时调用。

    失败/解析异常一律回退规则结果并标注，不伪造模型结论。
    """
    status = model_status()
    if status["state"] != "enabled":
        return {**rule, "method": "auto_rule",
                "model_status": status["state"]}
    try:
        import httpx
        if os.environ.get("OPENAI_API_KEY"):
            url = os.environ.get(
                "CP_ATTRIBUTION_MODEL_URL",
                "https://api.openai.com/v1/chat/completions")
            key, model = os.environ["OPENAI_API_KEY"], os.environ.get(
                "CP_ATTRIBUTION_MODEL_NAME", "gpt-4o-mini")
        else:
            url = os.environ.get(
                "CP_ATTRIBUTION_MODEL_URL",
                "https://api.deepseek.com/chat/completions")
            key, model = os.environ["DEEPSEEK_API_KEY"], os.environ.get(
                "CP_ATTRIBUTION_MODEL_NAME", "deepseek-chat")
        prompt = (
            "你是 Agent 失败归因员。依据信号判断根因环节，只输出 JSON："
            '{"category":"intent|decomposition|tool|evidence|conclusion|unknown",'
            '"confidence":0到1,"basis":"一句话依据"}。信号：'
            + json.dumps({k: v for k, v in sig.items()
                          if not k.startswith("_") and k != "goal"},
                         ensure_ascii=False, default=str)[:3000]
            + f"。规则初判：{rule['category']}（{rule['basis']}）")
        r = httpx.post(url, timeout=20, headers={
            "Authorization": f"Bearer {key}"}, json={
            "model": model, "temperature": 0,
            "messages": [{"role": "user", "content": prompt}]})
        r.raise_for_status()
        text = r.json()["choices"][0]["message"]["content"]
        parsed = json.loads(text[text.index("{"):text.rindex("}") + 1])
        category = parsed.get("category")
        if category not in CATEGORIES:
            raise ValueError(f"bad category {category}")
        return {**rule, "category": category,
                "confidence": float(parsed.get("confidence")
                                    or rule["confidence"]),
                "basis": str(parsed.get("basis") or rule["basis"])[:300],
                "method": "auto_model", "model_status": "enabled",
                "rule_category": rule["category"]}
    except Exception as exc:  # 模型失败回退规则，诚实标注
        return {**rule, "method": "auto_rule",
                "model_status": f"model_failed:{type(exc).__name__}"}


# ---------------------------------------------------------------- 落表
def _load_bundle(run_id: str) -> dict | None:
    from .codex_kernel.observability_adapter import _load_run_bundle
    bundle = _load_run_bundle(run_id)
    if bundle is None:
        return None
    c = db.conn()
    try:
        rows = c.execute(
            "SELECT name, value FROM trace_scores WHERE run_id=?",
            (run_id,)).fetchall()
        bundle["scores"] = {r["name"]: r["value"] for r in rows}
    except Exception:
        try:
            c.rollback()
        except Exception:
            pass
        bundle["scores"] = {}
    finally:
        c.close()
    return bundle


def attribute_run(run_id: str, force: bool = False) -> dict:
    """归因单个运行并落表（幂等：seq 水位未前进且非 force 时跳过；
    人工标注不被自动覆盖）。不合格运行不落表并说明原因。"""
    ensure_attribution_schema()
    bundle = _load_bundle(run_id)
    if bundle is None:
        return {"run_id": run_id, "attributed": False,
                "reason": "run_not_found"}
    sig = extract_signals(bundle)
    result = attribute_signals(sig)
    if result is None:
        _stats["skipped"] += 1
        return {"run_id": run_id, "attributed": False,
                "reason": "not_eligible",
                "eligibility": eligibility(sig)[1]}
    c = db.conn()
    try:
        existing = c.execute(
            "SELECT method, source_last_seq, run_status"
            " FROM run_failure_attribution WHERE run_id=?",
            (run_id,)).fetchone()
        if existing and not force:
            if existing["method"] == "manual":
                return {"run_id": run_id, "attributed": True,
                        "reason": "manual_kept"}
            if int(existing["source_last_seq"] or 0) >= sig["last_seq"] \
                    and existing["run_status"] == sig["run_status"]:
                return {"run_id": run_id, "attributed": True,
                        "reason": "already_attributed"}
    finally:
        c.close()
    result = _model_refine(sig, result)
    public_sig = {k: v for k, v in sig.items() if not k.startswith("_")}
    if result.get("rule_category"):
        public_sig["rule_category"] = result["rule_category"]
    c = db.conn()
    try:
        c.execute(
            "INSERT INTO run_failure_attribution(run_id, category,"
            " tags_json, confidence, basis, signals_json,"
            " evidence_refs_json, method, model_status, run_status,"
            " result_quality, source_last_seq, candidate_generated,"
            " created_at, updated_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,0,?,?)"
            " ON CONFLICT(run_id) DO UPDATE SET"
            " category=excluded.category, tags_json=excluded.tags_json,"
            " confidence=excluded.confidence, basis=excluded.basis,"
            " signals_json=excluded.signals_json,"
            " evidence_refs_json=excluded.evidence_refs_json,"
            " method=excluded.method,"
            " model_status=excluded.model_status,"
            " run_status=excluded.run_status,"
            " result_quality=excluded.result_quality,"
            " source_last_seq=excluded.source_last_seq,"
            " updated_at=excluded.updated_at",
            (run_id, result["category"],
             json.dumps(result["tags"], ensure_ascii=False),
             float(result["confidence"]), result["basis"],
             json.dumps(public_sig, ensure_ascii=False, default=str),
             json.dumps(result["evidence_refs"], ensure_ascii=False,
                        default=str),
             result.get("method", "auto_rule"),
             result.get("model_status", model_status()["state"]),
             sig["run_status"], sig["result_quality"], sig["last_seq"],
             _now(), _now()))
        c.commit()
    finally:
        c.close()
    _stats["attributed"] += 1
    return {"run_id": run_id, "attributed": True,
            "category": result["category"], "tags": result["tags"],
            "confidence": result["confidence"], "basis": result["basis"],
            "method": result.get("method", "auto_rule")}


def attribute_run_safe(run_id: str) -> dict:
    """E1 消费挂钩用：归因失败只计数，绝不影响观测/任务主链路。"""
    try:
        return attribute_run(run_id)
    except Exception as exc:
        _stats["errors"] += 1
        _stats["last_error"] = f"{type(exc).__name__}: {exc}"[:200]
        return {"run_id": run_id, "attributed": False,
                "reason": "attribution_error", "error": _stats["last_error"]}


def _eligible_run_ids(limit: int) -> list:
    """终态 codex 运行清单（与 E1 覆盖率分母同口径）。"""
    from .codex_kernel.observability_adapter import TERMINAL_STATUSES
    c = db.conn()
    try:
        rows = c.execute(
            "SELECT r.run_id FROM runs r"
            " LEFT JOIN codex_run_map m ON m.run_id = r.run_id"
            " WHERE r.run_status IN (?,?,?,?)"
            " AND (m.engine = 'codex' OR EXISTS ("
            "   SELECT 1 FROM agent_run_events e WHERE e.run_id = r.run_id"
            "   AND e.agent_role = 'codex_kernel'))"
            " ORDER BY r.updated_at DESC LIMIT ?",
            (*FINAL_STATUSES, int(limit))).fetchall()
        return [r["run_id"] for r in rows]
    finally:
        c.close()


def backfill(limit: int = 200) -> dict:
    """存量追赶：对终态 codex 运行逐个归因（不合格跳过，失败隔离）。"""
    ensure_attribution_schema()
    run_ids = _eligible_run_ids(limit)
    result = {"scanned": len(run_ids), "attributed": 0, "skipped": 0,
              "errors": 0}
    for run_id in run_ids:
        out = attribute_run_safe(run_id)
        if out.get("attributed"):
            result["attributed"] += 1
        elif out.get("reason") == "attribution_error":
            result["errors"] += 1
        else:
            result["skipped"] += 1
    result["aggregate"] = aggregate(limit=0)
    return result


# ---------------------------------------------------------------- 聚合
def _row_public(r: dict) -> dict:
    tags = _loads(r.get("tags_json"), []) or []
    return {
        "run_id": r["run_id"],
        "run_id_short": str(r["run_id"])[:12],
        "category": r["category"],
        "category_label": CATEGORIES.get(r["category"], {})
        .get("label", r["category"]),
        "tags": tags,
        "tag_labels": [TAGS.get(t, t) for t in tags],
        "confidence": float(r.get("confidence") or 0),
        "basis": r.get("basis") or "",
        "method": r.get("method") or "auto_rule",
        "model_status": r.get("model_status") or "",
        "run_status": r.get("run_status") or "",
        "result_quality": r.get("result_quality") or "",
        "candidate_generated": bool(r.get("candidate_generated")),
        "goal": (_loads(r.get("signals_json"), {}) or {}).get("goal", ""),
        "updated_at": r.get("updated_at"),
    }


def aggregate(limit: int = 50, category: str = "") -> dict:
    """归因分布 + 覆盖率 + 列表（真实落表聚合，零编造）。"""
    ensure_attribution_schema()
    c = db.conn()
    try:
        rows = [{k: r[k] for k in r.keys()} for r in c.execute(
            "SELECT * FROM run_failure_attribution"
            " ORDER BY updated_at DESC").fetchall()]
        eligible_total = len(_eligible_run_ids(100000))
    finally:
        c.close()
    # 覆盖率分母：终态 codex 中失败/低分者（以已归因+未归因不合格
    # 无法从表内区分，故分母=已归因数时覆盖率仅在 backfill 后为 1；
    # 这里用信号复算分母太重，改报已归因/终态总数并明示口径）
    distribution = []
    total = len(rows)
    for code, meta in CATEGORIES.items():
        n = sum(1 for r in rows if r["category"] == code)
        distribution.append({
            "category": code, "label": meta["label"], "desc": meta["desc"],
            "count": n,
            "rate": round(n / total, 4) if total else None})
    tag_counts = {t: sum(1 for r in rows
                         if t in (_loads(r.get("tags_json"), []) or []))
                  for t in TAGS}
    items = [_row_public(r) for r in rows
             if not category or r["category"] == category]
    return {
        "total_attributed": total,
        "terminal_codex_runs": eligible_total,
        "coverage_note": "分母为终态 codex 运行总数；分子为已归因的"
                         "失败/低分运行（verified 干净运行不归因，"
                         "故覆盖率不以 100% 为目标）",
        "distribution": distribution,
        "tag_counts": [{"tag": t, "label": TAGS[t], "count": n}
                       for t, n in tag_counts.items() if n],
        "model": model_status(),
        "stats": stats(),
        "items": items[:max(0, int(limit))],
        "items_total": len(items),
    }


def detail(run_id: str) -> dict | None:
    """单条归因详情 + 回放时间线入口（trace span 树摘要）。"""
    ensure_attribution_schema()
    c = db.conn()
    try:
        row = c.execute(
            "SELECT * FROM run_failure_attribution WHERE run_id=?",
            (run_id,)).fetchone()
        if row is None:
            return None
        r = {k: row[k] for k in row.keys()}
        timeline = []
        try:
            for t in c.execute(
                    "SELECT seq, event_type, agent, observation_type,"
                    " duration_ms, created_at FROM trace_events"
                    " WHERE run_id=? AND node='codex_observability'"
                    " ORDER BY seq ASC LIMIT 200", (run_id,)).fetchall():
                timeline.append({k: t[k] for k in t.keys()})
        except Exception:
            try:
                c.rollback()
            except Exception:
                pass
        scores = {}
        try:
            for s in c.execute(
                    "SELECT name, value, comment FROM trace_scores"
                    " WHERE run_id=? AND source='codex_observability'",
                    (run_id,)).fetchall():
                scores[s["name"]] = {"value": s["value"],
                                     "comment": s["comment"]}
        except Exception:
            try:
                c.rollback()
            except Exception:
                pass
    finally:
        c.close()
    out = _row_public(r)
    out["signals"] = _loads(r.get("signals_json"), {}) or {}
    out["evidence_refs"] = _loads(r.get("evidence_refs_json"), []) or []
    out["replay"] = {
        "timeline": timeline,
        "timeline_count": len(timeline),
        "scores": scores,
        "note": "时间线来自 E1 本地 trace span 树（node="
                "codex_observability），可按 seq 对照事件真源复现",
    }
    return out


# ---------------------------------------------------------------- 回流候选
EXPECTED_BY_CATEGORY = {
    "intent": "意图澄清应在预算内完成或给出明确待输入卡片，不以澄清超时终结",
    "decomposition": "拆解计划应通过校验并展开执行，失败时给出可恢复的计划修正",
    "tool": "工具/委托失败应被诊断并切换路线或给出行动卡，不静默终结",
    "evidence": "证据不足时应补查/换源/标注缺口，结论质量与证据供给一致",
    "conclusion": "结论应引用已入账证据并收敛到 verified，或明确 partial 原因与下一步",
    "unknown": "失败应产出可定位的根因信号，终态不留无信号死局",
}


def _candidates_path() -> Path:
    return Path(__file__).resolve().parent.parent / "eval" \
        / "attribution_candidates.jsonl"


def generate_candidates(run_ids: list | None = None, limit: int = 20,
                        export: bool = True) -> dict:
    """归因样本 → golden 回流候选（表 + jsonl 导出，指纹去重）。

    run_ids 为空时取最近未回流的归因样本（limit 条）。候选状态
    pending_review，入正式 golden 须人工审核。
    """
    ensure_attribution_schema()
    c = db.conn()
    try:
        if run_ids:
            marks = ",".join("?" * len(run_ids))
            rows = c.execute(
                f"SELECT * FROM run_failure_attribution"
                f" WHERE run_id IN ({marks}) ORDER BY updated_at DESC",
                list(run_ids)).fetchall()
        else:
            rows = c.execute(
                "SELECT * FROM run_failure_attribution"
                " WHERE candidate_generated = 0"
                " ORDER BY confidence DESC, updated_at DESC LIMIT ?",
                (int(limit),)).fetchall()
        rows = [{k: r[k] for k in r.keys()} for r in rows]
        added, existed = [], 0
        for r in rows:
            fp = hashlib.sha256(
                f"{r['run_id']}|{r['category']}".encode()).hexdigest()[:16]
            cand_id = f"attr-cand-{fp}"
            sig = _loads(r.get("signals_json"), {}) or {}
            cand = {
                "candidate_id": cand_id, "fingerprint": fp,
                "source_run_id": r["run_id"], "category": r["category"],
                "category_label": CATEGORIES.get(r["category"], {})
                .get("label", r["category"]),
                "tags": _loads(r.get("tags_json"), []) or [],
                "goal": sig.get("goal", ""),
                "expected": EXPECTED_BY_CATEGORY.get(
                    r["category"], EXPECTED_BY_CATEGORY["unknown"]),
                "basis": r.get("basis") or "",
                "confidence": float(r.get("confidence") or 0),
                "run_status": r.get("run_status") or "",
                "result_quality": r.get("result_quality") or "",
                "status": "pending_review", "created_at": _now(),
            }
            cur = c.execute(
                "INSERT INTO attribution_golden_candidates(candidate_id,"
                " fingerprint, run_id, category, goal, expected, basis,"
                " status, created_at) VALUES(?,?,?,?,?,?,?,?,?)"
                " ON CONFLICT(fingerprint) DO NOTHING",
                (cand_id, fp, r["run_id"], r["category"], cand["goal"],
                 cand["expected"], cand["basis"], "pending_review",
                 cand["created_at"]))
            if cur.rowcount:
                added.append(cand)
                c.execute(
                    "UPDATE run_failure_attribution"
                    " SET candidate_generated=1 WHERE run_id=?",
                    (r["run_id"],))
            else:
                existed += 1
        c.commit()
    finally:
        c.close()
    exported = 0
    if export and added:
        path = _candidates_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        known = set()
        if path.exists():
            for line in path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    known.add((_loads(line, {}) or {}).get("fingerprint"))
        with open(path, "a", encoding="utf-8") as fh:
            for cand in added:
                if cand["fingerprint"] not in known:
                    fh.write(json.dumps(cand, ensure_ascii=False) + "\n")
                    exported += 1
    return {"added": added, "added_count": len(added),
            "existed_count": existed, "exported_count": exported,
            "export_path": "backend/eval/attribution_candidates.jsonl"
            if export else None,
            "note": "候选为 pending_review，入正式 golden 须人工审核"}


def list_candidates(limit: int = 50) -> dict:
    ensure_attribution_schema()
    c = db.conn()
    try:
        rows = c.execute(
            "SELECT * FROM attribution_golden_candidates"
            " ORDER BY created_at DESC LIMIT ?",
            (int(limit),)).fetchall()
        total = c.execute(
            "SELECT COUNT(*) FROM attribution_golden_candidates"
        ).fetchone()[0]
    finally:
        c.close()
    items = []
    for r in rows:
        d = {k: r[k] for k in r.keys()}
        items.append({
            "candidate_id": d["candidate_id"],
            "source_run_id": d["run_id"],
            "category": d["category"],
            "category_label": CATEGORIES.get(d["category"], {})
            .get("label", d["category"]),
            "goal": d["goal"], "expected": d["expected"],
            "basis": d["basis"], "status": d["status"],
            "created_at": d["created_at"]})
    return {"items": items, "total": int(total)}
