"""治理控制台路由（deep2-governance，P 线）。

注册（协调者合并到 main.py）：
    from .governance_router import router as _governance_router
    app.include_router(_governance_router)
另建议协调者把 /api/governance/ 追加进 auth.ADMIN_ONLY（双保险）并把
/api/governance/published/ 加入 PUBLIC_PREFIXES（分享链接免登录）。

权限矩阵（接口层强制）：owner/admin 全量；自定义角色按权限点放行
对应端点；operator 无权限点一律 403 并写审计。受控例外：本人偏好
读写（登录用户）、站点品牌读取（登录用户）、已发布页访问（公开）。
IP 白名单开启时治理接口对名单外 IP 返回 403。敏感操作（见
SENSITIVE_ACTIONS）未带 confirm=true 返回 409 要求二次确认。
全部写动作写审计 governance.*；错误体中文友好，不含密钥明文。
"""
import csv
import io

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel

from . import audit, db
from .auth import is_admin_like
from .services import (governance_assets, governance_org, governance_personal,
                       governance_publish, governance_security,
                       governance_usage)
from .services.governance_store import (SENSITIVE_ACTIONS,
                                        SENSITIVE_AUDIT_PREFIXES,
                                        audit_governance, today_prefix)

router = APIRouter(tags=["governance"])


def _err(code, message, status, **extra):
    return JSONResponse(status_code=status,
                        content={"error": {"code": code, "message": message,
                                           **extra}})


def _user(request):
    return getattr(request.state, "user", None) or {}


def _ip(request):
    return request.client.host if request.client else ""


def _guard(request, point):
    """治理权限守卫：返回错误响应或 None。含 IP 白名单与权限点判定。"""
    user = _user(request)
    if not user:
        return _err("unauthorized", "未登录，请先登录", 401)
    if not governance_security.ip_allowed(_ip(request)):
        audit_governance(user.get("username"), user.get("role"),
                         "security.ip_denied", request.url.path,
                         {"ip": _ip(request)}, ip=_ip(request))
        return _err("forbidden", "当前网络不在 IP 白名单内，治理接口已拒绝访问", 403)
    if is_admin_like(user.get("role", "")):
        return None
    points = governance_org.user_permission_points(user.get("id"),
                                                   user.get("role", ""))
    if point in points:
        return None
    audit.record(user.get("username"), user.get("role"), "access.denied",
                 "api", request.url.path,
                 {"method": request.method, "point": point}, ip=_ip(request))
    return _err("forbidden", "当前账号没有这个权限（治理控制台限管理员）", 403)


def _governance_write_point(path: str) -> str:
    suffix = path.removeprefix("/api/governance/")
    if suffix.startswith("brand"):
        return "gov.brand.manage"
    if suffix.startswith("org/"):
        return "gov.org.manage"
    if suffix.startswith("security/"):
        return "gov.security.manage"
    if suffix.startswith("terminals/"):
        return "gov.terminals.manage"
    if suffix.startswith("employees/"):
        return "gov.employees.manage"
    if suffix.startswith("assets/"):
        return "gov.assets.manage"
    if suffix.startswith("publish"):
        return "gov.publish.manage"
    if suffix.startswith("usage/quotas"):
        return "gov.usage.quota"
    if suffix.startswith("webhooks"):
        return "gov.openplatform.manage"
    return "gov.overview.view"


def _governance_write_pre_guard(request: Request):
    """写端点先查权限再校验 body，避免无权用户借 422 探知 schema。"""
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return
    path = request.url.path
    if path in ("/api/governance/prefs",) or path.startswith("/api/governance/published/"):
        return
    deny = _guard(request, _governance_write_point(path))
    if deny is not None:
        message = "当前账号没有这个权限（治理控制台限管理员）"
        try:
            import json as _json
            body = _json.loads(deny.body.decode("utf-8"))
            message = body.get("error", {}).get("message") or message
        except Exception:
            pass
        raise HTTPException(status_code=deny.status_code, detail=message)


router.dependencies.append(Depends(_governance_write_pre_guard))


