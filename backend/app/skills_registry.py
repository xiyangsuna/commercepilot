"""Skill 注册表（v0.3，书 Ch2 Agent Skills / Ch4 Skill Hub）。

Skill = 版本化能力包：backend/skills/<name>/manifest.json
（版本/工具集/提示要点/迷你评估用例 ≥3 条）。渐进式披露：元数据常驻
列表，正文（提示要点+用例）按需加载；分析图加载时 trace 记录名+版本。
"""
import json
from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import JSONResponse

SKILLS_DIR = Path(__file__).resolve().parent.parent / "skills"
REQUIRED_FIELDS = ("name", "version", "tools", "prompt_points", "eval_cases")
MIN_EVAL_CASES = 3


def _load_manifest(path: Path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as e:
        return None, f"manifest 解析失败: {e}"
    missing = [f for f in REQUIRED_FIELDS if f not in data]
    if missing:
        return None, f"manifest 缺字段: {missing}"
    if len(data.get("eval_cases", [])) < MIN_EVAL_CASES:
        return None, f"评估用例不足 {MIN_EVAL_CASES} 条"
    return data, None


def list_skills() -> list:
    """元数据列表（渐进披露第一层）：名/版本/标题/工具集/用例数。"""
    out = []
    if not SKILLS_DIR.exists():
        return out
    for d in sorted(SKILLS_DIR.iterdir()):
        mf = d / "manifest.json"
        if not mf.exists():
            continue
        data, err = _load_manifest(mf)
        if data is None:
            out.append({"name": d.name, "valid": False, "error": err})
            continue
        out.append({"name": data["name"], "version": data["version"],
                    "title": data.get("title", ""), "description": data.get("description", ""),
                    "category": data.get("category", ""), "tools": data["tools"],
                    "eval_case_count": len(data["eval_cases"]), "valid": True})
    return out


def load_skill(name: str):
    """按需加载完整 Skill（提示要点 + 评估用例）。不存在返回 None。"""
    mf = SKILLS_DIR / name / "manifest.json"
    if not mf.exists():
        return None
    data, err = _load_manifest(mf)
    if data is None:
        return {"name": name, "valid": False, "error": err}
    return {**data, "valid": True}


def skill_prompt(skill: dict) -> str:
    """把技能提示要点渲染为可注入上下文的文本（正文按需加载）。"""
    if not skill or not skill.get("valid"):
        return ""
    pts = "；".join(skill.get("prompt_points", []))
    return f"[{skill['name']} v{skill['version']}] {pts}"


def run_skill_eval(skill: dict) -> dict:
    """迷你评估：离线确定性执行技能自带用例，返回通过率（供评估报告引用）。

    用例按技能类型分派到确定性服务函数；未知形态记 skipped 不冒充通过。
    """
    if not skill or not skill.get("valid"):
        return {"skill": (skill or {}).get("name"), "passed": 0, "total": 0,
                "skipped": 0, "details": [], "error": "skill 无效"}
    details = []
    passed = skipped = 0
    for case in skill["eval_cases"]:
        inp, exp = case.get("input", {}), case.get("expect", {})
        ok, note = _run_case(skill["name"], inp, exp)
        if ok is None:
            skipped += 1
            details.append({"case": case["id"], "status": "skipped", "note": note})
        elif ok:
            passed += 1
            details.append({"case": case["id"], "status": "passed", "note": note})
        else:
            details.append({"case": case["id"], "status": "failed", "note": note})
    total = len(skill["eval_cases"])
    return {"skill": skill["name"], "version": skill["version"],
            "passed": passed, "total": total, "skipped": skipped,
            "pass_rate": round(passed / total, 4) if total else 0.0,
            "details": details}


def _run_case(skill_name, inp, exp):
    try:
        if skill_name == "selection-scoring":
            if "price_cny" in inp:
                from .services.selection import calc_profit
                r = calc_profit(inp["price_cny"], inp["cost_cny"], 5, 0.08, 0.1, 0.08, 0.5, 10000)
                return (r["margin_rate"] > 0) == exp.get("margin_positive", True), f"margin={r['margin_rate']:.3f}"
            from .services.selection import analyze
            # 技能迷你评估走离线种子模式保证确定性；真实路径无数据时返回
            # insufficient_data，不适合作为评分逻辑的回归用例
            r = analyze(inp.get("keyword", ""), inp.get("market", "both"), 10000, use_real=False)
            cands = r.get("candidates", [])
            if exp.get("has_scores") and not (cands and cands[0].get("scores")):
                return False, "无评分"
            if cands and cands[0].get("verdict") not in exp.get("verdict_in", ["go", "watch", "no_go"]):
                return False, f"verdict={cands[0].get('verdict')}"
            return bool(cands), f"candidates={len(cands)}"
        if skill_name == "support-returns":
            from .services.support import classify
            cat, _, _, _ = classify(inp.get("text", ""))
            return cat == exp.get("category"), f"category={cat}"
        if skill_name == "hotspot-interpretation":
            from .services.hotspots import top_hotspots
            items = top_hotspots(inp.get("market", "all"), inp.get("limit", 5))
            if exp.get("has_velocity"):
                return all("velocity" in i for i in items), f"items={len(items)}"
            if exp.get("has_corroboration"):
                return all("corroboration_score" in i for i in items), f"items={len(items)}"
            return bool(items), f"items={len(items)}"
        if skill_name == "competitor-teardown":
            from .agents.analysis_graph import run_analysis
            r = run_analysis(inp.get("question", ""), "both")
            kinds = {c.get("kind") for c in r.get("claims", [])}
            for k in exp.get("claim_kinds_include", []):
                if k not in kinds:
                    return False, f"缺 claim kind {k}，实际 {sorted(kinds)}"
            if exp.get("has_claims") and not r.get("claims"):
                return False, "无 claims"
            return True, f"claims={len(r.get('claims', []))}"
    except Exception as e:
        return False, f"{type(e).__name__}: {e}"
    return None, "未知技能用例形态"


# ---- API（router 由协调者在 main.py 接线）----
router = APIRouter(tags=["skills"])


@router.get("/api/skills")
def skills_list():
    items = list_skills()
    return {"items": items, "total": len(items)}


@router.get("/api/skills/{name}")
def skill_one(name: str):
    s = load_skill(name)
    if s is None:
        return JSONResponse(status_code=404, content={"error": {"code": "not_found", "message": f"Skill {name} 不存在"}})
    return s


@router.post("/api/skills/{name}/eval")
def skill_eval(name: str):
    s = load_skill(name)
    if s is None:
        return JSONResponse(status_code=404, content={"error": {"code": "not_found", "message": f"Skill {name} 不存在"}})
    return run_skill_eval(s)


# ---- Agent-first P2：manifest 版本固定与约束执行（方案 §10.3）----
# 运行在启动时把技能 manifest 快照固定到 agent_skill_pins，并同步写入
# runs.config_snapshot 的 skills 段；运行中技能文件变更只影响新运行，
# 在跑运行经 load_skill_for_run 读固定快照。enforce_skill_tools 按固定
# manifest 的 tools 限制可用工具集（超限剔除并落 agent_skill_enforcement_log）；
# validate_skill_output 按 manifest 的 validation 规则（缺省时由 eval_cases
# 期望键派生结构规则）做领域验证。
import hashlib
import uuid
from datetime import datetime, timezone


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _create_pin_schema():
    from . import db
    c = db.conn()
    try:
        c.execute("""
        CREATE TABLE IF NOT EXISTS agent_skill_pins(
            run_id TEXT, skill_name TEXT, version TEXT,
            manifest_json TEXT, manifest_hash TEXT, pinned_at TEXT,
            PRIMARY KEY(run_id, skill_name))
        """)
        c.execute("""
        CREATE TABLE IF NOT EXISTS agent_skill_enforcement_log(
            id TEXT PRIMARY KEY, skill_name TEXT, version TEXT,
            requested_json TEXT, allowed_json TEXT, removed_json TEXT,
            reason TEXT, created_at TEXT)
        """)
        c.commit()
    except Exception as exc:  # PG 并发建表竞态
        if "already exists" not in str(exc).lower():
            raise
        try:
            c.rollback()
        except Exception:
            pass
    finally:
        c.close()


def ensure_pin_schema():
    from .services import perf_cache
    perf_cache.schema_once("agent_skill_pins", _create_pin_schema)


def _manifest_hash(manifest: dict) -> str:
    raw = json.dumps(manifest, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _sync_run_config_snapshot(run_id: str, pinned: dict) -> bool:
    """把固定版本写入 runs.config_snapshot 的 skills 段（运行不存在则跳过）。"""
    try:
        from . import agent_run_store as store
        from . import db
        run = store.get_run(run_id)
        if run is None:
            return False
        snap = dict(run.get("config_snapshot") or {})
        skills_seg = dict(snap.get("skills") or {})
        for name, info in pinned.items():
            skills_seg.setdefault(name, info)
        snap["skills"] = skills_seg
        c = db.conn()
        try:
            c.execute(
                "UPDATE runs SET config_snapshot_json=?, updated_at=?"
                " WHERE run_id=?",
                (json.dumps(snap, ensure_ascii=False, default=str),
                 _now_iso(), run_id))
            c.commit()
        finally:
            c.close()
        return True
    except Exception:
        return False


def pin_skill_versions(run_id: str, skill_names) -> dict:
    """为运行固定技能 manifest 版本快照（幂等：已固定不覆盖）。

    返回 {run_id, pinned: {name: {version, manifest_hash}}, missing: [...]}。
    固定后 load_skill_for_run / enforce / validate 按快照工作，
    技能文件后续变更只影响新运行。
    """
    ensure_pin_schema()
    from . import db
    pinned, missing = {}, []
    c = db.conn()
    try:
        for name in skill_names or []:
            row = c.execute(
                "SELECT version, manifest_hash FROM agent_skill_pins"
                " WHERE run_id=? AND skill_name=?", (run_id, name)).fetchone()
            if row is not None:
                pinned[name] = {"version": row[0], "manifest_hash": row[1],
                                "already_pinned": True}
                continue
            manifest = load_skill(name)
            if not manifest or not manifest.get("valid"):
                missing.append(name)
                continue
            manifest = {k: v for k, v in manifest.items() if k != "valid"}
            mhash = _manifest_hash(manifest)
            c.execute(
                "INSERT INTO agent_skill_pins(run_id, skill_name, version,"
                " manifest_json, manifest_hash, pinned_at)"
                " VALUES(?,?,?,?,?,?)"
                " ON CONFLICT(run_id, skill_name) DO NOTHING",
                (run_id, name, str(manifest["version"]),
                 json.dumps(manifest, ensure_ascii=False, default=str),
                 mhash, _now_iso()))
            pinned[name] = {"version": str(manifest["version"]),
                            "manifest_hash": mhash}
        c.commit()
    finally:
        c.close()
    _sync_run_config_snapshot(run_id, pinned)
    return {"run_id": run_id, "pinned": pinned, "missing": missing}


def get_pinned_skill(run_id: str, skill_name: str):
    """读取运行固定的技能快照；未固定返回 None。"""
    ensure_pin_schema()
    from . import db
    c = db.conn()
    try:
        row = c.execute(
            "SELECT version, manifest_json, manifest_hash FROM agent_skill_pins"
            " WHERE run_id=? AND skill_name=?", (run_id, skill_name)).fetchone()
    finally:
        c.close()
    if row is None:
        return None
    try:
        manifest = json.loads(row[1] or "{}")
    except Exception:
        manifest = {}
    return {**manifest, "valid": True, "pinned_version": row[0],
            "manifest_hash": row[2]}


def list_skill_pins(run_id: str) -> dict:
    """运行的全部技能固定版本 {skill_name: version}。"""
    ensure_pin_schema()
    from . import db
    c = db.conn()
    try:
        rows = c.execute(
            "SELECT skill_name, version FROM agent_skill_pins WHERE run_id=?"
            " ORDER BY skill_name", (run_id,)).fetchall()
        return {r[0]: r[1] for r in rows}
    finally:
        c.close()


def load_skill_for_run(run_id: str, skill_name: str):
    """按运行固定快照加载技能；未固定时回退当前 manifest（并标注来源）。"""
    pinned = get_pinned_skill(run_id, skill_name)
    if pinned is not None:
        return {**pinned, "source": "pinned"}
    current = load_skill(skill_name)
    if current is None:
        return None
    return {**current, "source": "current"}


def _manifest_for_version(skill_name: str, version: str):
    """按 (name, version) 解析 manifest：固定快照优先，其次当前文件。"""
    version = str(version or "")
    ensure_pin_schema()
    from . import db
    c = db.conn()
    try:
        row = c.execute(
            "SELECT manifest_json FROM agent_skill_pins"
            " WHERE skill_name=? AND version=? LIMIT 1",
            (skill_name, version)).fetchone()
    finally:
        c.close()
    if row is not None:
        try:
            return json.loads(row[0] or "{}")
        except Exception:
            pass
    current = load_skill(skill_name)
    if current and current.get("valid") and str(current.get("version")) == version:
        return {k: v for k, v in current.items() if k != "valid"}
    return None


def _log_enforcement(skill_name, version, requested, allowed, removed, reason):
    try:
        ensure_pin_schema()
        from . import db
        c = db.conn()
        try:
            c.execute(
                "INSERT INTO agent_skill_enforcement_log(id, skill_name,"
                " version, requested_json, allowed_json, removed_json,"
                " reason, created_at) VALUES(?,?,?,?,?,?,?,?)",
                (f"enf_{uuid.uuid4().hex[:16]}", skill_name, str(version),
                 json.dumps(list(requested), ensure_ascii=False),
                 json.dumps(list(allowed), ensure_ascii=False),
                 json.dumps(list(removed), ensure_ascii=False),
                 reason, _now_iso()))
            c.commit()
        finally:
            c.close()
    except Exception:
        pass  # 记录失败不阻断工具约束本身


def list_tool_enforcements(skill_name: str = None, limit: int = 50) -> list:
    """技能工具约束执行记录（超限剔除可审计）。"""
    ensure_pin_schema()
    from . import db
    c = db.conn()
    try:
        sql = "SELECT * FROM agent_skill_enforcement_log"
        params = []
        if skill_name:
            sql += " WHERE skill_name=?"
            params.append(skill_name)
        sql += " ORDER BY created_at DESC LIMIT ?"
        params.append(int(limit))
        rows = c.execute(sql, params).fetchall()
        return [{"id": r["id"], "skill_name": r["skill_name"],
                 "version": r["version"],
                 "requested": json.loads(r["requested_json"] or "[]"),
                 "allowed": json.loads(r["allowed_json"] or "[]"),
                 "removed": json.loads(r["removed_json"] or "[]"),
                 "reason": r["reason"], "created_at": r["created_at"]}
                for r in rows]
    finally:
        c.close()


def enforce_skill_tools(skill_name: str, version: str,
                        requested_tools) -> list:
    """技能限制可用工具集：返回 requested ∩ manifest.tools（保序）。

    超限工具剔除并落 agent_skill_enforcement_log 记录；版本不存在时
    全部拒绝（不静默放行未知版本技能的工具）。
    """
    requested = list(requested_tools or [])
    manifest = _manifest_for_version(skill_name, version)
    if manifest is None:
        _log_enforcement(skill_name, version, requested, [], requested,
                         "技能版本不存在，全部拒绝")
        return []
    allowed_set = set(manifest.get("tools") or [])
    allowed = [t for t in requested if t in allowed_set]
    removed = [t for t in requested if t not in allowed_set]
    if removed:
        _log_enforcement(
            skill_name, version, requested, allowed, removed,
            f"超限工具已剔除（技能 {skill_name} v{version} 仅允许 "
            f"{sorted(allowed_set)}）")
    return allowed


# eval_cases 期望键 → 领域结构校验（manifest 无 validation 块时派生）
_STRUCTURAL_EXPECT_KEYS = {
    "has_velocity": ("velocity", "number"),
    "has_corroboration": ("corroboration_score", "number"),
    "has_scores": ("scores", "dict_nonempty"),
    "has_claims": ("claims", "list_nonempty"),
    "has_actions": ("actions", "list_nonempty"),
    "has_decisions": ("decisions", "list_nonempty"),
    "has_pivots": ("pivots", "present"),
    "has_charts": ("charts", "present"),
    "has_anomalies": ("anomalies", "list"),
    "has_report_id": ("report_id", "present"),
    "category": ("category", "str_nonempty"),
    "margin_positive": ("margin_rate", "number"),
}


def _derive_validation_rules(manifest: dict) -> dict:
    """manifest.validation 优先；缺省由 eval_cases 期望键派生结构规则。"""
    rules = {"required_fields": [], "field_types": {}, "non_empty_fields": [],
             "min_items": {}, "allowed_values": {}, "claim_kinds_include": []}
    explicit = manifest.get("validation") or {}
    for key in ("required_fields", "non_empty_fields", "claim_kinds_include"):
        rules[key] = list(explicit.get(key) or [])
    for key in ("field_types", "min_items", "allowed_values"):
        rules[key] = dict(explicit.get(key) or {})
    if explicit:
        return rules
    for case in manifest.get("eval_cases") or []:
        expect = case.get("expect") or {}
        for key, val in expect.items():
            if key in _STRUCTURAL_EXPECT_KEYS:
                field, ftype = _STRUCTURAL_EXPECT_KEYS[key]
                if field not in rules["required_fields"]:
                    rules["required_fields"].append(field)
                rules["field_types"][field] = ftype
            elif key == "claim_kinds_include":
                for kind in val or []:
                    if kind not in rules["claim_kinds_include"]:
                        rules["claim_kinds_include"].append(kind)
                if "claims" not in rules["required_fields"]:
                    rules["required_fields"].append("claims")
                rules["field_types"]["claims"] = "list_nonempty"
            elif key == "verdict_in":
                allowed = rules["allowed_values"].setdefault("verdict", [])
                for v in val or []:
                    if v not in allowed:
                        allowed.append(v)
                if "verdict" not in rules["required_fields"]:
                    rules["required_fields"].append("verdict")
            elif key == "grounded_or_honest":
                rules["grounded_or_honest"] = True
    return rules


def _type_ok(value, ftype: str) -> bool:
    if ftype == "present":
        return value is not None
    if ftype == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if ftype == "str_nonempty":
        return isinstance(value, str) and bool(value.strip())
    if ftype == "list":
        return isinstance(value, list)
    if ftype == "list_nonempty":
        return isinstance(value, list) and len(value) > 0
    if ftype == "dict_nonempty":
        return isinstance(value, dict) and len(value) > 0
    if ftype == "bool":
        return isinstance(value, bool)
    return True


def validate_skill_output(skill_name: str, version: str,
                          output) -> tuple:
    """技能领域验证：按固定 manifest 的 validation 规则校验输出结构。

    返回 (是否通过, 错误列表)。版本不存在或输出非 dict 直接判失败。
    """
    manifest = _manifest_for_version(skill_name, version)
    if manifest is None:
        return False, [f"技能 {skill_name} v{version} 不存在（无固定快照且当前版本不符）"]
    if not isinstance(output, dict):
        return False, ["技能输出必须是 dict"]
    errors = []
    if output.get("error"):
        errors.append(f"技能输出含 error: {output['error']}")
    rules = _derive_validation_rules(manifest)
    for field in rules["required_fields"]:
        if field not in output or output.get(field) is None:
            errors.append(f"缺必填字段 {field}")
    for field, ftype in (rules["field_types"] or {}).items():
        if field in output and output.get(field) is not None \
                and not _type_ok(output[field], ftype):
            errors.append(f"字段 {field} 类型不符（期望 {ftype}）")
    for field in rules["non_empty_fields"]:
        val = output.get(field)
        if val is None or (isinstance(val, (str, list, dict)) and not val):
            errors.append(f"字段 {field} 不得为空")
    for field, minimum in (rules["min_items"] or {}).items():
        val = output.get(field)
        if not isinstance(val, (list, dict)) or len(val) < int(minimum):
            errors.append(f"字段 {field} 条目数不足 {minimum}")
    for field, allowed in (rules["allowed_values"] or {}).items():
        if field in output and output[field] not in allowed:
            errors.append(f"字段 {field}={output[field]} 不在允许集合 {allowed}")
    if rules["claim_kinds_include"]:
        kinds = {c.get("kind") for c in output.get("claims") or []
                 if isinstance(c, dict)}
        for kind in rules["claim_kinds_include"]:
            if kind not in kinds:
                errors.append(f"claims 缺 kind={kind}（实际 {sorted(k for k in kinds if k)}）")
    if rules.get("grounded_or_honest"):
        grounded = bool(output.get("citations") or output.get("references"))
        honest = (output.get("grounded") is False
                  or "无依据" in str(output.get("note") or output.get("answer") or ""))
        if not (grounded or honest):
            errors.append("输出须带引用或明示无依据（grounded_or_honest）")
    return (not errors), errors
