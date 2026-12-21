"""统一模型路由层（Harness 段3 追加需求：模型可自选、多平台接入）。

主循环只依赖统一采样事件接口，不写死任何 provider：

- 采样事件（sink 回调）：turn_start / text_delta / tool_args（累积
  全文）/ tool_call / turn_end / sample_end / status。supervisor 的
  sink 把事件映射为既有运行事件（message.delta、tool.progress、
  plan.round、reasoning.*），phase 划分在 sink 内完成，跨 provider
  事件结构一致。
- 工具执行统一走 mcp_tool_bridge.execute_tool_call：读工具真实执行
  并过证据硬门，写工具只生成待审批提案。provider 差异只在适配层：
  Qoder SDK 走进程内 MCP 桥；OpenAI 兼容 provider 走 function
  calling；无原生工具能力的 provider 走 JSON 工具协议（prompt_json）
  并标注。
- 能力矩阵三档：stream_full（token 级文本+工具参数增量）/
  stream_text（仅文本增量，工具调用轮末解析）/ staged（非流式，
  分阶段状态+整段文本，不伪造 token delta）。
- 模型选择：角色路由（planner/executor_decider/reflection/
  conclusion）→ 全局默认 → 场景 default 路由 → 既有 env 链；
  存储复用 model_providers store。未配置平台 needs_config 诚实呈现。
"""
from __future__ import annotations

import json
import os
import time

from . import model_providers as mp
from .qoder_sdk_runner import (ModelLoopBudget, ModelLoopControl,
                               ModelLoopTimeout, QoderSDKUnavailable)

__all__ = ["ROLES", "capability_for", "resolve_selection",
           "list_model_options", "make_adapter", "QoderSdkAdapter",
           "GatewayAdapter", "ModelLoopBudget", "ModelLoopControl",
           "ModelLoopTimeout", "ModelLoopUnavailable"]

ROLES = mp.ROLE_IDS

STREAM_FULL = "stream_full"
STREAM_TEXT = "stream_text"
STAGED = "staged"


class ModelLoopUnavailable(Exception):
    """所选模型在产出任何事件前不可用（供回退规划路径）。"""


# ---------------------------------------------------------------- 能力矩阵

def _preset_model_flags(provider: str, model: str):
    preset = mp.PRESET_BY_ID.get(provider) or {}
    for m in preset.get("models") or []:
        if m.get("id") == model:
            return bool(m.get("tools", True)), bool(m.get("streaming", True))
    # 未登记模型：按协议默认（OpenAI/Anthropic/Gemini 兼容面均支持
    # 原生工具与流式；其余保守按有工具无流式）
    protocol = preset.get("protocol") or ""
    if protocol in ("openai", "anthropic", "gemini", "azure", "bedrock",
                    "vertex"):
        return True, True
    return True, False


def capability_for(provider: str, model: str, sdk_available=None) -> dict:
    """能力矩阵：返回 {stream_mode, tool_protocol, transport}。

    transport=qoder_sdk 时走官方 SDK 长会话（MCP 桥）；
    transport=gateway 时走 LiteLLM/httpx 网关（function calling 或
    JSON 协议）。qoder 在 SDK 不可用时降为 staged+prompt_json（CLI
    既有 JSON 工具协议），不伪装流式。
    """
    if provider == "qoder":
        if sdk_available is None:
            from .qoder_sdk_runner import sdk_status
            sdk_available = bool(sdk_status().get("available"))
        if sdk_available:
            return {"stream_mode": STREAM_FULL, "tool_protocol": "mcp",
                    "transport": "qoder_sdk"}
        return {"stream_mode": STAGED, "tool_protocol": "prompt_json",
                "transport": "gateway"}
    if provider == "claude_code":
        return {"stream_mode": STAGED, "tool_protocol": "prompt_json",
                "transport": "gateway"}
    if provider == "muse_bridge":
        return {"stream_mode": STAGED, "tool_protocol": "function_calling",
                "transport": "gateway"}
    tools, streaming = _preset_model_flags(provider, model)
    if streaming and tools:
        return {"stream_mode": STREAM_FULL,
                "tool_protocol": "function_calling", "transport": "gateway"}
    if streaming:
        return {"stream_mode": STREAM_TEXT,
                "tool_protocol": "prompt_json", "transport": "gateway"}
    return {"stream_mode": STAGED,
            "tool_protocol": "function_calling" if tools else "prompt_json",
            "transport": "gateway"}


