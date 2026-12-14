"""QQ 机器人适配器：QQ 开放平台官方 OpenAPI（频道/群聊）。

可行性评估（2026-12-14 核实）：
- 路径：QQ 机器人开放平台（bot.qq.com）创建机器人应用，拿 AppID/AppSecret；
  频道机器人需频道主添加，公域机器人需上线审核；群聊机器人需群主添加。
- 鉴权：POST https://bots.qq.com/app/getAppAccessToken {appId, clientSecret}
  → access_token（7200s）；请求头 Authorization: QQBot {token}。
- 发送：频道 POST /channels/{channel_id}/messages；群 POST
  /v2/groups/{group_openid}/messages（msg_type=2 markdown + keyboard）。
  主动消息有频次限制，未上线机器人仅沙箱环境可用。
- 按钮：keyboard 按钮 action.type=1 为回调按钮，点击经 Webhook
  INTERACTION_CREATE 事件回传 button_data；回调以 Ed25519 验签
  （密钥由 AppSecret 循环补齐 32 字节作 seed 派生），op=13 为地址校验。

借用核查：qq-botpy 1.2.1（腾讯官方，MIT 分类，922★）为 WebSocket
网关 + aiohttp 异步框架，HTTP 层无同步入口，与本系统同步连接器平面
+ Webhook 回调模型不契合；Ed25519 验签借 cryptography，协议按官方
文档薄适配。
"""
import json
import time

from .base import ConnectorError
from .connector_base import (CAT_AUTH, CAT_BAD_REQUEST, CAT_RATE_LIMIT,
                             ConfigField, InboundEvent, OutboundMessage,
                             PlatformConnector, TaskRequest, classify_http,
                             result_fail, result_ok)
from .http_client import post_json

TOKEN_URL = "https://bots.qq.com/app/getAppAccessToken"
API_BASE = "https://api.bot.qq.com"