def _confirm_guard(request, action_key, confirm):
    if governance_security.sensitive_confirm_required(action_key) \
            and not confirm:
        return _err("confirm_required",
                    f"「{SENSITIVE_ACTIONS[action_key]}」为敏感操作，请二次确认后重试",
                    409)
    return None


def _audit(request, action, target_id="", detail=None):
    user = _user(request)
    audit_governance(user.get("username"), user.get("role"), action,
                     target_id, detail, ip=_ip(request))


def _wrap(fn):
    try:
        return fn()
    except LookupError as e:
        return _err("not_found", str(e), 404)
    except ValueError as e:
        return _err("validation_error", str(e), 422)


# ---- 1. 概览 ----
@router.get("/api/governance/overview")
def overview(request: Request):
    if (deny := _guard(request, "gov.overview.view")):
        return deny
    users = db.list_users()
    usage = governance_usage.usage_summary("month")
    quotas = governance_usage.list_quotas()
    anomalies = governance_security.anomaly_alerts()
    terminals = governance_security.list_terminals()
    pending = []
    exceeded = [q for q in quotas["items"] if q["exceeded"]]
    if exceeded:
        pending.append({"kind": "quota", "level": "高",
                        "title": f"{len(exceeded)} 项配额已超限",
                        "route": "gov-usage"})
    if anomalies["total"]:
        pending.append({"kind": "anomaly", "level": "高",
                        "title": f"{anomalies['total']} 条异常登录告警",
                        "route": "gov-security"})
    if terminals["flagged_count"]:
        pending.append({"kind": "terminal", "level": "中",
                        "title": f"{terminals['flagged_count']} 个终端被标记异常",
                        "route": "gov-terminals"})
    try:
        from .sources.registry import list_sources
        needs = [s for s in list_sources().get("items", [])
                 if (s.get("status") or "") in ("needs_key", "needs_config",
                                                "needs_license")]
        if needs:
            pending.append({"kind": "source", "level": "中",
                            "title": f"{len(needs)} 个数据源待接入",
                            "route": "gov-integrations"})
    except Exception:
        pass
    try:
        proposals = [p for p in db.list_proposals()
                     if p["status"] == "pending"]
        if proposals:
            pending.append({"kind": "proposal", "level": "中",
                            "title": f"{len(proposals)} 个进化提案待审批",
                            "route": "automation"})
    except Exception:
        pass
    return {
        "metrics": {
            "user_count": len(users),
            "active_user_count": sum(1 for u in users if u["is_active"]),
            "today_calls": usage["today"]["calls"],
            "today_tokens": usage["today"]["tokens"],
            "today_cost_cny": usage["today"]["cost_cny"],
            "month_calls": usage["total"]["calls"],
            "month_cost_cny": usage["total"]["cost_cny"],
            "pending_governance": len(pending),
            "active_sessions": terminals["total"],
            "anomaly_alerts": anomalies["total"],
        },
        "pending_items": pending,
        "today": today_prefix(),
        "basis": "用户数取 users 表；调用/用量取 llm_usage 台账（今日 UTC 口径）；待治理事项由配额/告警/终端/数据源/提案实时计算",
    }


# ---- 2. 用户详情 ----
@router.get("/api/governance/users/{user_id}/detail")
def user_detail(user_id: int, request: Request):
    if (deny := _guard(request, "gov.users.view")):
        return deny
    user = db.get_user_by_id(user_id)
    if not user:
        return _err("not_found", "用户不存在", 404)
    terminals = governance_security.list_terminals()
    sessions = [t for t in terminals["items"] if t["user_id"] == user_id]
    membership = [m for m in governance_org.list_members()["items"]
                  if m["user_id"] == user_id]
    return {
        "user": {"id": user["id"], "username": user["username"],
                 "email": user.get("email"), "role": user["role"],
                 "is_active": bool(user["is_active"]),
                 "created_at": user.get("created_at")},
        "membership": membership[0] if membership else None,
        "login_history": governance_security.login_history(user["username"]),
        "usage_month": governance_usage.user_usage(user["username"], "month"),
        "usage_today": governance_usage.user_usage(user["username"], "today"),
        "sessions": sessions,
        "permission_points": governance_org.user_permission_points(
            user_id, user["role"]),
    }


