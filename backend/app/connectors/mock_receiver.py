"""本地 mock 接收端：模拟钉钉/飞书/企业微信/通用 webhook 的接收与响应。

用途：无真实租户时走通「报告→卡片→接收→审批回调→状态变更」全链路
并留证。响应形状与各平台官方成功响应一致（errcode/code 语义），
接收到的 payload 全量记录在内存，可经 /mock/received 读取断言。
"""
from fastapi import FastAPI, Request

_received: list = []


def reset_received() -> None:
    _received.clear()


def received() -> list:
    return list(_received)


def create_mock_app() -> FastAPI:
    app = FastAPI(title="CommercePilot Connector Mock Receiver")

    async def _record(platform: str, request: Request):
        try:
            body = await request.json()
        except Exception:
            body = {"_raw": (await request.body()).decode("utf-8", "replace")}
        entry = {"platform": platform, "path": request.url.path,
                 "query": dict(request.query_params),
                 "headers": {k: v for k, v in request.headers.items()
                             if k.lower().startswith(("x-", "content-type"))},
                 "body": body}
        _received.append(entry)
        return entry

    @app.post("/mock/dingtalk")
    async def dingtalk(request: Request):
        await _record("dingtalk", request)
        return {"errcode": 0, "errmsg": "ok"}

    @app.post("/mock/feishu")
    async def feishu(request: Request):
        await _record("feishu", request)
        return {"code": 0, "msg": "success"}

    @app.post("/mock/wecom")
    async def wecom(request: Request):
        await _record("wecom", request)
        return {"errcode": 0, "errmsg": "ok"}

    @app.post("/mock/webhook")
    async def webhook(request: Request):
        await _record("generic_webhook", request)
        return {"ok": True}

    @app.get("/mock/received")
    def list_received():
        return {"count": len(_received), "items": _received}

    @app.post("/mock/reset")
    def reset():
        reset_received()
        return {"ok": True}

    return app


mock_app = create_mock_app()
