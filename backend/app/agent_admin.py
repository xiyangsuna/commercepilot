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
            out[d["name"]] = "explicit" if "side_effect" in d else "derived"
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
        from .connectors.mcp_tools import MCP_TOOL_DESCRIPTORS
        for d in MCP_TOOL_DESCRIPTORS:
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


def gate_metrics(run_limit=RUN_LIMIT) -> dict:
    """评测与发布门禁指标：成功率/事件完整性/credits/写动作安全。"""
    runs = _runs(run_limit)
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