# ---- 3. 个性化 ----
@router.get("/api/governance/prefs")
def prefs_get(request: Request):
    user = _user(request)
    if not user:
        return _err("unauthorized", "未登录，请先登录", 401)
    return governance_personal.get_prefs(user["id"])


@router.put("/api/governance/prefs")
def prefs_put(payload: dict, request: Request):
    user = _user(request)
    if not user:
        return _err("unauthorized", "未登录，请先登录", 401)
    result = _wrap(lambda: governance_personal.update_prefs(
        user["id"], payload))
    if not isinstance(result, JSONResponse):
        _audit(request, "prefs.update", user["username"],
               {"keys": list(payload.keys())})
    return result


@router.get("/api/governance/brand")
def brand_get(request: Request):
    if not _user(request):
        return _err("unauthorized", "未登录，请先登录", 401)
    return governance_personal.get_brand()


@router.put("/api/governance/brand")
def brand_put(payload: dict, request: Request):
    if (deny := _guard(request, "gov.brand.manage")):
        return deny
    result = _wrap(lambda: governance_personal.update_brand(
        payload, actor=_user(request)["username"]))
    if not isinstance(result, JSONResponse):
        _audit(request, "brand.update", "site_brand",
               {"keys": list(payload.keys())})
    return result


# ---- 4. 组织 ----
@router.get("/api/governance/org")
def org_get(request: Request):
    if (deny := _guard(request, "gov.org.manage")):
        return deny
    return {"overview": governance_org.org_overview(),
            "members": governance_org.list_members(),
            "matrix": governance_org.role_matrix()}


class DeptRequest(BaseModel):
    name: str
    parent_id: int = 0


@router.post("/api/governance/org/departments")
def dept_create(req: DeptRequest, request: Request):
    if (deny := _guard(request, "gov.org.manage")):
        return deny
    result = _wrap(lambda: governance_org.create_department(
        req.name, req.parent_id, actor=_user(request)["username"]))
    if not isinstance(result, JSONResponse):
        _audit(request, "org.department_create", result["id"],
               {"name": result["name"]})
    return result


@router.delete("/api/governance/org/departments/{dept_id}")
def dept_delete(dept_id: int, request: Request):
    if (deny := _guard(request, "gov.org.manage")):
        return deny
    result = _wrap(lambda: governance_org.delete_department(
        dept_id, actor=_user(request)["username"]))
    if not isinstance(result, JSONResponse):
        _audit(request, "org.department_delete", dept_id, result)
    return result


class AssignRequest(BaseModel):
    dept_id: int | None = None
    custom_role: str | None = None
    data_scope: str | None = None


@router.put("/api/governance/org/members/{user_id}")
def member_assign(user_id: int, req: AssignRequest, request: Request):
    if (deny := _guard(request, "gov.org.manage")):
        return deny
    result = _wrap(lambda: governance_org.assign_member(
        user_id, dept_id=req.dept_id, custom_role=req.custom_role,
        data_scope=req.data_scope, actor=_user(request)["username"]))
    if not isinstance(result, JSONResponse):
        _audit(request, "org.member_assign", user_id, result)
    return result


class RoleRequest(BaseModel):
    name: str = ""
    permissions: list = []
    confirm: bool = False


@router.post("/api/governance/org/roles")
def role_create(req: RoleRequest, request: Request):
    if (deny := _guard(request, "gov.org.manage")):
        return deny
    result = _wrap(lambda: governance_org.create_custom_role(
        req.name, req.permissions, actor=_user(request)["username"]))
    if not isinstance(result, JSONResponse):
        _audit(request, "org.role_create", result["id"],
               {"name": result["name"], "points": len(result["permissions"])})
    return result


