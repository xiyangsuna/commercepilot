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
from . import perf_cache

RULES = [
    # 投诉词表含英文强投诉词（gold-3 已知缺口：英文愤怒/诈骗投诉曾误分售前，
    # 2026-12-23 问答优化线扩充；只收强信号词，避免 price/stock 等售前词误伤）
    ("complaint", ["投诉","太差","骗子","complaint","差劲","垃圾","诈骗","欺骗","愤怒","气死","坑人",
                   "complain","scam","fraud","angry","furious","terrible","awful","horrible",
                   "worst","unacceptable","disgusting","outrageous","dissatisfied","rip-off","rip off"],
     "POL-COMP-01", ["triage","complaint_specialist"]),
    ("return", ["退货","退款","return","refund"], "POL-RETURN-01", ["triage","return_specialist"]),
    ("address_change", ["改地址","地址写错","地址","address"], "POL-ADDR-01", ["triage","address_specialist"]),
    ("order_status", ["包裹","物流","到哪","tracking","签收","package","快递"], "POL-SHIP-01", ["triage","order_specialist"]),
    ("pre_sale", ["多少钱","有货吗","咨询","price","stock","规格","优惠"], "POL-PRESALE-01", ["triage","pre_sale_specialist"]),
]

# 草稿正文只引用政策名（商家/买家语言），政策编号不外露（refactor-re）。
POLICY_DISPLAY_NAMES = {
    "POL-SHIP-01": "物流时效 48h",
    "POL-RETURN-01": "七天无理由退货",
    "POL-ADDR-01": "发货前可改地址",
    "POL-COMP-01": "投诉 24h 回访",
    "POL-PRESALE-01": "售前咨询口径",
}

DRAFTS = {
    "order_status": "您好，已为您查询物流进度（政策《物流时效 48h》：下单后 48 小时内发货，物流轨迹实时更新）。您的包裹正在运输中，可凭订单号在物流页实时查看，预计 48 小时内更新轨迹。",
    "return": "您好，符合退货条件（政策《七天无理由退货》：签收后 7 天内可申请无理由退货，退款原路返回）。请在订单页提交退货申请，寄回后我们将及时处理退款。",
    "address_change": "您好，已收到改地址请求（政策《发货前可改地址》：订单未发货时可修改收货地址）。若尚未发货我们将立即更新；已发货则协助联系快递转寄。",
    "complaint": "非常抱歉给您带来不好的体验（政策《投诉 24h 回访》：投诉 24 小时内专人回访处理）。我们已升级处理，专员将在 24 小时内与您联系核实并解决。",
    "pre_sale": "您好，感谢咨询（政策《售前咨询口径》：规格、库存与活动以详情页为准）。当前商品有货，价格与活动详见详情页，还有其他问题随时告诉我。",
}

# 模板草稿按政策库当前版本渲染（模块 C）：v1 渲染与 DRAFTS 逐字一致；
# 政策变更后新工单草稿含新文本与版本号，工单同时记录 policy_version。
DRAFT_TEMPLATES = {
    "order_status": "您好，已为您查询物流进度（政策《{cite}》：{ptext}）。您的包裹正在运输中，可凭订单号在物流页实时查看，预计 48 小时内更新轨迹。",
    "return": "您好，符合退货条件（政策《{cite}》：{ptext}）。请在订单页提交退货申请，寄回后我们将及时处理退款。",
    "address_change": "您好，已收到改地址请求（政策《{cite}》：{ptext}）。若尚未发货我们将立即更新；已发货则协助联系快递转寄。",
    "complaint": "非常抱歉给您带来不好的体验（政策《{cite}》：{ptext}）。我们已升级处理，专员将在 24 小时内与您联系核实并解决。",
    "pre_sale": "您好，感谢咨询（政策《{cite}》：{ptext}）。当前商品有货，价格与活动详见详情页，还有其他问题随时告诉我。",
}


