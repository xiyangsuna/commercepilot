# 共享工具注册表：一份定义，SDK 节点与 LangGraph 节点共同消费。
# v0.3：每工具补健壮性声明（超时/重试/幂等/权限域/类别），执行经
# tools_robust 包装器；旧接口（LOCAL_TOOLS fn/description、build_sdk_tools）保持兼容。
import json
import os
os.environ.setdefault("OPENAI_AGENTS_DISABLE_TRACING", "1")
from ..services.hotspots import top_hotspots
from ..services.brands import brand_detail, list_brands
from ..services.selection import calc_profit, analyze
from ..services.support import classify

def search_hotspots(market: str = "all", limit: int = 5) -> list:
    return top_hotspots(market, limit)

def get_brand(name: str) -> dict:
    return brand_detail(name) or {}

def list_brands_tool(market: str = "all") -> dict:
    return list_brands(market)

def calc_profit_tool(price_cny: float, cost_cny: float) -> dict:
    return calc_profit(price_cny, cost_cny, price_cny*0.06, 0.08, 0.10, 0.08, 0.5, 10000)

def triage_ticket(text: str) -> dict:
    cat, hits, pols, path = classify(text)
    return {"category": cat, "matched_rules": hits, "policy_ids": pols, "handoff_path": path}

def analyze_selection(keyword: str, market: str = "both") -> dict:
    return analyze(keyword, market, 10000)

def list_data_sources() -> dict:
    from ..sources.registry import list_sources
    return list_sources()

def sorftime_call_tool(tool_name: str, arguments=None) -> dict:
    """Sorftime MCP 工具调用（跨境电商数据）。无 key 时 call_tool 直接返回
    needs_key（不发网络请求）；有 key 时走握手 + tools/call 真调用。
    arguments 接受 dict 或 JSON 字符串（严格 schema 下对象参数以字符串承载）。"""
    from ..sources.sorftime import get_client
    if isinstance(arguments, str) and arguments.strip():
        try:
            arguments = json.loads(arguments)
        except Exception:
            return {"status": "invalid_arguments",
                    "message": "arguments 不是合法 JSON 对象字符串"}
    return get_client().call_tool(tool_name, arguments or {})

# 权限域：Agent → 工具白名单（Supervisor 为编排者，可调全部感知/执行工具）
LOCAL_TOOLS = {
    "search_hotspots": {"fn": search_hotspots, "description": "按市场检索热点话题与证据",
        "timeout_s": 10.0, "max_retries": 2, "idempotent": False,
        "permission_scope": ("Supervisor", "Scout", "Trend", "Analyst"), "category": "perception"},
    "get_brand": {"fn": get_brand, "description": "查询品牌详情与竞品矩阵",
        "timeout_s": 10.0, "max_retries": 2, "idempotent": False,
        "permission_scope": ("Supervisor", "Brand", "Analyst"), "category": "perception"},
    "calc_profit": {"fn": calc_profit_tool, "description": "利润测算：单件利润/毛利率/回本单量",
        "timeout_s": 5.0, "max_retries": 1, "idempotent": False,
        "permission_scope": ("Supervisor", "Selector"), "category": "execution"},
    "triage_ticket": {"fn": triage_ticket, "description": "客服工单五类分流",
        "timeout_s": 5.0, "max_retries": 1, "idempotent": False,
        "permission_scope": ("Supervisor", "Support"), "category": "collaboration"},
    "analyze_selection": {"fn": analyze_selection, "description": "选品五维评分与 Go/No-Go",
        "timeout_s": 15.0, "max_retries": 1, "idempotent": False,
        "permission_scope": ("Supervisor", "Selector", "Scout"), "category": "execution"},
    "list_data_sources": {"fn": list_data_sources, "description": "盘点全部数据源及连接状态",
        "timeout_s": 10.0, "max_retries": 1, "idempotent": False,
        "permission_scope": ("Supervisor", "Scout", "Analyst"), "category": "perception"},
    "list_brands": {"fn": list_brands_tool, "description": "按市场列出品牌 SOV 排行",
        "timeout_s": 10.0, "max_retries": 2, "idempotent": False,
        "permission_scope": ("Supervisor", "Brand", "Analyst"), "category": "perception"},
    # Sorftime 工具入 Agent 工具环（2026-12-15 闭环）：注册可见，闸门由
    # sources.sorftime.tool_gate_status 判定——无 key 时模型可见但描述明示
    # 不可用、调用返回 needs_key；有 key 可真调用。工具名来自 Sorftime
    # 工具目录（tools/list），故用通用转发工具而非逐个静态注册。
    "sorftime_call": {"fn": sorftime_call_tool,
        "description": "调用 Sorftime 跨境电商数据工具（tool_name 为 Sorftime 工具目录中的工具名，arguments 为其参数）",
        "timeout_s": 20.0, "max_retries": 1, "idempotent": False,
        "permission_scope": ("Supervisor", "Scout", "Selector"), "category": "perception"},
}

