"""审批服务：建单 → 发卡 → 回调决策 → handler 落既有状态机。

内置 handler：
- support_ticket：db 工单 pending_approval → approved/rejected，
  语义与 POST /api/support/tickets/{id}/approve|reject 一致
  （已批准不可重复批准/不可驳回，已驳回不可重复驳回）。
- pipeline_gate：agents.pipeline_graph.approve_pipeline。
- custom：仅记录决策（供演示/扩展），不落业务状态。

审批单存进程内（演示级，与 ERP 集成幂等表同口径）；生产部署应落库
（approval_id 唯一键）——见 docs/connectors/README.md 安全节。
决策写 trace 事件 connector_approval（审计留痕）。
"""
import uuid
from typing import Callable, Optional

from .. import db
from .base import (ApprovalDecision, ApprovalRequest, ConnectorError,
                   now_iso)
from .tokens import approval_url, url_approval_enabled

_store: dict = {}
_handlers: dict = {}


def reset_approvals() -> None:
    _store.clear()


def register_handler(kind: str, fn: Callable) -> None:
    _handlers[kind] = fn


def _audit(approval: ApprovalRequest, event: str, extra: dict = None) -> None:
    try:
        rid = f"connector-{approval.id}"
        seq = db.next_trace_seq(rid)
        payload = {"event": event, "approval_id": approval.id,
                   "kind": approval.kind, "ref_id": approval.ref_id,
                   "status": approval.status, **(extra or {})}
        db.add_trace(rid, seq, "connector_approval", "Connector",
                     payload, now_iso(), node="connectors")
    except Exception:
        pass  # 审计失败不阻断审批主流程（trace 为观测层）


# ---- 内置 handler ----

def _support_ticket_handler(req: ApprovalRequest, decision: ApprovalDecision) -> dict:
    t = db.get_ticket(req.ref_id)
    if not t:
        raise ConnectorError(f"工单不存在: {req.ref_id}")
    if decision.decision == "approve":
        if t["status"] == "approved":
            raise ConnectorError("conflict: 工单已批准，不可重复批准")
        t["status"] = "approved"
    else:
        if t["status"] == "approved":
            raise ConnectorError("conflict: 工单已批准，不可驳回")
        if t["status"] == "rejected":
            raise ConnectorError("conflict: 工单已驳回，不可重复驳回")
        t["status"] = "rejected"
    t["approved_by"] = decision.approver
    t["approved_at"] = now_iso()
    db.save_ticket(t)
    return {"ticket_id": t["id"], "status": t["status"]}


def _pipeline_gate_handler(req: ApprovalRequest, decision: ApprovalDecision) -> dict:
    from ..agents.pipeline_graph import approve_pipeline
    payload, error = approve_pipeline(req.ref_id, req.gate,
                                      decision.decision, decision.reason or None)
    if error:
        raise ConnectorError(f"pipeline 审批失败: {error}")
    return {"pipeline_id": req.ref_id, "gate": req.gate,
            "status": payload.get("status")}


def _custom_handler(req: ApprovalRequest, decision: ApprovalDecision) -> dict:
    return {"ref_id": req.ref_id, "decision": decision.decision}


register_handler("support_ticket", _support_ticket_handler)
register_handler("pipeline_gate", _pipeline_gate_handler)
register_handler("custom", _custom_handler)


# ---- 审批单生命周期 ----

def create_approval(kind: str, ref_id: str, title: str, summary: str,
                    detail: str = "", gate: str = "") -> ApprovalRequest:
    if kind not in _handlers:
        raise ConnectorError(f"未知审批类型: {kind}（已注册 {sorted(_handlers)}）")
    req = ApprovalRequest(
        id=f"APR-{uuid.uuid4().hex[:10]}", kind=kind, ref_id=ref_id,
        title=title, summary=summary, detail=detail, gate=gate,
        created_at=now_iso())
    _store[req.id] = req
    _audit(req, "approval_created")
    return req


def get_approval(approval_id: str) -> Optional[ApprovalRequest]:
    return _store.get(approval_id)


def list_approvals(status: str = "") -> list:
    items = list(_store.values())
    if status:
        items = [a for a in items if a.status == status]
    return [a.to_dict() for a in items]


def send_approval_cards(req: ApprovalRequest, platforms: list = None,
                        callback_base_url: str = "") -> ApprovalRequest:
    """向已配置平台发送审批卡片；URL 型平台需 callback_base_url+签名密钥。"""
    from .registry import all_connectors, get_connector
    targets = [get_connector(p) for p in platforms] if platforms else all_connectors()
    approve_u = reject_u = ""
    if callback_base_url and url_approval_enabled():
        approve_u = approval_url(callback_base_url, req.id, "approve")
        reject_u = approval_url(callback_base_url, req.id, "reject")
    for conn in targets:
        if not conn.is_configured():
            req.send_errors[conn.id] = f"未配置（缺 {', '.join(conn.missing_env())}）"
            continue
        result = conn.send_approval_card(req, approve_u, reject_u)
        if result.ok:
            req.sent_to.append(conn.id)
        else:
            req.send_errors[conn.id] = result.detail
    _audit(req, "approval_cards_sent",
           {"sent_to": req.sent_to, "send_errors": req.send_errors})
    return req


def decide(decision: ApprovalDecision) -> dict:
    """落决策：校验单据与状态 → handler 落业务状态 → 更新审批单。"""
    req = _store.get(decision.approval_id)
    if req is None:
        raise ConnectorError(f"审批单不存在: {decision.approval_id}")
    if req.status != "pending":
        raise ConnectorError(f"conflict: 审批单已决策（{req.status}），不可重复决策")
    handler = _handlers[req.kind]
    outcome = handler(req, decision)
    req.status = "approved" if decision.decision == "approve" else "rejected"
    req.decided_by = decision.approver
    req.decided_at = now_iso()
    req.via = decision.via
    req.reason = decision.reason or None
    req.platform = (decision.via or "").split("_")[0] or None
    _audit(req, "approval_decided",
           {"decision": decision.decision, "approver": decision.approver,
            "via": decision.via, "outcome": outcome})
    return {"approval": req.to_dict(), "outcome": outcome}
