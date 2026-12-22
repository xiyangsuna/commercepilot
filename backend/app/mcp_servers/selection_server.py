"""选品域 MCP server（P1b 全量）：选品/利润/品牌/数据源/Sorftime 工具。

工具由 base.build_server 按 registry 全量挂靠，执行复用 tools_robust
网关，证据硬门在 base 主闸执行。
"""
from __future__ import annotations

from . import base

mcp = base.build_server(
    "selection", "commercepilot-selection",
    "CommercePilot 电商工具（选品域）。规则：结论必须基于工具证据"
    "（source+data_time+content_hash 已随结果返回）；数据源未连接时"
    "结果会带 needs_config 状态，此时如实说明缺口，不要编造数字；"
    "写动作一律先出草稿、经人工审批后执行。")
