"""SSE 事件流（v0.3，书 Ch6）：GET /api/analysis/{id}/events。

轮询 trace_events 增量推送轨迹事件；断线重连用 Last-Event-ID（或
?after_seq=）按 seq 续传，不重不漏；分析完成且事件排空后发 done 关闭。
轮询接口 /api/analysis/{id}/trace 保留兼容。
"""
import asyncio
import json

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, StreamingResponse

from . import db


def format_sse_event(ev: dict) -> str:
    data = json.dumps(ev, ensure_ascii=False, default=str)
    return f"id: {ev['seq']}\nevent: {ev['event_type']}\ndata: {data}\n\n"


def collect_events(analysis_id: str, after_seq: int = 0) -> list:
    """同步收集 after_seq 之后的事件（格式化 SSE 文本），供测试与续传校验。"""
    return [format_sse_event(ev) for ev in db.list_trace(analysis_id)
            if ev["seq"] > after_seq]


def parse_last_event_id(request: Request = None, after_seq: int = 0) -> int:
    if request is not None:
        h = request.headers.get("last-event-id")
        if h and str(h).isdigit():
            return int(h)
    return after_seq or 0


async def event_stream(analysis_id: str, after_seq: int = 0,
                       poll_s: float = 0.5, max_polls: int = 600):
    """异步生成器：增量推送；分析完成且无新事件时发 done 并结束。"""
    seq = after_seq
    idle = 0
    for _ in range(max_polls):
        events = [ev for ev in db.list_trace(analysis_id) if ev["seq"] > seq]
        for ev in events:
            seq = ev["seq"]
            idle = 0
            yield format_sse_event(ev)
        analysis = db.get_analysis(analysis_id)
        status = (analysis or {}).get("status")
        if status in ("completed", "failed") and not events:
            yield f"id: {seq}\nevent: done\ndata: {json.dumps({'analysis_id': analysis_id, 'status': status, 'last_seq': seq}, ensure_ascii=False)}\n\n"
            return
        if not events:
            idle += 1
            if idle % 20 == 0:
                yield ": heartbeat\n\n"
        await asyncio.sleep(poll_s)


router = APIRouter(tags=["sse"])


@router.get("/api/analysis/{aid}/events")
async def analysis_events(aid: str, request: Request, after_seq: int = 0):
    if not db.get_analysis(aid):
        return JSONResponse(status_code=404,
                            content={"error": {"code": "not_found", "message": "分析不存在"}})
    start = parse_last_event_id(request, after_seq)
    return StreamingResponse(event_stream(aid, start),
                             media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache",
                                      "X-Accel-Buffering": "no"})