# ---------------------------------------------------------------- 选择解析

def resolve_selection(role: str = "executor_decider") -> dict:
    """解析某角色的生效模型选择（主循环默认 executor_decider）。

    返回 {provider, model, model_label, configured, needs_config,
    runnable, reason, source, stream_mode, tool_protocol, transport,
    route}。runnable=False 时 reason 说明（未配置/无模型），调用方据
    此回退 plan_fallback 并明示，绝不静默换模型。
    """
    route = None
    source = "env"
    try:
        route = mp.resolve_role_route(role)
    except Exception:
        route = None
    if route is not None:
        provider = route.get("provider") or ""
        model = route.get("model") or ""
        configured = bool(route.get("configured"))
        source = route.get("selection_source") or "role"
    else:
        from ..config import llm_config
        cfg = llm_config()
        provider = getattr(cfg, "provider", "") or ""
        model = getattr(cfg, "model", "") or ""
        configured = bool(getattr(cfg, "enabled", False))
        route = {"provider": provider, "model": model,
                 "configured": configured}
    cap = capability_for(provider, model) if provider else {
        "stream_mode": STAGED, "tool_protocol": "none", "transport": ""}
    runnable = bool(provider and configured)
    reason = ""
    if provider == "qoder":
        # PAT 定版：SDK 与 CLI 回退均走 PAT 无头鉴权，缺 PAT 即
        # needs_config（不假设交互式登录态）
        from .qoder_sdk_runner import sdk_status
        pat_ok = bool(sdk_status().get("pat_configured"))
        if not pat_ok:
            configured = False
            runnable = False
            reason = ("未配置 PAT（QODER_PERSONAL_ACCESS_TOKEN）："
                      "在模型配置页填写 PAT 或设置环境变量后可启用")
    if not provider:
        reason = "未配置任何模型（模型配置页选择平台并填 key 后可启用模型驱动循环）"
    elif not configured and not reason:
        reason = f"所选模型 {provider}/{model} 未完成配置（缺 key/登录态），需先在模型配置页补齐"
    return {"provider": provider, "model": model,
            "model_label": f"{provider}/{model}" if provider else "",
            "configured": configured,
            "needs_config": bool(provider and not configured),
            "runnable": runnable, "reason": reason, "source": source,
            "role": role, "route": route, **cap}


def list_model_options() -> dict:
    """可选模型清单（GET 选择 API）：含流式档位与 needs_config。"""
    from .qoder_sdk_runner import sdk_status
    sdk = sdk_status()
    store = mp.load_store()
    providers = []
    for preset in mp.PRESETS:
        pid = preset["id"]
        status = mp.provider_status(pid, store)
        models = []
        for m in preset.get("models") or []:
            cap = capability_for(pid, m["id"],
                                 sdk_available=bool(sdk.get("available")))
            models.append({"id": m["id"], "label": m.get("label") or m["id"],
                           "note": m.get("note") or "",
                           "stream_mode": cap["stream_mode"],
                           "tool_protocol": cap["tool_protocol"],
                           "transport": cap["transport"]})
        providers.append({
            "provider": pid, "name": preset.get("name") or pid,
            "category": preset.get("category") or "",
            "needs_key": bool(preset.get("needs_key")),
            "configured": bool(status.get("configured")),
            "needs_config": not bool(status.get("configured")),
            "key_source": status.get("key_source") or "none",
            "key_masked": status.get("key_masked") or "",
            "current_model": status.get("model") or "",
            "models": models})
    roles = {}
    for role in ["default"] + list(ROLES):
        sel = resolve_selection("executor_decider" if role == "default"
                                else role)
        roles[role] = {"provider": sel["provider"], "model": sel["model"],
                       "model_label": sel["model_label"],
                       "configured": sel["configured"],
                       "needs_config": sel["needs_config"],
                       "stream_mode": sel["stream_mode"],
                       "tool_protocol": sel["tool_protocol"],
                       "source": sel["source"]}
    return {"providers": providers, "roles": roles,
            "role_routes": mp.get_role_routes(),
            "qoder_sdk": {"available": bool(sdk.get("available")),
                          "reason": sdk.get("reason") or ""},
            "stream_modes": {
                STREAM_FULL: "token 级文本+工具参数增量",
                STREAM_TEXT: "仅文本增量，工具调用轮末解析",
                STAGED: "非流式：分阶段状态+整段文本（不伪造 delta）"}}


