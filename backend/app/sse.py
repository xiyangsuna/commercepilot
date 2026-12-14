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


# ============================================================
# deep2-dynamic（R 线）：全局实时流 GET /api/live/events
# 轮询真实数据源做快照差分，变化才推事件；无假事件。
# 数据源：
# - 待批准计数：db.list_tickets(pending_approval) + db.list_proposals(pending)
#   + approvals_router.collect_approvals() 总数（失败时回退前两项口径）
# - 任务状态：db.list_tasks()
# - Agent 运行进度：db.list_runs() + db.list_analyses() 运行中项
# - 循环轮次：loop_engine.list_loop_runs() 最新运行的 steps/轮次
# - 经营告警：services.alerts.list_alerts(status=open 近似：未确认)
# - 热点流：services.hotspots.top_hotspots() 前 5 的 id/热度签名
# 事件：snapshot / approvals.count_changed / tasks.changed /
#       agent.progress / loop.round / alerts.changed / hotspots.changed
# ============================================================
import time as _time

LIVE_EVENT_TYPES = (
    "snapshot", "approvals.count_changed", "tasks.changed",
    "agent.progress", "loop.round", "alerts.changed", "hotspots.changed",
)


def _live_counts() -> dict:
    tickets = db.list_tickets()
    pending_tickets = sum(1 for t in tickets if t.get("status") == "pending_approval")
    pending_send = sum(1 for t in tickets if t.get("status") == "pending_send")
    proposals_pending = len(db.list_proposals(status="pending"))
    approvals_total = pending_tickets + proposals_pending
    try:
        from .services.approvals_router import collect_approvals
        collected = collect_approvals()
        if isinstance(collected, dict):
            groups = collected.get("groups") or collected.get("items") or {}
            if isinstance(groups, dict):
                approvals_total = sum(len(v) for v in groups.values() if isinstance(v, list))
            elif isinstance(groups, list):
                approvals_total = len(groups)
            if isinstance(collected.get("total"), int):
                approvals_total = collected["total"]
    except Exception:
        pass  # 回退 tickets+proposals 口径，不造假
    return {"pending_tickets": pending_tickets, "pending_send": pending_send,
            "proposals_pending": proposals_pending,
            "approvals_total": approvals_total}


def _live_tasks() -> dict:
    tasks = db.list_tasks(limit=50)
    by_status: dict = {}
    for t in tasks:
        by_status[t.get("status", "")] = by_status.get(t.get("status", ""), 0) + 1
    latest = tasks[0] if tasks else None
    return {"by_status": by_status,
            "latest": ({"id": latest.get("id") or latest.get("task_id"),
                        "kind": latest.get("kind"), "status": latest.get("status")}
                       if latest else None)}


def _live_agent() -> dict:
    runs = db.list_runs()
    analyses = db.list_analyses(limit=20)
    running_analyses = [a for a in analyses if a.get("status") in ("running", "queued")]
    awaiting = sum(1 for r in runs if r.get("status") == "awaiting_approval")
    return {"runs_total": len(runs), "awaiting_approval": awaiting,
            "running_analyses": [{"id": a.get("id"), "status": a.get("status")}
                                  for a in running_analyses[:5]]}


def _live_loop() -> dict:
    try:
        from .agents.loop_engine import list_loop_runs
        runs = list_loop_runs(limit=5)
    except Exception:
        return {"runs": []}
    out = []
    for r in runs or []:
        out.append({"run_id": r.get("run_id") or r.get("id"),
                    "status": r.get("status"), "steps": r.get("steps"),
                    "rounds": r.get("rounds_count") or r.get("rounds")})
    return {"runs": out}


def _live_alerts() -> dict:
    try:
        from .services.alerts import list_alerts
        data = list_alerts(limit=50)
        items = data.get("items", []) if isinstance(data, dict) else []
    except Exception:
        return {"open": 0, "latest_id": None}
    open_items = [a for a in items if a.get("status") in ("open", "new", "unacked", None)]
    latest = items[0] if items else None
    return {"open": len(open_items),
            "latest_id": (latest or {}).get("id") if latest else None,
            "latest_title": (latest or {}).get("title") if latest else None}


def _live_hotspots() -> dict:
    try:
        from .services.hotspots import top_hotspots
        items = top_hotspots("all", 5)
    except Exception:
        return {"signature": "", "top": []}
    top = [{"id": h.get("id"), "topic": h.get("topic"), "heat": h.get("heat")}
           for h in items]
    sig = "|".join(f"{t['id']}:{t['heat']}" for t in top)
    return {"signature": sig, "top": top}


def live_snapshot() -> dict:
    """当前真实快照（供 SSE 首发与测试断言）。"""
    return {"counts": _live_counts(), "tasks": _live_tasks(),
            "agent": _live_agent(), "loop": _live_loop(),
            "alerts": _live_alerts(), "hotspots": _live_hotspots(),
            "ts": _time.time()}


def diff_snapshots(prev: dict, cur: dict) -> list:
    """快照差分 → [(event_type, payload)]；无变化返回空。"""
    events = []
    if prev.get("counts") != cur.get("counts"):
        events.append(("approvals.count_changed", {"counts": cur["counts"]}))
    if prev.get("tasks") != cur.get("tasks"):
        events.append(("tasks.changed", {"tasks": cur["tasks"]}))
    if prev.get("agent") != cur.get("agent"):
        events.append(("agent.progress", {"agent": cur["agent"]}))
    if prev.get("loop") != cur.get("loop"):
        events.append(("loop.round", {"loop": cur["loop"]}))
    if prev.get("alerts") != cur.get("alerts"):
        events.append(("alerts.changed", {"alerts": cur["alerts"]}))
    if (prev.get("hotspots") or {}).get("signature") != (cur.get("hotspots") or {}).get("signature"):
        events.append(("hotspots.changed", {"hotspots": cur["hotspots"]}))
    return events


def format_live_event(seq: int, event_type: str, payload: dict) -> str:
    data = json.dumps({"seq": seq, "type": event_type, **payload},
                      ensure_ascii=False, default=str)
    return f"id: {seq}\nevent: {event_type}\ndata: {data}\n\n"


_snapshot_cache = {"at": 0.0, "snap": None}


def _cached_snapshot(ttl_s: float = 2.0) -> dict:
    """全局共享快照：多客户端共用一次计算，避免同步 DB 工作阻塞事件循环。"""
    now = _time.time()
    if _snapshot_cache["snap"] is None or now - _snapshot_cache["at"] >= ttl_s:
        _snapshot_cache["snap"] = live_snapshot()
        _snapshot_cache["at"] = now
    return _snapshot_cache["snap"]


async def live_event_stream(poll_s: float = 2.0, max_polls: int = 1800):
    seq = 0
    prev = await asyncio.to_thread(_cached_snapshot)
    seq += 1
    yield format_live_event(seq, "snapshot", {"snapshot": prev})
    idle = 0
    for _ in range(max_polls):
        await asyncio.sleep(poll_s)
        cur = await asyncio.to_thread(_cached_snapshot)
        events = diff_snapshots(prev, cur)
        prev = cur
        for event_type, payload in events:
            seq += 1
            idle = 0
            yield format_live_event(seq, event_type, payload)
        if not events:
            idle += 1
            if idle % 15 == 0:
                yield ": heartbeat\n\n"


@router.get("/api/live/events")
async def live_events(request: Request):
    return StreamingResponse(live_event_stream(),
                             media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache",
                                      "X-Accel-Buffering": "no"})
