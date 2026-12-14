"""通用 Webhook 适配器：JSON POST 兜底通道。

请求体为结构化 JSON（kind/title/body/fields/link_url/approval 段）；
配置 GENERIC_WEBHOOK_SECRET 时附头：
- X-CommercePilot-Timestamp: 秒级时间戳
- X-CommercePilot-Signature: sha256=HMAC-SHA256(secret, f"{ts}.{body}")
回调：对方 POST {"approval_id":..., "decision":"approve|reject",
"approver":...} 并带同样签名头时，parse_callback 验签后解析。
"""
import hashlib
import hmac
import json
import time
from typing import Any, Optional

from .base import (ApprovalDecision, ApprovalRequest, Connector,
                   ConnectorError, NotifyMessage, SendResult, env,
                   target_kind, STATUS_CONNECTED, STATUS_ERROR)
from .http_client import post_json


def sign_payload(secret: str, body_bytes: bytes, timestamp_s: int) -> str:
    msg = f"{timestamp_s}.".encode() + body_bytes
    return "sha256=" + hmac.new(secret.encode(), msg, hashlib.sha256).hexdigest()


def build_notify_payload(msg: NotifyMessage) -> dict:
    return {"kind": msg.kind, "title": msg.title, "body": msg.body,
            "fields": [{"label": k, "value": v} for k, v in msg.fields],
            "link_url": msg.link_url, "source": "commercepilot"}


def render_template_payload(template: str, msg: NotifyMessage) -> dict:
    """自定义 JSON 模板渲染（deep2-notify）：{{title}}/{{body}}/{{kind}}/
    {{link_url}}/{{fields}} 占位替换后解析为 JSON；模板非法抛 ConnectorError。"""
    fields_text = "\n".join(f"{k}：{v}" for k, v in msg.fields)
    rendered = (template
                .replace("{{title}}", msg.title)
                .replace("{{body}}", msg.body or "")
                .replace("{{kind}}", msg.kind)
                .replace("{{link_url}}", msg.link_url or "")
                .replace("{{fields}}", fields_text))
    try:
        data = json.loads(rendered)
    except (ValueError, TypeError) as e:
        raise ConnectorError(f"通用 Webhook 模板不是合法 JSON：{e}")
    if not isinstance(data, dict):
        raise ConnectorError("通用 Webhook 模板渲染结果必须是 JSON 对象")
    return data


def build_approval_payload(req: ApprovalRequest, approve_url: str,
                           reject_url: str) -> dict:
    return {"kind": "approval_request", "title": f"待审批：{req.title}",
            "body": req.summary, "detail": req.detail,
            "approval": {"id": req.id, "kind": req.kind, "ref_id": req.ref_id,
                         "gate": req.gate, "approve_url": approve_url,
                         "reject_url": reject_url},
            "source": "commercepilot"}


def parse_decision_callback(headers: dict, body: Any, secret: str = "") -> Optional[ApprovalDecision]:
    if secret:
        ts = (headers or {}).get("x-commercepilot-timestamp") or ""
        sig = (headers or {}).get("x-commercepilot-signature") or ""
        body_bytes = body if isinstance(body, (bytes, bytearray)) else \
            json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
        try:
            expected = sign_payload(secret, bytes(body_bytes), int(ts))
        except (TypeError, ValueError):
            raise ConnectorError("通用 webhook 回调时间戳非法")
        if not hmac.compare_digest(expected, sig):
            raise ConnectorError("通用 webhook 回调签名校验失败")
    data = body
    if isinstance(data, (bytes, bytearray)):
        data = json.loads(bytes(data).decode("utf-8"))
    if not isinstance(data, dict):
        return None
    approval_id = data.get("approval_id")
    decision = data.get("decision")
    if not approval_id or decision not in ("approve", "reject"):
        return None
    return ApprovalDecision(approval_id=str(approval_id), decision=decision,
                            approver=str(data.get("approver") or "webhook-user"),
                            via="generic_webhook", raw=data)


class GenericWebhookConnector(Connector):
    id = "generic_webhook"
    platform_label = "通用 Webhook"
    required_env = ("GENERIC_WEBHOOK_URL",)
    optional_env = ("GENERIC_WEBHOOK_SECRET", "GENERIC_WEBHOOK_TEMPLATE")
    supports_approval_card = True
    supports_callback = True

    def _send(self, payload: dict) -> SendResult:
        if not self.is_configured():
            return self._not_configured_result()
        url = self.cfg("GENERIC_WEBHOOK_URL")
        headers = {}
        secret = self.cfg("GENERIC_WEBHOOK_SECRET")
        if secret:
            ts = int(time.time())
            body_bytes = json.dumps(payload, ensure_ascii=False,
                                    separators=(",", ":")).encode()
            headers = {"X-CommercePilot-Timestamp": str(ts),
                       "X-CommercePilot-Signature": sign_payload(secret, body_bytes, ts)}
        r = post_json(url, payload, headers=headers, client=self._http_client)
        ok = bool(r["ok"])
        return self._record(SendResult(
            ok=ok, connector=self.id,
            status=STATUS_CONNECTED if ok else STATUS_ERROR,
            detail="发送成功" if ok else (r.get("error") or "发送失败"),
            platform_code=r.get("status_code"), attempts=r["attempts"],
            target=target_kind(url)))

    def notify(self, msg: NotifyMessage) -> SendResult:
        template = self.cfg("GENERIC_WEBHOOK_TEMPLATE")
        if template:
            try:
                return self._send(render_template_payload(template, msg))
            except ConnectorError as e:
                return self._record(SendResult(
                    ok=False, connector=self.id, status=STATUS_ERROR,
                    detail=str(e)))
        return self._send(build_notify_payload(msg))

    def send_approval_card(self, req: ApprovalRequest, approve_url: str = "",
                           reject_url: str = "") -> SendResult:
        return self._send(build_approval_payload(req, approve_url, reject_url))

    def parse_callback(self, headers: dict, body: Any) -> Optional[ApprovalDecision]:
        lower = {str(k).lower(): v for k, v in (headers or {}).items()}
        return parse_decision_callback(lower, body, self.cfg("GENERIC_WEBHOOK_SECRET"))
