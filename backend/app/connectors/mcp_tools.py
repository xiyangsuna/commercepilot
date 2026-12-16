"""连接器 MCP 工具定义：按工具注册表规范，经 tools_robust 健壮层执行。

协调者合并点：在 agents/tools_registry.build_robust_specs() 中并入
build_connector_tool_specs()，并把 MCP_TOOL_DESCRIPTORS 暴露给 MCP
客户端（工具名/描述/inputSchema 与 ToolSpec 一一对应）。

权限域：发送类（execution）限 Supervisor/Reporter/Support；
审批请求（collaboration）限 Supervisor/Support/Selector；
查询类（perception）限 Supervisor/Scout/Trend/Selector/Support。
写工具 idempotent=True：同幂等键重复发送去重。
"""
from . import approvals
from .base import NotifyMessage
from .registry import get_connector, list_connector_status
from .weather import query_weather as _query_weather
from .domestic_mcp import query_amap_poi as _query_amap_poi
from .domestic_mcp import query_express as _query_express

_SEND_SCOPE = ("Supervisor", "Reporter", "Support")
_APPROVAL_SCOPE = ("Supervisor", "Support", "Selector")
_QUERY_SCOPE = ("Supervisor", "Scout", "Trend", "Selector", "Support", "Brand")


def _send_card(platform: str, title: str, body: str = "", link_url: str = "") -> dict:
    conn = get_connector(platform)
    result = conn.notify(NotifyMessage(title=title, body=body, link_url=link_url))
    return result.to_dict()


def send_dingtalk_card(title: str, body: str = "", link_url: str = "") -> dict:
    return _send_card("dingtalk", title, body, link_url)


def send_feishu_card(title: str, body: str = "", link_url: str = "") -> dict:
    return _send_card("feishu", title, body, link_url)


def send_wecom_message(title: str, body: str = "", link_url: str = "") -> dict:
    return _send_card("wecom", title, body, link_url)


def send_webhook_message(title: str, body: str = "", link_url: str = "") -> dict:
    return _send_card("generic_webhook", title, body, link_url)


def request_approval(kind: str, ref_id: str, title: str, summary: str,
                     detail: str = "", gate: str = "",
                     callback_base_url: str = "") -> dict:
    req = approvals.create_approval(kind, ref_id, title, summary,
                                    detail=detail, gate=gate)
    approvals.send_approval_cards(req, callback_base_url=callback_base_url)
    return {"approval": req.to_dict()}


def query_connector_status() -> dict:
    from .domestic_mcp import list_domestic_mcp_status
    from .freefall_connector import freefall_status
    status = list_connector_status()
    status["domestic_mcp"] = list_domestic_mcp_status()
    status["freefall"] = freefall_status()
    return status


def query_weather(city: str = "杭州") -> dict:
    return _query_weather(city)


def query_amap_poi(keyword: str, city: str = "") -> dict:
    return _query_amap_poi(keyword, city)


def query_express(tracking_no: str, phone: str = "") -> dict:
    return _query_express(tracking_no, phone)


_SEND_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string", "description": "卡片/消息标题"},
        "body": {"type": "string", "description": "Markdown 正文"},
        "link_url": {"type": "string", "description": "可选详情链接"},
    },
    "required": ["title"],
}

MCP_TOOL_DESCRIPTORS = [
    {"name": "send_dingtalk_card", "description": "向钉钉群发送消息卡片（需 DINGTALK_WEBHOOK_URL）",
     "inputSchema": _SEND_SCHEMA},
    {"name": "send_feishu_card", "description": "向飞书群发送交互卡片（需 FEISHU_WEBHOOK_URL）",
     "inputSchema": _SEND_SCHEMA},
    {"name": "send_wecom_message", "description": "向企业微信群发送 markdown 消息（需 WECOM_WEBHOOK_URL）",
     "inputSchema": _SEND_SCHEMA},
    {"name": "send_webhook_message", "description": "向通用 Webhook 发送结构化消息（需 GENERIC_WEBHOOK_URL）",
     "inputSchema": _SEND_SCHEMA},
    {"name": "request_approval",
     "description": "创建审批请求并向已配置平台发审批卡片（客服工单/开店流水线门/自定义）",
     "inputSchema": {"type": "object", "properties": {
         "kind": {"type": "string", "enum": ["support_ticket", "pipeline_gate", "custom"]},
         "ref_id": {"type": "string"}, "title": {"type": "string"},
         "summary": {"type": "string"}, "detail": {"type": "string"},
         "gate": {"type": "string"}, "callback_base_url": {"type": "string"}},
         "required": ["kind", "ref_id", "title", "summary"]}},
    {"name": "query_connector_status", "description": "查询全部连接器与国内 MCP 注册表状态",
     "inputSchema": {"type": "object", "properties": {}}},
    {"name": "query_weather", "description": "查询城市天气（Open-Meteo 免密钥真实数据）",
     "inputSchema": {"type": "object", "properties": {
         "city": {"type": "string", "default": "杭州"}}}},
    {"name": "query_amap_poi", "description": "高德 POI 文本搜索（需 AMAP_MAPS_API_KEY）",
     "inputSchema": {"type": "object", "properties": {
         "keyword": {"type": "string"}, "city": {"type": "string"}},
         "required": ["keyword"]}},
    {"name": "query_express", "description": "快递轨迹查询（需 KUAIDI100_API_KEY，顺丰需手机号后四位）",
     "inputSchema": {"type": "object", "properties": {
         "tracking_no": {"type": "string"}, "phone": {"type": "string"}},
         "required": ["tracking_no"]}},
]

