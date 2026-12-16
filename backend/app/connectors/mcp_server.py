"""CommercePilot MCP server（Freefall MCP 模式深度集成）。

模式借鉴 walidboulanouar/freefall（MIT，未复制源码）：外部 Agent
（Claude Code/Codex/Cursor 等 MCP 客户端）与站内 Agent 共用同一
工具面与同一安全门，不另开绕过通道。Freefall 的 freefall_act 经
safety gate 执行；本项目映射为：

- tools/list：工具注册表全量暴露（read/draft 默认暴露；commit
  暴露但 annotations 标 approval_required/safety_gate，配置
  MCP_EXPOSE_COMMIT_TOOLS=0 时不暴露 commit）；
- tools/call read/draft：经 tools_robust 网关直接执行（权限域/
  审计/幂等同站内）；
- tools/call commit：不直接执行——先出 dry-run 预览 + decider
  风险分级，落 agent_approvals 待审批记录（须绑定 run_id，
  MCP_REQUIRE_RUN_FOR_COMMIT 默认开），返回 pending_approval；
  人工批准后经 execute_mcp_approved 走审批引擎原子执行
  （executor 注入点，版本/迟到/权限守卫不变）。

传输：stdio JSON-RPC 2.0（initialize/tools/list/tools/call/ping），
纯标准库实现（无新依赖）；handle_jsonrpc 为纯函数供离线测试。
启动：python -m app.connectors.mcp_server（backend 目录下）。
"""
from __future__ import annotations

import json
import sys

_PROTOCOL_VERSION = "2024-11-05"


def _specs():
    from ..tools_robust import list_specs, get_spec
    out = []
    for s in list_specs():
        try:
            spec = get_spec(s["name"])
        except Exception:
            continue
        out.append(spec)
    return out


def tool_annotations(spec) -> dict:
    """MCP safety annotations：标准 hint + 本项目安全门字段。"""
    return {
        "readOnlyHint": spec.side_effect == "read",
        "destructiveHint": spec.side_effect == "commit",
        "idempotentHint": bool(spec.idempotent),
        "side_effect": spec.side_effect,
        "risk_level": spec.risk_level,
        # MCP 面口径：commit 一律经审批门（站内网关 approval_required
        # 声明之外，MCP 调用再加一层待审批，不直接执行）
        "approval_required": bool(spec.approval_required)
        or spec.side_effect == "commit",
        "safety_gate": ("approval+dry_run_preview+decider_risk"
                        if spec.side_effect == "commit" else "gateway"),
        "permission_scope": list(spec.permission_scope),
    }


def list_mcp_tools() -> list:
    """MCP tools/list：注册表工具 → MCP 描述符（name/description/
    inputSchema/annotations）。commit 工具默认暴露但标注审批门。"""
    from .. import config
    expose_commit = config.mcp_expose_commit_tools()
    tools = []
    for spec in _specs():
        if spec.side_effect == "commit" and not expose_commit:
            continue
        tools.append({
            "name": spec.name,
            "description": spec.description or spec.name,
            "inputSchema": spec.input_schema or {
                "type": "object", "properties": {}},
            "annotations": tool_annotations(spec),
        })
    return tools


def _preview_for(spec, arguments):
    from ..agent_supervisor import build_write_preview, decider_risk_grade
    grade = decider_risk_grade(spec.name, arguments or {})
    return build_write_preview(spec.name, arguments or {}, grade=grade), grade


def call_mcp_tool(name: str, arguments: dict = None, run_id: str = None,
                  agent: str = "Supervisor", actor: str = "mcp_client") -> dict:
    """MCP tools/call：read/draft 直执行；commit 落待审批不执行。"""
    from .. import config
    from ..tools_robust import execute_tool, get_spec
    arguments = arguments or {}
    try:
        spec = get_spec(name)
    except Exception:
        return {"ok": False, "executed": False,
                "error": f"tool_not_found: {name}"}
    if spec.side_effect != "commit":
        res = execute_tool(spec, agent=agent, run_id=run_id, **arguments)
        return {"ok": res.ok, "executed": res.ok, "tool": name,
                "status": res.status, "value": res.value,
                "error": res.error or None,
                "annotations": tool_annotations(spec)}
    # commit：先预览+分级，落待审批，绝不直接执行
    preview, grade = _preview_for(spec, arguments)
    if not run_id and config.mcp_require_run_for_commit():
        return {"ok": False, "executed": False, "tool": name,
                "status": "run_required",
                "error": "commit 工具经 MCP 调用须绑定 run_id 以落审批记录，"
                         "未绑定时拒绝（不直接执行）",
                "preview": preview, "risk_grade": grade}
    if not run_id:
        return {"ok": False, "executed": False, "tool": name,
                "status": "run_required",
                "error": "无 run 上下文无法落审批，拒绝执行 commit 工具",
                "preview": preview, "risk_grade": grade}
    from .. import agent_run_store as store
    run = store.get_run(run_id)
    if run is None:
        return {"ok": False, "executed": False, "tool": name,
                "status": "run_not_found",
                "error": f"run 不存在：{run_id}",
                "preview": preview, "risk_grade": grade}
    from ..agent_supervisor import decider_approval_triage
    pending = {"step_id": "mcp", "action": "mcp_tool_call",
               "targets": [{"tool": name, "args": arguments}],
               "resource_ref": "", "resource_version": ""}
    triage = decider_approval_triage(pending, run, None, grade)
    if triage["verdict"] == "fast_deny":
        return {"ok": False, "executed": False, "tool": name,
                "status": "decider_auto_denied",
                "error": "decider 分诊快速拒绝：" + "；".join(triage["reasons"]),
                "preview": preview, "risk_grade": grade, "triage": triage}
    approval = store.create_approval(
        run_id, "mcp", None,
        {"action": "mcp_tool_call", "tool": name,
         "targets": [{"tool": name, "args": arguments}],
         "arguments": arguments, "actor": actor,
         "risk_grade": grade, "triage": triage,
         "approval_strength": grade["approval_strength"],
         "preview": preview},
        {"low": "low", "med": "medium", "high": "high"}[grade["level"]],
        "", "")
    approval_id = (approval or {}).get("id") or \
        (approval or {}).get("approval_id")
    return {"ok": True, "executed": False, "tool": name,
            "status": "pending_approval", "approval_id": approval_id,
            "preview": preview, "risk_grade": grade, "triage": triage,
            "note": "写动作已落待审批：人工批准后经 execute_mcp_approved 执行，"
                    "MCP 调用本身不触发写"}


