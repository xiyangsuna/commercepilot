"""Telegram 适配器：官方 Bot API（sendMessage + inline keyboard 回调）。

借用核查（自研薄适配的依据）：
- aiogram 3.34.0（MIT，5973★）：成熟但为 asyncio/aiohttp 异步框架，
  与本系统同步连接器平面 + 可注入 httpx 传输的契约不契合；
- python-telegram-bot 22.8：LGPL-3.0-only，许可证不引入；
- pyTelegramBotAPI 4.38.0：GPLv2，许可证不引入。
无许可证干净且同步契合的成熟封装覆盖「sendMessage+回调验签」，
故按官方 Bot API 文档薄适配（单接口 REST，传输复用既有 http_client）。

官方要点：
- 基址 https://api.telegram.org/bot{token}/sendMessage
- inline_keyboard 按钮 callback_data 点击触发 callback_query 回调
- setWebhook 可设 secret_token，回调请求头 X-Telegram-Bot-Api-Secret-Token
- 成功响应 {"ok":true,"result":{...}}；429 带 parameters.retry_after
- parse_mode=MarkdownV2 需转义，改用 HTML 模式并转义用户文本
"""
import html
import json

from .base import ConnectorError
from .connector_base import (CAT_AUTH, CAT_BAD_REQUEST, CAT_RATE_LIMIT,
                             ConfigField, InboundEvent, OutboundMessage,
                             PlatformConnector, TaskRequest, classify_http,
                             result_fail, result_ok)
from .http_client import post_json

API_BASE = "https://api.telegram.org"


def _esc(text: str) -> str:
    return html.escape(str(text or ""), quote=False)


def build_text(msg: OutboundMessage) -> str:
    lines = [f"<b>{_esc(msg.title)}</b>"]
    if msg.body:
        lines += ["", _esc(msg.body)]
    for k, v in msg.fields:
        lines.append(f"{_esc(k)}：{_esc(v)}")
    if msg.link_url:
        lines += ["", f'<a href="{html.escape(msg.link_url, quote=True)}">查看详情</a>']
    return "\n".join(lines)[:4000]


def build_approval_payload(chat_id: str, task: TaskRequest) -> dict:
    text = [f"<b>待审批：{_esc(task.title)}</b>", "", _esc(task.summary)]
    if task.detail:
        text += ["", _esc(task.detail)]
    text += ["", f"审批单号：<code>{_esc(task.task_id)}</code>"]
    return {
        "chat_id": chat_id,
        "text": "\n".join(text)[:4000],
        "parse_mode": "HTML",
        "reply_markup": {"inline_keyboard": [[
            {"text": "批准", "callback_data": f"cp:{task.task_id}:approve"},
            {"text": "驳回", "callback_data": f"cp:{task.task_id}:reject"},
        ]]},
    }