@router.put("/api/governance/org/roles/{role_id}")
def role_update(role_id: int, req: RoleRequest, request: Request):
    if (deny := _guard(request, "gov.org.manage")):
        return deny
    if (deny := _confirm_guard(request, "org.role.update", req.confirm)):
        return deny
    result = _wrap(lambda: governance_org.update_custom_role(
        role_id, req.permissions, actor=_user(request)["username"]))
    if not isinstance(result, JSONResponse):
        _audit(request, "org.role_update", role_id,
               {"points": len(result["permissions"])})
    return result


@router.delete("/api/governance/org/roles/{role_id}")
def role_delete(role_id: int, request: Request):
    if (deny := _guard(request, "gov.org.manage")):
        return deny
    result = _wrap(lambda: governance_org.delete_custom_role(
        role_id, actor=_user(request)["username"]))
    if not isinstance(result, JSONResponse):
        _audit(request, "org.role_delete", role_id, result)
    return result


# ---- 5. 安全管控 ----
@router.get("/api/governance/security/policy")
def policy_get(request: Request):
    if (deny := _guard(request, "gov.security.manage")):
        return deny
    return governance_security.get_policy()


class PolicyRequest(BaseModel):
    policy: dict
    confirm: bool = False


@router.put("/api/governance/security/policy")
def policy_put(req: PolicyRequest, request: Request):
    if (deny := _guard(request, "gov.security.manage")):
        return deny
    if (deny := _confirm_guard(request, "security.policy.update", req.confirm)):
        return deny
    result = _wrap(lambda: governance_security.update_policy(
        req.policy, actor=_user(request)["username"]))
    if not isinstance(result, JSONResponse):
        _audit(request, "security.policy_update", "security_policy",
               {"keys": list(req.policy.keys())})
    return result


@router.get("/api/governance/security/alerts")
def alerts_get(request: Request):
    if (deny := _guard(request, "gov.security.manage")):
        return deny
    return governance_security.anomaly_alerts()


# ---- 10. 用户终端 ----
@router.get("/api/governance/terminals")
def terminals_get(request: Request):
    if (deny := _guard(request, "gov.terminals.manage")):
        return deny
    return governance_security.list_terminals()


class KickRequest(BaseModel):
    confirm: bool = False


@router.post("/api/governance/terminals/{session_id}/kick")
def terminal_kick(session_id: str, req: KickRequest, request: Request):
    if (deny := _guard(request, "gov.terminals.manage")):
        return deny
    if (deny := _confirm_guard(request, "terminals.kick", req.confirm)):
        return deny
    result = _wrap(lambda: governance_security.kick_session(
        session_id, actor=_user(request)["username"]))
    if not isinstance(result, JSONResponse):
        _audit(request, "terminals.kick", session_id, result)
    return result


class FlagRequest(BaseModel):
    flagged: bool = True
    note: str = ""


@router.post("/api/governance/terminals/{session_id}/flag")
def terminal_flag(session_id: str, req: FlagRequest, request: Request):
    if (deny := _guard(request, "gov.terminals.manage")):
        return deny
    result = _wrap(lambda: governance_security.flag_terminal(
        session_id, req.flagged, req.note,
        actor=_user(request)["username"]))
    if not isinstance(result, JSONResponse):
        _audit(request, "terminals.flag", session_id, result)
    return result


# ---- 7. 数字员工 ----
@router.get("/api/governance/employees")
def employees_get(request: Request):
    if (deny := _guard(request, "gov.employees.view")):
        return deny
    return governance_assets.digital_employees()


class EmployeeToggleRequest(BaseModel):
    enabled: bool
    confirm: bool = False


@router.post("/api/governance/employees/{agent_id}/toggle")
def employee_toggle(agent_id: str, req: EmployeeToggleRequest,
                    request: Request):
    if (deny := _guard(request, "gov.employees.manage")):
        return deny
    if not req.enabled and (deny := _confirm_guard(
            request, "employees.disable", req.confirm)):
        return deny
    result = _wrap(lambda: governance_assets.set_employee_enabled(
        agent_id, req.enabled, actor=_user(request)["username"]))
    if not isinstance(result, JSONResponse):
        _audit(request, "employees.toggle", agent_id, result)
    return result


