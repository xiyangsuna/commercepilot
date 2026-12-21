"""MCP 工具桥：CommercePilot 工具注册表 → Qoder SDK 进程内 MCP 工具。

模型驱动 Harness（2026-12-18 model-driven-harness）的工具面收口：

- 读/草稿工具（side_effect=read|draft）：经 supervisor 统一工具网关
  （ctx.call_tool：预算预留/参数修复/健壮执行/事件/结果压缩）真实
  执行；结果过证据硬门（source+data_time+content_hash 齐备、非
  needs_key 类未配置结果）才入证据账本，observation 文本带
  evidence_id 与引用格式回喂模型（压缩摘要复用 compress_result）。
- 写工具（side_effect=commit）：永不直接执行。主门在 can_use_tool
  回调——生成审批提案 artifact 并返回 Deny（模型收到「已生成待
  审批」说明后继续其他工作）；handler 内部再做一层兜底（即便
  allowed_tools 配置漂移使 handler 被调用，也只生成提案）。
  提案在循环结束后由 supervisor 既有审批尾巴统一建审批
  （store.create_approval + waiting_approval），批准后经
  _execute_pending_commit 真实执行，时序与规划路径一致。
- update_plan / save_draft 为桥内工具：计划由模型维护并经回调同步
  到 supervisor 计划状态（plan.updated）；生成类正文（客服草稿等）
  经 save_draft 落 artifact 并留痕，发送类动作仍走写审批。

工具名归一：注册表名含点（selection.analyze）→ 模型侧名下划线化
（selection_analyze）；SDK 呈现名 mcp__<server>__<tool>（spike 实测
另有双前缀 mcp__cp__cp__<tool> 的懒加载形态），归一时逐层剥离
mcp__ 前缀与服务器名前缀后查映射表。
"""
from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
import uuid

SERVER_NAME = "cp"
BRIDGE_TOOLS = ("update_plan", "save_draft")
# Qoder CLI 懒加载发现元工具：mcp_list/mcp_get 只读发现（不经
# can_use_tool，但若路由到此必须放行）；mcp_call 是真实调用通道，
# can_use_tool 收到的是 (mcp_call, {toolName, arguments})，必须
# 解包后按内层工具裁决（2026-12-18 验收修复：未解包时内层工具
# 全部被未知工具 Deny，模型侧表现为「可用工具为空」）。
META_DISCOVERY_TOOLS = ("mcp_list", "mcp_get")
META_CALL_TOOL = "mcp_call"
_NEEDS_STATUSES = {"needs_key", "needs_config", "unavailable",
                   "not_configured", "disabled"}


def visible_name(registry_name: str) -> str:
    """注册表工具名 → 模型侧 MCP 工具名（点转下划线）。"""
    return str(registry_name or "").replace(".", "_")


def _args_hash(args) -> str:
    try:
        raw = json.dumps(args or {}, ensure_ascii=False, sort_keys=True,
                         default=str)
    except Exception:
        raw = str(args)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _schema_from_signature(fn) -> dict:
    """无显式 input_schema 时从函数签名推导 JSON schema（薄适配）。"""
    type_map = {str: "string", int: "integer", float: "number",
                bool: "boolean", dict: "object", list: "array"}
    props, required = {}, []
    try:
        sig = inspect.signature(fn)
    except Exception:
        return {"type": "object", "properties": {}, "required": []}
    for name, p in sig.parameters.items():
        if name in ("self", "cls") or p.kind in (
                inspect.Parameter.VAR_POSITIONAL,
                inspect.Parameter.VAR_KEYWORD):
            continue
        ann = p.annotation
        jtype = type_map.get(ann, "string")
        props[name] = {"type": jtype}
        if p.default is inspect.Parameter.empty:
            required.append(name)
    return {"type": "object", "properties": props, "required": required}


def _tool_specs():
    """全部可执行工具规格（与网关同源）：本地+连接器+浏览器+闭环。"""
    from .. import tools_robust
    from .tools_registry import build_robust_specs
    for s in build_robust_specs():
        tools_robust.ROBUST_TOOLS.setdefault(s.name, s)
    try:
        from .. import agent_loops  # noqa: F401  (import 即注册闭环工具)
    except Exception:
        pass
    return dict(tools_robust.ROBUST_TOOLS)


