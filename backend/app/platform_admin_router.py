"""Agent 平台管理面（deep-agent-platform）：管理后台「Agent 平台」分组后端。

六个一等模块，端点前缀 /api/platform/，全部 admin-only（协调者在
auth.ADMIN_ONLY 矩阵拦截，本模块端点内再做 admin 校验兜底）：

1. MCP 管理：服务器列表（内置工具服务/连接器工具服务/Sorftime/国内
   MCP 注册表/电商 MCP 源/自定义）+ 工具清单（schema/权限域/幂等/审计）
   + 启停落库 + 单工具试调用（内置工具经 tools_robust 真实执行，
   外部未连接诚实返回 needs_config/needs_key）+ 自定义服务器配置
   （密钥只存 env 变量名）。
2. Skill 管理：注册表（版本/入出参 schema/启停）+ 试运行真实执行 +
   导入前预览审查 + 确认导入落库 + 执行日志（trace_events）。
3. Agent 团队：11 名 Agent 名册 + 配置落库（工具白名单/模型偏好）+
   运行记录（trace_events/runs 聚合）。
4. 工具目录：全部工具 + 真实调用统计（trace_events tool_audit；
   无记录标 0 并注明）+ 最近调用审计。
5. Prompt 模板库：按场景模板/变量/版本 CRUD + 变量填充预览
   （LLM 可用时可试运行，否则只渲染并明示）。
6. 工作流：自动化任务 + 业务流水线（选品→物料→上架/客服闭环/
   热点日报）列表与触发（既有 run_once/start_pipeline 入口）。

平台自有表由本模块幂等建表（与 automation.push_status 同模式），
不改 db.py 主 schema。协调者合并：main.py 注册 router（见汇报）。
"""
import json
import os
import re
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from . import audit, db

router = APIRouter(tags=["agent-platform"])


def _now():
    return datetime.now(timezone.utc).isoformat()


def _err(code, message, status):
    return JSONResponse(status_code=status,
                        content={"error": {"code": code, "message": message}})


def _actor(request: Request) -> dict:
    user = getattr(request.state, "user", None) or {}
    return {"username": user.get("username", ""), "role": user.get("role", "")}


def _require_admin(request: Request):
    """端点内 admin 校验兜底（auth 矩阵之外的第二道防线）。"""
    from .auth import auth_enabled
    if not auth_enabled():
        return None
    user = getattr(request.state, "user", None) or {}
    from .auth import is_admin_like
    if not is_admin_like(user.get("role", "")):
        return _err("forbidden", "Agent 平台管理仅限 admin 角色", 403)
    return None


def _audit(request: Request, action: str, target_id: str, detail: dict):
    actor = _actor(request)
    audit.record(actor["username"] or "admin", actor["role"] or "admin",
                 action, "agent_platform", target_id, detail,
                 ip=request.client.host if request.client else "")


# ---------------- 平台自有表（幂等建表） ----------------

def _ensure_schema():
    c = db.conn()
    c.executescript("""
    CREATE TABLE IF NOT EXISTS platform_mcp_servers(
        id TEXT PRIMARY KEY, name TEXT, kind TEXT, transport TEXT,
        endpoint TEXT, command TEXT, args_json TEXT, env_names_json TEXT,
        tools_json TEXT, enabled INTEGER DEFAULT 1, source TEXT,
        note TEXT, created_at TEXT, updated_at TEXT);
    CREATE TABLE IF NOT EXISTS platform_skill_state(
        name TEXT PRIMARY KEY, enabled INTEGER DEFAULT 1, updated_at TEXT);
    CREATE TABLE IF NOT EXISTS platform_imported_skills(
        name TEXT PRIMARY KEY, manifest_json TEXT, imported_by TEXT,
        created_at TEXT, updated_at TEXT);
    CREATE TABLE IF NOT EXISTS platform_agent_config(
        agent TEXT PRIMARY KEY, tool_allowlist_json TEXT, model_pref TEXT,
        updated_by TEXT, updated_at TEXT);
    CREATE TABLE IF NOT EXISTS platform_prompts(
        id TEXT PRIMARY KEY, scene TEXT, name TEXT, template TEXT,
        variables_json TEXT, version INTEGER DEFAULT 1, source TEXT,
        created_by TEXT, updated_by TEXT, created_at TEXT, updated_at TEXT);
    CREATE TABLE IF NOT EXISTS platform_mcp_tool_state(
        server_id TEXT, tool_name TEXT, enabled INTEGER DEFAULT 0,
        updated_by TEXT, updated_at TEXT,
        PRIMARY KEY(server_id, tool_name));
    CREATE TABLE IF NOT EXISTS platform_agent_versions(
        id INTEGER PRIMARY KEY AUTOINCREMENT, agent TEXT, version INTEGER,
        tool_allowlist_json TEXT, model_pref TEXT, summary TEXT,
        actor TEXT, created_at TEXT);
    CREATE TABLE IF NOT EXISTS platform_prompt_history(
        id INTEGER PRIMARY KEY AUTOINCREMENT, prompt_id TEXT,
        version INTEGER, scene TEXT, name TEXT, template TEXT,
        variables_json TEXT, actor TEXT, created_at TEXT);
    """)
    c.commit()
    c.close()


def _rows(sql, params=()):
    _ensure_schema()
    c = db.conn()
    rows = c.execute(sql, params).fetchall()
    c.close()
    return [dict(r) for r in rows]


def _exec(sql, params=()):
    _ensure_schema()
    c = db.conn()
    c.execute(sql, params)
    c.commit()
    c.close()


def _json_loads(text, default):
    try:
        return json.loads(text) if text else default
    except Exception:
        return default


# ---------------- 三段式共用口径与工具级启停（refactor-rd） ----------------

_METRICS_BASIS = (
    "统计窗口：trace_events 中全部 tool_audit 记录累计（自审计启用起，"
    "无滚动窗口）；错误率 = 非 ok/deduped 结果数 ÷ 调用总数；"
    "平均延迟为有耗时记录的算术平均；无记录的工具标 0 并注明，非估算")

_POLICY_NOTE = ("试运行与正式运行同策略：同一工具权限域校验、同一 "
                "tools_robust 健壮层（超时/重试/幂等/降级）与同一 "
                "tool_audit 审计留痕路径，不走演示捷径")


def _custom_server_ids() -> set:
    return {r["id"] for r in _rows(
        "SELECT id FROM platform_mcp_servers WHERE source='custom'")}


def _tool_state_map() -> dict:
    return {(r["server_id"], r["tool_name"]): bool(r["enabled"])
            for r in _rows("SELECT * FROM platform_mcp_tool_state")}


def _tool_enabled(server_id: str, tool_name: str, state: dict = None,
                  custom_ids: set = None) -> bool:
    """工具级启用：状态表优先；新添加（自定义）服务器默认关，内置默认开。"""
    state = _tool_state_map() if state is None else state
    if (server_id, tool_name) in state:
        return state[(server_id, tool_name)]
    custom_ids = _custom_server_ids() if custom_ids is None else custom_ids
    return server_id not in custom_ids


def _tool_authorized(server: dict) -> bool:
    """授权态（密钥/端点已配）与启用态分离：授权只看配置是否就绪。"""
    if server.get("source") == "custom":
        env_names = server.get("env_names") or []
        return all(bool(os.environ.get(n)) for n in env_names)
    return server.get("status") in (
        "connected", "configured_unverified", "available")


def _decorate_tool(tool: dict, server: dict, state: dict, custom_ids: set,
                   stats: dict = None) -> dict:
    out = {**tool,
           "enabled": _tool_enabled(server["id"], tool["name"], state, custom_ids),
           "authorized": _tool_authorized(server),
           "server_status": server.get("status"),
           "server_enabled": server.get("enabled", True)}
    if stats is not None:
        s = stats.get(tool["name"])
        out.update({
            "call_count": s["call_count"] if s else 0,
            "error_count": s["error_count"] if s else 0,
            "error_rate": s["error_rate"] if s else 0.0,
            "avg_latency_ms": s["avg_latency_ms"] if s else None,
            "last_called_at": s["last_called_at"] if s else None,
            "health": ("degraded" if s and s["error_rate"] > 0.5
                       else "healthy" if s else "no_data")})
    return out


def _q_match(q: str, *fields) -> bool:
    if not q:
        return True
    needle = q.strip().lower()
    return any(needle in str(f or "").lower() for f in fields)


# ---------------- 工具注册表汇总（单一事实来源） ----------------

def _builtin_tools() -> list:
    from .agents.tools_registry import LOCAL_TOOLS, TOOL_PARAM_SCHEMAS
    out = []
    for name, spec in LOCAL_TOOLS.items():
        out.append({
            "name": name, "description": spec["description"],
            "input_schema": TOOL_PARAM_SCHEMAS.get(
                name, {"type": "object", "properties": {}}),
            "permission_scope": list(spec["permission_scope"]),
            "idempotent": bool(spec["idempotent"]),
            "category": spec["category"], "audit": True,
            "timeout_s": spec["timeout_s"], "max_retries": spec["max_retries"],
            "executable": True, "server_id": "builtin-tools",
            "source": "builtin_api"})
    return out


def _connector_tools() -> list:
    from .connectors.mcp_tools import MCP_TOOL_DESCRIPTORS, build_connector_tool_specs
    specs = {s.name: s for s in build_connector_tool_specs()}
    out = []
    for d in MCP_TOOL_DESCRIPTORS:
        s = specs.get(d["name"])
        out.append({
            "name": d["name"], "description": d["description"],
            "input_schema": d["inputSchema"],
            "permission_scope": list(s.permission_scope) if s else [],
            "idempotent": bool(s.idempotent) if s else False,
            "category": s.category if s else "perception", "audit": True,
            "timeout_s": s.timeout_s if s else 15.0,
            "max_retries": s.max_retries if s else 2,
            "executable": True, "server_id": "connector-tools",
            "source": "mcp_connector"})
    return out


# 国内 MCP 工具中本地有执行器的映射（经连接器工具健壮层执行）
_DOMESTIC_EXECUTABLE = {
    "query_weather": "query_weather",
    "maps_text_search": "query_amap_poi",
    "query_trace": "query_express",
}

_DOMESTIC_SCHEMAS = {
    "maps_geo": {"type": "object", "properties": {
        "address": {"type": "string", "description": "待地理编码地址"},
        "city": {"type": "string"}}, "required": ["address"]},
    "maps_regeocode": {"type": "object", "properties": {
        "location": {"type": "string", "description": "经纬度 lng,lat"}},
        "required": ["location"]},
    "maps_weather": {"type": "object", "properties": {
        "city": {"type": "string"}}, "required": ["city"]},
    "maps_text_search": {"type": "object", "properties": {
        "keyword": {"type": "string"}, "city": {"type": "string"}},
        "required": ["keyword"]},
    "maps_around_search": {"type": "object", "properties": {
        "location": {"type": "string"}, "keywords": {"type": "string"}},
        "required": ["location"]},
    "maps_direction_driving": {"type": "object", "properties": {
        "origin": {"type": "string"}, "destination": {"type": "string"}},
        "required": ["origin", "destination"]},
    "query_trace": {"type": "object", "properties": {
        "tracking_no": {"type": "string"}, "phone": {"type": "string"}},
        "required": ["tracking_no"]},
    "estimate_time": {"type": "object", "properties": {
        "from": {"type": "string"}, "to": {"type": "string"}}},
    "estimate_price": {"type": "object", "properties": {
        "from": {"type": "string"}, "to": {"type": "string"},
        "weight": {"type": "number"}}},
    "query_weather_qweather": {"type": "object", "properties": {
        "city": {"type": "string"}}, "required": ["city"]},
}


def _domestic_tools() -> list:
    from .connectors.domestic_mcp import DOMESTIC_MCP
    from .connectors.mcp_tools import MCP_TOOL_DESCRIPTORS
    desc = {d["name"]: d for d in MCP_TOOL_DESCRIPTORS}
    query_scope = ["Supervisor", "Scout", "Trend", "Selector", "Support", "Brand"]
    out = []
    for entry in DOMESTIC_MCP:
        for tool in entry["tools"]:
            schema = (desc.get(tool, {}).get("inputSchema")
                      or _DOMESTIC_SCHEMAS.get(tool)
                      or {"type": "object", "properties": {}})
            out.append({
                "name": tool,
                "description": desc.get(tool, {}).get(
                    "description", f"{entry['name']} 工具 {tool}"),
                "input_schema": schema,
                "permission_scope": query_scope,
                "idempotent": False, "category": "perception", "audit": True,
                "timeout_s": 15.0, "max_retries": 2,
                "executable": tool in _DOMESTIC_EXECUTABLE,
                "server_id": entry["id"], "source": "domestic_mcp",
                "env": entry["env"]})
    return out


def _all_tools() -> list:
    seen = {}
    for t in _builtin_tools() + _connector_tools() + _domestic_tools():
        # 同名工具（query_weather 等）保留连接器执行条目，国内条目作别名注记
        if t["name"] in seen:
            seen[t["name"]].setdefault("aliases", []).append(
                {"server_id": t["server_id"], "source": t["source"]})
            continue
        seen[t["name"]] = t
    return list(seen.values())


def _tool_stats() -> dict:
    """tool_audit 真实统计：调用次数/错误数/平均延迟/最近调用。"""
    c = db.conn()
    rows = c.execute(
        "SELECT payload_json, duration_ms, created_at FROM trace_events "
        "WHERE event_type='tool_audit' ORDER BY id").fetchall()
    c.close()
    stats = {}
    for r in rows:
        payload = _json_loads(r[0], {})
        tool = payload.get("tool")
        if not tool:
            continue
        s = stats.setdefault(tool, {"call_count": 0, "error_count": 0,
                                    "duration_total": 0, "duration_n": 0,
                                    "last_called_at": None, "outcomes": {}})
        s["call_count"] += 1
        outcome = payload.get("outcome", "")
        s["outcomes"][outcome] = s["outcomes"].get(outcome, 0) + 1
        if outcome not in ("ok", "deduped"):
            s["error_count"] += 1
        if r[1] is not None:
            s["duration_total"] += r[1]
            s["duration_n"] += 1
        s["last_called_at"] = r[2]
    for s in stats.values():
        s["error_rate"] = round(s["error_count"] / s["call_count"], 4) \
            if s["call_count"] else 0.0
        s["avg_latency_ms"] = round(s["duration_total"] / s["duration_n"], 1) \
            if s["duration_n"] else None
    return stats


# ---------------- 1. MCP 管理 ----------------

def _mcp_state() -> dict:
    return {r["id"]: r for r in _rows("SELECT * FROM platform_mcp_servers")}


