"""Discord 适配器：官方 Webhook + Embeds + Interactions Endpoint 回调。

借用：discord-webhook 1.4.1（MIT，lovvskillz/python-discord-webhook）
负责 webhook 发送与 embeds 构建；Ed25519 验签借 cryptography。
候选核查：discord.py（MIT，16234★）为 Gateway 长连接框架，与本系统
HTTP webhook + 同步发送模型不契合；discord-webhook 不覆盖消息组件
（components）与交互回调，审批按钮的组件载荷按官方文档薄构建。

官方要点：
- webhook: https://discord.com/api/webhooks/{id}/{token}，成功返回 204
- embeds 富文本卡片；content 上限 2000 字符
- 按钮分两类：Link Button（style=5，打开 URL）；自定义按钮带 custom_id，
  点击经 App 的 Interactions Endpoint URL 回调（type=3），请求头
  X-Signature-Ed25519 / X-Signature-Timestamp 以应用公钥验签，
  校验消息为 timestamp+原始请求体；PING（type=1）须回 {"type":1}
- 配置 DISCORD_PUBLIC_KEY 后使用回调按钮，否则降级链接按钮
"""
import json

from .base import ConnectorError
from .connector_base import (CAT_AUTH, CAT_BAD_REQUEST, ConfigField,
                             InboundEvent, OutboundMessage, PlatformConnector,
                             TaskRequest, classify_http, result_fail,
                             result_ok)
from .http_client import post_json

try:
    from discord_webhook import DiscordEmbed, DiscordWebhook
    _LIB_OK = True
except ImportError:  # pragma: no cover
    _LIB_OK = False

_COLORS = {"info": "2f7cf6", "warning": "e8a13a", "critical": "d64545"}


def build_embed_dict(msg: OutboundMessage) -> dict:
    embed = {"title": msg.title[:256], "color": int(_COLORS.get(msg.severity, "2f7cf6"), 16)}
    if msg.body:
        embed["description"] = msg.body[:4000]
    if msg.fields:
        embed["fields"] = [{"name": str(k)[:256], "value": str(v)[:1024],
                            "inline": True} for k, v in msg.fields[:25]]
    if msg.link_url:
        embed["url"] = msg.link_url
    return embed


def build_components(task: TaskRequest, callback_mode: bool) -> list:
    if callback_mode:
        buttons = [
            {"type": 2, "style": 3, "label": "批准",
             "custom_id": f"cp:{task.task_id}:approve"},
            {"type": 2, "style": 4, "label": "驳回",
             "custom_id": f"cp:{task.task_id}:reject"},
        ]
    else:
        buttons = [
            {"type": 2, "style": 5, "label": "批准", "url": task.approve_url},
            {"type": 2, "style": 5, "label": "驳回", "url": task.reject_url},
        ]
    return [{"type": 1, "components": buttons}]


def verify_ed25519(public_key_hex: str, signature_hex: str,
                   timestamp: str, raw_body: bytes) -> bool:
    """Discord 官方验签：Ed25519(public_key, timestamp+body, signature)。"""
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import (
            Ed25519PublicKey)
    except ImportError as e:  # pragma: no cover
        raise ConnectorError(f"cryptography 不可用，无法验签: {e}")
    try:
        key = Ed25519PublicKey.from_public_bytes(bytes.fromhex(public_key_hex))
        key.verify(bytes.fromhex(signature_hex),
                   timestamp.encode("utf-8") + (raw_body or b""))
        return True
    except (InvalidSignature, ValueError):
        return False


