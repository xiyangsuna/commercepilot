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

    # ---- deep2-notify 新平台 mock（响应形状与各平台官方一致） ----

    @app.post("/mock/slack")
    async def slack(request: Request):
        await _record("slack", request)
        from fastapi.responses import PlainTextResponse
        return PlainTextResponse("ok")

    @app.post("/mock/discord")
    async def discord(request: Request):
        await _record("discord", request)
        # discord-webhook 默认 wait=true，Discord 返回 200 + 消息 JSON
        return {"id": "999888777", "channel_id": "111222"}

    @app.post("/mock/telegram/bot{token}/sendMessage")
    async def telegram(request: Request, token: str):
        await _record("telegram", request)
        return {"ok": True, "result": {"message_id": 4242}}

    @app.post("/mock/teams")
    async def teams(request: Request):
        await _record("teams", request)
        from fastapi.responses import Response
        return Response(status_code=202)

    @app.post("/mock/whatsapp/{version}/{phone_id}/messages")
    async def whatsapp(request: Request, version: str, phone_id: str):
        await _record("whatsapp", request)
        return {"messaging_product": "whatsapp",
                "contacts": [{"input": "8613800000000", "wa_id": "8613800000000"}],
                "messages": [{"id": "wamid.mock123"}]}

    @app.post("/mock/qq/token")
    async def qq_token(request: Request):
        await _record("qq_token", request)
        return {"access_token": "qq-mock-token", "expires_in": 7200}

    @app.post("/mock/qq/v2/groups/{group_openid}/messages")
    async def qq_group(request: Request, group_openid: str):
        await _record("qq_group", request)
        return {"id": "qq-msg-1", "timestamp": "2026-12-14T00:00:00+08:00"}

    @app.post("/mock/qq/channels/{channel_id}/messages")
    async def qq_channel(request: Request, channel_id: str):
        await _record("qq_channel", request)
        return {"id": "qq-msg-2"}

    @app.get("/mock/wechat/token")
    async def wechat_token(request: Request):
        await _record("wechat_token", request)
        return {"access_token": "wechat-mock-token", "expires_in": 7200}

    @app.post("/mock/wechat/message/template/send")
    async def wechat_template(request: Request):
        await _record("wechat_template", request)
        return {"errcode": 0, "errmsg": "ok", "msgid": 123456}

    @app.get("/mock/wecom/gettoken")
    async def wecom_token(request: Request):
        await _record("wecom_token", request)
        return {"errcode": 0, "errmsg": "ok",
                "access_token": "wecom-mock-token", "expires_in": 7200}

    @app.post("/mock/wecom/message/send")
    async def wecom_send(request: Request):
        await _record("wecom_send", request)
        return {"errcode": 0, "errmsg": "ok", "msgid": "wecom-msg-1"}

    @app.get("/mock/received")
    def list_received():
        return {"count": len(_received), "items": _received}

    @app.post("/mock/reset")
    def reset():
        reset_received()
        return {"ok": True}

    return app


mock_app = create_mock_app()