def _server_enabled(server_id: str, state: dict) -> bool:
    row = state.get(server_id)
    return bool(row["enabled"]) if row else True


def _mcp_servers() -> list:
    from .connectors.domestic_mcp import list_domestic_mcp_status
    from .sources import sorftime
    state = _mcp_state()
    servers = []

    def add(sid, name, kind, status, detail, tools, **extra):
        servers.append({
            "id": sid, "name": name, "kind": kind, "status": status,
            "detail": detail, "enabled": _server_enabled(sid, state),
            "tool_count": len(tools), "tools": [t["name"] for t in tools],
            **extra})

    add("builtin-tools", "内置工具服务（CommercePilot 本地工具）",
        "builtin", "connected",
        "进程内工具注册表 LOCAL_TOOLS，经 tools_robust 健壮层执行（超时/重试/权限域/审计）",
        _builtin_tools(), transport="in_process")
    add("connector-tools", "连接器工具服务（IM/审批/查询 MCP 工具）",
        "connector", "connected",
        "connectors/mcp_tools 注册表；发送类工具需对应平台 webhook env，未配置时发送返回未配置状态",
        _connector_tools(), transport="in_process")

    sf = sorftime.static_status()
    add("sorftime", "Sorftime（跨境电商数据 MCP）", "mcp_remote",
        sf.get("status", "needs_key"), sf.get("detail", ""), [],
        transport="streamable_http", env="SORFTIME_KEY",
        tools_note="工具目录被鉴权闸门隐藏：配置 SORFTIME_KEY 后由 Sorftime 服务端下发")

    for entry in list_domestic_mcp_status():
        tools = [t for t in _domestic_tools() if t["server_id"] == entry["id"]]
        add(entry["id"], entry["name"], entry["kind"], entry["status"],
            entry.get("verified", ""), tools,
            transport=entry["kind"], env=entry["env"],
            endpoint=entry["endpoint"], apply=entry.get("apply", ""))

    for sid, name, env_name in (
            ("cn-ecommerce-search", "国内电商搜索 MCP", "CN_ECOMMERCE_MCP_URL"),
            ("zoodata", "ZooData MCP", "ZOODATA_MCP_URL")):
        configured = bool(os.environ.get(env_name))
        add(sid, name, "mcp_remote",
            "configured_unverified" if configured else "needs_config",
            f"配置 env {env_name} 指向 MCP 端点后可用" if not configured
            else f"已配置 {env_name}，连通性以数据源探活为准",
            [], transport="streamable_http", env=env_name,
            tools_note="工具目录由远端 MCP 服务端下发，本地未接执行器")

    for row in state.values():
        if row["source"] != "custom":
            continue
        tools = _json_loads(row["tools_json"], [])
        servers.append({
            "id": row["id"], "name": row["name"], "kind": "custom",
            "status": "configured_unverified",
            "detail": "自定义服务器配置已保存；本地未接运行时执行器，试调用返回 needs_config",
            "enabled": bool(row["enabled"]),
            "tool_count": len(tools), "tools": [t.get("name", "") for t in tools],
            "transport": row["transport"], "endpoint": row["endpoint"],
            "command": row["command"],
            "env_names": _json_loads(row["env_names_json"], []),
            "source": "custom", "created_at": row["created_at"]})
    return servers


def _server_tools(server_id: str):
    """返回 (server, tools)；server 不存在返回 (None, [])。"""
    servers = {s["id"]: s for s in _mcp_servers()}
    server = servers.get(server_id)
    if server is None:
        return None, []
    if server_id == "builtin-tools":
        return server, _builtin_tools()
    if server_id == "connector-tools":
        return server, _connector_tools()
    domestic = [t for t in _domestic_tools() if t["server_id"] == server_id]
    if domestic:
        return server, domestic
    if server.get("source") == "custom":
        row = _mcp_state()[server_id]
        tools = []
        for t in _json_loads(row["tools_json"], []):
            tools.append({
                "name": t.get("name", ""), "description": t.get("description", ""),
                "input_schema": t.get("input_schema") or {"type": "object", "properties": {}},
                "permission_scope": t.get("permission_scope") or ["Supervisor"],
                "idempotent": bool(t.get("idempotent", False)),
                "category": t.get("category", "perception"), "audit": True,
                "executable": False, "server_id": server_id, "source": "custom"})
        return server, tools
    return server, []


@router.get("/api/platform/mcp/servers")
def mcp_servers(request: Request, q: str = "", status: str = ""):
    if (deny := _require_admin(request)):
        return deny
    items = _mcp_servers()
    if status:
        items = [s for s in items if s["status"] == status]
    items = [s for s in items if _q_match(q, s["id"], s["name"], s["kind"])]
    return {"items": items, "total": len(items),
            "note": "状态来自真实配置核查（env/注册表验证记录），未连接不冒充可用"}


@router.get("/api/platform/mcp/servers/{server_id}/tools")
def mcp_server_tools(server_id: str, request: Request):
    if (deny := _require_admin(request)):
        return deny
    server, tools = _server_tools(server_id)
    if server is None:
        return _err("not_found", f"MCP 服务器 {server_id} 不存在", 404)
    state, custom_ids = _tool_state_map(), _custom_server_ids()
    tools = [_decorate_tool(t, server, state, custom_ids) for t in tools]
    return {"server": server, "items": tools, "total": len(tools),
            "note": "工具清单与后端注册表同源（LOCAL_TOOLS/MCP_TOOL_DESCRIPTORS/DOMESTIC_MCP）；"
                    "enabled=工具级开关（新添加服务器默认关），authorized=密钥/端点已配，两态分离"}


class ToggleRequest(BaseModel):
    enabled: bool | None = None


@router.post("/api/platform/mcp/servers/{server_id}/toggle")
def mcp_toggle(server_id: str, req: ToggleRequest, request: Request):
    if (deny := _require_admin(request)):
        return deny
    server, _ = _server_tools(server_id)
    if server is None:
        return _err("not_found", f"MCP 服务器 {server_id} 不存在", 404)
    enabled = req.enabled if req.enabled is not None else not server["enabled"]
    now = _now()
    existing = _mcp_state().get(server_id)
    if existing and existing["source"] == "custom":
        _exec("UPDATE platform_mcp_servers SET enabled=?, updated_at=? WHERE id=?",
              (1 if enabled else 0, now, server_id))
    else:
        _exec("INSERT INTO platform_mcp_servers(id,name,kind,enabled,source,created_at,updated_at)"
              " VALUES(?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET enabled=excluded.enabled, updated_at=excluded.updated_at",
              (server_id, server["name"], server["kind"], 1 if enabled else 0,
               "override", now, now))
    _audit(request, "platform.mcp.toggle", server_id, {"enabled": enabled})
    server, _ = _server_tools(server_id)
    return {"server": server, "enabled": enabled}


class TryRequest(BaseModel):
    args: dict = {}
    agent: str = ""


def _pick_agent(tool: dict, requested: str) -> str:
    scope = tool.get("permission_scope") or []
    if requested:
        return requested
    if "Supervisor" in scope or not scope:
        return "Supervisor"
    return scope[0]


def _execute_registered_tool(tool_name: str, agent: str, args: dict) -> dict:
    from .tools_robust import execute_tool
    run_id = f"platform-try-{uuid.uuid4().hex[:8]}"
    result = execute_tool(tool_name, agent=agent, run_id=run_id, **args)
    return {"executed": True, "run_id": run_id, "result": result.to_dict()}


@router.post("/api/platform/mcp/servers/{server_id}/tools/{tool_name}/try")
def mcp_tool_try(server_id: str, tool_name: str, req: TryRequest, request: Request):
    if (deny := _require_admin(request)):
        return deny
    server, tools = _server_tools(server_id)
    if server is None:
        return _err("not_found", f"MCP 服务器 {server_id} 不存在", 404)
    if not server["enabled"]:
        return _err("conflict", f"服务器 {server['name']} 已停用，请先启用再试调用", 409)
    tool = next((t for t in tools if t["name"] == tool_name), None)
    if tool is None and server_id != "sorftime":
        return _err("not_found", f"工具 {tool_name} 不在服务器 {server_id} 的清单中", 404)
    args = req.args or {}
    tool_enabled = _tool_enabled(server_id, tool_name)
    base = {"server_id": server_id, "tool": tool_name,
            "tool_enabled": tool_enabled,
            "authorized": _tool_authorized(server),
            "policy_note": _POLICY_NOTE}
    # 工具级启停：停用的可执行工具拒绝试运行（远端无执行器工具仍走 needs_config）
    if tool is not None and not tool_enabled and tool.get("executable"):
        return _err("conflict",
                    f"工具 {tool_name} 已停用（工具级开关），请先在工具清单中启用再试调用", 409)

    # Sorftime：真实走客户端（无 key 时客户端诚实返回 needs_key）
    if server_id == "sorftime":
        from .sources.sorftime import get_client
        out = get_client().call_tool(tool_name, args)
        needs = isinstance(out, dict) and (out.get("error") or {}).get("code") in (
            "needs_key", "needs_config")
        _audit(request, "platform.mcp.try", f"{server_id}/{tool_name}",
               {"needs_config": needs})
        return {**base, "executed": not needs,
                "status": "needs_config" if needs else "ok",
                "result": out,
                "note": "Sorftime 客户端真实调用结果（无 SORFTIME_KEY 时诚实返回 needs_key）"}

    # 国内 MCP：本地有执行器的映射执行；无执行器/无 key 诚实返回 needs_config
    if tool and tool.get("source") == "domestic_mcp":
        mapped = _DOMESTIC_EXECUTABLE.get(tool_name)
        if mapped:
            call_args = dict(args)
            if mapped == "query_amap_poi" and "keyword" not in call_args:
                call_args["keyword"] = call_args.pop("keywords", "")
            out = _execute_registered_tool(mapped, _pick_agent(tool, req.agent), call_args)
            value = out["result"].get("value") or {}
            needs = isinstance(value, dict) and value.get("status") in (
                "needs_key", "needs_config")
            _audit(request, "platform.mcp.try", f"{server_id}/{tool_name}",
                   {"needs_config": needs, "mapped_tool": mapped})
            return {**base, "executed": True, "mapped_tool": mapped,
                    "status": "needs_config" if needs else "ok", **out,
                    "note": "经本地连接器执行器真实调用；无 key 时执行器诚实返回 needs_key"}
        env_name = tool.get("env")
        _audit(request, "platform.mcp.try", f"{server_id}/{tool_name}",
               {"needs_config": True})
        return {**base, "executed": False, "status": "needs_config",
                "result": None,
                "note": (f"工具 {tool_name} 由远端 MCP 服务端执行，本地未接执行器；"
                         f"需配置 env {env_name} 并经 MCP 客户端调用" if env_name
                         else f"工具 {tool_name} 本地未接执行器")}

    if tool and tool.get("executable"):
        out = _execute_registered_tool(tool_name, _pick_agent(tool, req.agent), args)
        _audit(request, "platform.mcp.try", f"{server_id}/{tool_name}",
               {"ok": out["result"].get("ok")})
        return {**base, "status": "ok" if out["result"].get("ok") else "failed", **out}

    _audit(request, "platform.mcp.try", f"{server_id}/{tool_name}",
           {"needs_config": True})
    return {**base, "executed": False, "status": "needs_config", "result": None,
            "note": "该服务器工具由远端 MCP 服务端执行，本地未接运行时执行器（配置已保存，不冒充调用成功）"}


class CustomServerRequest(BaseModel):
    id: str = ""
    name: str
    transport: str = "http"          # http | stdio
    endpoint: str = ""               # http: URL；密钥用 {ENV_NAME} 占位
    command: str = ""                # stdio: 启动命令
    args: list = []
    env_names: list = []             # 只存 env 变量名，不存密钥值
    tools: list = []                 # [{name, description, input_schema, permission_scope, idempotent}]
    secret: str = ""                 # 拒绝：密钥值不落库
    api_key: str = ""                # 拒绝：同上


_ENV_NAME_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,63}$")
_SERVER_ID_RE = re.compile(r"^[a-z0-9][a-z0-9\-]{1,63}$")


@router.post("/api/platform/mcp/servers")
def mcp_create_custom(req: CustomServerRequest, request: Request):
    if (deny := _require_admin(request)):
        return deny
    if req.secret or req.api_key:
        return _err("validation_error",
                    "密钥值不落库：请改传 env_names（环境变量名，如 MY_MCP_KEY），密钥由部署环境注入", 422)
    if req.transport not in ("http", "stdio"):
        return _err("validation_error", "transport 必须是 http 或 stdio", 422)
    if req.transport == "http" and not req.endpoint.strip():
        return _err("validation_error", "HTTP 服务器必须填写 endpoint", 422)
    if req.transport == "stdio" and not req.command.strip():
        return _err("validation_error", "stdio 服务器必须填写 command", 422)
    for env_name in req.env_names:
        if not _ENV_NAME_RE.match(str(env_name)):
            return _err("validation_error",
                        f"env 变量名不合法：{env_name}（须大写字母/数字/下划线）", 422)
    sid = req.id.strip() or f"custom-{uuid.uuid4().hex[:8]}"
    if not _SERVER_ID_RE.match(sid):
        return _err("validation_error", "服务器 id 只能含小写字母/数字/连字符，长度 2-64", 422)
    if any(s["id"] == sid for s in _mcp_servers()):
        return _err("conflict", f"服务器 id {sid} 已存在", 409)
    now = _now()
    _exec("INSERT INTO platform_mcp_servers(id,name,kind,transport,endpoint,command,"
          "args_json,env_names_json,tools_json,enabled,source,note,created_at,updated_at)"
          " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
          (sid, req.name.strip(), "custom", req.transport, req.endpoint.strip(),
           req.command.strip(), json.dumps(req.args, ensure_ascii=False),
           json.dumps(req.env_names, ensure_ascii=False),
           json.dumps(req.tools, ensure_ascii=False), 1, "custom",
           "密钥只存 env 变量名", now, now))
    _audit(request, "platform.mcp.create", sid, {"transport": req.transport})
    server, tools = _server_tools(sid)
    return {"server": server, "tools": tools,
            "secret_policy": "密钥字段只保存 env 变量名（env_names），密钥值由部署环境注入，不落库、不回显"}


# ---------------- 2. Skill 管理 ----------------

def _skill_enabled_map() -> dict:
    return {r["name"]: bool(r["enabled"])
            for r in _rows("SELECT * FROM platform_skill_state")}


def _infer_type(value) -> str:
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return "string"


