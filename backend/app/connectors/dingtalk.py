"""钉钉适配器：自定义机器人 webhook（加签）+ 行动卡片 + 出站回调解析。

官方要点（钉钉开放平台「自定义机器人」文档）：
- webhook: https://oapi.dingtalk.com/robot/send?access_token=xxx
- 加签：timestamp=毫秒时间戳；sign=URL编码(Base64(HMAC-SHA256(
  key=secret, msg=f"{timestamp}\\n{secret}")))，拼为查询参数。
- 成功响应：{"errcode":0,"errmsg":"ok"}；errcode 非 0 为失败。
- 行动卡片 actionCard：btns[{title, actionURL}]——按钮打开 URL，
  无服务端回调，故审批按钮走签名 URL（tokens.py）。
- 出站机器人回调：用户 @机器人 发文本，平台 POST
  {msgtype:"text", text:{content}, senderNick, senderStaffId, ...}；
  解析「批准 <id>」/「驳回 <id>」指令为审批决策。配置
  DINGTALK_OUTGOING_TOKEN 时校验请求头 token。
"""
import base64
import hashlib
import hmac
import re
import time
import urllib.parse
from typing import Any, Optional

from .base import (ApprovalDecision, ApprovalRequest, Connector,
                   ConnectorError, NotifyMessage, SendResult, env,
                   target_kind, STATUS_CONNECTED, STATUS_ERROR)
from .http_client import post_json


def dingtalk_sign(secret: str, timestamp_ms: int) -> str:
    """钉钉加签：HMAC-SHA256(key=secret, msg=f"{ts}\\n{secret}") → Base64 → URL 编码。"""
    msg = f"{timestamp_ms}\n{secret}".encode("utf-8")
    digest = hmac.new(secret.encode("utf-8"), msg, hashlib.sha256).digest()
    return urllib.parse.quote_plus(base64.b64encode(digest).decode("utf-8"))


def build_signed_url(webhook_url: str, secret: str, timestamp_ms: int = None) -> str:
    if not secret:
        return webhook_url
    ts = int(timestamp_ms if timestamp_ms is not None else time.time() * 1000)
    sep = "&" if "?" in webhook_url else "?"
    return f"{webhook_url}{sep}timestamp={ts}&sign={dingtalk_sign(secret, ts)}"


def build_markdown_payload(msg: NotifyMessage) -> dict:
    lines = [f"### {msg.title}", ""]
    if msg.body:
        lines.append(msg.body)
    for label, value in msg.fields:
        lines.append(f"- **{label}**：{value}")
    if msg.link_url:
        lines += ["", f"[查看详情]({msg.link_url})"]
    return {"msgtype": "markdown",
            "markdown": {"title": msg.title, "text": "\n".join(lines)}}


def build_action_card_payload(req: ApprovalRequest, approve_url: str,
                              reject_url: str) -> dict:
    text = [f"### 待审批：{req.title}", "", req.summary]
    if req.detail:
        text += ["", req.detail]
    text += ["", f"审批单号：`{req.id}`（类型 {req.kind}，关联 {req.ref_id}）"]
    return {
        "msgtype": "actionCard",
        "actionCard": {
            "title": f"待审批：{req.title}",
            "text": "\n".join(text),
            "btnOrientation": "1",
            "btns": [
                {"title": "批准", "actionURL": approve_url},
                {"title": "驳回", "actionURL": reject_url},
            ],
        },
    }


_CMD_RE = re.compile(r"^\s*(批准|通过|approve|驳回|拒绝|reject)\s+([A-Za-z0-9\-_]+)\s*$",
                     re.IGNORECASE)


def parse_outgoing_callback(body: Any) -> Optional[ApprovalDecision]:
    """解析钉钉出站机器人文本回调为审批决策；非指令返回 None。"""
    if not isinstance(body, dict) or body.get("msgtype") != "text":
        return None
    content = ((body.get("text") or {}).get("content") or "").strip()
    # 去掉 @机器人 前缀（平台 content 不含 @，防御性处理）
    content = re.sub(r"^@\S+\s+", "", content)
    m = _CMD_RE.match(content)
    if not m:
        return None
    decision = "approve" if m.group(1).lower() in ("批准", "通过", "approve") else "reject"
    approver = body.get("senderStaffId") or body.get("senderNick") or "dingtalk-user"
    return ApprovalDecision(approval_id=m.group(2), decision=decision,
                            approver=str(approver), via="dingtalk_outgoing",
                            raw=body)


class DingTalkConnector(Connector):
    id = "dingtalk"
    platform_label = "钉钉"
    required_env = ("DINGTALK_WEBHOOK_URL",)
    optional_env = ("DINGTALK_SECRET", "DINGTALK_OUTGOING_TOKEN")
    supports_approval_card = True
    supports_callback = True

    def _send(self, payload: dict) -> SendResult:
        if not self.is_configured():
            return self._not_configured_result()
        url = build_signed_url(self.cfg("DINGTALK_WEBHOOK_URL"), self.cfg("DINGTALK_SECRET"))
        r = post_json(url, payload, client=self._http_client)
        body = r.get("body") if isinstance(r.get("body"), dict) else {}
        errcode = body.get("errcode")
        ok = bool(r["ok"] and errcode == 0)
        detail = "发送成功" if ok else (
            f"钉钉 errcode={errcode} errmsg={body.get('errmsg')}" if errcode not in (None, 0)
            else (r.get("error") or "发送失败"))
        return self._record(SendResult(
            ok=ok, connector=self.id,
            status=STATUS_CONNECTED if ok else STATUS_ERROR,
            detail=detail, platform_code=errcode, attempts=r["attempts"],
            target=target_kind(url)))

    def notify(self, msg: NotifyMessage) -> SendResult:
        return self._send(build_markdown_payload(msg))

    def send_approval_card(self, req: ApprovalRequest, approve_url: str = "",
                           reject_url: str = "") -> SendResult:
        if not approve_url or not reject_url:
            return self._record(SendResult(
                ok=False, connector=self.id, status=STATUS_ERROR,
                detail="钉钉行动卡片需要签名审批 URL（检查 CONNECTOR_APPROVAL_SECRET 与回调基址）"))
        return self._send(build_action_card_payload(req, approve_url, reject_url))

    def parse_callback(self, headers: dict, body: Any) -> Optional[ApprovalDecision]:
        expected = self.cfg("DINGTALK_OUTGOING_TOKEN")
        if expected:
            got = (headers or {}).get("token") or (headers or {}).get("Token") or ""
            if got != expected:
                raise ConnectorError("钉钉出站回调 token 校验失败")
        return parse_outgoing_callback(body)
