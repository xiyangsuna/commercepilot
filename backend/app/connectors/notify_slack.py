"""Slack 适配器：官方 Incoming Webhook + Block Kit + Interactivity 回调。

借用（官方 SDK）：slack_sdk 3.51.0（MIT，slackapi/python-slack-sdk）——
WebhookClient 发送（含官方重试处理器）、models.blocks 构建 Block Kit、
SignatureVerifier 做 v0 签名校验。本模块只写薄适配（消息映射/结果归一）。

官方要点：
- webhook: https://hooks.slack.com/services/T.../B.../xxx（URL 本身即凭据）
- 发送成功响应：HTTP 200 纯文本 "ok"；限流约 1 条/秒（可短时突发）
- Block Kit 按钮带 value 时，点击经 App 的 Interactivity Request URL
  回调（form 字段 payload=JSON），请求头 X-Slack-Signature /
  X-Slack-Request-Timestamp 做 v0 HMAC-SHA256 校验（5 分钟窗口）
- 未配置 Signing Secret 时审批按钮降级为 URL 按钮（签名 URL 站内审批）
"""
import json
import urllib.parse

from .base import ConnectorError
from .connector_base import (CAT_AUTH, CAT_BAD_REQUEST, ConfigField,
                             InboundEvent, OutboundMessage, PlatformConnector,
                             TaskRequest, classify_http, result_fail,
                             result_ok)

try:
    from slack_sdk.models.blocks import (ActionsBlock, ButtonElement,
                                         HeaderBlock, SectionBlock)
    from slack_sdk.signature import SignatureVerifier
    from slack_sdk.webhook import WebhookClient
    from slack_sdk.http_retry.builtin_handlers import (
        ConnectionErrorRetryHandler, RateLimitErrorRetryHandler)
    _SDK_OK = True
except ImportError:  # pragma: no cover
    _SDK_OK = False

_COLORS = {"info": "#2f7cf6", "warning": "#e8a13a", "critical": "#d64545"}


def _blocks_for(msg: OutboundMessage) -> list:
    blocks = [HeaderBlock(text=msg.title[:150])]
    if msg.body:
        blocks.append(SectionBlock(text=msg.body[:2900]))
    if msg.fields:
        fields = [f"*{k}*\n{v}" for k, v in msg.fields[:10]]
        blocks.append(SectionBlock(fields=fields))
    if msg.link_url:
        blocks.append(ActionsBlock(elements=[
            ButtonElement(text="查看详情", url=msg.link_url, style="primary")]))
    return blocks


def _approval_blocks(task: TaskRequest, callback_mode: bool) -> list:
    blocks = [HeaderBlock(text=f"待审批：{task.title}"[:150]),
              SectionBlock(text=(task.summary or "")[:2900])]
    if task.detail:
        blocks.append(SectionBlock(text=task.detail[:2900]))
    blocks.append(SectionBlock(text=f"审批单号：`{task.task_id}`"))
    if callback_mode:
        elements = [
            ButtonElement(text="批准", style="primary",
                          action_id="cp_approve",
                          value=f"{task.task_id}:approve"),
            ButtonElement(text="驳回", style="danger",
                          action_id="cp_reject",
                          value=f"{task.task_id}:reject"),
        ]
    else:
        elements = [
            ButtonElement(text="批准", style="primary", url=task.approve_url),
            ButtonElement(text="驳回", style="danger", url=task.reject_url),
        ]
    blocks.append(ActionsBlock(elements=elements))
    return blocks