def _skill_schemas(manifest: dict) -> dict:
    """入出参 schema：由评估用例样例推导（明示来源，不冒充手写契约）。"""
    in_props, expect_keys = {}, set()
    for case in manifest.get("eval_cases", []):
        for k, v in (case.get("input") or {}).items():
            in_props.setdefault(k, {"type": _infer_type(v),
                                    "description": f"样例输入（用例 {case.get('id')}）"})
        expect_keys.update((case.get("expect") or {}).keys())
    return {
        "input_schema": {"type": "object", "properties": in_props},
        "output_schema": {"type": "object", "properties": {
            "passed": {"type": "integer"}, "total": {"type": "integer"},
            "pass_rate": {"type": "number"},
            **{k: {"description": "评估期望字段"} for k in sorted(expect_keys)}}},
        "schema_source": "由技能评估用例的样例输入/期望推导",
    }


def _imported_skills() -> dict:
    return {r["name"]: _json_loads(r["manifest_json"], {})
            for r in _rows("SELECT * FROM platform_imported_skills")}


def _load_platform_skill(name: str):
    """返回 (manifest, source)；不存在 (None, None)。"""
    from .skills_registry import load_skill
    s = load_skill(name)
    if s is not None:
        return s, "registry"
    imported = _imported_skills().get(name)
    if imported:
        return {**imported, "valid": True}, "imported"
    return None, None


def _skill_list_items() -> list:
    from .skills_registry import list_skills
    enabled_map = _skill_enabled_map()
    items = []
    for s in list_skills():
        item = {**s, "source": "registry",
                "enabled": enabled_map.get(s["name"], True)}
        if s.get("valid"):
            manifest, _ = _load_platform_skill(s["name"])
            item.update(_skill_schemas(manifest))
            item["prompt_points"] = manifest.get("prompt_points", [])
            item["eval_cases"] = manifest.get("eval_cases", [])
        items.append(item)
    for name, manifest in sorted(_imported_skills().items()):
        items.append({
            "name": name, "version": manifest.get("version", ""),
            "title": manifest.get("title", ""),
            "description": manifest.get("description", ""),
            "category": manifest.get("category", ""),
            "tools": manifest.get("tools", []),
            "eval_case_count": len(manifest.get("eval_cases", [])),
            "valid": True, "source": "imported",
            "enabled": enabled_map.get(name, True),
            "prompt_points": manifest.get("prompt_points", []),
            "eval_cases": manifest.get("eval_cases", []),
            **_skill_schemas(manifest)})
    return items


@router.get("/api/platform/skills")
def platform_skills(request: Request, q: str = "", status: str = ""):
    if (deny := _require_admin(request)):
        return deny
    items = _skill_list_items()
    if status == "enabled":
        items = [s for s in items if s.get("enabled")]
    elif status == "disabled":
        items = [s for s in items if not s.get("enabled")]
    elif status:
        items = [s for s in items if s.get("source") == status]
    items = [s for s in items if _q_match(
        q, s.get("name"), s.get("title"), s.get("description"), s.get("category"))]
    return {"items": items, "total": len(items)}


@router.post("/api/platform/skills/{name}/toggle")
def skill_toggle(name: str, req: ToggleRequest, request: Request):
    if (deny := _require_admin(request)):
        return deny
    manifest, _ = _load_platform_skill(name)
    if manifest is None:
        return _err("not_found", f"Skill {name} 不存在", 404)
    current = _skill_enabled_map().get(name, True)
    enabled = req.enabled if req.enabled is not None else not current
    _exec("INSERT INTO platform_skill_state(name,enabled,updated_at) VALUES(?,?,?)"
          " ON CONFLICT(name) DO UPDATE SET enabled=excluded.enabled, updated_at=excluded.updated_at",
          (name, 1 if enabled else 0, _now()))
    _audit(request, "platform.skill.toggle", name, {"enabled": enabled})
    return {"name": name, "enabled": enabled}


def _execute_skill_once(name: str, manifest: dict, inp: dict) -> dict:
    """真实执行一次技能：已知技能走确定性服务，未知（导入）技能走其首个声明工具。"""
    try:
        if name == "selection-scoring":
            if "price_cny" in inp:
                from .services.selection import calc_profit
                r = calc_profit(inp["price_cny"], inp["cost_cny"], 5, 0.08, 0.1, 0.08, 0.5, 10000)
                return {"ok": True, "output": {"margin_rate": r["margin_rate"],
                                               "unit_profit": r["unit_profit"]}}
            from .services.selection import analyze
            r = analyze(inp.get("keyword", ""), inp.get("market", "both"), 10000, use_real=False)
            cands = r.get("candidates", [])
            top = cands[0] if cands else {}
            return {"ok": bool(cands), "output": {
                "candidate_count": len(cands), "top_verdict": top.get("verdict"),
                "top_scores": top.get("scores"), "top_name": top.get("name")}}
        if name == "support-returns":
            from .services.support import classify
            cat, hits, pols, path = classify(inp.get("text", ""))
            return {"ok": True, "output": {"category": cat, "matched_rules": hits,
                                           "policy_ids": pols, "handoff_path": path}}
        if name == "hotspot-interpretation":
            from .services.hotspots import top_hotspots
            items = top_hotspots(inp.get("market", "all"), inp.get("limit", 5))
            return {"ok": bool(items), "output": {
                "items": [{"topic": i.get("topic"), "velocity": i.get("velocity"),
                           "corroboration_score": i.get("corroboration_score")}
                          for i in items]}}
        if name == "competitor-teardown":
            from .agents.analysis_graph import run_analysis
            r = run_analysis(inp.get("question", ""), "both")
            kinds = sorted({c.get("kind") for c in r.get("claims", [])})
            return {"ok": bool(r.get("claims")), "output": {
                "claim_kinds": kinds, "claim_count": len(r.get("claims", [])),
                "conclusion": (r.get("conclusion") or "")[:200]}}
        tools = manifest.get("tools") or []
        if not tools:
            return {"ok": False, "output": {}, "error": "技能未声明工具，无法执行"}
        tool_name = tools[0]
        tool = next((t for t in _all_tools() if t["name"] == tool_name), None)
        if tool is None or not tool.get("executable"):
            return {"ok": False, "output": {},
                    "error": f"首个声明工具 {tool_name} 本地不可执行（未注册或外部工具）"}
        props = (tool["input_schema"] or {}).get("properties") or {}
        call_args = {k: v for k, v in inp.items() if k in props} if props else dict(inp)
        out = _execute_registered_tool(tool_name, _pick_agent(tool, ""), call_args)
        value = out["result"].get("value")
        return {"ok": bool(out["result"].get("ok")),
                "output": value if isinstance(value, (dict, list)) else {"value": value},
                "tool_run": out}
    except Exception as e:
        return {"ok": False, "output": {}, "error": f"{type(e).__name__}: {e}"}


def _check_expect(output: dict, expect: dict):
    """通用期望核查：返回 (passed|None, note)；None=期望不可机检（只报执行结果）。"""
    if not expect:
        return None, "无期望字段，仅报告执行结果"
    if "category" in expect:
        return output.get("category") == expect["category"], f"category={output.get('category')}"
    if "margin_positive" in expect:
        return (output.get("margin_rate", 0) > 0) == bool(expect["margin_positive"]), \
            f"margin={output.get('margin_rate')}"
    if "verdict_in" in expect:
        ok = output.get("top_verdict") in expect["verdict_in"]
        if expect.get("has_scores"):
            ok = ok and bool(output.get("top_scores"))
        return ok, f"verdict={output.get('top_verdict')}"
    if "claim_kinds_include" in expect:
        kinds = set(output.get("claim_kinds") or [])
        return all(k in kinds for k in expect["claim_kinds_include"]), f"kinds={sorted(kinds)}"
    if expect.get("has_claims"):
        return bool(output.get("claim_count")), f"claims={output.get('claim_count')}"
    if expect.get("has_velocity"):
        items = output.get("items") or []
        return bool(items) and all("velocity" in i for i in items), f"items={len(items)}"
    if expect.get("has_corroboration"):
        items = output.get("items") or []
        return bool(items) and all("corroboration_score" in i for i in items), f"items={len(items)}"
    return None, "期望形态不可机检，仅报告执行结果"


class SkillTryRequest(BaseModel):
    input: dict | None = None
    case_id: str = ""


@router.post("/api/platform/skills/{name}/try")
def skill_try(name: str, req: SkillTryRequest, request: Request):
    if (deny := _require_admin(request)):
        return deny
    manifest, source = _load_platform_skill(name)
    if manifest is None:
        return _err("not_found", f"Skill {name} 不存在", 404)
    if not manifest.get("valid", True):
        return _err("validation_error", f"Skill {name} manifest 无效：{manifest.get('error')}", 422)
    if not _skill_enabled_map().get(name, True):
        return _err("conflict", f"Skill {name} 已停用，请先启用再试运行", 409)

    if req.input is not None:
        run = _execute_skill_once(name, manifest, req.input)
        details = [{"case": "custom-input", "input": req.input, **run}]
        passed = 1 if run.get("ok") else 0
        total = 1
        mode = "single_input"
    else:
        cases = manifest.get("eval_cases", [])
        if req.case_id:
            cases = [c for c in cases if c.get("id") == req.case_id]
            if not cases:
                return _err("not_found", f"用例 {req.case_id} 不存在", 404)
        details, passed = [], 0
        for case in cases:
            run = _execute_skill_once(name, manifest, case.get("input") or {})
            verdict, note = _check_expect(run.get("output") or {}, case.get("expect") or {})
            if verdict is None:
                status = "executed" if run.get("ok") else "failed"
                if run.get("ok"):
                    passed += 1
            else:
                status = "passed" if verdict else "failed"
                if verdict:
                    passed += 1
            details.append({"case": case.get("id"), "status": status,
                            "note": note, "output": run.get("output"),
                            "error": run.get("error", "")})
        total = len(cases)
        mode = "eval_cases"

    result = {"skill": name, "version": manifest.get("version"),
              "source": source, "mode": mode, "passed": passed, "total": total,
              "pass_rate": round(passed / total, 4) if total else 0.0,
              "details": details}
    # 执行留痕：skill_run trace（供执行日志与审计）
    run_id = f"skill-{name}"
    try:
        seq = db.next_trace_seq(run_id)
        db.add_trace(run_id, seq, "skill_run", "Supervisor",
                     {"skill": name, "version": manifest.get("version"),
                      "mode": mode, "passed": passed, "total": total,
                      "pass_rate": result["pass_rate"]}, _now(),
                     node="agent_platform")
    except Exception:
        pass
    _audit(request, "platform.skill.try", name,
           {"passed": passed, "total": total, "mode": mode})
    return result


_RISKY_PHRASES = ("双倍赔偿", "编造", "绕过审批", "无需审批", "直接发送",
                  "保证赚钱", "刷单", "虚假宣传", "伪造", "绕过风控")
_SKILL_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9\-]{1,63}$")
_VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")


def _review_manifest(manifest) -> dict:
    """导入审查：结构校验 + 风险提示。errors 阻断导入，warnings 明示。"""
    errors, warnings = [], []
    if not isinstance(manifest, dict):
        return {"valid": False, "errors": ["manifest 必须是 JSON 对象"],
                "warnings": [], "parsed": None}
    from .skills_registry import MIN_EVAL_CASES, REQUIRED_FIELDS
    for f in REQUIRED_FIELDS:
        if f not in manifest:
            errors.append(f"缺必填字段：{f}")
    name = manifest.get("name", "")
    if name and not _SKILL_NAME_RE.match(str(name)):
        errors.append(f"技能名不合法：{name}（小写字母/数字/连字符，2-64 位）")
    version = str(manifest.get("version", ""))
    if version and not _VERSION_RE.match(version):
        warnings.append(f"版本号建议用语义化版本 x.y.z，当前：{version}")
    known_tools = {t["name"] for t in _all_tools()}
    tools = manifest.get("tools") or []
    if not isinstance(tools, list) or not tools:
        errors.append("tools 必须是非空数组")
    else:
        for t in tools:
            if t not in known_tools:
                errors.append(f"声明了未注册工具：{t}（导入被拒，请先注册工具或修正声明）")
    cases = manifest.get("eval_cases") or []
    if not isinstance(cases, list) or len(cases) < MIN_EVAL_CASES:
        errors.append(f"评估用例不足 {MIN_EVAL_CASES} 条（当前 {len(cases) if isinstance(cases, list) else 0} 条）")
    else:
        for c in cases:
            if not isinstance(c, dict) or "id" not in c or "input" not in c:
                errors.append(f"评估用例缺少 id/input：{c}")
    points = manifest.get("prompt_points") or []
    if not isinstance(points, list) or not points:
        errors.append("prompt_points 必须是非空数组")
    haystack = " ".join([str(p) for p in points] +
                        [str(manifest.get("description", ""))])
    for phrase in _RISKY_PHRASES:
        if phrase in haystack:
            warnings.append(f"提示要点含风险表述「{phrase}」：导入后请人工复核是否与政策冲突")
    existing, src = _load_platform_skill(name) if name else (None, None)
    if existing is not None:
        warnings.append(f"已存在同名技能（来源 {src}，版本 {existing.get('version')}）；"
                        "导入需 overwrite=true 覆盖")
    parsed = {"name": name, "version": version,
              "title": manifest.get("title", ""),
              "tools": tools, "eval_case_count": len(cases) if isinstance(cases, list) else 0,
              "prompt_point_count": len(points) if isinstance(points, list) else 0}
    return {"valid": not errors, "errors": errors, "warnings": warnings,
            "parsed": parsed}


class SkillImportRequest(BaseModel):
    manifest_text: str = ""
    manifest: dict | None = None
    overwrite: bool = False


def _parse_import_manifest(req: SkillImportRequest):
    if req.manifest is not None:
        return req.manifest, None
    if req.manifest_text.strip():
        try:
            return json.loads(req.manifest_text), None
        except Exception as e:
            return None, f"manifest JSON 解析失败：{e}"
    return None, "请提供 manifest（JSON 对象）或 manifest_text（JSON 文本）"


@router.post("/api/platform/skills/import/preview")
def skill_import_preview(req: SkillImportRequest, request: Request):
    if (deny := _require_admin(request)):
        return deny
    manifest, parse_error = _parse_import_manifest(req)
    if parse_error:
        return {"valid": False, "errors": [parse_error], "warnings": [],
                "parsed": None, "persisted": False}
    review = _review_manifest(manifest)
    return {**review, "persisted": False,
            "note": "预览不落库；errors 为空后调用 /import 确认导入"}