# 静态本地工具名快照（模块导入时定格，早于 office_registry 运行时合并）；
# 工具计数口径见 docs/tool-design-spec.md §4 与 tool_counts()。
STATIC_LOCAL_TOOL_NAMES = tuple(LOCAL_TOOLS.keys())

# 替代路线路由元数据（只加元数据，不改工具实现）：capability 相同
# 即同能力可互换（换工具路线），source_kind 区分数据源层级
# （联盟→公开抽取→热点→先例→缓存），evidence_gain 为路线打分先验。
# 经 build_robust_specs 写入 ToolSpec，agent_routes 消费。
ROUTING_METADATA = {
    "search_hotspots": {"capability": "demand_trend", "source_kind": "hotspot",
                        "fallback_tools": ("list_data_sources",),
                        "evidence_gain": 0.5},
    "get_brand": {"capability": "brand_evidence", "source_kind": "internal",
                  "fallback_tools": ("list_brands",), "evidence_gain": 0.4},
    "calc_profit": {"capability": "profit_calc", "source_kind": "internal",
                    "fallback_tools": ("selection.calc_profit",),
                    "evidence_gain": 0.3},
    "analyze_selection": {"capability": "selection_price",
                          "source_kind": "alliance",
                          "fallback_tools": ("selection.analyze",),
                          "evidence_gain": 0.85},
    "list_data_sources": {"capability": "source_inventory",
                          "source_kind": "internal",
                          "fallback_tools": ("search_hotspots",),
                          "evidence_gain": 0.2},
    "list_brands": {"capability": "brand_evidence", "source_kind": "internal",
                    "fallback_tools": ("get_brand",), "evidence_gain": 0.4},
    "sorftime_call": {"capability": "cross_border_data",
                      "source_kind": "alliance",
                      "fallback_tools": ("selection.analyze",),
                      "evidence_gain": 0.7},
    "triage_ticket": {"capability": "support_triage",
                      "source_kind": "internal",
                      "fallback_tools": (), "evidence_gain": 0.3},
    # 办公工具（office_registry 运行时合并，元数据在此统一声明供路线引擎消费）
    "office_generate_report": {"capability": "office_report",
                               "source_kind": "internal",
                               "fallback_tools": ("office_data_snapshot",),
                               "evidence_gain": 0.4},
    "office_qa": {"capability": "office_qa", "source_kind": "internal",
                  "fallback_tools": ("office_data_snapshot",),
                  "evidence_gain": 0.3},
    "office_extract_minutes": {"capability": "office_minutes",
                               "source_kind": "internal",
                               "fallback_tools": (), "evidence_gain": 0.3},
    "office_analyze_sheet": {"capability": "office_sheet",
                             "source_kind": "internal",
                             "fallback_tools": ("office_data_snapshot",),
                             "evidence_gain": 0.4},
    "office_data_snapshot": {"capability": "station_snapshot",
                             "source_kind": "internal",
                             "fallback_tools": ("inventory.overview",
                                                "orders.anomaly_scan"),
                             "evidence_gain": 0.6},
}

# OpenAI function-calling 参数 schema（与 LOCAL_TOOLS 一一对应，LLMExecutor 消费）
TOOL_PARAM_SCHEMAS = {
    "search_hotspots": {"type": "object", "properties": {
        "market": {"type": "string", "enum": ["all", "domestic", "cross_border"],
                   "description": "市场范围"},
        "limit": {"type": "integer", "description": "返回条数，默认 5"}},
        "required": []},
    "get_brand": {"type": "object", "properties": {
        "name": {"type": "string", "description": "品牌名"}},
        "required": ["name"]},
    "calc_profit": {"type": "object", "properties": {
        "price_cny": {"type": "number", "description": "售价（元）"},
        "cost_cny": {"type": "number", "description": "单件成本（元）"}},
        "required": ["price_cny", "cost_cny"]},
    "triage_ticket": {"type": "object", "properties": {
        "text": {"type": "string", "description": "客服消息原文"}},
        "required": ["text"]},
    "analyze_selection": {"type": "object", "properties": {
        "keyword": {"type": "string", "description": "选品关键词/品类"},
        "market": {"type": "string", "enum": ["both", "domestic", "cross_border"],
                   "description": "市场范围"}},
        "required": ["keyword"]},
    "list_data_sources": {"type": "object", "properties": {}, "required": []},
    "list_brands": {"type": "object", "properties": {
        "market": {"type": "string", "enum": ["all", "domestic", "cross_border"],
                   "description": "市场范围"}},
        "required": []},
    "sorftime_call": {"type": "object", "properties": {
        "tool_name": {"type": "string", "description": "Sorftime 工具目录中的工具名"},
        "arguments": {"type": "string", "description": "该工具的参数（JSON 对象字符串，可空）"}},
        "required": ["tool_name"]},
}

