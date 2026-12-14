"""WhatsApp Business 适配器：Meta Cloud API（pywa 借用）。

借用：pywa 4.7.0（MIT，david-lev/pywa，605★）——WhatsApp Cloud API
客户端（模板/交互按钮发送、httpx session 可注入便于 mock 全链路）。
回调验签（X-Hub-Signature-256）与 challenge 应答按 Meta 官方文档薄实现。

官方门槛（2026-12-14 核实）：
- 需 Meta 开发者应用 + WhatsApp Business Account + 企业验证（提额前提）
- 号码须注册到 Cloud API（不能同时在普通 WhatsApp App 使用，除共存方案）
- 24 小时客服窗口外只能发已审核模板；模板按条计费（2025-07 起），
  类别 marketing/utility/authentication，费率按收件人国家
- 初始发送限额 250 人/24h，企业验证后升至 2000 起
- 回调：GET hub.mode/hub.verify_token/hub.challenge 校验；
  POST 带 X-Hub-Signature-256（App Secret 的 HMAC-SHA256）
"""
import json

import httpx

from .base import ConnectorError
from .connector_base import (CAT_AUTH, CAT_BAD_REQUEST, CAT_TEMPLATE,
                             ConfigField, InboundEvent, OutboundMessage,
                             PlatformConnector, TaskRequest, classify_http,
                             hmac_sha256_hex, result_fail, result_ok)

try:
    from pywa import WhatsApp as PywaClient
    from pywa.types import Button
    from pywa.types.templates import TemplateLanguage
    _PYWA_OK = True
except ImportError:  # pragma: no cover
    _PYWA_OK = False


def _template_language(code: str):
    try:
        return TemplateLanguage(str(code or "zh_CN").strip() or "zh_CN")
    except ValueError:
        return TemplateLanguage.CHINESE_CHN


def _text_of(msg: OutboundMessage) -> str:
    lines = [f"*{msg.title}*"]
    if msg.body:
        lines += ["", msg.body]
    for k, v in msg.fields:
        lines.append(f"{k}：{v}")
    if msg.link_url:
        lines += ["", msg.link_url]
    return "\n".join(lines)[:4000]


