"""管理端 Agent 治理同步（Agent-first 改造「管理端治理同步优化」线）。

纯数据函数 + 聚合视图，供 platform_admin_router / governance_router 的
治理查询端点消费。管理端只做治理：本模块不执行任务、不改运行状态，
只读聚合 runs / agent_run_events / tool_executions / agent_skill_pins /
audit_log 的真实记录，证明「配置变更只影响新运行或显式重规划，在途
运行固定其启动时的配置快照」（方案 §5.3 管理端行、§10.1）。

数据口径：
- 模型版本引用来自 runs.config_snapshot_json 的 provider/model/
  config_version（兼容 model_config/llm 嵌套段）；快照未记录的运行
  诚实归入「未记录模型快照」，不按当前配置倒推冒充。
- 技能版本引用优先 agent_skill_pins（P2 pin 落表），其次配置快照
  skills 段；pin 表不存在时明示「pin 未启用」。
- 工具治理元数据来自 tools_robust ToolSpec + tools_registry 注册表；
  side_effect 未显式标注的工具明示「未标注」（推导值单列，不冒充标注）。
- 评测门禁指标优先复用 P2 agent_budget_panel.eval_panel_data，
  运行级成功率/事件完整性/credits/写动作安全由本模块真实聚合。
无数据一律诚实空态，不造假。
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

from . import db

TERMINAL_STATUSES = {"completed", "cancelled", "failed"}
IN_FLIGHT_STATUSES = {
    "queued", "planning", "running", "waiting_input", "waiting_approval",
    "pausing", "paused", "cancelling", "interrupted",
}
RUN_LIMIT = 2000          # 单次聚合扫描的运行上限（管理端治理视图）
RUN_SAMPLE = 50           # 每组返回的引用运行样本上限
EVENT_SCAN_LIMIT = 5000   # 事件 payload 连接器标记扫描上限
AUDIT_SCAN_LIMIT = 5000   # tool_audit 拦截计数扫描上限

SIDE_EFFECT_LABELS = {"read": "只读", "draft": "草稿", "commit": "写入"}
RISK_LABELS = {"low": "低", "medium": "中", "high": "高"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _loads(v, default=None):
    try:
        return json.loads(v) if v else default
    except Exception:
        return default


def _store():
    from . import agent_run_store
    return agent_run_store


def _cols(c, table) -> set:
    try:
        return {r[1] for r in c.execute(f"PRAGMA table_info({table})").fetchall()}
    except Exception:
        try:
            c.rollback()
        except Exception:
            pass
        return set()


def _table_exists(table) -> bool:
    c = db.conn()
    try:
        return bool(_cols(c, table))
    finally:
        c.close()


def _rows(sql, params=()):
    c = db.conn()
    try:
        return [dict(r) for r in c.execute(sql, params).fetchall()]
    except Exception:
        try:
            c.rollback()
        except Exception:
            pass
        return []
    finally:
        c.close()


def _runs(limit=RUN_LIMIT) -> list:
    try:
        return _store().list_runs(None, limit=int(limit)) or []
    except Exception:
        return []


def _runs_light(limit=RUN_LIMIT) -> list:
    """gate_metrics 专用轻量运行列表：只取聚合所需列，跳过
    plan_json/payload_json 大字段的传输与逐行 JSON 解析
    （2026-12-24 性能基线：全量 _runs 热态 209–244ms/1535 行，
    是 agent-gate-metrics P95 762ms 的主因之一）。字段口径与
    _run_row 对齐（run_status 回退 status）；表不存在诚实空态。"""
    rows = _rows(
        "SELECT run_id, run_status, status, result_quality, stop_reason,"
        " budget_json, budget_used_json, config_snapshot_json FROM runs"
        " WHERE run_status IS NOT NULL ORDER BY created_at DESC LIMIT ?",
        (int(limit),))
    return [{
        "run_id": r.get("run_id"),
        "run_status": r.get("run_status") or r.get("status") or "queued",
        "result_quality": r.get("result_quality") or "not_applicable",
        "stop_reason": r.get("stop_reason"),
        "budget": _loads(r.get("budget_json"), {}) or {},
        "budget_used": _loads(r.get("budget_used_json"), {}) or {},
        "config_snapshot": _loads(r.get("config_snapshot_json"), {}) or {},
    } for r in rows]


def _run_brief(run: dict) -> dict:
    used = run.get("budget_used") or {}
    return {
        "run_id": run.get("run_id"),
        "task_id": run.get("task_id"),
        "owner_id": run.get("owner_id"),
        "run_status": run.get("run_status"),
        "result_quality": run.get("result_quality"),
        "plan_version": run.get("plan_version"),
        "credits_used": round(float(used.get("credits_used") or 0), 6),
        "credits_reserved": round(float(used.get("credits_reserved") or 0), 6),
        "created_at": run.get("created_at"),
        "updated_at": run.get("updated_at"),
    }


def _snapshot(run: dict) -> dict:
    snap = run.get("config_snapshot")
    return snap if isinstance(snap, dict) else {}


# ------------------------------------------------------------ 快照解析

_MODEL_FIELDS = ("provider", "model", "config_version", "context_window",
                 "reasoning_effort", "tool_protocol")


def _model_snapshot(snap: dict) -> dict:
    """从配置快照解析运行固定的模型配置（兼容多种嵌套形状）。

    候选段按优先级：model_config → llm → model(dict) → 顶层 →
    delegation.child_input.model_config。config_version 亦接受 version。
    全部缺失时 recorded=False（诚实标注未记录，不倒推）。
    """
    snap = snap or {}
    candidates = []
    for key in ("model_config", "llm", "model_route"):
        v = snap.get(key)
        if isinstance(v, dict):
            candidates.append(v)
    if isinstance(snap.get("model"), dict):
        candidates.append(snap["model"])
    candidates.append(snap)
    child_input = ((snap.get("delegation") or {}).get("child_input") or {})
    if isinstance(child_input.get("model_config"), dict):
        candidates.append(child_input["model_config"])
    out = {}
    for field in _MODEL_FIELDS:
        value = None
        for cand in candidates:
            v = cand.get(field)
            if v is None and field == "config_version":
                v = cand.get("version")
            if v is not None and v != "":
                value = v
                break
        out[field] = value
    if isinstance(snap.get("model"), str) and not out["model"]:
        out["model"] = snap["model"]
    out["recorded"] = bool(out["provider"] or out["model"])
    return out


def _skills_snapshot(snap: dict) -> dict:
    """快照 skills 段 → {skill_name: version}。"""
    snap = snap or {}
    out = {}
    seg = snap.get("skills") or snap.get("skill_versions") or {}
    if isinstance(seg, dict):
        for name, info in seg.items():
            if isinstance(info, dict):
                ver = info.get("version") or info.get("pinned_version")
            else:
                ver = info
            if ver is not None and str(ver) != "":
                out[str(name)] = str(ver)
    return out


def _agent_versions_snapshot(snap: dict) -> dict:
    """快照 Agent 配置版本 → {role: version}。"""
    snap = snap or {}
    out = {}
    seg = snap.get("agent_versions") or {}
    if isinstance(seg, dict):
        for role, ver in seg.items():
            if isinstance(ver, dict):
                ver = ver.get("version")
            if ver is not None and str(ver) != "":
                out[str(role)] = ver
    cfg = snap.get("agent_config") or {}
    if isinstance(cfg, dict):
        for role, info in cfg.items():
            if isinstance(info, dict) and info.get("version") is not None:
                out.setdefault(str(role), info["version"])
    agents = snap.get("agents") or []
    if isinstance(agents, list):
        for a in agents:
            if isinstance(a, dict):
                role = a.get("id") or a.get("role") or a.get("agent_role")
                if role and a.get("version") is not None:
                    out.setdefault(str(role), a["version"])
    delegation = snap.get("delegation") or {}
    if delegation.get("role") and delegation.get("agent_version") is not None:
        out.setdefault(str(delegation["role"]), delegation["agent_version"])
    return out


def _suite_snapshot(snap: dict) -> dict:
    snap = snap or {}
    suite_id = snap.get("suite_id") or (snap.get("context") or {}).get("suite_id")
    version = snap.get("suite_version")
    suite = snap.get("suite")
    if isinstance(suite, dict):
        suite_id = suite_id or suite.get("id") or suite.get("suite_id")
        version = version if version is not None else suite.get("version")
    return {"suite_id": suite_id, "version": version}


def _run_roles(run: dict) -> list:
    """运行涉及的 Agent 角色：子运行委派角色 + 计划步骤角色。"""
    roles = []
    snap = _snapshot(run)
    delegation = snap.get("delegation") or {}
    if delegation.get("role"):
        roles.append(str(delegation["role"]))
    plan = run.get("plan") or {}
    for step in plan.get("steps") or []:
        role = step.get("agent_role") if isinstance(step, dict) else None
        if role and str(role) not in roles:
            roles.append(str(role))
    return roles


def _scenario(run: dict) -> str:
    snap = _snapshot(run)
    ctx = snap.get("context") or {}
    return str(ctx.get("domain") or snap.get("suite_id") or "general")


# ------------------------------------------------------------ 当前配置

def _current_model() -> dict:
    """管理端当前生效的模型配置（无密钥）。"""
    out = {"provider": None, "model": None, "config_version": None,
           "context_window": None, "reasoning_effort": None,
           "tool_protocol": None, "mode_label": None, "source": "unknown"}
    try:
        from .config import llm_status
        st = llm_status() or {}
        out["provider"] = st.get("provider")
        out["model"] = st.get("model")
        out["mode_label"] = st.get("mode_label")
        out["source"] = "llm_status"
    except Exception:
        pass
    try:
        from .agents import model_providers as mp
        routed = mp.resolve_scene(None)
        if routed and routed.get("configured"):
            out["provider"] = routed.get("provider")
            out["model"] = routed.get("model")
            out["source"] = "scene_route"
    except Exception:
        pass
    if out["provider"] == "qoder":
        import os
        out["context_window"] = os.environ.get("QODER_CONTEXT_WINDOW", "").strip() or "1000000"
        out["reasoning_effort"] = os.environ.get("QODER_REASONING_EFFORT", "").strip() or "high"
        out["tool_protocol"] = "prompt-json"
    return out


def _current_skill_versions() -> dict:
    try:
        from . import skills_registry
        return {s["name"]: str(s.get("version") or "")
                for s in skills_registry.list_skills()}
    except Exception:
        return {}


def _skill_test_result(name: str):
    """技能自带评估用例的离线确定性执行结果（测试结果口径）。"""
    try:
        from . import skills_registry
        skill = skills_registry.load_skill(name)
        if not skill or not skill.get("valid"):
            return None
        result = skills_registry.run_skill_eval(skill)
        return {"passed": result.get("passed"), "total": result.get("total"),
                "skipped": result.get("skipped"),
                "pass_rate": result.get("pass_rate"),
                "version": str(result.get("version") or ""),
                "basis": "技能自带评估用例离线确定性执行"}
    except Exception:
        return None


def _current_agent_versions() -> dict:
    """platform_agent_versions 中每 Agent 的最新配置版本。"""
    if not _table_exists("platform_agent_versions"):
        return {}
    rows = _rows(
        "SELECT agent, MAX(version) AS v FROM platform_agent_versions"
        " GROUP BY agent")
    return {r["agent"]: int(r["v"]) for r in rows if r.get("agent")}


def _current_suite(suite_id):
    if not suite_id:
        return None
    try:
        from .services.task_center import get_suite
        suite = get_suite(suite_id)
        if not suite:
            return None
        return {"suite_id": suite_id,
                "label": suite.get("label") or suite.get("name") or "",
                "version": suite.get("version")}
    except Exception:
        return None


# ------------------------------------------------------------ 1. 版本引用

def model_version_usage(model_id=None, run_limit=RUN_LIMIT) -> dict:
    """模型/供应商版本 → 运行引用聚合（快照 provider/model/config_version）。"""
    runs = _runs(run_limit)
    groups: dict = {}
    recorded = 0
    for run in runs:
        snap = _model_snapshot(_snapshot(run))
        if model_id:
            composite = f"{snap['provider']}/{snap['model']}"
            if model_id not in (snap["model"], composite, snap["provider"]):
                continue
        key = (snap["provider"], snap["model"], snap["config_version"])
        group = groups.setdefault(key, {
            "provider": snap["provider"], "model": snap["model"],
            "config_version": snap["config_version"],
            "recorded": snap["recorded"],
            "label": (f"{snap['provider'] or '未知供应商'} / "
                      f"{snap['model'] or '未知模型'}"
                      if snap["recorded"] else "未记录模型快照"),
            "run_count": 0, "in_flight_count": 0,
            "credits_used": 0.0, "credits_reserved": 0.0,
            "last_run_at": None, "status_counts": {}, "runs": []})
        brief = _run_brief(run)
        group["run_count"] += 1
        if brief["run_status"] in IN_FLIGHT_STATUSES:
            group["in_flight_count"] += 1
        group["credits_used"] = round(
            group["credits_used"] + brief["credits_used"], 6)
        group["credits_reserved"] = round(
            group["credits_reserved"] + brief["credits_reserved"], 6)
        status = brief["run_status"] or "unknown"
        group["status_counts"][status] = group["status_counts"].get(status, 0) + 1
        created = brief["created_at"] or ""
        if created and (group["last_run_at"] is None
                        or created > group["last_run_at"]):
            group["last_run_at"] = created
        group["runs"].append(brief)
        if snap["recorded"]:
            recorded += 1
    items = []
    for group in groups.values():
        group["runs"].sort(key=lambda r: r["created_at"] or "", reverse=True)
        group["runs_truncated"] = len(group["runs"]) > RUN_SAMPLE
        group["runs"] = group["runs"][:RUN_SAMPLE]
        items.append(group)
    items.sort(key=lambda g: (not g["recorded"], -g["run_count"]))
    total = sum(g["run_count"] for g in items)
    return {
        "items": items,
        "total_runs": total,
        "recorded_runs": recorded,
        "unrecorded_runs": total - recorded,
        "current": _current_model(),
        "generated_at": _now(),
        "note": ("运行引用来自运行创建时固定的配置快照"
                 "（provider/model/config_version）；未记录快照的运行不按"
                 "当前配置倒推。" if total else
                 "暂无统一运行记录，模型版本暂无运行引用。"),
    }


def skill_version_usage(skill_name=None, run_limit=RUN_LIMIT) -> dict:
    """技能版本 → 运行引用（agent_skill_pins 优先，快照 skills 段补齐）。"""
    pin_enabled = _table_exists("agent_skill_pins")
    refs: dict = {}  # (skill, version) -> {run_id: ref}

    def add_ref(skill, version, run_id, source, at=None):
        bucket = refs.setdefault((skill, str(version)), {})
        if run_id not in bucket:
            bucket[run_id] = {"run_id": run_id, "source": source, "at": at}

    if pin_enabled:
        for r in _rows(
                "SELECT run_id, skill_name, version, pinned_at"
                " FROM agent_skill_pins ORDER BY pinned_at DESC"):
            if skill_name and r["skill_name"] != skill_name:
                continue
            add_ref(r["skill_name"], r["version"], r["run_id"], "pin",
                    r.get("pinned_at"))
    runs_by_id = {}
    for run in _runs(run_limit):
        runs_by_id[run.get("run_id")] = run
        for name, version in _skills_snapshot(_snapshot(run)).items():
            if skill_name and name != skill_name:
                continue
            add_ref(name, version, run.get("run_id"), "config_snapshot",
                    run.get("created_at"))

    current = _current_skill_versions()
    skill_names = set(current) | {s for s, _v in refs}
    if skill_name:
        skill_names = {skill_name}
    items = []
    for name in sorted(skill_names):
        versions = []
        total_refs = 0
        for (skill, version), bucket in sorted(refs.items()):
            if skill != name:
                continue
            run_refs = []
            for run_id, ref in bucket.items():
                run = runs_by_id.get(run_id) or {}
                run_refs.append({
                    "run_id": run_id,
                    "run_status": run.get("run_status"),
                    "created_at": run.get("created_at") or ref.get("at"),
                    "source": ref["source"]})
            run_refs.sort(key=lambda r: r["created_at"] or "", reverse=True)
            total_refs += len(run_refs)
            versions.append({
                "version": version,
                "is_current": current.get(name) == version,
                "run_count": len(run_refs),
                "last_ref_at": run_refs[0]["created_at"] if run_refs else None,
                "runs": run_refs[:RUN_SAMPLE],
                "runs_truncated": len(run_refs) > RUN_SAMPLE})
        versions.sort(key=lambda v: (not v["is_current"], -v["run_count"]))
        items.append({
            "skill_name": name,
            "current_version": current.get(name),
            "in_registry": name in current,
            "test_result": _skill_test_result(name) if name in current else None,
            "total_refs": total_refs,
            "versions": versions})
    items.sort(key=lambda i: (-i["total_refs"], i["skill_name"]))
    return {
        "items": items,
        "pin_enabled": pin_enabled,
        "generated_at": _now(),
        "note": ("运行引用优先来自 agent_skill_pins 固定版本，快照 skills 段补齐；"
                 "新运行固定当时版本，技能文件变更只影响新运行。"
                 if pin_enabled else
                 "技能版本 pin 未启用（agent_skill_pins 表不存在），"
                 "运行引用仅来自配置快照 skills 段。"),
    }


def agent_config_usage(run_limit=RUN_LIMIT) -> dict:
    """Agent 角色/套件配置版本 → 运行引用汇总。"""
    runs = _runs(run_limit)
    current_agents = _current_agent_versions()
    agent_groups: dict = {}
    suite_groups: dict = {}

    def add_agent(role, version, run):
        key = (role, version)
        group = agent_groups.setdefault(key, {
            "agent_role": role, "config_version": version,
            "recorded": version is not None,
            "current_version": current_agents.get(role),
            "is_current": (version is not None
                           and current_agents.get(role) == version),
            "run_count": 0, "in_flight_count": 0, "runs": [],
            "_seen": set()})
        if run.get("run_id") in group["_seen"]:
            return
        group["_seen"].add(run.get("run_id"))
        group["run_count"] += 1
        if run.get("run_status") in IN_FLIGHT_STATUSES:
            group["in_flight_count"] += 1
        group["runs"].append(_run_brief(run))

    for run in runs:
        snap = _snapshot(run)
        versions = _agent_versions_snapshot(snap)
        for role in _run_roles(run):
            add_agent(role, versions.get(role), run)
        suite = _suite_snapshot(snap)
        if suite["suite_id"]:
            key = (suite["suite_id"], suite["version"])
            group = suite_groups.setdefault(key, {
                "suite_id": suite["suite_id"], "version": suite["version"],
                "recorded": suite["version"] is not None,
                "run_count": 0, "in_flight_count": 0, "runs": []})
            group["run_count"] += 1
            if run.get("run_status") in IN_FLIGHT_STATUSES:
                group["in_flight_count"] += 1
            group["runs"].append(_run_brief(run))

    agents = []
    for group in agent_groups.values():
        group.pop("_seen", None)
        group["runs"].sort(key=lambda r: r["created_at"] or "", reverse=True)
        group["runs_truncated"] = len(group["runs"]) > RUN_SAMPLE
        group["runs"] = group["runs"][:RUN_SAMPLE]
        agents.append(group)
    agents.sort(key=lambda g: (g["agent_role"], not g["recorded"],
                               -g["run_count"]))
    suites = []
    for group in suite_groups.values():
        current = _current_suite(group["suite_id"])
        group["label"] = (current or {}).get("label") or group["suite_id"]
        group["current_version"] = (current or {}).get("version")
        group["is_current"] = (group["version"] is not None
                               and group["current_version"] == group["version"])
        group["runs"].sort(key=lambda r: r["created_at"] or "", reverse=True)
        group["runs_truncated"] = len(group["runs"]) > RUN_SAMPLE
        group["runs"] = group["runs"][:RUN_SAMPLE]
        suites.append(group)
    suites.sort(key=lambda g: -g["run_count"])
    return {
        "agents": agents,
        "suites": suites,
        "generated_at": _now(),
        "note": ("Agent 角色来自子运行委派与计划步骤；配置版本来自运行快照，"
                 "未记录版本的运行明示「未记录」，不按当前版本倒推。"
                 if runs else "暂无统一运行记录，暂无 Agent/套件运行引用。"),
    }


def effective_config(run_id: str):
    """单运行实际生效配置快照 vs 管理端当前配置差异。运行不存在返回 None。"""
    try:
        run = _store().get_run(run_id)
    except Exception:
        run = None
    if run is None:
        return None
    snap = _snapshot(run)
    model = _model_snapshot(snap)
    # 技能：pin 优先，快照补齐，标注来源
    skills = {}
    try:
        from . import skills_registry
        for name, version in skills_registry.list_skill_pins(run_id).items():
            skills[name] = {"version": str(version), "source": "pin"}
    except Exception:
        pass
    for name, version in _skills_snapshot(snap).items():
        skills.setdefault(name, {"version": version, "source": "config_snapshot"})
    suite = _suite_snapshot(snap)
    agent_versions = _agent_versions_snapshot(snap)
    effective = {
        "provider": model["provider"], "model": model["model"],
        "config_version": model["config_version"],
        "context_window": model["context_window"],
        "reasoning_effort": model["reasoning_effort"],
        "tool_protocol": model["tool_protocol"],
        "model_recorded": model["recorded"],
        "skills": skills,
        "suite": suite,
        "agent_versions": agent_versions,
        "roles": _run_roles(run),
        "plan_version": run.get("plan_version"),
    }
    current_model = _current_model()
    current_skills = _current_skill_versions()
    current_agents = _current_agent_versions()
    current_suite = _current_suite(suite["suite_id"])
    current = {
        "provider": current_model["provider"], "model": current_model["model"],
        "config_version": current_model["config_version"],
        "context_window": current_model["context_window"],
        "reasoning_effort": current_model["reasoning_effort"],
        "tool_protocol": current_model["tool_protocol"],
        "skills": {k: {"version": v, "source": "registry"}
                   for k, v in current_skills.items()},
        "suite": current_suite,
        "agent_versions": current_agents,
    }
    diff = []
    unrecorded = []
    for field in _MODEL_FIELDS:
        run_value, cur_value = effective[field], current[field]
        if run_value is None:
            unrecorded.append(field)
        elif cur_value is not None and str(run_value) != str(cur_value):
            diff.append({"field": field, "run_value": run_value,
                         "current_value": cur_value,
                         "note": "管理端当前配置已变更，本运行仍按启动时快照执行"})
    for name, info in skills.items():
        cur = current_skills.get(name)
        if cur is not None and cur != info["version"]:
            diff.append({"field": f"skill:{name}", "run_value": info["version"],
                         "current_value": cur,
                         "note": "技能注册表已更新版本，本运行固定其 pin 版本"})
    for role, version in agent_versions.items():
        cur = current_agents.get(role)
        if cur is not None and str(cur) != str(version):
            diff.append({"field": f"agent:{role}", "run_value": version,
                         "current_value": cur,
                         "note": "Agent 配置已保存新版本，本运行固定启动版本"})
    if (suite["version"] is not None and current_suite
            and current_suite.get("version") is not None
            and str(current_suite["version"]) != str(suite["version"])):
        diff.append({"field": "suite_version", "run_value": suite["version"],
                     "current_value": current_suite["version"],
                     "note": "套件已更新版本，本运行固定启动版本"})
    if not model["recorded"]:
        unrecorded.append("model_snapshot")
    budget = {}
    try:
        budget = _store().get_budget(run_id)
    except Exception:
        budget = {"budget": run.get("budget") or {},
                  "used": run.get("budget_used") or {}}
    in_flight = run.get("run_status") in IN_FLIGHT_STATUSES
    return {
        "run_id": run_id,
        "run": _run_brief(run),
        "in_flight": in_flight,
        "effective": effective,
        "current": current,
        "diff": diff,
        "unrecorded": unrecorded,
        "budget": budget,
        "fixed_note": ("运行配置在创建时固定为快照：管理端后续改配置只影响"
                       "新运行或显式重规划，不会静默改变本运行。"
                       + ("本运行在途，差异项即为已发生的配置变更。"
                          if in_flight and diff else
                          "本运行与当前配置无差异。" if not diff else
                          "本运行已结束，差异项为其后发生的配置变更。")),
        "generated_at": _now(),
    }


def config_change_impact(change: dict) -> dict:
    """配置变更影响预检：只影响新运行或显式重规划，在途运行不受影响。"""
    change = change or {}
    kind = str(change.get("kind") or "")
    target = str(change.get("target") or "")
    runs = _runs()
    in_flight = [r for r in runs if r.get("run_status") in IN_FLIGHT_STATUSES]

    def references(run) -> bool:
        if not target:
            return True
        snap = _snapshot(run)
        if kind == "model":
            m = _model_snapshot(snap)
            return target in (m["model"], m["provider"],
                              f"{m['provider']}/{m['model']}")
        if kind == "skill":
            return target in _skills_snapshot(snap)
        if kind == "agent":
            return target in _run_roles(run)
        if kind == "suite":
            return _suite_snapshot(snap)["suite_id"] == target
        if kind == "tool":
            rows = _rows(
                "SELECT COUNT(*) AS n FROM tool_executions"
                " WHERE run_id=? AND tool_name=?",
                (run.get("run_id"), target))
            return bool(rows and rows[0]["n"])
        return True

    referencing = [r for r in in_flight if references(r)]
    kind_label = {"model": "模型配置", "skill": "技能配置",
                  "agent": "Agent 配置", "suite": "套件配置",
                  "tool": "工具启停/治理"}.get(kind, "配置")
    return {
        "change": {"kind": kind, "target": target,
                   "summary": change.get("summary") or ""},
        "applies_to": "new_runs_only",
        "in_flight_total": len(in_flight),
        "in_flight_referencing": len(referencing),
        "in_flight_affected": 0,
        "in_flight_sample": [r.get("run_id") for r in referencing[:20]],
        "explanation": (f"{kind_label}变更只影响新运行或显式重规划："
                        f"当前 {len(in_flight)} 个在途运行固定其启动时的"
                        "配置快照，不会被静默改变；"
                        f"其中 {len(referencing)} 个在途运行引用了该配置，"
                        "它们将按旧版本跑完或等待人工显式重规划。"),
        "next_run_effect": "保存后，下一次新建运行即采用新配置；"
                           "在途运行如需切换，须由运营端显式重规划。",
        "generated_at": _now(),
    }


# ------------------------------------------------------------ 2. 工具治理

def _explicit_side_effect_names() -> dict:
    """显式标注 side_effect 的工具来源判定（不猜测推导值）。

    返回 {tool_name: "explicit"|"derived"}；未在任何已知注册面出现的
    动态工具不在表中，治理视图标「未标注」。
    """
    out = {}
    try:
        from .agents.tools_registry import LOCAL_TOOLS
        for name, entry in LOCAL_TOOLS.items():
            out[name] = "explicit" if "side_effect" in entry else "derived"
    except Exception:
        pass
    try:
        from .connectors.mcp_tools import MCP_TOOL_DESCRIPTORS
        for d in MCP_TOOL_DESCRIPTORS:
            ann = d.get("annotations") or {}
            out[d["name"]] = ("explicit" if ("side_effect" in d
                                             or "side_effect" in ann)
                              else "derived")
    except Exception:
        pass
    try:
        from . import agent_loops
        for name in agent_loops.LOOP_TOOL_NAMES:
            out[name] = "explicit"  # register_loop_tools 显式声明
    except Exception:
        pass
    return out


def _tool_connector_map() -> dict:
    """tool_name → (connector_id, connector_name, kind)。"""
    out = {}
    try:
        from .agents.tools_registry import LOCAL_TOOLS
        for name in LOCAL_TOOLS:
            out[name] = (("sorftime", "Sorftime（跨境电商数据 MCP）", "mcp_server")
                         if name == "sorftime_call" else
                         ("builtin-tools", "内置工具服务", "mcp_server"))
    except Exception:
        pass
    platform_of = {
        "send_dingtalk_card": ("dingtalk", "钉钉"),
        "send_feishu_card": ("feishu", "飞书"),
        "send_wecom_message": ("wecom", "企业微信"),
        "send_webhook_message": ("webhook", "通用 Webhook"),
        "request_approval": ("approval", "审批请求"),
    }
    try:
        from .connectors.freefall_connector import FREEFALL_TOOL_DEFS
        for _name in FREEFALL_TOOL_DEFS:
            out[_name] = ("freefall", "Freefall（桌面电脑操作 MCP）",
                          "mcp_server")
    except Exception:
        pass
    try:
        from .connectors.mcp_tools import MCP_TOOL_DESCRIPTORS
        for d in MCP_TOOL_DESCRIPTORS:
            if d["name"].startswith("freefall."):
                continue  # Freefall 映射已在上方登记（mcp_server）
            cid, cname = platform_of.get(
                d["name"], ("connector-tools", "连接器工具服务"))
            out[d["name"]] = (cid, cname, "platform_connector")
    except Exception:
        pass
    try:
        from . import agent_loops
        for name in agent_loops.LOOP_TOOL_NAMES:
            out[name] = ("builtin-tools", "内置工具服务", "mcp_server")
    except Exception:
        pass
    try:
        from .connectors.domestic_mcp import DOMESTIC_MCP
        for entry in DOMESTIC_MCP:
            for tool in entry.get("tools") or []:
                out.setdefault(tool, (entry["id"], entry["name"], "mcp_server"))
    except Exception:
        pass
    return out


def _tool_enabled_map() -> dict:
    """平台工具启停状态（platform_mcp_tool_state/servers；表缺失时空）。"""
    state = {}
    custom_ids = set()
    server_enabled = {}
    if _table_exists("platform_mcp_tool_state"):
        for r in _rows("SELECT server_id, tool_name, enabled"
                       " FROM platform_mcp_tool_state"):
            state[(r["server_id"], r["tool_name"])] = bool(r["enabled"])
    if _table_exists("platform_mcp_servers"):
        for r in _rows("SELECT id, enabled, source FROM platform_mcp_servers"):
            server_enabled[r["id"]] = bool(r["enabled"])
            if r.get("source") == "custom":
                custom_ids.add(r["id"])
    return {"state": state, "custom_ids": custom_ids,
            "server_enabled": server_enabled}


def _tool_run_refs() -> dict:
    """tool_executions 按工具聚合：执行次数/运行数/最近时间/状态分布。"""
    out = {}
    if not _table_exists("tool_executions"):
        return out
    for r in _rows(
            "SELECT tool_name, status, COUNT(*) AS n,"
            " COUNT(DISTINCT run_id) AS runs, MAX(created_at) AS last_at"
            " FROM tool_executions GROUP BY tool_name, status"):
        item = out.setdefault(r["tool_name"], {
            "executions": 0, "runs": 0, "last_at": None, "statuses": {}})
        item["executions"] += int(r["n"] or 0)
        item["statuses"][r["status"] or "unknown"] = int(r["n"] or 0)
        if r.get("last_at") and (item["last_at"] is None
                                 or r["last_at"] > item["last_at"]):
            item["last_at"] = r["last_at"]
    for r in _rows(
            "SELECT tool_name, COUNT(DISTINCT run_id) AS runs"
            " FROM tool_executions GROUP BY tool_name"):
        if r["tool_name"] in out:
            out[r["tool_name"]]["runs"] = int(r["runs"] or 0)
    return out


def tool_governance_list() -> list:
    """统一工具治理视图：元数据 + 启停 + 运行引用（未标注明示）。"""
    from . import tools_robust
    try:
        from . import agent_loops  # noqa: F401  (import 即注册闭环工具规格)
    except Exception:
        pass
    specs = {}
    try:
        for s in tools_robust.list_specs():
            specs[s["name"]] = s
    except Exception:
        specs = {}
    explicit = _explicit_side_effect_names()
    connectors = _tool_connector_map()
    enabled_map = _tool_enabled_map()
    refs = _tool_run_refs()
    # 国内 MCP 目录中本地无执行器的工具也纳入治理视图（副作用未标注）
    domestic_only = {}
    try:
        from .connectors.domestic_mcp import DOMESTIC_MCP
        from .connectors.mcp_tools import MCP_TOOL_DESCRIPTORS
        desc = {d["name"]: d["description"] for d in MCP_TOOL_DESCRIPTORS}
        for entry in DOMESTIC_MCP:
            for tool in entry.get("tools") or []:
                if tool not in specs:
                    domestic_only[tool] = {
                        "description": desc.get(
                            tool, f"{entry['name']} 工具 {tool}"),
                        "server_id": entry["id"]}
    except Exception:
        domestic_only = {}

    items = []
    for name in sorted(set(specs) | set(domestic_only)):
        spec = specs.get(name)
        connector_id, connector_name, _kind = connectors.get(
            name, ("builtin-tools", "内置工具服务", "mcp_server"))
        server_id = (domestic_only.get(name) or {}).get("server_id") \
            or connector_id
        if spec is not None:
            derived_value = spec.get("side_effect") or ""
            source = explicit.get(name)
            if source is None and (spec.get("approval_required")
                                   or spec.get("risk_level") not in (None, "low")
                                   or derived_value == "draft"):
                source = "explicit"  # 推导不可能产生这些值，必为显式声明
            annotated = source == "explicit"
            if annotated:
                label = SIDE_EFFECT_LABELS.get(derived_value, derived_value)
            elif source == "derived":
                label = (f"未标注（按幂等性推导："
                         f"{SIDE_EFFECT_LABELS.get(derived_value, derived_value)}）")
            else:
                label = "未标注"
            side_effect = derived_value or None
            risk_level = spec.get("risk_level") or "low"
            risk_annotated = annotated
            approval_required = bool(spec.get("approval_required"))
            permission_scope = list(spec.get("permission_scope") or [])
            description = spec.get("description") or ""
            category = spec.get("category") or ""
            idempotent = bool(spec.get("idempotent"))
            idempotency_policy = spec.get("idempotency_policy") or ""
            result_provenance = spec.get("result_provenance") or ""
            executable = True
        else:
            side_effect, label, annotated = None, "未标注", False
            risk_level, risk_annotated = None, False
            approval_required = False
            permission_scope = []
            description = domestic_only[name]["description"]
            category = "perception"
            idempotent, idempotency_policy, result_provenance = False, "", ""
            executable = False
        state = enabled_map["state"]
        if (server_id, name) in state:
            enabled = state[(server_id, name)]
        else:
            enabled = server_id not in enabled_map["custom_ids"]
        ref = refs.get(name) or {}
        items.append({
            "name": name,
            "description": description,
            "category": category,
            "side_effect": side_effect,
            "side_effect_label": label,
            "side_effect_annotated": annotated,
            "risk_level": risk_level,
            "risk_label": (RISK_LABELS.get(risk_level, risk_level)
                           if risk_annotated else "未标注"),
            "risk_annotated": risk_annotated,
            "approval_required": approval_required,
            "permission_scope": permission_scope,
            "idempotent": idempotent,
            "idempotency_policy": idempotency_policy,
            "result_provenance": result_provenance,
            "executable": executable,
            "enabled": enabled,
            "server_enabled": enabled_map["server_enabled"].get(server_id, True),
            "server_id": server_id,
            "connector_id": connector_id,
            "connector_name": connector_name,
            "run_ref_count": int(ref.get("executions") or 0),
            "run_count": int(ref.get("runs") or 0),
            "last_run_at": ref.get("last_at"),
            "execution_statuses": ref.get("statuses") or {},
        })
    return items


def tool_governance_map() -> dict:
    return {t["name"]: t for t in tool_governance_list()}


# ------------------------------------------------------------ 3. 连接器引用

def _event_connector_refs() -> dict:
    """agent_run_events payload 中的 connector 标记聚合。"""
    out = {}
    if not _table_exists("agent_run_events"):
        return out
    rows = _rows(
        "SELECT run_id, occurred_at, payload_json FROM agent_run_events"
        " ORDER BY seq DESC LIMIT ?", (EVENT_SCAN_LIMIT,))

    def scan(node, hits):
        if isinstance(node, dict):
            for key, value in node.items():
                if key in ("connector", "connector_id", "server_id",
                           "platform") and isinstance(value, str) and value:
                    hits.add(value)
                else:
                    scan(value, hits)
        elif isinstance(node, list):
            for v in node:
                scan(v, hits)

    for r in rows:
        payload = _loads(r.get("payload_json"), {})
        hits = set()
        scan(payload, hits)
        for cid in hits:
            item = out.setdefault(cid, {"events": 0, "runs": set(),
                                        "last_at": None})
            item["events"] += 1
            item["runs"].add(r.get("run_id"))
            at = r.get("occurred_at")
            if at and (item["last_at"] is None or at > item["last_at"]):
                item["last_at"] = at
    return out


def connector_run_refs(connector_id=None) -> dict:
    """连接器 → 引用它的运行/工具执行计数与最近时间。"""
    tool_map = _tool_connector_map()
    refs = _tool_run_refs()
    items: dict = {}

    def bucket(cid, name, kind):
        return items.setdefault(cid, {
            "connector_id": cid, "name": name, "kind": kind,
            "tools": [], "tool_execution_count": 0, "run_count": 0,
            "event_ref_count": 0, "last_ref_at": None,
            "aliases": [cid], "_runs": set()})

    for tool, (cid, cname, kind) in tool_map.items():
        item = bucket(cid, cname, kind)
        item["tools"].append(tool)
        ref = refs.get(tool)
        if ref:
            item["tool_execution_count"] += int(ref.get("executions") or 0)
            if ref.get("last_at") and (item["last_ref_at"] is None
                                       or ref["last_at"] > item["last_ref_at"]):
                item["last_ref_at"] = ref["last_at"]
    if _table_exists("tool_executions"):
        for r in _rows(
                "SELECT tool_name, run_id FROM tool_executions"
                " WHERE run_id IS NOT NULL"):
            cid = tool_map.get(r["tool_name"], (None,))[0]
            if cid and cid in items:
                items[cid]["_runs"].add(r["run_id"])
    for cid, ev in _event_connector_refs().items():
        item = items.get(cid)
        if item is None:
            item = bucket(cid, cid, "event_marker")
        item["event_ref_count"] += ev["events"]
        item["_runs"] |= {r for r in ev["runs"] if r}
        if ev["last_at"] and (item["last_ref_at"] is None
                              or ev["last_at"] > item["last_ref_at"]):
            item["last_ref_at"] = ev["last_at"]
    out = []
    for item in items.values():
        item["run_count"] = len(item.pop("_runs"))
        item["tools"] = sorted(set(item["tools"]))
        if connector_id and connector_id not in (
                item["connector_id"], *item["aliases"]):
            continue
        out.append(item)
    out.sort(key=lambda i: (-i["tool_execution_count"], -i["run_count"],
                            i["connector_id"]))
    has_refs = any(i["tool_execution_count"] or i["event_ref_count"]
                   for i in out)
    return {
        "items": out,
        "generated_at": _now(),
        "note": ("运行引用来自 tool_executions 工具执行记录与运行事件"
                 " payload 的 connector 标记。" if has_refs else
                 "暂无连接器运行引用：尚无工具执行或事件标记引用连接器。"),
    }


# ------------------------------------------------------------ 4. 门禁指标

def _event_integrity(sample=50) -> dict:
    if not _table_exists("agent_run_events"):
        return {"available": False, "checked_runs": 0, "ok_runs": 0,
                "integrity_rate": None, "broken": [],
                "note": "agent_run_events 表不存在，事件完整性无从校验"}
    rows = _rows(
        "SELECT run_id, COUNT(*) AS n, MIN(seq) AS min_seq,"
        " MAX(seq) AS max_seq FROM agent_run_events GROUP BY run_id"
        " ORDER BY MAX(occurred_at) DESC LIMIT ?", (int(sample),))
    if not rows:
        return {"available": False, "checked_runs": 0, "ok_runs": 0,
                "integrity_rate": None, "broken": [],
                "note": "暂无运行事件，事件完整性无样本"}
    last_seq = {r["run_id"]: int(r["last_event_seq"] or 0)
                for r in _rows("SELECT run_id, last_event_seq FROM runs")}
    broken = []
    ok = 0
    for r in rows:
        n, mn, mx = int(r["n"]), int(r["min_seq"] or 0), int(r["max_seq"] or 0)
        problems = []
        if mn != 1:
            problems.append(f"起始 seq 为 {mn}（应为 1）")
        if n != mx:
            problems.append(f"事件数 {n} 与最大 seq {mx} 不一致（存在缺口）")
        expected_last = last_seq.get(r["run_id"])
        if expected_last is not None and expected_last != mx:
            problems.append(f"runs.last_event_seq={expected_last} 与事件最大 seq {mx} 不一致")
        if problems:
            missing = []
            if n != mx and mx - n <= 20:
                seqs = {int(s["seq"]) for s in _rows(
                    "SELECT seq FROM agent_run_events WHERE run_id=?",
                    (r["run_id"],))}
                missing = [s for s in range(1, mx + 1) if s not in seqs][:20]
            broken.append({"run_id": r["run_id"], "event_count": n,
                           "max_seq": mx, "missing_seqs": missing,
                           "problems": problems})
        else:
            ok += 1
    checked = len(rows)
    return {"available": True, "checked_runs": checked, "ok_runs": ok,
            "integrity_rate": round(ok / checked, 4) if checked else None,
            "broken": broken[:20],
            "note": f"抽查最近 {checked} 个有事件的运行：seq 自 1 连续、"
                    "事件数与最大 seq 一致、与 runs.last_event_seq 对齐。"}


def _write_safety() -> dict:
    commit_tools = set()
    try:
        from . import tools_robust
        commit_tools = {s["name"] for s in tools_robust.list_specs()
                        if s.get("side_effect") == "commit"}
    except Exception:
        commit_tools = set()
    executions = {"total": 0, "unknown": 0, "failed": 0, "succeeded": 0,
                  "running": 0, "pending": 0}
    unknown_runs = []
    if _table_exists("tool_executions"):
        for r in _rows(
                "SELECT tool_name, status, run_id, COUNT(*) AS n"
                " FROM tool_executions GROUP BY tool_name, status, run_id"):
            if r["tool_name"] not in commit_tools:
                continue
            n = int(r["n"] or 0)
            executions["total"] += n
            status = r["status"] or "unknown"
            if status in executions:
                executions[status] += n
            if status == "unknown" and r.get("run_id") \
                    and r["run_id"] not in unknown_runs:
                unknown_runs.append(r["run_id"])
    blocked = {"permission_denied": 0, "approval_required": 0,
               "budget_exceeded": 0, "schema_invalid": 0}
    scanned = 0
    if _table_exists("trace_events"):
        for r in _rows(
                "SELECT payload_json FROM trace_events"
                " WHERE event_type='tool_audit' ORDER BY id DESC LIMIT ?",
                (AUDIT_SCAN_LIMIT,)):
            scanned += 1
            outcome = (_loads(r.get("payload_json"), {}) or {}).get("outcome")
            if outcome in blocked:
                blocked[outcome] += 1
    approvals_rejected = 0
    if _table_exists("agent_approvals"):
        rows = _rows("SELECT COUNT(*) AS n FROM agent_approvals"
                     " WHERE status='rejected'")
        approvals_rejected = int(rows[0]["n"]) if rows else 0
    return {
        "commit_tools": sorted(commit_tools),
        "executions": executions,
        "unknown_runs": unknown_runs[:20],
        "blocked": blocked,
        "blocked_total": sum(blocked.values()),
        "approvals_rejected": approvals_rejected,
        "basis": ("写动作 = ToolSpec side_effect=commit 的工具执行"
                  "（tool_executions）；unknown 为结果未知待对账；被拦截 = "
                  f"tool_audit 审计 outcome（近 {scanned} 条）中的权限/审批/"
                  "预算/schema 拦截；审批驳回来自 agent_approvals。"),
    }


def smoothness_metrics(runs=None) -> dict:
    """运行丝滑度治理指标（Agent 体验重做轮）：看门狗恢复、停滞报错、
    澄清自动填充、证据修复成功率。全部来自 agent_run_events 真实聚合，
    无事件时诚实空态，不造假。"""
    if not _table_exists("agent_run_events"):
        return {"available": False,
                "note": "agent_run_events 表不存在，丝滑度指标无从聚合"}
    rows = _rows(
        "SELECT type AS event_type, COUNT(*) AS n FROM agent_run_events"
        " WHERE type IN ('watchdog.triggered','watchdog.recovered',"
        "'input.auto_filled','input.required','evidence.gap_diagnosed',"
        "'evidence.repair_attempted','evidence.repaired',"
        "'evidence.action_required','approval.required',"
        "'clarification.timeout','step.blocked')"
        " GROUP BY type")
    counts = {r["event_type"]: int(r["n"] or 0) for r in rows}
    runs = runs if runs is not None else _runs()
    stall_failed = [r.get("run_id") for r in runs
                    if r.get("run_status") == "failed"
                    and any(k in str(r.get("stop_reason") or "")
                            for k in ("stall", "watchdog", "停滞", "看门狗"))]
    diagnosed = counts.get("evidence.gap_diagnosed", 0)
    repaired = counts.get("evidence.repaired", 0)
    return {
        "available": True,
        "watchdog_triggered": counts.get("watchdog.triggered", 0),
        "watchdog_recovered": counts.get("watchdog.recovered", 0),
        "stall_failed_runs": len(stall_failed),
        "stall_failed_sample": stall_failed[:20],
        "auto_filled": counts.get("input.auto_filled", 0),
        "input_required": counts.get("input.required", 0),
        "clarification_timeouts": counts.get("clarification.timeout", 0),
        "evidence_gap_diagnosed": diagnosed,
        "evidence_repair_attempted": counts.get("evidence.repair_attempted", 0),
        "evidence_repaired": repaired,
        "evidence_action_required": counts.get("evidence.action_required", 0),
        "evidence_repair_success_rate": (
            round(repaired / diagnosed, 4) if diagnosed else None),
        "approval_required": counts.get("approval.required", 0),
        "step_blocked": counts.get("step.blocked", 0),
        "basis": ("看门狗恢复 = watchdog.recovered 事件数；停滞报错 = "
                  "failed 且 stop_reason 含 stall/watchdog 的运行数；"
                  "自动填充 = input.auto_filled 事件数；证据修复成功率 = "
                  "evidence.repaired / evidence.gap_diagnosed。"),
    }


def gate_metrics(run_limit=RUN_LIMIT) -> dict:
    """评测与发布门禁指标：成功率/事件完整性/credits/写动作安全。"""
    runs = _runs_light(run_limit)
    scenarios: dict = {}
    totals = {"runs": len(runs), "completed": 0, "verified": 0, "failed": 0,
              "cancelled": 0, "in_flight": 0, "insufficient_evidence": 0,
              "safety_blocked": 0}
    credits = {"reserved": 0.0, "used": 0.0, "budget_total": 0.0,
               "runs_with_budget": 0, "over_limit_runs": 0,
               "over_limit_sample": []}
    for run in runs:
        scenario = _scenario(run)
        bucket = scenarios.setdefault(scenario, {
            "scenario": scenario, "runs": 0, "completed": 0, "verified": 0,
            "insufficient_evidence": 0, "safety_blocked": 0, "failed": 0,
            "cancelled": 0, "in_flight": 0, "success_rate": None})
        status = run.get("run_status") or ""
        quality = run.get("result_quality") or ""
        stop_reason = str(run.get("stop_reason") or "")
        safety_blocked = any(k in stop_reason for k in
                             ("critic", "blocked", "safety"))
        bucket["runs"] += 1
        if status == "completed":
            bucket["completed"] += 1
            totals["completed"] += 1
            if quality == "verified":
                bucket["verified"] += 1
                totals["verified"] += 1
        if quality == "insufficient_evidence":
            bucket["insufficient_evidence"] += 1
            totals["insufficient_evidence"] += 1
        if safety_blocked:
            bucket["safety_blocked"] += 1
            totals["safety_blocked"] += 1
        if status == "failed":
            bucket["failed"] += 1
            totals["failed"] += 1
        if status == "cancelled":
            bucket["cancelled"] += 1
            totals["cancelled"] += 1
        if status in IN_FLIGHT_STATUSES:
            bucket["in_flight"] += 1
            totals["in_flight"] += 1
        budget = run.get("budget") or {}
        used = run.get("budget_used") or {}
        max_credits = float(budget.get("max_credits") or 0)
        used_c = float(used.get("credits_used") or 0)
        reserved_c = float(used.get("credits_reserved") or 0)
        credits["used"] = round(credits["used"] + used_c, 6)
        credits["reserved"] = round(credits["reserved"] + reserved_c, 6)
        if max_credits > 0:
            credits["runs_with_budget"] += 1
            credits["budget_total"] = round(
                credits["budget_total"] + max_credits, 6)
            if used_c + reserved_c >= max_credits:
                credits["over_limit_runs"] += 1
                if len(credits["over_limit_sample"]) < 20:
                    credits["over_limit_sample"].append(run.get("run_id"))
    scenario_items = []
    for bucket in scenarios.values():
        if bucket["completed"]:
            bucket["success_rate"] = round(
                bucket["verified"] / bucket["completed"], 4)
        scenario_items.append(bucket)
    scenario_items.sort(key=lambda b: -b["runs"])
    totals["success_rate"] = (round(totals["verified"] / totals["completed"], 4)
                              if totals["completed"] else None)
    try:
        from .agent_budget_panel import eval_panel_data
        eval_panel = eval_panel_data()
        eval_panel_source = "agent_budget_panel.eval_panel_data（P2）"
    except Exception:
        eval_panel = {"available": False,
                      "note": "P2 评估面板模块不可用，仅展示本模块运行聚合"}
        eval_panel_source = "unavailable"
    return {
        "available": bool(runs),
        "generated_at": _now(),
        "run_totals": totals,
        "success_by_scenario": scenario_items,
        "event_integrity": _event_integrity(),
        "credits": credits,
        "write_safety": _write_safety(),
        "eval_panel": eval_panel,
        "eval_panel_source": eval_panel_source,
        "chain_metrics": chain_metrics(runs),
        "smoothness": smoothness_metrics(runs),
        "basis": ("任务成功率 = completed 且 result_quality=verified 占比"
                  "（分母为 completed 运行）；缺数据"
                  "（insufficient_evidence）与安全拦截（stop_reason 含 "
                  "critic/blocked/safety）单独统计，不计入成功。"),
        "note": ("" if runs else
                 "暂无统一运行记录：门禁指标为空态，产生运行后自动聚合。"),
    }


# ------------------------------------------------------------ 5. 审计追溯

def audit_by_run(run_id: str, limit=300) -> dict:
    """按 run_id 追溯：治理审计 + 运行事件合并时间线。"""
    try:
        run = _store().get_run(run_id)
    except Exception:
        run = None
    items = []
    audit_count = 0
    if _table_exists("audit_log"):
        escaped = (str(run_id).replace("\\", "\\\\")
                   .replace("%", "\\%").replace("_", "\\_"))
        rows = _rows(
            "SELECT id, actor, role, action, target_type, target_id,"
            " detail_json, ip, request_id, created_at FROM audit_log"
            " WHERE target_id=? OR detail_json LIKE ? ESCAPE '\\'"
            " ORDER BY created_at ASC, id ASC LIMIT ?",
            (run_id, f"%{escaped}%", int(limit)))
        sensitive_prefixes = ()
        try:
            from .services.governance_store import SENSITIVE_AUDIT_PREFIXES
            sensitive_prefixes = tuple(SENSITIVE_AUDIT_PREFIXES)
        except Exception:
            pass
        for r in rows:
            audit_count += 1
            items.append({
                "time": r.get("created_at"), "source": "audit",
                "actor": r.get("actor") or "", "role": r.get("role") or "",
                "action": r.get("action") or "",
                "target_type": r.get("target_type") or "",
                "target_id": r.get("target_id") or "",
                "detail": _loads(r.get("detail_json"), {}) or {},
                "ip": r.get("ip") or "",
                "sensitive": any(str(r.get("action") or "").startswith(p)
                                 for p in sensitive_prefixes)})
    event_count = 0
    try:
        from . import agent_events
        for ev in agent_events.list_events(run_id, after_seq=0, limit=500):
            event_count += 1
            items.append({
                "time": ev.get("occurred_at"), "source": "event",
                "actor": ev.get("agent_role") or "system",
                "role": ev.get("agent_role") or "",
                "action": ev.get("type") or "",
                "seq": ev.get("seq"), "step_id": ev.get("step_id") or "",
                "event_id": ev.get("event_id"),
                "detail": ev.get("payload") or {}})
    except Exception:
        pass
    items.sort(key=lambda i: (i["time"] or "", i["source"]))
    return {
        "run_id": run_id,
        "run_exists": run is not None,
        "run": _run_brief(run) if run else None,
        "items": items[:int(limit)],
        "counts": {"audit": audit_count, "events": event_count,
                   "total": len(items)},
        "generated_at": _now(),
        "note": ("合并视图：audit_log 中 target 关联该 run 的治理动作 + "
                 "agent_run_events 运行事件，按时间排序。"
                 if items else
                 "该 run_id 暂无审计记录与运行事件（运行不存在或尚未产生记录）。"),
    }


# ------------------------------------------------------------ 6. v19 运行治理
# Thread/Turn 线程审计、会话授权治理、两级模型、Crawl4AI 数据源、
# 浏览器工具、MCP 对外暴露、真实链路门禁指标（管理端同步更新线）。
#
# 配置口径（与全站一致）：治理配置落 admin_governance_config（带版本
# 与历史），写入后同步应用到进程 env（PLANNER_MODEL / CRAWL4AI_* /
# BROWSER_ALLOWLIST_DOMAINS / CP_DRY_RUN 等既有 env 口径），使既有
# config.* 读取面立即反映；进程重启后首次治理读取时按落库值再水合
# env。所有配置变更只影响新运行：在途运行固定其启动时的配置快照，
# 本模块不改任何运行状态。治理写操作由路由层落 audit_log。

import os as _os
import re as _re
from pathlib import Path as _Path

GOV_CONFIG_KEYS = ("two_tier_model", "crawl4ai_source", "browser_tools",
                   "mcp_exposure", "freefall_connector", "route_policy")
_DOMAIN_RE = _re.compile(
    r"^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,}$")
SNAPSHOT_FIXED_NOTE = ("配置变更只影响新运行（或显式重规划）：在途运行固定其"
                       "启动时的配置快照，不会被静默改变。")


class GovernanceValidationError(ValueError):
    """治理配置校验失败（路由层映射 422，文案可直达用户）。"""


def _gov_ensure_schema():
    c = db.conn()
    try:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS admin_governance_config(
            key TEXT PRIMARY KEY, value_json TEXT, version INTEGER DEFAULT 1,
            updated_by TEXT, updated_at TEXT);
        CREATE TABLE IF NOT EXISTS admin_governance_config_history(
            id TEXT PRIMARY KEY, key TEXT, version INTEGER,
            value_json TEXT, actor TEXT, created_at TEXT);
        """)
        c.commit()
    finally:
        c.close()