# 已知 Agent 名单（计数口径的模型可见维度按此枚举；新 Agent 加入时同步）。
KNOWN_AGENTS = ("Supervisor", "Scout", "Selector", "Brand", "Support",
                "Trend", "Analyst", "Reporter")


def _connector_tool_entries() -> list:
    """连接器工具的模型可见条目：与 build_robust_specs 同源（描述/schema
    取自 connectors.mcp_tools 的描述符，权限域取自其 ToolSpec）。

    2026-12-15 闭环：9 个连接器工具（发送卡片/审批/天气/POI/快递/状态）
    均有真实执行实现，故注册进模型工具集并带权限域，不再仅平台直调。
    执行仍经 tools_robust 包装器（权限域校验/幂等/审计不变）。"""
    from ..connectors.mcp_tools import MCP_TOOL_DESCRIPTORS, build_connector_tool_specs
    schemas = {d["name"]: d["inputSchema"] for d in MCP_TOOL_DESCRIPTORS}
    entries = []
    for spec in build_connector_tool_specs():
        entries.append({"name": spec.name, "description": spec.description,
                        "parameters": schemas.get(spec.name, {"type": "object", "properties": {}}),
                        "permission_scope": tuple(spec.permission_scope)})
    return entries


def _browser_tool_entries() -> list:
    """浏览器工具的模型可见条目（Freefall 集成线）：与连接器工具同源
    路径——描述/schema 取自 browser_tools 的 MCP 描述符，权限域取自
    其 ToolSpec；未就绪时描述明示 needs_config（见 _model_description）。"""
    from ..browser_tools import BROWSER_MCP_DESCRIPTORS, build_browser_tool_specs
    schemas = {d["name"]: d["inputSchema"] for d in BROWSER_MCP_DESCRIPTORS}
    entries = []
    for spec in build_browser_tool_specs():
        entries.append({"name": spec.name, "description": spec.description,
                        "parameters": schemas.get(spec.name, {"type": "object", "properties": {}}),
                        "permission_scope": tuple(spec.permission_scope)})
    return entries


def _model_description(name: str, description: str) -> str:
    """模型可见描述：Sorftime 工具按闸门状态明示可用性（无 key 不伪装可用）。"""
    if name == "sorftime_call":
        from ..sources.sorftime import tool_gate_status
        gate = tool_gate_status()
        if not gate["available"]:
            return description + "【当前不可用：未配置 SORFTIME_KEY，调用将返回 needs_key】"
    if name.startswith("browser."):
        from ..config import browser_status
        st = browser_status()
        if not st["configured"]:
            return (description + "【当前未就绪：浏览器工具 needs_config（缺："
                    + "；".join(st["missing"]) + "）】")
    if name.startswith("freefall."):
        from ..connectors.freefall_connector import freefall_status
        st = freefall_status(probe=False)
        if st["status"] in ("needs_config", "disabled"):
            return (description + "【当前未就绪：Freefall 连接器 "
                    + st["status"] + "（"
                    + "；".join(st.get("missing") or []) + "）】")
    return description


def build_openai_tool_schemas(agent_name: str = None) -> list:
    """按 Agent 权限域过滤的 OpenAI function-calling 工具清单。

    覆盖本地工具（LOCAL_TOOLS，含运行时合并的办公工具与 Sorftime 转发
    工具）+ 连接器工具；发现面与执行面一致（执行经 call_tool_robust →
    build_robust_specs 同源规格）。"""
    schemas = []
    for name, spec in LOCAL_TOOLS.items():
        if agent_name and spec["permission_scope"] and agent_name not in spec["permission_scope"]:
            continue
        schemas.append({"type": "function", "function": {
            "name": name, "description": _model_description(name, spec["description"]),
            "parameters": TOOL_PARAM_SCHEMAS.get(name, {"type": "object", "properties": {}})}})
    for entry in _connector_tool_entries():
        if agent_name and entry["permission_scope"] and agent_name not in entry["permission_scope"]:
            continue
        schemas.append({"type": "function", "function": {
            "name": entry["name"],
            "description": _model_description(entry["name"], entry["description"]),
            "parameters": entry["parameters"]}})
    for entry in _browser_tool_entries():
        if agent_name and entry["permission_scope"] and agent_name not in entry["permission_scope"]:
            continue
        schemas.append({"type": "function", "function": {
            "name": entry["name"],
            "description": _model_description(entry["name"], entry["description"]),
            "parameters": entry["parameters"]}})
    return schemas


