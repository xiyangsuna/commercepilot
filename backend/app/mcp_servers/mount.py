"""MCP Streamable HTTP 挂载进 FastAPI（required=true 由 Codex config 保证）。

挂载点（P1b 六域）：/mcp/selection、/mcp/listing、/mcp/support、
/mcp/hotspots、/mcp/review、/mcp/delegate。内部端点以
X-CP-Internal-Token 头校验（token 由 config_render 渲染进
CODEX_HOME）。session manager 生命周期经 FastAPI startup/shutdown
事件托管（AsyncExitStack）。逐域开关是工具级（base.server_enabled），
server 本体常驻，required 初始化不受单域关闭影响。
"""
from __future__ import annotations

import contextlib
import json


def _token_ok(scope) -> bool:
    from ..codex_kernel.config_render import internal_token
    expected = internal_token()
    headers = dict(scope.get("headers") or [])
    got = headers.get(b"x-cp-internal-token", b"").decode("utf-8", "ignore")
    return bool(expected) and got == expected


def _guarded(app):
    async def _asgi(scope, receive, send):
        if scope.get("type") == "http" and not _token_ok(scope):
            body = json.dumps({"error": {"message": "unauthorized"}}).encode()
            await send({"type": "http.response.start", "status": 401,
                        "headers": [(b"content-type", b"application/json"),
                                    (b"content-length",
                                     str(len(body)).encode())]})
            await send({"type": "http.response.body", "body": body})
            return
        await app(scope, receive, send)
    return _asgi


def mount_mcp(app) -> None:
    from .delegate_server import mcp as delegate_mcp
    from .hotspots_server import mcp as hotspots_mcp
    from .listing_server import mcp as listing_mcp
    from .review_server import mcp as review_mcp
    from .selection_server import mcp as selection_mcp
    from .support_server import mcp as support_mcp

    servers = []
    for path, server in (("/mcp/selection", selection_mcp),
                         ("/mcp/listing", listing_mcp),
                         ("/mcp/support", support_mcp),
                         ("/mcp/hotspots", hotspots_mcp),
                         ("/mcp/review", review_mcp),
                         ("/mcp/delegate", delegate_mcp)):
        server.settings.streamable_http_path = "/"
        # JSON 响应 + 无状态：避开宿主 BaseHTTPMiddleware 与 SSE
        # disconnect listener 的冲突（实测 SSE response error）；
        # MCP progress 本就不被 Codex 0.179 转发，宿主心跳兜底。
        server.settings.json_response = True
        server.settings.stateless_http = True
        sub = server.streamable_http_app()
        app.mount(path, _guarded(sub))
        servers.append(server)

    stack = contextlib.AsyncExitStack()
    entered = {"done": False}

    @app.on_event("startup")
    async def _mcp_startup():
        # session manager 只进一次：TestClient 多次启停同一 app 时
        # 重复 enter 会抛 RuntimeError（StreamableHTTPSessionManager
        # task group 不可重入）。进程级单例进入、退出随进程结束。
        if not entered["done"]:
            for server in servers:
                try:
                    await stack.enter_async_context(
                        server.session_manager.run())
                except RuntimeError:
                    pass  # 已在运行（重复 startup）
            entered["done"] = True
        # owner 预热（后台，不阻塞启动）：冷启串行化由 supervisor 信号量保证
        try:
            import os
            import threading
            from ..codex_kernel.supervisor import get_supervisor
            owner = os.environ.get("OWNER_USERNAME", "").strip()
            if owner:
                def _prewarm():
                    try:
                        get_supervisor().prewarm(owner)
                    except Exception:
                        import logging
                        logging.getLogger("commercepilot").exception(
                            "codex owner 预热失败（首个 turn 将冷启）")
                threading.Thread(target=_prewarm, daemon=True,
                                 name="codex-prewarm").start()
        except Exception:
            pass

    @app.on_event("shutdown")
    async def _mcp_shutdown():
        # 不退出 session manager：与 startup 单次进入配对，避免
        # TestClient 反复启停时 task group 重入失败；进程退出即回收。
        pass
