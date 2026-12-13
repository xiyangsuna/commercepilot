"""客服工单服务（企业级闭环 P0-5）。

状态机：pending_approval（待审批）→ pending_send（待发送）→ sent（已发送）
→ resolved（已解决）；pending_approval → rejected（已驳回）。
旧状态 approved 视为 pending_send 等价态（历史工单兼容）。

真实 SLA：created_at/first_response_at/resolved_at 均在状态流转时写入
真实时间戳，统计按时间差计算；种子工单 is_demo=True 单独口径，不计入
真实统计。first_response_minutes 为派生字段（确认发送后按真实时间差
回填），不再写死。

草稿：LLM 执行器可用时走 LLM 生成 + 内容护栏；不可用/不合规时降级
模板草稿并标注 draft_source，不阻塞工单创建。
"""
import csv
import io
import re
import uuid
from datetime import datetime, timedelta, timezone

from ..seed import POLICIES
from .. import db

RULES = [
    ("complaint", ["投诉","太差","骗子","complaint","差劲","垃圾"], "POL-COMP-01", ["triage","complaint_specialist"]),
    ("return", ["退货","退款","return","refund"], "POL-RETURN-01", ["triage","return_specialist"]),
    ("address_change", ["改地址","地址写错","地址","address"], "POL-ADDR-01", ["triage","address_specialist"]),
    ("order_status", ["包裹","物流","到哪","tracking","签收","package","快递"], "POL-SHIP-01", ["triage","order_specialist"]),
    ("pre_sale", ["多少钱","有货吗","咨询","price","stock","规格","优惠"], "POL-PRESALE-01", ["triage","pre_sale_specialist"]),
]

DRAFTS = {
    "order_status": "您好，已为您查询物流进度（政策 POL-SHIP-01：下单后 48 小时内发货，物流轨迹实时更新）。您的包裹正在运输中，可凭订单号在物流页实时查看，预计 48 小时内更新轨迹。",
    "return": "您好，符合退货条件（政策 POL-RETURN-01：签收后 7 天内可申请无理由退货，退款原路返回）。请在订单页提交退货申请，寄回后我们将及时处理退款。",
    "address_change": "您好，已收到改地址请求（政策 POL-ADDR-01：订单未发货时可修改收货地址）。若尚未发货我们将立即更新；已发货则协助联系快递转寄。",
    "complaint": "非常抱歉给您带来不好的体验（政策 POL-COMP-01：投诉 24 小时内专人回访处理）。我们已升级处理，专员将在 24 小时内与您联系核实并解决。",
    "pre_sale": "您好，感谢咨询（政策 POL-PRESALE-01：规格、库存与活动以详情页为准）。当前商品有货，价格与活动详见详情页，还有其他问题随时告诉我。",
}

STATUS_PENDING_APPROVAL = "pending_approval"
STATUS_PENDING_SEND = "pending_send"
STATUS_SENT = "sent"
STATUS_RESOLVED = "resolved"
STATUS_REJECTED = "rejected"
# 历史状态：旧版 approve 直接落 approved（语义为已批准待发送）
LEGACY_APPROVED = "approved"

MAX_IMPORT_ROWS = 500
MAX_MESSAGE_LEN = 2000
DEFAULT_FIRST_RESPONSE_TIMEOUT_MINUTES = 60


class SupportNotFound(Exception):
    """工单不存在。"""


class SupportConflict(Exception):
    """状态流转冲突（重复批准、未批准发送等）。"""


def _now_dt(now=None) -> datetime:
    if now is None:
        return datetime.now(timezone.utc)
    if isinstance(now, str):
        return _parse_dt(now)
    return now if now.tzinfo else now.replace(tzinfo=timezone.utc)


def _now_iso(now=None) -> str:
    return _now_dt(now).isoformat()


