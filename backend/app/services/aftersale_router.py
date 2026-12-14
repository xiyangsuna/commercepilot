"""售后工单独立工作台路由（refactor-re，交易域）：/api/aftersale*。

售后件按订单聚合：退款中/已退款订单 + 退货退款类客服工单（经
order_id 关联订单号/订单 ID）；无订单的退货退款工单单列工单型售后件。
裁决经订单状态机写状态与状态日志事件，非法流转返回 409。

协调者合并（main.py 两行）：
    from .services.aftersale_router import router as _aftersale_router
    app.include_router(_aftersale_router)
"""
from typing import Optional

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from .. import db
from . import orders as orders_svc, perf_cache
from .support import (
    STATUS_LABELS_ZH, SupportConflict, SupportNotFound, approve_ticket,
    effective_status, make_ticket, reject_ticket,
)

router = APIRouter(tags=["aftersale"])

STAGE_LABELS = {"refund": "退款", "return": "退货", "negotiating": "协商中"}
AFTERSALE_TICKET_CATEGORIES = {"return"}
OPEN_TICKET_STATUSES = {"pending_approval", "pending_send"}
# 退货型原因（订单原因字典中表示退货的编码）
RETURN_REASON_CODES = {"quality", "size", "mismatch", "logistics_damage"}


def _err(code, message, status):
    return JSONResponse(status_code=status,
                        content={"error": {"code": code, "message": message}})


def _actor(request: Request) -> str:
    user = getattr(request.state, "user", None) or {}
    return user.get("username") or "运营负责人"


def _aftersale_tickets():
    return [t for t in db.list_tickets()
            if t.get("category") in AFTERSALE_TICKET_CATEGORIES]


def _tickets_for_order(order, tickets):
    keys = {str(order.get("order_no") or ""), str(order.get("id"))}
    return [t for t in tickets if str(t.get("order_id") or "") in keys]


def _derive_stage(order, tickets):
    """阶段派生：协商中=有待处理工单；退货=退货原因/退货工单且未退款完成；
    其余退款中/已退款=退款。"""
    open_tickets = [t for t in tickets
                    if effective_status(t) in OPEN_TICKET_STATUSES]
    if open_tickets:
        return "negotiating"
    if order is None:
        return "negotiating" if tickets else "refund"
    if order.get("status") == "refunded":
        return "refund"
    if (order.get("reason_code") or "") in RETURN_REASON_CODES:
        return "return"
    return "refund"


def _reason_for(order, tickets, reason_labels):
    if order and (order.get("reason_code") or ""):
        code = order["reason_code"]
        return {"reason_code": code,
                "reason_label": reason_labels.get(code, code),
                "reason_source": "订单原因标注"}
    for t in tickets:
        text = str(t.get("text") or "")
        if "退货" in text or "return" in text.lower():
            return {"reason_code": "", "reason_label": "买家申请退货退款",
                    "reason_source": "买家工单诉求"}
        if "退款" in text or "refund" in text.lower():
            return {"reason_code": "", "reason_label": "买家申请退款",
                    "reason_source": "买家工单诉求"}
    return {"reason_code": "", "reason_label": "未标注退款原因",
            "reason_source": "暂无标注（可在订单页打标）"}


def _evidence_for(tickets):
    """凭证占位：工单/订单当前无凭证附件字段，如实明示，不编造。"""
    for t in tickets:
        ev = t.get("evidence") or t.get("attachments")
        if ev:
            return {"has_evidence": True, "evidence": ev,
                    "evidence_note": "买家已上传凭证"}
    return {"has_evidence": False, "evidence": [],
            "evidence_note": "买家未上传凭证"}


def _case_from_order(order, tickets, reason_labels):
    stage = _derive_stage(order, tickets)
    latest = max([str(order.get("updated_at") or order.get("ordered_at") or "")]
                 + [str(t.get("created_at") or "") for t in tickets])
    return {
        "id": f"order:{order['id']}",
        "kind": "order",
        "order_id": order["id"],
        "order_no": order.get("order_no"),
        "platform": order.get("platform"),
        "platform_label": order.get("platform_label"),
        "buyer_label": order.get("buyer_nick") or "未标注买家",
        "product_name": order.get("product_name"),
        "sku": order.get("sku"),
        "amount": order.get("amount"),
        "refund_amount": order.get("amount") if order.get("status") in ("refunding", "refunded") else None,
        "order_status": order.get("status"),
        "order_status_label": order.get("status_label"),
        "payment_status_label": order.get("payment_status_label"),
        "fulfillment_status_label": order.get("fulfillment_status_label"),
        "stage": stage,
        "stage_label": STAGE_LABELS[stage],
        "ticket_ids": [t["id"] for t in tickets],
        "ticket_count": len(tickets),
        "open_ticket_count": sum(1 for t in tickets
                                 if effective_status(t) in OPEN_TICKET_STATUSES),
        "latest_at": latest,
        "ordered_at": order.get("ordered_at"),
        "is_demo": bool(tickets) and all(t.get("is_demo") for t in tickets),
        **_reason_for(order, tickets, reason_labels),
        **_evidence_for(tickets),
    }


