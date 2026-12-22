"""复盘域 MCP server（P1b）：经营报表/办公问答/库存/订单异常巡检。"""
from __future__ import annotations

from . import base

mcp = base.build_server(
    "review", "commercepilot-review",
    "CommercePilot 电商工具（复盘域）。规则：复盘结论必须基于站内"
    "数据快照与工具证据（provenance 已随结果返回），数字溯源到"
    "证据引用；数据缺口如实标注，不编造经营数字。")
