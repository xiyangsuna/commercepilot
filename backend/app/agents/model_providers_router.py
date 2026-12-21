"""模型配置管理面（deep2-models L 线）：管理后台「模型配置」页后端。

端点前缀 /api/admin/model-providers，全部 admin-only（端点内校验兜底，
与 platform_admin_router 同口径；协调者合并时在 auth 矩阵登记）：
- GET    /presets            预设列表+配置状态（脱敏，无明文 key）
- GET    /status             当前生效模式（LLM/桥接/规则）+场景路由
- POST   /config             保存提供商配置（key 加密存服务端）
- DELETE /config/{provider}  清除页面保存的配置
- POST   /test               一键连接测试（中文错误分类+恢复动作）
- GET    /routes             场景路由读写
- PUT    /routes
- GET    /costs              成本台账按提供商归集

协调者合并片段（main.py）：
    from .agents.model_providers_router import router as _model_providers_router
    app.include_router(_model_providers_router)
"""
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from typing import Optional

from . import model_providers as mp

router = APIRouter(tags=["model-providers"])


def _err(code, message, status=400):
    return JSONResponse(status_code=status,
                        content={"error": {"code": code, "message": message}})


def _require_admin(request: Request):
    from ..auth import auth_enabled, is_admin_like
    if not auth_enabled():
        return None
    user = getattr(request.state, "user", None) or {}
    if not is_admin_like(user.get("role", "")):
        return _err("forbidden", "模型配置仅限 admin 角色，请用管理员账号登录后重试", 403)
    return None


class ConfigRequest(BaseModel):
    provider: str
    api_key: Optional[str] = None      # 空=不改已存 key
    base_url: Optional[str] = None
    model: Optional[str] = None
    extra: Optional[dict] = None


class TestRequest(BaseModel):
    provider: str
    api_key: Optional[str] = None      # 可传未保存的 key 先测后存
    base_url: Optional[str] = None
    model: Optional[str] = None


class RoutesRequest(BaseModel):
    routes: Optional[dict] = None
    role_routes: Optional[dict] = None


@router.get("/api/admin/model-providers/presets")
def list_presets(request: Request):
    if (r := _require_admin(request)):
        return r
    store = mp.load_store()
    from .model_router import capability_for
    from .qoder_sdk_runner import sdk_status
    sdk_ok = bool(sdk_status().get("available"))
    items = []
    for p in mp.PRESETS:
        models = []
        for m in p.get("models") or []:
            cap = capability_for(p["id"], m["id"], sdk_available=sdk_ok)
            models.append({**m, "stream_mode": cap["stream_mode"],
                           "tool_protocol": cap["tool_protocol"],
                           "transport": cap["transport"]})
        items.append({**{k: p[k] for k in
                         ("id", "name", "category", "base_url", "auth_env",
                          "needs_key", "litellm_prefix", "protocol", "probe",
                          "billing", "docs_url", "borrow")},
                      "models": models,
                      "extra_fields": p.get("extra_fields", []),
                      "status": mp.provider_status(p["id"], store)})
    return {"items": items, "scenes": mp.SCENES,
            "counts": mp.preset_count(),
            "encryption": mp.encryption_mode(),
            "routes": store.get("routes") or {},
            "role_routes": store.get("role_routes") or {},
            "roles": mp.ROLE_IDS, "role_labels": mp.ROLE_LABELS,
            "qoder_sdk": {"available": sdk_ok}}


@router.get("/api/admin/model-providers/status")
def get_status(request: Request):
    if (r := _require_admin(request)):
        return r
    from ..config import llm_status
    st = llm_status()
    routes = mp.get_routes()
    scene_view = {}
    for scene in mp.SCENE_IDS:
        resolved = mp.resolve_scene(scene)
        if resolved and resolved.get("configured"):
            scene_view[scene] = {"provider": resolved["provider"],
                                 "model": resolved["model"], "source": "route"}
        elif resolved:
            scene_view[scene] = {"provider": resolved["provider"],
                                 "model": resolved["model"],
                                 "source": "route-unconfigured",
                                 "note": "路由指向的提供商尚未配置 key，将回退既有链"}
        else:
            scene_view[scene] = {"provider": st.get("provider"),
                                 "model": st.get("model"), "source": "env-chain"}
    from .model_router import resolve_selection
    role_view = {}
    for role in ["default"] + list(mp.ROLE_IDS):
        sel = resolve_selection("executor_decider" if role == "default"
                                else role)
        role_view[role] = {"provider": sel["provider"],
                           "model": sel["model"],
                           "model_label": sel["model_label"],
                           "configured": sel["configured"],
                           "needs_config": sel["needs_config"],
                           "stream_mode": sel["stream_mode"],
                           "tool_protocol": sel["tool_protocol"],
                           "source": sel["source"]}
    return {"llm": st, "routes": routes, "scenes": scene_view,
            "role_routes": mp.get_role_routes(), "roles": role_view,
            "effective_mode": st.get("mode_label"),
            "note": "无 key 且桥接未启用时为规则模式（RuleExecutor），结论由确定性服务计算"}


