"""统一版本中心（deep2-versioning）：多资产版本注册表 + 发布控制层。

设计口径：
- 统一版本表 asset_versions（asset_type/asset_id/version/content_hash/
  content_json/status/author/note/created_at + 发布/门禁/审批/回滚字段）
  + 当前版本指针 asset_current + 版本审批 version_approvals。
- 每类资产一个快照适配器：从现有存储只读快照当前内容；发布/回滚时
  经适配器写回现有存储（复用既有写路径：政策 update_policy、Prompt
  历史快照、Agent 配置快照等），不推翻现有存储结构。
- 流程：草稿 → 提交发布（评测门禁：候选内容校验 + 复用 eval
  runner.release_check 按资产类型映射黄金子集回归，不达标中文拦截）
  → 待批准 → 审批通过才写回生效；回滚生成新版本不删历史；
  已发布版本锁定不可改。发布/回滚/审批/门禁拦截全部进审计。
- 运行联动：current_versions_snapshot() 供 Agent 运行钉住所用版本。

借用口径（详见 evidence/deep2-versioning/borrow-decisions.md）：
文本 diff 用 Python 标准库 difflib（PSF）；内容哈希 hashlib sha256；
版本存储为快照表+当前指针模式（django-reversion/sqlalchemy-continuum
绑定 ORM，与本项目原生 sqlite3 存储不契合，无成熟项目可直接覆盖
统一多资产版本中心，自研薄层）。
"""
from __future__ import annotations

import difflib
import hashlib
import json
import os
import re
import shutil
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .. import db

BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
EVAL_DIR = BACKEND_DIR / "eval"
FINETUNE_VERSIONS_PATH = BACKEND_DIR / "finetune" / "versions.json"

STATUS_LABELS = {
    "draft": "草稿",
    "pending": "待审批",
    "published": "已发布",
    "superseded": "已被替代",
    "rolled_back": "已回滚",
    "rejected": "已驳回",
}
# 曾发布过的状态（可作为回滚目标）
PUBLISHED_STATES = ("published", "superseded", "rolled_back")

