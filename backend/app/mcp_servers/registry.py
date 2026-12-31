"""工具注册表：白名单/审批模式/超时/配额单一事实源（P1 方案 §1.5，P1b 全量）。

50 工具口径：catalog 49（tools_registry 本地 13 + 连接器 20 + 浏览器 7
+ agent_loops 闭环 9）+ save_draft 桥内工具；MCP 对外暴露 49 catalog
工具 + delegate_qoder = 50 个 mcp__ 工具。域归属在此手写定版，读写
属性/描述/参数 schema 自 catalog 规格派生（单一事实源，不手写两份）。
delegate 委托提示词工具目录由本表按域生成，与 delegate 实际白名单
（ModelToolBridge tool_filter）逐字一致。
"""
from __future__ import annotations

# 域归属定版（registry 名 → server）。新增 catalog 工具未登记时
# all_tools() 以前缀规则兜底归域并在 _unmapped 留痕，测试断言为空。
DOMAIN_MAP: dict[str, str] = {
    # selection 选品决策（8）
    "analyze_selection": "selection", "selection.analyze": "selection",
    "calc_profit": "selection", "selection.calc_profit": "selection",
    "get_brand": "selection", "list_brands": "selection",
    "list_data_sources": "selection", "sorftime_call": "selection",
    # listing 上架物料（20）：草稿交付 + browser/freefall 平台执行通道
    "listing.deliver_draft": "listing", "station.write_draft": "listing",
    "browser.open_page": "listing", "browser.snapshot": "listing",
    "browser.preview": "listing", "browser.plan": "listing",
    "browser.click": "listing", "browser.fill": "listing",
    "browser.loop": "listing",
    "freefall.health": "listing", "freefall.observe": "listing",
    "freefall.preview": "listing", "freefall.decide": "listing",
    "freefall.task_status": "listing", "freefall.tasks": "listing",
    "freefall.act": "listing", "freefall.point": "listing",
    "freefall.run_task": "listing", "freefall.set_mode": "listing",
    "freefall.stop": "listing",
    # support 客服处理（10）：triage 入白名单（P0 缺口修复）
    "triage_ticket": "support", "support.create_ticket": "support",
    "query_connector_status": "support", "query_express": "support",
    "request_approval": "support",
    "send_dingtalk_card": "support", "send_feishu_card": "support",
    "send_wecom_message": "support", "send_webhook_message": "support",
    "orders.create_anomaly_ticket": "support",
    # hotspots 热点日报（3）
    "search_hotspots": "hotspots", "query_weather": "hotspots",
    "query_amap_poi": "hotspots",
    # review 经营复盘（8）
    "office_generate_report": "review", "office_qa": "review",
    "office_extract_minutes": "review", "office_analyze_sheet": "review",
    "office_data_snapshot": "review", "inventory.overview": "review",
    "inventory.low_stock": "review", "orders.anomaly_scan": "review",
}

SERVERS = ("selection", "listing", "support", "hotspots", "review",
           "delegate")

# 爬取/比价/长任务类超时（tool_timeout_sec 口径，300–600s）
_TIMEOUT_OVERRIDES = {
    "analyze_selection": 300, "selection.analyze": 600,
    "sorftime_call": 600, "search_hotspots": 300,
    "browser.open_page": 300, "browser.loop": 600,
    "browser.snapshot": 300, "freefall.run_task": 600,
    "freefall.act": 300, "freefall.point": 300,
    "office_generate_report": 300, "get_brand": 120,
}

# delegate 按域白名单的跨域补集（只读证据工具跨域可用）
_DOMAIN_EXTRA: dict[str, tuple[str, ...]] = {
    "selection": ("search_hotspots",),
    "listing": ("analyze_selection", "selection.analyze", "calc_profit"),
    "support": (),
    "hotspots": ("list_data_sources", "list_brands"),
    "review": ("list_data_sources",),
    "general": (),
}