class WhatsAppConnector(PlatformConnector):
    platform_id = "whatsapp"
    label = "WhatsApp Business"
    group = "国际"
    borrow = {
        "adopted": "pywa 4.7.0（WhatsApp Cloud API 客户端）",
        "repo": "https://github.com/david-lev/pywa",
        "license": "MIT",
        "integration": "发送（文本/模板/交互按钮）走 pywa（httpx session 注入）；回调验签与 challenge 按 Meta 官方文档薄实现",
    }

    def config_fields(self) -> list:
        return [
            ConfigField("WHATSAPP_PHONE_NUMBER_ID", "Phone Number ID",
                        required=True, help="Meta 开发者应用 → WhatsApp → API Setup"),
            ConfigField("WHATSAPP_ACCESS_TOKEN", "Access Token", required=True,
                        secret=True, help="系统用户永久令牌（临时令牌会过期）"),
            ConfigField("WHATSAPP_RECIPIENT", "接收号码（国际格式）",
                        required=True, help="如 8613800000000；日报/告警推送目标"),
            ConfigField("WHATSAPP_TEMPLATE_NAME", "模板名（窗口外发送）",
                        help="已审核模板名；24 小时窗口外必填"),
            ConfigField("WHATSAPP_TEMPLATE_LANG", "模板语言", placeholder="zh_CN",
                        help="默认 zh_CN"),
            ConfigField("WHATSAPP_APP_SECRET", "App Secret（回调验签）",
                        secret=True, help="Meta 应用 → Settings → Basic"),
            ConfigField("WHATSAPP_VERIFY_TOKEN", "回调 Verify Token",
                        secret=True, help="与 Meta 后台 Webhook 配置一致的自设字符串"),
        ]

    def capabilities(self) -> dict:
        return {"send_text": True, "send_card": True,
                "approval_mode": "callback_or_link",
                "approval_callback": True, "create_task": True,
                "rate_limit_note": "Cloud API 默认 80 条/秒；窗口外仅模板，按条计费"}

    def _client(self, cfg: dict):
        session = self._http_client
        if session is not None and not isinstance(session, httpx.Client):
            session = None
        return PywaClient(
            phone_id=cfg["WHATSAPP_PHONE_NUMBER_ID"],
            token=cfg["WHATSAPP_ACCESS_TOKEN"],
            session=session,
            app_secret=cfg.get("WHATSAPP_APP_SECRET") or None,
            verify_token=cfg.get("WHATSAPP_VERIFY_TOKEN") or None,
            validate_updates=False)

    def _map_error(self, cfg: dict, e: Exception) -> dict:
        text = f"{e.__class__.__name__}: {e}"
        low = text.lower()
        if "template" in low or "132000" in text or "132001" in text:
            return result_fail(
                self.platform_id,
                "WhatsApp 模板未就绪：请确认模板已审核通过且名称/语言正确，24 小时窗口外只能发模板",
                category=CAT_TEMPLATE, retryable=False)
        if "131047" in text or "24" in low and "window" in low:
            return result_fail(
                self.platform_id,
                "已超出 24 小时客服窗口：请改用已审核模板发送",
                category=CAT_TEMPLATE, retryable=False)
        if "190" in text or "oauth" in low or "token" in low:
            return result_fail(
                self.platform_id, "WhatsApp Access Token 无效或已过期，请更换系统用户永久令牌",
                category=CAT_AUTH, retryable=False)
        cat, retryable, action = classify_http(None, text[:200])
        return result_fail(self.platform_id, f"WhatsApp 发送失败：{cat}，{action}",
                           category=cat, retryable=retryable)

    def send_message(self, cfg: dict, msg: OutboundMessage) -> dict:
        guard = self._guard(cfg)
        if guard:
            return guard
        if not _PYWA_OK:
            return self._record(result_fail(
                self.platform_id, "pywa 不可用，请检查后端依赖",
                category=CAT_BAD_REQUEST))
        client = self._client(cfg)
        recipient = cfg["WHATSAPP_RECIPIENT"]
        template = str(cfg.get("WHATSAPP_TEMPLATE_NAME") or "").strip()
        try:
            if template:
                sent = client.send_template(
                    to=recipient, name=template,
                    language=_template_language(
                        cfg.get("WHATSAPP_TEMPLATE_LANG") or "zh_CN"))
            else:
                sent = client.send_message(to=recipient, text=_text_of(msg))
        except Exception as e:
            return self._record(self._map_error(cfg, e))
        ref = str(getattr(sent, "id", "") or "")
        return self._record(result_ok(
            self.platform_id, detail="发送成功（模板消息）" if template else "发送成功",
            platform_ref=ref, target="tenant"))

    def create_task(self, cfg: dict, task: TaskRequest) -> dict:
        guard = self._guard(cfg)
        if guard:
            return guard
        if not _PYWA_OK:
            return self._record(result_fail(
                self.platform_id, "pywa 不可用，请检查后端依赖",
                category=CAT_BAD_REQUEST))
        client = self._client(cfg)
        text = (f"*待审批：{task.title}*\n\n{task.summary}"
                + (f"\n\n{task.detail}" if task.detail else "")
                + f"\n\n审批单号：{task.task_id}")[:1000]
        try:
            sent = client.send_message(
                to=cfg["WHATSAPP_RECIPIENT"], text=text,
                buttons=[
                    Button(title="批准", callback_data=f"cp:{task.task_id}:approve"),
                    Button(title="驳回", callback_data=f"cp:{task.task_id}:reject"),
                ])
        except Exception as e:
            return self._record(self._map_error(cfg, e))
        out = result_ok(self.platform_id,
                        platform_ref=str(getattr(sent, "id", "") or ""),
                        target="tenant")
        out["approval_mode"] = "callback"
        out["detail_zh"] = "审批按钮已发送（交互按钮仅在 24 小时客服窗口内有效）"
        return self._record(out)

    def handle_callback(self, cfg: dict, headers: dict,
                        raw_body: bytes) -> InboundEvent:
        secret = str(cfg.get("WHATSAPP_APP_SECRET") or "").strip()
        if secret:
            sig = (headers or {}).get("x-hub-signature-256") or ""
            expected = "sha256=" + hmac_sha256_hex(secret, raw_body or b"")
            import hmac as _hmac
            if not _hmac.compare_digest(expected, sig.strip()):
                raise ConnectorError("WhatsApp 回调签名校验失败")
        try:
            body = json.loads((raw_body or b"").decode("utf-8", "replace") or "{}")
        except ValueError:
            body = {}
        for entry in body.get("entry") or []:
            for change in entry.get("changes") or []:
                value = change.get("value") or {}
                for message in value.get("messages") or []:
                    interactive = message.get("interactive") or {}
                    reply = interactive.get("button_reply") or {}
                    data = str(reply.get("id") or "")
                    parts = data.split(":")
                    if len(parts) == 3 and parts[0] == "cp" \
                            and parts[2] in ("approve", "reject"):
                        return InboundEvent(
                            event_type="approval_decision",
                            platform=self.platform_id, task_id=parts[1],
                            decision=parts[2],
                            actor=str(message.get("from") or "whatsapp-user"),
                            response={"ok": True},
                            raw_summary=f"whatsapp button {parts[2]}")
        return InboundEvent(event_type="ignored", platform=self.platform_id,
                            detail="非审批按钮回调，已忽略",
                            response={"ok": True})

    def verify_challenge(self, cfg: dict, params: dict):
        """Meta Webhook GET 校验：hub.mode=subscribe 且 token 一致时回 challenge。"""
        expected = str(cfg.get("WHATSAPP_VERIFY_TOKEN") or "")
        if params.get("hub.mode") == "subscribe" and expected \
                and params.get("hub.verify_token") == expected:
            return params.get("hub.challenge") or ""
        return None
