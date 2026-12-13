"""国内平台连接器层（模块 E）：钉钉/飞书/企业微信/通用 Webhook + 国内 MCP。

路由由协调者在 app.main 中 include_router 接线（本模块不改 main.py）：
    from .connectors import router as _connectors_router
    app.include_router(_connectors_router)
MCP 工具由协调者在 agents/tools_registry.build_robust_specs 中并入
build_connector_tool_specs()。
"""
from .router import router
from .mcp_tools import (MCP_TOOL_DESCRIPTORS, build_connector_tool_specs,
                        register_connector_tools)
from .service import (connector_status, push_analysis_report,
                      push_hotspot_daily, request_pipeline_approval,
                      request_support_approval)

__all__ = ["router", "MCP_TOOL_DESCRIPTORS", "build_connector_tool_specs",
           "register_connector_tools", "connector_status",
           "push_analysis_report", "push_hotspot_daily",
           "request_pipeline_approval", "request_support_approval"]
