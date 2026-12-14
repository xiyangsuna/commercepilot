"""Microsoft Teams 适配器：Workflows Webhook + Adaptive Card。

背景（2026-12-14 核实）：Office 365 Connectors（含连接器式 Incoming
Webhook）已于 2026 年 5 月退役，现行路径为 Teams 的 Workflows 应用
（Power Automate）「When a Teams webhook request is received」触发器。
Workflows webhook 支持 Adaptive Card 与 MessageCard 载荷；MessageCard 的
HTTP POST 按钮不可用，Adaptive Card 经 webhook 仅支持 Action.OpenUrl
等非提交动作（Action.Submit 需 Bot 框架）——故审批降级为签名 URL 链接
按钮并明示。

借用核查（自研薄适配的依据）：
- pymsteams 0.2.5（Apache-2.0，436★）：仅构建旧连接器 MessageCard，
  目标通道已退役且不支持 Adaptive Card；
- botbuilder（Microsoft Bot Framework，MIT）：需 Azure Bot 注册与
  Bot 通道长连接，通知/链接审批场景过重。
无成熟项目覆盖 Workflows webhook + Adaptive Card 链接审批，薄适配。

官方要点：POST JSON 到 workflow URL；卡片载荷形如
{"type":"message","attachments":[{"contentType":
"application/vnd.microsoft.card.adaptive","content":{...}}]}；
消息上限 28KB；成功返回 200/202。
"""
from .connector_base import (CAT_BAD_REQUEST, ConfigField, InboundEvent,
                             OutboundMessage, PlatformConnector, TaskRequest,
                             classify_http, result_fail, result_ok)
from .http_client import post_json

MAX_BYTES = 28 * 1024


def build_adaptive_card(msg: OutboundMessage) -> dict:
    body = [{"type": "TextBlock", "text": msg.title, "weight": "Bolder",
             "size": "Medium", "wrap": True}]
    if msg.body:
        body.append({"type": "TextBlock", "text": msg.body, "wrap": True})
    if msg.fields:
        body.append({"type": "FactSet", "facts": [
            {"title": str(k), "value": str(v)} for k, v in msg.fields[:20]]})
    card = {"type": "AdaptiveCard", "version": "1.4", "body": body}
    if msg.link_url:
        card["actions"] = [{"type": "Action.OpenUrl", "title": "查看详情",
                            "url": msg.link_url}]
    return card


def build_approval_card(task: TaskRequest) -> dict:
    body = [{"type": "TextBlock", "text": f"待审批：{task.title}",
             "weight": "Bolder", "size": "Medium", "wrap": True},
            {"type": "TextBlock", "text": task.summary or "", "wrap": True}]
    if task.detail:
        body.append({"type": "TextBlock", "text": task.detail, "wrap": True})
    body.append({"type": "FactSet", "facts": [
        {"title": "审批单号", "value": task.task_id}]})
    body.append({"type": "TextBlock",
                 "text": "Teams Webhook 卡片不支持站内按钮回调，点击下方按钮跳转站内审批（链接含签名，24 小时有效）。",
                 "wrap": True, "isSubtle": True})
    return {"type": "AdaptiveCard", "version": "1.4", "body": body,
            "actions": [
                {"type": "Action.OpenUrl", "title": "批准",
                 "url": task.approve_url},
                {"type": "Action.OpenUrl", "title": "驳回",
                 "url": task.reject_url}]}


def wrap_message(card: dict) -> dict:
    return {"type": "message", "attachments": [{
        "contentType": "application/vnd.microsoft.card.adaptive",
        "contentUrl": None, "content": card}]}


class TeamsConnector(PlatformConnector):
    platform_id = "teams"
    label = "Microsoft Teams"
    group = "国际"
    borrow = {
        "adopted": "官方 Workflows Webhook + Adaptive Card 薄适配",
        "repo": "https://learn.microsoft.com/microsoftteams/platform/webhooks-and-connectors/how-to/add-incoming-webhook",
        "license": "官方文档",
        "integration": "候选核查：pymsteams（Apache-2.0，仅旧连接器 MessageCard，通道已于 2026-05 退役）；botbuilder（MIT，需 Azure Bot 注册与长连接，通知场景过重）；无成熟项目覆盖 Workflows 链接审批，薄适配",
    }

    def config_fields(self) -> list:
        return [
            ConfigField("TEAMS_WEBHOOK_URL", "Workflows Webhook 地址",
                        required=True, secret=True,
                        help="Teams 频道 → Workflows →「Send webhook alerts to a channel」模板生成（旧连接器 Webhook 已退役）"),
        ]

    def capabilities(self) -> dict:
        return {"send_text": True, "send_card": True,
                "approval_mode": "link", "approval_callback": False,
                "create_task": True,
                "rate_limit_note": "消息上限 28KB；触发器并发约 1000"}

    def _send_card(self, cfg: dict, card: dict) -> dict:
        guard = self._guard(cfg)
        if guard:
            return guard
        url = cfg["TEAMS_WEBHOOK_URL"]
        payload = wrap_message(card)
        import json as _json
        if len(_json.dumps(payload, ensure_ascii=False).encode()) > MAX_BYTES:
            return self._record(result_fail(
                self.platform_id, "卡片内容超过 Teams 28KB 上限，请精简正文",
                category=CAT_BAD_REQUEST, target=self._target(url)))
        r = post_json(url, payload, client=self._http_client, max_retries=2)
        status = r.get("status_code")
        if r["ok"] and status in (200, 202):
            return self._record(result_ok(
                self.platform_id, platform_code=status,
                attempts=r["attempts"], target=self._target(url)))
        cat, retryable, action = classify_http(
            status, r.get("error") or "", str(r.get("body") or "")[:200])
        return self._record(result_fail(
            self.platform_id, f"Teams 返回 {status}：{cat}，{action}",
            category=cat, retryable=retryable, platform_code=status,
            attempts=r["attempts"], target=self._target(url)))

    def send_message(self, cfg: dict, msg: OutboundMessage) -> dict:
        return self._send_card(cfg, build_adaptive_card(msg))

    def create_task(self, cfg: dict, task: TaskRequest) -> dict:
        if not (task.approve_url and task.reject_url):
            return self._record(result_fail(
                self.platform_id,
                "Teams 审批为链接模式，需要签名审批 URL（检查审批签名密钥与回调基址）",
                category=CAT_BAD_REQUEST))
        r = self._send_card(cfg, build_approval_card(task))
        r["approval_mode"] = "link"
        return r

    def handle_callback(self, cfg: dict, headers: dict,
                        raw_body: bytes) -> InboundEvent:
        return InboundEvent(event_type="ignored", platform=self.platform_id,
                            detail="Teams Workflows Webhook 无按钮回调，审批经签名 URL")