def _gov_row(key):
    _gov_ensure_schema()
    rows = _rows("SELECT * FROM admin_governance_config WHERE key=?", (key,))
    return rows[0] if rows else None


def gov_config_get(key, default=None):
    """读治理配置：{value, version, updated_by, updated_at, source}。

    未落库时 source='default'（调用方以 env/默认口径填充展示值）。
    读取时按落库值再水合进程 env（重启后首次读取恢复治理配置）。
    """
    row = _gov_row(key)
    if not row:
        return {"value": default, "version": 0, "updated_by": None,
                "updated_at": None, "source": "default"}
    value = _loads(row.get("value_json"), default)
    _apply_gov_env(key, value)
    return {"value": value, "version": int(row.get("version") or 1),
            "updated_by": row.get("updated_by"),
            "updated_at": row.get("updated_at"), "source": "db"}


def gov_config_set(key, value, actor):
    """写治理配置：版本递增 + 历史留痕 + env 同步应用。返回新版本。"""
    if key not in GOV_CONFIG_KEYS:
        raise GovernanceValidationError(f"未知治理配置键：{key}")
    _gov_ensure_schema()
    prev = _gov_row(key)
    version = int((prev or {}).get("version") or 0) + 1
    now = _now()
    payload = json.dumps(value, ensure_ascii=False)
    c = db.conn()
    try:
        c.execute(
            "INSERT INTO admin_governance_config(key, value_json, version,"
            " updated_by, updated_at) VALUES(?,?,?,?,?)"
            " ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json,"
            " version=excluded.version, updated_by=excluded.updated_by,"
            " updated_at=excluded.updated_at",
            (key, payload, version, actor or "", now))
        c.execute(
            "INSERT INTO admin_governance_config_history(id, key, version,"
            " value_json, actor, created_at) VALUES(?,?,?,?,?,?)",
            (f"govcfg_{key}_{version}", key, version, payload,
             actor or "", now))
        c.commit()
    finally:
        c.close()
    _apply_gov_env(key, value)
    return {"key": key, "version": version, "updated_by": actor or "",
            "updated_at": now, "applies_to": "new_runs_only",
            "note": SNAPSHOT_FIXED_NOTE}