class SlackConnector(PlatformConnector):
    platform_id = "slack"
    label = "Slack"
    group = "国际"
    borrow = {
        "adopted": "slack_sdk 3.51.0（Slack 官方 SDK）",
        "repo": "https://github.com/slackapi/python-slack-sdk",
        "license": "MIT",
        "integration": "WebhookClient 发送 + Block Kit 模型 + SignatureVerifier 验签 + 官方重试处理器；本模块仅做消息映射与结果归一",
    }

    def config_fields(self) -> list:
        return [
            ConfigField("SLACK_WEBHOOK_URL", "Incoming Webhook 地址", required=True,
                        secret=True, placeholder="https://hooks.slack.com/services/...",
                        help="Slack App → Incoming Webhooks 启用后生成，绑定目标频道"),
            ConfigField("SLACK_SIGNING_SECRET", "Signing Secret（审批回调验签）",
                        secret=True, help="Slack App → Basic Information → Signing Secret；填了才启用按钮回调审批，并需在 Interactivity 设置 Request URL"),
        ]

    def capabilities(self) -> dict:
        return {"send_text": True, "send_card": True,
                "approval_mode": "callback_or_link", "approval_callback": True,
                "create_task": True,
                "rate_limit_note": "Incoming Webhook 约 1 条/秒（可短时突发）"}

    def _client(self, cfg: dict):
        retry_handlers = [
            ConnectionErrorRetryHandler(max_retry_count=2),
            RateLimitErrorRetryHandler(max_retry_count=2),
        ]
        return WebhookClient(cfg["SLACK_WEBHOOK_URL"], timeout=8,
                             retry_handlers=retry_handlers)

    def _send_blocks(self, cfg: dict, text: str, blocks: list) -> dict:
        if not _SDK_OK:
            return self._record(result_fail(
                self.platform_id, "slack_sdk 不可用，请检查后端依赖",
                category=CAT_BAD_REQUEST))
        guard = self._guard(cfg)
        if guard:
            return guard
        url = cfg["SLACK_WEBHOOK_URL"]
        try:
            resp = self._client(cfg).send_dict(
                {"text": text, "blocks": [b.to_dict() for b in blocks]})
        except Exception as e:  # SDK 传输异常归一为中文分类（不落密钥）
            cat, retryable, action = classify_http(None, str(e.__class__.__name__))
            return self._record(result_fail(
                self.platform_id, f"Slack 发送失败：{cat}，{action}",
                category=cat, retryable=retryable, target=self._target(url)))
        body = (resp.body or "").strip()
        if resp.status_code == 200 and body == "ok":
            return self._record(result_ok(
                self.platform_id, platform_code=200, target=self._target(url)))
        cat, retryable, action = classify_http(resp.status_code, body, body)
        if body in ("invalid_token", "no_service", "channel_not_found",
                    "action_prohibited"):
            cat, retryable = CAT_AUTH, False
        return self._record(result_fail(
            self.platform_id,
            f"Slack 返回 {body or resp.status_code}：{cat}，{action}",
            category=cat, retryable=retryable,
            platform_code=body or resp.status_code, target=self._target(url)))

    def send_message(self, cfg: dict, msg: OutboundMessage) -> dict:
        return self._send_blocks(cfg, msg.title, _blocks_for(msg))

    def create_task(self, cfg: dict, task: TaskRequest) -> dict:
        callback_mode = bool(str(cfg.get("SLACK_SIGNING_SECRET") or "").strip())
        if not callback_mode and not (task.approve_url and task.reject_url):
            return self._record(result_fail(
                self.platform_id,
                "Slack 审批需要 Signing Secret（回调模式）或签名审批 URL（链接模式）",
                category=CAT_BAD_REQUEST))
        r = self._send_blocks(cfg, f"待审批：{task.title}",
                              _approval_blocks(task, callback_mode))
        r["approval_mode"] = "callback" if callback_mode else "link"
        return r

    def handle_callback(self, cfg: dict, headers: dict,
                        raw_body: bytes) -> InboundEvent:
        secret = str(cfg.get("SLACK_SIGNING_SECRET") or "").strip()
        if secret:
            verifier = SignatureVerifier(secret)
            if not verifier.is_valid_request(raw_body, headers or {}):
                raise ConnectorError("Slack 回调签名校验失败")
        text = (raw_body or b"").decode("utf-8", "replace")
        payload = {}
        if text.startswith("payload=") or "payload=" in text:
            qs = urllib.parse.parse_qs(text)
            try:
                payload = json.loads((qs.get("payload") or ["{}"])[0])
            except ValueError:
                payload = {}
        else:
            try:
                payload = json.loads(text or "{}")
            except ValueError:
                payload = {}
        if payload.get("type") == "url_verification":
            return InboundEvent(event_type="challenge", platform=self.platform_id,
                                response={"challenge": payload.get("challenge", "")},
                                detail="Slack URL 校验")
        actions = payload.get("actions") or []
        if not actions:
            return InboundEvent(event_type="ignored", platform=self.platform_id,
                                detail="非按钮回调，已忽略")
        value = str(actions[0].get("value") or "")
        if ":" not in value:
            return InboundEvent(event_type="ignored", platform=self.platform_id,
                                detail="按钮值不含审批信息，已忽略")
        task_id, decision = value.rsplit(":", 1)
        if decision not in ("approve", "reject"):
            return InboundEvent(event_type="ignored", platform=self.platform_id,
                                detail="按钮动作非法，已忽略")
        user = payload.get("user") or {}
        actor = str(user.get("username") or user.get("id") or "slack-user")
        return InboundEvent(event_type="approval_decision",
                            platform=self.platform_id, task_id=task_id,
                            decision=decision, actor=actor,
                            response={"text": "已收到审批结果，正在处理"},
                            raw_summary=f"slack action {decision}")