def _data_time_of(value) -> str:
    if isinstance(value, dict):
        for k in ("data_time", "data_as_of", "fetched_at", "as_of",
                  "updated_at"):
            v = value.get(k)
            if v:
                return str(v)
        prov = value.get("provenance")
        if isinstance(prov, dict):
            for k in ("data_time", "fetched_at", "as_of"):
                if prov.get(k):
                    return str(prov[k])
    return ""


def _is_needs_result(value) -> bool:
    return (isinstance(value, dict)
            and str(value.get("status") or "") in _NEEDS_STATUSES)


class ModelToolBridge:
    """单 run 工具桥：持有 supervisor _Ctx，把注册表暴露给模型。

    ctx 需提供 call_tool/add_evidence/create_artifact/emit_event 与
    run_id/plan/authorized_tools（supervisor._Ctx 契约）；step_provider
    返回当前归属步 step_id；plan_sync(steps_state) 把模型计划同步到
    supervisor（步骤 begin/end 与 plan.updated 由 supervisor 负责）。
    """

    def __init__(self, ctx, *, step_provider, plan_sync=None,
                 tool_filter=None, server_name=SERVER_NAME,
                 allow_bridge_tools=True):
        self.ctx = ctx
        self.step_provider = step_provider
        self.plan_sync = plan_sync
        self.server_name = server_name
        # tool_filter=None 不过滤；set() 表示业务工具全禁（意图采样）
        self.tool_filter = (set(tool_filter)
                            if tool_filter is not None else None)
        self.allow_bridge_tools = allow_bridge_tools
        self.proposals: list = []        # 写提案 [{tool,args,artifact_id,...}]
        self.draft_artifacts: list = []
        self.plan_state: list = []       # [{step_id,title,status}]
        self.tool_calls: list = []       # [{tool, ok, evidence_id}]
        self.budget_exhausted = False
        self.control_request = None      # "cancel"|"pause"（网关抛出时置位）
        self._pending_uses: dict = {}    # (name,args_hash) -> [sdk_tool_use_id]
        self._specs = self._collect_specs()
        self._visible_to_registry = {}
        self._registry_to_visible = {}
        for name in self._specs:
            vis = visible_name(name)
            if vis in self._visible_to_registry:
                vis = f"{vis}_{_args_hash(name)[:4]}"
            self._visible_to_registry[vis] = name
            self._registry_to_visible[name] = vis

    # ------------------------------------------------------------ 规格
    def _collect_specs(self) -> dict:
        specs = _tool_specs()
        authorized = set(getattr(self.ctx, "authorized_tools", None)
                         or specs.keys())
        out = {}
        for name, spec in specs.items():
            if name not in authorized:
                continue
            scope = tuple(getattr(spec, "permission_scope", ()) or ())
            if scope and "Supervisor" not in scope:
                continue
            if self.tool_filter is not None and name not in self.tool_filter:
                continue
            out[name] = spec
        return out

    def registry_name(self, model_tool_name: str):
        """模型侧工具名 → 注册表名（剥离 mcp__/服务器前缀后查表）。"""
        name = str(model_tool_name or "").strip()
        for _ in range(4):
            if name.startswith("mcp__"):
                parts = name.split("__", 2)
                name = parts[2] if len(parts) == 3 else name[5:]
                continue
            prefix = f"{self.server_name}__"
            if name.startswith(prefix):
                name = name[len(prefix):]
                continue
            break
        if name in BRIDGE_TOOLS:
            return name
        if name in self._visible_to_registry:
            return self._visible_to_registry[name]
        if name in self._specs:
            return name
        return None

    def is_write_tool(self, registry_name: str) -> bool:
        spec = self._specs.get(registry_name)
        return bool(spec and getattr(spec, "side_effect", "read") == "commit")

    def read_tool_names(self) -> list:
        return [n for n in self._specs if not self.is_write_tool(n)]

    # ------------------------------------------------------------ SDK 面
    def sdk_tools(self) -> list:
        """SdkMcpTool 列表（JSON schema 直构，不依赖 @tool 装饰器）。"""
        from qoder_agent_sdk import SdkMcpTool
        tools = []
        for vis, reg, desc, schema in self._tool_defs():
            if reg == "update_plan":
                handler = self._handle_update_plan
            elif reg == "save_draft":
                handler = self._handle_save_draft
            else:
                handler = self._make_handler(reg)
            tools.append(SdkMcpTool(name=vis, description=desc,
                                    input_schema=schema, handler=handler))
        return tools

    def server_config(self):
        from qoder_agent_sdk import create_sdk_mcp_server
        return create_sdk_mcp_server(self.server_name, "1.0.0",
                                     tools=self.sdk_tools())

    def allowed_tool_names(self) -> list:
        """allowed_tools 建议清单（读/草稿/桥内工具；写工具不放行，
        由 can_use_tool 触发提案门）。SDK 呈现名带 mcp__ 前缀时以
        can_use_tool 兜底裁决，故此处给裸名与前缀名两形态。"""
        names = []
        for n in self.read_tool_names():
            vis = self._registry_to_visible[n]
            names += [vis, f"mcp__{self.server_name}__{vis}"]
        for b in BRIDGE_TOOLS:
            names += [b, f"mcp__{self.server_name}__{b}"]
        return names

    # ------------------------------------------------------------ 权限门
    def unwrap_meta_call(self, tool_name, tool_input):
        """元工具解包：返回 (registry_name|None, 有效参数, 是否发现类)。

        mcp_list/mcp_get 为只读发现（registry=None, discovery=True）；
        mcp_call 解包 toolName/arguments 后按内层工具裁决；直达名
        （mcp__cp__x / 裸名）原样归一。
        """
        name = str(tool_name or "").strip()
        args = dict(tool_input or {})
        if name in META_DISCOVERY_TOOLS:
            return None, args, True
        if name == META_CALL_TOOL:
            inner = str(args.get("toolName") or args.get("tool_name")
                        or args.get("name") or "")
            inner_args = args.get("arguments")
            if not isinstance(inner_args, dict):
                inner_args = args.get("args") \
                    if isinstance(args.get("args"), dict) else {}
            return self.registry_name(inner), dict(inner_args), False
        return self.registry_name(name), args, False

    async def can_use_tool(self, tool_name, tool_input, context):
        """第二道门：发现元工具与读/草稿放行；写工具生成提案并
        Deny；未知 Deny。mcp_call 先解包内层工具再裁决。"""
        from qoder_agent_sdk import PermissionResultAllow, PermissionResultDeny
        reg, args, discovery = self.unwrap_meta_call(tool_name, tool_input)
        if discovery:
            return PermissionResultAllow(behavior="allow")
        if reg is None:
            return PermissionResultDeny(
                behavior="deny",
                message=(f"工具 {tool_name} 不在 CommercePilot 授权"
                         "工具集内，已拒绝。请只使用已提供的工具。"),
                interrupt=False)
        if reg in BRIDGE_TOOLS and not self.allow_bridge_tools:
            return PermissionResultDeny(
                behavior="deny",
                message=("本阶段禁止调用工具（包括 update_plan/"
                         "save_draft 与业务工具），请直接输出结论。"),
                interrupt=False)
        if reg in BRIDGE_TOOLS or not self.is_write_tool(reg):
            return PermissionResultAllow(behavior="allow")
        proposal = await self._propose_write_async(reg, args)
        return PermissionResultDeny(
            behavior="deny",
            message=(f"写动作 {reg} 已生成待人工审批提案"
                     f"（{proposal['proposal_id']}），批准后才执行，"
                     "本次未执行。请继续完成其他工作，并在最终结论"
                     "中说明该待审批事项。"),
            interrupt=False)

    async def _propose_write_async(self, tool, args):
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, self.propose_write,
                                          tool, args)

    def propose_write(self, tool, args) -> dict:
        """生成写提案 artifact 并登记（同步；审批建单在循环收尾统一做）。

        同 (tool,args) 重复提案去重：can_use_tool 与 handler/executor
        双通道命中时只生成一份提案。
        """
        args = dict(args or {})
        key = (tool, _args_hash(args))
        for existing in self.proposals:
            if (existing.get("tool"), _args_hash(existing.get("args"))) == key:
                return existing
        proposal_id = f"prop_{uuid.uuid4().hex[:12]}"
        step_id = self.step_provider()
        evidence_ids = [e.get("id") for e in
                        getattr(self.ctx, "evidence_local", [])
                        if e.get("id") and not e.get("is_demo")]
        art = {}
        try:
            art = self.ctx.create_artifact(
                step_id, "write_proposal",
                {"proposal_id": proposal_id, "tool": tool, "args": args,
                 "proposed_by": "model",
                 "note": "模型提出的写动作：待人工审批，批准后执行"},
                evidence_ids) or {}
        except Exception:
            art = {}
        proposal = {"proposal_id": proposal_id, "tool": tool,
                    "args": args, "step_id": step_id,
                    "artifact_id": art.get("id") or art.get("artifact_id")}
        self.proposals.append(proposal)
        try:
            self.ctx.emit_event("tool.write_proposed", {
                "tool": tool, "proposal_id": proposal_id,
                "artifact_id": proposal["artifact_id"],
                "status": "awaiting_approval",
                "human_summary": f"已生成 {tool} 的待审批提案，"
                                 "批准后才执行",
                "decider_source": "model"}, step_id=step_id)
        except Exception:
            pass
        return proposal

    # ------------------------------------------------------------ 工具执行
    def register_tool_use(self, sdk_tool_use_id, registry_name, args):
        """mapper 在 AssistantMessage 到达时登记，供 handler 关联 id。"""
        key = (registry_name, _args_hash(args))
        self._pending_uses.setdefault(key, []).append(sdk_tool_use_id)

    async def _match_tool_use_id(self, registry_name, args):
        key = (registry_name, _args_hash(args))
        for _ in range(20):
            bucket = self._pending_uses.get(key)
            if bucket:
                return bucket.pop(0)
            await asyncio.sleep(0.1)
        return None

    def _make_handler(self, registry_name):
        async def handler(args):
            args = dict(args or {})
            sdk_id = None
            if not self.is_write_tool(registry_name):
                sdk_id = await self._match_tool_use_id(registry_name, args)
            loop = asyncio.get_running_loop()
            obs, is_error = await loop.run_in_executor(
                None, self.execute_tool_call, registry_name, args, sdk_id)
            return self._mcp_text(obs, is_error=is_error)
        return handler

    # ------------------------------------------------- 统一工具执行器
    def execute_tool_call(self, registry_name, args, call_id=None):
        """统一工具执行入口（所有 provider 适配层共用，同步）。

        返回 (observation_text, is_error)。读工具真实执行并过证据硬门；
        写工具只生成待审批提案；桥内工具维护计划/草稿。Qoder MCP
        handler 与网关适配器的 function-calling/JSON 协议都走这里，
        保证证据与审批语义跨 provider 一致。
        """
        args = dict(args or {})
        if registry_name in BRIDGE_TOOLS and not self.allow_bridge_tools:
            return ("[工具结果] 本阶段禁止调用工具，请直接输出结论。",
                    True)
        if registry_name == "update_plan":
            return self._update_plan_sync(args)
        if registry_name == "save_draft":
            return self._save_draft_call(args)
        if registry_name not in self._specs:
            return (f"[工具结果] 工具 {registry_name} 不在授权工具集内，"
                    "已拒绝。请只使用已提供的工具。", True)
        if self.is_write_tool(registry_name):
            proposal = self.propose_write(registry_name, args)
            return (f"[写动作提案] {registry_name} 已生成待人工审批提案"
                    f"（{proposal['proposal_id']}），批准后才执行，"
                    "本次未执行。请继续其他工作并在结论中说明。", False)
        return self._execute_read(registry_name, args, call_id)

    def _update_plan_sync(self, args):
        steps = []
        for i, s in enumerate(args.get("steps") or [], start=1):
            if not isinstance(s, dict):
                continue
            title = str(s.get("title") or f"步骤{i}")[:120]
            status = str(s.get("status") or "pending")
            if status not in ("pending", "in_progress", "completed"):
                status = "pending"
            steps.append({"step_id": str(s.get("step_id") or f"m{i}"),
                          "title": title, "status": status})
        if not steps:
            return ("[计划] steps 为空，计划未更新。请给出至少一步。", True)
        self.plan_state = steps
        if self.plan_sync is not None:
            self.plan_sync(list(steps))
        done = sum(1 for s in steps if s["status"] == "completed")
        doing = sum(1 for s in steps if s["status"] == "in_progress")
        return (f"[计划] 已更新：共 {len(steps)} 步，完成 {done}，"
                f"进行中 {doing}。请按计划推进，调工具前先一句话说明"
                "意图与判断依据。", False)

    def _save_draft_call(self, args):
        kind = str(args.get("kind") or "draft")[:64]
        content = str(args.get("content") or "")
        if not content.strip():
            return ("[草稿] content 为空，未落库。", True)
        art = self._save_draft_sync(kind, args)
        art_id = (art or {}).get("id") or (art or {}).get("artifact_id")
        return (f"[草稿] 已落库：kind={kind}，artifact_id={art_id}。"
                "草稿未对外发送；如需发送/上架，请调用对应写工具"
                "生成审批提案。", False)

    # ------------------------------------------------- 工具定义导出
    def _tool_defs(self) -> list:
        """(visible_name, registry_name, description, input_schema) 列表。"""
        return _defs_for_specs(self._specs, self._registry_to_visible)

    def openai_tool_defs(self) -> list:
        """OpenAI function-calling 工具定义（网关适配器用）。"""
        return [{"type": "function", "function": {
            "name": vis, "description": desc, "parameters": schema}}
            for vis, _reg, desc, schema in self._tool_defs()]

    def tool_catalog_text(self) -> str:
        """prompt_json 协议的工具目录文本（无原生工具调用时注入）。"""
        lines = []
        for vis, _reg, desc, schema in self._tool_defs():
            props = ", ".join((schema.get("properties") or {}).keys())
            lines.append(f"- {vis}({props})：{desc[:120]}")
        return "\n".join(lines)

    @staticmethod
    def _mcp_text(text, is_error=False):
        return {"content": [{"type": "text", "text": str(text)}],
                "is_error": bool(is_error)}

    def _execute_read(self, tool, args, sdk_tool_use_id):
        """同步执行读/草稿工具：网关执行 → 证据硬门 → observation。"""
        from ..agent_dto import content_hash_of
        step_id = self.step_provider()
        try:
            res = self.ctx.call_tool(
                step_id, tool, args, agent="Supervisor",
                external_tool_call_id=sdk_tool_use_id)
        except Exception as e:
            name = type(e).__name__
            if name == "_BudgetExceeded":
                self.budget_exhausted = True
                return (f"[工具结果] {tool} 未执行：本轮工具/预算额度"
                        "已耗尽。请基于已有证据收尾并说明缺口。", True)
            if name in ("_CancelRequested", "_PauseRequested"):
                self.control_request = ("cancel" if "Cancel" in name
                                        else "pause")
                return (f"[工具结果] {tool} 被运行控制中断。", True)
            return (f"[工具结果] {tool} 执行异常：{name}: "
                    f"{str(e)[:160]}。请换工具或换参数继续。", True)
        if res is None or not getattr(res, "ok", False):
            err = getattr(res, "error", "") or "执行失败"
            kind = getattr(res, "error_kind", "") or ""
            sugg = getattr(res, "suggested_action", "") or ""
            fallbacks = list(getattr(res, "fallback_tools", ()) or ())
            self.tool_calls.append({"tool": tool, "ok": False,
                                    "evidence_id": None})
            return (f"[工具结果] {tool} 失败：{str(err)[:240]}"
                    f"（error_kind={kind or 'unknown'}"
                    f"{'；建议：' + sugg if sugg else ''}"
                    f"{'；备选工具：' + '、'.join(fallbacks) if fallbacks else ''}）。"
                    "未产出证据，请换工具/换参数/换数据源继续，"
                    "或在结论中说明缺口。", True)
        value = res.value
        if _is_needs_result(value):
            self.tool_calls.append({"tool": tool, "ok": True,
                                    "evidence_id": None})
            msg = ""
            if isinstance(value, dict):
                msg = str(value.get("message") or value.get("hint")
                          or value.get("status") or "")
            return (f"[工具结果] {tool} 数据源未就绪（{msg[:160]}），"
                    "未产出可用证据。请改用其他数据源/工具，"
                    "或在结论中说明该缺口需商家补配置。", True)
        if value is None or value == {} or value == [] or value == "":
            self.tool_calls.append({"tool": tool, "ok": True,
                                    "evidence_id": None})
            return (f"[工具结果] {tool} 执行成功但无可用数据返回，"
                    "未入证据。请换查询条件或其他工具继续。", True)
        # 证据硬门：source+data_time+content_hash 齐备才入账
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc).isoformat()
        data_time = _data_time_of(value) or now
        chash = content_hash_of(value)
        scope = getattr(self.ctx.plan, "scope", None) or {}
        is_demo = bool(isinstance(value, dict) and value.get("is_demo"))
        ev = {"source": tool, "domain": scope.get("domain", ""),
              "resource_ref": f"model_loop:{tool}",
              "fetched_at": now, "data_time": data_time,
              "content_hash": chash, "is_demo": is_demo,
              "quality_scope": ("模型驱动取证（演示数据，不支撑结论）"
                                if is_demo else "模型驱动取证（只读工具）"),
              "summary": str(value)[:200],
              "payload": value if isinstance(value, (dict, list))
              else {"value": value}}
        ev_id = ""
        try:
            ev_id = self.ctx.add_evidence(step_id, ev)
        except Exception:
            ev_id = ""
        if not ev_id:
            self.tool_calls.append({"tool": tool, "ok": True,
                                    "evidence_id": None})
            return (f"[工具结果] {tool} 已执行，但结果未通过证据入账"
                    "（source/data_time/content_hash 硬门），不可作为"
                    "结论依据。请换工具取证。", True)
        summary = ""
        try:
            from ..agent_tool_routing import compress_result
            comp = compress_result(tool, value,
                                   run_id=self.ctx.run_id,
                                   evidence_id=ev_id)
            summary = str(comp.get("summary") or "")
        except Exception:
            summary = ""
        if not summary:
            summary = json.dumps(value, ensure_ascii=False,
                                 default=str)[:1200]
        self.tool_calls.append({"tool": tool, "ok": True,
                                "evidence_id": ev_id})
        return (f"[工具结果] {tool} 成功。证据已入账："
                f"evidence_id={ev_id}，source={tool}，"
                f"data_time={data_time}，content_hash={chash[:16]}。"
                f"\n摘要：{summary[:1600]}"
                f"\n引用方式：在最终结论中以 [{ev_id}] 引用本条证据；"
                "数字与判断必须能溯源到已入账证据。", False)

    # ------------------------------------------------------------ 桥内工具
    async def _handle_update_plan(self, args):
        loop = asyncio.get_running_loop()
        obs, is_error = await loop.run_in_executor(
            None, self.execute_tool_call, "update_plan", dict(args or {}))
        return self._mcp_text(obs, is_error=is_error)

    async def _handle_save_draft(self, args):
        loop = asyncio.get_running_loop()
        obs, is_error = await loop.run_in_executor(
            None, self.execute_tool_call, "save_draft", dict(args or {}))
        return self._mcp_text(obs, is_error=is_error)

    def _save_draft_sync(self, kind, args):
        step_id = self.step_provider()
        evidence_ids = [e.get("id") for e in
                        getattr(self.ctx, "evidence_local", [])
                        if e.get("id") and not e.get("is_demo")]
        art = self.ctx.create_artifact(
            step_id, kind,
            {"title": str(args.get("title") or kind),
             "content": str(args.get("content") or ""),
             "draft_text": str(args.get("content") or ""),
             "based_on_evidence_ids": evidence_ids,
             "generated_by": "model",
             "note": "模型生成草稿：未对外发送/未上架，"
                     "发送类动作须经写审批"},
            evidence_ids)
        self.draft_artifacts.append(art)
        return art


