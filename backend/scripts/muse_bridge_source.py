"""Muse Bridge 源头服务：OpenAI 兼容 HTTP 接口，背后由所有者的 Muse 作答。

把原文件队列桥接（app/agents/muse_bridge.py）包装成标准模型源头：
  GET  /health               健康检查（含待处理请求数）
  GET  /v1/models            模型列表
  POST /v1/chat/completions  对话补全（支持 tools/tool_calls）

鉴权：Authorization: Bearer <MUSE_BRIDGE_SOURCE_TOKEN>。
仅所有者本人单机试用；token 只存本机 .env，不进仓库。
启动：uvicorn scripts.muse_bridge_source:app --host 127.0.0.1 --port 8791
（工作目录 backend/，环境变量见 .env.example 旁注）
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi import FastAPI, Header, HTTPException, Request  # noqa: E402
from fastapi.responses import JSONResponse  # noqa: E402

from app.agents import muse_bridge  # noqa: E402

MODEL_ID = os.environ.get("MUSE_BRIDGE_MODEL", "muse-spark-1.3-bridge")
TOKEN = os.environ.get("MUSE_BRIDGE_SOURCE_TOKEN", "")

# 最近一次调用统计（供 CommercePilot 管理后台供应商页展示健康与延迟）
_LAST_CALL: dict = {}

app = FastAPI(title="Muse Bridge Source", version="1.0.0")


def _check_auth(authorization: str | None) -> None:
    if not TOKEN:
        raise HTTPException(status_code=503, detail={
            "error": {"message": "源头未配置 token（MUSE_BRIDGE_SOURCE_TOKEN）",
                      "type": "server_error"}})
    if authorization != f"Bearer {TOKEN}":
        raise HTTPException(status_code=401, detail={
            "error": {"message": "无效的 API key", "type": "invalid_request_error",
                      "code": "invalid_api_key"}})


@app.get("/health")
def health():
    try:
        pending = len(muse_bridge.pending_requests())
    except Exception:
        pending = -1
    return {"status": "ok", "service": "muse-bridge-source",
            "model": MODEL_ID, "pending_requests": pending,
            "token_configured": bool(TOKEN),
            "last_call": dict(_LAST_CALL) or None,
            "time": time.strftime("%Y-%m-%dT%H:%M:%S%z")}


@app.get("/v1/models")
def models(authorization: str | None = Header(default=None)):
    _check_auth(authorization)
    return {"object": "list", "data": [{
        "id": MODEL_ID, "object": "model", "owned_by": "muse-bridge",
        "created": 0}]}


@app.post("/v1/chat/completions")
async def chat_completions(request: Request,
                           authorization: str | None = Header(default=None)):
    _check_auth(authorization)
    # 所有者守卫（纵深防御）：CommercePilot 侧已先行守卫；源头对带
    # actor 标识的请求再核一遍，非所有者直接 403 不入队。
    actor = (request.headers.get("x-bridge-actor") or "").strip()
    role = (request.headers.get("x-bridge-role") or "").strip()
    owner = (os.environ.get("MUSE_BRIDGE_OWNER")
             or os.environ.get("OWNER_USERNAME") or "").strip()
    if actor and actor != "system" and role != "owner" \
            and not (owner and actor == owner):
        return JSONResponse(status_code=403, content={
            "error": {"message": f"Muse 桥接仅限所有者账号使用（当前 actor "
                      f"{actor} 非所有者）；需配置自己的模型密钥"
                      "（如 DeepSeek/百炼 API key）后重试",
                      "type": "permission_error",
                      "code": "bridge_forbidden"}})
    body = await request.json()
    messages = body.get("messages") or []
    if not messages:
        raise HTTPException(status_code=400, detail={
            "error": {"message": "messages 不能为空",
                      "type": "invalid_request_error"}})
    tools = body.get("tools") or None
    max_tokens = body.get("max_tokens")
    model = body.get("model") or MODEL_ID
    timeout_s = float(os.environ.get("MUSE_BRIDGE_SOURCE_TIMEOUT_S", "300"))
    t0 = time.time()
    try:
        result = muse_bridge.submit(
            messages, tools=tools, max_tokens=max_tokens,
            model=model, timeout_s=timeout_s)
    except muse_bridge.BridgeTimeout as exc:
        _LAST_CALL.update({"latency_ms": int((time.time() - t0) * 1000),
                           "status": "timeout",
                           "time": time.strftime("%Y-%m-%dT%H:%M:%S%z")})
        return JSONResponse(status_code=504, content={
            "error": {"message": str(exc), "type": "timeout_error"}})
    except muse_bridge.BridgeForbidden as exc:
        _LAST_CALL.update({"latency_ms": int((time.time() - t0) * 1000),
                           "status": "forbidden",
                           "time": time.strftime("%Y-%m-%dT%H:%M:%S%z")})
        return JSONResponse(status_code=403, content={
            "error": {"message": str(exc), "type": "permission_error"}})
    _LAST_CALL.update({"latency_ms": int((time.time() - t0) * 1000),
                       "status": "ok",
                       "time": time.strftime("%Y-%m-%dT%H:%M:%S%z")})
    result["object"] = "chat.completion"
    result["created"] = int(time.time())
    usage = result.get("usage") or {}
    usage["total_tokens"] = int(usage.get("prompt_tokens") or 0) + int(
        usage.get("completion_tokens") or 0)
    result["usage"] = usage
    return result