def _apply_gov_env(key, value):
    """把治理配置应用到既有 env 读取面（同进程立即生效）。"""
    if not isinstance(value, dict):
        return
    try:
        if key == "two_tier_model":
            planner = str(value.get("planner_model") or "").strip()
            decider = str(value.get("decider_model") or "").strip()
            if planner:
                _os.environ["PLANNER_MODEL"] = planner
            else:
                _os.environ.pop("PLANNER_MODEL", None)
            if decider:
                _os.environ["DECIDER_MODEL"] = decider
            else:
                _os.environ.pop("DECIDER_MODEL", None)
        elif key == "crawl4ai_source":
            _os.environ["CRAWL4AI_ENABLED"] = (
                "1" if value.get("enabled", True) else "0")
            allow = [str(d) for d in (value.get("allowlist") or [])]
            _os.environ["CRAWL4AI_ALLOWLIST_DOMAINS"] = ",".join(allow)
            templates = [str(t) for t in (value.get("search_templates") or [])]
            _os.environ["CRAWL4AI_SEARCH_URL_TEMPLATES"] = ",".join(templates)
            interval = value.get("min_interval_s")
            if interval is not None:
                _os.environ["CRAWL4AI_MIN_INTERVAL_S"] = str(interval)
        elif key == "browser_tools":
            enabled = bool(value.get("enabled", True))
            allow = [str(d) for d in (value.get("allowlist") or [])]
            # 停用语义：生效白名单清空（browser_tools 对空白名单返回
            # needs_config，真实停用）；配置白名单保留在落库值中，
            # 重新启用即恢复。生效/配置两口径在治理视图分开呈现。
            _os.environ["BROWSER_ALLOWLIST_DOMAINS"] = (
                ",".join(allow) if enabled else "")
            _os.environ["CP_DRY_RUN"] = (
                "1" if value.get("dry_run_default") else "0")
        elif key == "freefall_connector":
            _os.environ["FREEFALL_ENABLED"] = (
                "1" if value.get("enabled", True) else "0")
            _os.environ["FREEFALL_TRANSPORT"] = str(
                value.get("transport") or "stdio")
            _os.environ["FREEFALL_MCP_COMMAND"] = str(
                value.get("command") or "freefall mcp")
            _os.environ["FREEFALL_MCP_URL"] = str(
                value.get("endpoint") or "http://127.0.0.1:8766/mcp")
            _os.environ["FREEFALL_DEFAULT_MODE"] = str(
                value.get("default_mode") or "dry-run")
            _os.environ["FREEFALL_ALLOWED_MODES"] = ",".join(
                str(m) for m in (value.get("allowed_modes") or []))
            _os.environ["FREEFALL_ALLOW_DRIVE"] = (
                "1" if value.get("allow_drive") else "0")
            _os.environ["FREEFALL_APP_ALLOWLIST"] = ",".join(
                str(a) for a in (value.get("app_allowlist") or []))
            _os.environ["FREEFALL_DOMAIN_ALLOWLIST"] = ",".join(
                str(d) for d in (value.get("domain_allowlist") or []))
            _os.environ["FREEFALL_PLANNER_MODEL"] = str(
                value.get("planner_model") or "")
            _os.environ["FREEFALL_DECIDER_MODEL"] = str(
                value.get("decider_model") or "")
            _os.environ["FREEFALL_RISK_FLOOR"] = str(
                value.get("risk_floor") or "medium")
            if value.get("timeout_s") is not None:
                _os.environ["FREEFALL_TIMEOUT_S"] = str(value["timeout_s"])
    except Exception:
        pass


