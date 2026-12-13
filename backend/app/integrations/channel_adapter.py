"""客服发送渠道适配器（企业级闭环 P0-5）。

ChannelAdapter 抽象统一「把批准后的回复发给买家」这一动作：
- 默认实现 ManualCopyChannelAdapter（复制工作流）：返回一键复制文本，
  商家在千牛/拼多多商家后台粘贴发送后回系统确认（confirm-sent）。
- 平台开放接口（淘宝/拼多多官方消息 API 等）以后以新适配器接入，
  send() 直接完成发送并返回 external_id，状态机不变。

适配器只负责「准备/执行发送」，不直接改工单状态；状态流转由
services.support 的 confirm_sent / resolve_ticket 统一落库。
"""
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Optional


@dataclass
class SendResult:
    ok: bool
    channel: str
    status: str  # awaiting_manual_send | sent | failed
    copy_text: str = ""
    requires_manual_send: bool = False
    message: str = ""
    external_id: Optional[str] = None


class ChannelAdapter(ABC):
    """发送渠道抽象：send(ticket) -> SendResult。"""

    name = "base"

    @abstractmethod
    def send(self, ticket: dict) -> SendResult:
        raise NotImplementedError


class ManualCopyChannelAdapter(ChannelAdapter):
    """复制工作流（默认）：产出可一键复制的回复文本，人工粘贴发送。"""

    name = "manual_copy"

    def send(self, ticket: dict) -> SendResult:
        text = (ticket.get("final_reply") or ticket.get("draft") or "").strip()
        if not text:
            return SendResult(ok=False, channel=self.name, status="failed",
                              message="工单无可发送的回复文本")
        order_hint = f"（订单 {ticket['order_id']}）" if ticket.get("order_id") else ""
        return SendResult(
            ok=True, channel=self.name, status="awaiting_manual_send",
            copy_text=text, requires_manual_send=True,
            message=f"请复制回复文本，到平台商家后台{order_hint}粘贴发送，发送后回系统点「确认已发送」。")


_ADAPTERS: dict[str, ChannelAdapter] = {ManualCopyChannelAdapter.name: ManualCopyChannelAdapter()}
DEFAULT_CHANNEL = ManualCopyChannelAdapter.name


def register_channel_adapter(adapter: ChannelAdapter) -> None:
    """注册新渠道适配器（平台开放接口接入点）。"""
    _ADAPTERS[adapter.name] = adapter


def get_channel_adapter(name: Optional[str] = None) -> ChannelAdapter:
    key = name or DEFAULT_CHANNEL
    if key not in _ADAPTERS:
        raise ValueError(f"未知发送渠道: {key}（可用: {sorted(_ADAPTERS)}）")
    return _ADAPTERS[key]


def list_channel_adapters() -> list:
    return [{"name": name, "default": name == DEFAULT_CHANNEL,
             "requires_manual_send": name == ManualCopyChannelAdapter.name}
            for name in sorted(_ADAPTERS)]