def _case_from_ticket(ticket):
    stage = _derive_stage(None, [ticket])
    return {
        "id": f"ticket:{ticket['id']}",
        "kind": "ticket",
        "order_id": None,
        "order_no": ticket.get("order_id"),
        "platform": None,
        "platform_label": "未关联订单",
        "buyer_label": ticket.get("customer") or "未标识联系人",
        "product_name": None,
        "sku": None,
        "amount": None,
        "refund_amount": None,
        "order_status": None,
        "order_status_label": "未关联订单",
        "payment_status_label": None,
        "fulfillment_status_label": None,
        "stage": stage,
        "stage_label": STAGE_LABELS[stage],
        "ticket_ids": [ticket["id"]],
        "ticket_count": 1,
        "open_ticket_count": 1 if effective_status(ticket) in OPEN_TICKET_STATUSES else 0,
        "latest_at": ticket.get("created_at"),
        "ordered_at": None,
        "is_demo": bool(ticket.get("is_demo")),
        **_reason_for(None, [ticket], {}),
        **_evidence_for([ticket]),
    }


def _candidate_orders(tickets):
    """售后候选订单（deep2-perf：SQL 预筛替代全量订单加载）。

    口径与原 list_orders 全量后过滤一致：未归档且（退款中/已退款
    或被售后工单经 order_no/id 引用）。"""
    refs = sorted({str(t.get("order_id") or "") for t in tickets} - {""})
    if any(not str(t.get("order_id") or "") for t in tickets):
        # 空 order_id 工单与空订单号的匹配语义特殊，回退全量轻量加载保等价
        return orders_svc.list_orders(limit=0, _light=True)["items"]
    c = perf_cache.thread_conn()
    if refs:
        marks = ",".join("?" * len(refs))
        rows = c.execute(
            "SELECT * FROM orders WHERE COALESCE(archived,0)=0 AND ("
            "status IN ('refunding','refunded')"
            f" OR order_no IN ({marks}) OR CAST(id AS TEXT) IN ({marks}))"
            " ORDER BY ordered_at DESC, id DESC", refs + refs).fetchall()
    else:
        rows = c.execute(
            "SELECT * FROM orders WHERE COALESCE(archived,0)=0"
            " AND status IN ('refunding','refunded')"
            " ORDER BY ordered_at DESC, id DESC").fetchall()
    return [orders_svc._public(dict(r)) for r in rows]


def collect_cases():
    """聚合全部售后件：退款相关订单 + 带退货工单的订单 + 未关联工单。"""
    orders_svc.ensure_orders_schema()
    tickets = _aftersale_tickets()
    all_orders = _candidate_orders(tickets)
    reason_labels = {i["code"]: i["label"] for i in
                     orders_svc.list_reason_dictionary(include_inactive=True)["items"]}
    # deep2-perf：工单按订单引用建索引（原逐订单全扫描工单列表）；
    # 带原始序号合并，保证工单顺序与原实现一致（原因判定取首个命中）。
    tickets_by_ref = {}
    for pos, t in enumerate(tickets):
        ref = str(t.get("order_id") or "")
        tickets_by_ref.setdefault(ref, []).append((pos, t))
    cases = []
    claimed_ticket_ids = set()
    for order in all_orders:
        matched = {}
        for ref in (str(order.get("order_no") or ""), str(order.get("id"))):
            for pos, t in tickets_by_ref.get(ref, []):
                matched[pos] = t
        order_tickets = [matched[pos] for pos in sorted(matched)]
        in_refund_flow = order.get("status") in ("refunding", "refunded")
        if not in_refund_flow and not order_tickets:
            continue
        claimed_ticket_ids.update(t["id"] for t in order_tickets)
        cases.append(_case_from_order(order, order_tickets, reason_labels))
    for t in tickets:
        if t["id"] not in claimed_ticket_ids:
            cases.append(_case_from_ticket(t))
    cases.sort(key=lambda c: str(c.get("latest_at") or ""), reverse=True)
    return cases


