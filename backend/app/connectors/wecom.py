"""企业微信适配器：群机器人 webhook（markdown/图文）。

官方要点（企业微信「群机器人」文档）：
- webhook: https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=xxx
- markdown：{"msgtype":"markdown","markdown":{"content":...}}
  （支持 <font color>、[链接](url) 等子集）。
- 图文 news：{"msgtype":"news","news":{"articles":[{title,description,url,picurl}]}}
- 成功响应：{"errcode":0,"errmsg":"ok"}。
- 群机器人无按钮回调：审批走 markdown 内签名 URL 链接。
"""
from typing import Any, Optional

from .base import (ApprovalDecision, ApprovalRequest, Connector,
                   NotifyMessage, SendResult, env, target_kind,
                   STATUS_CONNECTED, STATUS_ERROR)
from .http_client import post_json


def build_markdown_payload(msg: NotifyMessage) -> dict:
    lines = [f"**{msg.title}**", ""]
    if msg.body:
        lines.append(msg.body)
    for label, value in msg.fields:
        lines.append(f"> {label}：<font color=\"comment\">{value}</font>")
    if msg.link_url:
        lines += ["", f"[查看详情]({msg.link_url})"]
    return {"msgtype": "markdown", "markdown": {"content": "\n".join(lines)}}


def build_news_payload(msg: NotifyMessage) -> dict:
    return {"msgtype": "news", "news": {"articles": [{
        "title": msg.title,
        "description": (msg.body or "")[:512],
        "url": msg.link_url or "",
        "picurl": "",
    }]}}


def build_approval_payload(req: ApprovalRequest, approve_url: str,
                           reject_url: str) -> dict:
    lines = [f"**待审批：{req.title}**", "", req.summary]
    if req.detail:
        lines += ["", req.detail]
    lines += ["", f"审批单号：{req.id}（类型 {req.kind}，关联 {req.ref_id}）",
              "", f"[批准]({approve_url})　　[驳回]({reject_url})",
              "<font color=\"warning\">链接含签名且 24 小时内有效，请勿转发</font>"]
    return {"msgtype": "markdown", "markdown": {"content": "\n".join(lines)}}


class WeComConnector(Connector):
    id = "wecom"
    platform_label = "企业微信"
    required_env = ("WECOM_WEBHOOK_URL",)
    optional_env = ()
    supports_approval_card = True
    supports_callback = False  # 群机器人无回调，审批走签名 URL

    def _send(self, payload: dict) -> SendResult:
        if not self.is_configured():
            return self._not_configured_result()
        url = self.cfg("WECOM_WEBHOOK_URL")
        r = post_json(url, payload, client=self._http_client)
        body = r.get("body") if isinstance(r.get("body"), dict) else {}
        errcode = body.get("errcode")
        ok = bool(r["ok"] and errcode == 0)
        detail = "发送成功" if ok else (
            f"企业微信 errcode={errcode} errmsg={body.get('errmsg')}"
            if errcode not in (None, 0) else (r.get("error") or "发送失败"))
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
                detail="企业微信审批需要签名审批 URL（检查 CONNECTOR_APPROVAL_SECRET 与回调基址）"))
        return self._send(build_approval_payload(req, approve_url, reject_url))

    def parse_callback(self, headers: dict, body: Any) -> Optional[ApprovalDecision]:
        return None  # 群机器人无服务端回调；审批经签名 URL 入口
