"""决策记忆记录（M2，设计文档 §4.3/4.4/4.6/4.7）。

决策记忆闭环本体：审批通过的写决策结构化登记 → 观察窗口到期按
经营数据回填实际结果 → 与预期对账流转已验证/已证伪 → 已验证且
未过期经验经 injectable_experiences 接点供 M3 反哺注入（本批不做
注入本体）。每条经验带出处（run/artifact/approval/证据引用）、
置信度与有效期；过期自动失效不删除（借 Graphiti 时序模型）；
数据未连接时回填诚实空状态，绝不编造实际结果。

借用决策（§2.2）：无现成框架承载决策结构化记录+结果回填+归因+
有效性管理，闭环本体自研；Mem0 只作 M4 非结构化事实旁路。
落账挂审批桥/草稿审批既有落库点，失败隔离计数不阻塞主链路。
"""
from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timedelta, timezone

from . import db

SCENES = ("selection", "listing", "support", "pricing", "marketing", "other")
SCENE_LABELS = {"selection": "选品", "listing": "上架", "support": "客服",
                "pricing": "定价", "marketing": "营销", "other": "其他"}
STATUSES = ("pending_observation", "verified", "falsified", "expired")
STATUS_LABELS = {"pending_observation": "待观察", "verified": "已验证",
                 "falsified": "已证伪", "expired": "已过期"}
# 观察窗口/有效期默认（天）：默认·待确认口径，决策登记时明示来源，
# 商家可在管理后台纠正；客服决策见效快，选品/上架需销售周期。
DEFAULT_OBSERVE_DAYS = {"selection": 14, "listing": 14, "support": 7,
                        "pricing": 14, "marketing": 7, "other": 14}
DEFAULT_VALID_DAYS = 90

_LINK_COLUMNS = (("run_id", "TEXT"), ("artifact_id", "TEXT"),
                 ("link_confidence", "REAL"), ("link_basis", "TEXT"))
_LINK_TABLES = ("cases", "hypotheses", "review_predictions")

_SCENE_RULES = (
    ("support", re.compile(r"support|客服|工单|ticket|回复|售后", re.I)),
    ("listing", re.compile(r"listing|上架|listing_draft|station_draft|物料|标题", re.I)),
    ("pricing", re.compile(r"pricing|定价|调价|price", re.I)),
    ("marketing", re.compile(r"marketing|营销|推广|广告|活动|优惠券|coupon", re.I)),
    ("selection", re.compile(r"selection|选品|候选|candidate|采购", re.I)),
)

# 预期指标提取：artifact/action 内容中的结构化键（中英双口径）
_EXPECTED_KEYS = {
    "expected_units": ("expected_units", "预期销量", "预计销量", "units_forecast"),
    "expected_margin_rate": ("expected_margin_rate", "预期毛利率", "预计毛利率"),
    "expected_revenue": ("expected_revenue", "预期营收", "预期销售额", "预计销售额"),
    "expected_profit": ("expected_profit", "预期利润", "预计毛利", "预期毛利"),
    "expected_return_rate_max": ("expected_return_rate", "预期退货率上限"),
}
_PRODUCT_KEYS = ("product", "product_name", "商品", "商品名", "title_product")
_HYPOTHESIS_KEYS = ("hypothesis", "假设", "rationale", "理由", "conclusion", "结论")


def _now_dt() -> datetime:
    return datetime.now(timezone.utc)


def _now() -> str:
    return _now_dt().isoformat()


def _dumps(v) -> str:
    return json.dumps(v, ensure_ascii=False, default=str)


def _loads(v, default=None):
    try:
        return json.loads(v) if v else default
    except Exception:
        return default


def _parse_dt(v):
    if not v:
        return None
    try:
        d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except Exception:
        return None


# ---------------------------------------------------------------- schema
def _cols(c, table) -> set:
    try:
        return {r[1] for r in c.execute(
            f"PRAGMA table_info({table})").fetchall()}
    except Exception:
        try:
            c.rollback()
        except Exception:
            pass
        return set()


def ensure_link_columns(c=None) -> dict:
    """存量三表补 run_id/artifact_id/link_confidence/link_basis（幂等）。
    表尚不存在时跳过并标注——其建表方（hypotheses/review）创建后会
    再调本函数补齐。返回 {table: added|exists|missing}。"""
    own = c is None
    if own:
        c = db.conn()
    out = {}
    try:
        for table in _LINK_TABLES:
            existing = _cols(c, table)
            if not existing:
                out[table] = "missing"
                continue
            added = []
            for name, decl in _LINK_COLUMNS:
                if name not in existing:
                    c.execute(
                        f"ALTER TABLE {table} ADD COLUMN {name} {decl}")
                    added.append(name)
            out[table] = "added:" + ",".join(added) if added else "exists"
        c.commit()
    finally:
        if own:
            c.close()
    return out


