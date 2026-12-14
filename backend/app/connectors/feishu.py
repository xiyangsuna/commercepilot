"""飞书适配器：自定义机器人 webhook（签名）+ 交互卡片 + 卡片回调。

官方要点（飞书开放平台「自定义机器人」与「卡片回调」文档）：
- webhook: https://open.feishu.cn/open-apis/bot/v2/hook/{token}
- 签名：timestamp=秒级时间戳；sign=Base64(HMAC-SHA256(
  key=f"{timestamp}\\n{secret}", msg=b""))，附在请求体 timestamp/sign。
- 成功响应：{"code":0,"msg":"success"}（旧版 StatusCode=0 亦兼容）。
- 交互卡片 msg_type=interactive，card 含 header 与 elements；按钮
  action 的 value 携带 {approval_id, action}，点击触发
  card.action.trigger 回调到应用配置的请求网址。
- 回调：url_verification 需回 {"challenge": ...}；事件含 header.token
  须与 Verification Token 一致；开启加密时请求体为 {"encrypt": ...}，
  以 Encrypt Key 做 AES-256-CBC 解密（key=SHA256(encrypt_key)，
  IV=密文前 16 字节）。
"""
import base64
import hashlib
import hmac
import json
import time
from typing import Any, Optional

from .base import (ApprovalDecision, ApprovalRequest, Connector,
                   ConnectorError, NotifyMessage, SendResult, env,
                   target_kind, STATUS_CONNECTED, STATUS_ERROR)
from .http_client import post_json


def feishu_sign(secret: str, timestamp_s: int) -> str:
    """飞书签名：HMAC-SHA256(key=f"{ts}\\n{secret}", msg=b"") → Base64。"""
    key = f"{timestamp_s}\n{secret}".encode("utf-8")
    digest = hmac.new(key, b"", hashlib.sha256).digest()
    return base64.b64encode(digest).decode("utf-8")


def _md_element(content: str) -> dict:
    return {"tag": "markdown", "content": content}


def build_card_payload(msg: NotifyMessage) -> dict:
    elements = []
    if msg.body:
        elements.append(_md_element(msg.body))
    if msg.fields:
        elements.append(_md_element("\n".join(
            f"**{label}**：{value}" for label, value in msg.fields)))
    if msg.link_url:
        elements.append({"tag": "action", "actions": [{
            "tag": "button",
            "text": {"tag": "plain_text", "content": "查看详情"},
            "type": "primary",
            "url": msg.link_url,
        }]})
    return {
        "msg_type": "interactive",
        "card": {
            "config": {"wide_screen_mode": True},
            "header": {"template": "blue",
                       "title": {"tag": "plain_text", "content": msg.title}},
            "elements": elements or [_md_element(msg.title)],
        },
    }


def build_approval_card_payload(req: ApprovalRequest) -> dict:
    elements = [_md_element(req.summary)]
    if req.detail:
        elements.append(_md_element(req.detail))
    elements.append(_md_element(
        f"审批单号：`{req.id}`（类型 {req.kind}，关联 {req.ref_id}）"))
    elements.append({"tag": "action", "actions": [
        {"tag": "button",
         "text": {"tag": "plain_text", "content": "批准"},
         "type": "primary",
         "value": {"approval_id": req.id, "action": "approve"}},
        {"tag": "button",
         "text": {"tag": "plain_text", "content": "驳回"},
         "type": "danger",
         "value": {"approval_id": req.id, "action": "reject"}},
    ]})
    return {
        "msg_type": "interactive",
        "card": {
            "config": {"wide_screen_mode": True},
            "header": {"template": "orange",
                       "title": {"tag": "plain_text",
                                 "content": f"待审批：{req.title}"}},
            "elements": elements,
        },
    }


def decrypt_callback(encrypt_b64: str, encrypt_key: str) -> dict:
    """飞书加密回调解密：AES-256-CBC，key=SHA256(encrypt_key)，IV=密文前16字节。"""
    try:
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    except ImportError as e:  # pragma: no cover
        raise ConnectorError(f"cryptography 不可用，无法解密飞书回调: {e}")
    raw = base64.b64decode(encrypt_b64)
    if len(raw) <= 16:
        raise ConnectorError("飞书加密回调数据过短")
    iv, ciphertext = raw[:16], raw[16:]
    key = hashlib.sha256(encrypt_key.encode("utf-8")).digest()
    decryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
    plain = decryptor.update(ciphertext) + decryptor.finalize()
    pad = plain[-1]
    if pad < 1 or pad > 16:
        raise ConnectorError("飞书回调解密填充非法（Encrypt Key 可能不符）")
    return json.loads(plain[:-pad].decode("utf-8"))