# ---------------------------------------------------------------- 适配器

def make_adapter(selection: dict, *, client=None):
    """按选择构造适配器；client 注入供网关测试替身。"""
    if selection.get("transport") == "qoder_sdk":
        return QoderSdkAdapter(selection)
    return GatewayAdapter(selection, client=client)


class QoderSdkAdapter:
    """Qoder 官方 SDK 适配器：长会话+MCP 桥（工具在会话内执行）。"""

    def __init__(self, selection: dict):
        self.selection = selection

    def run(self, *, system_prompt, prompt, bridge, sink, control_check,
            on_usage=None, max_turns=64, idle_timeout_s=180.0,
            client_factory=None, session=None):
        from .qoder_sdk_runner import run_model_session
        credits_box = {}

        def _on_credits(credits, usage):
            credits_box["credits"] = credits
            credits_box["usage"] = usage
            if on_usage is not None:
                on_usage({"credits": credits, **(usage or {})})

        try:
            if session is not None:
                # 与意图首轮共用同一借出会话（禁止二次冷连接）
                result = session.run_query(
                    bridge=bridge, prompt=prompt, sink=sink,
                    check_control=control_check,
                    on_credits=_on_credits, max_turns=max_turns,
                    idle_timeout_s=idle_timeout_s)
            else:
                result = run_model_session(
                    bridge=bridge, prompt=prompt, sink=sink,
                    check_control=control_check,
                    on_credits=_on_credits, max_turns=max_turns,
                    idle_timeout_s=idle_timeout_s,
                    client_factory=client_factory)
        except QoderSDKUnavailable as e:
            raise ModelLoopUnavailable(str(e)) from e
        return {"final_text": (result or {}).get("final_text") or "",
                "usage": credits_box.get("usage") or {},
                "credits": credits_box.get("credits") or 0.0}


_PROMPT_JSON_INSTRUCTION = (
    "\n\n【工具调用协议（JSON）】需要调用工具时，只输出一个 JSON 对象："
    "{\"tool_calls\":[{\"name\":\"工具名\",\"arguments\":{...}}]}，"
    "不要输出其他文字；工具结果会以观察消息返回。不需要工具时直接"
    "输出最终结论正文。可用工具：\n")