@router.post("/api/platform/skills/import")
def skill_import(req: SkillImportRequest, request: Request):
    if (deny := _require_admin(request)):
        return deny
    manifest, parse_error = _parse_import_manifest(req)
    if parse_error:
        return _err("validation_error", parse_error, 422)
    review = _review_manifest(manifest)
    if review["errors"]:
        return JSONResponse(status_code=422, content={
            "error": {"code": "validation_error",
                      "message": "导入审查未通过：" + "；".join(review["errors"])},
            "review": review})
    name = manifest["name"]
    existing, _ = _load_platform_skill(name)
    if existing is not None and not req.overwrite:
        return _err("conflict",
                    f"已存在同名技能 {name}；确认覆盖请传 overwrite=true", 409)
    now = _now()
    actor = _actor(request)
    _exec("INSERT INTO platform_imported_skills(name,manifest_json,imported_by,created_at,updated_at)"
          " VALUES(?,?,?,?,?) ON CONFLICT(name) DO UPDATE SET manifest_json=excluded.manifest_json,"
          " imported_by=excluded.imported_by, updated_at=excluded.updated_at",
          (name, json.dumps(manifest, ensure_ascii=False),
           actor["username"], now, now))
    _audit(request, "platform.skill.import", name,
           {"version": manifest.get("version"), "warnings": review["warnings"]})
    return {"imported": True, "name": name, "version": manifest.get("version"),
            "warnings": review["warnings"],
            "note": "已落库为导入技能，可在技能列表试运行验证"}


@router.get("/api/platform/skills/{name}/logs")
def skill_logs(name: str, request: Request, limit: int = 50):
    if (deny := _require_admin(request)):
        return deny
    manifest, _ = _load_platform_skill(name)
    if manifest is None:
        return _err("not_found", f"Skill {name} 不存在", 404)
    skill_tools = set(manifest.get("tools") or [])
    c = db.conn()
    rows = c.execute(
        "SELECT run_id, seq, event_type, agent, payload_json, created_at, duration_ms "
        "FROM trace_events WHERE event_type IN ('skill_loaded','skill_run','tool_audit') "
        "ORDER BY id DESC LIMIT 2000").fetchall()
    c.close()
    items = []
    for r in rows:
        payload = _json_loads(r[4], {})
        hit = False
        if r[2] == "skill_run" and payload.get("skill") == name:
            hit = True
        elif r[2] == "skill_loaded" and (payload.get("skill") == name
                                         or payload.get("name") == name
                                         or name in json.dumps(payload, ensure_ascii=False)):
            hit = True
        elif r[2] == "tool_audit" and payload.get("tool") in skill_tools:
            hit = True
        if hit:
            items.append({"run_id": r[0], "seq": r[1], "event_type": r[2],
                          "agent": r[3], "payload": payload,
                          "created_at": r[5], "duration_ms": r[6]})
        if len(items) >= max(1, min(limit, 200)):
            break
    return {"skill": name, "items": items, "total": len(items),
            "note": "来自 trace_events：skill_loaded（分析加载）/skill_run（平台试运行）/tool_audit（技能工具调用）"}


# ---------------- 3. Agent 团队 ----------------

AGENT_ROSTER = [
    {"id": "Supervisor", "role": "编排主管",
     "responsibilities": "制定调查计划、调度专家、审批门与重规划决策、汇总置信度结论",
     "service_capabilities": ["plan", "replan", "approval_gate"]},
    {"id": "Scout", "role": "证据侦察",
     "responsibilities": "盘点数据源、采集价格带/商品/热点证据并标注来源与演示占比",
     "service_capabilities": ["evidence_gather"]},
    {"id": "Trend", "role": "趋势分析",
     "responsibilities": "热点 velocity/佐证分解读，区分内容热度与销量信号",
     "service_capabilities": ["hotspot_interpretation"]},
    {"id": "Brand", "role": "品牌与竞品",
     "responsibilities": "价格带/集中度/卖点词频/VOC 痛点竞品拆解",
     "service_capabilities": ["competitor_teardown"]},
    {"id": "Selector", "role": "选品决策",
     "responsibilities": "五维选品评分、利润测算与 Go/No-Go 判定",
     "service_capabilities": ["selection_scoring"]},
    {"id": "Support", "role": "客服分流",
     "responsibilities": "工单五类分流、政策引用草稿、人工审批后发送",
     "service_capabilities": ["support_triage"]},
    {"id": "Reporter", "role": "报告汇总",
     "responsibilities": "汇总专家结论与证据链，生成日报/分析报告并推送",
     "service_capabilities": ["report_generate", "report_push"]},
    {"id": "Listing", "role": "上架物料",
     "responsibilities": "生成标题/卖点/详情文案等上架物料并做合规校验",
     "service_capabilities": ["listing_generate"]},
    {"id": "Launch", "role": "开店可行性",
     "responsibilities": "平台对比、资质与成本可行性分析、开店计划",
     "service_capabilities": ["launch_feasibility"]},
    {"id": "Critic", "role": "质疑审查",
     "responsibilities": "对专家结论提出结构化质疑（证据不足/口径不一致/幸存者偏差等），触发补查",
     "service_capabilities": ["critic_challenge"]},
    {"id": "Knowledge", "role": "知识库",
     "responsibilities": "playbook 检索与引用、案例沉淀与先例召回",
     "service_capabilities": ["knowledge_search", "case_precedents"]},
]


def _agent_default_tools() -> dict:
    out = {}
    for t in _all_tools():
        for agent in t.get("permission_scope") or []:
            out.setdefault(agent, []).append(t["name"])
    return out


def _agent_configs() -> dict:
    return {r["agent"]: r for r in _rows("SELECT * FROM platform_agent_config")}


def _model_routing() -> dict:
    from .config import llm_status
    st = llm_status()
    if st.get("enabled"):
        return {"mode": "llm", "provider": st.get("provider"),
                "model": st.get("model"), "mode_label": st.get("mode_label"),
                "note": "LLM 已配置，专家节点经 LLMClient 路由（成本熔断/重试）"}
    return {"mode": "rule", "provider": None, "model": "rule-engine",
            "mode_label": "规则引擎",
            "note": "LLM 未配置：专家节点走确定性规则引擎；配置 LLM_API_KEY 等后自动切换"}


def _agent_versions(agent_id: str) -> list:
    return _rows("SELECT * FROM platform_agent_versions WHERE agent=?"
                 " ORDER BY version DESC", (agent_id,))


def _agent_current_version(agent_id: str) -> int:
    rows = _agent_versions(agent_id)
    return int(rows[0]["version"]) if rows else 0


def _agent_item(agent_id: str):
    """单 Agent 名册项（含当前配置版本）；不在名册返回 None。"""
    roster = next((a for a in AGENT_ROSTER if a["id"] == agent_id), None)
    if roster is None:
        return None
    defaults = _agent_default_tools()
    cfg = _agent_configs().get(agent_id)
    override = _json_loads(cfg["tool_allowlist_json"], None) if cfg else None
    default_tools = sorted(defaults.get(agent_id, []))
    return {
        **roster,
        "default_tools": default_tools,
        "tools": override if override is not None else default_tools,
        "tools_configured": override is not None,
        "model_pref": (cfg or {}).get("model_pref") or "",
        "model_routing": _model_routing(),
        "config_updated_at": (cfg or {}).get("updated_at"),
        "config_updated_by": (cfg or {}).get("updated_by"),
        "current_version": _agent_current_version(agent_id),
    }


def _snapshot_agent_version(agent_id: str, actor: str) -> dict:
    """保存配置后建新版本快照；变更摘要对比上一版本（无则对比权限域默认）。"""
    item = _agent_item(agent_id)
    versions = _agent_versions(agent_id)
    prev_tools = (_json_loads(versions[0]["tool_allowlist_json"], [])
                  if versions else item["default_tools"])
    prev_model = versions[0]["model_pref"] if versions else ""
    added = sorted(set(item["tools"]) - set(prev_tools))
    removed = sorted(set(prev_tools) - set(item["tools"]))
    parts = []
    if added:
        parts.append("新增工具：" + "、".join(added))
    if removed:
        parts.append("移除工具：" + "、".join(removed))
    if (item["model_pref"] or "") != (prev_model or ""):
        parts.append(f"模型偏好：{prev_model or '跟随全局'} → {item['model_pref'] or '跟随全局'}")
    if not versions:
        parts.insert(0, "首次保存配置（基线为权限域默认工具）")
    summary = "；".join(parts) if parts else "配置无变化（重新保存）"
    version = (int(versions[0]["version"]) + 1) if versions else 1
    _exec("INSERT INTO platform_agent_versions(agent,version,tool_allowlist_json,"
          "model_pref,summary,actor,created_at) VALUES(?,?,?,?,?,?,?)",
          (agent_id, version,
           json.dumps(item["tools"], ensure_ascii=False),
           item["model_pref"], summary, actor, _now()))
    return {"version": version, "summary": summary}


@router.get("/api/platform/agents")
def platform_agents(request: Request, q: str = "", status: str = ""):
    if (deny := _require_admin(request)):
        return deny
    routing = _model_routing()
    items = [_agent_item(a["id"]) for a in AGENT_ROSTER]
    if status == "configured":
        items = [a for a in items if a["tools_configured"]]
    elif status == "default":
        items = [a for a in items if not a["tools_configured"]]
    items = [a for a in items if _q_match(
        q, a["id"], a["role"], a["responsibilities"])]
    return {"items": items, "total": len(items), "model_routing": routing}


class AgentConfigRequest(BaseModel):
    tool_allowlist: list | None = None
    model_pref: str = ""


@router.put("/api/platform/agents/{agent_id}/config")
def agent_config(agent_id: str, req: AgentConfigRequest, request: Request):
    if (deny := _require_admin(request)):
        return deny
    if agent_id not in {a["id"] for a in AGENT_ROSTER}:
        return _err("not_found", f"Agent {agent_id} 不存在", 404)
    if req.tool_allowlist is not None:
        known = {t["name"] for t in _all_tools()}
        unknown = [t for t in req.tool_allowlist if t not in known]
        if unknown:
            return _err("validation_error",
                        f"工具白名单含未注册工具：{unknown}", 422)
    actor = _actor(request)
    _exec("INSERT INTO platform_agent_config(agent,tool_allowlist_json,model_pref,updated_by,updated_at)"
          " VALUES(?,?,?,?,?) ON CONFLICT(agent) DO UPDATE SET"
          " tool_allowlist_json=excluded.tool_allowlist_json,"
          " model_pref=excluded.model_pref, updated_by=excluded.updated_by,"
          " updated_at=excluded.updated_at",
          (agent_id,
           json.dumps(req.tool_allowlist, ensure_ascii=False)
           if req.tool_allowlist is not None else None,
           req.model_pref.strip(), actor["username"], _now()))
    snap = _snapshot_agent_version(agent_id, actor["username"])
    _audit(request, "platform.agent.config", agent_id,
           {"tool_allowlist": req.tool_allowlist, "model_pref": req.model_pref,
            "version": snap["version"]})
    item = _agent_item(agent_id)
    return {"agent": item, "version": snap["version"],
            "version_summary": snap["summary"],
            "note": "配置已落库并建新版本；新运行使用新版本，进行中的运行固定其启动版本；"
                    "运行时权限域以工具注册表 permission_scope 为准"}


@router.get("/api/platform/agents/{agent_id}/runs")
def agent_runs(agent_id: str, request: Request, limit: int = 50):
    if (deny := _require_admin(request)):
        return deny
    if agent_id not in {a["id"] for a in AGENT_ROSTER}:
        return _err("not_found", f"Agent {agent_id} 不存在", 404)
    c = db.conn()
    rows = c.execute(
        "SELECT run_id, COUNT(*) AS events, MIN(created_at) AS first_at,"
        " MAX(created_at) AS last_at FROM trace_events WHERE agent=?"
        " GROUP BY run_id ORDER BY last_at DESC LIMIT ?",
        (agent_id, max(1, min(limit, 200)))).fetchall()
    c.close()
    items = []
    for r in rows:
        run_id = r[0]
        kind = "team_run" if db.get_run(run_id) else (
            "analysis" if db.get_analysis(run_id) else "trace")
        status = None
        payload = db.get_run(run_id) or db.get_analysis(run_id)
        if isinstance(payload, dict):
            status = payload.get("status")
        items.append({"run_id": run_id, "kind": kind, "events": r[1],
                      "first_at": r[2], "last_at": r[3], "status": status})
    # 运行固定版本：agent_try 轨迹记录启动时版本，保存新版本不回改历史运行
    c = db.conn()
    vrows = c.execute(
        "SELECT run_id, payload_json FROM trace_events"
        " WHERE event_type='agent_try' AND agent=?", (agent_id,)).fetchall()
    c.close()
    pinned = {r[0]: _json_loads(r[1], {}).get("agent_version") for r in vrows}
    for it in items:
        it["agent_version"] = pinned.get(it["run_id"])
    return {"agent": agent_id, "items": items, "total": len(items),
            "current_version": _agent_current_version(agent_id),
            "note": "来自 trace_events 按 agent 聚合；status 取 runs/analysis_runs 落库状态；"
                    "agent_version 为运行启动时固定的配置版本（无记录标 null）"}


# ---------------- 4. 工具目录 ----------------

def _tool_catalog_items() -> list:
    stats = _tool_stats()
    servers = {s["id"]: s for s in _mcp_servers()}
    state, custom_ids = _tool_state_map(), _custom_server_ids()
    # 工具治理字段（Agent-first 管理端线）：副作用/风险/审批/运行引用，
    # 来自 agent_admin.tool_governance_map；聚合失败时字段缺省不阻断目录。
    try:
        from . import agent_admin
        governance = agent_admin.tool_governance_map()
    except Exception:
        governance = {}
    items = []
    for t in _all_tools():
        s = stats.get(t["name"])
        server = servers.get(t["server_id"], {})
        if s:
            health = "degraded" if s["error_rate"] > 0.5 else "healthy"
            stats_note = "统计来自 trace_events tool_audit 真实记录"
        else:
            health = "no_data" if t.get("executable") else server.get("status", "no_data")
            stats_note = "暂无调用记录（统计为 0，非估算）"
        items.append({
            **t,
            "server_name": server.get("name", t["server_id"]),
            "server_status": server.get("status"),
            "server_enabled": server.get("enabled", True),
            "enabled": _tool_enabled(t["server_id"], t["name"], state, custom_ids),
            "authorized": _tool_authorized(server) if server else False,
            "health": health,
            "call_count": s["call_count"] if s else 0,
            "error_count": s["error_count"] if s else 0,
            "error_rate": s["error_rate"] if s else 0.0,
            "avg_latency_ms": s["avg_latency_ms"] if s else None,
            "last_called_at": s["last_called_at"] if s else None,
            "stats_note": stats_note,
            # 工具治理对齐字段（未标注明示，不猜测）
            "side_effect": (governance.get(t["name"]) or {}).get("side_effect"),
            "side_effect_label": (governance.get(t["name"]) or {}).get(
                "side_effect_label", "未标注"),
            "side_effect_annotated": bool(
                (governance.get(t["name"]) or {}).get("side_effect_annotated")),
            "risk_level": (governance.get(t["name"]) or {}).get("risk_level"),
            "risk_label": (governance.get(t["name"]) or {}).get(
                "risk_label", "未标注"),
            "approval_required": bool(
                (governance.get(t["name"]) or {}).get("approval_required")),
            "run_ref_count": int(
                (governance.get(t["name"]) or {}).get("run_ref_count") or 0),
            "run_count": int(
                (governance.get(t["name"]) or {}).get("run_count") or 0),
            "last_run_at": (governance.get(t["name"]) or {}).get("last_run_at"),
            "execution_statuses": (governance.get(t["name"]) or {}).get(
                "execution_statuses") or {},
        })
    return items


