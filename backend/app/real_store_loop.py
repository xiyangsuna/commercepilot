"""真实店铺最小闭环（链路 A）系统侧薄层。

方案 docs/plan-real-store-minimal-loop-2026-12-23.md：草稿登记→逐项
审批（锁定，见 codex_kernel.approval_mode）→sang 人工发布/发送→使用
登记→D+7/D+14 回填。只写内部表，不写链动小铺外部状态、不代操作、
不索取店铺密码/cookie；调价/退款类只出建议草稿。阈值默认·待确认。
"""
from __future__ import annotations

import difflib
import hashlib
import json
import re
import statistics
import uuid
from datetime import datetime, timedelta, timezone

from . import db

SURFACES = ("listing", "support")
TASK_TYPES = ("title", "description", "announcement", "faq",
              "aftersale_template", "support_reply", "price_advice",
              "stock_advice", "other")
GRADES = ("direct", "minor", "major", "rejected")
# 平台敏感词（方案 §2.1/§5.4）：词检未过不得批准
SENSITIVE_WORDS = ("chatgpt", "gpt")
# 阈值默认·待确认（方案 §4.1，sang 可随时改）
THRESHOLDS = {
    "draft_tasks_min": 20, "used_min": 10, "window_days": 14,
    "direct_minor_rate_min": 0.70, "median_credits_max": 12,
    "batch_credits_max": 300, "severe_escapes_max": 0,
    "backfill_rate_min": 0.80, "saved_minutes_median_min": 0,
    "rollback_minutes_max": 10,
    "label": "默认·待确认",
}
# 冻结协议（首样本前置门禁，2026-12-23）：样本=登记的全部真实草稿，
# 跳过/否决必须登记原因且计入分母披露，防只挑成功样本；T0=首个
# 证据完整实际使用的 used_at，D+7/D+14 自 T0 起算；草稿与事前预测
# 登记即锁定不可改；无使用落点证据不计真实使用。
_EXTRA_COLUMNS = {
    "skip_reason": "TEXT", "decision_reason": "TEXT",
    "edit_seconds": "REAL", "publish_seconds": "REAL",
    "model_id": "TEXT", "prompt_version": "TEXT",
    "input_snapshot_json": "TEXT", "prediction_json": "TEXT",
    "prediction_locked_at": "TEXT", "draft_hash": "TEXT",
    "baseline_date": "TEXT", "baseline_source": "TEXT",
    "baseline_method": "TEXT", "platform": "TEXT",
    "external_id": "TEXT", "external_url": "TEXT",
    "truth_json": "TEXT", "truth_source": "TEXT",
    "severe_escape": "INTEGER DEFAULT 0", "rollback_minutes": "REAL",
}
def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _create_schema() -> None:
    c = db.conn()
    try:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS real_store_tasks(
            task_id TEXT PRIMARY KEY, owner_id TEXT, run_id TEXT,
            surface TEXT, task_type TEXT, title TEXT, product TEXT,
            baseline_snapshot TEXT, draft_text TEXT, final_text TEXT,
            status TEXT DEFAULT 'draft',
            auto_grade TEXT, manual_grade TEXT, grade TEXT,
            diff_ratio REAL, baseline_minutes REAL, review_seconds REAL,
            credits REAL, word_check_json TEXT,
            approved_at TEXT, approved_by TEXT,
            used_at TEXT, used_location TEXT,
            outcome_json TEXT, outcome_note TEXT,
            created_at TEXT, updated_at TEXT);
        CREATE INDEX IF NOT EXISTS idx_real_store_owner
            ON real_store_tasks(owner_id, status);
        """)
        cols = {r[1] for r in c.execute(
            "PRAGMA table_info(real_store_tasks)").fetchall()}
        for name, decl in _EXTRA_COLUMNS.items():
            if name not in cols:
                c.execute(
                    f"ALTER TABLE real_store_tasks ADD COLUMN {name} {decl}")
        c.commit()
    finally:
        c.close()


def ensure_schema() -> None:
    # 与 decision_records 同款：schema_once 键含 db 代次，PG 测试隔离
    # 每测 DROP 非核心懒建表+递增代次后自动重建；自有布尔标志会在
    # 删表后误判就绪（CI #127 real_store_tasks 不存在）。
    from .services import perf_cache
    perf_cache.schema_once("real_store_tasks", _create_schema)


def desensitize(text: str) -> str:
    """买家信息脱敏：邮箱/长数字串（订单号/账号）截断+哈希，不存明文。"""
    if not text:
        return text or ""

    def _mask(m):
        v = m.group(0)
        return f"{v[:3]}***#{hashlib.sha256(v.encode()).hexdigest()[:6]}"

    text = re.sub(r"[\w.+-]+@[\w-]+\.[\w.]+", _mask, text)
    text = re.sub(r"\d{10,}", _mask, text)
    return text


def word_check(text: str) -> dict:
    low = (text or "").lower()
    hits = [w for w in SENSITIVE_WORDS if w in low]
    return {"ok": not hits, "hits": hits}


def _row(r) -> dict:
    d = {k: r[k] for k in r.keys()}
    for k in ("word_check_json", "outcome_json", "input_snapshot_json",
              "prediction_json", "truth_json"):
        try:
            d[k[:-5]] = json.loads(d.pop(k) or "null")
        except Exception:
            d[k[:-5]] = None
    return d


def register_task(*, owner_id: str, surface: str, task_type: str,
                  title: str, draft_text: str, baseline_snapshot: str = "",
                  product: str = "", run_id: str = None,
                  baseline_minutes: float = None,
                  credits: float = None, model_id: str = "",
                  prompt_version: str = "", input_snapshot: dict = None,
                  prediction: dict = None, baseline_date: str = "",
                  baseline_source: str = "",
                  baseline_method: str = "") -> dict:
    """登记草稿任务并冻结：草稿哈希/模型/提示词版本/输入快照/事前
    预测登记即锁定，结果后不可改预测。baseline_* 为盘点基线字段。"""
    if surface not in SURFACES:
        raise ValueError(f"surface 仅 {SURFACES}")
    if task_type not in TASK_TYPES:
        raise ValueError(f"task_type 仅 {TASK_TYPES}")
    ensure_schema()
    task_id = f"rst_{uuid.uuid4().hex[:16]}"
    wc = word_check(draft_text)
    c = db.conn()
    try:
        draft_clean = desensitize(draft_text)
        c.execute(
            "INSERT INTO real_store_tasks(task_id, owner_id, run_id,"
            " surface, task_type, title, product, baseline_snapshot,"
            " draft_text, status, baseline_minutes, credits,"
            " word_check_json, created_at, updated_at, model_id,"
            " prompt_version, input_snapshot_json, prediction_json,"
            " prediction_locked_at, draft_hash, baseline_date,"
            " baseline_source, baseline_method)"
            " VALUES(?,?,?,?,?,?,?,?,?,'draft',?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (task_id, owner_id, run_id, surface, task_type,
             desensitize(title), product, baseline_snapshot,
             draft_clean, baseline_minutes, credits,
             json.dumps(wc, ensure_ascii=False), _now(), _now(),
             model_id, prompt_version,
             json.dumps(input_snapshot or {}, ensure_ascii=False),
             json.dumps(prediction or {}, ensure_ascii=False), _now(),
             hashlib.sha256(draft_clean.encode()).hexdigest(),
             baseline_date, baseline_source, baseline_method))
        c.commit()
    finally:
        c.close()
    return get_task(task_id)


def get_task(task_id: str):
    ensure_schema()
    c = db.conn()
    try:
        r = c.execute("SELECT * FROM real_store_tasks WHERE task_id=?",
                      (task_id,)).fetchone()
        return _row(r) if r else None
    finally:
        c.close()


def list_tasks(owner_id: str = None, status: str = None,
               limit: int = 200) -> list:
    ensure_schema()
    q = "SELECT * FROM real_store_tasks WHERE 1=1"
    args = []
    if owner_id:
        q += " AND owner_id=?"; args.append(owner_id)
    if status:
        q += " AND status=?"; args.append(status)
    q += " ORDER BY created_at DESC LIMIT ?"
    args.append(max(1, min(limit, 500)))
    c = db.conn()
    try:
        return [_row(r) for r in c.execute(q, args).fetchall()]
    finally:
        c.close()


def diff_ratio(draft: str, final: str) -> float:
    """修改字符占比：1-相似度（difflib），零修改=0。"""
    if draft == final:
        return 0.0
    return round(1 - difflib.SequenceMatcher(None, draft, final).ratio(), 4)


def auto_grade(draft: str, final: str) -> str:
    r = diff_ratio(draft, final)
    if r == 0:
        return "direct"
    return "minor" if r <= 0.20 else "major"


def approve_task(task_id: str, *, final_text: str, actor: str,
                 manual_grade: str = None, review_seconds: float = None,
                 baseline_minutes: float = None,
                 credits: float = None, decision_reason: str = "",
                 edit_seconds: float = None,
                 publish_seconds: float = None) -> dict:
    """逐项审批：词检未过拒绝；人工标记优先；否决须登记原因；
    审核/编辑/发布耗时分开记（review/edit/publish_seconds）。"""
    t = get_task(task_id)
    if not t:
        raise KeyError(task_id)
    if t["status"] != "draft":
        raise ValueError(f"任务状态 {t['status']} 不可审批")
    if manual_grade and manual_grade not in GRADES:
        raise ValueError(f"manual_grade 仅 {GRADES}")
    rejected = manual_grade == "rejected"
    if rejected and not decision_reason.strip():
        raise ValueError("否决须登记原因（decision_reason），防只挑成功样本")
    wc = word_check(final_text)
    if not rejected and not wc["ok"]:
        raise ValueError(f"敏感词词检未过：{wc['hits']}，不得批准")
    ag = "rejected" if rejected else auto_grade(t["draft_text"], final_text)
    grade = manual_grade or ag
    c = db.conn()
    try:
        c.execute(
            "UPDATE real_store_tasks SET final_text=?, status=?,"
            " auto_grade=?, manual_grade=?, grade=?, diff_ratio=?,"
            " review_seconds=COALESCE(?,review_seconds),"
            " baseline_minutes=COALESCE(?,baseline_minutes),"
            " credits=COALESCE(?,credits), word_check_json=?,"
            " approved_at=?, approved_by=?, updated_at=?,"
            " decision_reason=?,"
            " edit_seconds=COALESCE(?,edit_seconds),"
            " publish_seconds=COALESCE(?,publish_seconds)"
            " WHERE task_id=?",
            (desensitize(final_text),
             "rejected" if grade == "rejected" else "approved",
             ag, manual_grade, grade,
             diff_ratio(t["draft_text"], final_text),
             review_seconds, baseline_minutes, credits,
             json.dumps(wc, ensure_ascii=False), _now(), actor, _now(),
             decision_reason.strip(), edit_seconds, publish_seconds,
             task_id))
        c.commit()
    finally:
        c.close()
    return get_task(task_id)


def skip_task(task_id: str, *, reason: str) -> dict:
    """跳过登记：不计入使用分母但计入披露，防只挑成功样本。"""
    t = get_task(task_id)
    if not t:
        raise KeyError(task_id)
    if t["status"] not in ("draft", "approved"):
        raise ValueError(f"任务状态 {t['status']} 不可跳过")
    if not reason.strip():
        raise ValueError("跳过须登记原因（reason）")
    c = db.conn()
    try:
        c.execute("UPDATE real_store_tasks SET status='skipped',"
                  " skip_reason=?, updated_at=? WHERE task_id=?",
                  (reason.strip(), _now(), task_id))
        c.commit()
    finally:
        c.close()
    return get_task(task_id)


def amend_prediction(task_id: str, prediction: dict) -> dict:
    """冻结协议：事前预测登记即锁定，结果后不可改。"""
    raise ValueError("事前预测已冻结锁定，不可修改（防事后改预测）")


def register_use(task_id: str, *, used_location: str,
                 used_at: str = None, platform: str = "",
                 external_id: str = "", external_url: str = "") -> dict:
    """使用登记：须落点证据（平台+商品/消息ID或链接+实际发布时间），
    无落点证据不计真实使用。"""
    t = get_task(task_id)
    if not t:
        raise KeyError(task_id)
    if t["status"] != "approved":
        raise ValueError(f"任务状态 {t['status']} 不可登记使用（须先批准）")
    if not (used_location or "").strip():
        raise ValueError("used_location 必填（商品页/公告/咨询落点）")
    if not platform.strip() or not (external_id.strip()
                                     or external_url.strip()):
        raise ValueError("使用落点证据必填：platform + external_id/external_url"
                         "，无落点不计真实使用")
    c = db.conn()
    try:
        c.execute(
            "UPDATE real_store_tasks SET status='used', used_at=?,"
            " used_location=?, updated_at=?, platform=?, external_id=?,"
            " external_url=? WHERE task_id=?",
            (used_at or _now(), used_location.strip(), _now(),
             platform.strip(), external_id.strip(), external_url.strip(),
             task_id))
        c.commit()
    finally:
        c.close()
    return get_task(task_id)


def backfill_outcome(task_id: str, *, outcome: dict = None,
                     note: str = "", truth: dict = None,
                     truth_source: str = "", severe_escape: bool = False,
                     rollback_minutes: float = None) -> dict:
    """D+7/D+14 回填；外部真值（订单/退款/转化）须来自平台原始记录
    并标注 truth_source；严重逃逸与回滚耗时一并登记。"""
    t = get_task(task_id)
    if not t:
        raise KeyError(task_id)
    if t["status"] not in ("used", "approved", "backfilled"):
        raise ValueError(f"任务状态 {t['status']} 不可回填")
    if not outcome and not note.strip() and not truth:
        raise ValueError("outcome 与 note 至少填一项（无结果须标注原因）")
    if truth and not truth_source.strip():
        raise ValueError("外部真值须标注 truth_source（平台原始记录来源）")
    c = db.conn()
    try:
        c.execute(
            "UPDATE real_store_tasks SET status='backfilled',"
            " outcome_json=?, outcome_note=?, updated_at=?, truth_json=?,"
            " truth_source=?, severe_escape=?,"
            " rollback_minutes=COALESCE(?,rollback_minutes)"
            " WHERE task_id=?",
            (json.dumps(outcome or {}, ensure_ascii=False),
             note.strip(), _now(),
             json.dumps(truth or {}, ensure_ascii=False),
             truth_source.strip(), 1 if severe_escape else 0,
             rollback_minutes, task_id))
        c.commit()
    finally:
        c.close()
    return get_task(task_id)


def _median(xs):
    return round(statistics.median(xs), 4) if xs else None


def dashboard(owner_id: str = None) -> dict:
    """看板聚合：样本/使用/修改率分面/节省时间/成本/阈值对照。"""
    tasks = list_tasks(owner_id=owner_id, limit=500)
    approved = [t for t in tasks if t["grade"] in GRADES]
    used = [t for t in tasks if t["status"] in ("used", "backfilled")]

    def rate(rows):
        if not rows:
            return None
        good = sum(1 for t in rows if t["grade"] in ("direct", "minor"))
        return round(good / len(rows), 4)

    credits = [t["credits"] for t in tasks if t["credits"] is not None]
    saved = [t["baseline_minutes"] - t["review_seconds"] / 60
             for t in approved
             if t["baseline_minutes"] is not None
             and t["review_seconds"] is not None]
    skipped = [t for t in tasks if t["status"] == "skipped"]
    used_ev = [t for t in used if t.get("platform")
               and (t.get("external_id") or t.get("external_url"))]
    t0 = min((t["used_at"] for t in used_ev if t["used_at"]), default=None)
    def _due(days):
        if not t0:
            return None
        try:
            return (datetime.fromisoformat(t0)
                    + timedelta(days=days)).isoformat()
        except ValueError:
            return None
    backfilled_n = sum(1 for t in tasks if t["status"] == "backfilled")
    backfill_rate = (round(backfilled_n / len(used), 4) if used else None)
    severe = sum(1 for t in tasks if t.get("severe_escape"))
    rollbacks = [t["rollback_minutes"] for t in tasks
                 if t.get("rollback_minutes") is not None]
    saved_med = _median(saved)
    credits_med = _median(credits)
    credits_tot = round(sum(credits), 4) if credits else 0
    dm_rate = rate(approved)
    def chk(key, label, value, threshold, ok):
        return {"key": key, "label": label, "value": value,
                "threshold": threshold,
                "pass": None if value is None else bool(ok)}
    exit_checks = [
        chk("draft_tasks", "草稿样本量", len(tasks),
            THRESHOLDS["draft_tasks_min"],
            len(tasks) >= THRESHOLDS["draft_tasks_min"]),
        chk("used_tasks", "实际使用（证据完整）", len(used_ev),
            THRESHOLDS["used_min"],
            len(used_ev) >= THRESHOLDS["used_min"]),
        chk("backfill_rate", "回填率", backfill_rate,
            THRESHOLDS["backfill_rate_min"],
            backfill_rate is not None
            and backfill_rate >= THRESHOLDS["backfill_rate_min"]),
        chk("direct_minor_rate", "直接+小改率", dm_rate,
            THRESHOLDS["direct_minor_rate_min"],
            dm_rate is not None
            and dm_rate >= THRESHOLDS["direct_minor_rate_min"]),
        chk("saved_minutes_median", "节省时间中位(分钟)", saved_med,
            THRESHOLDS["saved_minutes_median_min"],
            saved_med is not None
            and saved_med >= THRESHOLDS["saved_minutes_median_min"]),
        chk("credits_median", "单次成本中位(credits)", credits_med,
            THRESHOLDS["median_credits_max"],
            credits_med is not None
            and credits_med <= THRESHOLDS["median_credits_max"]),
        chk("credits_total", "批次成本(credits)", credits_tot,
            THRESHOLDS["batch_credits_max"],
            credits_tot <= THRESHOLDS["batch_credits_max"]),
        chk("severe_escapes", "严重逃逸", severe,
            THRESHOLDS["severe_escapes_max"],
            severe <= THRESHOLDS["severe_escapes_max"]),
        chk("rollback_minutes_max", "回滚耗时上限(分钟)",
            max(rollbacks) if rollbacks else None,
            THRESHOLDS["rollback_minutes_max"],
            bool(rollbacks)
            and max(rollbacks) <= THRESHOLDS["rollback_minutes_max"]),
    ]
    # 下一步清单（登记/回填体验）：按状态计数给可执行动作，不编造
    _st = {}
    for t in tasks:
        _st[t["status"]] = _st.get(t["status"], 0) + 1
    next_actions = []
    if not tasks:
        next_actions.append({"action": "register_draft", "count": 0,
                             "label": "登记第一条真实草稿（盘点基线+自写耗时）"})
    if _st.get("draft"):
        next_actions.append({"action": "approve", "count": _st["draft"],
                             "label": "逐项审批待审草稿（跳过/否决须登记原因）"})
    if _st.get("approved"):
        next_actions.append({"action": "register_use", "count": _st["approved"],
                             "label": "人工发布/发送后登记落点（平台+ID/链接+发布时间）"})
    if _st.get("used"):
        next_actions.append({"action": "backfill", "count": _st["used"],
                             "label": "D+7/D+14 回填外部真值（标注 truth_source）",
                             "d7_due": _due(7), "d14_due": _due(14)})
    return {
        "next_actions": next_actions,
        "thresholds": THRESHOLDS,
        "protocol": {
            "sample_definition": "登记的全部真实草稿；跳过/否决登记原因"
                                 "并披露，不只挑成功样本",
            "t0": t0, "d7_due": _due(7), "d14_due": _due(14),
            "window_started": t0 is not None,
            "skipped_tasks": len(skipped),
            "used_with_evidence": len(used_ev),
            "backfill_rate": backfill_rate,
            "severe_escapes": severe,
            "exit_checks": exit_checks,
            "exit_ready": all(c["pass"] for c in exit_checks),
        },
        "draft_tasks": len(tasks),
        "approved_tasks": len(approved),
        "used_tasks": len(used),
        "backfilled_tasks": sum(1 for t in tasks
                                if t["status"] == "backfilled"),
        "direct_minor_rate": rate(approved),
        "direct_minor_rate_by_surface": {
            s: rate([t for t in approved if t["surface"] == s])
            for s in SURFACES},
        "grade_counts": {g: sum(1 for t in approved if t["grade"] == g)
                         for g in GRADES},
        "median_diff_ratio": _median(
            [t["diff_ratio"] for t in approved
             if t["diff_ratio"] is not None]),
        "saved_minutes_median": _median(saved),
        "saved_minutes_total": round(sum(saved), 2) if saved else None,
        "saved_sample": len(saved),
        "credits_median": _median(credits),
        "credits_p90": (round(sorted(credits)[
            min(len(credits) - 1, int(len(credits) * 0.9))], 4)
            if credits else None),
        "credits_total": round(sum(credits), 4) if credits else 0,
        "note": "样本为真实登记计数；合成/历史回填不计入。"
                "阈值默认·待确认。",
    }