def _find_case(case_id: str):
    for case in collect_cases():
        if case["id"] == case_id:
            return case
    return None


def _negotiation_timeline(case):
    """协商历史：订单状态日志 + 关联工单事件混排（操作者+时间）。"""
    events = []
    if case["kind"] == "order":
        try:
            order = orders_svc.get_order(case["order_id"])
        except Exception:
            order = None
        for log in (order or {}).get("status_log") or []:
            actor_map = {**orders_svc.SOURCE_ACTORS, "aftersale": "商家售后"}
            events.append({
                "at": log.get("created_at"), "kind": "order_status",
                "actor": actor_map.get(log.get("source"), log.get("source") or "系统"),
                "text": f"订单状态：{log.get('from_status_label')} → {log.get('to_status_label')}"
                        + (f"（{log['note']}）" if log.get("note") else ""),
            })
    for tid in case["ticket_ids"]:
        t = db.get_ticket(tid)
        if not t:
            continue
        events.append({
            "at": t.get("created_at"), "kind": "buyer_request",
            "actor": t.get("customer") or "买家",
            "text": str(t.get("text") or "")[:200],
            "ticket_id": tid,
        })
        for h in t.get("status_history") or []:
            if h.get("status") == "pending_approval" and h.get("note") == "工单创建":
                continue
            events.append({
                "at": h.get("at"), "kind": "ticket_event",
                "actor": h.get("by") or "系统",
                "text": h.get("note") or STATUS_LABELS_ZH.get(h.get("status"), h.get("status") or ""),
                "ticket_id": tid,
            })
        if t.get("sent_at"):
            events.append({
                "at": t["sent_at"], "kind": "send_receipt",
                "actor": t.get("sent_by") or "商家",
                "text": f"回复已发送（渠道：{t.get('send_channel') or '手动发送'}）",
                "ticket_id": tid,
            })
    events.sort(key=lambda e: str(e.get("at") or ""))
    return events


def _available_actions(case):
    actions = []
    status = case.get("order_status")
    if case["kind"] == "order":
        if status == "refunding":
            actions += ["agree", "reject"]
        elif status in ("shipped", "pending_ship"):
            actions += ["agree"]
        actions.append("transfer")
    else:
        if case["open_ticket_count"]:
            actions += ["agree", "reject"]
        actions.append("transfer")
    return actions


@router.get("/api/aftersale")
def aftersale_list(stage: str = "", keyword: str = "", platform: str = "",
                   include_demo: bool = True):
    cases = collect_cases()
    views = {"all": len(cases),
             **{s: sum(1 for c in cases if c["stage"] == s) for s in STAGE_LABELS}}
    items = cases
    if not include_demo:
        items = [c for c in items if not c["is_demo"]]
    if stage and stage != "all":
        if stage not in STAGE_LABELS:
            return _err("validation_error", f"stage 必须是 all 或 {'/'.join(STAGE_LABELS)}", 422)
        items = [c for c in items if c["stage"] == stage]
    if platform:
        items = [c for c in items if c.get("platform") == platform]
    kw = keyword.strip().lower()
    if kw:
        items = [c for c in items if kw in " ".join(str(c.get(k) or "") for k in
                 ("order_no", "buyer_label", "product_name", "reason_label")).lower()
                 or kw in " ".join(c["ticket_ids"]).lower()]
    return {"items": items, "total": len(items), "views": views,
            "stage_labels": STAGE_LABELS}


@router.get("/api/aftersale/{case_id}")
def aftersale_detail(case_id: str):
    case = _find_case(case_id)
    if not case:
        return _err("not_found", "售后件不存在（可能已处理完毕或订单已流转）", 404)
    order_detail = None
    if case["kind"] == "order":
        try:
            order_detail = orders_svc.get_order(case["order_id"])
        except Exception:
            order_detail = None
    return {**case,
            "order": order_detail,
            "timeline": _negotiation_timeline(case),
            "available_actions": _available_actions(case)}


class DecideRequest(BaseModel):
    decision: str  # agree / reject / transfer
    note: str = ""