# 资产类型 → 评测门禁黄金子集（与 eval runner MODULE_MAP 影响面口径一致）
GATE_SUITES = {
    "prompt": ["hotspot", "selection", "support", "analysis", "adversarial"],
    "skill": ["selection", "support", "analysis"],
    "agent_config": ["hotspot", "selection", "support", "analysis", "adversarial"],
    "expert_suite": ["hotspot", "selection", "support", "analysis", "adversarial"],
    "knowledge": ["selection", "analysis"],
    "evalset": ["hotspot", "selection", "support", "analysis", "adversarial"],
    "support_policy": ["support", "adversarial"],
    "merchant_cost": ["selection", "analysis"],
    "connector_config": ["hotspot", "analysis"],
    "model_routing": ["hotspot", "selection", "support", "analysis", "adversarial"],
    "finetune": ["support", "adversarial"],
    "listing_template": ["selection", "analysis"],
    "automation_rule": ["hotspot", "analysis"],
}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS asset_versions(
    id TEXT PRIMARY KEY,
    asset_type TEXT NOT NULL,
    asset_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    content_hash TEXT NOT NULL,
    content_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'draft',
    author TEXT,
    note TEXT,
    created_at TEXT,
    published_at TEXT,
    published_by TEXT,
    gate_json TEXT,
    approval_id TEXT,
    rollback_of INTEGER,
    UNIQUE(asset_type, asset_id, version)
);
CREATE TABLE IF NOT EXISTS asset_current(
    asset_type TEXT NOT NULL,
    asset_id TEXT NOT NULL,
    version_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    updated_at TEXT,
    PRIMARY KEY(asset_type, asset_id)
);
CREATE TABLE IF NOT EXISTS version_approvals(
    id TEXT PRIMARY KEY,
    version_id TEXT NOT NULL,
    asset_type TEXT,
    asset_id TEXT,
    version INTEGER,
    status TEXT NOT NULL DEFAULT 'pending',
    requested_by TEXT,
    requested_at TEXT,
    decided_by TEXT,
    decided_at TEXT,
    note TEXT
);
CREATE TABLE IF NOT EXISTS versioning_automation_override(
    task TEXT PRIMARY KEY,
    enabled INTEGER,
    interval_s INTEGER,
    updated_by TEXT,
    updated_at TEXT
);
"""


class VersioningError(Exception):
    """版本中心业务错误（中文文案可直显，含 HTTP 状态建议）。"""

    def __init__(self, message, status=400, code="versioning_error"):
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code


def _now():
    return datetime.now(timezone.utc).isoformat()


def ensure_schema():
    # deep2-perf 同款：DDL 每库每代次只跑一次（原实现每 _rows/_exec 调用
    # 全量 executescript，sync_assets 循环内放大为 DDL 风暴）
    from . import perf_cache
    perf_cache.schema_once("versioning", _create_schema)


def _create_schema():
    c = db.conn()
    try:
        c.executescript(_SCHEMA)
        c.commit()
    finally:
        c.close()


def content_hash(content) -> str:
    raw = json.dumps(content, ensure_ascii=False, sort_keys=True,
                     separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _audit(actor, role, action, target_id, detail):
    try:
        from ..audit import record
        record(actor or "system", role or "", action, "asset_version",
               str(target_id or ""), detail or {})
    except Exception:
        pass  # 审计失败不阻断业务（审计中间件另有请求级记录）


def _rows(sql, params=()):
    ensure_schema()
    c = db.conn()
    try:
        return [dict(r) for r in c.execute(sql, params).fetchall()]
    finally:
        c.close()


def _exec(sql, params=()):
    ensure_schema()
    c = db.conn()
    try:
        c.execute(sql, params)
        c.commit()
    finally:
        c.close()


# ================= 资产适配器 =================
# 每类适配器：label / list_assets() / snapshot(asset_id) /
# validate(content) -> [中文错误] / apply(asset_id, content, actor) -> dict
# snapshot 返回 None 表示源存储无此资产；apply 抛 VersioningError 表示写回失败。

def _par():
    from .. import platform_admin_router
    return platform_admin_router


# ---- Prompt 模板（platform_prompts）----
def _prompt_assets():
    par = _par()
    par._seed_prompts()
    return [{"asset_id": r["id"], "name": r["name"] or r["id"],
             "source_version": r["version"], "updated_at": r["updated_at"]}
            for r in par._rows("SELECT * FROM platform_prompts ORDER BY scene, id")]


def _prompt_snapshot(asset_id):
    par = _par()
    par._seed_prompts()
    rows = par._rows("SELECT * FROM platform_prompts WHERE id=?", (asset_id,))
    if not rows:
        return None
    r = rows[0]
    # native_version 不入内容：发布写回会递增原生版本，入内容将造成恒漂移
    return {"scene": r["scene"], "name": r["name"], "template": r["template"],
            "variables": par._json_loads(r["variables_json"], []),
            "source": r["source"]}


def _prompt_validate(content):
    errs = []
    if not isinstance(content, dict):
        return ["内容必须是对象"]
    if not (content.get("name") or "").strip():
        errs.append("模板名称不能为空")
    template = content.get("template") or ""
    if not template.strip():
        errs.append("模板内容不能为空")
    else:
        placeholders = sorted(set(re.findall(r"\{\{(\w+)\}\}", template)))
        declared = content.get("variables") or []
        missing = [p for p in placeholders if p not in declared]
        if missing:
            errs.append(f"变量声明缺少模板占位：{'、'.join(missing)}")
    return errs


def _prompt_apply(asset_id, content, actor):
    par = _par()
    par._seed_prompts()
    variables = content.get("variables") or sorted(
        set(re.findall(r"\{\{(\w+)\}\}", content.get("template", ""))))
    rows = par._rows("SELECT * FROM platform_prompts WHERE id=?", (asset_id,))
    if rows:
        old = rows[0]
        # 复用既有写路径口径：先把旧版快照入 platform_prompt_history
        par._exec(
            "INSERT INTO platform_prompt_history(prompt_id,version,scene,name,"
            "template,variables_json,actor,created_at) VALUES(?,?,?,?,?,?,?,?)",
            (asset_id, old["version"], old["scene"], old["name"],
             old["template"], old["variables_json"], actor, _now()))
        par._exec(
            "UPDATE platform_prompts SET scene=?, name=?, template=?,"
            " variables_json=?, version=version+1, updated_by=?, updated_at=?"
            " WHERE id=?",
            (content.get("scene") or old["scene"], content["name"],
             content["template"], json.dumps(variables, ensure_ascii=False),
             actor, _now(), asset_id))
        native = old["version"] + 1
    else:
        par._exec(
            "INSERT INTO platform_prompts(id,scene,name,template,"
            "variables_json,version,source,created_by,updated_by,created_at,"
            "updated_at) VALUES(?,?,?,?,?,1,'user',?,?,?,?)",
            (asset_id, content.get("scene") or "general", content["name"],
             content["template"], json.dumps(variables, ensure_ascii=False),
             actor, actor, _now(), _now()))
        native = 1
    return {"applied": True, "native_version": native}


# ---- Skill（backend/skills/<name>/manifest.json）----
_SKILL_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,63}$")


def _skill_assets():
    from ..skills_registry import list_skills
    return [{"asset_id": s["name"], "name": s.get("title") or s["name"],
             "source_version": s.get("version"), "updated_at": ""}
            for s in list_skills() if s.get("valid")]


def _skill_snapshot(asset_id):
    from ..skills_registry import load_skill
    skill = load_skill(asset_id)
    if not skill or not skill.get("valid"):
        return None
    return {k: v for k, v in skill.items() if k != "valid"}


def _skill_validate(content):
    errs = []
    if not isinstance(content, dict):
        return ["内容必须是对象"]
    for f in ("name", "version", "tools", "prompt_points", "eval_cases"):
        if f not in content:
            errs.append(f"manifest 缺字段：{f}")
    if errs:
        return errs
    if not _SKILL_NAME_RE.match(str(content.get("name", ""))):
        errs.append("Skill 名称只能含小写字母/数字/连字符")
    if not isinstance(content.get("tools"), list) or not content["tools"]:
        errs.append("tools 必须是非空数组")
    if not isinstance(content.get("prompt_points"), list) \
            or not content["prompt_points"]:
        errs.append("prompt_points 必须是非空数组")
    cases = content.get("eval_cases") or []
    if len(cases) < 3:
        errs.append("评估用例不足 3 条")
    return errs


def _skill_apply(asset_id, content, actor):
    from .. import skills_registry
    if not _SKILL_NAME_RE.match(asset_id):
        raise VersioningError("Skill 名称不合法，无法写回", 422)
    if content.get("name") != asset_id:
        raise VersioningError("manifest 名称与资产不一致，无法写回", 422)
    target = skills_registry.SKILLS_DIR / asset_id / "manifest.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(content, ensure_ascii=False, indent=2),
                      encoding="utf-8")
    reloaded = skills_registry.load_skill(asset_id)
    if not reloaded or not reloaded.get("valid"):
        raise VersioningError("Skill 写回后校验失败，已保留版本记录请人工核查", 500)
    return {"applied": True, "manifest_version": content.get("version")}


def _skill_candidate_check(content, asset_id=None):
    """候选 Skill 门禁：跑其自带迷你评估，失败用例拦截。"""
    from ..skills_registry import run_skill_eval
    result = run_skill_eval({**content, "valid": True})
    failed = [d for d in result.get("details", []) if d["status"] == "failed"]
    if failed:
        return {"name": "Skill 迷你评估", "passed": False,
                "detail": f"候选 Skill 评估 {result['passed']}/{result['total']} 通过，"
                          f"失败用例：{'、'.join(d['case'] for d in failed)}"}
    return {"name": "Skill 迷你评估", "passed": True,
            "detail": f"候选 Skill 评估 {result['passed']}/{result['total']} 通过"
                      f"（跳过 {result['skipped']}）"}


# ---- Agent 配置（platform_agent_config + 名册）----
def _agent_assets():
    par = _par()
    return [{"asset_id": a["id"], "name": f"{a['id']}（{a['role']}）",
             "source_version": par._agent_current_version(a["id"]),
             "updated_at": ""}
            for a in par.AGENT_ROSTER]


def _agent_snapshot(asset_id):
    par = _par()
    item = par._agent_item(asset_id)
    if item is None:
        return None
    return {"agent": asset_id, "role": item["role"],
            "responsibilities": item["responsibilities"],
            "tools": sorted(item["tools"]),
            "tools_configured": bool(item["tools_configured"]),
            "model_pref": item["model_pref"] or ""}


def _agent_validate(content):
    errs = []
    if not isinstance(content, dict):
        return ["内容必须是对象"]
    par = _par()
    item = par._agent_item(content.get("agent", ""))
    if item is None:
        return ["Agent 不在名册中"]
    if content.get("role") != item["role"] or \
            content.get("responsibilities") != item["responsibilities"]:
        errs.append("职责与角色为名册定义，版本中心仅管理工具白名单与模型偏好")
    known = {t["name"] for t in par._all_tools()}
    unknown = [t for t in content.get("tools", []) if t not in known]
    if unknown:
        errs.append(f"工具白名单含未注册工具：{'、'.join(unknown)}")
    return errs


def _agent_apply(asset_id, content, actor):
    par = _par()
    allowlist = content.get("tools") if content.get("tools_configured") else None
    par._exec(
        "INSERT INTO platform_agent_config(agent,tool_allowlist_json,"
        "model_pref,updated_by,updated_at) VALUES(?,?,?,?,?)"
        " ON CONFLICT(agent) DO UPDATE SET"
        " tool_allowlist_json=excluded.tool_allowlist_json,"
        " model_pref=excluded.model_pref, updated_by=excluded.updated_by,"
        " updated_at=excluded.updated_at",
        (asset_id,
         json.dumps(allowlist, ensure_ascii=False) if allowlist is not None else None,
         (content.get("model_pref") or "").strip(), actor, _now()))
    snap = par._snapshot_agent_version(asset_id, actor)
    return {"applied": True, "native_version": snap["version"],
            "summary": snap["summary"]}


# ---- 专家套件（预留，Q 线接入存储）----
def _expert_assets():
    return []


def _expert_snapshot(asset_id):
    return None


def _expert_validate(content):
    if not isinstance(content, dict) or not (content.get("name") or "").strip():
        return ["专家套件内容须含名称"]
    return []


def _expert_apply(asset_id, content, actor):
    return {"applied": False, "mode": "reserved",
            "note": "专家套件存储由 Q 线接入，当前发布仅登记版本（版本中心为其版本数据源）"}


# ---- 知识库 playbook（playbooks 表）----
def _knowledge_assets():
    return [{"asset_id": str(pb["id"]), "name": pb["title"],
             "source_version": None, "updated_at": pb.get("created_at") or ""}
            for pb in db.list_playbooks(limit=200)]


def _knowledge_snapshot(asset_id):
    c = db.conn()
    try:
        row = c.execute("SELECT * FROM playbooks WHERE id=?",
                        (int(asset_id),)).fetchone()
    except (ValueError, TypeError):
        return None
    finally:
        c.close()
    if row is None:
        return None
    pb = db._pb_row(row)
    return {"scene": pb["scene"], "title": pb["title"],
            "steps": pb["steps"], "source_url": pb["source_url"],
            "source_type": pb["source_type"], "market": pb["market"],
            "evidence": pb["evidence"], "origin": pb["origin"],
            "keywords": pb["keywords"]}


def _knowledge_validate(content):
    errs = []
    if not isinstance(content, dict):
        return ["内容必须是对象"]
    if not (content.get("title") or "").strip():
        errs.append("知识条目标题不能为空")
    if not isinstance(content.get("steps"), list) or not content["steps"]:
        errs.append("知识条目步骤不能为空")
    return errs


def _knowledge_apply(asset_id, content, actor):
    c = db.conn()
    try:
        cur = c.execute(
            "UPDATE playbooks SET scene=?, title=?, steps_json=?,"
            " source_url=?, source_type=?, market=?, evidence=?, origin=?,"
            " keywords_json=? WHERE id=?",
            (content.get("scene", "general"), content["title"],
             json.dumps(content.get("steps", []), ensure_ascii=False),
             content.get("source_url", ""), content.get("source_type", ""),
             content.get("market", "both"), content.get("evidence", ""),
             content.get("origin", "curated"),
             json.dumps(content.get("keywords", []), ensure_ascii=False),
             int(asset_id)))
        c.commit()
        if cur.rowcount == 0:
            raise VersioningError("知识条目不存在，无法写回", 404)
    finally:
        c.close()
    return {"applied": True}


# ---- 评测黄金集（backend/eval/*.jsonl）----
def _evalset_files():
    from ..eval.runner import SUITE_FILES, GOLD_FILE
    files = dict(SUITE_FILES)
    files["gold"] = GOLD_FILE
    return files


def _evalset_assets():
    out = []
    for key, fname in _evalset_files().items():
        path = EVAL_DIR / fname
        if path.exists():
            out.append({"asset_id": key, "name": fname,
                        "source_version": None, "updated_at": ""})
    return out


def _evalset_snapshot(asset_id):
    fname = _evalset_files().get(asset_id)
    if not fname:
        return None
    path = EVAL_DIR / fname
    if not path.exists():
        return None
    text = path.read_text(encoding="utf-8")
    cases = [ln for ln in text.splitlines() if ln.strip()]
    return {"file": fname, "case_count": len(cases),
            "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
            "text": text}


def _evalset_validate(content):
    errs = []
    if not isinstance(content, dict):
        return ["内容必须是对象"]
    text = content.get("text") or ""
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        return ["评测集内容不能为空"]
    for i, ln in enumerate(lines, 1):
        try:
            json.loads(ln)
        except Exception:
            errs.append(f"第 {i} 行不是合法 JSON")
            break
    return errs


def _evalset_apply(asset_id, content, actor):
    fname = _evalset_files().get(asset_id)
    if not fname:
        raise VersioningError("评测集不存在，无法写回", 404)
    (EVAL_DIR / fname).write_text(content["text"], encoding="utf-8")
    return {"applied": True, "file": fname}


def _evalset_candidate_gate(asset_id, content):
    """候选评测集门禁：临时目录替换候选文件后跑真实发布门禁。"""
    from ..eval.runner import release_check
    fname = _evalset_files().get(asset_id)
    tmp = Path(tempfile.mkdtemp(prefix="cp-versioning-eval-"))
    try:
        for f in EVAL_DIR.iterdir():
            if f.is_file():
                shutil.copy2(f, tmp / f.name)
        (tmp / fname).write_text(content["text"], encoding="utf-8")
        suites = None if asset_id == "gold" else [asset_id]
        result = release_check(suites=suites, eval_dir=tmp)
        return result
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---- 客服政策（support_policies，已版本化存储）----
def _policy_assets():
    from . import support_policy
    support_policy.seed_policies()
    return [{"asset_id": p["id"], "name": p["title"],
             "source_version": p["version"], "updated_at": p.get("updated_at") or ""}
            for p in support_policy.list_policies(include_archived=True)]


def _policy_snapshot(asset_id):
    from . import support_policy
    support_policy.seed_policies()
    p = support_policy.get_policy(asset_id)
    if p is None:
        return None
    # native_version 不入内容（同 Prompt：写回递增原生版本，入内容恒漂移）
    return {"category": p["category"], "title": p["title"], "text": p["text"],
            "status": p["status"]}


def _policy_validate(content):
    from . import support_policy
    if not isinstance(content, dict):
        return ["内容必须是对象"]
    errs = support_policy._validate_policy(
        content.get("category", ""), content.get("title", ""),
        content.get("text", ""))
    if content.get("status") not in (None, "active"):
        errs.append("仅可发布启用中的政策版本（停用请走政策库删除）")
    return errs


def _policy_apply(asset_id, content, actor):
    from . import support_policy
    cur = support_policy.get_policy(asset_id)
    if cur is None:
        raise VersioningError("客服政策不存在，无法写回", 404)
    if (cur["category"], cur["title"], cur["text"]) == (
            content["category"], content["title"].strip(), content["text"].strip()):
        return {"applied": True, "unchanged": True,
                "native_version": cur["version"]}
    updated = support_policy.update_policy(
        asset_id, actor, category=content["category"],
        title=content["title"], text=content["text"],
        change_note="版本中心发布写回")
    return {"applied": True, "native_version": updated["version"]}


# ---- 商家成本参数（merchant_cost_configs）----
_COST_CONTENT_FIELDS = ("platform", "category", "product_key",
                        "purchase_cost_cny", "shipping_cny", "shipping_rate",
                        "platform_fee_rate", "ad_rate", "return_rate",
                        "return_loss_rate", "supplier", "source", "note")


def _cost_assets():
    from . import merchant_config
    return [{"asset_id": c["id"],
             "name": f"{c['platform']} · {c['category']}"
                     + (f" · {c['product_key']}" if c.get("product_key") else ""),
             "source_version": None, "updated_at": c.get("updated_at") or ""}
            for c in merchant_config.list_configs()]


def _cost_snapshot(asset_id):
    from . import merchant_config
    for c in merchant_config.list_configs():
        if c["id"] == asset_id:
            return {k: c.get(k) for k in _COST_CONTENT_FIELDS}
    return None


def _cost_validate(content):
    from . import merchant_config
    if not isinstance(content, dict):
        return ["内容必须是对象"]
    return merchant_config._validate(content)


def _cost_apply(asset_id, content, actor):
    from . import merchant_config
    cfg = merchant_config.upsert_config(
        platform=content["platform"], category=content["category"],
        product_key=content.get("product_key") or "",
        purchase_cost_cny=content.get("purchase_cost_cny"),
        shipping_cny=content.get("shipping_cny"),
        shipping_rate=content.get("shipping_rate"),
        platform_fee_rate=content.get("platform_fee_rate"),
        ad_rate=content.get("ad_rate"), return_rate=content.get("return_rate"),
        return_loss_rate=content.get("return_loss_rate"),
        supplier=content.get("supplier"), source=content.get("source") or "manual",
        note=content.get("note"))
    return {"applied": True, "config_id": cfg["id"]}


# ---- 连接器配置（MCP 连接器服务；密钥走 env 不入版本）----
# 资产枚举与平台 MCP 服务清单同源（_mcp_servers：内置/连接器/远程/自定义）；
# 自定义连接器全字段可版本化，内置/远程连接器仅启停可写回（其余为代码
# 注册定义，与既有 toggle 的 override 行口径一致）。

def _connector_assets():
    par = _par()
    return [{"asset_id": s["id"], "name": s["name"],
             "source_version": None, "updated_at": ""}
            for s in par._mcp_servers()]


def _connector_snapshot(asset_id):
    par = _par()
    server = next((s for s in par._mcp_servers() if s["id"] == asset_id), None)
    if server is None:
        return None
    row = par._mcp_state().get(asset_id) or {}
    custom = server.get("source") == "custom"
    return {"name": server["name"], "kind": server["kind"],
            "transport": server.get("transport"),
            "endpoint": server.get("endpoint"),
            "env": server.get("env"),
            "enabled": bool(server["enabled"]),
            "tools": sorted(server.get("tools") or []),
            "source": "custom" if custom else "builtin",
            "command": row.get("command") if custom else None,
            "args": par._json_loads(row.get("args_json"), []) if custom else [],
            "env_names": par._json_loads(row.get("env_names_json"), [])
            if custom else [],
            "note": row.get("note") if custom else None,
            "secret_note": "连接器密钥由环境变量管理，不进入版本内容"}


def _connector_validate(content):
    errs = []
    if not isinstance(content, dict):
        return ["内容必须是对象"]
    if not (content.get("name") or "").strip():
        errs.append("连接器名称不能为空")
    blob = json.dumps(content, ensure_ascii=False)
    if re.search(r"(sk-[A-Za-z0-9]{8,}|AKIA[0-9A-Z]{12,})", blob):
        errs.append("版本内容疑似含密钥明文，已拒绝（密钥请走环境变量）")
    return errs


def _connector_apply(asset_id, content, actor):
    par = _par()
    server = next((s for s in par._mcp_servers() if s["id"] == asset_id), None)
    if server is None:
        raise VersioningError("连接器配置不存在，无法写回", 404)
    now = _now()
    if server.get("source") == "custom":
        par._exec(
            "UPDATE platform_mcp_servers SET name=?, kind=?, transport=?,"
            " endpoint=?, command=?, args_json=?, env_names_json=?, enabled=?,"
            " note=?, updated_at=? WHERE id=?",
            (content["name"], content.get("kind"), content.get("transport"),
             content.get("endpoint"), content.get("command"),
             json.dumps(content.get("args") or [], ensure_ascii=False),
             json.dumps(content.get("env_names") or [], ensure_ascii=False),
             1 if content.get("enabled") else 0, content.get("note"),
             now, asset_id))
        return {"applied": True, "mode": "custom_full"}
    # 内置/远程连接器：仅启停可写回（与 mcp_toggle 的 override 行同口径）
    current = _connector_snapshot(asset_id)
    immutable = ("name", "kind", "transport", "endpoint", "env", "tools")
    changed = [f for f in immutable if content.get(f) != current.get(f)]
    if changed:
        raise VersioningError(
            f"内置连接器字段 {'、'.join(changed)} 为代码注册定义，"
            "版本中心仅可调整启停", 422)
    par._exec(
        "INSERT INTO platform_mcp_servers(id,name,kind,enabled,source,"
        "created_at,updated_at) VALUES(?,?,?,?,?,?,?)"
        " ON CONFLICT(id) DO UPDATE SET enabled=excluded.enabled,"
        " updated_at=excluded.updated_at",
        (asset_id, server["name"], server["kind"],
         1 if content.get("enabled") else 0, "override", now, now))
    return {"applied": True, "mode": "builtin_toggle"}


def _connector_candidate_check(content, asset_id=None):
    """候选门禁：内置连接器不可变字段变更直接拦截（不等审批后失败）。"""
    if not asset_id:
        return {"name": "连接器字段校验", "passed": True, "detail": "校验通过"}
    current = _connector_snapshot(asset_id)
    if current is None or current.get("source") == "custom":
        return {"name": "连接器字段校验", "passed": True, "detail": "校验通过"}
    immutable = ("name", "kind", "transport", "endpoint", "env", "tools")
    changed = [f for f in immutable if content.get(f) != current.get(f)]
    if changed:
        return {"name": "连接器字段校验", "passed": False,
                "detail": f"内置连接器字段 {'、'.join(changed)} 为代码注册定义，"
                          "版本中心仅可调整启停"}
    return {"name": "连接器字段校验", "passed": True, "detail": "校验通过"}


# ---- 模型路由配置（全局摘要 + Agent 模型偏好）----
def _routing_assets():
    return [{"asset_id": "global", "name": "全局模型路由",
             "source_version": None, "updated_at": ""}]


def _routing_snapshot(asset_id):
    if asset_id != "global":
        return None
    from ..config import llm_status
    par = _par()
    st = llm_status()
    prefs = {aid: (cfg.get("model_pref") or "")
             for aid, cfg in par._agent_configs().items()
             if (cfg.get("model_pref") or "").strip()}
    return {"routing": par._model_routing(),
            "llm": {"enabled": bool(st.get("enabled")),
                    "provider": st.get("provider"), "model": st.get("model"),
                    "mode_label": st.get("mode_label")},
            "agent_model_prefs": prefs,
            "global_note": "全局 provider/model 由环境配置管理（L 线模型管理），"
                           "版本中心发布写回 Agent 模型偏好"}


def _routing_validate(content):
    errs = []
    if not isinstance(content, dict):
        return ["内容必须是对象"]
    par = _par()
    roster = {a["id"] for a in par.AGENT_ROSTER}
    for aid, pref in (content.get("agent_model_prefs") or {}).items():
        if aid not in roster:
            errs.append(f"模型偏好含未知 Agent：{aid}")
        if not isinstance(pref, str):
            errs.append(f"Agent {aid} 模型偏好必须是字符串")
    return errs


def _routing_apply(asset_id, content, actor):
    par = _par()
    applied = []
    for aid, pref in (content.get("agent_model_prefs") or {}).items():
        cfg = par._agent_configs().get(aid)
        allowlist = cfg["tool_allowlist_json"] if cfg else None
        par._exec(
            "INSERT INTO platform_agent_config(agent,tool_allowlist_json,"
            "model_pref,updated_by,updated_at) VALUES(?,?,?,?,?)"
            " ON CONFLICT(agent) DO UPDATE SET"
            " model_pref=excluded.model_pref, updated_by=excluded.updated_by,"
            " updated_at=excluded.updated_at",
            (aid, allowlist, pref.strip(), actor, _now()))
        par._snapshot_agent_version(aid, actor)
        applied.append(aid)
    return {"applied": True, "agents_updated": applied,
            "note": "已写回 Agent 模型偏好；全局 provider/model 由环境配置管理"}


# ---- 微调模型版本（finetune/versions.json）----
def _finetune_load():
    if not FINETUNE_VERSIONS_PATH.exists():
        return {"active": None, "versions": []}
    return json.loads(FINETUNE_VERSIONS_PATH.read_text(encoding="utf-8"))


def _finetune_assets():
    data = _finetune_load()
    return [{"asset_id": v.get("version"), "name": f"客服微调 {v.get('version')}",
             "source_version": v.get("version"), "updated_at": ""}
            for v in data.get("versions", []) if v.get("version")]


def _finetune_snapshot(asset_id):
    data = _finetune_load()
    for v in data.get("versions", []):
        if v.get("version") == asset_id:
            return {**v, "active": data.get("active") == asset_id}
    return None


def _finetune_validate(content):
    errs = []
    if not isinstance(content, dict):
        return ["内容必须是对象"]
    if not content.get("version"):
        errs.append("微调版本号不能为空")
    if not content.get("ollama_model"):
        errs.append("微调模型名（ollama_model）不能为空")
    return errs


def _finetune_apply(asset_id, content, actor):
    data = _finetune_load()
    entry = {k: v for k, v in content.items() if k != "active"}
    found = False
    for i, v in enumerate(data.get("versions", [])):
        if v.get("version") == asset_id:
            data["versions"][i] = entry
            found = True
    if not found:
        data.setdefault("versions", []).append(entry)
    if content.get("active"):
        data["active"] = asset_id
    FINETUNE_VERSIONS_PATH.write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"applied": True, "active": data.get("active")}


# ---- 上架物料模板（listing 角度模板，代码常量 + 版本登记）----
def _listing_assets():
    return [{"asset_id": "angles", "name": "上架物料角度模板",
             "source_version": None, "updated_at": ""}]


def _listing_snapshot(asset_id):
    if asset_id != "angles":
        return None
    from ..agents.listing import VERSION_ANGLES
    return {"angles": {k: dict(v) for k, v in VERSION_ANGLES.items()},
            "source_note": "角度模板为物料生成代码常量，发布版本登记于版本中心供生成链读取"}


def _listing_validate(content):
    errs = []
    if not isinstance(content, dict):
        return ["内容必须是对象"]
    angles = content.get("angles") or {}
    if not angles:
        return ["角度模板不能为空"]
    for key, angle in angles.items():
        if not (angle.get("label") or "").strip():
            errs.append(f"角度 {key} 缺少名称")
        if not (angle.get("instruction") or "").strip():
            errs.append(f"角度 {key} 缺少生成指令")
    return errs


def _listing_apply(asset_id, content, actor):
    return {"applied": True, "mode": "version_registry",
            "note": "已登记为当前发布版本；物料生成链读取版本中心发布内容"
                    "（接线点：agents/listing 读取 published_content）"}


# ---- 自动化规则（automation 任务开关/间隔，env 驱动）----
def _automation_assets():
    from .. import automation
    return [{"asset_id": t, "name": f"自动化任务 {t}",
             "source_version": None, "updated_at": ""}
            for t in automation.TASKS]


def _automation_snapshot(asset_id):
    from .. import automation
    if asset_id not in automation.TASKS:
        return None
    override = automation_override(asset_id)
    return {"task": asset_id,
            "enabled": override["enabled"] if override else automation.task_enabled(asset_id),
            "interval_s": override["interval_s"] if override else automation.task_interval(asset_id),
            "switch_env": automation.TASK_SWITCH_ENV.get(asset_id),
            "interval_env": automation.INTERVAL_ENV[asset_id][0],
            "source": "versioning_override" if override else "env"}


def _automation_validate(content):
    errs = []
    if not isinstance(content, dict):
        return ["内容必须是对象"]
    interval = content.get("interval_s")
    if not isinstance(interval, int) or interval < 60:
        errs.append("任务间隔须为不小于 60 秒的整数")
    if not isinstance(content.get("enabled"), bool):
        errs.append("任务开关须为布尔值")
    return errs


def _automation_apply(asset_id, content, actor):
    from .. import automation
    _exec(
        "INSERT INTO versioning_automation_override(task,enabled,interval_s,"
        "updated_by,updated_at) VALUES(?,?,?,?,?) ON CONFLICT(task) DO UPDATE SET"
        " enabled=excluded.enabled, interval_s=excluded.interval_s,"
        " updated_by=excluded.updated_by, updated_at=excluded.updated_at",
        (asset_id, 1 if content["enabled"] else 0, content["interval_s"],
         actor, _now()))
    # 当前进程即时生效（调度读取 env）；覆盖表为持久登记，
    # automation 读取覆盖表为协调者接线点。
    os.environ[automation.TASK_SWITCH_ENV[asset_id]] = \
        "1" if content["enabled"] else "0"
    os.environ[automation.INTERVAL_ENV[asset_id][0]] = str(content["interval_s"])
    return {"applied": True, "mode": "env+override",
            "note": "已写入覆盖登记并即时生效于当前进程"}


def automation_override(task):
    rows = _rows("SELECT * FROM versioning_automation_override WHERE task=?",
                 (task,))
    if not rows:
        return None
    r = rows[0]
    return {"enabled": bool(r["enabled"]), "interval_s": r["interval_s"]}


ADAPTERS = {
    "prompt": {"label": "Prompt 模板", "list": _prompt_assets,
               "snapshot": _prompt_snapshot, "validate": _prompt_validate,
               "apply": _prompt_apply},
    "skill": {"label": "Skill", "list": _skill_assets,
              "snapshot": _skill_snapshot, "validate": _skill_validate,
              "apply": _skill_apply, "candidate_check": _skill_candidate_check},
    "agent_config": {"label": "Agent 配置", "list": _agent_assets,
                     "snapshot": _agent_snapshot, "validate": _agent_validate,
                     "apply": _agent_apply},
    "expert_suite": {"label": "专家套件", "list": _expert_assets,
                     "snapshot": _expert_snapshot, "validate": _expert_validate,
                     "apply": _expert_apply, "reserved": True},
    "knowledge": {"label": "知识库条目", "list": _knowledge_assets,
                  "snapshot": _knowledge_snapshot, "validate": _knowledge_validate,
                  "apply": _knowledge_apply},
    "evalset": {"label": "评测黄金集", "list": _evalset_assets,
                "snapshot": _evalset_snapshot, "validate": _evalset_validate,
                "apply": _evalset_apply},
    "support_policy": {"label": "客服政策", "list": _policy_assets,
                       "snapshot": _policy_snapshot, "validate": _policy_validate,
                       "apply": _policy_apply},
    "merchant_cost": {"label": "商家成本参数", "list": _cost_assets,
                      "snapshot": _cost_snapshot, "validate": _cost_validate,
                      "apply": _cost_apply},
    "connector_config": {"label": "连接器配置", "list": _connector_assets,
                         "snapshot": _connector_snapshot,
                         "validate": _connector_validate,
                         "apply": _connector_apply,
                         "candidate_check": _connector_candidate_check},
    "model_routing": {"label": "模型路由配置", "list": _routing_assets,
                      "snapshot": _routing_snapshot, "validate": _routing_validate,
                      "apply": _routing_apply},
    "finetune": {"label": "微调模型版本", "list": _finetune_assets,
                 "snapshot": _finetune_snapshot, "validate": _finetune_validate,
                 "apply": _finetune_apply},
    "listing_template": {"label": "上架物料模板", "list": _listing_assets,
                         "snapshot": _listing_snapshot,
                         "validate": _listing_validate, "apply": _listing_apply},
    "automation_rule": {"label": "自动化规则", "list": _automation_assets,
                        "snapshot": _automation_snapshot,
                        "validate": _automation_validate,
                        "apply": _automation_apply},
}


def asset_types():
    return [{"type": t, "label": a["label"],
             "reserved": bool(a.get("reserved")),
             "gate_suites": GATE_SUITES[t]}
            for t, a in ADAPTERS.items()]


def _adapter(asset_type):
    adapter = ADAPTERS.get(asset_type)
    if adapter is None:
        raise VersioningError(f"未知资产类型：{asset_type}", 422)
    return adapter


# ================= 版本存储核心 =================

def _version_row(r):
    if r is None:
        return None
    d = dict(r)
    d["content"] = json.loads(d.pop("content_json"))
    d["gate"] = json.loads(d.pop("gate_json")) if d.get("gate_json") else None
    d["status_label"] = STATUS_LABELS.get(d["status"], d["status"])
    return d


def get_version(version_id):
    rows = _rows("SELECT * FROM asset_versions WHERE id=?", (version_id,))
    return _version_row(rows[0]) if rows else None


def find_version(asset_type, asset_id, version):
    rows = _rows(
        "SELECT * FROM asset_versions WHERE asset_type=? AND asset_id=?"
        " AND version=?", (asset_type, asset_id, int(version)))
    return _version_row(rows[0]) if rows else None


def list_versions(asset_type, asset_id):
    return [_version_row(r) for r in _rows(
        "SELECT * FROM asset_versions WHERE asset_type=? AND asset_id=?"
        " ORDER BY version DESC", (asset_type, asset_id))]


def current_version(asset_type, asset_id):
    rows = _rows(
        "SELECT * FROM asset_current WHERE asset_type=? AND asset_id=?",
        (asset_type, asset_id))
    if not rows:
        return None
    return get_version(rows[0]["version_id"])


def _next_version(asset_type, asset_id):
    rows = _rows(
        "SELECT COALESCE(MAX(version),0) AS m FROM asset_versions"
        " WHERE asset_type=? AND asset_id=?", (asset_type, asset_id))
    return int(rows[0]["m"]) + 1


def _insert_version(asset_type, asset_id, content, status, author, note,
                    rollback_of=None):
    version = _next_version(asset_type, asset_id)
    vid = f"ver-{uuid.uuid4().hex[:12]}"
    _exec(
        "INSERT INTO asset_versions(id,asset_type,asset_id,version,"
        "content_hash,content_json,status,author,note,created_at,rollback_of)"
        " VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (vid, asset_type, asset_id, version, content_hash(content),
         json.dumps(content, ensure_ascii=False), status, author, note,
         _now(), rollback_of))
    return get_version(vid)


def _set_current(version_row, actor, prev_status="superseded"):
    prev = current_version(version_row["asset_type"], version_row["asset_id"])
    if prev and prev["id"] != version_row["id"]:
        _exec("UPDATE asset_versions SET status=? WHERE id=?",
              (prev_status, prev["id"]))
    _exec(
        "UPDATE asset_versions SET status='published', published_at=?,"
        " published_by=? WHERE id=?",
        (_now(), actor, version_row["id"]))
    _exec(
        "INSERT INTO asset_current(asset_type,asset_id,version_id,version,"
        "updated_at) VALUES(?,?,?,?,?) ON CONFLICT(asset_type,asset_id)"
        " DO UPDATE SET version_id=excluded.version_id,"
        " version=excluded.version, updated_at=excluded.updated_at",
        (version_row["asset_type"], version_row["asset_id"],
         version_row["id"], version_row["version"], _now()))
    return get_version(version_row["id"])


def sync_assets(actor="system"):
    """为尚无版本登记的资产生成 v1 已发布基线快照（幂等）。

    批量口径：已登记集合一次查清、快照先行收集、写入单连接单
    事务一次提交。此前逐资产 _rows/_exec 各开连接并逐条提交，
    首轮基线约百资产在 PG 上放大为约 10s，拖慢运行启动钉版
    （静默基线风险）；批量后首轮与稳态同量级。
    """
    ensure_schema()
    existing = {(r["asset_type"], r["asset_id"]) for r in _rows(
        "SELECT DISTINCT asset_type, asset_id FROM asset_versions")}
    # 注：适配器 list()/snapshot() 带种子写入副作用（如
    # _seed_prompts），不可并行扫描（竞态会漏建基线）；串行扫描
    # 的连接成本由 db 层 schema 实查缓存兜底。单适配器异常跳过。
    def _scan(item):
        asset_type, adapter = item
        try:
            return asset_type, adapter["list"]() or []
        except Exception:
            return asset_type, []

    scanned = [_scan(item) for item in ADAPTERS.items()]
    pending = []
    for asset_type, assets in scanned:
        adapter = ADAPTERS[asset_type]
        for asset in assets:
            asset_id = asset["asset_id"]
            if (asset_type, asset_id) in existing:
                continue
            try:
                content = adapter["snapshot"](asset_id)
            except Exception:
                content = None
            if content is None:
                continue
            pending.append((asset_type, asset_id, content))
    created = []
    if pending:
        now = _now()
        c = db.conn()
        try:
            for asset_type, asset_id, content in pending:
                vid = f"ver-{uuid.uuid4().hex[:12]}"
                c.execute(
                    "INSERT INTO asset_versions(id,asset_type,asset_id,"
                    "version,content_hash,content_json,status,author,"
                    "note,created_at,published_at,published_by) VALUES"
                    "(?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT"
                    "(asset_type,asset_id,version) DO NOTHING",
                    (vid, asset_type, asset_id, 1,
                     content_hash(content),
                     json.dumps(content, ensure_ascii=False),
                     "published", actor,
                     "版本中心接入基线快照（源存储当前内容）",
                     now, now, actor))
                c.execute(
                    "INSERT INTO asset_current(asset_type,asset_id,"
                    "version_id,version,updated_at) VALUES(?,?,?,?,?)"
                    " ON CONFLICT(asset_type,asset_id) DO NOTHING",
                    (asset_type, asset_id, vid, 1, now))
                created.append({"asset_type": asset_type,
                                "asset_id": asset_id, "version": 1})
            c.commit()
        finally:
            c.close()
    if created:
        _audit(actor, "", "versioning.sync", "", {"created": created})
    return {"created": created, "created_count": len(created)}


def _known_asset_ids(asset_type, adapter):
    ids = {}
    try:
        for asset in adapter["list"]():
            ids[asset["asset_id"]] = asset
    except Exception:
        pass
    for r in _rows("SELECT DISTINCT asset_id FROM asset_versions"
                   " WHERE asset_type=?", (asset_type,)):
        ids.setdefault(r["asset_id"],
                       {"asset_id": r["asset_id"], "name": r["asset_id"],
                        "source_version": None, "updated_at": ""})
    return ids


def list_assets(asset_type="", q=""):
    sync_assets()
    items = []
    types = [asset_type] if asset_type else list(ADAPTERS)
    for t in types:
        adapter = _adapter(t)
        for asset_id, meta in _known_asset_ids(t, adapter).items():
            if q and q.lower() not in f"{asset_id} {meta.get('name','')}".lower():
                continue
            current = current_version(t, asset_id)
            versions = _rows(
                "SELECT status, COUNT(*) AS n FROM asset_versions"
                " WHERE asset_type=? AND asset_id=? GROUP BY status",
                (t, asset_id))
            drift = False
            if current:
                try:
                    source = adapter["snapshot"](asset_id)
                    drift = source is not None and \
                        content_hash(source) != current["content_hash"]
                except Exception:
                    drift = False
            items.append({
                "asset_type": t, "type_label": adapter["label"],
                "asset_id": asset_id, "name": meta.get("name") or asset_id,
                "source_version": meta.get("source_version"),
                "current_version": current["version"] if current else None,
                "current_version_id": current["id"] if current else None,
                "content_hash": current["content_hash"][:12] if current else None,
                "version_count": sum(v["n"] for v in versions),
                "draft_count": next((v["n"] for v in versions
                                     if v["status"] == "draft"), 0),
                "pending_count": next((v["n"] for v in versions
                                       if v["status"] == "pending"), 0),
                "drift": drift,
                "reserved": bool(adapter.get("reserved")),
                "updated_at": meta.get("updated_at") or "",
            })
    kinds = {}
    for i in items:
        kinds[i["type_label"]] = kinds.get(i["type_label"], 0) + 1
    return {"items": items, "total": len(items), "kinds": kinds,
            "types": asset_types(),
            "basis": "资产源：各资产现有存储快照（Prompt 表/Skill manifest/"
                     "playbooks/评测文件/政策库/成本配置/MCP 连接器/模型路由/"
                     "微调 versions.json/物料角度模板/自动化规则）；"
                     "版本中心为快照与发布控制层，P 线 AI 资产页同源引用本接口"}


def asset_detail(asset_type, asset_id):
    adapter = _adapter(asset_type)
    sync_assets()
    meta = _known_asset_ids(asset_type, adapter).get(asset_id)
    if meta is None:
        raise VersioningError("资产不存在", 404)
    current = current_version(asset_type, asset_id)
    try:
        source = adapter["snapshot"](asset_id)
    except Exception:
        source = None
    versions = list_versions(asset_type, asset_id)
    for v in versions:
        v["is_current"] = bool(current and v["id"] == current["id"])
    return {"asset_type": asset_type, "type_label": adapter["label"],
            "asset_id": asset_id, "name": meta.get("name") or asset_id,
            "source_version": meta.get("source_version"),
            "current": current, "source_content": source,
            "drift": bool(current and source is not None
                          and content_hash(source) != current["content_hash"]),
            "versions": versions, "gate_suites": GATE_SUITES[asset_type],
            "reserved": bool(adapter.get("reserved"))}


def create_version(asset_type, asset_id, content=None, note="", author=""):
    adapter = _adapter(asset_type)
    sync_assets()
    if content is None:
        content = adapter["snapshot"](asset_id)
        if content is None:
            raise VersioningError(
                "源存储无此资产内容，请提交版本内容后建草稿", 404)
    if not isinstance(content, dict):
        raise VersioningError("版本内容必须是对象", 422)
    current = current_version(asset_type, asset_id)
    if current and content_hash(content) == current["content_hash"]:
        raise VersioningError("内容与当前发布版一致，无需建新版本", 409)
    warnings = adapter["validate"](content)
    row = _insert_version(asset_type, asset_id, content, "draft", author,
                          note or "新建草稿版本")
    row["warnings"] = warnings
    _audit(author, "", "versioning.create", row["id"],
           {"asset_type": asset_type, "asset_id": asset_id,
            "version": row["version"], "warnings": warnings})
    return row


def update_draft(version_id, content=None, note=None, author=""):
    row = get_version(version_id)
    if row is None:
        raise VersioningError("版本不存在", 404)
    if row["status"] != "draft":
        raise VersioningError(
            f"该版本为「{row['status_label']}」状态已锁定，不可修改；"
            "请新建版本", 409)
    new_content = content if content is not None else row["content"]
    if not isinstance(new_content, dict):
        raise VersioningError("版本内容必须是对象", 422)
    _exec("UPDATE asset_versions SET content_json=?, content_hash=?,"
          " note=? WHERE id=?",
          (json.dumps(new_content, ensure_ascii=False),
           content_hash(new_content),
           note if note is not None else row["note"], version_id))
    updated = get_version(version_id)
    updated["warnings"] = _adapter(row["asset_type"])["validate"](new_content)
    _audit(author, "", "versioning.update_draft", version_id,
           {"asset_type": row["asset_type"], "asset_id": row["asset_id"],
            "version": row["version"]})
    return updated


# ================= 评测门禁 =================

def _default_gate_runner(asset_type, asset_id, content):
    """真实门禁：候选校验 + 黄金集回归（复用 eval 发布门禁）。"""
    adapter = _adapter(asset_type)
    checks = []
    errs = adapter["validate"](content)
    checks.append({"name": "候选内容校验", "passed": not errs,
                   "detail": "校验通过" if not errs else "；".join(errs)})
    if errs:
        return {"passed": False, "checks": checks,
                "blocked_reasons": [f"内容校验未通过：{'；'.join(errs)}"]}
    if adapter.get("candidate_check"):
        checks.append(adapter["candidate_check"](content, asset_id))
    suites = GATE_SUITES[asset_type]
    if asset_type == "evalset":
        result = _evalset_candidate_gate(asset_id, content)
        gate_name = "候选评测集回归门禁"
    else:
        from ..eval.runner import release_check
        result = release_check(suites=suites)
        gate_name = "黄金集回归门禁"
    failed = [d for d in result.get("diffs", []) if d["status"] == "fail"]
    detail = (f"子集 {'/'.join(suites)} 回归通过（run {result.get('report_run_id')}）"
              if result["passed"] else
              "指标低于基线门槛：" + "；".join(
                  f"{d['metric']} {d['detail']}" for d in failed))
    checks.append({"name": gate_name, "passed": bool(result["passed"]),
                   "detail": detail, "metrics": result.get("metrics"),
                   "diffs": result.get("diffs")})
    blocked = [c["detail"] for c in checks if not c["passed"]]
    return {"passed": not blocked, "checks": checks,
            "blocked_reasons": blocked, "suites": suites,
            "report_run_id": result.get("report_run_id")}


# 测试可注入的门禁运行器（默认真实门禁）
gate_runner = _default_gate_runner


def run_gate(asset_type, asset_id, content):
    try:
        return gate_runner(asset_type, asset_id, content)
    except VersioningError:
        raise
    except Exception as exc:  # 门禁异常按拦截处理并明示，不静默放行
        return {"passed": False, "checks": [],
                "blocked_reasons": [f"门禁运行异常，已拦截发布：{exc}"]}


def submit_version(version_id, actor=""):
    row = get_version(version_id)
    if row is None:
        raise VersioningError("版本不存在", 404)
    if row["status"] != "draft":
        raise VersioningError(
            f"该版本为「{row['status_label']}」状态，只有草稿可提交发布", 409)
    gate = run_gate(row["asset_type"], row["asset_id"], row["content"])
    _exec("UPDATE asset_versions SET gate_json=? WHERE id=?",
          (json.dumps(gate, ensure_ascii=False), version_id))
    if not gate["passed"]:
        _audit(actor, "", "versioning.gate_blocked", version_id,
               {"asset_type": row["asset_type"], "asset_id": row["asset_id"],
                "version": row["version"],
                "blocked_reasons": gate["blocked_reasons"]})
        updated = get_version(version_id)
        return {"version": updated, "gate": gate, "blocked": True,
                "message": "评测门禁未通过，已拦截发布：" +
                           "；".join(gate["blocked_reasons"])}
    approval_id = f"vap-{uuid.uuid4().hex[:12]}"
    _exec(
        "INSERT INTO version_approvals(id,version_id,asset_type,asset_id,"
        "version,status,requested_by,requested_at) VALUES(?,?,?,?,?,'pending',?,?)",
        (approval_id, version_id, row["asset_type"], row["asset_id"],
         row["version"], actor, _now()))
    _exec("UPDATE asset_versions SET status='pending', approval_id=?"
          " WHERE id=?", (approval_id, version_id))
    _audit(actor, "", "versioning.submit", version_id,
           {"asset_type": row["asset_type"], "asset_id": row["asset_id"],
            "version": row["version"], "approval_id": approval_id})
    return {"version": get_version(version_id), "gate": gate,
            "blocked": False, "approval_id": approval_id,
            "message": "门禁通过，已进入待批准队列"}


def list_approvals(status="pending"):
    rows = _rows(
        "SELECT * FROM version_approvals WHERE status=? ORDER BY requested_at DESC"
        if status else
        "SELECT * FROM version_approvals ORDER BY requested_at DESC",
        (status,) if status else ())
    out = []
    for r in rows:
        adapter = ADAPTERS.get(r["asset_type"], {})
        out.append({**r, "type_label": adapter.get("label", r["asset_type"]),
                    "class": "version_publish", "class_label": "版本发布",
                    "title": f"{adapter.get('label', r['asset_type'])} "
                             f"{r['asset_id']} 发布 v{r['version']}"})
    return {"items": out, "total": len(out)}


def pending_version_approvals():
    """供现有待批准集合并入的同口径条目（协调者合并 approvals_router 时引用）。"""
    return list_approvals("pending")["items"]


def decide_approval(approval_id, decision, actor="", note=""):
    if decision not in ("approve", "reject"):
        raise VersioningError("审批决定必须是 approve 或 reject", 422)
    rows = _rows("SELECT * FROM version_approvals WHERE id=?", (approval_id,))
    if not rows:
        raise VersioningError("审批记录不存在", 404)
    approval = rows[0]
    if approval["status"] != "pending":
        raise VersioningError("该审批已处理，不可重复决定", 409)
    version = get_version(approval["version_id"])
    if version is None or version["status"] != "pending":
        raise VersioningError("待发布版本状态异常，无法审批", 409)
    if decision == "reject":
        _exec("UPDATE version_approvals SET status='rejected', decided_by=?,"
              " decided_at=?, note=? WHERE id=?",
              (actor, _now(), note, approval_id))
        _exec("UPDATE asset_versions SET status='rejected' WHERE id=?",
              (version["id"],))
        _audit(actor, "", "versioning.reject", version["id"],
               {"asset_type": version["asset_type"],
                "asset_id": version["asset_id"],
                "version": version["version"], "note": note})
        return {"approval_id": approval_id, "decision": "reject",
                "version": get_version(version["id"]),
                "message": "已驳回该版本发布"}
    adapter = _adapter(version["asset_type"])
    try:
        apply_result = adapter["apply"](version["asset_id"],
                                        version["content"], actor)
    except VersioningError:
        raise
    except Exception as exc:
        _audit(actor, "", "versioning.publish_failed", version["id"],
               {"asset_type": version["asset_type"],
                "asset_id": version["asset_id"], "error": str(exc)})
        raise VersioningError(f"发布写回失败：{exc}", 500)
    published = _set_current(version, actor)
    _exec("UPDATE version_approvals SET status='approved', decided_by=?,"
          " decided_at=?, note=? WHERE id=?",
          (actor, _now(), note, approval_id))
    _audit(actor, "", "versioning.publish", version["id"],
           {"asset_type": version["asset_type"],
            "asset_id": version["asset_id"], "version": version["version"],
            "apply": apply_result})
    return {"approval_id": approval_id, "decision": "approve",
            "version": published, "apply": apply_result,
            "message": f"已发布 v{version['version']} 并写回源存储"}


def rollback(asset_type, asset_id, target_version, actor="", note=""):
    adapter = _adapter(asset_type)
    target = find_version(asset_type, asset_id, target_version)
    if target is None:
        raise VersioningError("目标版本不存在", 404)
    if target["status"] not in PUBLISHED_STATES:
        raise VersioningError(
            f"目标版本为「{target['status_label']}」状态，未曾发布，不可回滚", 409)
    current = current_version(asset_type, asset_id)
    if current and current["version"] == target["version"]:
        raise VersioningError("目标版本即当前版本，无需回滚", 409)
    errs = adapter["validate"](target["content"])
    if errs:
        raise VersioningError(f"目标版本内容校验未通过：{'；'.join(errs)}", 422)
    row = _insert_version(
        asset_type, asset_id, target["content"], "draft", actor,
        note or f"回滚至 v{target['version']}", rollback_of=target["version"])
    gate = {"passed": True, "mode": "rollback",
            "checks": [{"name": "回滚内容校验", "passed": True,
                        "detail": "目标为已发布版本，内容校验通过"}],
            "blocked_reasons": []}
    _exec("UPDATE asset_versions SET gate_json=? WHERE id=?",
          (json.dumps(gate, ensure_ascii=False), row["id"]))
    try:
        apply_result = adapter["apply"](asset_id, target["content"], actor)
    except VersioningError:
        _exec("UPDATE asset_versions SET status='rejected' WHERE id=?",
              (row["id"],))
        raise
    except Exception as exc:
        _exec("UPDATE asset_versions SET status='rejected' WHERE id=?",
              (row["id"],))
        raise VersioningError(f"回滚写回失败：{exc}", 500)
    published = _set_current(row, actor, prev_status="rolled_back")
    _audit(actor, "", "versioning.rollback", row["id"],
           {"asset_type": asset_type, "asset_id": asset_id,
            "from_version": current["version"] if current else None,
            "to_version": target["version"],
            "new_version": row["version"], "apply": apply_result})
    return {"version": published, "apply": apply_result, "gate": gate,
            "message": f"已回滚至 v{target['version']} 内容"
                       f"（生成新版本 v{row['version']}）"}


# ================= 版本对比（字段级 + 文本 diff） =================

def _is_text_field(before, after):
    return isinstance(before, str) and isinstance(after, str) and \
        (len(before) > 40 or len(after) > 40 or "\n" in before or "\n" in after)


def _text_diff_lines(before, after, cap=400):
    lines = []
    diff = difflib.unified_diff(before.splitlines(), after.splitlines(),
                                lineterm="", n=2)
    for ln in diff:
        if ln.startswith(("---", "+++", "@@")):
            continue
        kind = "add" if ln.startswith("+") else \
            "del" if ln.startswith("-") else "context"
        lines.append({"type": kind, "text": ln[1:] if ln[:1] in "+- " else ln})
        if len(lines) >= cap:
            lines.append({"type": "context", "text": "…（diff 过长已截断）"})
            break
    return lines


def _diff_walk(before, after, path, fields, texts):
    if isinstance(before, dict) and isinstance(after, dict):
        for key in sorted(set(before) | set(after)):
            _diff_walk(before.get(key), after.get(key),
                       f"{path}.{key}" if path else key, fields, texts)
        return
    if before == after:
        return
    if before is None:
        fields.append({"path": path, "change": "added",
                       "before": None, "after": after})
    elif after is None:
        fields.append({"path": path, "change": "removed",
                       "before": before, "after": None})
    elif _is_text_field(before, after):
        fields.append({"path": path, "change": "changed",
                       "before": before, "after": after, "is_text": True})
        texts.append({"path": path, "before": before, "after": after,
                      "lines": _text_diff_lines(before, after)})
    elif isinstance(before, list) and isinstance(after, list) and \
            all(isinstance(x, str) for x in before + after):
        fields.append({"path": path, "change": "changed",
                       "before": before, "after": after,
                       "added_items": sorted(set(after) - set(before)),
                       "removed_items": sorted(set(before) - set(after))})
    else:
        fields.append({"path": path, "change": "changed",
                       "before": before, "after": after})


def diff_versions(asset_type, asset_id, from_version, to_version):
    _adapter(asset_type)
    a = find_version(asset_type, asset_id, from_version)
    b = find_version(asset_type, asset_id, to_version)
    if a is None or b is None:
        raise VersioningError("对比版本不存在", 404)
    fields, texts = [], []
    _diff_walk(a["content"], b["content"], "", fields, texts)
    return {"asset_type": asset_type, "asset_id": asset_id,
            "from_version": a["version"], "to_version": b["version"],
            "from_hash": a["content_hash"][:12],
            "to_hash": b["content_hash"][:12],
            "fields": fields, "texts": texts,
            "summary": {"changed_fields": len(fields),
                        "text_fields": len(texts),
                        "identical": not fields}}


# ================= 运行版本钉住 =================

def current_versions_snapshot():
    """当前全部资产发布版本映射（Agent 运行启动时钉住）。"""
    sync_assets()
    snapshot = {}
    for r in _rows("SELECT asset_type, asset_id, version FROM asset_current"):
        snapshot.setdefault(r["asset_type"], {})[r["asset_id"]] = r["version"]
    snapshot["captured_at"] = _now()
    return snapshot


def published_content(asset_type, asset_id):
    """当前发布版本内容（供生成链读取，如上架角度模板）。"""
    current = current_version(asset_type, asset_id)
    return current["content"] if current else None


def run_versions(run_id):
    """按 run_id 查运行当时钉住的资产版本（payload 优先，trace 兜底）。"""
    payload = db.get_run(run_id)
    if payload and payload.get("versions"):
        return {"run_id": run_id, "found": True, "source": "run_payload",
                "versions": payload["versions"]}
    for event in db.list_trace(run_id):
        if event["event_type"] == "versions_pinned":
            return {"run_id": run_id, "found": True, "source": "trace",
                    "versions": event["payload"].get("versions", {})}
    if payload:
        return {"run_id": run_id, "found": False, "source": "run_payload",
                "versions": {},
                "note": "该运行未记录版本（版本中心接入前的历史运行）"}
    raise VersioningError("运行不存在", 404)