# 桥内工具（ModelToolBridge 提供，非 catalog）：委托目录须一并列明；
# save_draft 计入 50 工具口径，update_plan 为 Codex 内置同名通道。
BRIDGE_TOOLS_CATALOG = {
    "update_plan": "拆解任务计划（步骤清单与状态）",
    "save_draft": "保存生成类草稿（只落草稿，发送/上架须人工审批）",
}

_cache: dict | None = None
_unmapped: list[str] = []


def _fallback_domain(name: str) -> str:
    if name.startswith(("browser.", "freefall.", "listing.", "station.")):
        return "listing"
    if name.startswith(("support.", "send_", "orders.create")):
        return "support"
    if name.startswith(("office_", "inventory.", "orders.")):
        return "review"
    if name.startswith(("selection.", "sorftime")):
        return "selection"
    return "review"


def _approval_mode_for(spec) -> str:
    """D8 派生：approval_mode 只许从 ToolSpec 的唯一审批声明字段
    approval_required 派生（定版见 tools_robust 文件头 D8 节；
    needs_approval 不采用）。

    映射口径（与既有行为等价）：approval_required=True → "prompt"
    （调用前须人工批准/elicitation）；其余 → "approve"（自动通过）。
    catalog 内 commit 规格均以 approval_required=True 声明；连接器
    send 类存量规格的 ToolSpec 未回填该字段、其审批声明由
    side_effect="commit" 蕴含（connectors 描述符层 approval_required
    =is_send 与 commit 同源），派生时等价读取，保证 commit→prompt
    的既有映射行为不变。"""
    if bool(getattr(spec, "approval_required", False)):
        return "prompt"
    if (getattr(spec, "side_effect", "") or "") == "commit":
        return "prompt"
    return "approve"


def all_tools() -> dict[str, dict]:
    """全量工具登记：name -> {server, approval_mode, timeout_s,
    readonly, side_effect, quota_per_run, description, input_schema,
    mcp_name}。含 delegate_qoder（delegate server 工具）。"""
    global _cache
    if _cache is not None:
        return _cache
    from ..agents.mcp_tool_bridge import catalog_specs, visible_name
    try:
        # 办公工具运行时合并（office_router 导入时注册）：确保 catalog
        # 全量与导入顺序无关（幂等）
        from ..services import office_registry
        office_registry.register_all()
    except Exception:
        pass
    tools: dict[str, dict] = {}
    _unmapped.clear()
    for name, spec in catalog_specs().items():
        server = DOMAIN_MAP.get(name)
        if server is None:
            server = _fallback_domain(name)
            _unmapped.append(name)
        side = getattr(spec, "side_effect", "read") or "read"
        readonly = side == "read"
        timeout = _TIMEOUT_OVERRIDES.get(name) or min(
            600, max(60, int(float(getattr(spec, "timeout_s", 15) or 15) * 10)))
        tools[name] = {
            "server": server,
            # D8：不再自设审批声明，从 ToolSpec.approval_required 派生
            "approval_mode": _approval_mode_for(spec),
            "timeout_s": timeout,
            "readonly": readonly,
            "side_effect": side,
            "quota_per_run": 12 if readonly else 4,
            "description": (getattr(spec, "description", "") or name)[:300],
            "input_schema": getattr(spec, "input_schema", None) or {
                "type": "object", "properties": {}, "required": []},
            "mcp_name": visible_name(name),
        }
    tools["delegate_qoder"] = {
        # 桥内工具无 ToolSpec：委托本身即 commit 级动作，按派生口径
        # 的 commit→prompt 等价映射写死 prompt（非第二声明点，其
        # ToolSpec 化随 delegate 通道收编，见批 7 待收敛清单）。
        "server": "delegate", "approval_mode": "prompt", "timeout_s": 900,
        "readonly": False, "side_effect": "commit", "quota_per_run": 3,
        "description": "委托 Qoder Agent 执行子任务（推理与工具执行挂靠通道）",
        "input_schema": {"type": "object", "properties": {
            "task": {"type": "string"}, "context": {"type": "string"}},
            "required": ["task"]},
        "mcp_name": "delegate_qoder",
    }
    _cache = tools
    return tools


