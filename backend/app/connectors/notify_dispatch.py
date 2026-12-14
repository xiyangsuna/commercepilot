"""连接器平面事件总线与调度（deep2-notify）。

出站：站内事件（日报就绪 hotspot_daily / 告警 alert / 分析报告
analysis_report / 待审批 approval_request / 任务完成 task_done / 测试 test）
→ 推送规则路由 → 各平台适配器发送 → 投递运行记录；失败进重试队列
（退避 30s/2m/10m/30m/1h，最多 5 次），run_due_retries 驱动重试。

入站：平台回调 → 适配器 handle_callback 归一化 → approval_decision
落既有审批状态机（approvals.decide）；其余事件记录日志供 Q/P 线消费。

诚实口径：未配置平台记 skipped（needs_config），停用平台记 skipped
（已停用），不假装已推送；运行记录含中文失败原因。
"""
from datetime import datetime, timezone
from typing import Optional

from . import approvals, notify_store
from .base import ConnectorError, env
from .connector_base import (CAT_DISABLED, EVENT_KINDS, InboundEvent,
                             OutboundMessage, PlatformConnector, TaskRequest,
                             result_fail)
from .notify_discord import DiscordConnector
from .notify_email import EmailConnector
from .notify_legacy import LEGACY_ADAPTERS
from .notify_qq import QqConnector
from .notify_slack import SlackConnector
from .notify_teams import TeamsConnector
from .notify_telegram import TelegramConnector
from .notify_wechat_mp import WeChatMpConnector
from .notify_wecom_app import WeComAppConnector
from .notify_whatsapp import WhatsAppConnector
from .tokens import approval_url, url_approval_enabled

_ADAPTER_CLASSES = LEGACY_ADAPTERS + (
    WeComAppConnector, WeChatMpConnector, QqConnector,
    SlackConnector, DiscordConnector, TelegramConnector, TeamsConnector,
    WhatsAppConnector, EmailConnector,
)
_adapters: dict = {}
_http_override = None
_smtp_factory = None

LEGACY_IDS = tuple(c.platform_id for c in LEGACY_ADAPTERS)


def set_http_client(client) -> None:
    """测试注入：之后新建的适配器共用此 httpx client。"""
    global _http_override
    _http_override = client
    _adapters.clear()


def set_smtp_factory(factory) -> None:
    global _smtp_factory
    _smtp_factory = factory
    _adapters.pop("email", None)


def reset_adapters() -> None:
    _adapters.clear()


def get_adapter(platform_id: str) -> PlatformConnector:
    if platform_id not in _adapters:
        for cls in _ADAPTER_CLASSES:
            if cls.platform_id == platform_id:
                if platform_id == "email":
                    _adapters[platform_id] = cls(
                        http_client=_http_override, smtp_factory=_smtp_factory)
                else:
                    _adapters[platform_id] = cls(http_client=_http_override)
                break
        else:
            raise KeyError(f"未知平台: {platform_id}")
    return _adapters[platform_id]


def all_adapters() -> list:
    return [get_adapter(c.platform_id) for c in _ADAPTER_CLASSES]


def resolve(platform_id: str) -> tuple:
    """返回 (adapter, cfg, enabled, sources)。"""
    adapter = get_adapter(platform_id)
    cfg, enabled, sources = notify_store.resolve_config(
        platform_id, adapter.config_fields())
    return adapter, cfg, enabled, sources


def platform_status(platform_id: str) -> dict:
    adapter, cfg, enabled, sources = resolve(platform_id)
    status = adapter.sync_status(cfg)
    status.update({
        "group": adapter.group,
        "enabled": enabled,
        "capabilities": adapter.capabilities(),
        "borrow": adapter.borrow,
        "callback_path": adapter.callback_path(),
        "config_fields": [f.to_dict() for f in adapter.config_fields()],
        "config": notify_store.masked_config(
            platform_id, adapter.config_fields())["values"],
    })
    if not enabled:
        status["status"] = "disabled"
    return status


def all_platform_status() -> dict:
    items = [platform_status(a.platform_id) for a in all_adapters()]
    return {"platforms": items,
            "configured_count": sum(1 for i in items if i["configured"]),
            "total": len(items),
            "rules": notify_store.get_rules(),
            "delivery_counts": notify_store.delivery_counts(),
            "encryption": notify_store.encryption_mode()}


def target_platforms(event_kind: str, platforms: list = None) -> list:
    """按推送规则解析目标平台（显式 platforms 优先于规则）。"""
    if platforms:
        return [p for p in platforms]
    rules = notify_store.get_rules()
    rule = rules.get(event_kind) or {"platforms": None, "enabled": True}
    if not rule.get("enabled", True):
        return []
    wanted = rule.get("platforms")
    ids = [a.platform_id for a in all_adapters()]
    if wanted is None:
        return ids
    return [p for p in ids if p in wanted]


def _attempt_delivery(delivery_id: str, platform_id: str,
                      payload: dict) -> dict:
    adapter, cfg, enabled, _ = resolve(platform_id)
    if not enabled:
        result = result_fail(platform_id, "平台已停用，未发送",
                             category=CAT_DISABLED, status="disabled",
                             attempts=0)
        notify_store.record_attempt(delivery_id, result)
        return result
    kind = payload.get("mode") or "message"
    if kind == "task":
        task = TaskRequest(**payload["task"])
        result = adapter.create_task(cfg, task)
    else:
        msg = OutboundMessage(**payload["message"])
        result = adapter.send_message(cfg, msg)
    notify_store.record_attempt(delivery_id, result)
    return result