class TelegramConnector(PlatformConnector):
    platform_id = "telegram"
    label = "Telegram"
    group = "国际"
    borrow = {
        "adopted": "官方 Bot API 薄适配（传输复用既有 http_client 重试层）",
        "repo": "https://core.telegram.org/bots/api",
        "license": "官方 API 文档",
        "integration": "候选核查：aiogram（MIT，异步框架与同步平面不契合）；python-telegram-bot（LGPL-3.0 不引入）；pyTelegramBotAPI（GPLv2 不引入）；无许可证干净且同步契合的成熟封装，故薄适配",
    }

    def config_fields(self) -> list:
        return [
            ConfigField("TELEGRAM_BOT_TOKEN", "Bot Token", required=True,
                        secret=True, help="通过 @BotFather 创建机器人获取"),
            ConfigField("TELEGRAM_CHAT_ID", "目标 Chat ID", required=True,
                        help="群/频道/用户 chat_id（机器人须先被拉入群）"),
            ConfigField("TELEGRAM_WEBHOOK_SECRET", "Webhook Secret（回调验签）",
                        secret=True,
                        help="setWebhook 的 secret_token；回调地址填本站 /api/notify/callback/telegram"),
            ConfigField("TELEGRAM_API_BASE", "API 基址（可选）",
                        help="默认 https://api.telegram.org；自建 Bot API Server 时填其地址"),
        ]

    def capabilities(self) -> dict:
        return {"send_text": True, "send_card": True,
                "approval_mode": "callback", "approval_callback": True,
                "create_task": True,
                "rate_limit_note": "同一 chat 约 1 条/秒，超限 429 带 retry_after"}

    def _api(self, cfg: dict, method: str, payload: dict) -> dict:
        base = str(cfg.get("TELEGRAM_API_BASE") or API_BASE).rstrip("/")
        url = f"{base}/bot{cfg['TELEGRAM_BOT_TOKEN']}/{method}"
        r = post_json(url, payload, client=self._http_client, max_retries=2)
        body = r.get("body") if isinstance(r.get("body"), dict) else {}
        status = r.get("status_code")
        if r["ok"] and body.get("ok") is True:
            ref = str(((body.get("result") or {}).get("message_id")) or "")
            return result_ok(self.platform_id, platform_code=status,
                             attempts=r["attempts"], target=self._target(base),
                             platform_ref=ref)
        desc = str(body.get("description") or r.get("error") or "")
        code = body.get("error_code") or status
        if code == 429 or status == 429:
            retry_after = ((body.get("parameters") or {}).get("retry_after"))
            return result_fail(
                self.platform_id,
                f"Telegram 限流（retry_after={retry_after}）：稍后自动重试",
                category=CAT_RATE_LIMIT, retryable=True, platform_code=code,
                attempts=r["attempts"], target=self._target(base))
        cat, retryable, action = classify_http(status, desc)
        if code in (401, 404) and "unauthorized" in desc.lower():
            cat, retryable = CAT_AUTH, False
        if code == 400:
            cat, retryable = CAT_BAD_REQUEST, False
        return result_fail(
            self.platform_id, f"Telegram 返回 {code} {desc}：{cat}，{action}",
            category=cat, retryable=retryable, platform_code=code,
            attempts=r["attempts"], target=self._target(base))

    def send_message(self, cfg: dict, msg: OutboundMessage) -> dict:
        guard = self._guard(cfg)
        if guard:
            return guard
        return self._record(self._api(cfg, "sendMessage", {
            "chat_id": cfg["TELEGRAM_CHAT_ID"], "text": build_text(msg),
            "parse_mode": "HTML", "disable_web_page_preview": True}))

    def create_task(self, cfg: dict, task: TaskRequest) -> dict:
        guard = self._guard(cfg)
        if guard:
            return guard
        r = self._api(cfg, "sendMessage",
                      build_approval_payload(cfg["TELEGRAM_CHAT_ID"], task))
        r["approval_mode"] = "callback"
        return self._record(r)

    def handle_callback(self, cfg: dict, headers: dict,
                        raw_body: bytes) -> InboundEvent:
        secret = str(cfg.get("TELEGRAM_WEBHOOK_SECRET") or "").strip()
        if secret:
            got = (headers or {}).get("x-telegram-bot-api-secret-token") or ""
            if got != secret:
                raise ConnectorError("Telegram 回调 secret 校验失败")
        try:
            body = json.loads((raw_body or b"").decode("utf-8", "replace") or "{}")
        except ValueError:
            body = {}
        cq = body.get("callback_query") or {}
        if not cq:
            return InboundEvent(event_type="ignored", platform=self.platform_id,
                                detail="非按钮回调，已忽略",
                                response={"ok": True})
        data = str(cq.get("data") or "")
        parts = data.split(":")
        if len(parts) != 3 or parts[0] != "cp" or parts[2] not in ("approve", "reject"):
            return InboundEvent(event_type="ignored", platform=self.platform_id,
                                detail="按钮数据非法，已忽略",
                                response={"ok": True})
        actor = str((cq.get("from") or {}).get("username")
                    or (cq.get("from") or {}).get("id") or "telegram-user")
        return InboundEvent(
            event_type="approval_decision", platform=self.platform_id,
            task_id=parts[1], decision=parts[2], actor=actor,
            response={"ok": True}, raw_summary=f"telegram callback {parts[2]}")
