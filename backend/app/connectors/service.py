"""连接器场景服务：分析报告推送 / 审批请求 / 热点日报 / 回调处理。

接线点（协调者合并）：
- 深度分析完成（main.py /api/analysis 或 analysis_async 完成处）→
  push_analysis_report(report)
- 客服工单创建后 → request_support_approval(ticket)
- 流水线进入 awaiting_approval → request_pipeline_approval(pid, gate, summary)
- automation.hotspot_scan 完成 → push_hotspot_daily(report)

发送语义：通知类（报告/日报）CONNECTORS_NOTIFY_DIRECT=1（默认）直发，
=0 时改走审批（custom 类型，批准后才发）；审批类动作一律发卡等决策。
"""
from typing import Any, Optional

from . import approvals
from .base import (ApprovalDecision, ConnectorError, NotifyMessage, env)
from .registry import all_connectors, configured_connectors, get_connector


def _notify_direct() -> bool:
    return env("CONNECTORS_NOTIFY_DIRECT") not in ("0", "false", "no")


def _broadcast(msg: NotifyMessage, platforms: list = None) -> dict:
    """广播发送：既有四家走原路径，新平台经事件总线（deep2-notify）。

    platforms 显式指定时尊重指定清单；未指定时按推送规则过滤
    （默认规则为全部，行为与旧版一致）。新平台结果映射为既有
    SendResult 形状合并返回，并写入投递运行记录。
    """
    legacy_ids = ("dingtalk", "feishu", "wecom", "generic_webhook")
    event_kind = msg.kind if msg.kind in (
        "hotspot_daily", "alert", "analysis_report", "approval_request",
        "task_done", "test") else "alert"
    if platforms:
        legacy_targets = [get_connector(p) for p in platforms if p in legacy_ids]
        new_targets = [p for p in platforms if p not in legacy_ids]
    else:
        try:
            from .notify_dispatch import target_platforms
            allowed = target_platforms(event_kind)
        except Exception:
            allowed = list(legacy_ids)
        legacy_targets = [c for c in all_connectors() if c.id in allowed]
        new_targets = [p for p in allowed if p not in legacy_ids]
        try:
            from . import notify_store
            from .notify_dispatch import get_adapter
            for conn in legacy_targets:
                cfg, _en, _src = notify_store.resolve_config(
                    conn.id, get_adapter(conn.id).config_fields())
                conn.apply_config(cfg)
        except Exception:
            pass
    results = {}
    for conn in legacy_targets:
        results[conn.id] = conn.notify(msg).to_dict()
    if new_targets:
        try:
            from .connector_base import OutboundMessage
            from .notify_dispatch import publish_event
            out = publish_event(event_kind, OutboundMessage(
                title=msg.title, body=msg.body, fields=list(msg.fields),
                link_url=msg.link_url, kind=event_kind),
                platforms=new_targets)
            for pid, r in (out.get("results") or {}).items():
                results[pid] = {
                    "ok": bool(r.get("ok")), "connector": pid,
                    "status": r.get("status", "error"),
                    "detail": r.get("detail_zh", ""),
                    "platform_code": r.get("platform_code"),
                    "attempts": r.get("attempts", 0),
                    "target": r.get("target", "")}
        except Exception:
            pass  # 新平台失败不阻断既有广播
    sent = [cid for cid, r in results.items() if r["ok"]]
    return {"sent_to": sent, "results": results,
            "any_sent": bool(sent)}


def push_analysis_report(report: dict, platforms: list = None,
                         callback_base_url: str = "") -> dict:
    """深度分析报告卡片推送。report 含 conclusion/confidence/evidence 等。"""
    conclusion = str(report.get("conclusion") or report.get("summary") or "")
    confidence = report.get("confidence")
    fields = []
    if confidence is not None:
        fields.append(("置信度", f"{float(confidence):.3f}"))
    if report.get("question"):
        fields.append(("分析问题", str(report["question"])[:120]))
    evidence = report.get("evidence") or report.get("evidence_chain") or []
    if evidence:
        fields.append(("证据条数", str(len(evidence))))
    msg = NotifyMessage(
        title="深度分析报告",
        body=conclusion[:1500],
        fields=fields,
        link_url=str(report.get("report_url") or ""),
        kind="analysis_report")
    if _notify_direct():
        return {"mode": "direct", **_broadcast(msg, platforms)}
    req = approvals.create_approval(
        "custom", str(report.get("run_id") or "analysis"),
        "分析报告外发审批", conclusion[:300])
    approvals.send_approval_cards(req, platforms, callback_base_url)
    return {"mode": "approval", "approval": req.to_dict()}


