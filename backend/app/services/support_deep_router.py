"""客服深化路由（模块 C）：/api/support/deep/* 与 /api/support/policies*。

协调者合并（main.py 一行）：
    from .services.support_deep_router import router as _support_deep_router
    app.include_router(_support_deep_router)

权限：政策库接口（读+写）admin-only——路由内按登录态
request.state.user.role 校验（与 auth 权限矩阵口径一致）；同时请
协调者在 auth.ADMIN_ONLY 增加：
    ("GET",    re.compile(r"^/api/support/policies")),
    ("POST",   re.compile(r"^/api/support/policies")),
    ("PUT",    re.compile(r"^/api/support/policies")),
    ("DELETE", re.compile(r"^/api/support/policies")),
deep 接口为运营端接口（operator+admin），审批人/操作人绑定登录态。
"""
from typing import Optional

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from .. import db
from . import support_policy
from .support import (
    SupportConflict, SupportNotFound, apply_reuse, batch_decide,
    buyer_profile_for, effective_status, overdue_tickets, policy_names_for,
    recategorize_ticket, scan_escalations, ticket_timeline,
)

router = APIRouter(tags=["support-deep"])


def _err(code, message, status):
    return JSONResponse(status_code=status,
                        content={"error": {"code": code, "message": message}})


def _actor(request: Request, fallback: str = "") -> str:
    user = getattr(request.state, "user", None) or {}
    return user.get("username") or fallback or "unknown"


def _require_admin(request: Request):
    user = getattr(request.state, "user", None) or {}
    from ..auth import is_admin_like
    if not is_admin_like(user.get("role", "")):
        return _err("forbidden", "政策库管理需要 admin 角色", 403)
    return None


def _public_ticket(t: dict) -> dict:
    keys = ("id", "text", "category", "predicted_category", "priority",
            "status", "policy_ids", "policy_version", "policy_versions",
            "policy_refs", "draft", "final_reply", "draft_source",
            "guardrail_tripped", "guardrail_reasons", "reuse_of",
            "escalation_level", "escalated_at", "order_id", "source",
            "created_at", "first_response_at", "first_response_minutes",
            "resolved_at", "approved_by", "approved_at", "sent_at",
            "sent_by", "send_channel", "resolved_by", "is_demo",
            "status_history")
    out = {k: t.get(k) for k in keys}
    out["status"] = effective_status(t)
    # 运营端只展示政策名，编号仅作内部关联（refactor-re 黑话清场）。
    out["policy_names"] = policy_names_for(t)
    out["customer"] = t.get("customer")
    return out


# ---------------------------------------------------------------- 政策库（admin-only）

class PolicyCreateRequest(BaseModel):
    id: Optional[str] = None
    category: str
    title: str
    text: str
    change_note: str = ""


class PolicyUpdateRequest(BaseModel):
    category: Optional[str] = None
    title: Optional[str] = None
    text: Optional[str] = None
    change_note: str = ""


@router.get("/api/support/policies")
def policies_list(request: Request, category: str = "",
                  include_archived: bool = False):
    denied = _require_admin(request)
    if denied:
        return denied
    items = support_policy.list_policies(category, include_archived)
    return {"items": items, "total": len(items)}


@router.post("/api/support/policies")
def policies_create(req: PolicyCreateRequest, request: Request):
    denied = _require_admin(request)
    if denied:
        return denied
    try:
        return support_policy.create_policy(
            req.id, req.category, req.title, req.text, _actor(request),
            change_note=req.change_note)
    except support_policy.PolicyConflict as e:
        return _err("conflict", str(e), 409)
    except ValueError as e:
        return _err("validation_error", str(e), 422)


@router.get("/api/support/policies/{policy_id}")
def policies_get(policy_id: str, request: Request):
    denied = _require_admin(request)
    if denied:
        return denied
    p = support_policy.get_policy(policy_id)
    if not p:
        return _err("not_found", "政策不存在", 404)
    return p


@router.put("/api/support/policies/{policy_id}")
def policies_update(policy_id: str, req: PolicyUpdateRequest, request: Request):
    denied = _require_admin(request)
    if denied:
        return denied
    try:
        return support_policy.update_policy(
            policy_id, _actor(request), category=req.category,
            title=req.title, text=req.text, change_note=req.change_note)
    except support_policy.PolicyNotFound as e:
        return _err("not_found", str(e), 404)
    except ValueError as e:
        return _err("validation_error", str(e), 422)


@router.delete("/api/support/policies/{policy_id}")
def policies_delete(policy_id: str, request: Request):
    denied = _require_admin(request)
    if denied:
        return denied
    try:
        return support_policy.delete_policy(policy_id, _actor(request))
    except support_policy.PolicyNotFound as e:
        return _err("not_found", str(e), 404)


@router.get("/api/support/policies/{policy_id}/versions")
def policies_versions(policy_id: str, request: Request):
    denied = _require_admin(request)
    if denied:
        return denied
    try:
        items = support_policy.list_policy_versions(policy_id)
    except support_policy.PolicyNotFound as e:
        return _err("not_found", str(e), 404)
    return {"items": items, "total": len(items)}


# ---------------------------------------------------------------- 深化运营接口

class SimilarRequest(BaseModel):
    text: str
    threshold: float = support_policy.DEFAULT_SIMILARITY_THRESHOLD
    top_k: int = 3


class ReuseRequest(BaseModel):
    source_ticket_id: str
    threshold: Optional[float] = None
    force: bool = False


class BatchDecideRequest(BaseModel):
    ticket_ids: list
    decision: str
    final_text: Optional[str] = None
    reason: Optional[str] = None


class RecategorizeRequest(BaseModel):
    category: str
    reason: str = ""


