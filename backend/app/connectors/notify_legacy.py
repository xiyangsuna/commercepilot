"""既有四家连接器的平面适配（钉钉/飞书/企业微信群机器人/通用 Webhook）。

薄封装：委托既有 Connector 实现（签名/卡片/回调逻辑不变），只做
配置注入（配置中心 cfg → Connector.apply_config）与结果归一，
使四家进入统一连接器平面（connect_test/send_message/create_task/
sync_status/handle_callback）。
"""
import json

from .base import (ApprovalRequest, ConnectorError, NotifyMessage)
from .connector_base import (CAT_AUTH, CAT_BAD_REQUEST, CAT_NETWORK,
                             CAT_NOT_CONFIGURED, ConfigField, InboundEvent,
                             OutboundMessage, PlatformConnector, TaskRequest,
                             result_fail, result_ok)
from .registry import get_connector


def _normalize(platform: str, send_result) -> dict:
    d = send_result.to_dict()
    if d["ok"]:
        return result_ok(platform, detail=d["detail"],
                         platform_code=d["platform_code"],
                         attempts=d["attempts"], target=d["target"])
    status = d["status"]
    if status == "needs_config":
        return result_fail(platform, d["detail"], category=CAT_NOT_CONFIGURED,
                           retryable=False, status="needs_config",
                           attempts=d["attempts"], missing=[])
    detail = d["detail"] or ""
    if "sign" in detail.lower() or "token" in detail.lower() \
            or "校验" in detail:
        cat, retryable = CAT_AUTH, False
    elif "传输错误" in detail or "对方返回 5" in detail:
        cat, retryable = CAT_NETWORK, True
    else:
        cat, retryable = CAT_BAD_REQUEST, False
    return result_fail(platform, detail, category=cat, retryable=retryable,
                       platform_code=d["platform_code"],
                       attempts=d["attempts"], target=d["target"])


class _LegacyAdapter(PlatformConnector):
    connector_id = ""
    approval_mode_value = "link"

    def _conn(self, cfg: dict):
        return get_connector(self.connector_id, config=cfg or {})

    def _msg(self, msg: OutboundMessage) -> NotifyMessage:
        return NotifyMessage(title=msg.title, body=msg.body,
                             link_url=msg.link_url, fields=list(msg.fields),
                             kind=msg.kind)

    def send_message(self, cfg: dict, msg: OutboundMessage) -> dict:
        guard = self._guard(cfg)
        if guard:
            return guard
        return self._record(_normalize(self.platform_id,
                                       self._conn(cfg).notify(self._msg(msg))))

    def create_task(self, cfg: dict, task: TaskRequest) -> dict:
        guard = self._guard(cfg)
        if guard:
            return guard
        req = ApprovalRequest(id=task.task_id, kind="custom",
                              ref_id=task.ref_id or task.task_id,
                              title=task.title, summary=task.summary,
                              detail=task.detail)
        r = _normalize(self.platform_id, self._conn(cfg).send_approval_card(
            req, task.approve_url, task.reject_url))
        r["approval_mode"] = self.approval_mode_value
        return self._record(r)

    def handle_callback(self, cfg: dict, headers: dict,
                        raw_body: bytes) -> InboundEvent:
        conn = self._conn(cfg)
        try:
            body = json.loads((raw_body or b"").decode("utf-8", "replace") or "{}")
        except ValueError:
            body = {}
        if self.platform_id == "feishu":
            challenge = conn.challenge_response(body)
            if challenge is not None:
                return InboundEvent(event_type="challenge",
                                    platform=self.platform_id,
                                    response=challenge, detail="飞书 URL 校验")
        decision = conn.parse_callback(headers or {}, body)
        if decision is None:
            resp = None
            if self.platform_id == "dingtalk":
                resp = {"msgtype": "text",
                        "text": {"content": "CommercePilot：收到（非审批指令，已忽略）"}}
            return InboundEvent(event_type="ignored", platform=self.platform_id,
                                detail="非审批决策回调，已忽略", response=resp)
        resp = None
        if self.platform_id == "dingtalk":
            resp = {"msgtype": "text",
                    "text": {"content": "CommercePilot：已处理"}}
        return InboundEvent(event_type="approval_decision",
                            platform=self.platform_id,
                            task_id=decision.approval_id,
                            decision=decision.decision,
                            actor=decision.approver, response=resp,
                            raw_summary=f"{self.platform_id} callback")


