"""本地单端口前端托管（Mac 本地运行口径，CP_SERVE_FRONTEND=1 时启用）。

试用/生产形态由 Caddy 托管静态资源 + 就绪门禁；本地运行不引入
Caddy 依赖，改由后端同端口托管 frontend/dist：

- GET / 与 /index.html：就绪后走既有 app_shell（登录态注入首屏
  bootstrap），未就绪返回「系统启动中」占位页（503，自带探活刷新）；
- GET /admin.html：管理后台入口（no-cache）；
- /assets/*：构建产物静态文件，immutable 强缓存（文件名带哈希）；
- 其余非 /api GET 路径：SPA 回退到运营端外壳；
- /api/* 未知路径仍返回 JSON 404，不被静态回退吞掉。

dist 目录读 CP_FRONTEND_DIST（默认 frontend/dist），与 app_shell
同一口径。未设置 CP_SERVE_FRONTEND 时本模块不注册任何路由，
试用栈（Caddy 托管）行为不变。
"""
from __future__ import annotations

import os
import time
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

_READY_CACHE: dict = {"ts": 0.0, "ready": False}

_PLACEHOLDER_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>系统启动中 · CommercePilot</title>
<noscript><meta http-equiv="refresh" content="5"></noscript>
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body { font-family: -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif;
    background: #f5f7fa; color: #1f2937; min-height: 100vh;
    display: flex; align-items: center; justify-content: center; padding: 24px; }
  .card { background: #fff; border: 1px solid #e5e7eb; border-radius: 16px;
    box-shadow: 0 8px 30px rgba(15,23,42,.06); padding: 44px 40px;
    max-width: 440px; width: 100%; text-align: center; }
  .brand { font-size: 15px; font-weight: 600; color: #2563eb; letter-spacing: .04em; }
  h1 { font-size: 22px; margin: 14px 0 8px; }
  p { font-size: 14px; color: #6b7280; line-height: 1.7; }
  .spin { width: 34px; height: 34px; margin: 22px auto 6px; border-radius: 50%;
    border: 3px solid #dbeafe; border-top-color: #2563eb;
    animation: r 0.9s linear infinite; }
  @keyframes r { to { transform: rotate(360deg); } }
</style>
</head>
<body>
<div class="card">
  <div class="brand">CommercePilot</div>
  <div class="spin"></div>
  <h1>系统启动中</h1>
  <p>后端正在完成数据库与默认配置准备，就绪后本页会自动进入应用。</p>
</div>
<script>
(function poll() {
  fetch('/api/health/ready', { cache: 'no-store' })
    .then(function (r) { return r.json(); })
    .then(function (d) { if (d && d.ready) { location.reload(); } else { setTimeout(poll, 1500); } })
    .catch(function () { setTimeout(poll, 2000); });
})();
</script>
</body>
</html>"""


def frontend_dist_dir() -> Path:
    """前端构建产物目录：CP_FRONTEND_DIST 覆盖，默认 frontend/dist。"""
    override = os.environ.get("CP_FRONTEND_DIST", "").strip()
    if override:
        return Path(override)
    return Path(__file__).resolve().parents[2] / "frontend" / "dist"


def serve_frontend_enabled() -> bool:
    return os.environ.get("CP_SERVE_FRONTEND", "").strip().lower() in (
        "1", "true", "yes", "on")


def _is_ready(readiness_fn=None) -> bool:
    """就绪探针（2 秒缓存，避免静态请求逐个打 DB 只读探针）。"""
    now = time.time()
    if now - _READY_CACHE["ts"] < 2.0:
        return bool(_READY_CACHE["ready"])
    try:
        if readiness_fn is None:
            from .health_router import readiness
            readiness_fn = readiness
        ready = bool(readiness_fn().get("ready"))
    except Exception:
        ready = False
    _READY_CACHE.update({"ts": now, "ready": ready})
    return ready


class _ImmutableStaticFiles(StaticFiles):
    """构建产物静态服务：哈希文件名可强缓存（与 Caddy 口径一致）。"""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        if response.status_code == 200:
            response.headers["Cache-Control"] = (
                "public, max-age=31536000, immutable")
        return response


def register_local_frontend(app: FastAPI, shell_handler,
                            readiness_fn=None) -> bool:
    """注册单端口静态托管路由；返回是否已注册。

    shell_handler 为 main.app_shell（登录态 bootstrap 注入外壳）。
    须在全部 /api 路由注册之后调用，SPA 回退路由最后匹配。
    """
    if not serve_frontend_enabled():
        return False
    dist = frontend_dist_dir()

    def _placeholder() -> HTMLResponse:
        return HTMLResponse(_PLACEHOLDER_HTML, status_code=503,
                            headers={"Cache-Control": "no-cache"})

    @app.get("/", include_in_schema=False)
    @app.get("/index.html", include_in_schema=False)
    def _local_index(request: Request):
        if not _is_ready(readiness_fn):
            return _placeholder()
        return shell_handler(request)

    @app.get("/admin.html", include_in_schema=False)
    def _local_admin():
        if not _is_ready(readiness_fn):
            return _placeholder()
        admin = dist / "admin.html"
        if not admin.exists():
            return JSONResponse(
                status_code=503,
                content={"error": {"code": "frontend_not_built",
                                   "message": "前端构建产物不存在（frontend/dist/admin.html），请先构建前端"}})
        return FileResponse(admin, media_type="text/html",
                            headers={"Cache-Control": "no-cache"})

    assets = dist / "assets"
    if assets.is_dir():
        app.mount("/assets", _ImmutableStaticFiles(directory=str(assets)),
                  name="cp-assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    def _local_spa_fallback(full_path: str, request: Request):
        if full_path.startswith("api/") or full_path == "api":
            return JSONResponse(
                status_code=404,
                content={"error": {"code": "not_found",
                                   "message": "接口不存在"}})
        if not _is_ready(readiness_fn):
            return _placeholder()
        return shell_handler(request)

    return True