def _pre_refund_status(order_id):
    """从状态日志取进入退款中之前的状态（拒绝退款的回退目标）。"""
    try:
        order = orders_svc.get_order(order_id)
    except Exception:
        return None
    target = None
    for log in order.get("status_log") or []:
        if log.get("to_status") == "refunding" and log.get("from_status"):
            target = log["from_status"]
    return target


@router.post("/api/aftersale/{case_id}/decide")
def aftersale_decide(case_id: str, req: DecideRequest, request: Request):
    if req.decision not in ("agree", "reject", "transfer"):
        return _err("validation_error", "decision 必须是 agree、reject 或 transfer", 422)
    case = _find_case(case_id)
    if not case:
        return _err("not_found", "售后件不存在（可能已处理完毕或订单已流转）", 404)
    actor = _actor(request)
    note = (req.note or "").strip()
    try:
        if req.decision == "transfer":
            return _decide_transfer(case, actor, note)
        if case["kind"] == "ticket":
            return _decide_ticket_case(case, req.decision, actor, note)
        return _decide_order_case(case, req.decision, actor, note)
    except orders_svc.OrderConflict as e:
        return _err("conflict", str(e), 409)
    except orders_svc.OrderNotFound as e:
        return _err("not_found", str(e), 404)
    except SupportConflict as e:
        return _err("conflict", str(e), 409)
    except SupportNotFound as e:
        return _err("not_found", str(e), 404)


def _decide_order_case(case, decision, actor, note):
    order_id = case["order_id"]
    status = case["order_status"]
    if decision == "agree":
        if status == "refunded":
            return _err("conflict", "该订单已退款完成，不可重复同意退款", 409)
        if status in ("shipped", "pending_ship"):
            orders_svc.change_status(order_id, "refunding", source="aftersale",
                                     note=f"售后同意退货退款（{actor}）" + (f"：{note}" if note else ""))
        order = orders_svc.change_status(
            order_id, "refunded", source="aftersale",
            note=f"售后同意退款（{actor}）" + (f"：{note}" if note else ""))
        updated = _find_case(case["id"]) or case
        return {"ok": True, "decision": "agree", "case": updated,
                "order_status": order["status"],
                "message": f"已同意退款，订单 {case['order_no']} 已流转到已退款"}
    # reject
    if status != "refunding":
        return _err("conflict",
                    f"订单当前为{case['order_status_label']}，不在退款中，无法拒绝退款", 409)
    back = _pre_refund_status(order_id)
    if back not in ("shipped", "completed"):
        order = orders_svc.get_order(order_id)
        back = "shipped" if order.get("shipments") else "completed"
    order = orders_svc.change_status(
        order_id, back, source="aftersale",
        note=f"售后拒绝退款（{actor}）" + (f"：{note}" if note else ""))
    updated = _find_case(case["id"])
    return {"ok": True, "decision": "reject",
            "case": updated, "order_status": order["status"],
            "message": f"已拒绝退款，订单 {case['order_no']} 已恢复为{order['status_label']}"}


def _decide_ticket_case(case, decision, actor, note):
    tid = case["ticket_ids"][0]
    if decision == "agree":
        t = approve_ticket(tid, actor)
        return {"ok": True, "decision": "agree", "case": _find_case(case["id"]),
                "ticket_status": effective_status(t),
                "message": "已同意售后诉求，回复草稿已批准待发送"}
    t = reject_ticket(tid, actor, reason=note or "售后拒绝")
    return {"ok": True, "decision": "reject", "case": _find_case(case["id"]),
            "ticket_status": effective_status(t),
            "message": "已拒绝该售后诉求"}


def _decide_transfer(case, actor, note):
    if case["ticket_ids"]:
        return {"ok": True, "decision": "transfer", "case": case,
                "ticket_id": case["ticket_ids"][0],
                "message": "该售后件已有关联客服工单，可直接在客服处理中跟进"}
    order_no = case.get("order_no") or ""
    text = (f"售后转客服跟进：订单 {order_no} 买家申请{case['reason_label']}，"
            f"请客服联系买家协商处理。" + (f"备注：{note}" if note else ""))
    t = make_ticket(text, order_hint=order_no or None, source="aftersale_transfer")
    return {"ok": True, "decision": "transfer", "case": _find_case(case["id"]),
            "ticket_id": t["id"],
            "message": f"已转客服处理，新工单 {t['id']} 已进入客服队列"}
