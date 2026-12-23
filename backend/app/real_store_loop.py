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
from datetime import datetime, timezone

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
    "label": "默认·待确认",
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
    for k in ("word_check_json", "outcome_json"):
        try:
            d[k[:-5]] = json.loads(d.pop(k) or "null")
        except Exception:
            d[k[:-5]] = None
    return d


def register_task(*, owner_id: str, surface: str, task_type: str,
                  title: str, draft_text: str, baseline_snapshot: str = "",
                  product: str = "", run_id: str = None,
                  baseline_minutes: float = None,
                  credits: float = None) -> dict:
    """登记草稿任务。baseline_snapshot=发布前现行文案快照（回滚依据）。"""
    if surface not in SURFACES:
        raise ValueError(f"surface 仅 {SURFACES}")
    if task_type not in TASK_TYPES:
        raise ValueError(f"task_type 仅 {TASK_TYPES}")
    ensure_schema()
    task_id = f"rst_{uuid.uuid4().hex[:16]}"
    wc = word_check(draft_text)
    c = db.conn()
    try:
        c.execute(
            "INSERT INTO real_store_tasks(task_id, owner_id, run_id,"
            " surface, task_type, title, product, baseline_snapshot,"
            " draft_text, status, baseline_minutes, credits,"
            " word_check_json, created_at, updated_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,'draft',?,?,?,?,?)",
            (task_id, owner_id, run_id, surface, task_type,
             desensitize(title), product, baseline_snapshot,
             desensitize(draft_text), baseline_minutes, credits,
             json.dumps(wc, ensure_ascii=False), _now(), _now()))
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
                 credits: float = None) -> dict:
    """逐项审批：词检未过拒绝；人工标记优先于自动分级（方案 §4.2）。"""
    t = get_task(task_id)
    if not t:
        raise KeyError(task_id)
    if t["status"] != "draft":
        raise ValueError(f"任务状态 {t['status']} 不可审批")
    if manual_grade and manual_grade not in GRADES:
        raise ValueError(f"manual_grade 仅 {GRADES}")
    rejected = manual_grade == "rejected"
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
            " approved_at=?, approved_by=?, updated_at=?"
            " WHERE task_id=?",
            (desensitize(final_text),
             "rejected" if grade == "rejected" else "approved",
             ag, manual_grade, grade,
             diff_ratio(t["draft_text"], final_text),
             review_seconds, baseline_minutes, credits,
             json.dumps(wc, ensure_ascii=False), _now(), actor, _now(),
             task_id))
        c.commit()
    finally:
        c.close()
    return get_task(task_id)


def register_use(task_id: str, *, used_location: str,
                 used_at: str = None) -> dict:
    """使用登记：sang 人工发布/发送后登记时间+落点才计实际使用。"""
    t = get_task(task_id)
    if not t:
        raise KeyError(task_id)
    if t["status"] != "approved":
        raise ValueError(f"任务状态 {t['status']} 不可登记使用（须先批准）")
    if not (used_location or "").strip():
        raise ValueError("used_location 必填（商品页/公告/咨询落点）")
    c = db.conn()
    try:
        c.execute(
            "UPDATE real_store_tasks SET status='used', used_at=?,"
            " used_location=?, updated_at=? WHERE task_id=?",
            (used_at or _now(), used_location.strip(), _now(), task_id))
        c.commit()
    finally:
        c.close()
    return get_task(task_id)


def backfill_outcome(task_id: str, *, outcome: dict = None,
                     note: str = "") -> dict:
    """D+7/D+14 结果回填；无结果标注原因，不编造。"""
    t = get_task(task_id)
    if not t:
        raise KeyError(task_id)
    if t["status"] not in ("used", "approved", "backfilled"):
        raise ValueError(f"任务状态 {t['status']} 不可回填")
    if not outcome and not note.strip():
        raise ValueError("outcome 与 note 至少填一项（无结果须标注原因）")
    c = db.conn()
    try:
        c.execute(
            "UPDATE real_store_tasks SET status='backfilled',"
            " outcome_json=?, outcome_note=?, updated_at=?"
            " WHERE task_id=?",
            (json.dumps(outcome or {}, ensure_ascii=False),
             note.strip(), _now(), task_id))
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
    return {
        "thresholds": THRESHOLDS,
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