class DiscordConnector(PlatformConnector):
    platform_id = "discord"
    label = "Discord"
    group = "国际"
    borrow = {
        "adopted": "discord-webhook 1.4.1（发送/embeds）+ cryptography（Ed25519 验签）",
        "repo": "https://github.com/lovvskillz/python-discord-webhook",
        "license": "MIT",
        "integration": "通知走 DiscordWebhook/DiscordEmbed；审批组件载荷按官方文档薄构建（库未覆盖 components）；回调验签借 cryptography",
    }

    def config_fields(self) -> list:
        return [
            ConfigField("DISCORD_WEBHOOK_URL", "Webhook 地址", required=True,
                        secret=True,
                        placeholder="https://discord.com/api/webhooks/...",
                        help="频道设置 → 整合 → Webhooks 创建"),
            ConfigField("DISCORD_PUBLIC_KEY", "应用 Public Key（审批回调验签）",
                        secret=True,
                        help="Discord Developer Portal → 应用 → General Information；填了才启用按钮回调，并需设置 Interactions Endpoint URL"),
        ]

    def capabilities(self) -> dict:
        return {"send_text": True, "send_card": True,
                "approval_mode": "callback_or_link", "approval_callback": True,
                "create_task": True,
                "rate_limit_note": "Webhook 约 5 条/2 秒，超限返回 429"}

    def send_message(self, cfg: dict, msg: OutboundMessage) -> dict:
        guard = self._guard(cfg)
        if guard:
            return guard
        url = cfg["DISCORD_WEBHOOK_URL"]
        if not _LIB_OK:
            return self._record(result_fail(
                self.platform_id, "discord-webhook 不可用，请检查后端依赖",
                category=CAT_BAD_REQUEST))
        webhook = DiscordWebhook(url=url, timeout=8)
        embed = DiscordEmbed(title=msg.title[:256],
                             description=(msg.body or "")[:4000] or None,
                             color=_COLORS.get(msg.severity, "2f7cf6"))
        for k, v in msg.fields[:25]:
            embed.add_embed_field(name=str(k)[:256], value=str(v)[:1024])
        if msg.link_url:
            embed.set_url(msg.link_url)
        webhook.add_embed(embed)
        try:
            resp = webhook.execute()
        except Exception as e:
            cat, retryable, action = classify_http(None, e.__class__.__name__)
            return self._record(result_fail(
                self.platform_id, f"Discord 发送失败：{cat}，{action}",
                category=cat, retryable=retryable, target=self._target(url)))
        status = resp.status_code
        if status in (200, 204):
            ref = ""
            try:
                ref = str((resp.json() or {}).get("id") or "")
            except Exception:
                ref = ""
            return self._record(result_ok(
                self.platform_id, platform_code=status,
                target=self._target(url), platform_ref=ref))
        cat, retryable, action = classify_http(status, resp.text[:200])
        if status in (401, 403):
            cat = CAT_AUTH
        return self._record(result_fail(
            self.platform_id, f"Discord 返回 {status}：{cat}，{action}",
            category=cat, retryable=retryable, platform_code=status,
            target=self._target(url)))

    def create_task(self, cfg: dict, task: TaskRequest) -> dict:
        guard = self._guard(cfg)
        if guard:
            return guard
        callback_mode = bool(str(cfg.get("DISCORD_PUBLIC_KEY") or "").strip())
        if not callback_mode and not (task.approve_url and task.reject_url):
            return self._record(result_fail(
                self.platform_id,
                "Discord 审批需要应用 Public Key（回调模式）或签名审批 URL（链接模式）",
                category=CAT_BAD_REQUEST))
        url = cfg["DISCORD_WEBHOOK_URL"]
        msg = OutboundMessage(
            title=f"待审批：{task.title}",
            body="\n\n".join(x for x in (task.summary, task.detail) if x),
            fields=[("审批单号", task.task_id)], severity="warning")
        payload = {"embeds": [build_embed_dict(msg)],
                   "components": build_components(task, callback_mode)}
        r = post_json(url, payload, client=self._http_client, max_retries=2)
        status = r.get("status_code")
        if r["ok"] and status in (200, 204):
            out = result_ok(self.platform_id, platform_code=status,
                            attempts=r["attempts"], target=self._target(url))
            out["approval_mode"] = "callback" if callback_mode else "link"
            return self._record(out)
        cat, retryable, action = classify_http(status, r.get("error") or "")
        return self._record(result_fail(
            self.platform_id, f"Discord 审批卡发送失败：{cat}，{action}",
            category=cat, retryable=retryable, platform_code=status,
            attempts=r["attempts"], target=self._target(url)))

    def handle_callback(self, cfg: dict, headers: dict,
                        raw_body: bytes) -> InboundEvent:
        public_key = str(cfg.get("DISCORD_PUBLIC_KEY") or "").strip()
        if public_key:
            sig = (headers or {}).get("x-signature-ed25519") or ""
            ts = (headers or {}).get("x-signature-timestamp") or ""
            if not verify_ed25519(public_key, sig, ts, raw_body):
                raise ConnectorError("Discord 回调 Ed25519 验签失败")
        try:
            body = json.loads((raw_body or b"").decode("utf-8", "replace") or "{}")
        except ValueError:
            body = {}
        if body.get("type") == 1:
            return InboundEvent(event_type="challenge", platform=self.platform_id,
                                response={"type": 1}, detail="Discord PING")
        if body.get("type") != 3:
            return InboundEvent(event_type="ignored", platform=self.platform_id,
                                detail="非组件交互，已忽略")
        custom_id = str(((body.get("data") or {}).get("custom_id")) or "")
        parts = custom_id.split(":")
        if len(parts) != 3 or parts[0] != "cp" or parts[2] not in ("approve", "reject"):
            return InboundEvent(event_type="ignored", platform=self.platform_id,
                                detail="按钮标识非法，已忽略")
        member = body.get("member") or {}
        user = member.get("user") or body.get("user") or {}
        actor = str(user.get("username") or user.get("id") or "discord-user")
        return InboundEvent(
            event_type="approval_decision", platform=self.platform_id,
            task_id=parts[1], decision=parts[2], actor=actor,
            response={"type": 4, "data": {"content": "已收到审批结果，正在处理",
                                          "flags": 64}},
            raw_summary=f"discord component {parts[2]}")