# ---- 8. AI 资产 ----
@router.get("/api/governance/assets")
def assets_get(request: Request):
    if (deny := _guard(request, "gov.assets.view")):
        return deny
    return governance_assets.ai_assets()


class AssetStatusRequest(BaseModel):
    status: str
    confirm: bool = False


@router.post("/api/governance/assets/{asset_key}/status")
def asset_status(asset_key: str, req: AssetStatusRequest, request: Request):
    if (deny := _guard(request, "gov.assets.manage")):
        return deny
    if req.status == "offline" and (deny := _confirm_guard(
            request, "assets.offline", req.confirm)):
        return deny
    result = _wrap(lambda: governance_assets.set_asset_status(
        asset_key, req.status, actor=_user(request)["username"]))
    if not isinstance(result, JSONResponse):
        _audit(request, f"assets.{req.status}", asset_key, result)
    return result


# ---- 9. 网页发布 ----
@router.get("/api/governance/publish")
def publish_list(request: Request):
    if (deny := _guard(request, "gov.publish.manage")):
        return deny
    return governance_publish.list_publications()


class PublishRequest(BaseModel):
    kind: str
    title: str = ""
    expires_days: int = 30


@router.post("/api/governance/publish")
def publish_create(req: PublishRequest, request: Request):
    if (deny := _guard(request, "gov.publish.manage")):
        return deny
    result = _wrap(lambda: governance_publish.publish(
        req.kind, req.title, req.expires_days,
        actor=_user(request)["username"]))
    if not isinstance(result, JSONResponse):
        _audit(request, "publish.create", result["slug"],
               {"kind": req.kind, "sanitized_hits": result["sanitized_hits"]})
    return result


class PublishStatusRequest(BaseModel):
    status: str
    confirm: bool = False


@router.post("/api/governance/publish/{pub_id}/status")
def publish_status(pub_id: int, req: PublishStatusRequest, request: Request):
    if (deny := _guard(request, "gov.publish.manage")):
        return deny
    if req.status == "offline" and (deny := _confirm_guard(
            request, "publish.offline", req.confirm)):
        return deny
    result = _wrap(lambda: governance_publish.set_publication_status(
        pub_id, req.status, actor=_user(request)["username"]))
    if not isinstance(result, JSONResponse):
        _audit(request, f"publish.{req.status}", result["slug"], result)
    return result


@router.get("/api/governance/published/{slug}")
def published_view(slug: str, request: Request):
    """已发布页访问（公开；协调者把本前缀加入 PUBLIC_PREFIXES 后免登录）。"""
    result = _wrap(lambda: governance_publish.view_publication(slug))
    return result


# ---- 11. 用量与配额 ----
@router.get("/api/governance/usage/summary")
def usage_summary(request: Request, period: str = "month"):
    if (deny := _guard(request, "gov.usage.view")):
        return deny
    if period not in ("month", "today"):
        return _err("validation_error", "period 须为 month/today", 422)
    return governance_usage.usage_summary(period)


@router.get("/api/governance/usage/quotas")
def quotas_get(request: Request):
    if (deny := _guard(request, "gov.usage.view")):
        return deny
    return governance_usage.list_quotas()


class QuotaRequest(BaseModel):
    scope_type: str
    scope_id: str = ""
    monthly_calls: int | None = None
    monthly_tokens: int | None = None
    monthly_cost_cny: float | None = None
    over_action: str = "warn"
    confirm: bool = False


@router.put("/api/governance/usage/quotas")
def quota_put(req: QuotaRequest, request: Request):
    if (deny := _guard(request, "gov.usage.quota")):
        return deny
    if (deny := _confirm_guard(request, "usage.quota.update", req.confirm)):
        return deny
    result = _wrap(lambda: governance_usage.set_quota(
        req.scope_type, req.scope_id, req.monthly_calls, req.monthly_tokens,
        req.monthly_cost_cny, req.over_action,
        actor=_user(request)["username"]))
    if not isinstance(result, JSONResponse):
        _audit(request, "quota.update", f"{req.scope_type}:{req.scope_id}",
               result)
    return result