def parse_card_callback(body: Any, verification_token: str = "",
                        encrypt_key: str = "") -> Optional[ApprovalDecision]:
    """解析飞书回调：url_verification 返回 None（由路由回 challenge）；
    card.action.trigger 返回决策；验签失败抛 ConnectorError。"""
    if not isinstance(body, dict):
        raise ConnectorError("飞书回调体不是 JSON 对象")
    if "encrypt" in body:
        if not encrypt_key:
            raise ConnectorError("收到加密回调但未配置 FEISHU_ENCRYPT_KEY")
        body = decrypt_callback(body["encrypt"], encrypt_key)
    if body.get("type") == "url_verification":
        if verification_token and body.get("token") != verification_token:
            raise ConnectorError("飞书 url_verification token 校验失败")
        return None
    header = body.get("header") or {}
    if verification_token and header.get("token") != verification_token:
        raise ConnectorError("飞书回调 Verification Token 校验失败")
    event = body.get("event") or {}
    if header.get("event_type") != "card.action.trigger" and "action" not in event:
        return None
    action = event.get("action") or {}
    value = action.get("value") or {}
    approval_id = value.get("approval_id")
    act = value.get("action")
    if not approval_id or act not in ("approve", "reject"):
        return None
    operator = event.get("operator") or {}
    approver = operator.get("open_id") or operator.get("user_id") or "feishu-user"
    return ApprovalDecision(approval_id=str(approval_id), decision=act,
                            approver=str(approver), via="feishu_card", raw=body)


class FeishuConnector(Connector):
    id = "feishu"
    platform_label = "飞书"
    required_env = ("FEISHU_WEBHOOK_URL",)
    optional_env = ("FEISHU_SECRET", "FEISHU_VERIFICATION_TOKEN", "FEISHU_ENCRYPT_KEY")
    supports_approval_card = True
    supports_callback = True

    def _send(self, payload: dict) -> SendResult:
        if not self.is_configured():
            return self._not_configured_result()
        url = self.cfg("FEISHU_WEBHOOK_URL")
        secret = self.cfg("FEISHU_SECRET")
        if secret:
            ts = int(time.time())
            payload = {**payload, "timestamp": str(ts), "sign": feishu_sign(secret, ts)}
        r = post_json(url, payload, client=self._http_client)
        body = r.get("body") if isinstance(r.get("body"), dict) else {}
        code = body.get("code", body.get("StatusCode"))
        ok = bool(r["ok"] and code == 0)
        detail = "发送成功" if ok else (
            f"飞书 code={code} msg={body.get('msg') or body.get('StatusMessage')}"
            if code not in (None, 0) else (r.get("error") or "发送失败"))
        return self._record(SendResult(
            ok=ok, connector=self.id,
            status=STATUS_CONNECTED if ok else STATUS_ERROR,
            detail=detail, platform_code=code, attempts=r["attempts"],
            target=target_kind(url)))

    def notify(self, msg: NotifyMessage) -> SendResult:
        return self._send(build_card_payload(msg))

    def send_approval_card(self, req: ApprovalRequest, approve_url: str = "",
                           reject_url: str = "") -> SendResult:
        return self._send(build_approval_card_payload(req))

    def parse_callback(self, headers: dict, body: Any) -> Optional[ApprovalDecision]:
        return parse_card_callback(body, self.cfg("FEISHU_VERIFICATION_TOKEN"),
                                   self.cfg("FEISHU_ENCRYPT_KEY"))

    def challenge_response(self, body: Any) -> Optional[dict]:
        """url_verification 时返回 {"challenge": ...}，否则 None。"""
        if isinstance(body, dict) and body.get("type") == "url_verification":
            token = self.cfg("FEISHU_VERIFICATION_TOKEN")
            if token and body.get("token") != token:
                raise ConnectorError("飞书 url_verification token 校验失败")
            return {"challenge": body.get("challenge", "")}
        return None