class GatewayAdapter:
    """LiteLLM 网关适配器：function calling / JSON 协议 / staged。

    轮次循环：采样（流式或整段）→ sink 事件 → 工具经 bridge 统一
    执行器执行 → 观察回喂 → 下一轮；无工具调用即终局。
    """

    def __init__(self, selection: dict, client=None):
        self.selection = selection
        self._client = client

    def _get_client(self):
        if self._client is not None:
            return self._client
        from .llm_client import LLMClient
        sel = self.selection
        if sel.get("source") == "env":
            self._client = LLMClient()
            return self._client
        route = sel.get("route") or {}
        from ..config import LLMConfig
        cfg = LLMConfig(
            provider=sel["provider"], base_url=route.get("base_url") or "",
            api_key=route.get("api_key") or "", model=sel["model"],
            litellm_model=route.get("litellm_model")
            or mp.litellm_model_for(sel["provider"], sel["model"]),
            fallbacks=[])
        self._client = LLMClient(config=cfg)
        return self._client

    def run(self, *, system_prompt, prompt, bridge, sink, control_check,
            on_usage=None, max_turns=64, idle_timeout_s=180.0,
            client_factory=None):
        client = self._get_client()
        sel = self.selection
        protocol = sel.get("tool_protocol") or "function_calling"
        stream_mode = sel.get("stream_mode") or STAGED
        # qoder CLI 的 JSON 协议翻译在 LLMClient 内部完成（tools 透传）
        native_tools = bridge.openai_tool_defs()
        use_native = protocol == "function_calling" or \
            sel.get("provider") == "qoder"
        sys_text = system_prompt
        if not use_native:
            sys_text = system_prompt + _PROMPT_JSON_INSTRUCTION + \
                bridge.tool_catalog_text()
        messages = [{"role": "system", "content": sys_text},
                    {"role": "user", "content": prompt}]
        tools_param = native_tools if use_native else None
        emitted = {"any": False}
        final_text = ""
        turn = 0
        while True:
            turn += 1
            if turn > max_turns:
                raise ModelLoopBudget(
                    f"模型采样轮次超过上限 {max_turns}，降级收尾")
            self._check_control(control_check)
            sink.turn_start(turn)
            try:
                if stream_mode == STAGED:
                    text, calls = self._sample_staged(
                        client, messages, tools_param, sink, use_native)
                else:
                    text, calls = self._sample_stream(
                        client, messages, tools_param, sink, bridge,
                        control_check, idle_timeout_s, use_native)
            except ModelLoopControl:
                raise
            except Exception as e:
                if not emitted["any"] and turn == 1:
                    raise ModelLoopUnavailable(
                        f"模型 {sel.get('model_label')} 调用不可用："
                        f"{type(e).__name__}: {str(e)[:200]}") from e
                raise ModelLoopTimeout(
                    f"模型调用中途中断：{type(e).__name__}: "
                    f"{str(e)[:200]}") from e
            emitted["any"] = True
            if not calls:
                final_text = text
                sink.turn_end(turn, [], None)
                sink.sample_end(final_text, "stop",
                                dict(getattr(client, "usage", {}) or {}))
                break
            # 工具轮：sink 已收到 tool_args；逐个登记并执行
            call_records = []
            for call in calls:
                reg = bridge.registry_name(call["name"]) or call["name"]
                sink.tool_call(call["id"], reg, call.get("arguments") or {})
                call_records.append({"id": call["id"], "name": reg,
                                     "arguments": call.get("arguments")
                                     or {}})
            commentary = self._commentary_of(text, use_native)
            sink.turn_end(turn, call_records, commentary)
            observations = []
            for rec in call_records:
                self._check_control(control_check)
                if getattr(bridge, "budget_exhausted", False):
                    raise ModelLoopBudget("工具/预算额度已耗尽，降级收尾")
                obs, _is_err = bridge.execute_tool_call(
                    rec["name"], rec["arguments"], rec["id"])
                if getattr(bridge, "control_request", None):
                    raise ModelLoopControl(bridge.control_request)
                observations.append((rec, obs))
            if use_native:
                messages.append({
                    "role": "assistant", "content": text or "",
                    "tool_calls": [
                        {"id": r["id"], "type": "function",
                         "function": {
                             "name": self._visible_name(bridge, r["name"]),
                             "arguments": json.dumps(
                                 r["arguments"], ensure_ascii=False)}}
                        for r in call_records]})
                for rec, obs in observations:
                    messages.append({"role": "tool",
                                     "tool_call_id": rec["id"],
                                     "content": obs})
            else:
                joined = "\n\n".join(
                    f"【工具观察 {r['name']}】\n{obs}"
                    for r, obs in observations)
                messages.append({"role": "assistant", "content": text})
                messages.append({"role": "user", "content":
                                 joined + "\n\n请基于观察继续：需要更多"
                                 "证据就继续调用工具，否则输出最终结论。"})
        usage = dict(getattr(client, "usage", {}) or {})
        su = getattr(self, "_stream_usage", {}) or {}
        if su and not usage.get("prompt_tokens"):
            usage.update(su)
            try:
                cny = client.config.cost_cny(su.get("prompt_tokens", 0),
                                             su.get("completion_tokens", 0))
                usage["cost_cny"] = round(float(cny), 6)
            except Exception:
                pass
        if on_usage is not None:
            on_usage(usage)
        return {"final_text": final_text, "usage": usage,
                "credits": round(float(usage.get("cost_cny") or 0) * 100, 2)}

    # ------------------------------------------------------------ 采样
    def _sample_stream(self, client, messages, tools_param, sink, bridge,
                       control_check, idle_timeout_s, use_native):
        full_text = ""
        acc = {}
        last_chunk_ts = time.time()
        self._stream_usage = {}
        for chunk in client._iter_stream_chunks(messages, tools_param, None):
            self._check_control(control_check)
            now = time.time()
            if now - last_chunk_ts > idle_timeout_s:
                raise ModelLoopTimeout(
                    f"模型采样空闲超过 {int(idle_timeout_s)}s，降级收尾")
            last_chunk_ts = now
            text, tc_parts, _fr, usage_part = \
                client._stream_chunk_parts(chunk)
            if usage_part:
                if hasattr(usage_part, "model_dump"):
                    usage_part = usage_part.model_dump()
                if isinstance(usage_part, dict):
                    self._stream_usage = {
                        "prompt_tokens": int(
                            usage_part.get("prompt_tokens") or 0),
                        "completion_tokens": int(
                            usage_part.get("completion_tokens") or 0)}
            if text:
                full_text += text
                sink.text_delta(text)
            for part in tc_parts or []:
                idx = part.get("index", 0)
                slot = acc.setdefault(idx, {"id": "", "name": "",
                                            "arguments": ""})
                if part.get("id"):
                    slot["id"] = part["id"]
                fn = part.get("function") or {}
                first = not slot["name"] and bool(fn.get("name"))
                if fn.get("name"):
                    slot["name"] += fn["name"]
                if fn.get("arguments"):
                    slot["arguments"] += fn["arguments"]
                call_id = slot["id"] or f"call-{idx}"
                reg = bridge.registry_name(slot["name"]) or slot["name"]
                if first:
                    # 本轮已有工具调用：先把已缓冲文本定版为 commentary
                    sink.flush_text(False)
                    sink.tool_args(call_id, reg, "")
                if fn.get("arguments"):
                    sink.tool_args(call_id, reg, slot["arguments"])
        calls = []
        for idx in sorted(acc):
            slot = acc[idx]
            try:
                args = json.loads(slot["arguments"]) \
                    if slot["arguments"] else {}
            except Exception:
                args = {}
            calls.append({"id": slot["id"] or f"call-{idx}",
                          "name": slot["name"], "arguments": args})
        if not use_native and not calls:
            calls = self._parse_json_calls(full_text)
        return full_text, calls

    def _sample_staged(self, client, messages, tools_param, sink,
                       use_native):
        sink.status("sampling", "模型采样中（非流式）")
        out = client.chat(messages, tools=tools_param)
        text = str((out or {}).get("content") or "")
        calls = []
        for tc in (out or {}).get("tool_calls") or []:
            calls.append({"id": tc.get("id") or f"call-{len(calls)}",
                          "name": tc.get("name") or "",
                          "arguments": tc.get("arguments") or {}})
        if not use_native and not calls:
            calls = self._parse_json_calls(text)
        if text:
            sink.text_delta(text)
        sink.status("sampled", "模型采样完成")
        return text, calls

    # ------------------------------------------------------------ 工具
    @staticmethod
    def _parse_json_calls(text):
        parsed = mp._parse_qoder_tool_calls(text or "")
        if not parsed:
            return []
        out = []
        for i, c in enumerate(parsed):
            fn = c.get("function") or {}
            try:
                args = json.loads(fn.get("arguments") or "{}")
            except Exception:
                args = {}
            out.append({"id": c.get("id") or f"json-call-{i}",
                        "name": fn.get("name") or "", "arguments": args})
        return out

    @staticmethod
    def _commentary_of(text, use_native):
        if use_native:
            return None  # sink 用本轮缓冲文本作 commentary
        t = text or ""
        idx = t.find("{")
        return t[:idx].strip() if idx > 0 else ""

    @staticmethod
    def _visible_name(bridge, registry_name):
        return bridge._registry_to_visible.get(registry_name,
                                               registry_name)

    @staticmethod
    def _check_control(control_check):
        kind = control_check() if control_check else None
        if kind in ("cancel", "pause"):
            raise ModelLoopControl(kind)