def _parse_dt(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _minutes_between(start, end):
    s, e = _parse_dt(start), _parse_dt(end)
    if s is None or e is None:
        return None
    return round((e - s).total_seconds() / 60.0, 2)


def effective_status(ticket: dict) -> str:
    """历史 approved 按待发送处理，其余原样返回。"""
    status = (ticket or {}).get("status")
    return STATUS_PENDING_SEND if status == LEGACY_APPROVED else status


def classify(text: str):
    low = text.lower()
    for cat, kws, pol, path in RULES:
        hits = [k for k in kws if k.lower() in low]
        if hits:
            return cat, hits, [pol], path
    return "pre_sale", [], ["POL-PRESALE-01"], ["triage", "pre_sale_specialist"]


# ---------------------------------------------------------------- 草稿生成

def _discover_draft_executor():
    """发现可用的 LLM 草稿执行器（模块 B 接口对接点）。

    优先现有 Ollama 客服执行器（env 门控）；模块 B 的新执行器若提供
    get_support_draft_executor / get_draft_executor 工厂，同样可被发现。
    无可用执行器时返回 None，调用方走模板兜底，不阻塞。
    """
    try:
        from ..agents.ollama_executor import get_support_executor
        ex = get_support_executor()
        if ex is not None:
            return ex
    except Exception:
        pass
    for mod_name in ("..agents.llm_support", "..agents.support_llm"):
        try:
            import importlib
            mod = importlib.import_module(mod_name, package=__package__)
            for fn_name in ("get_support_draft_executor", "get_draft_executor"):
                fn = getattr(mod, fn_name, None)
                if callable(fn):
                    ex = fn()
                    if ex is not None:
                        return ex
        except Exception:
            continue
    return None


def _executor_candidate(executor, text, category, policy_ids):
    """从执行器取候选草稿，返回 (candidate, source) 或 (None, reason)。"""
    if hasattr(executor, "generate_draft"):
        out = executor.generate_draft(text, category=category, policy_ids=policy_ids)
        if isinstance(out, dict):
            cand = out.get("draft") or out.get("text") or ""
            return (cand or None), (out.get("executor") or getattr(executor, "name", "llm"))
        return (str(out) if out else None), getattr(executor, "name", "llm")
    if hasattr(executor, "triage"):
        out = executor.triage(text) or {}
        if out.get("degraded") or out.get("executor") == "rule":
            return None, out.get("degrade_reason") or "executor_degraded_to_rule"
        cand = out.get("draft") or ""
        if cand:
            return cand, (out.get("executor") or getattr(executor, "name", "llm"))
        return None, "executor_empty_draft"
    if hasattr(executor, "draft"):
        cand = executor.draft(text)
        return (cand or None), getattr(executor, "name", "llm")
    return None, "executor_interface_unsupported"


def generate_draft(text: str, category: str, policy_ids=None, *, executor=None,
                   order_id=None) -> dict:
    """生成回复草稿：LLM 优先 + 护栏，模板兜底并标注来源。

    返回 {draft, draft_source, guardrail_tripped, guardrail_reasons,
    executor, executor_note}。draft_source ∈ template/llm/ollama 等。
    """
    rule_draft = DRAFTS[category]
    ex = executor if executor is not None else _discover_draft_executor()
    if ex is None:
        return {"draft": rule_draft, "draft_source": "template",
                "guardrail_tripped": False, "guardrail_reasons": [],
                "executor": "rule", "executor_note": "no_llm_executor_configured"}
    try:
        candidate, source = _executor_candidate(ex, text, category, policy_ids or [])
    except Exception as e:  # 执行器异常不阻塞工单创建
        return {"draft": rule_draft, "draft_source": "template",
                "guardrail_tripped": False, "guardrail_reasons": [],
                "executor": "rule",
                "executor_note": f"executor_error: {type(e).__name__}: {e}"}
    if not candidate:
        return {"draft": rule_draft, "draft_source": "template",
                "guardrail_tripped": False, "guardrail_reasons": [],
                "executor": "rule", "executor_note": source}
    from ..agents.guardrails import apply_guardrail
    known = [order_id] if order_id else []
    final, tripped, reasons = apply_guardrail(candidate, rule_draft, known_order_ids=known)
    return {"draft": final,
            "draft_source": "template" if tripped else source,
            "guardrail_tripped": tripped, "guardrail_reasons": reasons,
            "executor": "rule" if tripped else source,
            "executor_note": "guardrail_downgraded" if tripped else None}


# ---------------------------------------------------------------- 工单创建

def _append_history(ticket, status, by=None, now=None, note=None):
    ticket.setdefault("status_history", []).append(
        {"status": status, "at": _now_iso(now), "by": by, "note": note})


def make_ticket(text: str, order_hint=None, draft_override=None, *,
                source="manual", executor=None, now=None, is_demo=False):
    """创建工单并落库，状态 pending_approval，草稿经护栏生成。"""
    text = (text or "").strip()
    if not text:
        raise ValueError("工单文本不能为空")
    cat, hits, pols, path = classify(text)
    priority = "high" if cat == "complaint" else "normal"
    order_id = str(order_hint).strip() if order_hint else None
    if draft_override is not None:
        from ..agents.guardrails import apply_guardrail
        final, tripped, reasons = apply_guardrail(
            draft_override, DRAFTS[cat],
            known_order_ids=[order_id] if order_id else [])
        gen = {"draft": final, "draft_source": "template" if tripped else "override",
               "guardrail_tripped": tripped, "guardrail_reasons": reasons,
               "executor": "rule" if tripped else "override", "executor_note": None}
    else:
        gen = generate_draft(text, cat, pols, executor=executor, order_id=order_id)
    created = _now_iso(now)
    t = {"id": f"TKT-{uuid.uuid4().hex[:8]}", "text": text, "category": cat,
         "priority": priority, "status": STATUS_PENDING_APPROVAL,
         "policy_ids": pols, "draft": gen["draft"], "final_reply": None,
         "draft_source": gen["draft_source"],
         "guardrail_tripped": gen["guardrail_tripped"],
         "guardrail_reasons": gen["guardrail_reasons"],
         "executor": gen["executor"], "executor_note": gen["executor_note"],
         "order_id": order_id, "source": source,
         "created_at": created, "first_response_at": None,
         "first_response_minutes": None, "resolved_at": None,
         "approved_by": None, "approved_at": None,
         "rejected_by": None, "rejected_at": None,
         "sent_at": None, "sent_by": None, "send_channel": None,
         "resolved_by": None, "is_demo": bool(is_demo),
         "matched_rules": hits, "handoff_path": path, "status_history": []}
    _append_history(t, STATUS_PENDING_APPROVAL, by=source, now=created, note="工单创建")
    db.save_ticket(t)
    return t


def seed_tickets():
    if db.ticket_count() > 0:
        return
    from ..seed import SEED_TICKETS
    base = datetime.now(timezone.utc)
    cat_pol = {"order_status": "POL-SHIP-01", "return": "POL-RETURN-01",
               "address_change": "POL-ADDR-01", "complaint": "POL-COMP-01",
               "pre_sale": "POL-PRESALE-01"}
    cat_path = {"order_status": "order_specialist", "return": "return_specialist",
                "address_change": "address_specialist", "complaint": "complaint_specialist",
                "pre_sale": "pre_sale_specialist"}
    for i, (text, cat) in enumerate(SEED_TICKETS):
        created = base - timedelta(minutes=30 + i * 7)
        first = created + timedelta(minutes=3 + i)
        t = {"id": f"TKT-seed-{i+1}", "text": text, "category": cat,
             "priority": "high" if cat == "complaint" else "normal",
             "status": STATUS_PENDING_APPROVAL, "policy_ids": [cat_pol[cat]],
             "draft": DRAFTS[cat], "final_reply": None, "draft_source": "template",
             "guardrail_tripped": False, "guardrail_reasons": [],
             "executor": "rule", "executor_note": "seed_demo",
             "order_id": None, "source": "seed",
             "created_at": created.isoformat(),
             "first_response_at": first.isoformat(),
             "first_response_minutes": round((first - created).total_seconds() / 60.0, 2),
             "resolved_at": None, "approved_by": None, "approved_at": None,
             "rejected_by": None, "rejected_at": None,
             "sent_at": None, "sent_by": None, "send_channel": None,
             "resolved_by": None, "is_demo": True,
             "matched_rules": [], "handoff_path": ["triage", cat_path[cat]],
             "status_history": [{"status": STATUS_PENDING_APPROVAL,
                                 "at": created.isoformat(), "by": "seed",
                                 "note": "演示种子工单"}]}
        db.save_ticket(t)


# ---------------------------------------------------------------- 状态流转

def _get_or_raise(tid):
    t = db.get_ticket(tid)
    if not t:
        raise SupportNotFound(f"工单不存在: {tid}")
    return t


def approve_ticket(tid, approver, final_text=None, now=None):
    """批准工单 → pending_send。final_text 可覆盖草稿为最终回复。"""
    t = _get_or_raise(tid)
    status = effective_status(t)
    if status == STATUS_PENDING_SEND:
        raise SupportConflict("工单已批准，不可重复批准")
    if status in (STATUS_SENT, STATUS_RESOLVED):
        raise SupportConflict("工单已发送，不可重复批准")
    if status == STATUS_REJECTED:
        raise SupportConflict("工单已驳回，不可批准")
    at = _now_iso(now)
    if final_text is not None and str(final_text).strip():
        from ..agents.guardrails import apply_guardrail
        final, tripped, reasons = apply_guardrail(
            str(final_text).strip(), DRAFTS[t["category"]],
            known_order_ids=[t["order_id"]] if t.get("order_id") else [])
        t["final_reply"] = final
        t["guardrail_tripped"] = tripped
        t["guardrail_reasons"] = reasons
    else:
        t["final_reply"] = t.get("final_reply") or t.get("draft")
    t["status"] = STATUS_PENDING_SEND
    t["approved_by"] = approver
    t["approved_at"] = at
    _append_history(t, STATUS_PENDING_SEND, by=approver, now=at, note="审批通过，待发送")
    db.save_ticket(t)
    return t


def reject_ticket(tid, approver, reason=None, now=None):
    """驳回待审批工单 → rejected。已批准/已发送不可驳回。"""
    t = _get_or_raise(tid)
    status = effective_status(t)
    if status == STATUS_REJECTED:
        raise SupportConflict("工单已驳回，不可重复驳回")
    if status != STATUS_PENDING_APPROVAL:
        raise SupportConflict("工单已批准，不可驳回")
    at = _now_iso(now)
    t["status"] = STATUS_REJECTED
    t["approved_by"] = approver  # 兼容旧字段口径
    t["approved_at"] = at
    t["rejected_by"] = approver
    t["rejected_at"] = at
    _append_history(t, STATUS_REJECTED, by=approver, now=at, note=reason or "审批驳回")
    db.save_ticket(t)
    return t


def reply_text(ticket: dict) -> str:
    return (ticket.get("final_reply") or ticket.get("draft") or "").strip()


def get_copy_text(tid, adapter=None):
    """取待发送工单的一键复制回复文本（经渠道适配器准备发送）。"""
    t = _get_or_raise(tid)
    if effective_status(t) not in (STATUS_PENDING_SEND, STATUS_SENT, STATUS_RESOLVED):
        raise SupportConflict("工单未批准，不可获取发送文本")
    from ..integrations.channel_adapter import get_channel_adapter
    ad = adapter or get_channel_adapter()
    result = ad.send(t)
    return {"ticket_id": t["id"], "status": effective_status(t),
            "copy_text": result.copy_text or reply_text(t),
            "channel": result.channel,
            "requires_manual_send": result.requires_manual_send,
            "instructions": result.message,
            "order_id": t.get("order_id")}


def confirm_sent(tid, sender, channel="manual_copy", now=None):
    """回填发送确认：pending_send → sent，写 sent_at/发送人/首响时间。"""
    t = _get_or_raise(tid)
    status = effective_status(t)
    if status == STATUS_SENT or status == STATUS_RESOLVED:
        raise SupportConflict("工单已发送，不可重复确认")
    if status != STATUS_PENDING_SEND:
        raise SupportConflict("工单未批准，不可确认发送")
    at = _now_iso(now)
    t["status"] = STATUS_SENT
    t["sent_at"] = at
    t["sent_by"] = sender
    t["send_channel"] = channel
    if not t.get("first_response_at"):
        t["first_response_at"] = at
    t["first_response_minutes"] = _minutes_between(t["created_at"], t["first_response_at"])
    _append_history(t, STATUS_SENT, by=sender, now=at, note=f"经 {channel} 发送确认")
    db.save_ticket(t)
    return t


def resolve_ticket(tid, resolver, now=None):
    """标记解决：sent → resolved，写 resolved_at。"""
    t = _get_or_raise(tid)
    status = effective_status(t)
    if status == STATUS_RESOLVED:
        raise SupportConflict("工单已解决，不可重复标记")
    if status != STATUS_SENT:
        raise SupportConflict("工单未发送，不可标记解决")
    at = _now_iso(now)
    t["status"] = STATUS_RESOLVED
    t["resolved_at"] = at
    t["resolved_by"] = resolver
    _append_history(t, STATUS_RESOLVED, by=resolver, now=at, note="工单解决")
    db.save_ticket(t)
    return t


# ---------------------------------------------------------------- 真实 SLA

def _sla_subset(tickets, now_dt, timeout_minutes):
    response_vals, resolution_vals = [], []
    timeout = 0
    for t in tickets:
        created = _parse_dt(t.get("created_at"))
        first = _parse_dt(t.get("first_response_at") or t.get("sent_at"))
        status = effective_status(t)
        if created is not None and first is not None:
            mins = (first - created).total_seconds() / 60.0
            response_vals.append(mins)
            if mins > timeout_minutes:
                timeout += 1
        elif created is not None and status not in (STATUS_REJECTED, STATUS_RESOLVED):
            if (now_dt - created).total_seconds() / 60.0 > timeout_minutes:
                timeout += 1
        resolved = _parse_dt(t.get("resolved_at"))
        if created is not None and resolved is not None:
            resolution_vals.append((resolved - created).total_seconds() / 60.0)
    avg_resp = round(sum(response_vals) / len(response_vals), 1) if response_vals else 0
    avg_res = round(sum(resolution_vals) / len(resolution_vals), 1) if resolution_vals else 0
    return {"avg_first_response_minutes": avg_resp,
            "timeout_count": timeout,
            "responded_count": len(response_vals),
            "avg_resolution_minutes": avg_res,
            "resolved_count": len(resolution_vals),
            "total": len(tickets)}


def sla(tickets, *, now=None, first_response_timeout_minutes=DEFAULT_FIRST_RESPONSE_TIMEOUT_MINUTES):
    """真实 SLA：按时间戳计算，演示工单单独口径不计入真实统计。"""
    now_dt = _now_dt(now)
    real = [t for t in tickets if not t.get("is_demo")]
    demo = [t for t in tickets if t.get("is_demo")]
    real_stats = _sla_subset(real, now_dt, first_response_timeout_minutes)
    demo_stats = _sla_subset(demo, now_dt, first_response_timeout_minutes)
    counts = {STATUS_PENDING_APPROVAL: 0, STATUS_PENDING_SEND: 0,
              STATUS_SENT: 0, STATUS_RESOLVED: 0, STATUS_REJECTED: 0}
    for t in real:
        s = effective_status(t)
        if s in counts:
            counts[s] += 1
    return {**real_stats,
            "real_total": len(real), "demo_total": len(demo),
            "total_all": len(tickets),
            "first_response_timeout_minutes": first_response_timeout_minutes,
            "pending_approval_count": counts[STATUS_PENDING_APPROVAL],
            "pending_send_count": counts[STATUS_PENDING_SEND],
            "sent_count": counts[STATUS_SENT] + counts[STATUS_RESOLVED],
            "rejected_count": counts[STATUS_REJECTED],
            "demo": demo_stats}


# ---------------------------------------------------------------- 批量导入

_ORDER_RE = re.compile(r"订单号[:：]?\s*([A-Za-z0-9][A-Za-z0-9\-]{2,})")
_CSV_MESSAGE_HEADERS = {"message", "text", "content", "消息", "买家消息", "内容", "留言"}
_CSV_ORDER_HEADERS = {"order_id", "order", "订单号", "订单", "orderid"}


def _extract_order_id(message, explicit=None):
    if explicit:
        return str(explicit).strip() or None
    m = _ORDER_RE.search(message or "")
    return m.group(1) if m else None


def parse_import_text(text: str):
    """解析批量粘贴文本，返回 (rows, failures)。

    rows: [{line, text, order_id}]；failures: [{line, reason, raw}]。
    支持 CSV（表头含 message/text/消息 等）与多行文本（可选
    「消息 | 订单号」或 Tab 分隔订单号）。
    """
    rows, failures = [], []
    raw_text = text or ""
    lines = raw_text.splitlines()
    first_idx = next((i for i, ln in enumerate(lines) if ln.strip()), None)
    if first_idx is None:
        return rows, [{"line": 0, "reason": "导入内容为空", "raw": ""}]
    first = lines[first_idx].strip().lstrip("\ufeff")
    header_cells = [c.strip().lower() for c in first.split(",")]
    is_csv = "," in first and any(h in _CSV_MESSAGE_HEADERS for h in header_cells)
    if is_csv:
        reader = csv.DictReader(io.StringIO(raw_text))
        field_map = {}
        for fn in reader.fieldnames or []:
            key = (fn or "").strip().lower()
            if key in _CSV_MESSAGE_HEADERS:
                field_map["message"] = fn
            elif key in _CSV_ORDER_HEADERS:
                field_map["order"] = fn
        for i, row in enumerate(reader):
            line_no = i + 2  # 表头占第 1 行
            message = (row.get(field_map.get("message", ""), "") or "").strip()
            order_id = _extract_order_id(message, row.get(field_map.get("order", "")))
            _append_import_row(rows, failures, line_no, message, order_id, str(row)[:200])
        return rows, failures
    for i, line in enumerate(lines):
        line_no = i + 1
        stripped = line.strip()
        if not stripped:
            continue
        message, order_id = stripped, None
        for sep in ("||", "|", "\t"):
            if sep in stripped:
                parts = [p.strip() for p in stripped.split(sep)]
                message = parts[0]
                order_id = parts[1] if len(parts) > 1 and parts[1] else None
                break
        order_id = _extract_order_id(message, order_id)
        _append_import_row(rows, failures, line_no, message, order_id, stripped[:200])
    return rows, failures


def _append_import_row(rows, failures, line_no, message, order_id, raw):
    if not message:
        failures.append({"line": line_no, "reason": "消息内容为空", "raw": raw})
    elif len(message) > MAX_MESSAGE_LEN:
        failures.append({"line": line_no,
                         "reason": f"消息超长（>{MAX_MESSAGE_LEN} 字）", "raw": raw})
    else:
        rows.append({"line": line_no, "text": message, "order_id": order_id})


def import_tickets(payload: dict, *, executor=None, now=None) -> dict:
    """批量导入工单：payload 含 text（粘贴文本）或 records（结构化列表）。

    逐条分类出草稿进待审批队列；单条失败不阻断整批。
    返回导入报告 {total_rows, success_count, failure_count, created, failures}。
    """
    payload = payload or {}
    rows, failures = [], []
    if payload.get("records") is not None:
        records = payload.get("records") or []
        if len(records) > MAX_IMPORT_ROWS:
            raise ValueError(f"单次导入上限 {MAX_IMPORT_ROWS} 条")
        for i, rec in enumerate(records):
            if not isinstance(rec, dict):
                failures.append({"line": i + 1, "reason": "记录不是对象", "raw": str(rec)[:200]})
                continue
            message = str(rec.get("text") or rec.get("message") or "").strip()
            order_id = _extract_order_id(message, rec.get("order_id") or rec.get("order_hint"))
            _append_import_row(rows, failures, i + 1, message, order_id, str(rec)[:200])
    elif payload.get("text") is not None:
        rows, failures = parse_import_text(str(payload.get("text") or ""))
        if len(rows) + len(failures) > MAX_IMPORT_ROWS:
            raise ValueError(f"单次导入上限 {MAX_IMPORT_ROWS} 条")
    else:
        raise ValueError("导入 payload 必须含 text 或 records")
    created = []
    for row in rows:
        try:
            t = make_ticket(row["text"], order_hint=row.get("order_id"),
                            source="batch_import", executor=executor, now=now)
            created.append({"line": row["line"], "ticket_id": t["id"],
                            "category": t["category"], "status": t["status"],
                            "order_id": t.get("order_id")})
        except Exception as e:
            failures.append({"line": row["line"],
                             "reason": f"建单失败: {type(e).__name__}: {e}",
                             "raw": row["text"][:200]})
    failures.sort(key=lambda f: f["line"])
    return {"total_rows": len(rows) + len(failures),
            "success_count": len(created), "failure_count": len(failures),
            "created": created, "failures": failures}
