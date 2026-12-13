# 共享工具注册表：一份定义，SDK 节点与 LangGraph 节点共同消费。
# v0.3：每工具补健壮性声明（超时/重试/幂等/权限域/类别），执行经
# tools_robust 包装器；旧接口（LOCAL_TOOLS fn/description、build_sdk_tools）保持兼容。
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

# 权限域：Agent → 工具白名单（Supervisor 为编排者，可调全部感知/执行工具）
LOCAL_TOOLS = {
    "search_hotspots": {"fn": search_hotspots, "description": "按市场检索热点话题与证据",
        "timeout_s": 10.0, "max_retries": 2, "idempotent": False,
        "permission_scope": ("Supervisor", "Scout", "Trend"), "category": "perception"},
    "get_brand": {"fn": get_brand, "description": "查询品牌详情与竞品矩阵",
        "timeout_s": 10.0, "max_retries": 2, "idempotent": False,
        "permission_scope": ("Supervisor", "Brand"), "category": "perception"},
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
        "permission_scope": ("Supervisor", "Scout"), "category": "perception"},
    "list_brands": {"fn": list_brands_tool, "description": "按市场列出品牌 SOV 排行",
        "timeout_s": 10.0, "max_retries": 2, "idempotent": False,
        "permission_scope": ("Supervisor", "Brand"), "category": "perception"},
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
}

def build_openai_tool_schemas(agent_name: str = None) -> list:
    """按 Agent 权限域过滤的 OpenAI function-calling 工具清单。"""
    schemas = []
    for name, spec in LOCAL_TOOLS.items():
        if agent_name and spec["permission_scope"] and agent_name not in spec["permission_scope"]:
            continue
        schemas.append({"type": "function", "function": {
            "name": name, "description": spec["description"],
            "parameters": TOOL_PARAM_SCHEMAS.get(name, {"type": "object", "properties": {}})}})
    return schemas

AGENT_TOOL_ALLOWLIST = {}
for _name, _spec in LOCAL_TOOLS.items():
    for _agent in _spec["permission_scope"]:
        AGENT_TOOL_ALLOWLIST.setdefault(_agent, []).append(_name)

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
                     category=spec["category"])
            for name, spec in LOCAL_TOOLS.items()]
    from ..connectors.mcp_tools import build_connector_tool_specs
    return specs + build_connector_tool_specs()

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
