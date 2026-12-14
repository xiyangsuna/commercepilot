"""审计日志（企业级底座 P1-5）：关键动作全记录，admin 可查。

记录范围：登录成功/失败、登出、审批决策、数据导入、配置与自动化
开关类变更、备份与恢复、用户管理。中间件对变更类 API 自动记录，
auth/backup 等显式动作在端点内记录。审计只记元数据，绝不记录请求体
（避免密码等敏感内容落库）。
"""
import re
from datetime import datetime, timezone

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from . import db
from .logging_config import get_logger, request_id_var

logger = get_logger("commercepilot.audit")


def _now():
    return datetime.now(timezone.utc).isoformat()


def record(actor, role, action, target_type="", target_id="", detail=None,
           ip="", request_id=""):
    try:
        return db.add_audit(actor or "anonymous", role or "", action,
                            target_type, str(target_id or ""), detail or {},
                            ip or "", request_id or request_id_var.get(), _now())
    except Exception:
        logger.exception("审计写入失败 action=%s actor=%s", action, actor)
        return None


def semantic_action(method, path):
    """把变更类请求映射为语义化审计动作。"""
    if path.startswith("/api/open/"):
        return "open." + (path[len("/api/open/"):].split("/")[0] or "call")
    if path.endswith("/approve") or "/approve/" in path:
        return "approval.approve"
    if path.endswith("/reject"):
        return "approval.reject"
    if path.endswith("/decide"):
        return "approval.decide"
    if path.endswith("/resume"):
        return "approval.resume"
    if "/callback/" in path:
        return "approval.external_callback"
    if path.endswith("/import"):
        return "data.import"
    if path.endswith("/refresh"):
        return "data.refresh"
    if "/automation/run/" in path:
        return "automation.run"
    if "/connectors/" in path and path.endswith("/test"):
        return "connector.test"
    if path.endswith("/connectors/approvals"):
        return "approval.create"
    if path.endswith("/eval/run"):
        return "eval.run"
    if path.endswith("/eval/release-check"):
        return "eval.release_check"
    if "/eval/candidates/" in path and path.endswith("/review"):
        return "eval.candidate_review"
    if "/admin/backups/restore" in path:
        return "backup.restore"
    if path.endswith("/admin/backups"):
        return "backup.create"
    if path.startswith("/api/auth/users"):
        return "user.create" if method == "POST" else "user.list"
    if path.endswith("/change-password"):
        return "user.change_password"
    return "api.mutation"


def _target_from_path(path):
    parts = [p for p in path.split("/") if p]
    target_type = parts[1] if len(parts) > 1 else ""
    target_id = ""
    for p in reversed(parts):
        if re.match(r"^(TKT|ana|pipe|run|APR|task)-", p) or p.isdigit():
            target_id = p
            break
    return target_type, target_id


# 已在端点内显式审计的路径（中间件跳过，避免重复）
_EXPLICIT = ("/api/auth/login", "/api/auth/logout")


class AuditMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        response = await call_next(request)
        try:
            method, path = request.method, request.url.path
            # 开放 API 全方法审计（外部调用可追溯）；其余仅变更类方法
            is_open = path.startswith("/api/open/")
            if (((method in ("POST", "PUT", "PATCH", "DELETE") or is_open)
                    and path.startswith("/api/")
                    and path not in _EXPLICIT)):
                user = getattr(request.state, "user", None) or {}
                actor = user.get("username") or "anonymous"
                role = user.get("role") or ""
                if "/callback/" in path or path.startswith("/api/integrations/"):
                    actor, role = "external", "external"
                action = semantic_action(method, path)
                ttype, tid = _target_from_path(path)
                record(actor, role, action, ttype, tid,
                       {"method": method, "path": path,
                        "status_code": response.status_code,
                        "via": "api_key" if user.get("api_key") else "session"},
                       ip=request.client.host if request.client else "",
                       request_id=request_id_var.get())
        except Exception:
            logger.exception("审计中间件记录失败")
        return response


router = APIRouter(tags=["audit"])


@router.get("/api/audit/logs")
def audit_logs(request: Request, action: str = "", actor: str = "", limit: int = 100):
    user = getattr(request.state, "user", None) or {}
    from .auth import is_admin_like
    if not is_admin_like(user.get("role", "")):
        return JSONResponse(status_code=403, content={
            "error": {"code": "forbidden", "message": "审计查询限 admin"}})
    items = db.list_audit(action=action, actor=actor, limit=min(limit, 500))
    return {"items": items, "total": len(items)}