def derive_ed25519_keypair(secret: str):
    """官方派生：secret 循环补齐至 32 字节作 Ed25519 seed。"""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import (
        Ed25519PrivateKey)
    seed = (secret * (32 // max(len(secret), 1) + 1))[:32].encode("utf-8")
    return Ed25519PrivateKey.from_private_bytes(seed)


def sign_challenge(secret: str, event_ts: str, plain_token: str) -> str:
    key = derive_ed25519_keypair(secret)
    return key.sign(f"{event_ts}{plain_token}".encode("utf-8")).hex()


def verify_event_signature(secret: str, signature_hex: str, timestamp: str,
                           raw_body: bytes) -> bool:
    from cryptography.exceptions import InvalidSignature
    try:
        pub = derive_ed25519_keypair(secret).public_key()
        pub.verify(bytes.fromhex(signature_hex),
                   timestamp.encode("utf-8") + (raw_body or b""))
        return True
    except (InvalidSignature, ValueError):
        return False


def build_keyboard(task: TaskRequest, callback_mode: bool) -> dict:
    def _btn(btn_id, label, style, action):
        return {"id": btn_id,
                "render_data": {"label": label, "visited_label": f"已{label}",
                                "style": style},
                "action": action}
    if callback_mode:
        buttons = [
            _btn("approve", "批准", 1,
                 {"type": 1, "permission": {"type": 2},
                  "data": f"cp:{task.task_id}:approve"}),
            _btn("reject", "驳回", 0,
                 {"type": 1, "permission": {"type": 2},
                  "data": f"cp:{task.task_id}:reject"}),
        ]
    else:
        buttons = [
            _btn("approve", "批准", 1,
                 {"type": 0, "permission": {"type": 2}, "data": task.approve_url}),
            _btn("reject", "驳回", 0,
                 {"type": 0, "permission": {"type": 2}, "data": task.reject_url}),
        ]
    return {"content": {"rows": [{"buttons": buttons}]}}


def build_markdown(msg: OutboundMessage) -> str:
    lines = [f"**{msg.title}**", ""]
    if msg.body:
        lines.append(msg.body)
    for k, v in msg.fields:
        lines.append(f"- {k}：{v}")
    if msg.link_url:
        lines += ["", f"[查看详情]({msg.link_url})"]
    return "\n".join(lines)


class QqConnector(PlatformConnector):
    platform_id = "qq"
    label = "QQ 频道/群机器人"
    group = "国内"
    borrow = {
        "adopted": "官方 OpenAPI 薄适配 + cryptography（Ed25519）",
        "repo": "https://bot.q.qq.com/wiki/develop/api-v2/",
        "license": "官方文档",
        "integration": "候选核查：qq-botpy（腾讯官方，MIT 分类）为 WebSocket 网关异步框架，HTTP 层无同步入口，与同步平面+Webhook 回调不契合；token 缓存/验签按官方文档薄实现",
    }

    def __init__(self, http_client=None):
        super().__init__(http_client=http_client)
        self._token_cache: dict = {}

    def config_fields(self) -> list:
        return [
            ConfigField("QQ_BOT_APPID", "机器人 AppID", required=True,
                        help="QQ 机器人开放平台 bot.qq.com 创建应用"),
            ConfigField("QQ_BOT_SECRET", "机器人 AppSecret", required=True,
                        secret=True),
            ConfigField("QQ_TARGET_TYPE", "目标类型", input_type="select",
                        options=["group", "guild_channel"],
                        help="group=QQ群，guild_channel=QQ频道子频道；默认 group"),
            ConfigField("QQ_GROUP_OPENID", "群 OpenID（群聊时必填）",
                        help="机器人入群事件回调捕获的 group_openid（非群号）"),
            ConfigField("QQ_CHANNEL_ID", "子频道 ID（频道时必填）"),
            ConfigField("QQ_API_BASE", "API 基址（可选）",
                        help="默认 https://api.bot.qq.com"),
            ConfigField("QQ_TOKEN_URL", "Token 地址（可选）",
                        help="默认 https://bots.qq.com/app/getAppAccessToken"),
        ]

    def capabilities(self) -> dict:
        return {"send_text": True, "send_card": True,
                "approval_mode": "callback_or_link",
                "approval_callback": True, "create_task": True,
                "rate_limit_note": "主动消息频次受限；未上线机器人仅沙箱可用"}

    def _access_token(self, cfg: dict) -> tuple:
        """返回 (token, error_result)。"""
        appid = cfg["QQ_BOT_APPID"]
        cached = self._token_cache.get(appid)
        if cached and cached[1] > time.time() + 60:
            return cached[0], None
        url = str(cfg.get("QQ_TOKEN_URL") or TOKEN_URL)
        r = post_json(url, {"appId": appid,
                            "clientSecret": cfg["QQ_BOT_SECRET"]},
                      client=self._http_client, max_retries=2)
        body = r.get("body") if isinstance(r.get("body"), dict) else {}
        token = body.get("access_token") or ""
        if not token:
            code = body.get("err_code") or body.get("code") or r.get("status_code")
            return "", result_fail(
                self.platform_id,
                f"QQ 获取 access_token 失败（code={code}）：检查 AppID/AppSecret",
                category=CAT_AUTH, retryable=False, platform_code=code,
                attempts=r["attempts"])
        expires = int(body.get("expires_in") or 7200)
        self._token_cache[appid] = (token, time.time() + expires)
        return token, None

    def _send(self, cfg: dict, payload: dict) -> dict:
        guard = self._guard(cfg)
        if guard:
            return guard
        target_type = str(cfg.get("QQ_TARGET_TYPE") or "group").strip()
        base = str(cfg.get("QQ_API_BASE") or API_BASE).rstrip("/")
        if target_type == "guild_channel":
            channel_id = str(cfg.get("QQ_CHANNEL_ID") or "").strip()
            if not channel_id:
                return self._record(result_fail(
                    self.platform_id, "未配置子频道 ID（QQ_CHANNEL_ID）",
                    category=CAT_BAD_REQUEST, status="needs_config"))
            url = f"{base}/channels/{channel_id}/messages"
        else:
            group_openid = str(cfg.get("QQ_GROUP_OPENID") or "").strip()
            if not group_openid:
                return self._record(result_fail(
                    self.platform_id, "未配置群 OpenID（QQ_GROUP_OPENID）",
                    category=CAT_BAD_REQUEST, status="needs_config"))
            url = f"{base}/v2/groups/{group_openid}/messages"
        token, err = self._access_token(cfg)
        if err:
            return self._record(err)
        r = post_json(url, payload,
                      headers={"Authorization": f"QQBot {token}"},
                      client=self._http_client, max_retries=2)
        body = r.get("body") if isinstance(r.get("body"), dict) else {}
        err_code = body.get("err_code", body.get("code"))
        status = r.get("status_code")
        if r["ok"] and err_code in (None, 0):
            return self._record(result_ok(
                self.platform_id, platform_code=err_code or status,
                attempts=r["attempts"], target=self._target(base),
                platform_ref=str(body.get("id") or "")))
        if status == 429 or err_code in (11253, 40054004):
            return self._record(result_fail(
                self.platform_id, "QQ 主动消息频次受限，稍后自动重试",
                category=CAT_RATE_LIMIT, retryable=True,
                platform_code=err_code, attempts=r["attempts"]))
        cat, retryable, action = classify_http(status, str(body)[:200])
        if status in (401, 403):
            self._token_cache.pop(cfg["QQ_BOT_APPID"], None)
            cat, retryable = CAT_AUTH, False
        return self._record(result_fail(
            self.platform_id,
            f"QQ 发送失败（err_code={err_code} {body.get('message') or ''}）：{cat}，{action}",
            category=cat, retryable=retryable, platform_code=err_code,
            attempts=r["attempts"], target=self._target(base)))

    def send_message(self, cfg: dict, msg: OutboundMessage) -> dict:
        payload = {"content": build_markdown(msg), "msg_type": 2,
                   "markdown": {"content": build_markdown(msg)}}
        return self._send(cfg, payload)

    def create_task(self, cfg: dict, task: TaskRequest) -> dict:
        callback_mode = bool(str(cfg.get("QQ_BOT_SECRET") or "").strip())
        if not callback_mode and not (task.approve_url and task.reject_url):
            return self._record(result_fail(
                self.platform_id, "QQ 审批需要 AppSecret（回调模式）或签名审批 URL",
                category=CAT_BAD_REQUEST))
        md = (f"**待审批：{task.title}**\n\n{task.summary}"
              + (f"\n\n{task.detail}" if task.detail else "")
              + f"\n\n审批单号：{task.task_id}")
        payload = {"content": md, "msg_type": 2,
                   "markdown": {"content": md},
                   "keyboard": build_keyboard(task, callback_mode)}
        r = self._send(cfg, payload)
        r["approval_mode"] = "callback" if callback_mode else "link"
        return r

    def handle_callback(self, cfg: dict, headers: dict,
                        raw_body: bytes) -> InboundEvent:
        secret = str(cfg.get("QQ_BOT_SECRET") or "").strip()
        try:
            body = json.loads((raw_body or b"").decode("utf-8", "replace") or "{}")
        except ValueError:
            body = {}
        op = body.get("op")
        if op == 13:   # 地址校验
            d = body.get("d") or {}
            plain = str(d.get("plain_token") or "")
            event_ts = str(d.get("event_ts") or "")
            if not secret:
                raise ConnectorError("QQ 回调地址校验需要 AppSecret")
            return InboundEvent(
                event_type="challenge", platform=self.platform_id,
                response={"plain_token": plain,
                          "signature": sign_challenge(secret, event_ts, plain)},
                detail="QQ 回调地址校验")
        if secret:
            sig = (headers or {}).get("x-signature-ed25519") or ""
            ts = (headers or {}).get("x-signature-timestamp") or ""
            if sig and not verify_event_signature(secret, sig, ts, raw_body):
                raise ConnectorError("QQ 回调 Ed25519 验签失败")
        if body.get("t") != "INTERACTION_CREATE":
            return InboundEvent(event_type="ignored", platform=self.platform_id,
                                detail="非按钮交互事件，已忽略",
                                response={"op": 12})
        d = body.get("d") or {}
        data = str(((d.get("data") or {}).get("resolved") or {}).get("button_data") or "")
        parts = data.split(":")
        if len(parts) != 3 or parts[0] != "cp" or parts[2] not in ("approve", "reject"):
            return InboundEvent(event_type="ignored", platform=self.platform_id,
                                detail="按钮数据非法，已忽略",
                                response={"op": 12})
        actor = str(d.get("group_member_openid") or d.get("user_openid")
                    or "qq-user")
        return InboundEvent(event_type="approval_decision",
                            platform=self.platform_id, task_id=parts[1],
                            decision=parts[2], actor=actor,
                            response={"op": 12},
                            raw_summary=f"qq interaction {parts[2]}")