def tool_counts() -> dict:
    """工具注册表计数（口径定义见 docs/tool-design-spec.md §4）。

    - static_local：tools_registry 静态定义的本地工具数（导入时定格）；
    - runtime_local：运行时 LOCAL_TOOLS 数（含 office_registry 合并的办公工具）；
    - connector_tools：连接器工具数（connectors/mcp_tools）；
    - executable_specs：build_robust_specs() 可执行规格总数（本地+连接器；
      分析运行时动态注册的 domestic_price.search 等另计入 robust_registered）；
    - robust_registered：tools_robust.ROBUST_TOOLS 当前注册数（含动态注册）；
    - model_visible：每 Agent 模型可见工具数（build_openai_tool_schemas）；
    - model_visible_max：单 Agent 可见数最大值——tool search 阈值判定口径。
    """
    from ..tools_robust import ROBUST_TOOLS
    specs = build_robust_specs()
    visible = {agent: len(build_openai_tool_schemas(agent)) for agent in KNOWN_AGENTS}
    return {
        "static_local": len(STATIC_LOCAL_TOOL_NAMES),
        "runtime_local": len(LOCAL_TOOLS),
        "connector_tools": len(_connector_tool_entries()),
        "browser_tools": len(_browser_tool_entries()),
        "executable_specs": len(specs),
        "robust_registered": len(ROBUST_TOOLS),
        "model_visible": visible,
        "model_visible_max": max(visible.values()) if visible else 0,
    }


def _rebuild_allowlist() -> dict:
    allowlist = {}
    for name, spec in LOCAL_TOOLS.items():
        for agent in spec["permission_scope"]:
            allowlist.setdefault(agent, []).append(name)
    for entry in _connector_tool_entries():
        for agent in entry["permission_scope"]:
            allowlist.setdefault(agent, []).append(entry["name"])
    for entry in _browser_tool_entries():
        for agent in entry["permission_scope"]:
            allowlist.setdefault(agent, []).append(entry["name"])
    return allowlist


AGENT_TOOL_ALLOWLIST = _rebuild_allowlist()

MCP_TOOL_SOURCES = {
    "cn-ecommerce-search": {"env": "CN_ECOMMERCE_MCP_URL", "enabled_by_default": False},
    "sorftime": {"env": "SORFTIME_MCP_URL", "enabled_by_default": False},
    "zoodata": {"env": "ZOODATA_MCP_URL", "enabled_by_default": False},
}

def mcp_health(source_id: str) -> dict:
    from ..sources.mcp_adapters import mcp_health as _h
    return _h(source_id)

def build_robust_specs():
    """把 LOCAL_TOOLS 转为 tools_robust.ToolSpec 列表（健壮性声明单一来源）。"""
    from ..tools_robust import ToolSpec
    specs = [ToolSpec(name=name, fn=spec["fn"], description=spec["description"],
                     timeout_s=spec["timeout_s"], max_retries=spec["max_retries"],
                     idempotent=spec["idempotent"],
                     permission_scope=tuple(spec["permission_scope"]),
                     category=spec["category"],
                     # 参数契约进网关校验（TOOL_PARAM_SCHEMAS 与模型可见
                     # schema 同源；缺此项时本地工具参数错误只能靠 fn 抛
                     # TypeError，错误分类退化为 tool_exception）
                     input_schema=TOOL_PARAM_SCHEMAS.get(name),
                     capability=(ROUTING_METADATA.get(name) or {}).get("capability", ""),
                     source_kind=(ROUTING_METADATA.get(name) or {}).get("source_kind", ""),
                     fallback_tools=tuple((ROUTING_METADATA.get(name) or {}).get("fallback_tools") or ()),
                     evidence_gain=float((ROUTING_METADATA.get(name) or {}).get("evidence_gain") or 0.0))
            for name, spec in LOCAL_TOOLS.items()]
    from ..connectors.mcp_tools import build_connector_tool_specs
    from ..browser_tools import build_browser_tool_specs
    return specs + build_connector_tool_specs() + build_browser_tool_specs()

def call_tool_robust(name: str, agent: str = "Supervisor", run_id: str = None, **kwargs):
    """经健壮包装器执行工具，返回 ToolResult（审计/重试/降级全程留痕）。"""
    from ..tools_robust import execute_tool
    return execute_tool(name, agent=agent, run_id=run_id, **kwargs)

def build_sdk_tools():
    """把注册表本地工具包装为 Agents SDK function tools（同一份定义）。"""
    from agents import function_tool
    tools=[]
    for name, spec in LOCAL_TOOLS.items():
        tools.append(function_tool(spec["fn"], name_override=name, description_override=spec["description"]))
    return tools