_TOOL_FNS = {
    "send_dingtalk_card": (send_dingtalk_card, _SEND_SCOPE, "execution", True),
    "send_feishu_card": (send_feishu_card, _SEND_SCOPE, "execution", True),
    "send_wecom_message": (send_wecom_message, _SEND_SCOPE, "execution", True),
    "send_webhook_message": (send_webhook_message, _SEND_SCOPE, "execution", True),
    "request_approval": (request_approval, _APPROVAL_SCOPE, "collaboration", True),
    "query_connector_status": (query_connector_status, _QUERY_SCOPE, "perception", False),
    "query_weather": (query_weather, _QUERY_SCOPE, "perception", False),
    "query_amap_poi": (query_amap_poi, _QUERY_SCOPE, "perception", False),
    "query_express": (query_express, _QUERY_SCOPE, "perception", False),
}


def _descriptor_annotations(name: str) -> dict:
    """MCP safety annotations（Freefall MCP 模式）：发送类为站外
    commit（MCP 面经审批门），查询类为 read。"""
    _fn, _scope, category, idempotent = _TOOL_FNS[name]
    is_send = name.startswith("send_")
    return {"readOnlyHint": category == "perception",
            "destructiveHint": is_send,
            "idempotentHint": bool(idempotent),
            "side_effect": "commit" if is_send else
            ("draft" if name == "request_approval" else "read"),
            "risk_level": "medium" if is_send else "low",
            "approval_required": is_send,
            "safety_gate": "approval+dry_run_preview+decider_risk"
            if is_send else "gateway"}


for _d in MCP_TOOL_DESCRIPTORS:
    _d["annotations"] = _descriptor_annotations(_d["name"])

# Freefall 连接器工具（桌面电脑操作，经 MCP 协议接入 Freefall MCP
# server）：描述符与规格同源于 freefall_connector，与连接器工具
# 一并注册进工具网关（写动作 approval_required + 白名单 + 证据）。
from .freefall_connector import FREEFALL_MCP_DESCRIPTORS as _FF_DESCRIPTORS
from .freefall_connector import build_freefall_tool_specs as _build_ff_specs

MCP_TOOL_DESCRIPTORS = MCP_TOOL_DESCRIPTORS + list(_FF_DESCRIPTORS)


def build_connector_tool_specs():
    """返回 tools_robust.ToolSpec 列表（协调者并入 build_robust_specs）。"""
    from ..tools_robust import ToolSpec
    desc = {d["name"]: d["description"] for d in MCP_TOOL_DESCRIPTORS}
    specs = []
    for name, (fn, scope, category, idempotent) in _TOOL_FNS.items():
        ann = _descriptor_annotations(name)
        specs.append(ToolSpec(
            name=name, fn=fn, description=desc[name],
            timeout_s=15.0, max_retries=2, idempotent=idempotent,
            permission_scope=tuple(scope), category=category,
            side_effect=ann["side_effect"], risk_level=ann["risk_level"],
            input_schema=next(d["inputSchema"] for d in MCP_TOOL_DESCRIPTORS
                              if d["name"] == name),
            result_provenance="connectors.mcp_tools"))
    return specs + _build_ff_specs()


def register_connector_tools() -> list:
    """直接注册进 tools_robust.ROBUST_TOOLS（测试/独立运行用）。"""
    from ..tools_robust import register_tool
    specs = build_connector_tool_specs()
    for s in specs:
        register_tool(s)
    return [s.name for s in specs]