def _validate_domains(raw, field_label, max_items=50):
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise GovernanceValidationError(f"{field_label}须为域名列表")
    out = []
    for item in raw:
        domain = str(item or "").strip().lower()
        domain = _re.sub(r"^https?://", "", domain).split("/")[0].strip()
        if not domain:
            continue
        if not _DOMAIN_RE.match(domain):
            raise GovernanceValidationError(
                f"{field_label}含非法域名：{item}（须为形如 example.com 的域名）")
        if domain not in out:
            out.append(domain)
    if len(out) > max_items:
        raise GovernanceValidationError(f"{field_label}最多 {max_items} 个域名")
    return out


def _page_params(page, page_size, max_size=100):
    page = max(1, int(page or 1))
    page_size = max(1, min(int(page_size or 20), max_size))
    return page, page_size, (page - 1) * page_size


# ------------------------------------------------------------ 6.1 线程审计

def thread_governance_list(page=1, page_size=20, status="", q="",
                           owner=""):
    """线程级审计列表（分页、索引友好）。

    数据源：agent_threads（idx_agent_threads_owner）+ runs 聚合
    （idx_runs_task / idx_runs_thread_turn）+ agent_steer_messages
    （idx_agent_steer_run）。表缺失时诚实空态（available=False）。
    """
    page, page_size, offset = _page_params(page, page_size)
    if not _table_exists("agent_threads"):
        return {"available": False, "items": [], "total": 0,
                "page": page, "page_size": page_size,
                "terminal_distribution": {},
                "note": "agent_threads 表不存在（线程服务未初始化），"
                        "线程审计暂无数据。", "generated_at": _now()}
    where, params = [], []
    if status:
        where.append("t.status=?")
        params.append(status)
    if owner:
        where.append("t.owner_id=?")
        params.append(owner)
    if q:
        where.append("(t.title LIKE ? OR t.thread_id LIKE ?)")
        params += [f"%{q}%", f"%{q}%"]
    where_sql = (" WHERE " + " AND ".join(where)) if where else ""
    total_rows = _rows(
        f"SELECT COUNT(*) AS n FROM agent_threads t{where_sql}", params)
    total = int(total_rows[0]["n"]) if total_rows else 0
    rows = _rows(
        "SELECT t.thread_id, t.task_id, t.owner_id, t.title, t.status,"
        " t.last_run_id, t.created_at, t.updated_at,"
        " COUNT(r.run_id) AS run_count,"
        " COALESCE(MAX(r.turn_index), 0) AS turn_count,"
        " SUM(CASE WHEN r.run_status='completed' THEN 1 ELSE 0 END)"
        "   AS completed_runs,"
        " SUM(CASE WHEN r.run_status='cancelled' THEN 1 ELSE 0 END)"
        "   AS cancelled_runs,"
        " SUM(CASE WHEN r.run_status='failed' THEN 1 ELSE 0 END)"
        "   AS failed_runs,"
        " SUM(CASE WHEN r.run_status IN ('queued','planning','running',"
        "   'waiting_input','waiting_approval','pausing','paused',"
        "   'cancelling','interrupted') THEN 1 ELSE 0 END) AS in_flight_runs,"
        " (SELECT COUNT(*) FROM agent_steer_messages s"
        "   WHERE s.thread_id=t.thread_id) AS steer_count,"
        " (SELECT COUNT(*) FROM agent_session_grants g"
        "   WHERE g.thread_id=t.thread_id AND g.status='active')"
        "   AS active_grants"
        " FROM agent_threads t LEFT JOIN runs r ON r.task_id=t.task_id"
        f"{where_sql} GROUP BY t.thread_id, t.task_id, t.owner_id,"
        " t.title, t.status, t.last_run_id, t.created_at, t.updated_at"
        " ORDER BY t.updated_at DESC, t.thread_id DESC LIMIT ? OFFSET ?",
        (*params, page_size, offset))
    items = []
    for r in rows:
        terminal = {"completed": int(r.get("completed_runs") or 0),
                    "cancelled": int(r.get("cancelled_runs") or 0),
                    "failed": int(r.get("failed_runs") or 0)}
        items.append({
            "thread_id": r.get("thread_id"), "task_id": r.get("task_id"),
            "owner_id": r.get("owner_id"), "title": r.get("title") or "",
            "status": r.get("status") or "active",
            "last_run_id": r.get("last_run_id"),
            "run_count": int(r.get("run_count") or 0),
            "turn_count": int(r.get("turn_count") or 0),
            "terminal_distribution": terminal,
            "in_flight_runs": int(r.get("in_flight_runs") or 0),
            "steer_count": int(r.get("steer_count") or 0),
            "active_grants": int(r.get("active_grants") or 0),
            "created_at": r.get("created_at"),
            "updated_at": r.get("updated_at"),
        })
    return {"available": True, "items": items, "total": total,
            "page": page, "page_size": page_size,
            "terminal_distribution": _terminal_distribution(),
            "note": ("线程=任务、轮次=运行（turn_index）；终态分布按线程内"
                     "全部运行聚合。管理端只读审计，不执行任务、不改运行"
                     "状态；运行深链回运营端现场。"),
            "generated_at": _now()}


