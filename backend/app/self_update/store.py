"""自我更新流水线数据层（PG/SQLite 双模式，守卫式增量建表）。

表：su_scout_runs（侦察轮次）/ su_candidates（候选与评分）/
su_proposals（提案卡与状态机）/ su_integrations（集成与回滚记录）/
su_config（策略配置：周期/自动集成开关/类别开关）。
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

from .. import db

DEFAULT_CONFIG = {
    "period_days": 7,
    "auto_integrate": False,          # 自动集成默认关闭（红线）
    "auto_min_score": 80,
    "categories": ["agent_framework", "tools", "data_sources",
                   "memory", "eval", "ui_components"],
    "sandbox_timeout_s": 240,
    "max_sandbox_per_run": 4,
    "proposal_min_score": 50,
}

_TABLES = [
    """CREATE TABLE IF NOT EXISTS su_scout_runs(
        id TEXT PRIMARY KEY, trigger_kind TEXT, status TEXT,
        started_at TEXT, finished_at TEXT, detail_json TEXT)""",
    """CREATE TABLE IF NOT EXISTS su_candidates(
        id TEXT PRIMARY KEY, run_id TEXT, repo_full_name TEXT,
        category TEXT, stars INTEGER, forks INTEGER, open_issues INTEGER,
        license TEXT, pushed_at TEXT, language TEXT, description TEXT,
        html_url TEXT, score_total REAL, score_json TEXT,
        risk_level TEXT, flags_json TEXT, already_integrated INTEGER,
        created_at TEXT)""",
    """CREATE TABLE IF NOT EXISTS su_proposals(
        id TEXT PRIMARY KEY, candidate_id TEXT, repo_full_name TEXT,
        category TEXT, status TEXT, card_json TEXT, sandbox_json TEXT,
        created_at TEXT, updated_at TEXT, decided_by TEXT,
        decided_at TEXT, decision_note TEXT)""",
    """CREATE TABLE IF NOT EXISTS su_integrations(
        id TEXT PRIMARY KEY, proposal_id TEXT, repo_full_name TEXT,
        mode TEXT, version TEXT, status TEXT, regression_json TEXT,
        borrow_ref TEXT, detail_json TEXT, created_at TEXT,
        rolled_back_at TEXT)""",
    """CREATE TABLE IF NOT EXISTS su_config(
        key TEXT PRIMARY KEY, value_json TEXT, updated_at TEXT,
        updated_by TEXT)""",
]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def _dumps(v) -> str:
    return json.dumps(v, ensure_ascii=False, default=str)


def _loads(v, default=None):
    try:
        return json.loads(v) if v else default
    except Exception:
        return default


def ensure_tables(c=None) -> None:
    own = c is None
    c = c or db.conn()
    try:
        for ddl in _TABLES:
            c.execute(ddl)
        if own:
            c.commit()
    finally:
        if own:
            c.close()


# ---- 配置 -----------------------------------------------------------------

def get_config() -> dict:
    ensure_tables()
    c = db.conn()
    try:
        rows = c.execute("SELECT key, value_json FROM su_config").fetchall()
    finally:
        c.close()
    cfg = dict(DEFAULT_CONFIG)
    for r in rows:
        cfg[r[0]] = _loads(r[1], cfg.get(r[0]))
    return cfg


def set_config(patch: dict, actor: str) -> dict:
    ensure_tables()
    allowed = set(DEFAULT_CONFIG)
    clean = {k: v for k, v in (patch or {}).items() if k in allowed}
    if "period_days" in clean:
        clean["period_days"] = max(1, min(90, int(clean["period_days"])))
    if "auto_min_score" in clean:
        clean["auto_min_score"] = max(0, min(100, float(clean["auto_min_score"])))
    if "sandbox_timeout_s" in clean:
        clean["sandbox_timeout_s"] = max(30, min(900, int(clean["sandbox_timeout_s"])))
    if "max_sandbox_per_run" in clean:
        clean["max_sandbox_per_run"] = max(0, min(12, int(clean["max_sandbox_per_run"])))
    c = db.conn()
    try:
        for k, v in clean.items():
            c.execute(
                "INSERT OR REPLACE INTO su_config(key, value_json, updated_at,"
                " updated_by) VALUES(?,?,?,?)", (k, _dumps(v), _now(), actor))
        c.commit()
    finally:
        c.close()
    return get_config()


# ---- 侦察轮次与候选 --------------------------------------------------------

def create_run(trigger_kind: str) -> str:
    ensure_tables()
    rid = _id("scout")
    c = db.conn()
    try:
        c.execute("INSERT INTO su_scout_runs(id, trigger_kind, status,"
                  " started_at, finished_at, detail_json) VALUES(?,?,?,?,?,?)",
                  (rid, trigger_kind, "running", _now(), None, "{}"))
        c.commit()
    finally:
        c.close()
    return rid


def finish_run(run_id: str, status: str, detail: dict) -> None:
    c = db.conn()
    try:
        c.execute("UPDATE su_scout_runs SET status=?, finished_at=?,"
                  " detail_json=? WHERE id=?",
                  (status, _now(), _dumps(detail), run_id))
        c.commit()
    finally:
        c.close()


def add_candidate(run_id: str, cand: dict) -> str:
    cid = _id("cand")
    c = db.conn()
    try:
        c.execute(
            "INSERT INTO su_candidates(id, run_id, repo_full_name, category,"
            " stars, forks, open_issues, license, pushed_at, language,"
            " description, html_url, score_total, score_json, risk_level,"
            " flags_json, already_integrated, created_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (cid, run_id, cand["repo_full_name"], cand["category"],
             cand.get("stars", 0), cand.get("forks", 0),
             cand.get("open_issues", 0), cand.get("license") or "",
             cand.get("pushed_at") or "", cand.get("language") or "",
             (cand.get("description") or "")[:500], cand.get("html_url") or "",
             cand["score"]["total"], _dumps(cand["score"]),
             cand["score"]["risk_level"], _dumps(cand["score"]["flags"]),
             1 if cand.get("already_integrated") else 0, _now()))
        c.commit()
    finally:
        c.close()
    return cid


def _cand_row(r) -> dict:
    return {"id": r[0], "run_id": r[1], "repo_full_name": r[2],
            "category": r[3], "stars": r[4], "forks": r[5],
            "open_issues": r[6], "license": r[7], "pushed_at": r[8],
            "language": r[9], "description": r[10], "html_url": r[11],
            "score_total": r[12], "score": _loads(r[13], {}),
            "risk_level": r[14], "flags": _loads(r[15], []),
            "already_integrated": bool(r[16]), "created_at": r[17]}


_CAND_COLS = ("id, run_id, repo_full_name, category, stars, forks,"
              " open_issues, license, pushed_at, language, description,"
              " html_url, score_total, score_json, risk_level, flags_json,"
              " already_integrated, created_at")


def list_runs(limit: int = 20) -> list:
    ensure_tables()
    c = db.conn()
    try:
        rows = c.execute(
            "SELECT id, trigger_kind, status, started_at, finished_at,"
            " detail_json FROM su_scout_runs ORDER BY started_at DESC"
            " LIMIT ?", (limit,)).fetchall()
    finally:
        c.close()
    return [{"id": r[0], "trigger": r[1], "status": r[2],
             "started_at": r[3], "finished_at": r[4],
             "detail": _loads(r[5], {})} for r in rows]


def list_candidates(run_id: str | None = None, limit: int = 100) -> list:
    ensure_tables()
    c = db.conn()
    try:
        if run_id:
            rows = c.execute(
                f"SELECT {_CAND_COLS} FROM su_candidates WHERE run_id=?"
                " ORDER BY score_total DESC LIMIT ?",
                (run_id, limit)).fetchall()
        else:
            rows = c.execute(
                f"SELECT {_CAND_COLS} FROM su_candidates"
                " ORDER BY created_at DESC, score_total DESC LIMIT ?",
                (limit,)).fetchall()
    finally:
        c.close()
    return [_cand_row(r) for r in rows]


def get_candidate(cid: str) -> dict | None:
    ensure_tables()
    c = db.conn()
    try:
        r = c.execute(f"SELECT {_CAND_COLS} FROM su_candidates WHERE id=?",
                      (cid,)).fetchone()
    finally:
        c.close()
    return _cand_row(r) if r else None


# ---- 提案 ------------------------------------------------------------------

def create_proposal(candidate: dict, card: dict) -> str:
    pid = _id("prop")
    c = db.conn()
    try:
        c.execute(
            "INSERT INTO su_proposals(id, candidate_id, repo_full_name,"
            " category, status, card_json, sandbox_json, created_at,"
            " updated_at, decided_by, decided_at, decision_note)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (pid, candidate["id"], candidate["repo_full_name"],
             candidate["category"], "candidate", _dumps(card), "{}",
             _now(), _now(), None, None, None))
        c.commit()
    finally:
        c.close()
    return pid


def _prop_row(r) -> dict:
    return {"id": r[0], "candidate_id": r[1], "repo_full_name": r[2],
            "category": r[3], "status": r[4], "card": _loads(r[5], {}),
            "sandbox": _loads(r[6], {}), "created_at": r[7],
            "updated_at": r[8], "decided_by": r[9], "decided_at": r[10],
            "decision_note": r[11]}


_PROP_COLS = ("id, candidate_id, repo_full_name, category, status,"
              " card_json, sandbox_json, created_at, updated_at,"
              " decided_by, decided_at, decision_note")


def get_proposal(pid: str) -> dict | None:
    ensure_tables()
    c = db.conn()
    try:
        r = c.execute(f"SELECT {_PROP_COLS} FROM su_proposals WHERE id=?",
                      (pid,)).fetchone()
    finally:
        c.close()
    return _prop_row(r) if r else None


def list_proposals(status: str | None = None, limit: int = 100) -> list:
    ensure_tables()
    c = db.conn()
    try:
        if status:
            rows = c.execute(
                f"SELECT {_PROP_COLS} FROM su_proposals WHERE status=?"
                " ORDER BY created_at DESC LIMIT ?", (status, limit)).fetchall()
        else:
            rows = c.execute(
                f"SELECT {_PROP_COLS} FROM su_proposals"
                " ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
    finally:
        c.close()
    return [_prop_row(r) for r in rows]


def update_proposal(pid: str, **fields) -> None:
    mapping = {"status": "status", "card": "card_json",
               "sandbox": "sandbox_json", "decided_by": "decided_by",
               "decided_at": "decided_at", "decision_note": "decision_note"}
    sets, vals = [], []
    for k, v in fields.items():
        col = mapping[k]
        sets.append(f"{col}=?")
        vals.append(_dumps(v) if k in ("card", "sandbox") else v)
    sets.append("updated_at=?")
    vals.append(_now())
    vals.append(pid)
    c = db.conn()
    try:
        c.execute(f"UPDATE su_proposals SET {', '.join(sets)} WHERE id=?",
                  tuple(vals))
        c.commit()
    finally:
        c.close()


# ---- 集成记录 ---------------------------------------------------------------

def create_integration(proposal_id: str, repo: str, mode: str,
                       version: str, borrow_ref: str, detail: dict) -> str:
    iid = _id("integ")
    c = db.conn()
    try:
        c.execute(
            "INSERT INTO su_integrations(id, proposal_id, repo_full_name,"
            " mode, version, status, regression_json, borrow_ref,"
            " detail_json, created_at, rolled_back_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (iid, proposal_id, repo, mode, version, "integrating", "{}",
             borrow_ref, _dumps(detail), _now(), None))
        c.commit()
    finally:
        c.close()
    return iid


def update_integration(iid: str, **fields) -> None:
    mapping = {"status": "status", "regression": "regression_json",
               "detail": "detail_json", "rolled_back_at": "rolled_back_at",
               "version": "version"}
    sets, vals = [], []
    for k, v in fields.items():
        sets.append(f"{mapping[k]}=?")
        vals.append(_dumps(v) if k in ("regression", "detail") else v)
    vals.append(iid)
    c = db.conn()
    try:
        c.execute(f"UPDATE su_integrations SET {', '.join(sets)} WHERE id=?",
                  tuple(vals))
        c.commit()
    finally:
        c.close()


def list_integrations(limit: int = 50) -> list:
    ensure_tables()
    c = db.conn()
    try:
        rows = c.execute(
            "SELECT id, proposal_id, repo_full_name, mode, version, status,"
            " regression_json, borrow_ref, detail_json, created_at,"
            " rolled_back_at FROM su_integrations"
            " ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
    finally:
        c.close()
    return [{"id": r[0], "proposal_id": r[1], "repo_full_name": r[2],
             "mode": r[3], "version": r[4], "status": r[5],
             "regression": _loads(r[6], {}), "borrow_ref": r[7],
             "detail": _loads(r[8], {}), "created_at": r[9],
             "rolled_back_at": r[10]} for r in rows]


def integrated_repos() -> set:
    """已集成仓库全名集合（侦察时标注 already_integrated）。"""
    ensure_tables()
    c = db.conn()
    try:
        rows = c.execute(
            "SELECT DISTINCT repo_full_name FROM su_integrations"
            " WHERE status='integrated'").fetchall()
    finally:
        c.close()
    return {r[0] for r in rows}
