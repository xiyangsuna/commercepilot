"""实时事件路由（批 4 · D4：原 sse.py 迁入，本模块为后端 SSE 唯一承载）。

分析 SSE（v0.3，书 Ch6）：GET /api/analysis/{id}/events。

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


# 单分析终态：进入这些状态且轨迹事件排空后发 done(terminal=True) 收尾，
# 前端收到后关闭 EventSource，不再重连。interrupted/rejected_queue_full
# 同样是终态（进程重启中断/队列拒绝），不可让前端无限等待。
TERMINAL_ANALYSIS_STATUSES = ("completed", "failed", "interrupted",
                              "rejected_queue_full")


def _done_frame(seq: int, payload: dict) -> str:
    return (f"id: {seq}\nevent: done\n"
            f"data: {json.dumps(payload, ensure_ascii=False)}\n\n")


async def event_stream(analysis_id: str, after_seq: int = 0,
                       poll_s: float = 0.5, max_polls: int = 3600):
    """异步生成器：增量推送；分析终态且无新事件时发 done(terminal=True) 并结束。

    done 语义（前端据此收尾，见 frontend/src/api.ts subscribeAnalysisEvents）：
    - terminal=True：分析已终态，前端关闭连接、拉取结果，不再重连；
    - terminal=False（reason=stream_timeout）：单连接轮询预算耗尽但分析未
      终态，前端以 last_seq 续订（after_seq），不丢事件也不误判完成。
    断线重连：浏览器 EventSource 自动带 Last-Event-ID，服务端按 seq 续传。
    """
    seq = after_seq
    idle = 0
    status = None
    for _ in range(max_polls):
        events = [ev for ev in db.list_trace(analysis_id) if ev["seq"] > seq]
        for ev in events:
            seq = ev["seq"]
            idle = 0
            yield format_sse_event(ev)
        analysis = db.get_analysis(analysis_id)
        status = (analysis or {}).get("status")
        if status in TERMINAL_ANALYSIS_STATUSES and not events:
            yield _done_frame(seq, {"analysis_id": analysis_id, "status": status,
                                    "last_seq": seq, "terminal": True})
            return
        if not events:
            idle += 1
            if idle % 20 == 0:
                yield ": heartbeat\n\n"
        await asyncio.sleep(poll_s)
    yield _done_frame(seq, {"analysis_id": analysis_id, "status": status or "running",
                            "last_seq": seq, "terminal": False,
                            "reason": "stream_timeout"})


router = APIRouter(tags=["live"])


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


# ============================================================
# 深度链 SSE：GET /api/analysis/chain/{run_id}/events
# 六阶段链条的阶段轨迹经 SSE 推送（替代前端 1500ms 轮询为主路径，
# 轮询保留为 SSE 失败时的降级兜底）。事件：
# - snapshot：首帧全量 run（断线重连后亦先发快照对齐状态）
# - stage：某阶段状态变化（stage/status/起止时间/错误），前端据此刷新
# - done：terminal=True 表示链条终态（completed/failed/blocked_by_critic），
#   前端关闭连接并拉取最终 run；terminal=False（stream_timeout）表示
#   单连接预算耗尽，前端以 last_seq 续订。
# seq 为连接内单调事件序号；Last-Event-ID/after_seq 续订时先发 snapshot
# （id=after_seq+1），保证重连后状态对齐、不重不漏阶段变化。
# ============================================================
CHAIN_TERMINAL_STATUSES = ("completed", "failed", "blocked_by_critic")


def _chain_stage_signature(run: dict) -> dict:
    return {s.get("stage"): (s.get("status"), s.get("finished_at"), s.get("error"))
            for s in run.get("stages") or []}


def format_chain_event(seq: int, event_type: str, payload: dict) -> str:
    data = json.dumps({"seq": seq, **payload}, ensure_ascii=False, default=str)
    return f"id: {seq}\nevent: {event_type}\ndata: {data}\n\n"


async def chain_event_stream(run_id: str, after_seq: int = 0,
                             poll_s: float = 0.5, max_polls: int = 3600):
    """深度链事件流：snapshot → stage* → done。"""
    from .agents.analysis_chain import get_run
    seq = after_seq
    prev_sig = None
    status = None
    idle = 0
    for _ in range(max_polls):
        run = get_run(run_id)
        if run is None:
            seq += 1
            yield format_chain_event(seq, "done", {
                "run_id": run_id, "status": "not_found", "terminal": True,
                "last_seq": seq})
            return
        status = run.get("status")
        sig = _chain_stage_signature(run)
        if prev_sig is None:
            seq += 1
            yield format_chain_event(seq, "snapshot", {
                "run_id": run_id, "status": status, "run": run})
        else:
            changed = [s for s in run.get("stages") or []
                       if prev_sig.get(s.get("stage")) != sig.get(s.get("stage"))]
            for stage in changed:
                seq += 1
                idle = 0
                yield format_chain_event(seq, "stage", {
                    "run_id": run_id, "run_status": status,
                    "stage": stage.get("stage"), "label": stage.get("label"),
                    "status": stage.get("status"),
                    "started_at": stage.get("started_at"),
                    "finished_at": stage.get("finished_at"),
                    "duration_ms": stage.get("duration_ms"),
                    "error": stage.get("error")})
            if not changed:
                idle += 1
                if idle % 20 == 0:
                    yield ": heartbeat\n\n"
        prev_sig = sig
        if status in CHAIN_TERMINAL_STATUSES:
            seq += 1
            yield format_chain_event(seq, "done", {
                "run_id": run_id, "status": status, "terminal": True,
                "last_seq": seq})
            return
        await asyncio.sleep(poll_s)
    seq += 1
    yield format_chain_event(seq, "done", {
        "run_id": run_id, "status": status or "running", "terminal": False,
        "reason": "stream_timeout", "last_seq": seq})


@router.get("/api/analysis/chain/{run_id}/events")
async def chain_events(run_id: str, request: Request, after_seq: int = 0):
    from .agents.analysis_chain import get_run
    if get_run(run_id) is None:
        return JSONResponse(status_code=404,
                            content={"error": {"code": "not_found", "message": "链条运行不存在"}})
    start = parse_last_event_id(request, after_seq)
    return StreamingResponse(chain_event_stream(run_id, start),
                             media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache",
                                      "X-Accel-Buffering": "no"})