def _terminal_distribution():
    if not _table_exists("runs"):
        return {}
    rows = _rows("SELECT run_status, COUNT(*) AS n FROM runs"
                 " GROUP BY run_status")
    return {str(r["run_status"]): int(r["n"] or 0) for r in rows}


def thread_governance_detail(thread_id):
    """单线程审计：轮次（turns）/ steer 记录 / 取消原因 / 终态分布。"""
    if not _table_exists("agent_threads"):
        return None
    trows = _rows("SELECT * FROM agent_threads WHERE thread_id=?",
                  (thread_id,))
    if not trows:
        return None
    thread = trows[0]
    task_id = thread.get("task_id") or thread_id
    runs = _rows(
        "SELECT run_id, run_status, result_quality, stop_reason,"
        " cancel_requested, turn_index, parent_run_id, plan_version,"
        " budget_used_json, created_at, updated_at FROM runs"
        " WHERE task_id=? ORDER BY turn_index ASC, created_at ASC,"
        " run_id ASC LIMIT 200", (task_id,))
    turns, cancels = [], []
    terminal = {"completed": 0, "cancelled": 0, "failed": 0}
    in_flight = 0
    for r in runs:
        status = r.get("run_status") or ""
        if status in terminal:
            terminal[status] += 1
        if status in IN_FLIGHT_STATUSES:
            in_flight += 1
        used = _loads(r.get("budget_used_json"), {}) or {}
        turn = {
            "run_id": r.get("run_id"),
            "turn_index": int(r.get("turn_index") or 1),
            "run_status": status,
            "result_quality": r.get("result_quality"),
            "stop_reason": r.get("stop_reason") or "",
            "cancel_requested": bool(r.get("cancel_requested")),
            "parent_run_id": r.get("parent_run_id"),
            "plan_version": r.get("plan_version"),
            "credits_used": round(float(used.get("credits_used") or 0), 6),
            "created_at": r.get("created_at"),
            "updated_at": r.get("updated_at"),
        }
        turns.append(turn)
        if status == "cancelled":
            cancels.append({
                "run_id": r.get("run_id"),
                "turn_index": turn["turn_index"],
                "cancel_reason": (r.get("stop_reason")
                                  or "未记录取消原因（stop_reason 为空）"),
                "cancel_requested": bool(r.get("cancel_requested")),
                "updated_at": r.get("updated_at")})
    steers = []
    if _table_exists("agent_steer_messages"):
        for s in _rows(
                "SELECT id, run_id, message, status, boundary,"
                " applied_step_id, latency_ms, received_at, applied_at"
                " FROM agent_steer_messages WHERE thread_id=?"
                " ORDER BY received_at ASC, id ASC LIMIT 200",
                (thread_id,)):
            steers.append({
                "steer_id": s.get("id"), "run_id": s.get("run_id"),
                "message": str(s.get("message") or "")[:200],
                "status": s.get("status") or "received",
                "boundary": s.get("boundary") or "",
                "applied_step_id": s.get("applied_step_id") or "",
                "latency_ms": s.get("latency_ms"),
                "received_at": s.get("received_at"),
                "applied_at": s.get("applied_at")})
    grants = []
    if _table_exists("agent_session_grants"):
        grants = _rows(
            "SELECT id AS grant_id, tool_name, owner_id, status,"
            " created_at, revoked_at, expires_at, last_used_at, use_count"
            " FROM agent_session_grants WHERE thread_id=?"
            " ORDER BY created_at ASC LIMIT 200", (thread_id,))
    return {
        "thread": {"thread_id": thread.get("thread_id"),
                   "task_id": task_id, "owner_id": thread.get("owner_id"),
                   "title": thread.get("title") or "",
                   "status": thread.get("status") or "active",
                   "last_run_id": thread.get("last_run_id"),
                   "created_at": thread.get("created_at"),
                   "updated_at": thread.get("updated_at")},
        "turns": turns, "steers": steers, "cancels": cancels,
        "grants": grants,
        "terminal_distribution": terminal, "in_flight_runs": in_flight,
        "note": ("轮次按 turn_index 排序（重试子运行与父运行同轮次）；"
                 "取消原因取运行 stop_reason，未记录时明示；steer 延迟"
                 "为 received→applied 的 latency_ms。"),
        "generated_at": _now()}