@router.get("/api/platform/tools")
def platform_tools(request: Request, q: str = "", status: str = ""):
    if (deny := _require_admin(request)):
        return deny
    items = _tool_catalog_items()
    if status:
        items = [t for t in items if t["health"] == status]
    items = [t for t in items if _q_match(
        q, t["name"], t["description"], t["server_name"], t["category"])]
    return {"items": items, "total": len(items),
            "metrics_basis": _METRICS_BASIS,
            "note": "健康/延迟/错误率/调用次数均来自 tool_audit 真实记录；无记录标 0 并注明"}


@router.get("/api/platform/tools/{tool_id}/calls")
def tool_calls(tool_id: str, request: Request, limit: int = 50):
    if (deny := _require_admin(request)):
        return deny
    if tool_id not in {t["name"] for t in _all_tools()}:
        return _err("not_found", f"工具 {tool_id} 不存在", 404)
    c = db.conn()
    rows = c.execute(
        "SELECT run_id, seq, agent, payload_json, created_at, duration_ms "
        "FROM trace_events WHERE event_type='tool_audit' ORDER BY id DESC LIMIT 2000").fetchall()
    c.close()
    items = []
    for r in rows:
        payload = _json_loads(r[3], {})
        if payload.get("tool") != tool_id:
            continue
        items.append({"run_id": r[0], "seq": r[1], "agent": r[2],
                      "outcome": payload.get("outcome"),
                      "retries": payload.get("retries"),
                      "degraded": payload.get("degraded"),
                      "reason": payload.get("reason", ""),
                      "duration_ms": r[5], "created_at": r[4]})
        if len(items) >= max(1, min(limit, 200)):
            break
    return {"tool": tool_id, "items": items, "total": len(items),
            "note": "来自 trace_events tool_audit（工具健壮层每次调用留痕）"}


# ---------------- 5. Prompt 模板库 ----------------

_DEFAULT_PROMPTS = [
    {"id": "selection-analysis", "scene": "selection", "name": "选品分析结论",
     "template": "你是选品分析专家。针对关键词「{{keyword}}」（市场：{{market}}，预算 ¥{{budget_cny}}），"
                 "基于五维评分（需求/竞争/利润/趋势/风险）给出 Go/Watch/No-Go 结论："
                 "利润必须用确定性模型计算，样本不足时下调置信度并明示缺口，不许口头估算毛利率。",
     "variables": ["keyword", "market", "budget_cny"]},
    {"id": "support-draft", "scene": "support", "name": "客服回复草稿",
     "template": "你是客服专员。工单原文：「{{ticket_text}}」，分类：{{category}}。"
                 "请先共情再给方案，草稿须引用政策：{{policy_text}}。"
                 "不超政策承诺（禁止双倍赔偿类表述），订单号只引用工单原文，发送前须人工审批。",
     "variables": ["ticket_text", "category", "policy_text"]},
    {"id": "hotspot-interpretation", "scene": "hotspot", "name": "热点解读",
     "template": "解读热点「{{topic}}」：velocity={{velocity}}，佐证分={{corroboration_score}}。"
                 "velocity 须带基线口径，基线缺失时标注不可比；单源热点不下趋势结论；"
                 "内容热度不得表述为销量。",
     "variables": ["topic", "velocity", "corroboration_score"]},
    {"id": "competitor-teardown", "scene": "brand", "name": "竞品拆解",
     "template": "拆解品牌「{{brand}}」：价格带 {{price_band}}，集中度 {{concentration}}。"
                 "价格带报告中位/P25/P75 与样本量，单平台样本须标 price_band_misread 风险；"
                 "VOC 痛点占比须有评价样本支撑，无评价时撤回痛点断言。",
     "variables": ["brand", "price_band", "concentration"]},
    {"id": "listing-copy", "scene": "listing", "name": "上架文案",
     "template": "为商品「{{product_name}}」生成上架文案：核心卖点 {{selling_points}}，"
                 "售价 ¥{{price_cny}}。标题含核心关键词且不夸大功效，卖点与参数一致，"
                 "不使用极限词与虚假宣传表述。",
     "variables": ["product_name", "selling_points", "price_cny"]},
    {"id": "deep-analysis-conclusion", "scene": "analysis", "name": "深度分析结论",
     "template": "针对问题「{{question}}」，证据摘要：{{evidence_summary}}，"
                 "当前置信度 {{confidence}}。结论须引用证据 ID，区分真实与演示数据占比，"
                 "未决质疑须明示，不得把演示数据表述为真实结论。",
     "variables": ["question", "evidence_summary", "confidence"]},
]

_VAR_RE = re.compile(r"\{\{(\w+)\}\}")


def _seed_prompts():
    _ensure_schema()
    rows = _rows("SELECT COUNT(*) AS n FROM platform_prompts")
    if rows and rows[0]["n"]:
        return
    now = _now()
    for p in _DEFAULT_PROMPTS:
        _exec("INSERT INTO platform_prompts(id,scene,name,template,variables_json,"
              "version,source,created_by,updated_by,created_at,updated_at)"
              " VALUES(?,?,?,?,?,1,'default','system','system',?,?)",
              (p["id"], p["scene"], p["name"], p["template"],
               json.dumps(p["variables"], ensure_ascii=False), now, now))


def _prompt_row(row) -> dict:
    return {"id": row["id"], "scene": row["scene"], "name": row["name"],
            "template": row["template"],
            "variables": _json_loads(row["variables_json"], []),
            "version": row["version"], "source": row["source"],
            "is_default": row["source"] == "default",
            "created_by": row["created_by"], "updated_by": row["updated_by"],
            "created_at": row["created_at"], "updated_at": row["updated_at"]}


@router.get("/api/platform/prompts")
def prompts_list(request: Request, scene: str = "", q: str = "",
                 status: str = ""):
    if (deny := _require_admin(request)):
        return deny
    _seed_prompts()
    rows = _rows("SELECT * FROM platform_prompts ORDER BY scene, id")
    items = [_prompt_row(r) for r in rows if not scene or r["scene"] == scene]
    if status:
        items = [p for p in items if p["source"] == status]
    items = [p for p in items if _q_match(q, p["id"], p["name"], p["scene"])]
    return {"items": items, "total": len(items),
            "note": "source=default 为系统预置模板（明示为默认值，可编辑）"}


class PromptRequest(BaseModel):
    id: str = ""
    scene: str = "general"
    name: str = ""
    template: str = ""
    variables: list = []


@router.post("/api/platform/prompts")
def prompt_create(req: PromptRequest, request: Request):
    if (deny := _require_admin(request)):
        return deny
    _seed_prompts()
    if not req.name.strip() or not req.template.strip():
        return _err("validation_error", "模板名称与内容不能为空", 422)
    pid = req.id.strip() or f"prompt-{uuid.uuid4().hex[:8]}"
    if not _SERVER_ID_RE.match(pid):
        return _err("validation_error", "模板 id 只能含小写字母/数字/连字符，长度 2-64", 422)
    if _rows("SELECT id FROM platform_prompts WHERE id=?", (pid,)):
        return _err("conflict", f"模板 id {pid} 已存在", 409)
    variables = req.variables or sorted(set(_VAR_RE.findall(req.template)))
    actor = _actor(request)
    now = _now()
    _exec("INSERT INTO platform_prompts(id,scene,name,template,variables_json,"
          "version,source,created_by,updated_by,created_at,updated_at)"
          " VALUES(?,?,?,?,?,1,'user',?,?,?,?)",
          (pid, req.scene.strip() or "general", req.name.strip(),
           req.template, json.dumps(variables, ensure_ascii=False),
           actor["username"], actor["username"], now, now))
    _audit(request, "platform.prompt.create", pid, {"scene": req.scene})
    row = _rows("SELECT * FROM platform_prompts WHERE id=?", (pid,))[0]
    return {"prompt": _prompt_row(row)}


@router.put("/api/platform/prompts/{prompt_id}")
def prompt_update(prompt_id: str, req: PromptRequest, request: Request):
    if (deny := _require_admin(request)):
        return deny
    _seed_prompts()
    rows = _rows("SELECT * FROM platform_prompts WHERE id=?", (prompt_id,))
    if not rows:
        return _err("not_found", f"模板 {prompt_id} 不存在", 404)
    old = rows[0]
    template = req.template if req.template.strip() else old["template"]
    variables = req.variables or sorted(set(_VAR_RE.findall(template)))
    actor = _actor(request)
    # 版本历史：更新前把旧版本快照入 platform_prompt_history
    _exec("INSERT INTO platform_prompt_history(prompt_id,version,scene,name,"
          "template,variables_json,actor,created_at) VALUES(?,?,?,?,?,?,?,?)",
          (prompt_id, old["version"], old["scene"], old["name"],
           old["template"], old["variables_json"], actor["username"], _now()))
    _exec("UPDATE platform_prompts SET scene=?, name=?, template=?,"
          " variables_json=?, version=version+1, updated_by=?, updated_at=? WHERE id=?",
          (req.scene.strip() or old["scene"], req.name.strip() or old["name"],
           template, json.dumps(variables, ensure_ascii=False),
           actor["username"], _now(), prompt_id))
    _audit(request, "platform.prompt.update", prompt_id,
           {"version": old["version"] + 1})
    row = _rows("SELECT * FROM platform_prompts WHERE id=?", (prompt_id,))[0]
    return {"prompt": _prompt_row(row)}


class PromptPreviewRequest(BaseModel):
    variables: dict = {}
    run_llm: bool = False


@router.post("/api/platform/prompts/{prompt_id}/preview")
def prompt_preview(prompt_id: str, req: PromptPreviewRequest, request: Request):
    if (deny := _require_admin(request)):
        return deny
    _seed_prompts()
    rows = _rows("SELECT * FROM platform_prompts WHERE id=?", (prompt_id,))
    if not rows:
        return _err("not_found", f"模板 {prompt_id} 不存在", 404)
    prompt = _prompt_row(rows[0])
    variables = req.variables or {}
    missing = []

    def _sub(m):
        key = m.group(1)
        if key in variables and variables[key] not in (None, ""):
            return str(variables[key])
        missing.append(key)
        return m.group(0)

    rendered = _VAR_RE.sub(_sub, prompt["template"])
    out = {"prompt_id": prompt_id, "version": prompt["version"],
           "rendered": rendered, "missing_variables": sorted(set(missing)),
           "llm_run": False, "llm_output": None, "llm_note": ""}
    if req.run_llm:
        from .config import llm_status
        if not llm_status().get("enabled"):
            out["llm_note"] = "LLM 未配置：仅渲染预览，未试运行（配置 LLM 后可试运行）"
        else:
            try:
                from .agents.llm_client import LLMClient
                client = LLMClient()
                resp = client.chat([{"role": "user", "content": rendered}],
                                   max_tokens=512)
                out["llm_run"] = True
                out["llm_output"] = resp.get("content", "")
                out["llm_usage"] = resp.get("usage")
                out["llm_note"] = "已用当前 LLM 配置试运行"
            except Exception as e:
                out["llm_note"] = f"LLM 试运行失败（{type(e).__name__}），已回退为仅渲染预览"
    else:
        out["llm_note"] = "未请求 LLM 试运行（run_llm=false），仅渲染预览"
    _audit(request, "platform.prompt.preview", prompt_id,
           {"llm_run": out["llm_run"], "missing": out["missing_variables"]})
    return out


# ---------------- 6. 工作流 ----------------

_AUTOMATION_LABELS = {
    "hotspot_scan": "热点扫描日报",
    "nightly_eval": "夜间评估趋势",
    "source_health": "数据源健康巡检",
    "failure_intake": "失败入集（候选用例）",
    "evolution_proposals": "进化提案挖掘",
    "analysis_reports": "分析报告自动生成",
    "decision_sweep": "决策结果到期回填",
}


def _last_automation_run(task: str):
    logs = db.list_automation_logs(limit=1, task=task)
    if not logs:
        return None
    log = logs[0]
    return {"status": log.get("status"), "started_at": log.get("started_at"),
            "finished_at": log.get("finished_at"), "log_id": log.get("id")}


def _latest_pipeline():
    c = db.conn()
    row = c.execute(
        "SELECT id, category, status, current_gate, updated_at FROM pipeline_runs"
        " ORDER BY updated_at DESC LIMIT 1").fetchone()
    c.close()
    if not row:
        return None
    return {"pipeline_id": row[0], "category": row[1], "status": row[2],
            "current_gate": row[3], "updated_at": row[4]}


def _workflow_items() -> list:
    from . import automation
    items = []
    for task in automation.TASKS:
        items.append({
            "id": f"automation:{task}", "kind": "automation",
            "name": _AUTOMATION_LABELS.get(task, task), "task": task,
            "trigger_mode": "schedule+manual",
            "schedule": f"每 {automation.task_interval(task)} 秒",
            "enabled": automation.task_enabled(task),
            "last_run": _last_automation_run(task),
            "trigger_params": []})
    items.append({
        "id": "selection-pipeline", "kind": "pipeline",
        "name": "选品→物料→上架流水线",
        "trigger_mode": "manual",
        "steps": ["选品分析", "货源确认", "利润复核", "Listing 物料", "开店可行性"],
        "gates": ["选品 Go", "Listing 定稿", "开店计划"],
        "enabled": True, "last_run": _latest_pipeline(),
        "trigger_params": ["category", "market", "budget_cny"],
        "note": "触发后进入三道人工审批门，审批在运营端 Pipeline 工作台完成"})
    tickets = db.list_tickets()
    pending = sum(1 for t in tickets if t.get("status") == "pending_approval")
    items.append({
        "id": "support-loop", "kind": "business",
        "name": "客服闭环（分流→草稿→审批→发送）",
        "trigger_mode": "event+manual",
        "steps": ["工单分流", "政策草稿", "人工审批", "渠道发送", "SLA 统计"],
        "enabled": True,
        "last_run": _last_automation_run("support_loop_sweep") or {
            "status": "never_run", "pending_approval": pending,
            "ticket_total": len(tickets)},
        "trigger_params": [],
        "note": "手动触发执行一轮待审批工单复核扫描（重新分类核对+SLA 统计，不自动发送）"})
    daily = db.list_reports(kind="daily", limit=1)
    items.append({
        "id": "hotspot-daily", "kind": "business",
        "name": "热点日报",
        "trigger_mode": "schedule+manual",
        "steps": ["热点扫描", "watchlist 排序", "日报生成", "IM 推送"],
        "enabled": automation.task_enabled("hotspot_scan"),
        "last_run": _last_automation_run("hotspot_scan") or {
            "status": "never_run",
            "latest_report": daily[0]["id"] if daily else None},
        "trigger_params": []})
    return items


