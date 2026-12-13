
import os
# MCP 数据源骨架：配置环境变量后才探测，默认关，不伪造已接入。
MCP_SOURCES = {"cn-ecommerce-search":"CN_ECOMMERCE_MCP_URL","sorftime":"SORFTIME_MCP_URL","zoodata":"ZOODATA_MCP_URL"}

def mcp_health(source_id: str) -> dict:
    env = MCP_SOURCES.get(source_id)
    if not env or not os.environ.get(env):
        return {"source": source_id, "status": "not_configured", "detail": f"未配置 {env} 环境变量"}
    return {"source": source_id, "status": "available", "detail": "已配置端点（MVP 骨架，未发起真实 MCP 调用）"}