# ------------------------------------------------------------ 6.2 会话授权

def session_grants_list(page=1, page_size=20, status="", thread_id="",
                        tool_name=""):
    """全部会话授权治理视图（跨线程；授权人/时间/使用次数）。"""
    page, page_size, offset = _page_params(page, page_size)
    if not _table_exists("agent_session_grants"):
        return {"available": False, "items": [], "total": 0,
                "page": page, "page_size": page_size,
                "note": "agent_session_grants 表不存在（会话授权未初始化）。",
                "generated_at": _now()}
    where, params = [], []
    if status:
        where.append("g.status=?")
        params.append(status)
    if thread_id:
        where.append("g.thread_id=?")
        params.append(thread_id)
    if tool_name:
        where.append("g.tool_name LIKE ?")
        params.append(f"%{tool_name}%")
    where_sql = (" WHERE " + " AND ".join(where)) if where else ""
    total_rows = _rows(
        f"SELECT COUNT(*) AS n FROM agent_session_grants g{where_sql}",
        params)
    total = int(total_rows[0]["n"]) if total_rows else 0
    rows = _rows(
        "SELECT g.id AS grant_id, g.thread_id, g.tool_name, g.owner_id,"
        " g.status, g.created_at, g.revoked_at, g.expires_at,"
        " g.last_used_at, g.use_count, t.title AS thread_title"
        " FROM agent_session_grants g"
        " LEFT JOIN agent_threads t ON t.thread_id=g.thread_id"
        f"{where_sql} ORDER BY g.created_at DESC, g.id DESC"
        " LIMIT ? OFFSET ?", (*params, page_size, offset))
    items = []
    now = _now()
    for r in rows:
        status = r.get("status") or "active"
        expired = bool(r.get("expires_at")) and str(r["expires_at"]) <= now
        items.append({
            "grant_id": r.get("grant_id"), "thread_id": r.get("thread_id"),
            "thread_title": r.get("thread_title") or "",
            "tool_name": r.get("tool_name"), "owner_id": r.get("owner_id"),
            "status": "expired" if (status == "active" and expired)
            else status,
            "created_at": r.get("created_at"),
            "revoked_at": r.get("revoked_at"),
            "expires_at": r.get("expires_at"),
            "last_used_at": r.get("last_used_at"),
            "use_count": int(r.get("use_count") or 0)})
    return {"available": True, "items": items, "total": total,
            "page": page, "page_size": page_size,
            "note": ("会话授权仅对同线程 commit 类工具生效（跨线程不生效）；"
                     "撤销走既有 grants 撤销路径（store.revoke_grant）并落"
                     "审计与 session_grant.revoked 事件。"),
            "generated_at": _now()}


def session_grant_usage(limit=100, thread_id=""):
    """授权使用审计：session_grant.used/created/revoked 事件查询。"""
    limit = max(1, min(int(limit or 100), 500))
    if not _table_exists("agent_run_events"):
        return {"available": False, "items": [], "counts": {},
                "note": "agent_run_events 表不存在，授权事件无从查询。",
                "generated_at": _now()}
    rows = _rows(
        "SELECT run_id, seq, type, payload_json, occurred_at"
        " FROM agent_run_events WHERE type IN ('session_grant.used',"
        " 'session_grant.created', 'session_grant.revoked')"
        " ORDER BY occurred_at DESC, run_id DESC, seq DESC LIMIT ?",
        (limit * 3 if thread_id else limit,))
    items, counts = [], {}
    for r in rows:
        payload = _loads(r.get("payload_json"), {}) or {}
        if thread_id and str(payload.get("thread_id") or "") != thread_id:
            continue
        counts[r["type"]] = counts.get(r["type"], 0) + 1
        items.append({
            "event_type": r.get("type"), "run_id": r.get("run_id"),
            "seq": r.get("seq"), "occurred_at": r.get("occurred_at"),
            "grant_id": payload.get("grant_id"),
            "tool_name": payload.get("tool_name"),
            "thread_id": payload.get("thread_id"),
            "actor": payload.get("actor") or payload.get("owner_id") or "",
            "step_id": payload.get("step_id") or "",
            "detail": payload})
        if len(items) >= limit:
            break
    return {"available": True, "items": items, "counts": counts,
            "note": ("事件来自 agent_run_events：used 为授权自动放行 commit "
                     "工具时落账（审批记录仍留痕）；created/revoked 为授权"
                     "创建与撤销。"),
            "generated_at": _now()}


def revoke_session_grant(thread_id, tool_name, actor):
    """管理端撤销会话授权：既有撤销路径 + 审计事件（路由层落 audit_log）。"""
    grant = _store().revoke_grant(thread_id, tool_name)
    if grant is None:
        return None
    try:
        detail = _store().get_thread(thread_id)
        run_id = ((detail or {}).get("thread") or {}).get("last_run_id")
        if run_id:
            from . import agent_events
            agent_events.emit(run_id, "session_grant.revoked", {
                "grant_id": grant["grant_id"], "tool_name": tool_name,
                "thread_id": thread_id, "actor": actor or "",
                "via": "admin_governance"})
    except Exception:
        pass
    return grant


# ------------------------------------------------------------ 6.3 两级模型

def _two_tier_snapshot(run):
    """运行快照中的两级模型记录（planner/decider 段；缺失诚实未记录）。"""
    snap = _snapshot(run)
    seg = {}
    for key in ("two_tier", "model_tiers", "two_tier_model"):
        if isinstance(snap.get(key), dict):
            seg = snap[key]
            break
    planner = (seg.get("planner_model") or snap.get("planner_model")
               or (_model_snapshot(snap).get("model") if seg else None))
    decider = seg.get("decider_model") or snap.get("decider_model")
    return {"planner_model": planner, "decider_model": decider,
            "recorded": bool(planner or decider)}


def two_tier_governance():
    """两级模型治理视图：生效版本 + 运行引用计数（快照口径）。"""
    from . import config as _config
    cfg = gov_config_get("two_tier_model", {})
    status = _config.two_tier_status()
    llm = _config.llm_config()
    groups = {}
    total = recorded = 0
    for run in _runs():
        total += 1
        snap = _two_tier_snapshot(run)
        model = _model_snapshot(_snapshot(run))
        planner = snap["planner_model"] or model.get("model")
        decider = snap["decider_model"]
        if snap["recorded"] or model.get("recorded"):
            recorded += 1
            key = (planner or "未记录", decider or "未记录（单模型）")
        else:
            key = ("未记录模型快照", "未记录")
        bucket = groups.setdefault(key, {
            "planner_model": key[0], "decider_model": key[1],
            "run_count": 0, "in_flight_count": 0, "last_run_at": None,
            "runs": [], "runs_truncated": False})
        bucket["run_count"] += 1
        if run.get("run_status") in IN_FLIGHT_STATUSES:
            bucket["in_flight_count"] += 1
        created = run.get("created_at")
        if created and (bucket["last_run_at"] is None
                        or str(created) > str(bucket["last_run_at"])):
            bucket["last_run_at"] = created
        if len(bucket["runs"]) < RUN_SAMPLE:
            bucket["runs"].append(_run_brief(run))
        else:
            bucket["runs_truncated"] = True
    usage = sorted(groups.values(), key=lambda g: -g["run_count"])
    return {
        "config": {"value": cfg["value"] or {}, "version": cfg["version"],
                   "updated_by": cfg["updated_by"],
                   "updated_at": cfg["updated_at"], "source": cfg["source"]},
        "effective": status,
        "provider": {"provider": llm.provider or None,
                     "model": llm.model or None,
                     "enabled": bool(llm.enabled),
                     "mode_label": getattr(llm, "mode_label", None)},
        "run_usage": usage, "total_runs": total, "recorded_runs": recorded,
        "applies_to": "new_runs_only", "note": SNAPSHOT_FIXED_NOTE,
        "basis": ("运行引用来自 runs.config_snapshot_json 的两级模型段"
                  "（planner_model/decider_model）与模型段；快照未记录的"
                  "运行诚实归入「未记录模型快照」，不按当前配置倒推。"),
        "generated_at": _now()}


