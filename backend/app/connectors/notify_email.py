"""Email 适配器：SMTP（Python 标准库 smtplib + email，官方标准库借用）。

发送文本+HTML 卡片（表格字段+按钮链接）；审批为链接模式（邮件无回调，
按钮打开签名 URL 站内审批，明示）。SMTP 传输可注入（测试用假 SMTP）。
"""
import html
import smtplib
import ssl
from email.message import EmailMessage

from .connector_base import (CAT_AUTH, CAT_BAD_REQUEST, CAT_NETWORK,
                             ConfigField, InboundEvent, OutboundMessage,
                             PlatformConnector, TaskRequest, result_fail,
                             result_ok)


def _plain(msg: OutboundMessage) -> str:
    lines = [msg.title, ""]
    if msg.body:
        lines.append(msg.body)
    for k, v in msg.fields:
        lines.append(f"{k}：{v}")
    if msg.link_url:
        lines += ["", f"查看详情：{msg.link_url}"]
    return "\n".join(lines)


def _html_card(msg: OutboundMessage, buttons: list = None) -> str:
    rows = "".join(
        f'<tr><td style="padding:4px 12px 4px 0;color:#666">{html.escape(str(k))}</td>'
        f'<td style="padding:4px 0">{html.escape(str(v))}</td></tr>'
        for k, v in msg.fields)
    btn_html = ""
    if buttons:
        btn_html = "<p>" + "".join(
            f'<a href="{html.escape(url, quote=True)}" '
            f'style="display:inline-block;margin-right:12px;padding:8px 20px;'
            f'background:{color};color:#fff;text-decoration:none;border-radius:4px">'
            f'{html.escape(label)}</a>'
            for label, url, color in buttons) + "</p>"
    link_html = (f'<p><a href="{html.escape(msg.link_url, quote=True)}">查看详情</a></p>'
                 if msg.link_url else "")
    return (
        '<div style="font-family:sans-serif;max-width:640px">'
        f'<h2 style="margin:0 0 12px">{html.escape(msg.title)}</h2>'
        f'<p style="white-space:pre-wrap">{html.escape(msg.body or "")}</p>'
        f'<table>{rows}</table>{btn_html}{link_html}'
        '<p style="color:#999;font-size:12px">CommercePilot 自动发送</p></div>')


class EmailConnector(PlatformConnector):
    platform_id = "email"
    label = "Email（SMTP）"
    group = "通用"
    borrow = {
        "adopted": "Python 标准库 smtplib + email（官方标准库）",
        "repo": "https://docs.python.org/3/library/smtplib.html",
        "license": "PSF License",
        "integration": "SMTP 发送与 MIME 构建全用标准库；本模块只做卡片 HTML 拼装与错误归一",
    }

    def __init__(self, http_client=None, smtp_factory=None):
        super().__init__(http_client=http_client)
        self._smtp_factory = smtp_factory   # 测试注入假 SMTP

    def config_fields(self) -> list:
        return [
            ConfigField("SMTP_HOST", "SMTP 服务器", required=True,
                        placeholder="smtp.example.com"),
            ConfigField("SMTP_PORT", "端口", placeholder="587",
                        help="587=STARTTLS，465=SSL，25=明文（不推荐）"),
            ConfigField("SMTP_TLS", "加密方式", input_type="select",
                        options=["starttls", "ssl", "none"],
                        help="默认 starttls"),
            ConfigField("SMTP_USERNAME", "用户名"),
            ConfigField("SMTP_PASSWORD", "密码/授权码", secret=True),
            ConfigField("SMTP_FROM", "发件人", required=True,
                        placeholder="noreply@example.com"),
            ConfigField("SMTP_TO", "收件人（逗号分隔）", required=True,
                        placeholder="ops@example.com"),
        ]

    def capabilities(self) -> dict:
        return {"send_text": True, "send_card": True,
                "approval_mode": "link", "approval_callback": False,
                "create_task": True,
                "rate_limit_note": "受邮件服务商配额限制"}

    def _send_mail(self, cfg: dict, subject: str, plain: str,
                   html_body: str) -> dict:
        guard = self._guard(cfg)
        if guard:
            return guard
        host = cfg["SMTP_HOST"]
        port = int(str(cfg.get("SMTP_PORT") or "587").strip() or 587)
        tls = str(cfg.get("SMTP_TLS") or "starttls").strip().lower()
        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = cfg["SMTP_FROM"]
        msg["To"] = cfg["SMTP_TO"]
        msg.set_content(plain)
        msg.add_alternative(html_body, subtype="html")
        try:
            if self._smtp_factory is not None:
                server = self._smtp_factory(host, port)
                server.send_message(msg)
                server.quit()
            elif tls == "ssl":
                with smtplib.SMTP_SSL(host, port, timeout=10,
                                      context=ssl.create_default_context()) as s:
                    self._login(s, cfg)
                    s.send_message(msg)
            else:
                with smtplib.SMTP(host, port, timeout=10) as s:
                    if tls == "starttls":
                        s.starttls(context=ssl.create_default_context())
                    self._login(s, cfg)
                    s.send_message(msg)
        except smtplib.SMTPAuthenticationError:
            return self._record(result_fail(
                self.platform_id, "SMTP 认证失败：请检查用户名与密码/授权码",
                category=CAT_AUTH, retryable=False, target=self._target(host)))
        except (smtplib.SMTPException, OSError) as e:
            return self._record(result_fail(
                self.platform_id,
                f"邮件发送失败：网络或服务器问题（{e.__class__.__name__}），稍后自动重试",
                category=CAT_NETWORK, retryable=True, target=self._target(host)))
        return self._record(result_ok(self.platform_id, target=self._target(host)))

    @staticmethod
    def _login(server, cfg: dict) -> None:
        user = str(cfg.get("SMTP_USERNAME") or "").strip()
        if user:
            server.login(user, str(cfg.get("SMTP_PASSWORD") or ""))

    def send_message(self, cfg: dict, msg: OutboundMessage) -> dict:
        return self._send_mail(cfg, f"[CommercePilot] {msg.title}",
                               _plain(msg), _html_card(msg))

    def create_task(self, cfg: dict, task: TaskRequest) -> dict:
        if not (task.approve_url and task.reject_url):
            return self._record(result_fail(
                self.platform_id,
                "邮件审批为链接模式，需要签名审批 URL（检查审批签名密钥与回调基址）",
                category=CAT_BAD_REQUEST))
        msg = OutboundMessage(
            title=f"待审批：{task.title}", body=task.summary,
            fields=[("审批单号", task.task_id)]
            + ([("详情", task.detail)] if task.detail else []),
            severity="warning")
        buttons = [("批准", task.approve_url, "#2f7cf6"),
                   ("驳回", task.reject_url, "#d64545")]
        r = self._send_mail(cfg, f"[CommercePilot] 待审批：{task.title}",
                            _plain(msg) + f"\n\n批准：{task.approve_url}\n驳回：{task.reject_url}",
                            _html_card(msg, buttons))
        r["approval_mode"] = "link"
        return r

    def handle_callback(self, cfg: dict, headers: dict,
                        raw_body: bytes) -> InboundEvent:
        return InboundEvent(event_type="ignored", platform=self.platform_id,
                            detail="邮件无回调通道，审批经签名 URL")