def unmapped_tools() -> list[str]:
    all_tools()
    return list(_unmapped)


# 兼容 P1a 引用面（TOOLS/SELECTION_TOOLS 等以函数为准，模块级惰性）
def __getattr__(name):
    if name == "TOOLS":
        return all_tools()
    if name == "SELECTION_TOOLS":
        return tools_for_server("selection")
    if name == "DELEGATE_TOOLS":
        return tools_for_server("delegate")
    if name == "DELEGATE_WHITELIST":
        return domain_whitelist("selection")
    raise AttributeError(name)


def tools_for_server(server: str) -> list[str]:
    return sorted(n for n, s in all_tools().items()
                  if s["server"] == server)


def domain_whitelist(domain: str) -> set[str]:
    """delegate 按域白名单：本域全工具（写工具经 propose 门只落草稿）
    + 跨域只读补集；已关闭域的工具剔除（逐域开关安全侧回退）。
    general（闲聊/未识别）：全部只读工具。"""
    from . import base
    tools = all_tools()
    if domain == "general" or domain not in SERVERS:
        wl = {n for n, s in tools.items()
              if s["readonly"] and s["server"] != "delegate"}
    else:
        wl = {n for n, s in tools.items() if s["server"] == domain}
        wl |= {n for n in _DOMAIN_EXTRA.get(domain, ())
               if n in tools and tools[n]["readonly"]}
    return {n for n in wl
            if base.server_enabled(tools[n]["server"])}


def domain_for_task(text: str) -> str:
    """任务域识别（确定性关键词，与 responses_router 意图路由同口径）。

    经营复盘优先于客服弱信号：复盘语境下的退款/售后是经营数据，
    不是客服工单（R1 误路由 support 的实测教训）。"""
    t = text or ""
    if any(k in t for k in ("复盘", "经营", "报表", "周报", "库存",
                            "订单异常", "退款和售后", "售后情况")):
        return "review"
    if any(k in t for k in ("客服", "快递", "退款", "物流", "工单",
                            "回复草稿", "客户说", "差评", "投诉",
                            "顾客")):
        return "support"
    if any(k in t for k in ("上架", "文案", "标题", "主图", "详情页",
                            "商品描述")):
        return "listing"
    if any(k in t for k in ("热点", "日报", "趋势", "热搜")):
        return "hotspots"
    if any(k in t for k in ("选品", "值不值得", "能不能做", "卖什么",
                            "利润", "品类", "猫砂")):
        return "selection"
    return "general"


def delegate_catalog_text(whitelist: set[str] | None = None,
                          domain: str = "selection") -> str:
    """委托提示词工具目录：与白名单同源生成（逐字一致，禁止手写两份）。

    目录列 registry 名（ModelToolBridge 呈现名与之对应，点转下划线
    的映射由桥内 registry_name 归一）；白名单外工具被拒绝后的行为
    写进目录尾注（P0 教训）。"""
    tools = all_tools()
    wl = whitelist if whitelist is not None else domain_whitelist(domain)
    lines = ["可用工具目录（仅以下工具可用，白名单外工具会被拒绝）："]
    for name in sorted(wl):
        desc = tools.get(name, {}).get("description", name)
        lines.append(f"- {name}：{desc}")
    for name, desc in BRIDGE_TOOLS_CATALOG.items():
        lines.append(f"- {name}：{desc}")
    lines.append("若某工具不在白名单内被拒绝，改用白名单内工具或基于已有"
                 "证据继续，不要因此缩小已核实的能力/结论范围。")
    lines.append("写工具（发送/上架/改价类）调用只会生成待人工审批提案、"
                 "不会直接执行；生成类产出用 save_draft 保存草稿。")
    return "\n".join(lines)


def expected_mcp_tool_names() -> set[str]:
    """工具集断言预期清单（Codex namespace 呈现名 mcp__<server>.<tool>）。"""
    return {f"mcp__{s['server']}.{s['mcp_name']}"
            for s in all_tools().values()}