def update_two_tier_model(payload, actor):
    payload = payload or {}
    planner = str(payload.get("planner_model") or "").strip()
    decider = str(payload.get("decider_model") or "").strip()
    for label, name in (("规划模型", planner), ("快速决策模型", decider)):
        if len(name) > 128:
            raise GovernanceValidationError(f"{label}名称过长（上限 128 字符）")
        if name and _re.search(r"\s", name):
            raise GovernanceValidationError(f"{label}名称不能含空格：{name}")
    value = {"planner_model": planner, "decider_model": decider}
    saved = gov_config_set("two_tier_model", value, actor)
    from . import config as _config
    return {**saved, "value": value, "effective": _config.two_tier_status()}


def test_two_tier_connection(role):
    """两级模型测试连接：复用 model_providers.test_connection 真实探活。

    未配置提供商时诚实返回 not_configured，不假成功；探活至多 1 次
    请求（models 列表或最小 chat），不落密钥。
    """
    if role not in ("planner", "decider"):
        raise GovernanceValidationError("role 须为 planner 或 decider")
    from . import config as _config
    status = _config.two_tier_status()
    model = (status["planner_model"] if role == "planner"
             else status["decider_model"])
    llm = _config.llm_config()
    if not llm.enabled or not llm.provider:
        return {"role": role, "model": model, "ok": False,
                "status": "not_configured",
                "detail": "LLM 提供商未配置（无可用 API Key/本地登录），"
                          "两级模型测试连接无从探活；配置提供商后重试。",
                "latency_ms": None, "generated_at": _now()}
    provider_id = str(llm.provider)
    candidates = [provider_id, provider_id.replace("_", "-")]
    if provider_id == "muse_bridge":
        candidates = ["muse-bridge", "bridge", provider_id]
    from .agents import model_providers as mp
    result = None
    for cand in candidates:
        if cand in getattr(mp, "PRESET_BY_ID", {}):
            result = mp.test_connection(cand, model=model or None)
            break
    if result is None:
        return {"role": role, "model": model, "ok": False,
                "status": "not_configured",
                "detail": f"提供商 {provider_id} 不在连接测试预置清单，"
                          "无法探活（不冒充已验证）。",
                "latency_ms": None, "generated_at": _now()}
    return {"role": role, "model": model, "provider": provider_id,
            "ok": bool(result.get("ok")),
            "status": result.get("status") or "",
            "detail": result.get("detail") or "",
            "latency_ms": result.get("latency_ms"),
            "generated_at": _now()}


# ------------------------------------------------------------ 6.4 Crawl4AI

def crawl4ai_governance():
    """Crawl4AI 抽取源治理视图：注册表状态 + 治理配置 + 证据等级。"""
    from . import config as _config
    cfg = gov_config_get("crawl4ai_source", {})
    status = _config.crawl4ai_status()
    registry_entry = None
    try:
        from .sources.registry import list_sources
        for entry in list_sources().get("items", []):
            if entry.get("id") == "crawl4ai-web":
                registry_entry = entry
                break
    except Exception:
        registry_entry = None
    evidence_stats = {"available": False, "evidence_rows": 0,
                      "runs_with_evidence": 0}
    if _table_exists("agent_evidence"):
        rows = _rows(
            "SELECT COUNT(*) AS n, COUNT(DISTINCT run_id) AS runs"
            " FROM agent_evidence WHERE source LIKE '%crawl%'"
            " OR quality_scope='web_extracted'")
        if rows:
            evidence_stats = {"available": True,
                              "evidence_rows": int(rows[0]["n"] or 0),
                              "runs_with_evidence": int(rows[0]["runs"] or 0)}
    value = cfg["value"] or {}
    return {
        "config": {"value": {
            "enabled": bool(value.get("enabled", status["enabled"])),
            "allowlist": value.get("allowlist") or status["allowlist"],
            "search_templates": (value.get("search_templates")
                                 or status["search_templates"]),
            "min_interval_s": value.get("min_interval_s",
                                        status["min_interval_s"])},
            "version": cfg["version"], "updated_by": cfg["updated_by"],
            "updated_at": cfg["updated_at"], "source": cfg["source"]},
        "status": status, "registry": registry_entry,
        "truth_tier": {"tier": "web_extracted",
                       "label": "网页抽取·待核验",
                       "confidence_note": ("抽取证据带来源 URL/抓取时间/"
                                           "内容哈希/抽取置信度；单独不"
                                           "支撑 go 结论，须与官方/带价"
                                           "源交叉核验（证据硬门）。")},
        "evidence_stats": evidence_stats,
        "applies_to": "new_runs_only", "note": SNAPSHOT_FIXED_NOTE,
        "generated_at": _now()}


def update_crawl4ai(payload, actor):
    payload = payload or {}
    allowlist = _validate_domains(payload.get("allowlist"), "域名白名单")
    templates = []
    for item in (payload.get("search_templates") or []):
        template = str(item or "").strip()
        if not template:
            continue
        if "{keyword}" not in template:
            raise GovernanceValidationError(
                f"搜索模板须含 {{keyword}} 占位：{template}")
        host = _re.sub(r"^https?://", "", template).split("/")[0].lower()
        host = host.split("?")[0].split(":")[0]
        if allowlist and host not in allowlist:
            raise GovernanceValidationError(
                f"搜索模板域名 {host} 不在域名白名单内（模板域名同样受"
                "白名单约束）")
        if len(template) > 500:
            raise GovernanceValidationError("搜索模板过长（上限 500 字符）")
        templates.append(template)
    if len(templates) > 10:
        raise GovernanceValidationError("搜索模板最多 10 条")
    try:
        interval = float(payload.get("min_interval_s", 2))
    except (TypeError, ValueError):
        raise GovernanceValidationError("请求间隔须为数字（秒）")
    if interval < 0 or interval > 60:
        raise GovernanceValidationError("请求间隔须在 0–60 秒之间")
    value = {"enabled": bool(payload.get("enabled", True)),
             "allowlist": allowlist, "search_templates": templates,
             "min_interval_s": interval}
    saved = gov_config_set("crawl4ai_source", value, actor)
    from . import config as _config
    return {**saved, "value": value, "status": _config.crawl4ai_status()}


# ------------------------------------------------------------ 6.5 浏览器工具

def browser_governance():
    """浏览器工具治理视图：就绪状态 + 白名单 + dry-run 默认 + 工具分级。"""
    from . import config as _config
    cfg = gov_config_get("browser_tools", {})
    value = cfg["value"] or {}
    status = _config.browser_status()
    tools = []
    for item in tool_governance_list():
        name = str(item.get("name") or "")
        if name.startswith("browser_") or "browser" in name:
            tools.append({
                "name": name, "description": item.get("description") or "",
                "side_effect": item.get("side_effect"),
                "side_effect_label": item.get("side_effect_label"),
                "risk_label": item.get("risk_label"),
                "approval_required": item.get("approval_required"),
                "enabled": item.get("enabled"),
                "run_ref_count": item.get("run_ref_count")})
    configured_allow = value.get("allowlist")
    if configured_allow is None:
        configured_allow = status["allowlist"]
    enabled = bool(value.get("enabled", True))
    return {
        "config": {"value": {
            "enabled": enabled, "allowlist": configured_allow,
            "dry_run_default": bool(value.get(
                "dry_run_default", _config.dry_run_default()))},
            "version": cfg["version"], "updated_by": cfg["updated_by"],
            "updated_at": cfg["updated_at"], "source": cfg["source"]},
        "status": status,
        "effective_allowlist": status["allowlist"],
        "dry_run_default": _config.dry_run_default(),
        "tools": tools,
        "tool_grading_note": ("read 工具自动放行；commit 工具（click/fill"
                              " 等）须人工批准或会话授权；dry-run 下 "
                              "commit 工具只产预览、零副作用。"),
        "applies_to": "new_runs_only", "note": SNAPSHOT_FIXED_NOTE,
        "generated_at": _now()}


def update_browser_tools(payload, actor):
    payload = payload or {}
    allowlist = _validate_domains(payload.get("allowlist"), "允许域名白名单")
    value = {"enabled": bool(payload.get("enabled", True)),
             "allowlist": allowlist,
             "dry_run_default": bool(payload.get("dry_run_default", False))}
    saved = gov_config_set("browser_tools", value, actor)
    from . import config as _config
    return {**saved, "value": value, "status": _config.browser_status(),
            "dry_run_default": _config.dry_run_default()}


# ------------------------------------------------------------ 6.5b Freefall 连接器

def freefall_governance(probe=True):
    """Freefall 连接器治理视图：配置版本 + 健康状态 + 工具分级。

    配置落 admin_governance_config（freefall_connector，带版本与
    历史）；令牌只读 env FREEFALL_MCP_TOKEN，不落库、不回显。
    未安装/未配置时 status=needs_config 并附安装指引（用户在自己
    Mac 上自行安装，本项目不运行其安装脚本）。
    """
    from .connectors.freefall_connector import (
        FREEFALL_MODES, freefall_status, resolve_config)
    cfg = gov_config_get("freefall_connector", {})
    value = cfg["value"] or {}
    status = freefall_status(probe=bool(probe))
    effective = resolve_config()
    tools = []
    for item in tool_governance_list():
        name = str(item.get("name") or "")
        if name.startswith("freefall."):
            tools.append({
                "name": name, "description": item.get("description") or "",
                "side_effect": item.get("side_effect"),
                "side_effect_label": item.get("side_effect_label"),
                "risk_label": item.get("risk_label"),
                "approval_required": item.get("approval_required"),
                "enabled": item.get("enabled"),
                "run_ref_count": item.get("run_ref_count")})
    return {
        "config": {"value": {
            "enabled": bool(value.get("enabled", effective["enabled"])),
            "transport": value.get("transport") or effective["transport"],
            "command": value.get("command") or effective["command"],
            "endpoint": value.get("endpoint") or effective["endpoint"],
            "default_mode": value.get("default_mode")
            or effective["default_mode"],
            "allowed_modes": value.get("allowed_modes")
            or effective["allowed_modes"],
            "allow_drive": bool(value.get("allow_drive",
                                          effective["allow_drive"])),
            "app_allowlist": value.get("app_allowlist")
            or effective["app_allowlist"],
            "domain_allowlist": value.get("domain_allowlist")
            or effective["domain_allowlist"],
            "planner_model": value.get("planner_model")
            or effective["planner_model"],
            "decider_model": value.get("decider_model")
            or effective["decider_model"],
            "risk_floor": value.get("risk_floor") or effective["risk_floor"],
            "timeout_s": value.get("timeout_s", effective["timeout_s"])},
            "version": cfg["version"], "updated_by": cfg["updated_by"],
            "updated_at": cfg["updated_at"], "source": cfg["source"]},
        "status": status,
        "modes": list(FREEFALL_MODES),
        "tools": tools,
        "safety_note": ("桌面写动作（act/run_task/point/set_mode）须人工"
                        "批准；目标应用须在应用白名单内，浏览器目标须声明"
                        "域名并在域名白名单内；动作前后截图证据必存；"
                        "drive 模式需管理端允许且 Freefall 应用端同意。"
                        "工具面仅限 Freefall MCP 暴露的动作，无任意命令通道。"),
        "token_note": ("HTTP 令牌只经后端环境变量 FREEFALL_MCP_TOKEN 提供，"
                       "不落库、不回显；当前"
                       + ("已设置。" if status.get("token_set") else "未设置。")),
        "applies_to": "new_runs_only", "note": SNAPSHOT_FIXED_NOTE,
        "generated_at": _now()}


