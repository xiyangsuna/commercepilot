"""客服域 MCP server（P1b）：triage 分流、连接器状态、工单草稿与发送类。

triage_ticket 入白名单（P0 白名单拒绝绕行修复）；发送类写工具
approval_mode=prompt，草稿→批准→发送，绝不直发客户。
"""
from __future__ import annotations

from . import base

mcp = base.build_server(
    "support", "commercepilot-support",
    "CommercePilot 电商工具（客服域）。规则：先 triage 分流再起草"
    "回复；回复一律先出草稿、经人工审批后发送，绝不直接发送给"
    "客户；连接器/快递未配置时结果带 needs_config，如实说明缺口；"
    "结论必须基于工具证据（provenance 已随结果返回）。")