def push_hotspot_daily(report: dict, platforms: list = None,
                       callback_base_url: str = "") -> dict:
    """热点日报推送（automation.hotspot_scan 挂接点）。"""
    items = report.get("hotspots") or report.get("items") or []
    lines = []
    for i, h in enumerate(items[:8], 1):
        title = h.get("title") or h.get("keyword") or str(h)
        heat = h.get("heat") or h.get("score") or ""
        lines.append(f"{i}. {title}" + (f"（热度 {heat}）" if heat != "" else ""))
    msg = NotifyMessage(
        title=f"热点日报 {report.get('date') or ''}".strip(),
        body="\n".join(lines) or "今日暂无热点条目",
        link_url=str(report.get("report_url") or ""),
        kind="hotspot_daily")
    if _notify_direct():
        return {"mode": "direct", **_broadcast(msg, platforms)}
    req = approvals.create_approval(
        "custom", f"hotspot-{report.get('date') or 'daily'}",
        "热点日报外发审批", msg.body[:300])
    approvals.send_approval_cards(req, platforms, callback_base_url)
    return {"mode": "approval", "approval": req.to_dict()}


def request_support_approval(ticket: dict, platforms: list = None,
                             callback_base_url: str = "") -> dict:
    """客服草稿审批：发卡到已配置平台，决策落工单状态。"""
    req = approvals.create_approval(
        "support_ticket", ticket["id"],
        f"客服草稿审批（{ticket.get('category', '')}）",
        (ticket.get("text") or "")[:200],
        detail=f"拟回复草稿：{(ticket.get('draft') or '')[:500]}")
    approvals.send_approval_cards(req, platforms, callback_base_url)
    return {"approval": req.to_dict()}


def request_pipeline_approval(pipeline_id: str, gate: str, summary: str,
                              detail: str = "", platforms: list = None,
                              callback_base_url: str = "") -> dict:
    """开店流水线审批门：发卡，决策落 approve_pipeline。"""
    req = approvals.create_approval(
        "pipeline_gate", pipeline_id, f"开店流水线审批（{gate}）",
        summary, detail=detail, gate=gate)
    approvals.send_approval_cards(req, platforms, callback_base_url)
    return {"approval": req.to_dict()}


def send_test_message(platform: str) -> dict:
    conn = get_connector(platform)
    msg = NotifyMessage(
        title="CommercePilot 连接器测试",
        body="这是一条连接器连通性测试消息。收到说明 webhook 配置正确。",
        kind="test")
    return conn.notify(msg).to_dict()


def handle_callback(platform: str, headers: dict, body: Any) -> dict:
    """平台回调入口：解析决策并落状态。挑战类回调由 router 单独处理。"""
    conn = get_connector(platform)
    decision: Optional[ApprovalDecision] = conn.parse_callback(headers or {}, body)
    if decision is None:
        return {"handled": False, "detail": "非审批决策回调（已忽略）"}
    result = approvals.decide(decision)
    return {"handled": True, **result}


def handle_url_approval(token: str, approver: str = "url-approver") -> dict:
    """签名 URL 审批入口（钉钉/企业微信按钮）。"""
    from .tokens import verify_approval_token
    parsed = verify_approval_token(token)
    decision = ApprovalDecision(
        approval_id=parsed["approval_id"], decision=parsed["action"],
        approver=approver, via="signed_url")
    return approvals.decide(decision)


def connector_status() -> dict:
    from .registry import list_connector_status
    from .domestic_mcp import list_domestic_mcp_status
    from .tokens import url_approval_enabled
    status = list_connector_status()
    status["url_approval_enabled"] = url_approval_enabled()
    status["notify_direct"] = _notify_direct()
    status["domestic_mcp"] = list_domestic_mcp_status()
    from .freefall_connector import freefall_status
    status["freefall"] = freefall_status()
    status["pending_approvals"] = approvals.list_approvals(status="pending")
    return status