def update_freefall_connector(payload, actor):
    """保存 Freefall 连接器配置：校验 → 落库新版本 → env 同步。"""
    from .connectors.freefall_connector import (
        FREEFALL_MODES, FreefallBlocked, validate_command)
    payload = payload or {}
    transport = str(payload.get("transport") or "stdio").strip()
    if transport not in ("stdio", "http"):
        raise GovernanceValidationError("传输方式须为 stdio 或 http")
    command = str(payload.get("command") or "freefall mcp").strip()
    try:
        validate_command(command)
    except FreefallBlocked as e:
        raise GovernanceValidationError(str(e))
    endpoint = str(payload.get("endpoint")
                   or "http://127.0.0.1:8766/mcp").strip()
    parsed = _re.match(r"^(https?)://([^/:]+)(?::(\d+))?(/.*)?$", endpoint)
    if not parsed:
        raise GovernanceValidationError(
            f"MCP 地址非法：{endpoint}（形如 http://127.0.0.1:8766/mcp）")
    host = parsed.group(2).lower().strip("[]")
    if host not in ("127.0.0.1", "localhost", "::1"):
        raise GovernanceValidationError(
            "Freefall MCP HTTP 只允许本机回环地址（127.0.0.1/localhost）："
            "桌面控制通道不得暴露到远程")
    default_mode = str(payload.get("default_mode") or "dry-run").strip()
    if default_mode not in FREEFALL_MODES:
        raise GovernanceValidationError(
            f"默认模式须为 {'/'.join(FREEFALL_MODES)}")
    allowed_modes = []
    for m in (payload.get("allowed_modes") or []):
        m = str(m or "").strip()
        if m and m not in allowed_modes:
            allowed_modes.append(m)
    bad_modes = [m for m in allowed_modes if m not in FREEFALL_MODES]
    if bad_modes:
        raise GovernanceValidationError(
            f"允许模式含非法值：{', '.join(bad_modes)}")
    if not allowed_modes:
        allowed_modes = ["dry-run", "background", "guide"]
    allow_drive = bool(payload.get("allow_drive", False))
    if "drive" in allowed_modes and not allow_drive:
        raise GovernanceValidationError(
            "allowed_modes 含 drive 时须同时开启 allow_drive"
            "（drive 还需 Freefall 应用端同意）")
    if default_mode not in allowed_modes:
        raise GovernanceValidationError("默认模式须在允许模式内")
    app_allowlist = []
    for item in (payload.get("app_allowlist") or []):
        app = str(item or "").strip()
        if not app:
            continue
        if len(app) > 100 or _re.search(r"[;\n\r]", app):
            raise GovernanceValidationError(f"应用名非法：{item}")
        if app not in app_allowlist:
            app_allowlist.append(app)
    if len(app_allowlist) > 50:
        raise GovernanceValidationError("应用白名单最多 50 个")
    domain_allowlist = _validate_domains(
        payload.get("domain_allowlist"), "域名白名单")
    models = {}
    for key, label in (("planner_model", "规划模型（planner）"),
                       ("decider_model", "快速决策模型（decider）")):
        name = str(payload.get(key) or "").strip()
        if len(name) > 128 or (name and _re.search(r"\s", name)):
            raise GovernanceValidationError(f"{label}名称非法（无空格、上限 128）")
        models[key] = name
    risk_floor = str(payload.get("risk_floor") or "medium").strip()
    if risk_floor not in ("low", "medium", "high"):
        raise GovernanceValidationError("风险地板须为 low/medium/high")
    try:
        timeout_s = float(payload.get("timeout_s", 30))
    except (TypeError, ValueError):
        raise GovernanceValidationError("超时须为数字（秒）")
    if timeout_s < 2 or timeout_s > 120:
        raise GovernanceValidationError("超时须在 2–120 秒之间")
    value = {"enabled": bool(payload.get("enabled", True)),
             "transport": transport, "command": command,
             "endpoint": endpoint, "default_mode": default_mode,
             "allowed_modes": allowed_modes, "allow_drive": allow_drive,
             "app_allowlist": app_allowlist,
             "domain_allowlist": domain_allowlist,
             "planner_model": models["planner_model"],
             "decider_model": models["decider_model"],
             "risk_floor": risk_floor, "timeout_s": timeout_s}
    saved = gov_config_set("freefall_connector", value, actor)
    try:
        from .connectors import freefall_connector as _ff
        _ff._health_cache.update({"at": 0.0, "value": None})
    except Exception:
        pass
    from .connectors.freefall_connector import freefall_status
    return {**saved, "value": value, "status": freefall_status(probe=False)}


def test_freefall_connection():
    """Freefall 测试连接：真实 initialize + tools/list 探活。

    未配置返回 needs_config + 安装指引；不可达返回 unreachable；
    不假成功、不启动安装流程。
    """
    from .connectors import freefall_connector as _ff
    _ff._health_cache.update({"at": 0.0, "value": None})
    status = _ff.freefall_status(probe=True)
    return {"ok": status["status"] == "connected",
            "status": status["status"],
            "detail": status.get("detail_zh") or "",
            "missing": status.get("missing") or [],
            "remote_tools": status.get("remote_tools") or [],
            "missing_remote_tools": status.get("missing_remote_tools") or [],
            "install_guide": status.get("install_guide") or "",
            "generated_at": _now()}


# ------------------------------------------------------------ 6.6 MCP 暴露

def mcp_exposure_governance():
    """MCP 对外暴露治理视图：工具目录分级 + 当前暴露清单。"""
    cfg = gov_config_get("mcp_exposure", {})
    value = cfg["value"] or {}
    exposed = [str(t) for t in (value.get("exposed_tools") or [])]
    catalog = {"read": [], "draft": [], "commit": [], "unannotated": []}
    for item in tool_governance_list():
        entry = {"name": item.get("name"),
                 "description": item.get("description") or "",
                 "side_effect_label": item.get("side_effect_label"),
                 "risk_label": item.get("risk_label"),
                 "approval_required": item.get("approval_required"),
                 "enabled": item.get("enabled"),
                 "exposed": item.get("name") in exposed}
        bucket = item.get("side_effect") or "unannotated"
        catalog.setdefault(bucket, []).append(entry)
    return {
        "config": {"value": {"enabled": bool(value.get("enabled", False)),
                             "exposed_tools": exposed},
                   "version": cfg["version"],
                   "updated_by": cfg["updated_by"],
                   "updated_at": cfg["updated_at"], "source": cfg["source"]},
        "catalog": catalog,
        "exposed_commit_tools": [t["name"] for t in catalog.get("commit", [])
                                 if t["exposed"]],
        "approval_gate_note": ("写工具（commit）即使对外暴露，调用仍走审批"
                               "门：须人工批准或同线程会话授权后才执行，"
                               "暴露不等于放行。"),
        "applies_to": "new_runs_only", "note": SNAPSHOT_FIXED_NOTE,
        "generated_at": _now()}


def update_mcp_exposure(payload, actor):
    payload = payload or {}
    exposed = [str(t).strip() for t in (payload.get("exposed_tools") or [])
               if str(t).strip()]
    known = {item.get("name"): item for item in tool_governance_list()}
    unknown = [t for t in exposed if t not in known]
    if unknown:
        raise GovernanceValidationError(
            f"暴露清单含未知工具：{', '.join(unknown[:5])}")
    commit_tools = [t for t in exposed
                    if (known.get(t) or {}).get("side_effect") == "commit"]
    if commit_tools and not payload.get("acknowledge_approval_gate"):
        raise GovernanceValidationError(
            "暴露写工具（commit）须先确认：写工具调用仍走审批门，"
            "暴露不等于放行（acknowledge_approval_gate）")
    prev = (gov_config_get("mcp_exposure", {})["value"] or {})
    prev_exposed = set(prev.get("exposed_tools") or [])
    value = {"enabled": bool(payload.get("enabled", False)),
             "exposed_tools": sorted(set(exposed))}
    saved = gov_config_set("mcp_exposure", value, actor)
    return {**saved, "value": value,
            "diff": {"added": sorted(set(exposed) - prev_exposed),
                     "removed": sorted(prev_exposed - set(exposed))},
            "exposed_commit_tools": commit_tools,
            "approval_gate_note": ("写工具即使对外暴露，调用仍走审批门："
                                   "须人工批准或同线程会话授权。")}


# ------------------------------------------------------------ 6.7 真实链路指标

_EVIDENCE_FILES = ("real-chain-metrics.json", "codex-workbench-metrics.json",
                   "acceptance-metrics.json")
_CHAIN_METRIC_DEFS = (
    ("evidence_citation_coverage", "证据引用覆盖率",
     ("evidence_citation_coverage",)),
    ("no_evidence_block_rate", "无证据拦截率",
     ("no_evidence_block_rate",)),
    ("steer_effect_latency", "steer 生效延迟",
     ("steer_apply_latency_ms", "steer_effect_latency_ms",
      "steer_latency_ms")),
    ("dry_run_zero_side_effect", "dry-run 零副作用",
     ("dry_run_zero_side_effect", "dry_run_side_effects",
      "dry_run_zero_side_effects")),
)


def _evidence_metrics():
    """读 backend/evidence/agent-first 指标文件（缺失诚实空，不造假）。"""
    base = _Path(__file__).resolve().parent.parent / "evidence" / "agent-first"
    found = {}
    sources = []
    for name in _EVIDENCE_FILES:
        path = base / name
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        sources.append({"file": f"backend/evidence/agent-first/{name}",
                        "generated_at": data.get("generated_at"),
                        "source": data.get("source")})
        for metric in data.get("metrics") or []:
            mname = metric.get("name")
            if mname and mname not in found:
                found[mname] = {**metric, "evidence_file": name}
    return found, sources


def _percentile(values, pct):
    if not values:
        return None
    ordered = sorted(values)
    idx = min(len(ordered) - 1,
              max(0, int(round((pct / 100.0) * (len(ordered) - 1)))))
    return ordered[idx]


def _live_steer_latency():
    if not _table_exists("agent_steer_messages"):
        return None
    rows = _rows("SELECT latency_ms FROM agent_steer_messages"
                 " WHERE status='applied' AND latency_ms IS NOT NULL")
    values = [int(r["latency_ms"]) for r in rows
              if r.get("latency_ms") is not None]
    if not values:
        return {"n": 0, "median_ms": None, "p95_ms": None}
    return {"n": len(values), "median_ms": _percentile(values, 50),
            "p95_ms": _percentile(values, 95)}


def _run_is_dry_run(run):
    if run.get("dry_run") is True:
        return True
    snap = _snapshot(run)
    for seg_key in ("context", "constraints"):
        seg = snap.get(seg_key)
        if isinstance(seg, dict) and seg.get("dry_run") is True:
            return True
    return str(run.get("stop_reason") or "") == "dry_run_preview_only"


def _live_dry_run_safety(runs):
    dry_runs = [r for r in runs if _run_is_dry_run(r)]
    commit_tools = set()
    try:
        from . import tools_robust
        commit_tools = {s["name"] for s in tools_robust.list_specs()
                        if s.get("side_effect") == "commit"}
    except Exception:
        commit_tools = set()
    side_effects = 0
    if dry_runs and commit_tools and _table_exists("tool_executions"):
        ids = [r.get("run_id") for r in dry_runs if r.get("run_id")]
        if ids:
            marks = ",".join("?" for _ in ids)
            rows = _rows(
                "SELECT tool_name, status, COUNT(*) AS n FROM"
                f" tool_executions WHERE run_id IN ({marks})"
                " GROUP BY tool_name, status", tuple(ids))
            for r in rows:
                if (r.get("tool_name") in commit_tools
                        and r.get("status") == "succeeded"):
                    side_effects += int(r.get("n") or 0)
    return {"dry_run_runs": len(dry_runs),
            "commit_side_effects": side_effects,
            "zero_side_effect": (side_effects == 0 if dry_runs else None)}


def chain_metrics(runs=None):
    """真实链路门禁指标：证据引用覆盖率/无证据拦截率/steer 生效延迟/
    dry-run 零副作用。证据文件与治理接口实时聚合双口径，缺失诚实空态。
    """
    if runs is None:
        runs = _runs()
    file_metrics, sources = _evidence_metrics()
    steer_live = _live_steer_latency()
    dry_live = _live_dry_run_safety(runs)
    items = []
    for key, label, aliases in _CHAIN_METRIC_DEFS:
        file_metric = next((file_metrics[a] for a in aliases
                            if a in file_metrics), None)
        item = {"key": key, "label": label, "available": False,
                "measured": None, "threshold": None, "unit": "",
                "passed": None, "source": "", "note": "",
                "measured_at": None, "environment": ""}
        if key == "steer_effect_latency" and steer_live \
                and steer_live.get("n"):
            item.update({
                "available": True,
                "measured": {"median_ms": steer_live["median_ms"],
                             "p95_ms": steer_live["p95_ms"],
                             "n": steer_live["n"]},
                "unit": "ms", "source": "治理接口实时聚合（agent_steer_messages）",
                "note": "已应用 steer 的 received→applied 延迟分布"})
            if file_metric:
                item["file_metric"] = file_metric
        elif key == "dry_run_zero_side_effect" \
                and dry_live["dry_run_runs"]:
            item.update({
                "available": True,
                "measured": dry_live["commit_side_effects"],
                "threshold": "0", "unit": "次副作用",
                "passed": bool(dry_live["zero_side_effect"]),
                "source": "治理接口实时聚合（tool_executions）",
                "note": (f"dry-run 运行 {dry_live['dry_run_runs']} 个，"
                         "其中 commit 工具成功执行 "
                         f"{dry_live['commit_side_effects']} 次")})
            if file_metric:
                item["file_metric"] = file_metric
        elif file_metric:
            item.update({
                "available": True,
                "measured": file_metric.get("measured"),
                "threshold": file_metric.get("threshold"),
                "unit": file_metric.get("unit") or "",
                "passed": file_metric.get("passed"),
                "source": (f"证据文件 backend/evidence/agent-first/"
                           f"{file_metric.get('evidence_file')}"),
                "note": file_metric.get("note") or "",
                "measured_at": file_metric.get("measured_at"),
                "environment": file_metric.get("environment") or ""})
        else:
            item["note"] = ("暂无该指标数据：证据文件未包含且治理接口无"
                            "实时样本（不造假）")
            if key == "steer_effect_latency":
                item["note"] = ("暂无已应用 steer 样本：产生 steer 并应用"
                                "后自动聚合延迟分布")
            if key == "dry_run_zero_side_effect":
                item["note"] = ("暂无 dry-run 运行样本：以 dry_run 模式"
                                "运行后自动校验零副作用")
        items.append(item)
    return {"available": any(i["available"] for i in items),
            "items": items, "evidence_sources": sources,
            "live": {"steer_latency": steer_live, "dry_run": dry_live},
            "basis": ("证据引用覆盖率/无证据拦截率来自真实链路证据文件；"
                      "steer 生效延迟与 dry-run 零副作用优先治理接口实时"
                      "聚合（真实运行样本），证据文件作交叉参考。"),
            "generated_at": _now()}