# ---------------------------------------------------------------- 槽位目录
def _defs_for_specs(specs, registry_to_visible) -> list:
    """(visible, registry, description, schema)：业务工具 + 桥内工具。"""
    out = []
    for name, spec in sorted(specs.items()):
        schema = getattr(spec, "input_schema", None) or \
            _schema_from_signature(spec.fn)
        desc = str(getattr(spec, "description", "") or name)
        if getattr(spec, "side_effect", "read") == "commit":
            desc += ("【写动作：调用只生成待人工审批的提案，批准后"
                     "才真实执行；不会立即生效】")
        out.append((registry_to_visible[name], name, desc, schema))
    out.append(("update_plan", "update_plan",
                "维护你的执行计划清单：给出全部步骤及状态"
                "（pending/in_progress/completed）。开始执行前先建"
                "计划，每完成一步更新状态。",
                {"type": "object", "properties": {
                    "steps": {"type": "array", "items": {
                        "type": "object", "properties": {
                            "step_id": {"type": "string"},
                            "title": {"type": "string"},
                            "status": {"type": "string", "enum": [
                                "pending", "in_progress",
                                "completed"]}},
                        "required": ["title"]}},
                    "note": {"type": "string"}},
                 "required": ["steps"]}))
    out.append(("save_draft", "save_draft",
                "把生成的草稿正文落库为产物（如客服回复草稿、上架"
                "物料文案、报告草稿）。草稿不会对外发送；需要发送/"
                "上架时再调用对应写工具走审批。",
                {"type": "object", "properties": {
                    "kind": {"type": "string",
                             "description": "草稿类型，如 "
                                            "support_draft/"
                                            "listing_draft/"
                                            "report_draft"},
                    "title": {"type": "string"},
                    "content": {"type": "string",
                                "description": "草稿正文全文"}},
                 "required": ["kind", "content"]}))
    return out


