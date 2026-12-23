"""E4 归因管理 API（admin-only；auth ADMIN_ONLY 矩阵已覆盖
/api/observability/ 前缀，本模块端点内再做 admin 校验兜底）。"""
from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from . import audit

router = APIRouter(tags=["observability-attribution"])


def _err(code, message, status):
    return JSONResponse(status_code=status,
                        content={"error": {"code": code,
                                           "message": message}})


def _require_admin(request: Request):
    from .auth import auth_enabled, is_admin_like
    if not auth_enabled():
        return None
    user = getattr(request.state, "user", None) or {}
    if not is_admin_like(user.get("role", "")):
        return _err("forbidden", "失败归因仅限 admin 角色", 403)
    return None


def _audit(request: Request, action: str, target_id: str, detail: dict):
    user = getattr(request.state, "user", None) or {}
    audit.record(user.get("username") or "admin",
                 user.get("role") or "admin", action,
                 "observability_attribution", target_id, detail,
                 ip=request.client.host if request.client else "")


@router.get("/api/observability/attribution")
def attribution_aggregate(request: Request, limit: int = 50,
                          category: str = ""):
    """E4 归因聚合：环节分布/标签计数/覆盖率口径/归因列表。

    打开时先同步追赶一批存量归因（常态由 E1 观测消费同链路触发；
    追赶失败不阻塞呈现已有数据）。
    """
    if (deny := _require_admin(request)):
        return deny
    from . import observability_attribution as attr
    try:
        attr.backfill(limit=200)
    except Exception:
        pass
    return attr.aggregate(limit=max(0, min(limit, 200)),
                          category=category.strip())


@router.get("/api/observability/attribution/candidates")
def attribution_candidates(request: Request, limit: int = 50):
    """回流 golden 候选列表（pending_review，待人工审核入集）。"""
    if (deny := _require_admin(request)):
        return deny
    from . import observability_attribution as attr
    return attr.list_candidates(limit=max(1, min(limit, 200)))


@router.get("/api/observability/attribution/{run_id}")
def attribution_detail(run_id: str, request: Request):
    """单条归因详情：信号/证据引用/回放时间线入口。"""
    if (deny := _require_admin(request)):
        return deny
    from . import observability_attribution as attr
    out = attr.detail(run_id)
    if out is None:
        # 未归因时尝试即时归因一次（失败/低分才落表）
        attr.attribute_run_safe(run_id)
        out = attr.detail(run_id)
    if out is None:
        return _err("not_found",
                    "该运行无归因记录（verified 干净运行不归因，"
                    "或运行不存在/非终态）", 404)
    return out


class BackfillRequest(BaseModel):
    limit: int = 200


@router.post("/api/observability/attribution/backfill")
def attribution_backfill(request: Request, req: BackfillRequest | None = None):
    """存量追赶归因（审计留痕）。"""
    if (deny := _require_admin(request)):
        return deny
    from . import observability_attribution as attr
    limit = max(1, min((req.limit if req else 200), 1000))
    result = attr.backfill(limit=limit)
    _audit(request, "attribution_backfill", "codex_runs",
           {"scanned": result["scanned"],
            "attributed": result["attributed"],
            "errors": result["errors"]})
    return result


class CandidatesRequest(BaseModel):
    run_ids: list[str] | None = None
    limit: int = 20


@router.post("/api/observability/attribution/candidates")
def attribution_generate_candidates(request: Request,
                                    req: CandidatesRequest | None = None):
    """一键/批量生成回流 golden 候选（指纹去重，审计留痕）。"""
    if (deny := _require_admin(request)):
        return deny
    from . import observability_attribution as attr
    result = attr.generate_candidates(
        run_ids=(req.run_ids if req else None) or None,
        limit=max(1, min((req.limit if req else 20), 200)))
    _audit(request, "attribution_candidates", "golden_candidates",
           {"added": result["added_count"],
            "existed": result["existed_count"]})
    return result