@router.delete("/api/governance/usage/quotas")
def quota_delete(request: Request, scope_type: str, scope_id: str):
    if (deny := _guard(request, "gov.usage.quota")):
        return deny
    result = _wrap(lambda: governance_usage.delete_quota(scope_type, scope_id))
    if not isinstance(result, JSONResponse):
        _audit(request, "quota.delete", f"{scope_type}:{scope_id}", result)
    return result


@router.get("/api/governance/usage/report.csv")
def usage_csv(request: Request, period: str = "month"):
    if (deny := _guard(request, "gov.usage.view")):
        return deny
    _audit(request, "usage.export", period, {})
    return Response(content=governance_usage.usage_report_csv(period).encode("utf-8-sig"),
                    media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition":
                             'attachment; filename="usage-report.csv"'})


# ---- 12. 数据统计 ----
@router.get("/api/governance/stats")
def stats_get(request: Request, days: int = 14):
    if (deny := _guard(request, "gov.stats.view")):
        return deny
    return governance_usage.stats_overview(days)


@router.get("/api/governance/stats/report.csv")
def stats_csv(request: Request, days: int = 14):
    if (deny := _guard(request, "gov.stats.view")):
        return deny
    _audit(request, "stats.export", str(days), {})
    return Response(content=governance_usage.stats_csv(days).encode("utf-8-sig"),
                    media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition":
                             'attachment; filename="stats-report.csv"'})


# ---- 13. 审计检索与导出 ----
def _is_sensitive(action):
    return any(action.startswith(p) for p in SENSITIVE_AUDIT_PREFIXES)


@router.get("/api/governance/audit/search")
def audit_search(request: Request, action: str = "", actor: str = "",
                 since: str = "", until: str = "", sensitive_only: bool = False,
                 limit: int = 100):
    if (deny := _guard(request, "gov.audit.view")):
        return deny
    items = _audit_query(action, actor, since, until, sensitive_only, limit)
    return {"items": items, "total": len(items),
            "sensitive_count": sum(1 for i in items if i["sensitive"])}


def _audit_query(action, actor, since, until, sensitive_only, limit):
    c = db.conn()
    try:
        rows = c.execute(
            "SELECT id, actor, role, action, target_type, target_id, "
            "detail_json, ip, request_id, created_at FROM audit_log WHERE "
            "(?='' OR action LIKE ?) AND (?='' OR actor=?) AND "
            "(?='' OR created_at>=?) AND (?='' OR created_at<=?) "
            "ORDER BY id DESC LIMIT ?",
            (action, f"%{action}%", actor, actor, since, since, until, until,
             min(int(limit), 1000))).fetchall()
    finally:
        c.close()
    import json as _json
    items = []
    for r in rows:
        sensitive = _is_sensitive(r[3])
        if sensitive_only and not sensitive:
            continue
        try:
            detail = _json.loads(r[6] or "{}")
        except ValueError:
            detail = {}
        items.append({"id": r[0], "actor": r[1], "role": r[2],
                      "action": r[3], "target_type": r[4],
                      "target_id": r[5], "detail": detail, "ip": r[7],
                      "request_id": r[8], "created_at": r[9],
                      "sensitive": sensitive})
    return items


@router.get("/api/governance/audit/export.csv")
def audit_csv(request: Request, action: str = "", actor: str = "",
              since: str = "", until: str = "", sensitive_only: bool = False):
    if (deny := _guard(request, "gov.audit.export")):
        return deny
    items = _audit_query(action, actor, since, until, sensitive_only, 1000)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["时间", "操作者", "角色", "动作", "对象类型", "对象", "IP",
                "敏感操作", "请求ID"])
    for i in items:
        w.writerow([i["created_at"], i["actor"], i["role"], i["action"],
                    i["target_type"], i["target_id"], i["ip"],
                    "是" if i["sensitive"] else "否", i["request_id"]])
    _audit(request, "audit.export", f"{len(items)}条",
           {"action": action, "actor": actor})
    return Response(content=buf.getvalue().encode("utf-8-sig"),
                    media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition":
                             'attachment; filename="audit-export.csv"'})