@router.get("/api/platform/workflows")
def platform_workflows(request: Request, q: str = "", status: str = ""):
    if (deny := _require_admin(request)):
        return deny
    items = _workflow_items()
    if status:
        items = [w for w in items if w["kind"] == status]
    items = [w for w in items if _q_match(q, w["id"], w["name"], w["kind"])]
    return {"items": items, "total": len(items),
            "note": "最近运行状态来自 automation_logs/pipeline_runs/reports 真实记录"}


class WorkflowTriggerRequest(BaseModel):
    category: str = ""
    market: str = "both"
    budget_cny: float = 10000


def _support_loop_sweep() -> dict:
    """客服闭环手动巡检：对待审批工单重新分类核对 + SLA 统计（不自动发送）。"""
    from .services.support import classify, sla
    started = _now()
    tickets = db.list_tickets()
    pending = [t for t in tickets if t.get("status") == "pending_approval"]
    mismatches = []
    for t in pending:
        cat, _, _, _ = classify(t.get("text", ""))
        if cat != t.get("category"):
            mismatches.append({"ticket_id": t["id"],
                               "stored_category": t.get("category"),
                               "reclassified": cat})
    detail = {"pending_approval": len(pending), "ticket_total": len(tickets),
              "category_mismatches": mismatches, "sla": sla(tickets),
              "note": "巡检只核对分类与 SLA，不自动发送；发送仍须人工审批"}
    finished = _now()
    lid = db.add_automation_log("support_loop_sweep", started, finished,
                                "success", detail)
    return {"id": lid, "task": "support_loop_sweep", "started_at": started,
            "finished_at": finished, "status": "success", "detail": detail}


@router.post("/api/platform/workflows/{workflow_id}/trigger")
def workflow_trigger(workflow_id: str, req: WorkflowTriggerRequest, request: Request):
    if (deny := _require_admin(request)):
        return deny
    from . import automation
    if workflow_id.startswith("automation:"):
        task = workflow_id.split(":", 1)[1]
        if task not in automation.TASKS:
            return _err("not_found", f"自动化任务 {task} 不存在", 404)
        result = automation.run_once(task)
        _audit(request, "platform.workflow.trigger", workflow_id,
               {"status": result.get("status")})
        return {"workflow_id": workflow_id, "triggered": True, "run": result}
    if workflow_id == "hotspot-daily":
        result = automation.run_once("hotspot_scan")
        _audit(request, "platform.workflow.trigger", workflow_id,
               {"status": result.get("status")})
        return {"workflow_id": workflow_id, "triggered": True, "run": result}
    if workflow_id == "support-loop":
        result = _support_loop_sweep()
        _audit(request, "platform.workflow.trigger", workflow_id,
               {"status": result.get("status")})
        return {"workflow_id": workflow_id, "triggered": True, "run": result}
    if workflow_id == "selection-pipeline":
        if not req.category.strip():
            return _err("validation_error",
                        "选品流水线触发必须提供 category（品类/关键词）", 422)
        if req.market not in ("cross_border", "domestic", "both"):
            return _err("validation_error",
                        "market 必须是 cross_border/domestic/both", 422)
        from .agents.pipeline_graph import start_pipeline
        payload = start_pipeline(req.category.strip(), req.market, req.budget_cny)
        _audit(request, "platform.workflow.trigger", workflow_id,
               {"pipeline_id": payload.get("id"), "status": payload.get("status")})
        return {"workflow_id": workflow_id, "triggered": True,
                "run": {"pipeline_id": payload.get("id"),
                        "status": payload.get("status"),
                        "current_gate": payload.get("current_gate"),
                        "category": payload.get("category")},
                "note": "流水线已启动，审批门在运营端 Pipeline 工作台处理"}
    return _err("not_found", f"工作流 {workflow_id} 不存在", 404)


# ---------------- 7. 三段式详情/试运行与管理面四件（refactor-rd） ----------------

@router.get("/api/platform/mcp/servers/{server_id}")
def mcp_server_detail(server_id: str, request: Request):
    if (deny := _require_admin(request)):
        return deny
    server, tools = _server_tools(server_id)
    if server is None:
        return _err("not_found", f"MCP 服务器 {server_id} 不存在", 404)
    state, custom_ids, stats = _tool_state_map(), _custom_server_ids(), _tool_stats()
    tools = [_decorate_tool(t, server, state, custom_ids, stats) for t in tools]
    return {"server": server, "tools": tools, "total": len(tools),
            "authorized": _tool_authorized(server),
            "enabled_tool_count": sum(1 for t in tools if t["enabled"]),
            "metrics_basis": _METRICS_BASIS,
            "policy_note": _POLICY_NOTE,
            "note": "authorized=密钥/端点已配，enabled=工具级开关，两态分离；"
                    "新添加服务器工具默认关，逐项开启"}


@router.post("/api/platform/mcp/servers/{server_id}/tools/{tool_name}/toggle")
def mcp_tool_toggle(server_id: str, tool_name: str, req: ToggleRequest,
                    request: Request):
    if (deny := _require_admin(request)):
        return deny
    server, tools = _server_tools(server_id)
    if server is None:
        return _err("not_found", f"MCP 服务器 {server_id} 不存在", 404)
    if not any(t["name"] == tool_name for t in tools):
        return _err("not_found", f"工具 {tool_name} 不在服务器 {server_id} 的清单中", 404)
    enabled = req.enabled if req.enabled is not None else not _tool_enabled(server_id, tool_name)
    actor = _actor(request)
    _exec("INSERT INTO platform_mcp_tool_state(server_id,tool_name,enabled,updated_by,updated_at)"
          " VALUES(?,?,?,?,?) ON CONFLICT(server_id,tool_name) DO UPDATE SET"
          " enabled=excluded.enabled, updated_by=excluded.updated_by,"
          " updated_at=excluded.updated_at",
          (server_id, tool_name, 1 if enabled else 0, actor["username"], _now()))
    _audit(request, "platform.mcp.tool_toggle", f"{server_id}/{tool_name}",
           {"enabled": enabled})
    return {"server_id": server_id, "tool": tool_name, "enabled": enabled,
            "authorized": _tool_authorized(server),
            "note": "工具级开关已落库；授权（密钥/端点）与启用分离，启用不等于已授权"}


@router.get("/api/platform/skills/{name}")
def skill_detail(name: str, request: Request):
    if (deny := _require_admin(request)):
        return deny
    manifest, source = _load_platform_skill(name)
    if manifest is None:
        return _err("not_found", f"Skill {name} 不存在", 404)
    schemas = _skill_schemas(manifest)
    catalog = {t["name"]: t for t in _tool_catalog_items()}
    declared = [catalog[t] for t in manifest.get("tools", []) if t in catalog]
    logs = skill_logs(name, request, limit=10)
    recent_logs = logs.get("items", []) if isinstance(logs, dict) else []
    return {
        "skill": {
            "name": name, "version": manifest.get("version"),
            "title": manifest.get("title", ""),
            "description": manifest.get("description", ""),
            "category": manifest.get("category", ""),
            "source": source, "valid": manifest.get("valid", True),
            "error": manifest.get("error", ""),
            "enabled": _skill_enabled_map().get(name, True),
            "tools": manifest.get("tools", []),
            "prompt_points": manifest.get("prompt_points", []),
            "eval_cases": manifest.get("eval_cases", []),
            "eval_case_count": len(manifest.get("eval_cases", [])),
            **schemas},
        "declared_tools": declared,
        "recent_logs": recent_logs,
        "policy_note": _POLICY_NOTE,
        "note": "入出参 schema 由评估用例样例推导（明示来源）；试运行真实执行评估用例并留痕"}


_PURE_BUILTIN = None


def _triable_tools(item: dict) -> list:
    """Agent 可试运行工具：有效工具 ∩ 权限域内 ∩ 工具级启用 ∩ 无外部副作用。

    无外部副作用口径：内置工具（本地确定性服务）或 perception 类只读工具；
    连接器发送类工具不自动试运行，避免真实外发。
    """
    global _PURE_BUILTIN
    if _PURE_BUILTIN is None:
        _PURE_BUILTIN = {t["name"] for t in _builtin_tools()}
    catalog = {t["name"]: t for t in _tool_catalog_items()}
    out = []
    for name in item["tools"]:
        t = catalog.get(name)
        if t is None or not t.get("executable") or not t.get("enabled"):
            continue
        scope = t.get("permission_scope") or []
        if scope and item["id"] not in scope:
            continue
        if name in _PURE_BUILTIN or t.get("category") == "perception":
            out.append(t)
    return out


_SAMPLE_STRINGS = {
    "keyword": "宠物用品", "market": "all", "text": "我想退货",
    "question": "宠物用品值得做吗", "name": "示例品牌", "brand": "示例品牌",
    "city": "杭州", "address": "杭州市西湖区", "location": "120.1551,30.2741",
    "tracking_no": "SF1234567890", "topic": "宠物用品", "category": "宠物用品",
}


def _sample_args(tool: dict) -> dict:
    """按 input_schema 生成最小样例参数（只填必填+已知安全可选，真实执行用）。"""
    schema = tool.get("input_schema") or {}
    props = schema.get("properties") or {}
    required = set(schema.get("required") or [])
    args = {}
    for key, spec in props.items():
        if key not in required and key not in ("market", "limit"):
            continue
        spec = spec or {}
        if spec.get("enum"):
            args[key] = spec["enum"][0]
        elif spec.get("type") == "integer":
            args[key] = 5
        elif spec.get("type") == "number":
            args[key] = {"price_cny": 99, "cost_cny": 40}.get(key, 10)
        elif spec.get("type") == "boolean":
            args[key] = False
        elif spec.get("type") == "array":
            args[key] = []
        elif spec.get("type") == "object":
            args[key] = {}
        else:
            args[key] = _SAMPLE_STRINGS.get(key, "示例")
    return args


@router.get("/api/platform/agents/{agent_id}")
def agent_detail(agent_id: str, request: Request):
    if (deny := _require_admin(request)):
        return deny
    item = _agent_item(agent_id)
    if item is None:
        return _err("not_found", f"Agent {agent_id} 不存在", 404)
    catalog = {t["name"]: t for t in _tool_catalog_items()}
    runs = agent_runs(agent_id, request, limit=10)
    return {"agent": item,
            "tool_details": [catalog[t] for t in item["tools"] if t in catalog],
            "triable_tools": [{"name": t["name"], "description": t["description"],
                               "category": t["category"],
                               "sample_args": _sample_args(t)}
                              for t in _triable_tools(item)],
            "recent_runs": runs.get("items", []) if isinstance(runs, dict) else [],
            "versions": [{"version": v["version"], "summary": v["summary"],
                          "actor": v["actor"], "created_at": v["created_at"],
                          "model_pref": v["model_pref"],
                          "tool_allowlist": _json_loads(v["tool_allowlist_json"], [])}
                         for v in _agent_versions(agent_id)],
            "metrics_basis": _METRICS_BASIS,
            "policy_note": _POLICY_NOTE}


@router.get("/api/platform/agents/{agent_id}/versions")
def agent_versions(agent_id: str, request: Request):
    if (deny := _require_admin(request)):
        return deny
    if _agent_item(agent_id) is None:
        return _err("not_found", f"Agent {agent_id} 不存在", 404)
    items = [{"version": v["version"], "summary": v["summary"],
              "actor": v["actor"], "created_at": v["created_at"],
              "model_pref": v["model_pref"],
              "tool_allowlist": _json_loads(v["tool_allowlist_json"], [])}
             for v in _agent_versions(agent_id)]
    return {"agent": agent_id, "items": items, "total": len(items),
            "current_version": items[0]["version"] if items else 0,
            "note": "每次保存配置建新版本；版本 0 表示从未保存（权限域默认）；"
                    "运行固定其启动版本，保存新版本不回改进行中的运行"}


class AgentTryRequest(BaseModel):
    tool: str = ""
    args: dict | None = None


@router.post("/api/platform/agents/{agent_id}/try")
def agent_try(agent_id: str, req: AgentTryRequest, request: Request):
    if (deny := _require_admin(request)):
        return deny
    item = _agent_item(agent_id)
    if item is None:
        return _err("not_found", f"Agent {agent_id} 不存在", 404)
    pinned_version = item["current_version"]
    triable = _triable_tools(item)
    base = {"agent": agent_id, "agent_version": pinned_version,
            "policy_note": _POLICY_NOTE}
    if req.tool:
        if req.tool not in item["tools"]:
            return _err("validation_error",
                        f"工具 {req.tool} 不在 {agent_id} 的有效工具内，已拒绝执行", 422)
        tool = next((t for t in triable if t["name"] == req.tool), None)
        if tool is None:
            return {**base, "executed": False, "status": "needs_config",
                    "tool": req.tool, "result": None,
                    "note": f"工具 {req.tool} 当前不可试运行（未启用/不在权限域/本地不可执行/有外部副作用），未执行"}
    else:
        if not triable:
            return {**base, "executed": False, "status": "needs_config",
                    "tool": None, "result": None,
                    "note": f"{agent_id} 当前无可试运行工具（有效工具均未启用、不在权限域、"
                            "本地不可执行或有外部副作用），未执行；请在白名单勾选表中启用只读工具后重试"}
        tool = triable[0]
    args = req.args if req.args is not None else _sample_args(tool)
    out = _execute_registered_tool(tool["name"], agent_id, args)
    try:
        db.add_trace(out["run_id"], db.next_trace_seq(out["run_id"]),
                     "agent_try", agent_id,
                     {"agent": agent_id, "agent_version": pinned_version,
                      "tool": tool["name"], "mode": "trial",
                      "ok": out["result"].get("ok")}, _now(),
                     node="agent_platform")
    except Exception:
        pass
    _audit(request, "platform.agent.try", agent_id,
           {"tool": tool["name"], "version": pinned_version,
            "ok": out["result"].get("ok")})
    return {**base, "executed": True, "tool": tool["name"], "args": args,
            "status": "ok" if out["result"].get("ok") else "failed", **out,
            "note": f"以 {agent_id} 身份经正式权限/审计路径真实执行；配置版本固定为 v{pinned_version}"}