class DingTalkPlaneAdapter(_LegacyAdapter):
    platform_id = "dingtalk"
    connector_id = "dingtalk"
    label = "钉钉"
    group = "国内"
    approval_mode_value = "link"
    borrow = {"adopted": "钉钉官方自定义机器人 Webhook（既有实现）",
              "repo": "https://open.dingtalk.com/document/robots/custom-robot-access",
              "license": "官方文档",
              "integration": "既有适配器平面封装；MCP 工具面可选 im-mcp/钉钉 MCP 广场（非通知通道）"}

    def config_fields(self) -> list:
        return [
            ConfigField("DINGTALK_WEBHOOK_URL", "机器人 Webhook 地址",
                        required=True, secret=True,
                        help="群设置 → 智能群助手 → 添加机器人 → 自定义"),
            ConfigField("DINGTALK_SECRET", "加签密钥（SEC 开头）", secret=True),
            ConfigField("DINGTALK_OUTGOING_TOKEN", "出站回调 Token", secret=True,
                        help="出站机器人回调校验（@机器人发「批准 单号」）"),
        ]

    def capabilities(self) -> dict:
        return {"send_text": True, "send_card": True,
                "approval_mode": "link", "approval_callback": True,
                "create_task": True,
                "rate_limit_note": "机器人约 20 条/分钟"}


class FeishuPlaneAdapter(_LegacyAdapter):
    platform_id = "feishu"
    connector_id = "feishu"
    label = "飞书"
    group = "国内"
    approval_mode_value = "callback"
    borrow = {"adopted": "飞书官方自定义机器人 Webhook + 交互卡片回调（既有实现）",
              "repo": "https://open.feishu.cn/document/client-docs/bot-v3/add-custom-bot",
              "license": "官方文档",
              "integration": "既有适配器平面封装；官方 lark-openapi-mcp（MIT）登记为 Agent 工具面可选"}

    def config_fields(self) -> list:
        return [
            ConfigField("FEISHU_WEBHOOK_URL", "机器人 Webhook 地址",
                        required=True, secret=True,
                        help="群设置 → 群机器人 → 添加自定义机器人"),
            ConfigField("FEISHU_SECRET", "签名密钥", secret=True),
            ConfigField("FEISHU_VERIFICATION_TOKEN", "回调 Verification Token",
                        secret=True, help="自建应用事件订阅配置；卡片回调必需"),
            ConfigField("FEISHU_ENCRYPT_KEY", "回调 Encrypt Key", secret=True),
        ]

    def capabilities(self) -> dict:
        return {"send_text": True, "send_card": True,
                "approval_mode": "callback", "approval_callback": True,
                "create_task": True,
                "rate_limit_note": "机器人 100 条/分钟、5 条/秒"}


class WeComPlaneAdapter(_LegacyAdapter):
    platform_id = "wecom"
    connector_id = "wecom"
    label = "企业微信（群机器人）"
    group = "国内"
    approval_mode_value = "link"
    borrow = {"adopted": "企业微信官方群机器人 Webhook（既有实现）",
              "repo": "https://developer.work.weixin.qq.com/document/path/91770",
              "license": "官方文档",
              "integration": "既有适配器平面封装；需按钮回调时改用企业微信应用消息"}

    def config_fields(self) -> list:
        return [
            ConfigField("WECOM_WEBHOOK_URL", "群机器人 Webhook 地址",
                        required=True, secret=True,
                        help="群聊 → 群机器人 → 添加机器人获取"),
        ]

    def capabilities(self) -> dict:
        return {"send_text": True, "send_card": True,
                "approval_mode": "link", "approval_callback": False,
                "create_task": True,
                "rate_limit_note": "机器人 20 条/分钟"}


class GenericWebhookPlaneAdapter(_LegacyAdapter):
    platform_id = "generic_webhook"
    connector_id = "generic_webhook"
    label = "通用 Webhook"
    group = "通用"
    approval_mode_value = "callback_or_link"
    borrow = {"adopted": "自有 HMAC 签名协议（既有实现）+ JSON 模板渲染",
              "repo": "docs/connectors/generic-webhook.md",
              "license": "本项目",
              "integration": "既有适配器平面封装；模板占位 {{title}}/{{body}}/{{kind}}/{{link_url}}/{{fields}}"}

    def config_fields(self) -> list:
        return [
            ConfigField("GENERIC_WEBHOOK_URL", "目标 URL", required=True,
                        secret=True),
            ConfigField("GENERIC_WEBHOOK_SECRET", "签名密钥", secret=True,
                        help="附 HMAC-SHA256 签名头，接收方按文档验签"),
            ConfigField("GENERIC_WEBHOOK_TEMPLATE", "JSON 模板（可选）",
                        input_type="textarea",
                        placeholder='{"text":"{{title}}\\n{{body}}"}',
                        help="占位符 {{title}}/{{body}}/{{kind}}/{{link_url}}/{{fields}}"),
        ]

    def capabilities(self) -> dict:
        return {"send_text": True, "send_card": True,
                "approval_mode": "callback_or_link", "approval_callback": True,
                "create_task": True, "rate_limit_note": "由接收方决定"}


LEGACY_ADAPTERS = (DingTalkPlaneAdapter, FeishuPlaneAdapter,
                   WeComPlaneAdapter, GenericWebhookPlaneAdapter)
