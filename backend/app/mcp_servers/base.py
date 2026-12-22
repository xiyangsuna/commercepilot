"""FastMCP 共享层：证据硬门/配额/逐域开关/写降级/通用工具生成（§1.5）。

证据硬门是主闸不可绕过：每条工具结果附 provenance{source, data_time,
content_hash}；未连接/失败返回结构化 needs_config/错误态（带原因与
error_kind），不编造。工具执行复用 tools_robust 网关（审计/重试/降级
全程留痕），不重写业务逻辑。写工具在审批桥故障时降级为只落草稿
（write_proposal artifact）不执行；读路径不受影响。
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
from datetime import datetime, timezone
from types import SimpleNamespace

from . import registry

_MAX_STR = 4000
_quota_lock = threading.Lock()
_quota_counts: dict[str, int] = {}
_disabled_servers: set[str] = set()
_bridge_healthy = {"ok": True}
_delegate_hang_s = {"s": 0.0}

_NEEDS_KINDS = {"needs_key", "needs_config", "unavailable",
                "not_configured", "disabled", "not_authorized"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# ------------------------------------------------------------ 逐域开关
def set_server_enabled(server: str, enabled: bool) -> None:
    """逐域开关：DB 持久（engine_switch.codex_mcp_toggles）+ 内存缓存。"""
    with _quota_lock:
        if enabled:
            _disabled_servers.discard(server)
        else:
            _disabled_servers.add(server)
    try:
        from ..codex_kernel import engine_switch
        engine_switch.set_mcp_server_enabled(server, enabled)
    except Exception:
        pass


def server_enabled(server: str) -> bool:
    with _quota_lock:
        if server in _disabled_servers:
            return False
    try:
        from ..codex_kernel import engine_switch
        return engine_switch.mcp_server_enabled(server)
    except Exception:
        return True


def reset_toggles_for_test() -> None:
    with _quota_lock:
        _disabled_servers.clear()
        _quota_counts.clear()
    _bridge_healthy["ok"] = True
    _delegate_hang_s["s"] = 0.0
    try:
        from ..codex_kernel import engine_switch
        for server in registry.SERVERS:
            engine_switch.set_mcp_server_enabled(server, True)
    except Exception:
        pass


# ------------------------------------------------------------ 审批桥健康
def set_bridge_healthy(ok: bool) -> None:
    _bridge_healthy["ok"] = bool(ok)


def bridge_healthy() -> bool:
    if os.environ.get("CP_APPROVAL_BRIDGE_DEGRADED", "").strip() in (
            "1", "true", "yes"):
        return False
    return _bridge_healthy["ok"]


# ------------------------------------------------------------ 故障注入
def set_delegate_hang_s(seconds: float) -> None:
    _delegate_hang_s["s"] = max(0.0, float(seconds or 0))


def delegate_hang_s() -> float:
    return _delegate_hang_s["s"]


# ------------------------------------------------------------ 证据硬门
def _compress(value):
    if isinstance(value, str) and len(value) > _MAX_STR:
        return value[:_MAX_STR] + f"…[已压缩，全量 {len(value)} 字符，见 content_hash]"
    if isinstance(value, dict):
        return {k: _compress(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_compress(v) for v in value[:50]]
    return value


def classify_status(value) -> str:
    """结果状态分类：ok / needs_* / error（硬门：needs 与 error 永不
    冒充 ok 证据）。"""
    if value is None:
        return "error"
    if isinstance(value, dict):
        st = str(value.get("status") or "")
        if st.startswith("needs") or st in _NEEDS_KINDS:
            return st if st.startswith("needs") else "needs_config"
        if st in ("error", "failed", "invalid_arguments"):
            return "error"
        if st == "draft_only":
            return "draft_only"
        kind = str(value.get("error_kind") or "")
        if kind in _NEEDS_KINDS:
            return "needs_config"
        if value.get("ok") is False:
            return "error"
    return "ok"


def gate(tool: str, value, meta: dict | None = None) -> str:
    """证据硬门包装：{status, data, provenance{source,data_time,hash}}。

    meta（自愈/路线留痕）以顶层附加字段携带，不污染 data 证据载荷；
    硬门口径不变：needs/error 永不冒充 ok。"""
    payload = json.dumps(value, ensure_ascii=False, default=str)
    chash = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    out = {
        "status": classify_status(value), "data": _compress(value),
        "provenance": {"source": tool, "data_time": _now(),
                       "content_hash": chash},
    }
    if meta:
        out.update(meta)
    return json.dumps(out, ensure_ascii=False, default=str)


def quota_check(tool: str, scope: str = "global") -> bool:
    """per-tool 配额熔断（scope=run_id 时按 run 计数）。"""
    limit = int((registry.all_tools().get(tool) or {}).get(
        "quota_per_run", 50))
    key = f"{scope}:{tool}"
    with _quota_lock:
        n = _quota_counts.get(key, 0) + 1
        _quota_counts[key] = n
        return n <= limit


# ------------------------------------------------------------ 网关执行
def execute_catalog(tool: str, args: dict | None = None,
                    scope: str = "global", approved=None):
    """经 tools_robust 网关执行 catalog 工具，返回统一命名空间
    (ok/value/error/error_kind/suggested_action/fallback_tools)。
    MCP 直调与 delegate ctx 共用此单点。approved=True 表示上游已
    完成人工批准（Codex elicitation accept / 审批卡批准），网关
    受控写门据此放行执行确切动作。"""
    from ..tools_robust import execute_tool
    run_id = scope if str(scope or "").startswith("run_") else None
    res = execute_tool(tool, agent="Supervisor", run_id=run_id,
                       approved=approved, **dict(args or {}))
    if res is None:
        return SimpleNamespace(ok=False, value=None, error="网关无结果",
                               error_kind="tool_exception",
                               suggested_action="换工具重试",
                               fallback_tools=())
    return SimpleNamespace(
        ok=bool(getattr(res, "ok", False)),
        value=getattr(res, "value", None),
        error=getattr(res, "error", "") or "",
        error_kind=getattr(res, "error_kind", "") or "",
        suggested_action=getattr(res, "suggested_action", "") or "",
        fallback_tools=tuple(getattr(res, "fallback_tools", ()) or ()))


# ------------------------------------------------------------ 缺证自愈链
_KEYWORD_PARAMS = ("keyword", "query", "q", "name", "product", "title",
                   "text", "topic")
_SEARCH_LIKE = ("search_hotspots", "analyze_selection",
                "selection.analyze", "sorftime_call", "get_brand",
                "list_brands")
_MAX_HEAL_ATTEMPTS = 4


def _is_usable(res) -> bool:
    """自愈成功判定：ok 且非 needs 且有可用数据（硬门口径一致）。"""
    if res is None or not getattr(res, "ok", False):
        return False
    v = res.value
    if classify_status(v) != "ok":
        return False
    return v not in (None, {}, [], "")


def _is_needs(res) -> bool:
    if res is None:
        return False
    if getattr(res, "error_kind", "") in _NEEDS_KINDS:
        return True
    return classify_status(getattr(res, "value", None)) != "ok" and \
        classify_status(getattr(res, "value", None)) != "error"


def _action_card(tool: str, error_kind: str, message: str,
                 heal_attempts: list) -> dict:
    """用户侧缺口行动卡（复用 agent_evidence_repair 入口口径）。"""
    from ..agent_evidence_repair import _DEFAULT_ENTRY, _ENTRY_BY_GAP
    kind = "source_not_connected"
    if "cost" in (message or "") or "成本" in (message or ""):
        kind = "cost_missing"
    entry = dict(_ENTRY_BY_GAP.get(kind) or _DEFAULT_ENTRY)
    attempted = [a.get("label") or a.get("kind") for a in heal_attempts]
    return {
        "kind": kind, "tool": tool, "error_kind": error_kind,
        "item": f"{tool} 数据源未就绪",
        "why": (message or "数据源未连接/未配置")[:240],
        "entry_label": entry.get("entry_label"),
        "entry_route": entry.get("entry_route"),
        "entry_path": entry.get("entry_path"),
        "quick_fill_fields": entry.get("quick_fill_fields") or [],
        "attempted_routes": attempted,
        "action": "补齐配置（key/执照/登录态）后复跑；或改用已接通"
                  "数据源继续，结论中明示该缺口",
        "touchpoint": {"type": entry.get("touchpoint_type", "user_input"),
                       "required": True,
                       "one_click": bool(entry.get("one_click")),
                       "label": entry.get("entry_label", "")},
    }


def _crawl4ai_attempt(tool: str, args: dict) -> tuple[bool, object, str]:
    """Crawl4AI 抽取兜底：仅搜索类工具 + 有关键词/URL 时尝试。

    未配置（白名单/搜索模板缺失）诚实返回 needs_config 原因，
    不冒充已抽取。证据等级 web_extracted·待核验（源层口径）。
    """
    kw = ""
    for p in _KEYWORD_PARAMS:
        if args.get(p):
            kw = str(args[p])
            break
    url = str(args.get("url") or "")
    if tool not in _SEARCH_LIKE and not url:
        return False, None, "非搜索类工具且无 URL，Crawl4AI 兜底不适用"
    try:
        from ..sources.crawl4ai_source import Crawl4AIProvider, static_status
        st = static_status()
        if st.get("status") != "available":
            return False, None, f"Crawl4AI 未就绪：{st.get('detail', '')[:160]}"
        provider = Crawl4AIProvider()
        if url:
            out = provider.extract_page(url)
            items = out.get("items") if isinstance(out, dict) else None
            if items:
                return True, {"source": "crawl4ai-web", "items": items,
                              "evidence_level": "web_extracted",
                              "note": "网页抽取·待核验"}, "单页抽取成功"
            return False, None, "Crawl4AI 单页抽取无可用条目"
        items = provider.search(kw, limit=20)
        if items:
            return True, {"source": "crawl4ai-web", "items": items,
                          "evidence_level": "web_extracted",
                          "note": "网页抽取·待核验"}, "搜索抽取成功"
        return False, None, "Crawl4AI 搜索抽取无可用条目"
    except Exception as e:
        return False, None, f"Crawl4AI 兜底失败：{type(e).__name__}: {str(e)[:120]}"


def _default_fill_attempt(tool: str, args: dict) -> tuple[dict | None, str]:
    """标注默认填充：成本缺失时经商家成本配置填充（默认·待确认）。

    只填可溯源默认值（merchant_config），填充值带 pending 标注，
    结论质量由宿主分级封顶 partial（分级层处理）。
    """
    if tool not in ("calc_profit", "selection.calc_profit"):
        return None, "无可填充默认项"
    if args.get("cost_cny") is not None or args.get("cost") is not None:
        return None, "成本已提供"
    kw = str(args.get("keyword") or args.get("product")
             or args.get("name") or "")
    try:
        from ..agent_evidence_repair import lookup_cost
        found = lookup_cost(kw)
    except Exception:
        found = None
    if not found:
        return None, "商家成本配置无可用默认值"
    filled = dict(args)
    filled["cost_cny"] = found["cost_cny"]
    label = ("默认·待确认" if found.get("pending_confirmation")
             else "商家成本配置")
    return filled, f"成本以{label}填充 {found['cost_cny']} 元（{found.get('cost_source')}）"


def execute_with_heal(tool: str, args: dict | None = None,
                      scope: str = "global", approved=None):
    """缺证自愈执行链：原调用 → 自愈尝试（有界）→ 行动卡。

    自愈顺序：瞬时重试 → 宽查询（查询扩展变体）→ 缓存刷新
    （force_refresh 参数可用时）→ 换源（fallback 工具）→
    Crawl4AI 抽取兜底 → 标注默认填充。needs（用户侧）只尝试
    换源一档，其余直接行动卡。每步留痕 heal_attempts；自愈成功
    结果仍过证据硬门（调用方 gate 包装）。开关 CP_CODEX_MOAT_HEAL
    关闭时等价 execute_catalog。
    """
    from ..codex_kernel import moat
    args = dict(args or {})
    res = execute_catalog(tool, args, scope, approved=approved)
    res.heal_attempts = []
    res.healed = False
    res.action_card = None
    if _is_usable(res) or not moat.heal_enabled():
        return res
    spec = registry.all_tools().get(tool) or {}
    if spec.get("side_effect") == "commit":
        return res  # 写工具不自愈重试（防重复执行），失败诚实返回

    def _attempt(kind: str, label: str, fn):
        if len(res.heal_attempts) >= _MAX_HEAL_ATTEMPTS:
            return None
        try:
            out = fn()
        except Exception as e:
            res.heal_attempts.append({
                "kind": kind, "label": label, "outcome": "error",
                "detail": f"{type(e).__name__}: {str(e)[:120]}"})
            return None
        ok = _is_usable(out)
        res.heal_attempts.append({
            "kind": kind, "label": label,
            "outcome": "healed" if ok else "still_failed",
            "detail": ("" if ok else str(
                getattr(out, "error", "") or "")[:160])})
        return out if ok else None

    def _finish(healed_res, via: str):
        healed_res.heal_attempts = res.heal_attempts
        healed_res.healed = True
        healed_res.healed_via = via
        healed_res.action_card = None
        return healed_res

    needs = _is_needs(res)
    if not needs:
        out = _attempt("retry_transient", "瞬时失败重试",
                       lambda: execute_catalog(tool, args, scope,
                                               approved=approved))
        if out is not None:
            return _finish(out, "retry_transient")
        # 宽查询：关键词参数扩展变体
        kw_param = next((p for p in _KEYWORD_PARAMS if args.get(p)), None)
        if kw_param:
            try:
                from ..agent_evidence_repair import expansion_variants
                variants = expansion_variants(str(args[kw_param]), limit=2)
            except Exception:
                variants = []
            for v in variants:
                widened = dict(args)
                widened[kw_param] = v
                out = _attempt(
                    "query_expansion", f"宽查询变体「{v}」",
                    lambda w=widened: execute_catalog(
                        tool, w, scope, approved=approved))
                if out is not None:
                    return _finish(out, "query_expansion")
        # 缓存刷新：schema 支持 force_refresh/refresh 时绕过缓存重取
        props = ((spec.get("input_schema") or {}).get("properties") or {})
        refresh_param = next((p for p in ("force_refresh", "refresh")
                              if p in props), None)
        if refresh_param:
            refreshed = dict(args)
            refreshed[refresh_param] = True
            out = _attempt(
                "cache_refresh", "缓存刷新重取",
                lambda: execute_catalog(tool, refreshed, scope,
                                        approved=approved))
            if out is not None:
                return _finish(out, "cache_refresh")
    # 换源：fallback 工具（needs 与 error 均可换源一档）
    for fb in list(res.fallback_tools or ())[:2]:
        if fb == tool or fb not in registry.all_tools():
            continue
        out = _attempt("source_switch", f"换源工具 {fb}",
                       lambda f=fb: execute_catalog(f, args, scope,
                                                    approved=approved))
        if out is not None:
            return _finish(out, f"source_switch:{fb}")
    if not needs:
        # Crawl4AI 抽取兜底
        if len(res.heal_attempts) < _MAX_HEAL_ATTEMPTS:
            ok, value, detail = _crawl4ai_attempt(tool, args)
            res.heal_attempts.append({
                "kind": "crawl4ai_extract", "label": "Crawl4AI 抽取兜底",
                "outcome": "healed" if ok else "still_failed",
                "detail": detail[:200]})
            if ok:
                healed = SimpleNamespace(
                    ok=True, value=value, error="", error_kind="",
                    suggested_action="", fallback_tools=())
                return _finish(healed, "crawl4ai_extract")
        # 标注默认填充
        filled, detail = _default_fill_attempt(tool, args)
        if filled is not None:
            out = _attempt("default_fill", detail,
                           lambda: execute_catalog(tool, filled, scope,
                                                   approved=approved))
            if out is not None:
                if isinstance(out.value, dict):
                    out.value = dict(out.value)
                    out.value["_defaults_applied"] = detail + "（默认·待确认）"
                return _finish(out, "default_fill")
    # 自愈穷尽：needs 出行动卡，error 诚实返回（路线提示由调用方注入）
    if needs or _is_needs(res):
        res.action_card = _action_card(
            tool, res.error_kind or "needs_config",
            res.error or str((res.value or {}).get("message")
                             if isinstance(res.value, dict) else ""),
            res.heal_attempts)
    return res


def _draft_only(tool: str, args: dict, scope: str) -> dict:
    """审批桥故障安全侧回退：写工具只落草稿（write_proposal）不执行。"""
    artifact_id = ""
    if str(scope or "").startswith("run_"):
        try:
            from .. import agent_run_store as store
            art = store.create_artifact(
                scope, "write_proposal",
                {"tool": tool, "args": dict(args or {}),
                 "proposed_by": "mcp_write_degraded",
                 "note": "审批桥故障降级：只落草稿，未执行"},
                evidence_ids=[])
            artifact_id = art.get("id") or ""
        except Exception:
            artifact_id = ""
    return {"status": "draft_only", "tool": tool,
            "artifact_id": artifact_id,
            "message": "审批桥故障，写动作已降级为只落草稿、未执行；"
                       "审批恢复后经审批卡执行确切版本"}


def run_tool(tool: str, args: dict | None = None,
             scope: str = "global") -> str:
    """MCP 工具执行主闸：域开关 → 配额 → 写降级 → 网关 → 证据硬门。"""
    args = dict(args or {})
    spec = registry.all_tools().get(tool) or {}
    server = spec.get("server", "")
    if server and not server_enabled(server):
        return gate(tool, {"status": "needs_config",
                           "error_kind": "disabled",
                           "message": f"MCP server {server} 已关闭（逐域开关），"
                                      "该域工具暂不可用，可切回 model_loop 同域路径"})
    if not quota_check(tool, scope):
        return gate(tool, {"status": "needs_config",
                           "error_kind": "quota",
                           "message": f"{tool} 已达本轮配额上限，已熔断"})
    if spec.get("side_effect") == "commit" and not bridge_healthy():
        return gate(tool, _draft_only(tool, args, scope))
    try:
        # MCP 写工具仅经 Codex 到达此处：prompt 工具已过 elicitation
        # 人工批准（审批桥），故以 approved=True 执行确切动作；桥故障
        # 时已在上方降级 draft_only，不会走到执行。
        approved = True if spec.get("side_effect") == "commit" else None
        res = execute_with_heal(tool, args, scope, approved=approved)
    except Exception as e:
        return gate(tool, {"status": "error",
                           "error_kind": "tool_exception",
                           "message": f"{tool} 执行失败：{type(e).__name__}: "
                                      f"{str(e)[:200]}"})
    from ..codex_kernel import route_policy
    heal_meta = {}
    if getattr(res, "heal_attempts", None):
        heal_meta["heal_attempts"] = res.heal_attempts
        heal_meta["healed"] = bool(getattr(res, "healed", False))
        if getattr(res, "healed_via", ""):
            heal_meta["healed_via"] = res.healed_via
    if res.ok:
        route_policy.record_outcome(scope, tool, True)
        return gate(tool, res.value, meta=heal_meta or None)
    hint = route_policy.record_outcome(
        scope, tool, False, error_kind=res.error_kind,
        fallback_tools=res.fallback_tools,
        suggested_action=res.suggested_action)
    status = ("needs_config" if res.error_kind in _NEEDS_KINDS
              else "error")
    payload = {"status": status,
               "error_kind": res.error_kind or "tool_error",
               "message": str(res.error)[:300] or f"{tool} 执行失败",
               "suggested_action": res.suggested_action,
               "fallback_tools": list(res.fallback_tools),
               "route_hint": hint.get("route_hint", ""),
               "failure_streak": hint.get("streak", 0)}
    if getattr(res, "action_card", None):
        payload["action_card"] = res.action_card
    return gate(tool, payload, meta=heal_meta or None)


async def run_tool_progress(tool: str, args: dict, ctx,
                            scope: str = "global") -> str:
    """阻塞工具在 executor 执行，2s 间隔发 MCP progress（Codex 0.179
    不转发，宿主心跳兜底；progress 保留供未来版本自动受益）。"""
    import asyncio
    loop = asyncio.get_running_loop()
    fut = loop.run_in_executor(
        None, lambda: run_tool(tool, args, scope=scope))
    n = 0
    while not fut.done():
        try:
            await asyncio.wait_for(asyncio.shield(fut), timeout=2.0)
        except asyncio.TimeoutError:
            n += 1
            if ctx is not None:
                try:
                    await ctx.report_progress(n, 100, f"{tool} 执行中（{n * 2}s）")
                except Exception:
                    pass
    return fut.result()


# ------------------------------------------------------------ 通用工具生成
_TYPE_MAP = {"string": "str", "number": "float", "integer": "int",
             "boolean": "bool", "array": "list", "object": "dict"}


def _param_decl(name: str, pschema: dict, required: bool) -> str:
    enum = pschema.get("enum") if isinstance(pschema, dict) else None
    if enum:
        ann = "Literal[" + ", ".join(repr(str(e)) for e in enum) + "]"
    else:
        ann = _TYPE_MAP.get(str((pschema or {}).get("type") or "string"),
                            "str")
    if required:
        return f"{name}: {ann}"
    default = (pschema or {}).get("default")
    if default is None:
        return f"{name}: {ann} | None = None"
    return f"{name}: {ann} = {default!r}"


def make_tool_fn(tool: str):
    """按 registry input_schema 生成带类型签名的 MCP 工具函数
    （FastMCP 据签名生成 schema；执行统一走 run_tool_progress 主闸）。"""
    spec = registry.all_tools()[tool]
    schema = spec.get("input_schema") or {}
    props = schema.get("properties") or {}
    required = set(schema.get("required") or [])
    decls = [_param_decl(n, props[n], n in required)
             for n in props if n.isidentifier()]
    params = ", ".join(decls + ["ctx: Context = None"])
    arg_names = [n for n in props if n.isidentifier()]
    src = (
        f"async def _fn({params}) -> str:\n"
        f"    _args = {{}}\n"
        + "".join(f"    if {n} is not None: _args['{n}'] = {n}\n"
                  for n in arg_names)
        + f"    return await run_tool_progress({tool!r}, _args, ctx)\n")
    ns = {"run_tool_progress": run_tool_progress}
    from typing import Literal  # noqa: F401  (exec 命名空间引用)
    from mcp.server.fastmcp import Context
    ns["Literal"] = Literal
    ns["Context"] = Context
    exec(src, ns)
    fn = ns["_fn"]
    fn.__doc__ = spec.get("description") or tool
    return fn


def build_server(server: str, title: str, instructions: str):
    """按域构建 FastMCP server：registry 全量工具逐一挂靠。"""
    from mcp.server.fastmcp import FastMCP
    from mcp.types import ToolAnnotations
    mcp = FastMCP(title, instructions=instructions)
    for tool in registry.tools_for_server(server):
        if tool == "delegate_qoder":
            continue  # delegate server 自行注册（专用实现）
        spec = registry.all_tools()[tool]
        ann = ToolAnnotations(
            readOnlyHint=bool(spec["readonly"]),
            destructiveHint=False)
        mcp.add_tool(make_tool_fn(tool), name=spec["mcp_name"],
                     description=spec["description"], annotations=ann)
    return mcp