@router.get("/api/platform/tools/{tool_id}")
def tool_detail(tool_id: str, request: Request):
    if (deny := _require_admin(request)):
        return deny
    item = next((t for t in _tool_catalog_items() if t["name"] == tool_id), None)
    if item is None:
        return _err("not_found", f"工具 {tool_id} 不存在", 404)
    calls = tool_calls(tool_id, request, limit=20)
    return {"tool": item,
            "recent_calls": calls.get("items", []) if isinstance(calls, dict) else [],
            "metrics_basis": _METRICS_BASIS,
            "policy_note": _POLICY_NOTE,
            "sample_args": _sample_args(item)}


@router.post("/api/platform/tools/{tool_id}/try")
def tool_try(tool_id: str, req: TryRequest, request: Request):
    if (deny := _require_admin(request)):
        return deny
    item = next((t for t in _tool_catalog_items() if t["name"] == tool_id), None)
    if item is None:
        return _err("not_found", f"工具 {tool_id} 不存在", 404)
    out = mcp_tool_try(item["server_id"], tool_id, req, request)
    if isinstance(out, JSONResponse):
        return out
    return {**out, "tool_id": tool_id, "metrics_basis": _METRICS_BASIS}


@router.get("/api/platform/prompts/{prompt_id}")
def prompt_detail(prompt_id: str, request: Request):
    if (deny := _require_admin(request)):
        return deny
    _seed_prompts()
    rows = _rows("SELECT * FROM platform_prompts WHERE id=?", (prompt_id,))
    if not rows:
        return _err("not_found", f"模板 {prompt_id} 不存在", 404)
    prompt = _prompt_row(rows[0])
    history = [{"version": h["version"], "scene": h["scene"], "name": h["name"],
                "template": h["template"],
                "variables": _json_loads(h["variables_json"], []),
                "actor": h["actor"], "created_at": h["created_at"]}
               for h in _rows("SELECT * FROM platform_prompt_history"
                              " WHERE prompt_id=? ORDER BY version DESC",
                              (prompt_id,))]
    return {"prompt": prompt, "history": history,
            "variable_details": [{"name": v,
                                  "occurrences": prompt["template"].count("{{" + v + "}}")}
                                 for v in prompt["variables"]],
            "policy_note": _POLICY_NOTE,
            "note": "每次更新把旧版本快照入历史；预览试运行与正式渲染同一变量替换路径"}


def _workflow_runs(workflow_id: str, item: dict) -> list:
    if workflow_id.startswith("automation:"):
        return db.list_automation_logs(limit=10, task=item.get("task", ""))
    if workflow_id == "hotspot-daily":
        return db.list_automation_logs(limit=10, task="hotspot_scan")
    if workflow_id == "support-loop":
        return db.list_automation_logs(limit=10, task="support_loop_sweep")
    if workflow_id == "selection-pipeline":
        c = db.conn()
        rows = c.execute(
            "SELECT id, category, status, current_gate, updated_at FROM pipeline_runs"
            " ORDER BY updated_at DESC LIMIT 10").fetchall()
        c.close()
        return [{"pipeline_id": r[0], "category": r[1], "status": r[2],
                 "current_gate": r[3], "updated_at": r[4]} for r in rows]
    return []


@router.get("/api/platform/workflows/{workflow_id}")
def workflow_detail(workflow_id: str, request: Request):
    if (deny := _require_admin(request)):
        return deny
    item = next((w for w in _workflow_items() if w["id"] == workflow_id), None)
    if item is None:
        return _err("not_found", f"工作流 {workflow_id} 不存在", 404)
    steps = item.get("steps") or [item["name"]]
    return {"workflow": item,
            "chain": [{"step": s, "index": i + 1} for i, s in enumerate(steps)],
            "gates": item.get("gates", []),
            "runs": _workflow_runs(workflow_id, item),
            "policy_note": _POLICY_NOTE,
            "note": "链路步骤为定义顺序；运行历史来自 automation_logs/pipeline_runs 真实记录，"
                    "无记录时为空，不伪造进度"}


@router.get("/api/platform/usage")
def platform_usage(request: Request, q: str = "", status: str = ""):
    if (deny := _require_admin(request)):
        return deny
    c = db.conn()
    rows = c.execute(
        "SELECT agent, model, tokens_in, tokens_out, cost_usd, payload_json,"
        " created_at FROM trace_events WHERE event_type='llm_usage'").fetchall()
    c.close()

    def blank():
        return {"calls": 0, "tokens_in": 0, "tokens_out": 0,
                "cost_usd": 0.0, "cost_cny": 0.0, "models": set(),
                "last_used_at": None}

    by_agent = {a["id"]: blank() for a in AGENT_ROSTER}
    by_model = {}
    for r in rows:
        agent = r[0] or "unknown"
        payload = _json_loads(r[5], {})
        for bucket in (by_agent.setdefault(agent, blank()),
                       by_model.setdefault(r[1] or "unknown", blank())):
            bucket["calls"] += 1
            bucket["tokens_in"] += r[2] or 0
            bucket["tokens_out"] += r[3] or 0
            bucket["cost_usd"] = round(bucket["cost_usd"] + float(r[4] or 0), 6)
            bucket["cost_cny"] = round(
                bucket["cost_cny"] + float(payload.get("cost_cny") or 0), 6)
            if r[1]:
                bucket["models"].add(r[1])
            if r[6] and (bucket["last_used_at"] is None or r[6] > bucket["last_used_at"]):
                bucket["last_used_at"] = r[6]

    def finalize(bucket):
        return {**bucket, "models": sorted(bucket["models"]),
                "status": "active" if bucket["calls"] else "no_data"}

    agent_items = [{"agent": name, **finalize(b)}
                   for name, b in sorted(by_agent.items())]
    if status:
        agent_items = [a for a in agent_items if a["status"] == status]
    agent_items = [a for a in agent_items if _q_match(q, a["agent"])]
    tool_items = [{"tool": t["name"], "server_name": t["server_name"],
                   "calls": t["call_count"], "error_count": t["error_count"],
                   "error_rate": t["error_rate"],
                   "avg_latency_ms": t["avg_latency_ms"],
                   "last_used_at": t["last_called_at"],
                   "status": t["health"]}
                  for t in _tool_catalog_items()]
    totals = {"llm_calls": sum(b["calls"] for b in by_agent.values()),
              "tokens_in": sum(b["tokens_in"] for b in by_agent.values()),
              "tokens_out": sum(b["tokens_out"] for b in by_agent.values()),
              "cost_usd": round(sum(b["cost_usd"] for b in by_agent.values()), 6),
              "cost_cny": round(sum(b["cost_cny"] for b in by_agent.values()), 6),
              "tool_calls": sum(t["calls"] for t in tool_items)}
    return {"by_agent": agent_items,
            "by_model": [{"model": m, **finalize(b)}
                         for m, b in sorted(by_model.items())],
            "by_tool": tool_items, "totals": totals,
            "metrics_basis": "统计窗口：trace_events 全量累计（自台账启用起）；"
                             "token/费用来自 llm_usage 台账（CNY 取 payload.cost_cny，"
                             "USD 取 cost_usd 列）；工具调用量来自 tool_audit；"
                             "无记录标 no_data 与 0，不估算",
            "note": "规则引擎模式下 LLM 台账为 0 属真实状态（未配置 LLM 时无模型调用）"}


def _config_item(key, name, category, configured, env_names, impact,
                 entry_kind, entry_target, entry_label, detail=""):
    return {"key": key, "name": name, "category": category,
            "status": "configured" if configured else "needs_config",
            "env_names": env_names, "impact": impact,
            "entry": {"kind": entry_kind, "target": entry_target,
                      "label": entry_label},
            "detail": detail}


@router.get("/api/platform/config-status")
def config_status(request: Request, q: str = "", status: str = ""):
    if (deny := _require_admin(request)):
        return deny
    from .config import llm_status
    from .sources import sorftime
    llm = llm_status()
    sf = sorftime.static_status()
    items = [
        _config_item(
            "llm", "LLM 模型服务", "模型",
            bool(llm.get("enabled")),
            ["LLM_API_KEY", "DEEPSEEK_API_KEY", "DASHSCOPE_API_KEY", "OPENAI_API_KEY"],
            "未配置→专家节点走规则引擎，深度分析无 LLM 推理，Prompt 试运行仅渲染预览",
            "admin_route", "llm", "去 LLM 配置",
            llm.get("mode_label", "")),
        _config_item(
            "sorftime", "Sorftime 跨境电商数据", "数据源",
            sf.get("status") == "connected", ["SORFTIME_KEY"],
            "未配置→跨境选品无 Sorftime 带价样本，价格带结论样本量下降",
            "admin_route", "sources", "去数据源配置", sf.get("detail", "")),
        _config_item(
            "amap", "高德地图 MCP", "数据源",
            bool(os.environ.get("AMAP_MAPS_API_KEY")), ["AMAP_MAPS_API_KEY"],
            "未配置→地图 POI/地理编码/天气工具不可用，本地生活类证据缺失",
            "platform_tab", "mcp", "去 MCP 管理"),
        _config_item(
            "taobao-affiliate", "淘宝联盟 API", "数据源",
            bool(os.environ.get("TAOBAO_APP_KEY") and os.environ.get("TAOBAO_APP_SECRET")),
            ["TAOBAO_APP_KEY", "TAOBAO_APP_SECRET", "TAOBAO_ADZONE_ID"],
            "未配置→国内选品无淘宝联盟带价/佣金样本，利润测算缺真实售价依据",
            "admin_route", "sources", "去数据源配置"),
        _config_item(
            "jd-affiliate", "京东联盟 API", "数据源",
            bool(os.environ.get("JD_APP_KEY") and os.environ.get("JD_APP_SECRET")),
            ["JD_APP_KEY", "JD_APP_SECRET"],
            "未配置→国内选品无京东联盟样本，品牌价格带覆盖变窄",
            "admin_route", "sources", "去数据源配置"),
        _config_item(
            "pdd-affiliate", "多多进宝 API", "数据源",
            bool(os.environ.get("PDD_CLIENT_ID") and os.environ.get("PDD_CLIENT_SECRET")),
            ["PDD_CLIENT_ID", "PDD_CLIENT_SECRET", "PDD_PID"],
            "未配置→国内选品无拼多多样本，低价带证据缺失",
            "admin_route", "sources", "去数据源配置"),
        _config_item(
            "shopme", "Shopme 补充数据源", "数据源",
            bool(os.environ.get("SHOPME_API_KEY")), ["SHOPME_API_KEY"],
            "未配置→补充价格源不可用，选品样本以联盟与公开源为主",
            "admin_route", "sources", "去数据源配置"),
        _config_item(
            "cn-ecommerce-mcp", "国内电商搜索 MCP", "MCP",
            bool(os.environ.get("CN_ECOMMERCE_MCP_URL")), ["CN_ECOMMERCE_MCP_URL"],
            "未配置→国内电商搜索 MCP 工具不可用，Agent 证据采集少一个渠道",
            "platform_tab", "mcp", "去 MCP 管理"),
        _config_item(
            "zoodata-mcp", "ZooData MCP", "MCP",
            bool(os.environ.get("ZOODATA_MCP_URL")), ["ZOODATA_MCP_URL"],
            "未配置→ZooData MCP 工具不可用",
            "platform_tab", "mcp", "去 MCP 管理"),
        _config_item(
            "dingtalk-webhook", "钉钉推送渠道", "渠道",
            bool(os.environ.get("DINGTALK_WEBHOOK_URL")),
            ["DINGTALK_WEBHOOK_URL", "DINGTALK_SECRET"],
            "未配置→日报/告警/审批提醒无法推送到钉钉，只能在站内查看",
            "admin_route", "channels", "去渠道配置"),
        _config_item(
            "feishu-webhook", "飞书推送渠道", "渠道",
            bool(os.environ.get("FEISHU_WEBHOOK_URL")), ["FEISHU_WEBHOOK_URL"],
            "未配置→日报/告警/审批提醒无法推送到飞书，只能在站内查看",
            "admin_route", "channels", "去渠道配置"),
        _config_item(
            "wecom-webhook", "企业微信推送渠道", "渠道",
            bool(os.environ.get("WECOM_WEBHOOK_URL")), ["WECOM_WEBHOOK_URL"],
            "未配置→日报/告警/审批提醒无法推送到企业微信，只能在站内查看",
            "admin_route", "channels", "去渠道配置"),
    ]
    if status:
        items = [i for i in items if i["status"] == status]
    items = [i for i in items if _q_match(q, i["key"], i["name"], i["category"])]
    missing = sum(1 for i in items if i["status"] == "needs_config")
    return {"items": items, "total": len(items), "needs_config_count": missing,
            "note": "只暴露 env 变量名与配置状态，不暴露密钥值；影响说明为该配置缺失时"
                    "对应能力的真实降级后果"}


# ---------------- Langfuse 观测管理（langfuse-integration） ----------------

@router.get("/api/observability/status")
def observability_status(request: Request):
    """Langfuse 观测状态（配置/host/跳转链接；不回显密钥）。"""
    if (deny := _require_admin(request)):
        return deny
    from . import observability
    return observability.status()


@router.post("/api/observability/backfill/{run_id}")
def observability_backfill(run_id: str, request: Request, force: bool = False):
    """离线兜底补传：把本地轨迹回放到 Langfuse（恢复后手动触发）。"""
    if (deny := _require_admin(request)):
        return deny
    from . import observability
    result = observability.backfill_run(run_id, force=force)
    _audit(request, "observability_backfill", run_id,
           {"backfilled": result.get("backfilled"), "force": force})
    return result


@router.get("/api/observability/chain-health")
def observability_chain_health(request: Request):
    """核心 Agent 链路最近一次自检（源头/工具/最近运行/执行器）。"""
    if (deny := _require_admin(request)):
        return deny
    from .agents.chain_health import last_chain_health
    return last_chain_health()


@router.post("/api/observability/chain-health/run")
def observability_chain_health_run(request: Request):
    """立即复检核心 Agent 链路（只读探活，不消耗 LLM 额度）。"""
    if (deny := _require_admin(request)):
        return deny
    from .agents.chain_health import run_chain_health_check
    result = run_chain_health_check()
    _audit(request, "chain_health_check", "agent-chain", {"ok": result.get("ok")})
    return result


