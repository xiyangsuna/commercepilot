"""数字员工与 AI 资产（deep2-governance）。

数字员工：名册与运营端团队中心同源（platform_admin_router.AGENT_ROSTER
11 名），档案叠加技能（skills_registry）、模型路由、工具权限与绩效
（runs/trace_events 真实计算：完成任务数、通过率、成本；无数据明示 0）。
启停状态存 gov_employee_state（治理面开关，执行链读取见对齐点）。
AI 资产统一清单：Prompt 模板（platform_prompts）、Skill（backend/skills
manifest）、知识库（playbooks）、评测集（backend/eval golden 文件）、
微调模型版本（finetune/versions.json）；版本/状态/引用关系聚合展示，
上下线状态存 gov_asset_state 覆盖（不改各资产源表）。
"""
import json
from pathlib import Path

from .. import db
from .governance_store import ensure_schema, now_iso

_BACKEND_DIR = Path(__file__).resolve().parents[2]


def _employee_state():
    ensure_schema()
    c = db.conn()
    try:
        return {r[0]: bool(r[1]) for r in c.execute(
            "SELECT agent_id, enabled FROM gov_employee_state").fetchall()}
    finally:
        c.close()


def employee_enabled(agent_id):
    """数字员工启停执行侧读取（治理停用即时生效；无记录默认启用）。"""
    try:
        return _employee_state().get(agent_id, True)
    except Exception:
        return True


def _agent_performance():
    """按 Agent 计算绩效：trace 完成事件/运行状态/成本（真实台账）。"""
    c = db.conn()
    try:
        trace_rows = c.execute(
            "SELECT agent, COUNT(*) n FROM trace_events GROUP BY agent"
        ).fetchall()
        usage_rows = c.execute(
            "SELECT agent, COUNT(*) calls, COALESCE(SUM(tokens_in),0), "
            "COALESCE(SUM(tokens_out),0), COALESCE(SUM(cost_usd),0) "
            "FROM trace_events WHERE event_type='llm_usage' GROUP BY agent"
        ).fetchall()
        run_rows = c.execute(
            "SELECT status, COUNT(*) FROM runs GROUP BY status").fetchall()
        analyses = c.execute(
            "SELECT status, COUNT(*) FROM analysis_runs GROUP BY status"
        ).fetchall()
    finally:
        c.close()
    trace_by = {r[0]: r[1] for r in trace_rows}
    usage_by = {r[0]: {"calls": r[1], "tokens": (r[2] or 0) + (r[3] or 0),
                       "cost_usd": r[4] or 0.0} for r in usage_rows}
    # 成本 CNY 需 payload 解析（与 cost_ledger 同口径）
    from .governance_usage import _usage_rows
    cny_by = {}
    for e in _usage_rows():
        cny_by[e["agent"]] = round(cny_by.get(e["agent"], 0.0)
                                   + e["cost_cny"], 6)
    run_status = {r[0]: r[1] for r in run_rows}
    total_runs = sum(run_status.values())
    completed = run_status.get("completed", 0)
    pass_rate = round(completed / total_runs, 4) if total_runs else None
    return trace_by, usage_by, cny_by, {
        "total_runs": total_runs, "completed_runs": completed,
        "pass_rate": pass_rate, "run_status": run_status,
        "analysis_status": {r[0]: r[1] for r in analyses}}


def digital_employees():
    from ..platform_admin_router import AGENT_ROSTER, _agent_item
    from ..skills_registry import list_skills
    skills = list_skills()
    skill_by_agent = {}
    for s in skills:
        if s.get("valid"):
            skill_by_agent.setdefault(s["name"], []).append(s)
    states = _employee_state()
    trace_by, usage_by, cny_by, perf = _agent_performance()
    # 技能与员工的引用：按技能名/类目粗匹配名册能力（明示为引用关系）
    items = []
    for roster in AGENT_ROSTER:
        aid = roster["id"]
        detail = _agent_item(aid) or {}
        usage = usage_by.get(aid, {"calls": 0, "tokens": 0, "cost_usd": 0.0})
        enabled = states.get(aid, True)
        items.append({
            "id": aid, "name": aid, "role": roster["role"],
            "responsibilities": roster["responsibilities"],
            "capabilities": roster.get("service_capabilities", []),
            "skills": [s["name"] for s in skills if s.get("valid")
                       and (aid.lower() in s["name"]
                            or s.get("category") == aid.lower())],
            "model": (detail.get("model_routing") or {}).get("model")
                     or "rule-engine",
            "model_mode": (detail.get("model_routing") or {}).get("mode_label")
                          or "规则引擎",
            "tools": detail.get("tools") or [],
            "tool_count": len(detail.get("tools") or []),
            "enabled": enabled,
            "work_status": "在岗" if enabled else "已停用",
            "performance": {
                "trace_events": trace_by.get(aid, 0),
                "llm_calls": usage["calls"], "tokens": usage["tokens"],
                "cost_cny": cny_by.get(aid, 0.0),
                "cost_usd": usage["cost_usd"],
            },
            "config_version": detail.get("current_version"),
        })
    return {"items": items, "total": len(items),
            "team_performance": perf,
            "basis": "名册与运营端团队中心同源（AGENT_ROSTER）；绩效由 runs/trace_events/llm_usage 真实计算，无运行明示 0；通过率=已完成运行/总运行（团队口径）"}