# ---- 14. 开放平台 ----
@router.get("/api/governance/openplatform")
def openplatform_get(request: Request):
    if (deny := _guard(request, "gov.openplatform.manage")):
        return deny
    from .services import gap_settings
    tokens = gap_settings.list_tokens(actor=_user(request)["username"],
                                      is_admin=True)
    return {"tokens": tokens, "webhooks": governance_publish.list_webhooks(),
            "docs": governance_publish.open_api_docs(),
            "token_scopes": ["read", "write", "admin"],
            "note": "令牌复用 J 线实现（哈希存储/脱敏/吊销）；权限域为治理标注，令牌校验走 /api/gap/tokens/verify"}


class WebhookRequest(BaseModel):
    name: str
    event: str
    url: str


@router.post("/api/governance/webhooks")
def webhook_create(req: WebhookRequest, request: Request):
    if (deny := _guard(request, "gov.openplatform.manage")):
        return deny
    result = _wrap(lambda: governance_publish.create_webhook(
        req.name, req.event, req.url, actor=_user(request)["username"]))
    if not isinstance(result, JSONResponse):
        _audit(request, "webhook.create", result["id"],
               {"event": req.event})
    return result


class WebhookToggleRequest(BaseModel):
    enabled: bool


@router.post("/api/governance/webhooks/{wid}/toggle")
def webhook_toggle(wid: int, req: WebhookToggleRequest, request: Request):
    if (deny := _guard(request, "gov.openplatform.manage")):
        return deny
    result = _wrap(lambda: governance_publish.set_webhook_enabled(
        wid, req.enabled, actor=_user(request)["username"]))
    if not isinstance(result, JSONResponse):
        _audit(request, "webhook.toggle", wid, result)
    return result


@router.post("/api/governance/webhooks/{wid}/test")
def webhook_test(wid: int, request: Request):
    if (deny := _guard(request, "gov.openplatform.manage")):
        return deny
    result = _wrap(lambda: governance_publish.test_webhook(
        wid, actor=_user(request)["username"]))
    if not isinstance(result, JSONResponse):
        _audit(request, "webhook.test", wid,
               {"ok": result["ok"], "status": result["status"]})
    return result


class WebhookDeleteRequest(BaseModel):
    confirm: bool = False


@router.post("/api/governance/webhooks/{wid}/delete")
def webhook_delete(wid: int, req: WebhookDeleteRequest, request: Request):
    if (deny := _guard(request, "gov.openplatform.manage")):
        return deny
    if (deny := _confirm_guard(request, "webhook.delete", req.confirm)):
        return deny
    result = _wrap(lambda: governance_publish.delete_webhook(
        wid, actor=_user(request)["username"]))
    if not isinstance(result, JSONResponse):
        _audit(request, "webhook.delete", wid, result)
    return result


# ---- 15. 集成管理 ----
@router.get("/api/governance/integrations")
def integrations_get(request: Request):
    if (deny := _guard(request, "gov.integrations.view")):
        return deny
    return governance_publish.integrations_overview()


# ---- 16. 审计按运行追溯（Agent-first 管理端线） ----
@router.get("/api/admin/audit/by-run/{run_id}")
def audit_by_run(run_id: str, request: Request, limit: int = 300):
    """按 run_id 合并视图：治理动作审计 + 运行事件时间线（只读治理）。"""
    if (deny := _guard(request, "gov.audit.view")):
        return deny
    from . import agent_admin
    result = agent_admin.audit_by_run(run_id, limit=min(int(limit), 1000))
    if not result["run_exists"] and not result["items"]:
        return _err("not_found",
                    f"未找到运行 {run_id} 的审计与事件记录，请核对 run_id 后重试",
                    404)
    return result