def policy_display_name(policy_id, title=None):
    """政策商家化名称：优先政策库标题，其次内置名表，最后回退类别名。"""
    if title:
        return title
    if policy_id in POLICY_DISPLAY_NAMES:
        return POLICY_DISPLAY_NAMES[policy_id]
    try:
        from . import support_policy
        pol = support_policy.get_policy(policy_id, include_archived=True)
        if pol and pol.get("title"):
            return pol["title"]
    except Exception:
        pass
    return "店铺政策"


def policy_names_for(ticket: dict) -> list:
    """工单的政策名列表（运营端展示用，不含编号）。"""
    names = []
    refs = (ticket or {}).get("policy_refs") or []
    ref_by_id = {r.get("id"): r for r in refs if isinstance(r, dict)}
    for pid in (ticket or {}).get("policy_ids") or []:
        ref = ref_by_id.get(pid) or {}
        name = policy_display_name(pid, ref.get("title"))
        if name not in names:
            names.append(name)
    return names


def _policy_refs(policy_ids):
    try:
        from . import support_policy
        return support_policy.policy_refs_for(policy_ids)
    except Exception:
        return [{"id": pid, "version": None, "category": None,
                 "title": None, "text": None} for pid in (policy_ids or [])]


def _rule_draft(category, policy_ids=None):
    """按政策库当前版本渲染模板草稿；政策不可用时回退 DRAFTS 原文。"""
    fallback = DRAFTS[category]
    try:
        from . import support_policy
        pol = None
        for pid in (policy_ids or []):
            pol = support_policy.get_policy(pid, include_archived=False)
            if pol:
                break
        if pol is None:
            pol = support_policy.get_policy_for_category(category)
        if not pol:
            return fallback
        # 引用政策名而非编号；版本信息只进工单 policy_version 字段。
        cite = policy_display_name(pol["id"], pol.get("title"))
        return DRAFT_TEMPLATES[category].format(cite=cite, ptext=pol["text"])
    except Exception:
        return fallback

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
    refs = _policy_refs(policy_ids)
    primary_version = refs[0]["version"] if refs else None
    rule_draft = _rule_draft(category, policy_ids)
    # D13：每份客服草稿随带 interrupt 审批演进契约（只落契约，不切换
    # 现行队列式审批、不开放自动发送，见 agents/support_interrupt）。
    from ..agents.support_interrupt import support_approval_contract
    base = {"policy_refs": refs, "policy_version": primary_version,
            "approval_contract": support_approval_contract(),
            "policy_versions": {r["id"]: r["version"] for r in refs}}
    ex = executor if executor is not None else _discover_draft_executor()
    if ex is None:
        return {"draft": rule_draft, "draft_source": "template",
                "guardrail_tripped": False, "guardrail_reasons": [],
                "executor": "rule", "executor_note": "no_llm_executor_configured",
                **base}
    try:
        candidate, source = _executor_candidate(ex, text, category, policy_ids or [])
    except Exception as e:  # 执行器异常不阻塞工单创建
        return {"draft": rule_draft, "draft_source": "template",
                "guardrail_tripped": False, "guardrail_reasons": [],
                "executor": "rule",
                "executor_note": f"executor_error: {type(e).__name__}: {e}", **base}
    if not candidate:
        return {"draft": rule_draft, "draft_source": "template",
                "guardrail_tripped": False, "guardrail_reasons": [],
                "executor": "rule", "executor_note": source, **base}
    from ..agents.guardrails import apply_guardrail
    known = [order_id] if order_id else []
    final, tripped, reasons = apply_guardrail(candidate, rule_draft, known_order_ids=known)
    return {"draft": final,
            "draft_source": "template" if tripped else source,
            "guardrail_tripped": tripped, "guardrail_reasons": reasons,
            "executor": "rule" if tripped else source,
            "executor_note": "guardrail_downgraded" if tripped else None, **base}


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
    if draft_override is not None and str(draft_override).strip() == DRAFTS[cat]:
        # 调用方传入的正是历史模板原文（如 main triage 的 rule_draft）：
        # 按政策库当前版本重渲染，保证政策变更后草稿文本同步更新。
        refs = _policy_refs(pols)
        gen = {"draft": _rule_draft(cat, pols), "draft_source": "template",
               "guardrail_tripped": False, "guardrail_reasons": [],
               "executor": "rule",
               "executor_note": "template_override_rendered_with_current_policy",
               "policy_refs": refs,
               "policy_version": refs[0]["version"] if refs else None,
               "policy_versions": {r["id"]: r["version"] for r in refs}}
    elif draft_override is not None:
        from ..agents.guardrails import apply_guardrail
        final, tripped, reasons = apply_guardrail(
            draft_override, _rule_draft(cat, pols),
            known_order_ids=[order_id] if order_id else [])
        refs = _policy_refs(pols)
        gen = {"draft": final, "draft_source": "template" if tripped else "override",
               "guardrail_tripped": tripped, "guardrail_reasons": reasons,
               "executor": "rule" if tripped else "override", "executor_note": None,
               "policy_refs": refs,
               "policy_version": refs[0]["version"] if refs else None,
               "policy_versions": {r["id"]: r["version"] for r in refs}}
    else:
        gen = generate_draft(text, cat, pols, executor=executor, order_id=order_id)
    created = _now_iso(now)
    t = {"id": f"TKT-{uuid.uuid4().hex[:8]}", "text": text, "category": cat,
         "predicted_category": cat,
         "priority": priority, "status": STATUS_PENDING_APPROVAL,
         "policy_ids": pols,
         "policy_version": gen.get("policy_version"),
         "policy_versions": gen.get("policy_versions") or {},
         "policy_refs": gen.get("policy_refs") or [],
         "reuse_of": None, "escalation_level": 0, "escalated_at": None,
         "draft": gen["draft"], "final_reply": None,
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
    # 演示数据开关（去 Mock：生产 profile 默认关不播种；显式 CP_SEED_DEMO=1/0 覆盖）
    from ..config import seed_demo_enabled
    if not seed_demo_enabled():
        return
    # deep2-perf：复用连接做存在性检查（原每请求新建连接计数）
    try:
        n = perf_cache.thread_conn().execute(
            "SELECT COUNT(*) FROM tickets").fetchone()[0]
    except Exception:
        n = db.ticket_count()
    if n > 0:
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
        refs = _policy_refs([cat_pol[cat]])
        t = {"id": f"TKT-seed-{i+1}", "text": text, "category": cat,
             "predicted_category": cat,
             "priority": "high" if cat == "complaint" else "normal",
             "status": STATUS_PENDING_APPROVAL, "policy_ids": [cat_pol[cat]],
             "policy_version": refs[0]["version"] if refs else None,
             "policy_versions": {r["id"]: r["version"] for r in refs},
             "policy_refs": refs, "reuse_of": None,
             "escalation_level": 0, "escalated_at": None,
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
            str(final_text).strip(), _rule_draft(t["category"], t.get("policy_ids")),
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
    from ..observability import record_approval
    record_approval("support_ticket", tid, True, approver,
                    detail={"category": t.get("category"),
                            "guardrail_tripped": t.get("guardrail_tripped")})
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
    from ..observability import record_approval
    record_approval("support_ticket", tid, False, approver,
                    detail={"category": t.get("category"), "reason": reason})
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


# ---------------------------------------------------------------- 客服深化（模块 C）

MAX_BATCH_DECIDE = 100
CATEGORY_PATH = {cat: path for cat, _kws, _pol, path in
                 [(r[0], r[1], r[2], r[3]) for r in RULES]}


def batch_decide(ticket_ids, decision, actor, *, final_text=None, reason=None,
                 now=None):
    """批量批准/驳回：逐个走现有状态机，返回逐个结果，单条失败不阻断。"""
    if decision not in ("approve", "reject"):
        raise ValueError("decision 必须是 approve 或 reject")
    ids = []
    for tid in ticket_ids or []:
        tid = str(tid).strip()
        if tid and tid not in ids:
            ids.append(tid)
    if not ids:
        raise ValueError("ticket_ids 不能为空")
    if len(ids) > MAX_BATCH_DECIDE:
        raise ValueError(f"单次批量上限 {MAX_BATCH_DECIDE} 条")
    results = []
    for tid in ids:
        try:
            if decision == "approve":
                t = approve_ticket(tid, actor, final_text=final_text, now=now)
            else:
                t = reject_ticket(tid, actor, reason=reason, now=now)
            results.append({"ticket_id": tid, "ok": True,
                            "status": effective_status(t), "error": None})
        except SupportNotFound as e:
            results.append({"ticket_id": tid, "ok": False, "status": None,
                            "error": str(e), "error_code": "not_found"})
        except SupportConflict as e:
            results.append({"ticket_id": tid, "ok": False, "status": None,
                            "error": str(e), "error_code": "conflict"})
    ok_count = sum(1 for r in results if r["ok"])
    return {"decision": decision, "total": len(results),
            "success_count": ok_count, "failure_count": len(results) - ok_count,
            "results": results}


def recategorize_ticket(tid, new_category, actor, *, reason="", now=None):
    """人工改类/确认分类并回填统计。

    original 取系统预测类别（predicted_category）；同类 = 确认无误
    （仅记录，不改草稿，任意非驳回状态可确认）；异类改类仅限
    pending_approval：更新分类/政策引用/交接路径并按新类重出草稿。
    """
    from . import support_policy
    if new_category not in support_policy.CATEGORIES:
        raise ValueError(f"category 必须是 {list(support_policy.CATEGORIES)} 之一")
    t = _get_or_raise(tid)
    status = effective_status(t)
    if status == STATUS_REJECTED:
        raise SupportConflict("工单已驳回，不可改类")
    original = t.get("predicted_category") or t["category"]
    is_change = new_category != t["category"]
    if is_change and status != STATUS_PENDING_APPROVAL:
        raise SupportConflict("仅待审批工单可改类；已批准/已发送工单只能确认分类")
    record = support_policy.record_correction(
        tid, original, new_category, actor, reason=reason,
        text_snapshot=t.get("text", ""), now=now)
    at = _now_iso(now)
    if is_change:
        pol = support_policy.CATEGORY_POLICY[new_category]
        t["category"] = new_category
        t["priority"] = "high" if new_category == "complaint" else t.get("priority", "normal")
        t["policy_ids"] = [pol]
        refs = _policy_refs([pol])
        t["policy_refs"] = refs
        t["policy_version"] = refs[0]["version"] if refs else None
        t["policy_versions"] = {r["id"]: r["version"] for r in refs}
        t["handoff_path"] = CATEGORY_PATH.get(new_category, t.get("handoff_path"))
        gen = generate_draft(t["text"], new_category, [pol],
                             order_id=t.get("order_id"))
        t["draft"] = gen["draft"]
        t["draft_source"] = gen["draft_source"]
        t["guardrail_tripped"] = gen["guardrail_tripped"]
        t["guardrail_reasons"] = gen["guardrail_reasons"]
        t["executor"] = gen["executor"]
        t["executor_note"] = gen["executor_note"]
        t["final_reply"] = None
        t["reuse_of"] = None
        _append_history(t, status, by=actor, now=at,
                        note=f"人工改类 {original}→{new_category}" + (f"：{reason}" if reason else ""))
    else:
        _append_history(t, status, by=actor, now=at,
                        note=f"人工确认分类 {new_category}" + (f"：{reason}" if reason else ""))
    db.save_ticket(t)
    return {"ticket": t, "correction": record}


def apply_reuse(tid, source_ticket_id, actor, *, threshold=None, force=False,
                now=None):
    """采用相似工单回复为当前草稿（护栏 + 记录复用来源与相似度）。"""
    from . import support_policy
    t = _get_or_raise(tid)
    if effective_status(t) != STATUS_PENDING_APPROVAL:
        raise SupportConflict("仅待审批工单可采用复用回复")
    src = _get_or_raise(source_ticket_id)
    if effective_status(src) not in support_policy.REUSABLE_STATUSES:
        raise SupportConflict("来源工单未批准/未发送，不可复用其回复")
    thr = support_policy.DEFAULT_SIMILARITY_THRESHOLD if threshold is None else float(threshold)
    sim = support_policy.similar_replies(
        t["text"], exclude_ticket_id=tid, threshold=0.0, top_k=10)
    hit = next((r for r in sim["recommendations"]
                if r["ticket_id"] == source_ticket_id), None)
    # threshold=0 时 recommendations 含全部候选排序结果（top 10）；未命中再单独算
    similarity = hit["similarity"] if hit else None
    if similarity is None:
        docs = [support_policy._ngrams(t["text"]),
                support_policy._ngrams(src.get("text", ""))]
        vecs = support_policy._tfidf_vectors(docs)
        similarity = round(support_policy._cosine(vecs[0], vecs[1]), 4)
    if similarity < thr and not force:
        raise SupportConflict(
            f"相似度 {similarity} 低于阈值 {thr}，未采用复用（如需强制请传 force=true）")
    from ..agents.guardrails import apply_guardrail
    final, tripped, reasons = apply_guardrail(
        reply_text(src), _rule_draft(t["category"], t.get("policy_ids")),
        known_order_ids=[t["order_id"]] if t.get("order_id") else [])
    at = _now_iso(now)
    t["draft"] = final
    t["draft_source"] = "template" if tripped else "reuse"
    t["guardrail_tripped"] = tripped
    t["guardrail_reasons"] = reasons
    t["reuse_of"] = {"ticket_id": source_ticket_id, "similarity": similarity,
                     "threshold": thr, "forced": bool(force and similarity < thr),
                     "by": actor, "at": at}
    _append_history(t, STATUS_PENDING_APPROVAL, by=actor, now=at,
                    note=f"采用复用回复（来源 {source_ticket_id}，相似度 {similarity}）")
    db.save_ticket(t)
    return t


def _escalation_level(age_minutes, threshold_minutes):
    if age_minutes <= threshold_minutes:
        return 0
    if age_minutes <= 2 * threshold_minutes:
        return 1
    if age_minutes <= 4 * threshold_minutes:
        return 2
    return 3


def overdue_tickets(now=None, timeout_minutes=DEFAULT_FIRST_RESPONSE_TIMEOUT_MINUTES,
                    tickets=None):
    """当前 pending 超时工单清单（不落事件，供前端标记与扫描共用）。

    tickets 可传入已加载工单列表复用（deep2-perf，避免重复全量加载）。"""
    from . import support_policy
    now_dt = _now_dt(now)
    out = []
    candidates = []
    for t in (tickets if tickets is not None else db.list_tickets()):
        status = effective_status(t)
        if status not in (STATUS_PENDING_APPROVAL, STATUS_PENDING_SEND):
            continue
        created = _parse_dt(t.get("created_at"))
        if created is None:
            continue
        age = round((now_dt - created).total_seconds() / 60.0, 2)
        level = _escalation_level(age, timeout_minutes)
        if level == 0:
            continue
        candidates.append((t, status, age, level))
    levels_map = support_policy.escalated_levels_map(
        [t["id"] for t, _s, _a, _l in candidates]) if candidates else {}
    for t, status, age, level in candidates:
        escalated = levels_map.get(t["id"], set())
        out.append({"ticket_id": t["id"], "status": status,
                    "category": t.get("category"),
                    "priority": t.get("priority"),
                    "age_minutes": age, "level": level,
                    "already_escalated": level in escalated,
                    "escalated_levels": sorted(escalated),
                    "is_demo": bool(t.get("is_demo")),
                    "created_at": t.get("created_at")})
    out.sort(key=lambda x: -x["age_minutes"])
    return out


def _notify_escalations(new_events, threshold_minutes):
    """经连接器 notify 推送升级摘要；未配置如实返回 needs_config。"""
    lines = [f"- {e['ticket_id']}（{e['category']}，等待 {e['age_minutes']} 分钟，"
             f"升级 L{e['level']}）" for e in new_events[:20]]
    try:
        from ..connectors.base import NotifyMessage
        from ..connectors.registry import all_connectors
        msg = NotifyMessage(
            title=f"客服 SLA 超时升级（{len(new_events)} 张）",
            body="以下工单等待超过首响阈值 "
                 f"{threshold_minutes} 分钟，请尽快处理：\n" + "\n".join(lines),
            fields=[("超时工单数", str(len(new_events))),
                    ("首响阈值（分钟）", str(threshold_minutes))],
            kind="support_escalation")
        results = {}
        for conn in all_connectors():
            try:
                results[conn.id] = conn.notify(msg).to_dict()
            except Exception as e:  # 单连接器异常不阻断升级落库
                results[conn.id] = {"ok": False, "connector": conn.id,
                                    "status": "error",
                                    "detail": f"{type(e).__name__}: {e}"}
        sent = [cid for cid, r in results.items() if r.get("ok")]
        statuses = {r.get("status") for r in results.values()}
        return {"mode": "connector_notify", "any_sent": bool(sent),
                "sent_to": sent, "results": results,
                "summary_status": "connected" if sent else
                ("needs_config" if statuses <= {"needs_config"} else "error")}
    except Exception as e:
        return {"mode": "connector_notify", "any_sent": False, "sent_to": [],
                "results": {}, "summary_status": "error",
                "detail": f"{type(e).__name__}: {e}"}


def scan_escalations(now=None, timeout_minutes=DEFAULT_FIRST_RESPONSE_TIMEOUT_MINUTES,
                     notify=True, actor="system"):
    """扫描 pending 超时工单生成升级事件（站内落库 + 连接器推送尝试）。

    同工单同级别去重；升级后工单 escalation_level/escalated_at 更新
    并写状态历史。返回 {scanned_overdue, created, skipped_existing,
    events, notify}。
    """
    from . import support_policy
    timeout_minutes = float(timeout_minutes)
    if timeout_minutes <= 0:
        raise ValueError("timeout_minutes 必须 > 0")
    overdue = overdue_tickets(now=now, timeout_minutes=timeout_minutes)
    fresh = [o for o in overdue if not o["already_escalated"]]
    skipped = len(overdue) - len(fresh)
    notify_result = {"mode": "skipped", "any_sent": False, "sent_to": [],
                     "results": {}, "summary_status": "skipped",
                     "detail": "无新升级事件，未推送"}
    if fresh and notify:
        notify_result = _notify_escalations(fresh, timeout_minutes)
    elif fresh:
        notify_result = {"mode": "skipped", "any_sent": False, "sent_to": [],
                         "results": {}, "summary_status": "skipped",
                         "detail": "notify=false，未推送"}
    events = []
    at = _now_iso(now)
    for o in fresh:
        ev = support_policy.record_escalation(
            o["ticket_id"], o["level"], o["age_minutes"], timeout_minutes,
            o["status"], notify_result, now=now)
        if ev is None:
            skipped += 1
            continue
        t = db.get_ticket(o["ticket_id"])
        if t:
            t["escalation_level"] = max(int(t.get("escalation_level") or 0), o["level"])
            t["escalated_at"] = at
            _append_history(t, o["status"], by=actor, now=at,
                            note=f"SLA 超时升级 L{o['level']}（等待 {o['age_minutes']} 分钟）")
            db.save_ticket(t)
        events.append({**ev, "category": o["category"]})
    return {"timeout_minutes": timeout_minutes,
            "scanned_overdue": len(overdue), "created": len(events),
            "skipped_existing": skipped, "events": events,
            "notify": notify_result}


# ---------------------------------------------------------------- 买家画像与会话时间线（refactor-re）

CATEGORY_LABELS_ZH = {
    "order_status": "订单状态", "return": "退货退款",
    "address_change": "改地址", "complaint": "投诉", "pre_sale": "售前咨询",
    "shipping": "物流", "delivery": "物流", "refund": "退款",
    "product": "产品咨询", "payment": "支付", "other": "其他",
}

STATUS_LABELS_ZH = {
    "pending_approval": "待批准", "pending_send": "待发送",
    "sent": "已发送", "resolved": "已解决", "rejected": "已拒绝",
    "approved": "待发送",
}


def _all_orders_public():
    """防御式读取全部订单（订单域未就绪时返回空，不阻塞客服）。"""
    try:
        from . import orders as orders_svc
        orders_svc.ensure_orders_schema()
        return orders_svc.list_orders(limit=0)["items"]
    except Exception:
        return []


def _order_for_ticket(ticket: dict, orders=None):
    """工单 order_id 关联订单（按订单号或订单 ID 匹配）。"""
    oid = str((ticket or {}).get("order_id") or "").strip()
    if not oid:
        return None
    for o in (orders if orders is not None else _all_orders_public()):
        if str(o.get("order_no") or "") == oid or str(o.get("id")) == oid:
            return o
    return None


def _ticket_buyer_key(ticket: dict, orders=None):
    """买家识别键：关联订单买家昵称优先，其次工单联系人字段。"""
    order = _order_for_ticket(ticket, orders)
    if order and str(order.get("buyer_nick") or "").strip():
        return str(order["buyer_nick"]).strip(), order
    for field in ("customer", "buyer_nick", "buyer", "contact", "nickname"):
        val = str((ticket or {}).get(field) or "").strip()
        if val:
            return val, order
    return None, order


def buyer_level(order_count: int, total_amount: float) -> dict:
    """买家等级确定性分档（口径明示）：高价值=订单≥5 或累计≥2000 元。"""
    if order_count >= 5 or total_amount >= 2000:
        label = "高价值客户"
    elif order_count >= 2:
        label = "复购客户"
    elif order_count == 1:
        label = "新客"
    else:
        label = "暂无订单"
    return {"level_label": label,
            "level_basis": "按历史订单数与累计金额分档：高价值=订单≥5 或累计≥¥2000；复购=订单≥2；新客=订单=1"}


def buyer_profile_for(ticket: dict) -> dict:
    """买家画像聚合：等级/历史订单/最近咨询/风险标注，缺失明示不编造。"""
    orders = _all_orders_public()
    buyer, linked_order = _ticket_buyer_key(ticket, orders)
    all_tickets = db.list_tickets()
    demo_excluded = sum(1 for t in all_tickets if t.get("is_demo"))
    if not buyer:
        return {
            "identified": False,
            "buyer_label": None,
            "missing_reason": "该工单未关联订单且无买家联系人，无法识别买家；关联订单号后将自动聚合购买记录。",
            "level_label": None, "level_basis": None,
            "order_count": None, "total_amount": None,
            "recent_orders": [], "recent_consultations": [],
            "risk_flags": [], "linked_order": None,
            "demo_tickets_excluded": demo_excluded,
        }
    buyer_orders = [o for o in orders
                    if str(o.get("buyer_nick") or "").strip() == buyer]
    buyer_orders.sort(key=lambda o: str(o.get("ordered_at") or ""), reverse=True)
    total_amount = round(sum(float(o.get("amount") or 0) for o in buyer_orders), 2)
    buyer_order_keys = {str(o.get("order_no") or "") for o in buyer_orders} | \
        {str(o.get("id")) for o in buyer_orders}
    consultations = []
    for t in all_tickets:
        if t.get("is_demo") or t.get("id") == ticket.get("id"):
            continue
        t_buyer, _ = _ticket_buyer_key(t, orders)
        if t_buyer == buyer or str(t.get("order_id") or "") in buyer_order_keys:
            consultations.append(t)
    consultations.sort(key=lambda t: str(t.get("created_at") or ""), reverse=True)
    risks = []
    refunding = [o for o in buyer_orders if o.get("status") == "refunding"]
    if refunding:
        risks.append({"kind": "refunding_orders",
                      "label": f"有 {len(refunding)} 笔订单退款中",
                      "detail": "、".join(str(o.get("order_no")) for o in refunding[:3])})
    complaints = [t for t in consultations if t.get("category") == "complaint"]
    if complaints:
        risks.append({"kind": "complaints",
                      "label": f"历史投诉工单 {len(complaints)} 张",
                      "detail": "最近：" + str(complaints[0].get("text") or "")[:60]})
    overdue_ids = {o["ticket_id"] for o in overdue_tickets()}
    overdue_mine = [t for t in consultations if t.get("id") in overdue_ids]
    if overdue_mine:
        risks.append({"kind": "overdue_tickets",
                      "label": f"有 {len(overdue_mine)} 张咨询超时未处理",
                      "detail": "建议优先回复该买家"})
    level = buyer_level(len(buyer_orders), total_amount)
    return {
        "identified": True,
        "buyer_label": buyer,
        "missing_reason": None,
        "level_label": level["level_label"],
        "level_basis": level["level_basis"],
        "order_count": len(buyer_orders),
        "total_amount": total_amount,
        "recent_orders": [{
            "id": o.get("id"), "order_no": o.get("order_no"),
            "platform_label": o.get("platform_label"),
            "product_name": o.get("product_name"),
            "amount": o.get("amount"),
            "status_label": o.get("status_label"),
            "ordered_at": o.get("ordered_at"),
        } for o in buyer_orders[:5]],
        "recent_consultations": [{
            "ticket_id": t.get("id"),
            "category_label": CATEGORY_LABELS_ZH.get(t.get("category"), t.get("category")),
            "status_label": STATUS_LABELS_ZH.get(effective_status(t), effective_status(t)),
            "text": str(t.get("text") or "")[:120],
            "created_at": t.get("created_at"),
        } for t in consultations[:5]],
        "risk_flags": risks,
        "linked_order": ({
            "id": linked_order.get("id"), "order_no": linked_order.get("order_no"),
            "platform_label": linked_order.get("platform_label"),
            "product_name": linked_order.get("product_name"),
            "amount": linked_order.get("amount"),
            "status_label": linked_order.get("status_label"),
        } if linked_order else None),
        "demo_tickets_excluded": demo_excluded,
    }


def ticket_timeline(ticket: dict) -> dict:
    """会话事件流：工单状态历史 + 发送回执 + 客户后续回复回流。"""
    events = []
    for h in ticket.get("status_history") or []:
        status = h.get("status")
        kind = {"pending_approval": "created", "pending_send": "approved",
                "sent": "sent", "resolved": "resolved",
                "rejected": "rejected"}.get(status, "event")
        events.append({
            "at": h.get("at"), "kind": kind,
            "actor": h.get("by") or "系统",
            "text": h.get("note") or STATUS_LABELS_ZH.get(status, status or ""),
            "status_label": STATUS_LABELS_ZH.get(status, status),
        })
    if ticket.get("sent_at"):
        events.append({
            "at": ticket["sent_at"], "kind": "send_receipt",
            "actor": ticket.get("sent_by") or "商家",
            "text": f"回复已发送（渠道：{ticket.get('send_channel') or '手动发送'}），等待买家确认",
            "status_label": "已发送",
        })
    # 客户回复回流：同订单/同买家在本工单发送（或创建）之后新建的工单消息。
    orders = _all_orders_public()
    buyer, _ = _ticket_buyer_key(ticket, orders)
    anchor = _parse_dt(ticket.get("sent_at") or ticket.get("created_at"))
    replies = []
    for t in db.list_tickets():
        if t.get("id") == ticket.get("id") or t.get("is_demo"):
            continue
        created = _parse_dt(t.get("created_at"))
        if anchor is None or created is None or created <= anchor:
            continue
        same_order = ticket.get("order_id") and \
            str(t.get("order_id") or "") == str(ticket.get("order_id"))
        t_buyer, _ = _ticket_buyer_key(t, orders)
        if same_order or (buyer and t_buyer == buyer):
            replies.append(t)
    for t in sorted(replies, key=lambda x: str(x.get("created_at") or "")):
        events.append({
            "at": t.get("created_at"), "kind": "buyer_reply",
            "actor": buyer or "买家",
            "text": str(t.get("text") or "")[:200],
            "status_label": "客户回复",
            "ticket_id": t.get("id"),
        })
    events.sort(key=lambda e: str(e.get("at") or ""))
    return {"ticket_id": ticket.get("id"), "events": events,
            "buyer_reply_count": len(replies)}