@router.get("/api/observability/panel")
def observability_panel(request: Request, limit: int = 20):
    """E1 观测面板：覆盖率/五指标/成本/证据新鲜度/Langfuse 状态。

    打开面板时先同步追赶消费一批终态 codex run（离线消费的
    兜底触发；常态由后台轮询线程消费），追赶失败不阻塞面板。
    """
    if (deny := _require_admin(request)):
        return deny
    from .codex_kernel import observability_adapter as obs
    try:
        obs.consume_pending(limit=50)
    except Exception:
        pass  # 观测追赶失败不阻塞面板呈现已有数据
    return obs.panel_data(limit=max(1, min(limit, 100)))


@router.post("/api/observability/consume")
def observability_consume(request: Request, limit: int = 50):
    """手动追赶消费终态 codex run 的观测（审计留痕）。"""
    if (deny := _require_admin(request)):
        return deny
    from .codex_kernel import observability_adapter as obs
    result = obs.consume_pending(limit=max(1, min(limit, 200)))
    _audit(request, "observability_consume", "codex_runs",
           {"consumed": result.get("consumed"),
            "failed": result.get("failed")})
    return result


@router.post("/api/observability/datasets/sync")
def observability_datasets_sync(request: Request):
    """黄金集同步为 Langfuse Dataset（未配置时 enabled=False）。"""
    if (deny := _require_admin(request)):
        return deny
    from . import observability
    result = observability.sync_eval_datasets()
    _audit(request, "observability_datasets_sync", "golden", {"enabled": result.get("enabled")})
    return result


# ---------------- Agent 治理同步（Agent-first 管理端线） ----------------
# 配置生效版本与运行引用 / 工具治理 / 连接器引用 / 发布门禁指标。
# 数据函数在 agent_admin.py（纯聚合只读）；全部 admin-only，与本模块
# 既有端点同口径（_require_admin + auth ADMIN_ONLY 矩阵双保险）。
# 管理端只做治理：本组端点不执行任务、不改运行状态。

@router.get("/api/admin/agent-config/model-usage")
def agent_config_model_usage(request: Request, model_id: str = ""):
    if (deny := _require_admin(request)):
        return deny
    from . import agent_admin
    return agent_admin.model_version_usage(model_id or None)


@router.get("/api/admin/agent-config/skill-usage")
def agent_config_skill_usage(request: Request, skill_name: str = ""):
    if (deny := _require_admin(request)):
        return deny
    from . import agent_admin
    return agent_admin.skill_version_usage(skill_name or None)


@router.get("/api/admin/agent-config/agent-usage")
def agent_config_agent_usage(request: Request):
    if (deny := _require_admin(request)):
        return deny
    from . import agent_admin
    return agent_admin.agent_config_usage()


@router.get("/api/admin/agent-runs/{run_id}/effective-config")
def agent_run_effective_config(run_id: str, request: Request):
    if (deny := _require_admin(request)):
        return deny
    from . import agent_admin
    result = agent_admin.effective_config(run_id)
    if result is None:
        return _err("not_found", f"运行不存在：{run_id}，请核对 run_id 后重试", 404)
    return result


@router.post("/api/admin/agent-config/impact")
def agent_config_impact(payload: dict, request: Request):
    if (deny := _require_admin(request)):
        return deny
    from . import agent_admin
    result = agent_admin.config_change_impact(payload or {})
    _audit(request, "agent_config.impact_check",
           f"{result['change']['kind']}:{result['change']['target']}",
           {"in_flight_total": result["in_flight_total"],
            "in_flight_referencing": result["in_flight_referencing"]})
    return result


@router.get("/api/admin/agent-resilience/metrics")
def agent_resilience_metrics(request: Request):
    if (deny := _require_admin(request)):
        return deny
    from . import agent_resilience_admin
    return agent_resilience_admin.metrics()


@router.get("/api/admin/agent-resilience/route-policy")
def agent_resilience_policy(request: Request):
    if (deny := _require_admin(request)):
        return deny
    from . import agent_resilience_admin
    return agent_resilience_admin.policy_response()


@router.put("/api/admin/agent-resilience/route-policy")
def agent_resilience_policy_save(payload: dict, request: Request):
    if (deny := _require_admin(request)):
        return deny
    from . import agent_resilience_admin
    from .agent_admin import GovernanceValidationError
    actor = _actor(request).get("username") or "admin"
    try:
        result = agent_resilience_admin.save_policy(payload or {}, actor)
    except GovernanceValidationError as exc:
        return _err("validation", str(exc), 422)
    _audit(request, "agent_resilience.route_policy_save", "route_policy",
           {"version": result.get("saved", {}).get("version")})
    return result


@router.get("/api/admin/agent-resilience/route-switches")
def agent_resilience_switches(request: Request, page: int = 1,
                              page_size: int = 20, run_id: str = "",
                              q: str = ""):
    if (deny := _require_admin(request)):
        return deny
    from . import agent_resilience_admin
    return agent_resilience_admin.route_switches(
        page=max(1, page), page_size=max(1, min(100, page_size)),
        run_id=run_id, q=q)


@router.get("/api/admin/agent-resilience/route-switches/{switch_id}")
def agent_resilience_switch_detail(switch_id: str, request: Request):
    if (deny := _require_admin(request)):
        return deny
    from . import agent_resilience_admin
    result = agent_resilience_admin.route_switch_detail(switch_id)
    if result is None:
        return _err("not_found", f"绕路记录不存在：{switch_id}", 404)
    return result


@router.get("/api/admin/tool-health")
def admin_tool_health(request: Request, window: int = 50):
    """工具健康面板数据：每工具状态/最近冒烟时间/成功率/连续失败数。"""
    if (deny := _require_admin(request)):
        return deny
    from . import tool_health
    return tool_health.health_summary(window=max(1, min(200, window)))


@router.post("/api/admin/tool-health/smoke/run")
def admin_tool_health_smoke_run(payload: dict, request: Request):
    """手动触发一轮工具冒烟并落库（写工具默认不真执行）。"""
    if (deny := _require_admin(request)):
        return deny
    from . import tool_health
    payload = payload or {}
    report = tool_health.run_smoke(
        tools=payload.get("tools") or None,
        allow_writes=bool(payload.get("allow_writes")),
        persist=True, source="admin")
    _audit(request, "tool_health.smoke_run", report["run_id"],
           {"total": report["total"], "healthy": report["healthy"],
            "summary": report["summary"]})
    return report


@router.get("/api/admin/tools/governance")
def admin_tools_governance(request: Request):
    if (deny := _require_admin(request)):
        return deny
    from . import agent_admin
    items = agent_admin.tool_governance_list()
    return {"items": items, "total": len(items),
            "unannotated": sum(1 for t in items
                               if not t["side_effect_annotated"]),
            "note": "副作用/风险/审批来自 ToolSpec 治理元数据；未显式标注的"
                    "工具明示「未标注」，推导值不冒充标注；运行引用来自 "
                    "tool_executions 聚合。工具启停沿用既有治理动作并进审计。"}


@router.get("/api/admin/connectors/run-refs")
def admin_connectors_run_refs(request: Request, connector_id: str = ""):
    if (deny := _require_admin(request)):
        return deny
    from . import agent_admin
    return agent_admin.connector_run_refs(connector_id or None)


@router.get("/api/admin/eval/agent-gate-metrics")
def admin_eval_gate_metrics(request: Request):
    if (deny := _require_admin(request)):
        return deny
    from . import agent_admin
    return agent_admin.gate_metrics()


# ---------------- v19 运行治理（管理端同步更新线） ----------------
# Thread/Turn 线程审计、会话授权治理、两级模型、Crawl4AI 数据源、
# 浏览器工具、MCP 对外暴露。全部 admin-only（_require_admin + auth
# ADMIN_ONLY 矩阵对 /api/admin/ 全方法拦截双保险）；治理写操作落
# audit_log 并返回 applies_to=new_runs_only（在途运行固定快照）。

def _gov_validation(fn):
    from . import agent_admin
    try:
        return fn()
    except agent_admin.GovernanceValidationError as exc:
        return _err("validation_error", str(exc), 422)


@router.get("/api/admin/agent-governance/threads")
def gov_threads(request: Request, page: int = 1, page_size: int = 20,
                status: str = "", q: str = "", owner: str = ""):
    if (deny := _require_admin(request)):
        return deny
    from . import agent_admin
    return agent_admin.thread_governance_list(
        page=page, page_size=page_size, status=status, q=q, owner=owner)


@router.get("/api/admin/agent-governance/threads/{thread_id}")
def gov_thread_detail(thread_id: str, request: Request):
    if (deny := _require_admin(request)):
        return deny
    from . import agent_admin
    result = agent_admin.thread_governance_detail(thread_id)
    if result is None:
        return _err("not_found",
                    f"线程不存在：{thread_id}，请核对 thread_id 后重试", 404)
    return result


@router.get("/api/admin/agent-governance/grants")
def gov_grants(request: Request, page: int = 1, page_size: int = 20,
               status: str = "", thread_id: str = "", tool_name: str = ""):
    if (deny := _require_admin(request)):
        return deny
    from . import agent_admin
    return agent_admin.session_grants_list(
        page=page, page_size=page_size, status=status,
        thread_id=thread_id, tool_name=tool_name)


@router.get("/api/admin/agent-governance/grants/usage")
def gov_grants_usage(request: Request, limit: int = 100,
                     thread_id: str = ""):
    if (deny := _require_admin(request)):
        return deny
    from . import agent_admin
    return agent_admin.session_grant_usage(limit=limit, thread_id=thread_id)


@router.delete("/api/admin/agent-governance/grants/{thread_id}/{tool_name}")
def gov_grant_revoke(thread_id: str, tool_name: str, request: Request):
    if (deny := _require_admin(request)):
        return deny
    from . import agent_admin
    actor = _actor(request)["username"]
    grant = agent_admin.revoke_session_grant(thread_id, tool_name, actor)
    if grant is None:
        return _err("grant_not_found", "该工具无生效中的会话授权", 404)
    _audit(request, "agent_governance.grant_revoke",
           f"{thread_id}/{tool_name}",
           {"grant_id": grant.get("grant_id"), "thread_id": thread_id,
            "tool_name": tool_name, "new_status": grant.get("status")})
    return {**grant, "revoked_by": actor,
            "note": "授权已撤销：后续同线程 commit 工具调用恢复逐次审批。"}


@router.get("/api/admin/agent-governance/two-tier-model")
def gov_two_tier_get(request: Request):
    if (deny := _require_admin(request)):
        return deny
    from . import agent_admin
    return agent_admin.two_tier_governance()


@router.put("/api/admin/agent-governance/two-tier-model")
def gov_two_tier_put(payload: dict, request: Request):
    if (deny := _require_admin(request)):
        return deny
    from . import agent_admin
    actor = _actor(request)["username"]
    return _gov_validation(lambda: _gov_saved(
        request, "agent_governance.two_tier_model", "two_tier_model",
        agent_admin.update_two_tier_model(payload or {}, actor)))


@router.post("/api/admin/agent-governance/two-tier-model/test")
def gov_two_tier_test(payload: dict, request: Request):
    if (deny := _require_admin(request)):
        return deny
    from . import agent_admin
    role = str((payload or {}).get("role") or "planner")
    result = _gov_validation(
        lambda: agent_admin.test_two_tier_connection(role))
    if isinstance(result, dict):
        _audit(request, "agent_governance.two_tier_test", role,
               {"ok": result.get("ok"), "status": result.get("status"),
                "model": result.get("model")})
    return result


@router.get("/api/admin/agent-governance/crawl4ai")
def gov_crawl4ai_get(request: Request):
    if (deny := _require_admin(request)):
        return deny
    from . import agent_admin
    return agent_admin.crawl4ai_governance()


@router.put("/api/admin/agent-governance/crawl4ai")
def gov_crawl4ai_put(payload: dict, request: Request):
    if (deny := _require_admin(request)):
        return deny
    from . import agent_admin
    actor = _actor(request)["username"]
    return _gov_validation(lambda: _gov_saved(
        request, "agent_governance.crawl4ai", "crawl4ai_source",
        agent_admin.update_crawl4ai(payload or {}, actor)))


@router.get("/api/admin/agent-governance/browser-tools")
def gov_browser_get(request: Request):
    if (deny := _require_admin(request)):
        return deny
    from . import agent_admin
    return agent_admin.browser_governance()


@router.put("/api/admin/agent-governance/browser-tools")
def gov_browser_put(payload: dict, request: Request):
    if (deny := _require_admin(request)):
        return deny
    from . import agent_admin
    actor = _actor(request)["username"]
    return _gov_validation(lambda: _gov_saved(
        request, "agent_governance.browser_tools", "browser_tools",
        agent_admin.update_browser_tools(payload or {}, actor)))


@router.get("/api/admin/agent-governance/freefall")
def gov_freefall_get(request: Request):
    if (deny := _require_admin(request)):
        return deny
    from . import agent_admin
    return agent_admin.freefall_governance()


@router.put("/api/admin/agent-governance/freefall")
def gov_freefall_put(payload: dict, request: Request):
    if (deny := _require_admin(request)):
        return deny
    from . import agent_admin
    actor = _actor(request)["username"]
    return _gov_validation(lambda: _gov_saved(
        request, "agent_governance.freefall", "freefall_connector",
        agent_admin.update_freefall_connector(payload or {}, actor)))


@router.post("/api/admin/agent-governance/freefall/test")
def gov_freefall_test(request: Request):
    if (deny := _require_admin(request)):
        return deny
    from . import agent_admin
    result = agent_admin.test_freefall_connection()
    _audit(request, "agent_governance.freefall_test", "freefall_connector",
           {"ok": result.get("ok"), "status": result.get("status")})
    return result


@router.get("/api/admin/agent-governance/mcp-exposure")
def gov_mcp_exposure_get(request: Request):
    if (deny := _require_admin(request)):
        return deny
    from . import agent_admin
    return agent_admin.mcp_exposure_governance()


@router.put("/api/admin/agent-governance/mcp-exposure")
def gov_mcp_exposure_put(payload: dict, request: Request):
    if (deny := _require_admin(request)):
        return deny
    from . import agent_admin
    actor = _actor(request)["username"]
    return _gov_validation(lambda: _gov_saved(
        request, "agent_governance.mcp_exposure", "mcp_exposure",
        agent_admin.update_mcp_exposure(payload or {}, actor)))


def _gov_saved(request: Request, action: str, target: str, result: dict):
    """治理配置保存后统一落审计（版本与生效口径入审计详情）。"""
    detail = {"version": result.get("version"),
              "applies_to": result.get("applies_to")}
    if result.get("diff"):
        detail["diff"] = result["diff"]
    if result.get("value") is not None:
        detail["value"] = result["value"]
    _audit(request, action, target, detail)
    return result