def _dispatch(event_kind: str, payload: dict, platforms: list = None,
              task_id: str = "") -> dict:
    targets = target_platforms(event_kind, platforms)
    results, deliveries = {}, {}
    for pid in targets:
        did = notify_store.create_delivery(event_kind, pid, payload,
                                           task_id=task_id)
        deliveries[pid] = did
        results[pid] = _attempt_delivery(did, pid, payload)
    sent = [pid for pid, r in results.items() if r.get("ok")]
    return {"event_kind": event_kind, "sent_to": sent, "results": results,
            "deliveries": deliveries, "any_sent": bool(sent)}


def publish_event(event_kind: str, message: OutboundMessage,
                  platforms: list = None) -> dict:
    """事件总线出站：消息类事件（日报/告警/报告/任务完成/测试）。"""
    if event_kind not in EVENT_KINDS:
        raise ConnectorError(f"未知事件类型: {event_kind}")
    payload = {"mode": "message",
               "message": {"title": message.title, "body": message.body,
                           "fields": [list(f) for f in message.fields],
                           "link_url": message.link_url, "kind": event_kind,
                           "severity": message.severity}}
    return _dispatch(event_kind, payload, platforms)


def publish_task(task: TaskRequest, platforms: list = None) -> dict:
    """事件总线出站：待审批任务（各平台 create_task）。"""
    payload = {"mode": "task",
               "task": {"task_id": task.task_id, "kind": task.kind,
                        "title": task.title, "summary": task.summary,
                        "detail": task.detail, "approve_url": task.approve_url,
                        "reject_url": task.reject_url, "ref_id": task.ref_id}}
    return _dispatch("approval_request", payload, platforms,
                     task_id=task.task_id)


def send_test(platform_id: str) -> dict:
    adapter, cfg, enabled, _ = resolve(platform_id)
    if not enabled:
        result = result_fail(platform_id, "平台已停用，未发送测试消息",
                             category=CAT_DISABLED, status="disabled",
                             attempts=0)
        did = notify_store.create_delivery("test", platform_id,
                                           {"mode": "message", "message": {
                                               "title": "CommercePilot 连接器测试",
                                               "body": "", "fields": [],
                                               "link_url": "", "kind": "test",
                                               "severity": "info"}})
        notify_store.record_attempt(did, result)
        return result
    msg = OutboundMessage(
        title="CommercePilot 连接器测试",
        body="这是一条连接器连通性测试消息。收到说明该平台配置正确。",
        kind="test")
    payload = {"mode": "message",
               "message": {"title": msg.title, "body": msg.body, "fields": [],
                           "link_url": "", "kind": "test", "severity": "info"}}
    did = notify_store.create_delivery("test", platform_id, payload)
    result = adapter.connect_test(cfg)
    notify_store.record_attempt(did, result)
    result["delivery_id"] = did
    return result


def run_due_retries(now: datetime = None, limit: int = 20) -> dict:
    """重试队列驱动：执行到期投递（协调者可挂自动化调度周期调用）。"""
    now = now or datetime.now(timezone.utc)
    due = notify_store.due_deliveries(now=now, limit=limit)
    retried = []
    for d in due:
        result = _attempt_delivery(d["id"], d["platform"], d["payload"])
        retried.append({"id": d["id"], "platform": d["platform"],
                        "ok": bool(result.get("ok")),
                        "detail_zh": result.get("detail_zh", "")})
    return {"retried": len(retried), "items": retried}


def retry_delivery(delivery_id: str) -> dict:
    d = notify_store.get_delivery(delivery_id)
    if not d:
        raise ConnectorError(f"投递记录不存在: {delivery_id}")
    result = _attempt_delivery(delivery_id, d["platform"], d["payload"])
    return {"delivery": notify_store.get_delivery(delivery_id),
            "result": result}


def handle_inbound(platform_id: str, headers: dict, raw_body: bytes) -> dict:
    """入站回调：适配器归一化 → 审批决策落状态机 → 日志留痕。"""
    adapter, cfg, enabled, _ = resolve(platform_id)
    event: InboundEvent = adapter.handle_callback(cfg, headers or {}, raw_body)
    handled, outcome = False, {}
    if event.event_type == "approval_decision":
        from .base import ApprovalDecision
        decision = ApprovalDecision(
            approval_id=event.task_id, decision=event.decision,
            approver=event.actor, via=f"{platform_id}_callback")
        outcome = approvals.decide(decision)
        handled = True
    notify_store.log_inbound(
        platform_id, event.event_type, event.task_id, event.decision,
        event.actor, handled,
        event.detail or (outcome.get("approval", {}).get("status", "")
                         if outcome else ""))
    return {"handled": handled, "event": event.to_dict(),
            "response": event.response,
            "response_status": event.response_status, "outcome": outcome}


def send_approval_tasks(req, platforms: list = None,
                        callback_base_url: str = "") -> dict:
    """审批单 → 新平台 create_task（既有四家由 approvals.send_approval_cards
    负责；本函数供其钩子调用并合并结果，避免重复发送）。"""
    approve_u = reject_u = ""
    base = callback_base_url or env("CONNECTOR_CALLBACK_BASE_URL")
    if base and url_approval_enabled():
        approve_u = approval_url(base, req.id, "approve")
        reject_u = approval_url(base, req.id, "reject")
    task = TaskRequest(task_id=req.id, kind="approval", title=req.title,
                       summary=req.summary, detail=req.detail,
                       approve_url=approve_u, reject_url=reject_u,
                       ref_id=req.ref_id)
    targets = [p for p in target_platforms("approval_request", platforms)
               if p not in LEGACY_IDS]
    if not targets:
        return {"sent_to": [], "results": {}}
    return publish_task(task, platforms=targets)
