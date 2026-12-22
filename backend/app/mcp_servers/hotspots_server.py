"""热点域 MCP server（P1b）：热点检索、天气、POI。"""
from __future__ import annotations

from . import base

mcp = base.build_server(
    "hotspots", "commercepilot-hotspots",
    "CommercePilot 电商工具（热点域）。规则：热点结论必须引用工具"
    "证据（provenance 已随结果返回）；数据源未连接时结果带 "
    "needs_config，如实说明缺口，不要编造热点数字。")
