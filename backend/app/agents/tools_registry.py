
# 共享工具注册表：一份定义，SDK 节点与 LangGraph 节点共同消费。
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

def calc_profit_tool(price_cny: float, cost_cny: float) -> dict:
    return calc_profit(price_cny, cost_cny, price_cny*0.06, 0.08, 0.10, 0.08, 0.5, 10000)

def triage_ticket(text: str) -> dict:
    cat, hits, pols, path = classify(text)
    return {"category": cat, "matched_rules": hits, "policy_ids": pols, "handoff_path": path}

def analyze_selection(keyword: str, market: str = "both") -> dict:
    return analyze(keyword, market, 10000)

LOCAL_TOOLS = {
    "search_hotspots": {"fn": search_hotspots, "description": "按市场检索热点话题与证据"},
    "get_brand": {"fn": get_brand, "description": "查询品牌详情与竞品矩阵"},
    "calc_profit": {"fn": calc_profit_tool, "description": "利润测算：单件利润/毛利率/回本单量"},
    "triage_ticket": {"fn": triage_ticket, "description": "客服工单五类分流"},
    "analyze_selection": {"fn": analyze_selection, "description": "选品五维评分与 Go/No-Go"},
}

MCP_TOOL_SOURCES = {
    "cn-ecommerce-search": {"env": "CN_ECOMMERCE_MCP_URL", "enabled_by_default": False},
    "sorftime": {"env": "SORFTIME_MCP_URL", "enabled_by_default": False},
    "zoodata": {"env": "ZOODATA_MCP_URL", "enabled_by_default": False},
}

def mcp_health(source_id: str) -> dict:
    from ..sources.mcp_adapters import mcp_health as _h
    return _h(source_id)

def build_sdk_tools():
    """把注册表本地工具包装为 Agents SDK function tools（同一份定义）。"""
    from agents import function_tool
    tools=[]
    for name, spec in LOCAL_TOOLS.items():
        tools.append(function_tool(spec["fn"], name_override=name, description_override=spec["description"]))
    return tools
