"""长期记忆写入门控（Agent-first P2，方案 §10.3）。

长期记忆只接收三类经过确认的内容，其余一律拒绝并给出理由（不静默丢弃）：

- ``verified``：经复核的结论（须带复核标记与证据引用）；
- ``receipt``：成功回执（业务动作已真实执行成功，须带回执/成功状态）；
- ``correction``：用户纠正（须标明来自用户）。

失败推测、未复核结论、过期数据、草稿与无来源内容不得写入长期记忆，
避免把一次运行的猜测静默变成下一任务的「事实」。

供 Supervisor 线（agent_supervisor / cases 接线）调用的稳定签名：

    should_write_memory(entry: dict) -> tuple[bool, str]
        entry 关键字段：kind（verified|receipt|correction|speculation|...）、
        content/conclusion、source、evidence_ids、verified/review_status、
        execution_status/receipt_id、actor_type、expires_at、stale。
        返回 (是否允许写入, 理由)。

    write_memory(entry: dict, actor: str) -> dict
        过门控后经既有通道写入：target=case → cases 表（db.save_case /
        cases.save_case_from_run）；target=playbook → playbooks 表
        （db.upsert_playbook）。同时落 agent_memory_ledger 台账，携带
        业务范围 scope、来源 source、版本 version、有效期 expires_at。
        被拒绝时返回 {"ok": False, "written": False, "reason": ...}。

    expire_memories(now: str | None = None) -> int
        把台账中已过有效期的 active 记忆标为 expired，返回新过期条数。

    list_memories(scope=None, status="active", limit=100) -> list[dict]
        按业务范围/状态查询台账（引用长期记忆前应只取 active）。
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone

from . import db

ALLOWED_KINDS = ("verified", "receipt", "correction")
REJECTED_KINDS = {
    "speculation": "失败/未证实推测不得写入长期记忆",
    "failed_speculation": "失败推测不得写入长期记忆",
    "hypothesis": "未验证假设不得写入长期记忆",
    "draft": "草稿未经确认不得写入长期记忆",
    "unverified": "未复核结论不得写入长期记忆",
    "pending_review": "待复核内容不得作为事实写入长期记忆",
}
_REVIEWED_MARKS = {"verified", "approved", "reviewed", "confirmed"}
DEFAULT_VALID_DAYS = 180


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _now_dt() -> datetime:
    return datetime.now(timezone.utc)


def _parse_dt(value):
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _create_schema():
    c = db.conn()
    try:
        c.execute("""
        CREATE TABLE IF NOT EXISTS agent_memory_ledger(
            id TEXT PRIMARY KEY,
            kind TEXT, scope TEXT, source TEXT, version TEXT,
            target_type TEXT, target_id TEXT,
            status TEXT DEFAULT 'active',
            actor TEXT, summary TEXT, entry_json TEXT,
            expires_at TEXT, created_at TEXT, updated_at TEXT)
        """)
        c.execute(
            "CREATE INDEX IF NOT EXISTS idx_memory_ledger_scope_status "
            "ON agent_memory_ledger(scope, status)")
        c.commit()
    except Exception as exc:  # PG 并发建表竞态：另一会话已建好
        if "already exists" not in str(exc).lower():
            raise
        try:
            c.rollback()
        except Exception:
            pass
    finally:
        c.close()


def ensure_schema():
    from .services import perf_cache
    perf_cache.schema_once("agent_memory_rules", _create_schema)


def _entry_content(entry: dict) -> str:
    return str(entry.get("content") or entry.get("conclusion")
               or entry.get("summary") or "").strip()


def _is_expired(entry: dict, now_dt: datetime) -> bool:
    if entry.get("stale") or entry.get("is_stale") or entry.get("data_stale"):
        return True
    expires = _parse_dt(entry.get("expires_at") or entry.get("valid_until"))
    return bool(expires and expires <= now_dt)


def should_write_memory(entry: dict) -> tuple[bool, str]:
    """长期记忆写入门控：只允许复核结论/成功回执/用户纠正。

    返回 (允许?, 理由)。拒绝理由可直接展示给调用方与用户。
    """
    if not isinstance(entry, dict) or not entry:
        return False, "记忆条目为空，拒绝写入"
    if not _entry_content(entry):
        return False, "记忆条目无内容（content/conclusion 为空），拒绝写入"
    now_dt = _now_dt()
    if _is_expired(entry, now_dt):
        return False, "数据已过期（expires_at 已过或标 stale），过期数据不得写入长期记忆"
    kind = str(entry.get("kind") or entry.get("type") or "").strip().lower()
    if kind in REJECTED_KINDS:
        return False, REJECTED_KINDS[kind]
    if kind not in ALLOWED_KINDS:
        return False, (f"未知记忆类型 kind={kind or '（缺失）'}：长期记忆只接收 "
                       "verified（复核结论）/receipt（成功回执）/correction（用户纠正）")
    if not str(entry.get("source") or "").strip():
        return False, "记忆条目缺来源 source，无来源内容不得写入长期记忆"
    if kind == "verified":
        reviewed = bool(entry.get("verified")) or (
            str(entry.get("review_status") or "").strip().lower() in _REVIEWED_MARKS)
        if not reviewed:
            return False, "结论未经复核（verified/review_status 缺失），未复核结论不得写入长期记忆"
        if not (entry.get("evidence_ids") or entry.get("evidence")):
            return False, "复核结论缺证据引用 evidence_ids，无据结论不得写入长期记忆"
        return True, "经复核且带证据引用，允许写入"
    if kind == "receipt":
        succeeded = (
            str(entry.get("execution_status") or "").strip().lower() == "succeeded"
            or bool(entry.get("receipt_id"))
            or bool(entry.get("receipt")))
        if not succeeded:
            return False, "回执未证明执行成功（execution_status≠succeeded 且无 receipt_id），拒绝写入"
        return True, "成功回执，允许写入"
    # correction：必须来自用户本人纠正
    from_user = (
        str(entry.get("actor_type") or "").strip().lower() == "user"
        or str(entry.get("source") or "").strip().lower() in
        ("user_correction", "user", "manual_correction")
        or bool(entry.get("user_correction")))
    if not from_user:
        return False, "纠正类记忆须来自用户（actor_type=user 或 source=user_correction），拒绝写入"
    return True, "用户纠正，允许写入"


def _default_target(entry: dict) -> str:
    target = str(entry.get("target") or "").strip().lower()
    if target in ("case", "playbook"):
        return target
    return "playbook" if entry.get("kind") == "correction" else "case"


def _expires_at(entry: dict) -> str:
    given = entry.get("expires_at") or entry.get("valid_until")
    if given:
        return str(given)
    days = entry.get("valid_days") or DEFAULT_VALID_DAYS
    try:
        days = int(days)
    except Exception:
        days = DEFAULT_VALID_DAYS
    return (_now_dt() + timedelta(days=max(1, days))).isoformat()


def _write_case(entry: dict, actor: str) -> str:
    from .cases import extract_keywords, save_case_from_run
    run_id = entry.get("run_id") or entry.get("analysis_id")
    question = str(entry.get("question") or entry.get("title") or _entry_content(entry)[:60])
    keyword = str(entry.get("keyword") or entry.get("scope") or "")
    conclusion = _entry_content(entry)
    if run_id:
        return save_case_from_run(
            str(run_id), question, keyword, conclusion,
            entry.get("verdict"), entry.get("confidence"))
    cid = f"case-mem-{uuid.uuid4().hex[:12]}"
    db.save_case(cid, None, question, keyword,
                 extract_keywords(question, keyword), conclusion,
                 entry.get("verdict"), entry.get("confidence"), _now())
    return cid


def _write_playbook(entry: dict, actor: str) -> str:
    from .services import knowledge
    title = str(entry.get("title") or _entry_content(entry)[:60])
    steps = entry.get("steps") or [_entry_content(entry)]
    if isinstance(steps, str):
        steps = [steps]
    pb = {
        "scene": str(entry.get("scene") or entry.get("scope") or "general"),
        "title": title,
        "steps": [str(s) for s in steps],
        "source_url": str(entry.get("source_url")
                          or f"memory://{entry.get('source', 'agent')}"),
        "source_type": str(entry.get("source_type")
                           or f"memory:{entry.get('kind')}"),
        "market": str(entry.get("market") or "both"),
        "evidence": str(entry.get("evidence_level") or "strong"),
        "origin": "user_correction" if entry.get("kind") == "correction" else "agent_memory",
        "keywords": entry.get("keywords") or knowledge.tag_keywords(
            title + " " + " ".join(str(s) for s in steps)),
    }
    existing = [p for p in db.list_playbooks(limit=500)
                if p["title"] == pb["title"] and p["source_url"] == pb["source_url"]]
    if existing:
        return str(existing[0]["id"])
    return str(db.upsert_playbook(pb, _now()))


def write_memory(entry: dict, actor: str) -> dict:
    """过门控后写入长期记忆（cases/playbooks 既有通道 + 台账）。

    entry 建议字段：kind、content/conclusion、source、scope（业务范围）、
    version、expires_at/valid_days、evidence_ids、target（case|playbook，
    缺省：correction→playbook，其余→case）、run_id/question/keyword/verdict。
    """
    allowed, reason = should_write_memory(entry)
    if not allowed:
        return {"ok": False, "written": False, "reason": reason,
                "kind": (entry or {}).get("kind")}
    ensure_schema()
    entry = dict(entry)
    target = _default_target(entry)
    expires_at = _expires_at(entry)
    scope = str(entry.get("scope") or entry.get("business_scope") or "general")
    version = str(entry.get("version") or "1")
    source = str(entry.get("source") or "")
    try:
        target_id = (_write_playbook(entry, actor) if target == "playbook"
                     else _write_case(entry, actor))
    except Exception as exc:
        return {"ok": False, "written": False,
                "reason": f"记忆写入失败: {type(exc).__name__}: {exc}",
                "kind": entry.get("kind"), "target": target}
    memory_id = f"mem_{uuid.uuid4().hex[:16]}"
    ledger_entry = {**entry, "scope": scope, "version": version,
                    "expires_at": expires_at, "target": target}
    c = db.conn()
    try:
        c.execute(
            "INSERT INTO agent_memory_ledger(id, kind, scope, source, version,"
            " target_type, target_id, status, actor, summary, entry_json,"
            " expires_at, created_at, updated_at)"
            " VALUES(?,?,?,?,?,?,?,'active',?,?,?,?,?,?)",
            (memory_id, str(entry.get("kind")), scope, source, version,
             target, str(target_id), str(actor or ""),
             _entry_content(entry)[:300],
             json.dumps(ledger_entry, ensure_ascii=False, default=str),
             expires_at, _now(), _now()))
        c.commit()
    finally:
        c.close()
    return {"ok": True, "written": True, "reason": reason,
            "memory_id": memory_id, "kind": entry.get("kind"),
            "target": target, "target_type": target,
            "target_id": str(target_id), "scope": scope, "source": source,
            "version": version, "expires_at": expires_at,
            "status": "active", "actor": actor}


def record_memory_write(entry: dict, actor: str, target_type: str,
                        target_id: str) -> dict:
    """为已经由调用方经既有通道完成的写入补记台账（门控须先行通过）。

    供 delivery_sediment 等已有确定性写入路径使用：先
    should_write_memory(entry) 过门控，再执行原写入，最后本函数落
    台账（scope/source/version/expires_at），与 write_memory 同口径。
    """
    ensure_schema()
    entry = dict(entry or {})
    expires_at = _expires_at(entry)
    scope = str(entry.get("scope") or entry.get("business_scope") or "general")
    version = str(entry.get("version") or "1")
    c = db.conn()
    try:
        existing = c.execute(
            "SELECT id, expires_at FROM agent_memory_ledger"
            " WHERE target_type=? AND target_id=? AND kind=? AND source=?"
            " AND status='active' LIMIT 1",
            (str(target_type), str(target_id), str(entry.get("kind") or ""),
             str(entry.get("source") or ""))).fetchone()
        if existing is not None:
            return {"memory_id": existing[0], "scope": scope,
                    "version": version, "expires_at": existing[1],
                    "status": "active", "already_recorded": True}
    finally:
        c.close()
    memory_id = f"mem_{uuid.uuid4().hex[:16]}"
    c = db.conn()
    try:
        c.execute(
            "INSERT INTO agent_memory_ledger(id, kind, scope, source, version,"
            " target_type, target_id, status, actor, summary, entry_json,"
            " expires_at, created_at, updated_at)"
            " VALUES(?,?,?,?,?,?,?,'active',?,?,?,?,?,?)",
            (memory_id, str(entry.get("kind") or ""), scope,
             str(entry.get("source") or ""), version, str(target_type),
             str(target_id), str(actor or ""),
             _entry_content(entry)[:300],
             json.dumps({**entry, "scope": scope, "version": version,
                         "expires_at": expires_at},
                        ensure_ascii=False, default=str),
             expires_at, _now(), _now()))
        c.commit()
    finally:
        c.close()
    return {"memory_id": memory_id, "scope": scope, "version": version,
            "expires_at": expires_at, "status": "active"}


def _ledger_row(r) -> dict:
    return {"memory_id": r["id"], "id": r["id"], "kind": r["kind"],
            "scope": r["scope"], "source": r["source"],
            "version": r["version"], "target_type": r["target_type"],
            "target_id": r["target_id"], "status": r["status"],
            "actor": r["actor"], "summary": r["summary"],
            "expires_at": r["expires_at"], "created_at": r["created_at"],
            "updated_at": r["updated_at"]}


def list_memories(scope: str = None, status: str = "active",
                  limit: int = 100) -> list:
    """查询记忆台账；引用长期记忆前应取 status=active 并尊重 scope。"""
    ensure_schema()
    c = db.conn()
    try:
        sql = "SELECT * FROM agent_memory_ledger WHERE 1=1"
        params = []
        if status:
            sql += " AND status=?"
            params.append(status)
        if scope:
            sql += " AND scope=?"
            params.append(scope)
        sql += " ORDER BY created_at DESC LIMIT ?"
        params.append(int(limit))
        return [_ledger_row(r) for r in c.execute(sql, params).fetchall()]
    finally:
        c.close()


def expire_memories(now: str = None) -> int:
    """把已过有效期的 active 记忆标为 expired，返回新过期条数。"""
    ensure_schema()
    now_dt = _parse_dt(now) or _now_dt()
    now_iso = now_dt.isoformat()
    c = db.conn()
    try:
        rows = c.execute(
            "SELECT id, expires_at FROM agent_memory_ledger"
            " WHERE status='active'").fetchall()
        expired_ids = []
        for r in rows:
            expires = _parse_dt(r["expires_at"])
            if expires and expires <= now_dt:
                expired_ids.append(r["id"])
        for mid in expired_ids:
            c.execute(
                "UPDATE agent_memory_ledger SET status='expired',"
                " updated_at=? WHERE id=? AND status='active'",
                (now_iso, mid))
        c.commit()
        return len(expired_ids)
    finally:
        c.close()