class EscalationScanRequest(BaseModel):
    timeout_minutes: float = 60
    notify: bool = True


@router.get("/api/support/deep/overview")
def deep_overview(timeout_minutes: float = 60):
    """客服深化总览：超时/升级/分类统计/政策版本一屏（运营端）。"""
    # deep2-perf：工单只加载一次、升级只查一次（原 list_tickets×2 + 升级×2）
    tickets = db.list_tickets()
    overdue = overdue_tickets(timeout_minutes=timeout_minutes, tickets=tickets)
    escalations_all = support_policy.list_escalations(limit=500)
    escalations = escalations_all[:20]
    stats = support_policy.category_stats(limit_recent=5)
    policies = support_policy.list_policies()
    pending = [t for t in tickets
               if effective_status(t) in ("pending_approval", "pending_send")]
    # 计数条（refactor-re）：真实工单口径，演示工单单独计数。
    real = [t for t in tickets if not t.get("is_demo")]
    demo = [t for t in tickets if t.get("is_demo")]
    counts = {
        "pending_approval_count": sum(
            1 for t in real if effective_status(t) == "pending_approval"),
        "sent_count": sum(
            1 for t in real if effective_status(t) in ("sent", "resolved")),
        "demo_pending_count": sum(
            1 for t in demo if effective_status(t) == "pending_approval"),
        "demo_total": len(demo),
        "real_total": len(real),
    }
    return {
        **counts,
        "pending_count": len(pending),
        "overdue": overdue,
        "overdue_count": len(overdue),
        "escalated_ticket_ids": sorted({e["ticket_id"] for e in escalations_all}),
        "recent_escalations": escalations,
        "category_stats": {k: stats[k] for k in
                           ("total_reviewed", "correction_count", "correct_count",
                            "accuracy", "confusion_pairs", "per_category")},
        "policies": [{"id": p["id"], "category": p["category"],
                      "title": p["title"], "version": p["version"],
                      "updated_by": p["updated_by"],
                      "updated_at": p["updated_at"]} for p in policies],
        "similarity_threshold": support_policy.DEFAULT_SIMILARITY_THRESHOLD,
    }


@router.get("/api/support/deep/tickets/{tid}")
def deep_ticket(tid: str):
    t = db.get_ticket(tid)
    if not t:
        return _err("not_found", "工单不存在", 404)
    return _public_ticket(t)


@router.get("/api/support/deep/tickets/{tid}/buyer-profile")
def deep_buyer_profile(tid: str):
    """买家画像：等级/历史订单/最近咨询/风险标注，缺失明示（refactor-re）。"""
    t = db.get_ticket(tid)
    if not t:
        return _err("not_found", "工单不存在", 404)
    return buyer_profile_for(t)


@router.get("/api/support/deep/tickets/{tid}/timeline")
def deep_ticket_timeline(tid: str):
    """会话事件流：审批/发送回执/客户回复回流（refactor-re）。"""
    t = db.get_ticket(tid)
    if not t:
        return _err("not_found", "工单不存在", 404)
    return ticket_timeline(t)


@router.get("/api/support/deep/tickets/{tid}/similar")
def deep_similar(tid: str,
                 threshold: float = support_policy.DEFAULT_SIMILARITY_THRESHOLD,
                 top_k: int = 3):
    t = db.get_ticket(tid)
    if not t:
        return _err("not_found", "工单不存在", 404)
    result = support_policy.similar_replies(
        t["text"], exclude_ticket_id=tid, threshold=threshold, top_k=top_k)
    return {"ticket_id": tid, **result}


@router.post("/api/support/deep/similar")
def deep_similar_text(req: SimilarRequest):
    if not req.text.strip():
        return _err("validation_error", "text 不能为空", 422)
    return support_policy.similar_replies(
        req.text, threshold=req.threshold, top_k=req.top_k)


@router.post("/api/support/deep/tickets/{tid}/reuse")
def deep_reuse(tid: str, req: ReuseRequest, request: Request):
    try:
        t = apply_reuse(tid, req.source_ticket_id, _actor(request),
                        threshold=req.threshold, force=req.force)
    except SupportNotFound as e:
        return _err("not_found", str(e), 404)
    except SupportConflict as e:
        return _err("conflict", str(e), 409)
    return _public_ticket(t)


@router.post("/api/support/deep/batch-decide")
def deep_batch_decide(req: BatchDecideRequest, request: Request):
    try:
        return batch_decide(req.ticket_ids, req.decision, _actor(request),
                            final_text=req.final_text, reason=req.reason)
    except ValueError as e:
        return _err("validation_error", str(e), 422)


@router.post("/api/support/deep/tickets/{tid}/recategorize")
def deep_recategorize(tid: str, req: RecategorizeRequest, request: Request):
    try:
        result = recategorize_ticket(tid, req.category, _actor(request),
                                     reason=req.reason)
    except SupportNotFound as e:
        return _err("not_found", str(e), 404)
    except SupportConflict as e:
        return _err("conflict", str(e), 409)
    except ValueError as e:
        return _err("validation_error", str(e), 422)
    return {"ticket": _public_ticket(result["ticket"]),
            "correction": result["correction"]}


@router.get("/api/support/deep/category-stats")
def deep_category_stats():
    return support_policy.category_stats()


@router.post("/api/support/deep/escalations/scan")
def deep_escalation_scan(req: EscalationScanRequest, request: Request):
    try:
        return scan_escalations(timeout_minutes=req.timeout_minutes,
                                notify=req.notify, actor=_actor(request))
    except ValueError as e:
        return _err("validation_error", str(e), 422)


@router.get("/api/support/deep/escalations")
def deep_escalations(limit: int = 100):
    items = support_policy.list_escalations(limit=limit)
    return {"items": items, "total": len(items)}
