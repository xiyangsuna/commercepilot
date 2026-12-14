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
    routes: dict


@router.get("/api/admin/model-providers/presets")
def list_presets(request: Request):
    if (r := _require_admin(request)):
        return r
    store = mp.load_store()
    items = []
    for p in mp.PRESETS:
        items.append({**{k: p[k] for k in
                         ("id", "name", "category", "base_url", "auth_env",
                          "needs_key", "litellm_prefix", "protocol", "probe",
                          "models", "billing", "docs_url", "borrow")},
                      "extra_fields": p.get("extra_fields", []),
                      "status": mp.provider_status(p["id"], store)})
    return {"items": items, "scenes": mp.SCENES,
            "counts": mp.preset_count(),
            "encryption": mp.encryption_mode(),
            "routes": store.get("routes") or {}}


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
    return {"llm": st, "routes": routes, "scenes": scene_view,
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
    return {"routes": mp.get_routes(), "scenes": mp.SCENES}


@router.put("/api/admin/model-providers/routes")
def put_routes(req: RoutesRequest, request: Request):
    if (r := _require_admin(request)):
        return r
    try:
        saved = mp.save_routes(req.routes)
    except ValueError as e:
        return _err("invalid_route", str(e), 400)
    return {"ok": True, "routes": saved,
            "message": "场景路由已保存，新的 LLM 调用按场景取模型"}


@router.get("/api/admin/model-providers/costs")
def get_costs(request: Request, limit: int = 1000):
    if (r := _require_admin(request)):
        return r
    return mp.costs_by_provider(limit=limit)