@router.post("/api/admin/model-providers/config")
def save_config(req: ConfigRequest, request: Request):
    if (r := _require_admin(request)):
        return r
    try:
        status = mp.save_provider_config(req.provider, api_key=req.api_key,
                                         base_url=req.base_url,
                                         model=req.model, extra=req.extra)
    except ValueError as e:
        return _err("invalid_provider", str(e), 400)
    return {"ok": True, "status": status,
            "message": "已保存（密钥加密存服务端，页面只显示脱敏尾号）"}


@router.delete("/api/admin/model-providers/config/{provider}")
def clear_config(provider: str, request: Request):
    if (r := _require_admin(request)):
        return r
    if provider not in mp.PRESET_BY_ID:
        return _err("invalid_provider", f"未知提供商：{provider}", 400)
    return {"ok": True, "status": mp.clear_provider_config(provider),
            "message": "已清除页面保存的配置（环境变量配置不受影响）"}


@router.post("/api/admin/model-providers/test")
def test_connection(req: TestRequest, request: Request):
    if (r := _require_admin(request)):
        return r
    return mp.test_connection(req.provider, api_key=req.api_key,
                              base_url=req.base_url, model=req.model)


@router.get("/api/admin/model-providers/routes")
def get_routes(request: Request):
    if (r := _require_admin(request)):
        return r
    from .model_router import resolve_selection
    role_view = {}
    for role in ["default"] + list(mp.ROLE_IDS):
        sel = resolve_selection("executor_decider" if role == "default"
                                else role)
        role_view[role] = {"provider": sel["provider"],
                           "model": sel["model"],
                           "model_label": sel["model_label"],
                           "needs_config": sel["needs_config"],
                           "stream_mode": sel["stream_mode"],
                           "tool_protocol": sel["tool_protocol"],
                           "source": sel["source"]}
    return {"routes": mp.get_routes(), "scenes": mp.SCENES,
            "role_routes": mp.get_role_routes(),
            "roles": mp.ROLE_IDS, "role_labels": mp.ROLE_LABELS,
            "role_effective": role_view}


@router.put("/api/admin/model-providers/routes")
def put_routes(req: RoutesRequest, request: Request):
    if (r := _require_admin(request)):
        return r
    try:
        saved = mp.save_routes(req.routes) if req.routes is not None \
            else mp.get_routes()
        saved_roles = mp.get_role_routes()
        if req.role_routes is not None:
            # 角色路由整表保存：default + 四角色；provider 空=清除该级
            for role, route in (req.role_routes or {}).items():
                route = route or {}
                saved_roles = mp.save_role_route(
                    role, route.get("provider") or "",
                    route.get("model") or "")
    except ValueError as e:
        return _err("invalid_route", str(e), 400)
    return {"ok": True, "routes": saved, "role_routes": saved_roles,
            "message": "路由已保存：场景路由供 LLM 调用，角色路由供"
                       "模型驱动主循环（全局默认读 role_routes.default，"
                       "回退 routes.default）"}


class SelectionRequest(BaseModel):
    scope: str = "global"          # global | role
    role: Optional[str] = None     # scope=role 时必填（ROLE_IDS）
    provider: str = ""             # 空=清除该级选择
    model: Optional[str] = None


@router.get("/api/admin/model-providers/selection")
def get_selection(request: Request):
    """模型选择面：可选模型（含流式档位/needs_config）+ 角色生效选择。"""
    if (r := _require_admin(request)):
        return r
    from .model_router import list_model_options
    return list_model_options()


@router.put("/api/admin/model-providers/selection")
def put_selection(req: SelectionRequest, request: Request):
    """保存模型选择：全局默认或按角色覆盖（planner/executor_decider/
    reflection/conclusion）；新运行按选择解析，未配置平台 needs_config
    诚实呈现、填 key 即通。"""
    if (r := _require_admin(request)):
        return r
    role = "default" if req.scope == "global" else (req.role or "")
    if req.scope not in ("global", "role") or not role:
        return _err("invalid_selection", "scope 须为 global/role，role 时须给角色", 400)
    try:
        saved = mp.save_role_route(role, req.provider, req.model or "")
    except ValueError as e:
        return _err("invalid_selection", str(e), 400)
    from .model_router import resolve_selection
    effective = {r_: resolve_selection(r_) for r_ in mp.ROLE_IDS}
    return {"ok": True, "role_routes": saved,
            "effective": {k: {"provider": v["provider"],
                              "model": v["model"],
                              "model_label": v["model_label"],
                              "needs_config": v["needs_config"],
                              "stream_mode": v["stream_mode"],
                              "tool_protocol": v["tool_protocol"],
                              "source": v["source"]}
                          for k, v in effective.items()},
            "message": "模型选择已保存，新运行按所选模型执行"}


@router.get("/api/admin/model-providers/costs")
def get_costs(request: Request, limit: int = 1000):
    if (r := _require_admin(request)):
        return r
    return mp.costs_by_provider(limit=limit)
