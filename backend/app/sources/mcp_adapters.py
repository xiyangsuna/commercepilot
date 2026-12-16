
import os
# MCP 数据源健康口径（统一实现，2026-12-15 agent-mapping-closure 3.3）：
# - sorftime：唯一实现在 sources/sorftime.py，本模块转调其 static_status()
#   （不发网络请求）。needs_key 语义：未配置 SORFTIME_KEY/SORFTIME_ACCOUNT_SK
#   即 needs_key——Sorftime 有默认端点且握手可达，不再以 SORFTIME_MCP_URL
#   是否配置判定 not_configured（旧口径与源注册表打架，已废弃）。
#   实时探活（握手+工具目录）走 sorftime.health()，本函数只给静态口径。
# - cn-ecommerce-search / zoodata：尚无客户端实现，配置端点后只回
#   available 并明示骨架状态，不伪造已接入。
MCP_SOURCES = {"cn-ecommerce-search": "CN_ECOMMERCE_MCP_URL",
               "sorftime": "SORFTIME_MCP_URL",
               "zoodata": "ZOODATA_MCP_URL"}


def mcp_health(source_id: str) -> dict:
    if source_id == "sorftime":
        from .sorftime import static_status
        st = static_status()
        return {"source": source_id, "status": st["status"], "detail": st["detail"]}
    env = MCP_SOURCES.get(source_id)
    if not env or not os.environ.get(env):
        return {"source": source_id, "status": "not_configured",
                "detail": f"未配置 {env} 环境变量"}
    return {"source": source_id, "status": "available",
            "detail": "已配置端点（MVP 骨架，未发起真实 MCP 调用）"}