def catalog_specs() -> dict:
    """槽位目录规格：Supervisor 作用域内全部工具（与 run 无关）。

    温池槽位在连接时即注册 MCP 服务器（SDK 运行期 set_mcp_servers
    在本 CLI 组合下静默无操作，2026-12-18 实测 added=[]），目录
    必须与单 run 授权无关地先行注册；单 run 授权由借出桥在
    can_use_tool / execute_tool_call 两道门内裁决。
    """
    out = {}
    for name, spec in _tool_specs().items():
        scope = tuple(getattr(spec, "permission_scope", ()) or ())
        if scope and "Supervisor" not in scope:
            continue
        out[name] = spec
    return out


def catalog_tool_defs() -> list:
    specs = catalog_specs()
    visible_to_registry, registry_to_visible = {}, {}
    for name in specs:
        vis = visible_name(name)
        if vis in visible_to_registry:
            vis = f"{vis}_{_args_hash(name)[:4]}"
        visible_to_registry[vis] = name
        registry_to_visible[name] = vis
    return _defs_for_specs(specs, registry_to_visible)


def slot_tool_handlers(holder) -> dict:
    """槽位 handler 表：调用时委托给 holder 当前绑定的单 run 桥。"""
    handlers = {}
    for _vis, reg, _desc, _schema in catalog_tool_defs():
        def _make(registry_name=reg):
            async def handler(args):
                bridge = holder.get("bridge")
                if bridge is None:
                    return ModelToolBridge._mcp_text(
                        "[工具结果] 会话未绑定运行，工具不可用。",
                        is_error=True)
                return await bridge._make_handler(registry_name)(
                    dict(args or {}))
            return handler
        handlers[reg] = _make()
    return handlers


def build_slot_server_config(holder, server_name=SERVER_NAME):
    """温池槽位 MCP 服务器配置（连接时经 options.mcp_servers 注册）。"""
    from qoder_agent_sdk import SdkMcpTool, create_sdk_mcp_server
    handlers = slot_tool_handlers(holder)
    tools = [SdkMcpTool(name=vis, description=desc,
                        input_schema=schema, handler=handlers[reg])
             for vis, reg, desc, schema in catalog_tool_defs()]
    return create_sdk_mcp_server(server_name, "1.0.0", tools=tools)