def execute_mcp_approved(approval_id: str, actor: str = "") -> dict:
    """批准后执行 MCP 待批动作：经审批引擎原子执行（executor 注入
    点执行工具网关 approved=True；未批准/已取消一律拒绝）。"""
    from .. import agent_approvals
    from ..tools_robust import execute_tool

    def _executor(action, approval, artifact):
        tool = action.get("tool") or ""
        args = dict(action.get("arguments") or {})
        res = execute_tool(
            tool, agent="Supervisor", run_id=approval["run_id"],
            step_id=approval.get("step_id") or "mcp",
            approved=True, **args)
        if not res.ok:
            raise RuntimeError(res.error or f"{tool} 执行失败")
        value = res.value if isinstance(res.value, dict) else {"value": res.value}
        return {**value, "tool": tool, "mcp": True,
                "business_ref": value.get("business_ref") or {
                    "type": "mcp_tool_call", "tool": tool,
                    "external_ref": res.external_ref}}

    return agent_approvals.approve_and_execute(
        approval_id, actor, {"decision": "approve"}, executor=_executor)


# ---------------------------------------------------------------- JSON-RPC

def _rpc_result(req_id, result):
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _rpc_error(req_id, code, message):
    return {"jsonrpc": "2.0", "id": req_id,
            "error": {"code": code, "message": message}}


def handle_jsonrpc(req: dict, run_id: str = None) -> dict:
    """MCP JSON-RPC 处理（纯函数）：initialize/tools/list/tools/call/ping。

    run_id 为 server 启动时绑定的运行（stdio 会话级）；tools/call
    参数中的 run_id 优先。commit 调用无 run 绑定时按审批门拒绝。
    """
    if not isinstance(req, dict):
        return _rpc_error(None, -32600, "invalid request")
    method = req.get("method") or ""
    req_id = req.get("id")
    params = req.get("params") or {}
    if method == "initialize":
        return _rpc_result(req_id, {
            "protocolVersion": _PROTOCOL_VERSION,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "commercepilot", "version": "0.2.0"},
            "instructions": "CommercePilot 工具面：read/draft 直执行；"
                            "commit 落待审批（pending_approval），"
                            "批准后执行，MCP 调用不绕过审批门。"})
    if method == "ping":
        return _rpc_result(req_id, {})
    if method == "tools/list":
        return _rpc_result(req_id, {"tools": list_mcp_tools()})
    if method == "tools/call":
        name = params.get("name") or ""
        arguments = params.get("arguments") or {}
        call_run = params.get("run_id") or arguments.pop("run_id", None) or run_id
        out = call_mcp_tool(name, arguments, run_id=call_run)
        is_error = not out.get("ok")
        return _rpc_result(req_id, {
            "content": [{"type": "text",
                         "text": json.dumps(out, ensure_ascii=False,
                                            default=str)}],
            "isError": is_error,
            "structuredContent": out})
    if method.startswith("notifications/"):
        return None
    return _rpc_error(req_id, -32601, f"method not found: {method}")


def serve_stdio(run_id: str = None) -> None:
    """stdio MCP server 主循环（逐行 JSON-RPC）。"""
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except Exception:
            sys.stdout.write(json.dumps(
                _rpc_error(None, -32700, "parse error")) + "\n")
            sys.stdout.flush()
            continue
        resp = handle_jsonrpc(req, run_id=run_id)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False,
                                        default=str) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    serve_stdio(run_id=sys.argv[1] if len(sys.argv) > 1 else None)