def set_employee_enabled(agent_id, enabled, actor=""):
    from ..platform_admin_router import AGENT_ROSTER
    if agent_id not in {a["id"] for a in AGENT_ROSTER}:
        raise ValueError("数字员工不存在")
    ensure_schema()
    c = db.conn()
    try:
        c.execute("INSERT INTO gov_employee_state(agent_id,enabled,updated_by,"
                  "updated_at) VALUES(?,?,?,?) ON CONFLICT(agent_id) DO "
                  "UPDATE SET enabled=excluded.enabled, "
                  "updated_by=excluded.updated_by, "
                  "updated_at=excluded.updated_at",
                  (agent_id, 1 if enabled else 0, actor, now_iso()))
        c.commit()
    finally:
        c.close()
    return {"id": agent_id, "enabled": bool(enabled)}


# ---- AI 资产 ----
def _asset_states():
    ensure_schema()
    c = db.conn()
    try:
        return {r[0]: r[1] for r in c.execute(
            "SELECT asset_key, status FROM gov_asset_state").fetchall()}
    finally:
        c.close()


def _status(states, key, default="online"):
    return states.get(key, default)


def ai_assets():
    states = _asset_states()
    items = []
    # Prompt 模板
    try:
        c = db.conn()
        try:
            has = c.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                            "AND name='platform_prompts'").fetchone()
            rows = c.execute("SELECT id, scene, name, version, source, "
                             "updated_at FROM platform_prompts ORDER BY scene, id").fetchall() if has else []
        finally:
            c.close()
        for r in rows:
            key = f"prompt:{r[0]}"
            items.append({"key": key, "kind": "prompt", "kind_label": "Prompt 模板",
                          "name": r[2], "version": f"v{r[3]}",
                          "status": _status(states, key),
                          "refs": [f"场景 {r[1]}", f"来源 {r[4]}"],
                          "updated_at": r[5]})
    except Exception:
        pass
    # Skill
    try:
        from ..skills_registry import list_skills
        for s in list_skills():
            if not s.get("valid"):
                continue
            key = f"skill:{s['name']}"
            items.append({"key": key, "kind": "skill", "kind_label": "Skill",
                          "name": s.get("title") or s["name"],
                          "version": s.get("version") or "-",
                          "status": _status(states, key),
                          "refs": [f"工具 {len(s.get('tools') or [])} 个",
                                   f"评测用例 {s.get('eval_case_count', 0)} 个"],
                          "updated_at": ""})
    except Exception:
        pass
    # 知识库
    try:
        for pb in db.list_playbooks(limit=200):
            key = f"knowledge:{pb['id']}"
            items.append({"key": key, "kind": "knowledge",
                          "kind_label": "知识库条目", "name": pb["title"],
                          "version": "-", "status": _status(states, key),
                          "refs": [f"场景 {pb['scene']}", f"来源 {pb['origin']}"],
                          "updated_at": pb.get("created_at") or ""})
    except Exception:
        pass
    # 评测集
    eval_dir = _BACKEND_DIR / "eval"
    if eval_dir.exists():
        for f in sorted(eval_dir.glob("golden*.jsonl")):
            key = f"evalset:{f.stem}"
            try:
                n = sum(1 for _ in f.open(encoding="utf-8"))
            except Exception:
                n = 0
            items.append({"key": key, "kind": "evalset", "kind_label": "评测集",
                          "name": f.name, "version": "-",
                          "status": _status(states, key),
                          "refs": [f"{n} 条用例"], "updated_at": ""})
    # 微调模型版本
    vp = _BACKEND_DIR / "finetune" / "versions.json"
    if vp.exists():
        try:
            data = json.loads(vp.read_text(encoding="utf-8"))
            active = data.get("active")
            for v in data.get("versions", []):
                key = f"finetune:{v.get('version')}"
                default = "online" if v.get("version") == active else "offline"
                refs = [f"数据 {v.get('data_version', '-')}",
                        f"模型 {v.get('ollama_model', '-')}"]
                if v.get("accuracy") is not None:
                    refs.append(f"准确率 {v['accuracy']}")
                items.append({"key": key, "kind": "finetune",
                              "kind_label": "微调模型",
                              "name": f"客服微调 {v.get('version')}",
                              "version": v.get("version") or "-",
                              "status": _status(states, key, default),
                              "refs": refs, "updated_at": ""})
        except Exception:
            pass
    kinds = {}
    for i in items:
        kinds[i["kind_label"]] = kinds.get(i["kind_label"], 0) + 1
    return {"items": items, "total": len(items), "kinds": kinds,
            "online_count": sum(1 for i in items if i["status"] == "online"),
            "basis": "资产源：platform_prompts/skills manifest/playbooks/eval golden/finetune versions.json；上下线为治理覆盖状态"}


def set_asset_status(asset_key, status, actor=""):
    if status not in ("online", "offline"):
        raise ValueError("状态须为 online/offline")
    known = {i["key"] for i in ai_assets()["items"]}
    if asset_key not in known:
        raise ValueError("资产不存在")
    ensure_schema()
    c = db.conn()
    try:
        c.execute("INSERT INTO gov_asset_state(asset_key,status,updated_by,"
                  "updated_at) VALUES(?,?,?,?) ON CONFLICT(asset_key) DO "
                  "UPDATE SET status=excluded.status, "
                  "updated_by=excluded.updated_by, "
                  "updated_at=excluded.updated_at",
                  (asset_key, status, actor, now_iso()))
        c.commit()
    finally:
        c.close()
    return {"key": asset_key, "status": status}