def _create_schema():
    c = db.conn()
    try:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS decision_records(
            decision_id TEXT PRIMARY KEY, owner_id TEXT, run_id TEXT,
            artifact_id TEXT, approval_id TEXT UNIQUE, scene TEXT,
            title TEXT, product TEXT, context_snapshot_json TEXT,
            evidence_ids_json TEXT, hypothesis TEXT, action_json TEXT,
            action_summary TEXT, approval_json TEXT,
            expected_metrics_json TEXT, observation_window_days INTEGER,
            observe_until TEXT, actual_result_json TEXT,
            attribution_confidence REAL, lesson TEXT,
            valid_from TEXT, valid_until TEXT, superseded_by TEXT,
            status TEXT DEFAULT 'pending_observation',
            deleted_at TEXT, created_at TEXT, updated_at TEXT);
        CREATE TABLE IF NOT EXISTS decision_audit(
            id TEXT PRIMARY KEY, decision_id TEXT, owner_id TEXT,
            action TEXT, actor TEXT, detail_json TEXT, created_at TEXT);
        CREATE TABLE IF NOT EXISTS decision_registration_failures(
            id TEXT PRIMARY KEY, approval_id TEXT, run_id TEXT,
            error TEXT, created_at TEXT);
        CREATE TABLE IF NOT EXISTS decision_injections(
            id TEXT PRIMARY KEY, owner_id TEXT, run_id TEXT,
            goal_excerpt TEXT, decision_ids_json TEXT,
            items_json TEXT, created_at TEXT);
        """)
        for stmt in (
            "CREATE INDEX IF NOT EXISTS idx_decision_owner_status ON decision_records(owner_id, status)",
            "CREATE INDEX IF NOT EXISTS idx_decision_observe ON decision_records(status, observe_until)",
            "CREATE INDEX IF NOT EXISTS idx_decision_run ON decision_records(run_id)",
            "CREATE INDEX IF NOT EXISTS idx_decision_audit ON decision_audit(decision_id, created_at)",
            "CREATE INDEX IF NOT EXISTS idx_decision_injections ON decision_injections(owner_id, created_at)",
        ):
            try:
                c.execute(stmt)
            except Exception:
                try:
                    c.rollback()
                except Exception:
                    pass
        c.commit()
        ensure_link_columns(c)
    finally:
        c.close()


def ensure_schema():
    from .services import perf_cache
    perf_cache.schema_once("decision_records", _create_schema)


def _audit(decision_id, owner_id, action, actor, detail=None):
    try:
        c = db.conn()
        try:
            c.execute(
                "INSERT INTO decision_audit(id, decision_id, owner_id,"
                " action, actor, detail_json, created_at)"
                " VALUES(?,?,?,?,?,?,?)",
                (f"daud_{uuid.uuid4().hex[:16]}", decision_id, owner_id,
                 action, str(actor or ""), _dumps(detail or {}), _now()))
            c.commit()
        finally:
            c.close()
    except Exception:
        pass


# ---------------------------------------------------------------- 行塑造
def _row(r) -> dict:
    d = {k: r[k] for k in r.keys()}
    return {
        "decision_id": d.get("decision_id"), "owner_id": d.get("owner_id"),
        "run_id": d.get("run_id"), "artifact_id": d.get("artifact_id"),
        "approval_id": d.get("approval_id"),
        "scene": d.get("scene") or "other",
        "scene_label": SCENE_LABELS.get(d.get("scene") or "other", "其他"),
        "title": d.get("title") or "", "product": d.get("product"),
        "context_snapshot": _loads(d.get("context_snapshot_json"), {}),
        "evidence_ids": _loads(d.get("evidence_ids_json"), []),
        "hypothesis": d.get("hypothesis") or "",
        "action": _loads(d.get("action_json"), {}),
        "action_summary": d.get("action_summary") or "",
        "approval": _loads(d.get("approval_json"), {}),
        "expected_metrics": _loads(d.get("expected_metrics_json"), {}),
        "observation_window_days": d.get("observation_window_days"),
        "observe_until": d.get("observe_until"),
        "actual_result": _loads(d.get("actual_result_json"), None),
        "attribution_confidence": d.get("attribution_confidence"),
        "lesson": d.get("lesson") or "",
        "valid_from": d.get("valid_from"), "valid_until": d.get("valid_until"),
        "superseded_by": d.get("superseded_by"),
        "status": d.get("status") or "pending_observation",
        "status_label": STATUS_LABELS.get(
            d.get("status") or "pending_observation", d.get("status")),
        "deleted_at": d.get("deleted_at"),
        "created_at": d.get("created_at"), "updated_at": d.get("updated_at"),
    }


def get_decision(decision_id: str, *, include_deleted: bool = True):
    ensure_schema()
    c = db.conn()
    try:
        r = c.execute("SELECT * FROM decision_records WHERE decision_id=?",
                      (decision_id,)).fetchone()
        if not r:
            return None
        d = _row(r)
        if d["deleted_at"] and not include_deleted:
            return None
        return d
    finally:
        c.close()


def list_decisions(owner_id: str = None, *, status: str = None,
                   scene: str = None, include_deleted: bool = False,
                   limit: int = 200) -> list:
    ensure_schema()
    c = db.conn()
    try:
        sql = "SELECT * FROM decision_records WHERE 1=1"
        params: list = []
        if owner_id:
            from . import owner_keys
            frag, vals = owner_keys.owner_in_sql("owner_id", owner_id, c)
            sql += f" AND {frag}"
            params += vals
        if status:
            sql += " AND status=?"
            params.append(status)
        if scene:
            sql += " AND scene=?"
            params.append(scene)
        if not include_deleted:
            sql += " AND deleted_at IS NULL"
        sql += " ORDER BY created_at DESC LIMIT ?"
        params.append(int(limit))
        return [_row(r) for r in c.execute(sql, params).fetchall()]
    finally:
        c.close()


# ---------------------------------------------------------------- 推断
def infer_scene(*texts) -> str:
    blob = " ".join(str(t or "") for t in texts)
    for scene, pat in _SCENE_RULES:
        if pat.search(blob):
            return scene
    return "other"


def _deep_find(obj, keys, depth=0):
    if depth > 3 or obj is None:
        return None
    if isinstance(obj, dict):
        for k in keys:
            if obj.get(k) not in (None, ""):
                return obj[k]
        for v in obj.values():
            found = _deep_find(v, keys, depth + 1)
            if found not in (None, ""):
                return found
    elif isinstance(obj, list):
        for v in obj[:10]:
            found = _deep_find(v, keys, depth + 1)
            if found not in (None, ""):
                return found
    return None


def extract_expected_metrics(*objs) -> dict:
    out = {}
    for metric, keys in _EXPECTED_KEYS.items():
        for obj in objs:
            v = _deep_find(obj, keys)
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                out[metric] = float(v)
                break
    return out


def _summarize_action(action: dict, artifact) -> str:
    tool = (action or {}).get("tool") or (action or {}).get("tool_name") \
        or (action or {}).get("kind") or ""
    msg = (action or {}).get("message") or (action or {}).get("summary") or ""
    kind = (artifact or {}).get("kind") or ""
    parts = [p for p in (str(msg).strip(), f"工具 {tool}" if tool else "",
                         f"草稿类型 {kind}" if kind else "") if p]
    return "；".join(parts)[:300] or "审批通过的写决策"


# ---------------------------------------------------------------- 落账
def register_decision(*, owner_id: str, run_id: str = None,
                      artifact_id: str = None, approval_id: str = None,
                      scene: str = None, title: str = "",
                      product: str = None, context_snapshot: dict = None,
                      evidence_ids: list = None, hypothesis: str = "",
                      action: dict = None, action_summary: str = "",
                      approval: dict = None, expected_metrics: dict = None,
                      observation_window_days: int = None,
                      valid_days: int = None, actor: str = "system",
                      decided_at: str = None) -> dict:
    """登记一条决策（approval_id 唯一幂等：重复登记返回既有记录）。"""
    ensure_schema()
    from . import owner_keys
    owner_id = owner_keys.canonical_owner_id(owner_id)
    scene = scene if scene in SCENES else infer_scene(
        title, action_summary, _dumps(action or {}))
    now = _parse_dt(decided_at) or _now_dt()
    observe_days = int(observation_window_days
                       or DEFAULT_OBSERVE_DAYS.get(scene, 14))
    valid = int(valid_days or DEFAULT_VALID_DAYS)
    decision_id = f"dec_{uuid.uuid4().hex[:16]}"
    c = db.conn()
    try:
        if approval_id:
            existing = c.execute(
                "SELECT * FROM decision_records WHERE approval_id=?",
                (approval_id,)).fetchone()
            if existing:
                return {"ok": True, "registered": False, "replayed": True,
                        "decision": _row(existing)}
        c.execute(
            "INSERT INTO decision_records(decision_id, owner_id, run_id,"
            " artifact_id, approval_id, scene, title, product,"
            " context_snapshot_json, evidence_ids_json, hypothesis,"
            " action_json, action_summary, approval_json,"
            " expected_metrics_json, observation_window_days,"
            " observe_until, actual_result_json, attribution_confidence,"
            " lesson, valid_from, valid_until, superseded_by, status,"
            " deleted_at, created_at, updated_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,NULL,NULL,'',?,?,NULL,"
            " 'pending_observation',NULL,?,?)",
            (decision_id, owner_id, run_id, artifact_id,
             approval_id, scene, str(title or "")[:300], product,
             _dumps(context_snapshot or {}), _dumps(evidence_ids or []),
             str(hypothesis or "")[:1000], _dumps(action or {}),
             str(action_summary or "")[:500], _dumps(approval or {}),
             _dumps(expected_metrics or {}), observe_days,
             (now + timedelta(days=observe_days)).isoformat(),
             now.isoformat(), (now + timedelta(days=valid)).isoformat(),
             _now(), _now()))
        c.commit()
    except Exception:
        try:
            c.rollback()
        except Exception:
            pass
        # 并发幂等：唯一键冲突时回读既有
        if approval_id:
            r = c.execute(
                "SELECT * FROM decision_records WHERE approval_id=?",
                (approval_id,)).fetchone()
            if r:
                return {"ok": True, "registered": False, "replayed": True,
                        "decision": _row(r)}
        raise
    finally:
        c.close()
    _audit(decision_id, owner_id, "registered", actor,
           {"scene": scene, "approval_id": approval_id, "run_id": run_id,
            "artifact_id": artifact_id,
            "approval_mode": (approval or {}).get("mode")})
    return {"ok": True, "registered": True, "replayed": False,
            "decision": get_decision(decision_id)}


def register_from_approval(approval: dict, *, decided_by: str,
                           decision: str = "approve",
                           execution_status: str = None,
                           source: str = "approval") -> dict:
    """从审批落库点组装决策登记：出处/证据/假设/预期/场景全量快照。"""
    from . import agent_run_store as store
    run_id = approval.get("run_id")
    artifact_id = approval.get("artifact_id")
    run = store.get_run(run_id) if run_id else None
    artifact = store.get_artifact(artifact_id) if artifact_id else None
    action = approval.get("action") or {}
    content = (artifact or {}).get("content")
    owner_id = str((run or {}).get("owner_id") or decided_by or "")
    auto = str(decided_by) == "auto_approval_mode"
    tool = action.get("tool") or action.get("tool_name") \
        or approval.get("tool_name") or ""
    scene = infer_scene(tool, action.get("kind"), (artifact or {}).get("kind"),
                        (run or {}).get("goal"), action.get("message"))
    product = _deep_find(content, _PRODUCT_KEYS) \
        or _deep_find(action, _PRODUCT_KEYS)
    if isinstance(product, (dict, list)):
        product = None
    hypothesis = _deep_find(content, _HYPOTHESIS_KEYS) \
        or _deep_find(action, _HYPOTHESIS_KEYS) or ""
    if not isinstance(hypothesis, str):
        hypothesis = _dumps(hypothesis)[:500]
    expected = extract_expected_metrics(content, action)
    evidence_ids = list((artifact or {}).get("evidence_ids") or [])
    goal = str((run or {}).get("goal") or "")
    title = (f"{SCENE_LABELS[scene]}决策："
             f"{(str(product) if product else goal[:40] or tool or '写动作')}")
    return register_decision(
        owner_id=owner_id, run_id=run_id, artifact_id=artifact_id,
        approval_id=approval.get("approval_id") or approval.get("id"),
        scene=scene, title=title,
        product=str(product)[:200] if product else None,
        context_snapshot={
            "goal": goal[:500], "tool": str(tool),
            "artifact_kind": (artifact or {}).get("kind"),
            "artifact_version": approval.get("artifact_version"),
            "artifact_hash": approval.get("artifact_hash") or "",
            "risk_level": approval.get("risk_level"),
            "expected_metrics_source": ("草稿/动作结构化字段" if expected
                                        else "未登记预期指标（草稿未给出，"
                                             "回填时无法判定验证/证伪）"),
            "observe_window_source": "默认·待确认（按场景默认天数）",
        },
        evidence_ids=evidence_ids, hypothesis=hypothesis,
        action={"tool": str(tool), "kind": action.get("kind"),
                "message": str(action.get("message") or "")[:500]},
        action_summary=_summarize_action(action, artifact),
        approval={"decision": decision, "decided_by": str(decided_by),
                  "mode": "auto" if auto else "manual",
                  "mode_label": "免审批自动批准" if auto else "人工批准",
                  "decided_at": approval.get("decided_at") or _now(),
                  "execution_status": execution_status,
                  "source": source},
        expected_metrics=expected, actor=str(decided_by),
        decided_at=approval.get("decided_at"))


def register_from_approval_safe(approval: dict, **kwargs) -> dict:
    """失败隔离版：登记异常只计数留痕，绝不阻塞审批/执行主链路。"""
    try:
        return register_from_approval(approval, **kwargs)
    except Exception as exc:
        try:
            ensure_schema()
            c = db.conn()
            try:
                c.execute(
                    "INSERT INTO decision_registration_failures"
                    "(id, approval_id, run_id, error, created_at)"
                    " VALUES(?,?,?,?,?)",
                    (f"dfail_{uuid.uuid4().hex[:16]}",
                     approval.get("approval_id") or approval.get("id"),
                     approval.get("run_id"),
                     f"{type(exc).__name__}: {str(exc)[:300]}", _now()))
                c.commit()
            finally:
                c.close()
        except Exception:
            pass
        return {"ok": False, "registered": False,
                "error": f"{type(exc).__name__}: {str(exc)[:200]}"}


def registration_stats(owner_id: str = None) -> dict:
    """登记率：已批准审批 vs 已登记决策（approval 关联）+ 失败计数。
    存量审批（M2 上线前批准）会拉低总口径，故同时给出说明。"""
    ensure_schema()
    c = db.conn()
    try:
        approved = 0
        if _cols(c, "agent_approvals"):
            approved = int(c.execute(
                "SELECT COUNT(*) FROM agent_approvals"
                " WHERE status='approved'").fetchone()[0])
        sql = ("SELECT COUNT(*) FROM decision_records"
               " WHERE approval_id IS NOT NULL AND deleted_at IS NULL")
        params: list = []
        if owner_id:
            from . import owner_keys
            frag, vals = owner_keys.owner_in_sql("owner_id", owner_id, c)
            sql += f" AND {frag}"
            params += vals
        registered = int(c.execute(sql, params).fetchone()[0])
        failures = int(c.execute(
            "SELECT COUNT(*) FROM decision_registration_failures"
        ).fetchone()[0])
        by_status = {}
        for r in c.execute(
                "SELECT status, COUNT(*) FROM decision_records"
                " WHERE deleted_at IS NULL GROUP BY status").fetchall():
            by_status[r[0]] = int(r[1])
    finally:
        c.close()
    return {
        "approved_approvals": approved, "registered_decisions": registered,
        "registration_failures": failures,
        "registration_rate": (round(min(registered, approved) / approved, 4)
                              if approved else None),
        "by_status": {STATUS_LABELS.get(k, k): v
                      for k, v in by_status.items()},
        "note": ("登记率=已登记决策/已批准审批；M2 上线前存量批准未登记"
                 "会拉低总口径，新批准应为 100%，失败计数应为 0"),
    }


# ---------------------------------------------------------------- 回填
def _judge(expected: dict, actual: dict) -> tuple:
    """预期 vs 实际对账 → (status|None, confidence, checks)。
    口径沿用 hypotheses：销量达预期 80% 达标；毛利率不低于预期-5pp；
    营收/利润达预期 80%；退货率不高于上限。无可判定项返回 None。"""
    checks = []
    def add(metric, exp, act, passed, basis):
        checks.append({"metric": metric, "expected": exp, "actual": act,
                       "passed": bool(passed), "basis": basis})
    if expected.get("expected_units") is not None \
            and actual.get("units") is not None:
        exp = float(expected["expected_units"])
        add("销量", exp, actual["units"],
            float(actual["units"]) >= exp * 0.8, "实际销量≥预期 80% 达标")
    if expected.get("expected_margin_rate") is not None \
            and actual.get("margin_rate") is not None:
        exp = float(expected["expected_margin_rate"])
        add("毛利率", exp, actual["margin_rate"],
            float(actual["margin_rate"]) >= exp - 0.05,
            "实际毛利率≥预期-5 个百分点达标")
    for key, label, act_key in (
            ("expected_revenue", "营收", "revenue"),
            ("expected_profit", "利润", "profit")):
        if expected.get(key) is not None and actual.get(act_key) is not None:
            exp = float(expected[key])
            add(label, exp, actual[act_key],
                float(actual[act_key]) >= exp * 0.8, f"实际{label}≥预期 80% 达标")
    if expected.get("expected_return_rate_max") is not None \
            and actual.get("return_rate") is not None:
        exp = float(expected["expected_return_rate_max"])
        add("退货率", exp, actual["return_rate"],
            float(actual["return_rate"]) <= exp, "实际退货率≤预期上限达标")
    if not checks:
        return None, None, checks
    passed = all(ch["passed"] for ch in checks)
    records = actual.get("matched_records") or 0
    # 归因置信度：判定项越多、样本记录越多越可信；单项小样本封顶
    conf = 0.5 + 0.1 * min(len(checks), 3) \
        + (0.15 if records >= 10 else 0.05 if records >= 3 else 0.0)
    return ("verified" if passed else "falsified"), round(min(conf, 0.95), 4), checks


def _sales_actual(product: str) -> dict:
    from .services.sales import actuals_for_product
    act = actuals_for_product(product)
    if not act.get("matched_records"):
        return {"data_status": "no_data", "matched_records": 0,
                "note": f"经营数据无「{product}」销售记录，实际结果待回填"
                        "（不编造）", "missing": act.get("missing", [])}
    margin = None
    if act.get("avg_price") and act.get("unit_cost") is not None \
            and float(act["avg_price"]) > 0:
        margin = round((float(act["avg_price"]) - float(act["unit_cost"]))
                       / float(act["avg_price"]), 4)
    profit = None
    if act.get("revenue") is not None and margin is not None:
        profit = round(float(act["revenue"]) * margin, 2)
    return {"data_status": "connected", "source": "sales_records 销售记录聚合",
            "matched_records": act.get("matched_records"),
            "units": act.get("units"), "revenue": act.get("revenue"),
            "avg_price": act.get("avg_price"),
            "return_rate": act.get("return_rate"),
            "unit_cost": act.get("unit_cost"), "margin_rate": margin,
            "profit": profit, "first_sale_date": act.get("first_sale_date"),
            "last_sale_date": act.get("last_sale_date"),
            "missing": act.get("missing", [])}


def backfill_outcome(decision_id: str, *, actor: str = "system",
                     manual_actual: dict = None, now: datetime = None) -> dict:
    """单条结果回填：人工实际值优先，否则按商品销售对账；数据未
    连接诚实空状态保持待观察；对账后流转已验证/已证伪。"""
    ensure_schema()
    dec = get_decision(decision_id, include_deleted=False)
    if not dec:
        return {"ok": False, "reason": "决策不存在或已删除"}
    now = now or _now_dt()
    if manual_actual:
        actual = {"data_status": "manual", "source": "人工录入实际结果",
                  **{k: v for k, v in manual_actual.items()
                     if isinstance(v, (int, float, str))}}
    elif dec.get("product"):
        try:
            actual = _sales_actual(str(dec["product"]))
        except Exception as exc:
            actual = {"data_status": "not_connected", "matched_records": 0,
                      "note": f"经营数据读取失败（{type(exc).__name__}），"
                              "实际结果待回填（不编造）"}
    else:
        actual = {"data_status": "not_connected", "matched_records": 0,
                  "note": "决策未关联商品，经营数据未连接，实际结果待人工"
                          "回填（不编造）"}
    actual["checked_at"] = now.isoformat()
    status, conf, checks = (None, None, [])
    if actual.get("data_status") in ("connected", "manual"):
        status, conf, checks = _judge(dec.get("expected_metrics") or {},
                                      actual)
        actual["checks"] = checks
        if status is None:
            actual["note"] = ("已回填实际结果，但预期指标缺失/无可判定项，"
                              "无法判定验证或证伪，保持待观察")
    new_status = status or dec["status"]
    # 有效期已过且仍待观察 → 已过期（不删除）；已验证/证伪结论保留
    valid_until = _parse_dt(dec.get("valid_until"))
    if new_status == "pending_observation" and valid_until \
            and valid_until < now:
        new_status = "expired"
    # 判定后自动生成经验教训（预期 vs 实际+依据）；人工教训不覆盖
    lesson = dec.get("lesson") or ""
    if status in ("verified", "falsified") and not lesson and checks:
        parts = []
        for ch in checks:
            parts.append(
                f"{ch['metric']}预期 {ch['expected']}、实际 {ch['actual']}"
                f"（{'达标' if ch['passed'] else '未达标'}，{ch['basis']}）")
        verdict = "已验证" if status == "verified" else "已证伪"
        lesson = (f"{dec.get('title') or '该决策'}："
                  + "；".join(parts)
                  + f"，判定{verdict}（归因置信度 {conf}）")[:500]
        actual["lesson_generated"] = True
    c = db.conn()
    try:
        c.execute(
            "UPDATE decision_records SET actual_result_json=?, status=?,"
            " attribution_confidence=COALESCE(?, attribution_confidence),"
            " lesson=?, updated_at=? WHERE decision_id=?",
            (_dumps(actual), new_status, conf, lesson, _now(), decision_id))
        c.commit()
    finally:
        c.close()
    _audit(decision_id, dec["owner_id"], "outcome_backfilled", actor,
           {"data_status": actual.get("data_status"),
            "from_status": dec["status"], "to_status": new_status,
            "attribution_confidence": conf,
            "checks": [{"metric": ch["metric"], "passed": ch["passed"]}
                       for ch in checks]})
    return {"ok": True, "decision": get_decision(decision_id),
            "judged": status is not None}


def sweep_due_outcomes(*, actor: str = "system",
                       now: datetime = None, limit: int = 200) -> dict:
    """到期批量：观察窗口到期回填 + 有效期到期失效（不删除）。
    定时触发由自动化/集成线挂载本函数或管理端 sweep 接口。"""
    ensure_schema()
    now = now or _now_dt()
    due = [d for d in list_decisions(status="pending_observation",
                                     limit=1000)
           if (_parse_dt(d.get("observe_until")) or now) <= now][:limit]
    results = {"checked": len(due), "verified": 0, "falsified": 0,
               "still_pending": 0, "expired": 0, "data_not_connected": 0,
               "errors": 0}
    for d in due:
        try:
            r = backfill_outcome(d["decision_id"], actor=actor, now=now)
        except Exception:
            # 失败隔离：单条回填异常不中断整轮 sweep，计数可见
            results["errors"] += 1
            continue
        dec = r.get("decision") or {}
        st = dec.get("status")
        if st == "verified":
            results["verified"] += 1
        elif st == "falsified":
            results["falsified"] += 1
        elif st == "expired":
            results["expired"] += 1
        else:
            results["still_pending"] += 1
        if (dec.get("actual_result") or {}).get("data_status") in (
                "not_connected", "no_data"):
            results["data_not_connected"] += 1
    # 已验证经验有效期到期 → 已过期（失效不删除，不再注入）
    c = db.conn()
    try:
        rows = c.execute(
            "SELECT decision_id, owner_id FROM decision_records"
            " WHERE status='verified' AND deleted_at IS NULL"
            " AND valid_until IS NOT NULL AND valid_until < ?",
            (now.isoformat(),)).fetchall()
        for r in rows:
            c.execute(
                "UPDATE decision_records SET status='expired',"
                " updated_at=? WHERE decision_id=?", (_now(), r[0]))
        c.commit()
    finally:
        c.close()
    for r in rows:
        _audit(r[0], r[1], "expired", actor,
               {"reason": "有效期到期自动失效（不删除）"})
    results["verified_expired"] = len(rows)
    results["injectable_now"] = _injectable_count(now)
    results["note"] = ("观察窗口到期已回填；数据未连接者保持待观察并诚实"
                       "标注；过期经验失效不删除；injectable_now 为当前"
                       "可反哺注入的已验证经验数（全商家）")
    return results


# ---------------------------------------------------------------- 纠正/删除
_CORRECTABLE = ("hypothesis", "lesson", "title", "product", "scene",
                "expected_metrics", "status", "valid_until",
                "observe_until", "superseded_by", "attribution_confidence")


def correct_decision(decision_id: str, *, actor: str, **fields) -> dict:
    ensure_schema()
    dec = get_decision(decision_id, include_deleted=False)
    if not dec:
        return {"ok": False, "reason": "决策不存在或已删除"}
    changes = {}
    for k, v in fields.items():
        if k in _CORRECTABLE and v is not None and dec.get(k) != v:
            changes[k] = {"from": dec.get(k), "to": v}
    if "scene" in changes and changes["scene"]["to"] not in SCENES:
        return {"ok": False, "reason": f"场景不在口径内：{changes['scene']['to']}"}
    if "status" in changes and changes["status"]["to"] not in STATUSES:
        return {"ok": False, "reason": f"状态不在口径内：{changes['status']['to']}"}
    if not changes:
        return {"ok": True, "decision": dec, "changed": []}
    col_map = {"expected_metrics": "expected_metrics_json"}
    sets, params = [], []
    for k, ch in changes.items():
        sets.append(f"{col_map.get(k, k)}=?")
        params.append(_dumps(ch["to"]) if k == "expected_metrics"
                      else ch["to"])
    sets.append("updated_at=?")
    params += [_now(), decision_id]
    c = db.conn()
    try:
        c.execute(f"UPDATE decision_records SET {', '.join(sets)}"
                  " WHERE decision_id=?", params)
        c.commit()
    finally:
        c.close()
    _audit(decision_id, dec["owner_id"], "corrected", actor,
           {"changes": {k: {"from": str(v["from"])[:200],
                            "to": str(v["to"])[:200]}
                        for k, v in changes.items()}})
    return {"ok": True, "decision": get_decision(decision_id),
            "changed": list(changes)}


def delete_decision(decision_id: str, *, actor: str) -> dict:
    ensure_schema()
    dec = get_decision(decision_id, include_deleted=False)
    if not dec:
        return {"ok": False, "reason": "决策不存在或已删除"}
    c = db.conn()
    try:
        c.execute("UPDATE decision_records SET deleted_at=?, updated_at=?"
                  " WHERE decision_id=?", (_now(), _now(), decision_id))
        c.commit()
    finally:
        c.close()
    _audit(decision_id, dec["owner_id"], "deleted", actor,
           {"title": dec["title"][:200], "status": dec["status"],
            "note": "软删：记录保留审计，不再展示/注入"})
    return {"ok": True, "decision_id": decision_id, "deleted": True}


def list_audit(owner_id: str = None, limit: int = 200) -> list:
    ensure_schema()
    c = db.conn()
    try:
        sql = "SELECT * FROM decision_audit"
        params: list = []
        if owner_id:
            from . import owner_keys
            frag, vals = owner_keys.owner_in_sql("owner_id", owner_id, c)
            sql += f" WHERE {frag}"
            params += vals
        sql += " ORDER BY created_at DESC LIMIT ?"
        params.append(int(limit))
        return [{"id": r["id"], "decision_id": r["decision_id"],
                 "owner_id": r["owner_id"], "action": r["action"],
                 "actor": r["actor"],
                 "detail": _loads(r["detail_json"], {}),
                 "created_at": r["created_at"]}
                for r in c.execute(sql, params).fetchall()]
    finally:
        c.close()


# ---------------------------------------------------------------- M3 反哺注入
INJECTION_DEFAULT_LIMIT = 5
INJECTION_HARD_LIMIT = 8
# 防污染降权（§4.6/§4.8）：auto 审批经验与经人工纠正经验降权标注，
# 人工审批且未纠正的已验证经验优先。
_AUTO_PENALTY = 0.35
_CORRECTED_PENALTY = 0.2


def _injectable_count(now: datetime = None) -> int:
    now = now or _now_dt()
    ensure_schema()
    c = db.conn()
    try:
        return int(c.execute(
            "SELECT COUNT(*) FROM decision_records"
            " WHERE status='verified' AND deleted_at IS NULL"
            " AND superseded_by IS NULL"
            " AND (valid_until IS NULL OR valid_until >= ?)",
            (now.isoformat(),)).fetchone()[0])
    finally:
        c.close()


def _corrected_ids(decision_ids: list) -> set:
    if not decision_ids:
        return set()
    c = db.conn()
    try:
        marks = ",".join("?" for _ in decision_ids)
        return {r[0] for r in c.execute(
            "SELECT DISTINCT decision_id FROM decision_audit"
            f" WHERE action='corrected' AND decision_id IN ({marks})",
            list(decision_ids)).fetchall()}
    except Exception:
        return set()
    finally:
        c.close()


def _experience_item(d: dict, *, score: float = None,
                     corrected: bool = False) -> dict:
    approval = d.get("approval") or {}
    auto = approval.get("mode") == "auto"
    flags = []
    if auto:
        flags.append("auto 批准（降权）")
    if corrected:
        flags.append("经人工纠正（降权）")
    return {
        "decision_id": d["decision_id"], "owner_id": d["owner_id"],
        "scene": d["scene"], "scene_label": d["scene_label"],
        "title": d["title"], "product": d["product"],
        "hypothesis": d["hypothesis"], "lesson": d["lesson"],
        "action_summary": d["action_summary"],
        "expected_metrics": d["expected_metrics"],
        "actual_result": d["actual_result"],
        "status": d["status"], "status_label": d["status_label"],
        "attribution_confidence": d["attribution_confidence"],
        "valid_from": d["valid_from"], "valid_until": d["valid_until"],
        "approval_mode": approval.get("mode") or "manual",
        "approval_mode_label": approval.get("mode_label")
        or ("免审批自动批准" if auto else "人工批准"),
        "flags": flags, "score": score,
        "provenance": {"run_id": d["run_id"],
                       "artifact_id": d["artifact_id"],
                       "approval_id": d["approval_id"],
                       "evidence_ids": d["evidence_ids"],
                       "created_at": d["created_at"]},
        "note": "历史决策参考（非证据）：已验证经验仅作上下文，"
                "结论仍须真实数据源取证",
    }


def injectable_experiences(owner_id: str, *, scene: str = None,
                           now: datetime = None, limit: int = 20) -> list:
    """可注入经验池：仅 status=已验证且未过期、未删除、未被取代
    （证伪/过期/待观察零注入）。owner 双读兼容迁移前文本写法。"""
    now = now or _now_dt()
    out = []
    for d in list_decisions(owner_id, status="verified", scene=scene,
                            limit=500):
        if d.get("superseded_by"):
            continue
        valid_until = _parse_dt(d.get("valid_until"))
        if valid_until and valid_until < now:
            continue
        out.append(_experience_item(d))
        if len(out) >= limit:
            break
    return out


def _goal_terms(text: str) -> set:
    text = str(text or "").lower()
    terms = set(re.findall(r"[a-z0-9]{2,}", text))
    han = re.findall(r"[\u4e00-\u9fff]+", text)
    for seg in han:
        for i in range(len(seg) - 1):
            terms.add(seg[i:i + 2])
    return terms


def recall_experiences_for_injection(owner_id: str, goal: str, *,
                                     scene: str = None,
                                     limit: int = INJECTION_DEFAULT_LIMIT,
                                     now: datetime = None) -> list:
    """M3 反哺召回：已验证经验池内按相关性排序取上限条数。

    相关性 = 场景匹配 + 关键词重叠（目标 vs 标题/商品/假设/教训）
    + 归因置信度 + 新近度；auto/纠正降权。无相关经验时仍返回
    置信度最高者？——不：关键词与场景皆不相关时返回空，诚实
    无注入，避免无关经验污染上下文（防污染）。"""
    now = now or _now_dt()
    limit = max(0, min(int(limit or INJECTION_DEFAULT_LIMIT),
                       INJECTION_HARD_LIMIT))
    if limit == 0:
        return []
    goal_scene = scene or infer_scene(goal)
    goal_terms = _goal_terms(goal)
    pool = [d for d in list_decisions(owner_id, status="verified",
                                      limit=500)
            if not d.get("superseded_by")
            and not ((_parse_dt(d.get("valid_until")) or now) < now)]
    corrected = _corrected_ids([d["decision_id"] for d in pool])
    scored = []
    for d in pool:
        blob = " ".join(str(d.get(k) or "") for k in
                        ("title", "product", "hypothesis", "lesson",
                         "action_summary"))
        overlap = len(goal_terms & _goal_terms(blob))
        scene_hit = goal_scene != "other" and d["scene"] == goal_scene
        if not overlap and not scene_hit:
            continue
        conf = d.get("attribution_confidence") or 0.5
        created = _parse_dt(d.get("created_at")) or now
        age_days = max(0.0, (now - created).total_seconds() / 86400)
        recency = 1.0 / (1.0 + age_days / 30.0)
        score = (0.45 * min(overlap, 6) / 6.0
                 + (0.25 if scene_hit else 0.0)
                 + 0.2 * float(conf) + 0.1 * recency)
        approval = d.get("approval") or {}
        if approval.get("mode") == "auto":
            score -= _AUTO_PENALTY
        is_corrected = d["decision_id"] in corrected
        if is_corrected:
            score -= _CORRECTED_PENALTY
        scored.append((round(score, 4), d, is_corrected))
    scored.sort(key=lambda t: t[0], reverse=True)
    return [_experience_item(d, score=score, corrected=corr)
            for score, d, corr in scored[:limit]]


def _ensure_injections_table(c):
    c.execute(
        "CREATE TABLE IF NOT EXISTS decision_injections("
        " id TEXT PRIMARY KEY, owner_id TEXT, run_id TEXT,"
        " goal_excerpt TEXT, decision_ids_json TEXT,"
        " items_json TEXT, created_at TEXT)")
    c.commit()


def _actual_summary(actual) -> str:
    if not isinstance(actual, dict) or not actual:
        return "实际结果未回填"
    if actual.get("data_status") in ("not_connected", "no_data"):
        return "实际结果数据未连接（未编造）"
    bits = []
    for key, label in (("units", "销量"), ("revenue", "营收"),
                       ("profit", "利润"), ("margin_rate", "毛利率"),
                       ("return_rate", "退货率")):
        if actual.get(key) is not None:
            v = actual[key]
            bits.append(f"{label} {v * 100:.1f}%" if "rate" in key
                        else f"{label} {v}")
    return "、".join(bits) or "实际结果已回填"


def format_experience_segment(items: list) -> str:
    """注入段文本：历史决策参考（非证据），每条带实际结果/状态/
    置信度/有效期/出处，auto/纠正标注随行。"""
    if not items:
        return ""
    lines = []
    for it in items:
        prov = it["provenance"]
        flag = ("；" + "、".join(it["flags"])) if it["flags"] else ""
        lines.append(
            f"- [{it['scene_label']}·{it['status_label']}] {it['title']}"
            + (f"（{it['product']}）" if it.get("product") else "")
            + f"：{it['lesson'] or it['hypothesis'] or it['action_summary']}"
            f"；{_actual_summary(it.get('actual_result'))}"
            f"；归因置信度 {it['attribution_confidence']}"
            f"；有效期至 {str(it['valid_until'] or '')[:10]}"
            f"；{it['approval_mode_label']}{flag}"
            f"（出处：决策 {it['decision_id']}"
            + (f"，来源运行 {prov['run_id']}" if prov.get("run_id") else "")
            + f"，{str(prov.get('created_at') or '')[:10]}）")
    return ("【历史决策参考（非证据）】\n"
            "以下是商家过往决策经实际结果验证的经验，仅作上下文参考，"
            "不进证据硬门，不得作为结论证据引用；本轮结论仍须用工具"
            "取证，与本轮真实数据冲突时以本轮数据为准并指出差异。\n"
            + "\n".join(lines))



def record_injection(owner_id: str, run_id: str, goal: str,
                     items: list) -> dict:
    """注入落账：decision_injections 一行 + 每条决策 injected 审计，
    出处可追溯（管理后台注入记录视图数据源）。"""
    ensure_schema()
    from . import owner_keys
    canon = owner_keys.canonical_owner_id(owner_id)
    injection_id = f"dinj_{uuid.uuid4().hex[:16]}"
    slim = [{"decision_id": it["decision_id"], "title": it["title"],
             "scene_label": it["scene_label"],
             "status_label": it["status_label"],
             "attribution_confidence": it["attribution_confidence"],
             "valid_until": it["valid_until"], "flags": it["flags"],
             "score": it.get("score"),
             "provenance": it["provenance"]} for it in items]
    c = db.conn()
    try:
        _ensure_injections_table(c)
        c.execute(
            "INSERT INTO decision_injections(id, owner_id, run_id,"
            " goal_excerpt, decision_ids_json, items_json, created_at)"
            " VALUES(?,?,?,?,?,?,?)",
            (injection_id, canon, run_id, str(goal or "")[:300],
             _dumps([it["decision_id"] for it in items]),
             _dumps(slim), _now()))
        c.commit()
    finally:
        c.close()
    for it in items:
        _audit(it["decision_id"], canon, "injected", "system",
               {"run_id": run_id, "injection_id": injection_id,
                "score": it.get("score"), "flags": it["flags"]})
    return {"injection_id": injection_id, "count": len(items)}


def list_injections(owner_id: str = None, limit: int = 100) -> list:
    ensure_schema()
    c = db.conn()
    try:
        _ensure_injections_table(c)
        sql = "SELECT * FROM decision_injections"
        params: list = []
        if owner_id:
            from . import owner_keys
            frag, vals = owner_keys.owner_in_sql("owner_id", owner_id, c)
            sql += f" WHERE {frag}"
            params += vals
        sql += " ORDER BY created_at DESC LIMIT ?"
        params.append(int(limit))
        out = []
        for r in c.execute(sql, params).fetchall():
            d = {k: r[k] for k in r.keys()}
            out.append({
                "injection_id": d["id"], "owner_id": d["owner_id"],
                "run_id": d["run_id"], "goal_excerpt": d["goal_excerpt"],
                "decision_ids": _loads(d["decision_ids_json"], []),
                "items": _loads(d["items_json"], []),
                "count": len(_loads(d["decision_ids_json"], [])),
                "created_at": d["created_at"],
                "note": "历史决策参考注入记录（非证据）"})
        return out
    finally:
        c.close()


# ---------------------------------------------------------------- 存量回填
def backfill_legacy_links(*, actor: str = "system") -> dict:
    """cases/hypotheses/review_predictions 尽力回填 run/artifact 链接。
    置信度口径：case-run 前缀 1.0 / analysis_id 命中 run 0.95 /
    经 case 继承 ×0.9 / 商品名唯一匹配决策 0.6 / 单 artifact 0.7；
    多候选歧义不猜。返回回填报告。"""
    ensure_schema()
    ensure_link_columns()
    c = db.conn()
    report: dict = {"generated_at": _now(), "tables": {}}
    try:
        run_ids = set()
        if _cols(c, "runs"):
            run_ids = {r[0] for r in c.execute(
                "SELECT run_id FROM runs").fetchall()}
        artifacts_by_run: dict = {}
        if _cols(c, "artifacts"):
            for r in c.execute(
                    "SELECT id, owner_id FROM artifacts"
                    " WHERE owner_type='agent_run'").fetchall():
                artifacts_by_run.setdefault(r[1], []).append(r[0])
        decisions_by_product: dict = {}
        for r in c.execute(
                "SELECT product, run_id, artifact_id FROM decision_records"
                " WHERE product IS NOT NULL AND product != ''"
                " AND deleted_at IS NULL").fetchall():
            decisions_by_product.setdefault(r[0], []).append((r[1], r[2]))

        def artifact_for(run_id):
            arts = artifacts_by_run.get(run_id) or []
            return arts[0] if len(arts) == 1 else None

        # ---- cases
        case_links: dict = {}
        if _cols(c, "cases"):
            rows = [dict(r) for r in c.execute(
                "SELECT id, analysis_id, keyword, run_id, artifact_id"
                " FROM cases").fetchall()]
            stats = {"total": len(rows), "linked_run": 0,
                     "linked_artifact": 0, "unlinked": 0, "ambiguous": 0,
                     "already_linked": 0}
            for row in rows:
                if row.get("run_id"):
                    stats["already_linked"] += 1
                    stats["linked_run"] += 1
                    if row.get("artifact_id"):
                        stats["linked_artifact"] += 1
                    case_links[row["id"]] = (row["run_id"],
                                             row.get("artifact_id"), 1.0)
                    continue
                run_id, conf, basis = None, None, ""
                cid = str(row["id"] or "")
                if cid.startswith("case-run-") \
                        and cid[len("case-run-"):] in run_ids:
                    run_id, conf = cid[len("case-run-"):], 1.0
                    basis = "case id 的 case-run 前缀直指来源 run"
                elif row.get("analysis_id") in run_ids:
                    run_id, conf = row["analysis_id"], 0.95
                    basis = "analysis_id 命中 runs.run_id"
                if not run_id:
                    stats["unlinked"] += 1
                    continue
                art = artifact_for(run_id)
                if len(artifacts_by_run.get(run_id) or []) > 1:
                    stats["ambiguous"] += 1
                c.execute(
                    "UPDATE cases SET run_id=?, artifact_id=?,"
                    " link_confidence=?, link_basis=? WHERE id=?",
                    (run_id, art, conf,
                     basis + ("；该 run 仅一个 artifact" if art
                              else "；artifact 多候选/无，未猜测"),
                     row["id"]))
                stats["linked_run"] += 1
                if art:
                    stats["linked_artifact"] += 1
                case_links[row["id"]] = (run_id, art, conf)
            report["tables"]["cases"] = stats
        else:
            report["tables"]["cases"] = {"total": 0, "note": "表不存在"}

        # ---- hypotheses / review_predictions（经 case 继承或商品唯一匹配）
        for table, case_col in (("hypotheses", None),
                                ("review_predictions", "case_id")):
            if not _cols(c, table):
                report["tables"][table] = {"total": 0, "note": "表不存在"}
                continue
            cols = "id, run_id, artifact_id" + (
                ", source_type, source_id, product" if table == "hypotheses"
                else ", case_id, product")
            rows = [dict(r) for r in c.execute(
                f"SELECT {cols} FROM {table}").fetchall()]
            stats = {"total": len(rows), "linked_run": 0,
                     "linked_artifact": 0, "unlinked": 0, "ambiguous": 0,
                     "already_linked": 0}
            for row in rows:
                if row.get("run_id"):
                    stats["already_linked"] += 1
                    stats["linked_run"] += 1
                    if row.get("artifact_id"):
                        stats["linked_artifact"] += 1
                    continue
                run_id = art = conf = None
                basis = ""
                case_id = row.get("case_id") if case_col else (
                    row.get("source_id")
                    if row.get("source_type") == "case" else None)
                if case_id and case_id in case_links:
                    run_id, art, base_conf = case_links[case_id]
                    conf = round(base_conf * 0.9, 4)
                    basis = f"经关联 case {case_id} 继承 run/artifact 链接"
                elif table == "hypotheses" \
                        and row.get("source_id") in run_ids:
                    run_id, conf = row["source_id"], 0.95
                    art = artifact_for(run_id)
                    basis = "source_id 命中 runs.run_id"
                elif row.get("product") \
                        and len(decisions_by_product.get(
                            row["product"]) or []) == 1:
                    run_id, art = decisions_by_product[row["product"]][0]
                    conf = 0.6
                    basis = "商品名唯一匹配已登记决策（低置信，待人工核对）"
                elif row.get("product") \
                        and len(decisions_by_product.get(
                            row["product"]) or []) > 1:
                    stats["ambiguous"] += 1
                if not run_id:
                    stats["unlinked"] += 1
                    continue
                c.execute(
                    f"UPDATE {table} SET run_id=?, artifact_id=?,"
                    " link_confidence=?, link_basis=? WHERE id=?",
                    (run_id, art, conf, basis, row["id"]))
                stats["linked_run"] += 1
                if art:
                    stats["linked_artifact"] += 1
            report["tables"][table] = stats
        c.commit()
    finally:
        c.close()
    total = sum(t.get("total", 0) for t in report["tables"].values())
    linked = sum(t.get("linked_run", 0) for t in report["tables"].values())
    report["summary"] = {
        "total_rows": total, "linked_run_rows": linked,
        "link_rate": round(linked / total, 4) if total else None,
        "note": ("尽力回填：高置信为 id 直指/命中，中置信经 case 继承，"
                 "低置信商品名唯一匹配；歧义与无线索行保持未链不猜测"),
    }
    _audit(None, None, "legacy_backfill", actor,
           {"summary": report["summary"],
            "tables": {k: {kk: vv for kk, vv in v.items()
                           if kk != "note"}
                       for k, v in report["tables"].items()}})
    return report
