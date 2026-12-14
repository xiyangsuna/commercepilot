"""待批准集合队列（refactor-framework P2-19）：跨域待批准按类聚合、逐类审、批量发布、过期标记。

协调者注册（main.py）：from app.services.approvals_router import router as approvals_router; app.include_router(approvals_router)
"""
from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from app.db import list_proposals as list_evolution_proposals
from app.db import list_tickets
from app.services.products import decide_proposal as decide_price_proposal
from app.services.products import list_proposals as list_price_proposals

router = APIRouter(tags=["approvals"])

EXPIRE_DAYS = 7

CLASS_LABELS = {
    "price_watch": "调价提议",
    "support_drafts": "客服草稿",
    "proposals": "改进提案",
    "campaigns": "活动方案",
}


def _age_days(created_at: str | None) -> float | None:
    if not created_at:
        return None
    try:
        dt = datetime.fromisoformat(str(created_at).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return round((datetime.now(timezone.utc) - dt).total_seconds() / 86400, 1)
    except (ValueError, TypeError):
        return None


def _item(cls: str, item_id: str, title: str, detail: str, created_at, agent: str) -> dict:
    age = _age_days(created_at)
    return {
        "class": cls,
        "class_label": CLASS_LABELS[cls],
        "id": item_id,
        "title": title,
        "detail": detail,
        "agent": agent,
        "created_at": created_at,
        "age_days": age,
        "expired": bool(age is not None and age > EXPIRE_DAYS),
    }


def collect_approvals() -> dict:
    groups: dict[str, list[dict]] = {k: [] for k in CLASS_LABELS}

    _pp = list_price_proposals(status="pending")
    for p in (_pp.get("items", []) if isinstance(_pp, dict) else _pp):
        groups["price_watch"].append(_item(
            "price_watch", str(p.get("id")),
            f"{p.get('product_title') or p.get('product_id') or '商品'} 调价",
            f"现价 ¥{p.get('current_price')} → 建议 ¥{p.get('suggested_price')}（{p.get('reason') or '价格巡检'}）",
            p.get("created_at"), "PriceWatch"))

    from app.services.support import STATUS_PENDING_APPROVAL, effective_status
    for t in list_tickets():
        if effective_status(t) == STATUS_PENDING_APPROVAL:
            groups["support_drafts"].append(_item(
                "support_drafts", str(t.get("id")),
                f"工单回复草稿 · {t.get('category') or '未分类'}",
                (t.get("draft") or "")[:120],
                t.get("created_at"), "Support"))

    for p in list_evolution_proposals(status="pending"):
        detail = p.get("detail") if isinstance(p.get("detail"), dict) else {}
        groups["proposals"].append(_item(
            "proposals", str(p.get("id")),
            str(p.get("title") or "改进提案"),
            str(detail.get("suggested_fix") or ""),
            p.get("created_at"), "Supervisor"))

    try:
        from app.services.marketing import list_campaigns
        for c in list_campaigns():
            if c.get("status") in ("preparing", "draft", "pending_review"):
                groups["campaigns"].append(_item(
                    "campaigns", str(c.get("id")),
                    str(c.get("name") or "活动方案"),
                    f"状态：{c.get('status_label') or c.get('status')}",
                    c.get("created_at"), "Campaign"))
    except Exception:
        pass

    total = sum(len(v) for v in groups.values())
    expired = sum(1 for v in groups.values() for i in v if i["expired"])
    return {
        "groups": [
            {"class": k, "class_label": CLASS_LABELS[k], "count": len(v),
             "expired_count": sum(1 for i in v if i["expired"]), "items": v}
            for k, v in groups.items()
        ],
        "total": total,
        "expired_total": expired,
        "expire_days": EXPIRE_DAYS,
    }


def _actor(request: Request) -> str:
    user = getattr(request.state, "user", None) or {}
    return user.get("username") or "operator"


@router.get("/api/team/approvals")
def get_approvals():
    return collect_approvals()


@router.get("/api/team/running")
def get_running():
    """进行中任务实时流（P2-21）：深度分析链 + 协作流水线中运行中的任务。"""
    tasks = []
    try:
        from app.agents.analysis_chain import list_runs
        for run in list_runs(limit=20):
            if run.get("status") in ("running", "planning", "awaiting_confirmation"):
                stages = run.get("stages") or []
                current = next((s for s in stages if s.get("status") == "running"), None)
                done = sum(1 for s in stages if s.get("status") in ("done", "completed"))
                tasks.append({
                    "kind": "analysis_chain",
                    "id": run.get("run_id") or run.get("id"),
                    "title": run.get("question") or "深度分析",
                    "agent": (current or {}).get("agent") or "Supervisor",
                    "current_stage": (current or {}).get("label") or (current or {}).get("key") or "",
                    "progress": f"{done}/{len(stages)} 阶段",
                    "started_at": run.get("created_at"),
                    "elapsed_ms": run.get("elapsed_ms"),
                })
    except Exception:
        pass
    try:
        from app.services.team import team_pipelines
        for pipe in team_pipelines():
            if pipe.get("status") in ("running", "in_progress"):
                tasks.append({
                    "kind": "pipeline",
                    "id": pipe.get("id") or pipe.get("run_id"),
                    "title": pipe.get("title") or pipe.get("label") or "协作流水线",
                    "agent": pipe.get("current_agent") or "",
                    "current_stage": pipe.get("current_stage") or "",
                    "progress": pipe.get("progress") or "",
                    "started_at": pipe.get("started_at"),
                    "elapsed_ms": pipe.get("elapsed_ms"),
                })
    except Exception:
        pass
    return {"tasks": tasks, "count": len(tasks)}


class BatchDecideBody(BaseModel):
    class_: str
    ids: list[str]
    decision: str  # approve | reject


@router.post("/api/team/approvals/batch-decide")
def batch_decide(body: BatchDecideBody, request: Request):
    actor = _actor(request)
    if body.decision not in ("approve", "reject"):
        raise HTTPException(422, "decision 必须是 approve 或 reject")
    if body.class_ not in CLASS_LABELS:
        raise HTTPException(422, f"未知类别 {body.class_}")
    results = []
    for item_id in body.ids:
        try:
            if body.class_ == "price_watch":
                decide_price_proposal(item_id, body.decision, actor)
            elif body.class_ == "proposals":
                from app.db import decide_proposal
                decide_proposal(item_id, "approved" if body.decision == "approve" else "rejected",
                                actor, datetime.now(timezone.utc).isoformat())
            elif body.class_ == "support_drafts":
                from app.services.support import approve_ticket, reject_ticket
                if body.decision == "approve":
                    approve_ticket(item_id, actor)
                else:
                    reject_ticket(item_id, actor)
            elif body.class_ == "campaigns":
                from app.services.marketing import update_campaign
                update_campaign(item_id, status="active" if body.decision == "approve" else "ended")
            results.append({"id": item_id, "ok": True})
        except Exception as exc:  # 单条失败不阻断整批
            results.append({"id": item_id, "ok": False, "error": str(exc)[:160]})
    return {"results": results, "decided": sum(1 for r in results if r["ok"]), "failed": sum(1 for r in results if not r["ok"])}
