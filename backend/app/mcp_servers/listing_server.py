"""上架域 MCP server（P1b）：草稿交付 + browser/freefall 平台执行通道。

写工具（点击/填写/桌面动作/草稿交付）approval_mode=prompt，经审批
桥批准后执行确切动作；预览类工具零副作用。
"""
from __future__ import annotations

from . import base

mcp = base.build_server(
    "listing", "commercepilot-listing",
    "CommercePilot 电商工具（上架域）。规则：上架/改价/平台操作类"
    "写动作必须先出草稿、经人工审批后执行，绝不直发平台；浏览器/"
    "桌面通道未就绪时结果带 needs_config，如实说明缺口；结论必须"
    "基于工具证据（provenance 已随结果返回）。")
