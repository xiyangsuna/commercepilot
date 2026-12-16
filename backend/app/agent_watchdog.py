"""运行心跳看门狗（Agent 体验重做：禁止无声挂起）。

每轮扫描非终态运行：
- waiting_input：澄清超时 → supervisor 按明示默认假设推进/收尾；
- waiting_approval：审批超时 → 按不执行收尾（草稿保留）；
- queued/planning/running 等：超过 stall 阈值无新进展事件 →
  诊断租约/心跳：worker 丢失则重新派发恢复；worker 存活但沉默先
  发心跳事件，再停滞一轮仍无进展则以明确错误事件终结运行。
全部看门狗动作落事件流（watchdog.triggered/watchdog.recovered），
可审计；禁止无声挂起、禁止假进度。
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

logger = logging.getLogger("commercepilot.agent_watchdog")

_WATCHDOG_TYPES = {"watchdog.triggered", "watchdog.recovered", "run.heartbeat"}
_ACTIVE_STALL_STATUSES = {"queued", "planning", "running", "pausing",
                          "interrupted"}


def _parse_ts(ts):
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
        return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt
    except Exception:
        return None


def _stall_s(override=None) -> float:
    if override is not None:
        return float(override)
    try:
        from .config import watchdog_stall_s
        return float(watchdog_stall_s())
    except Exception:
        return 60.0


def _last_progress(events, run, now):
    """最近进展事件时间与最近看门狗动作时间（进展排除看门狗自身事件）。"""
    run_id = run.get("run_id") or run.get("id")
    last_seq = int(run.get("last_event_seq") or 0)
    try:
        rows = events.list_events(run_id, after_seq=max(0, last_seq - 100),
                                  limit=100)
    except Exception:
        rows = []
    progress_at = None
    watchdog_at = None
    for ev in rows or []:
        at = _parse_ts(ev.get("occurred_at"))
        if at is None:
            continue
        if ev.get("type") in _WATCHDOG_TYPES:
            watchdog_at = at if watchdog_at is None or at > watchdog_at else watchdog_at
        else:
            progress_at = at if progress_at is None or at > progress_at else progress_at
    if progress_at is None:
        progress_at = _parse_ts(run.get("created_at")) or now
    return progress_at, watchdog_at


def _diagnose(run, now) -> str:
    lease_exp = _parse_ts(run.get("lease_expires_at"))
    heartbeat = _parse_ts(run.get("heartbeat_at"))
    if not run.get("lease_owner") or (lease_exp is not None and lease_exp < now):
        return "worker_lost"
    if heartbeat is not None and (now - heartbeat).total_seconds() <= 45:
        return "worker_alive_silent"
    return "worker_silent"


def sweep(now=None, store=None, events=None, dispatch=None,
          stall_s=None) -> dict:
    """看门狗一轮扫描。store/events/dispatch 可注入（测试替身同口径）。"""
    if store is None:
        from . import agent_run_store as store
    if events is None:
        from . import agent_events as events
    if dispatch is None:
        from . import agent_coordinator
        dispatch = agent_coordinator._dispatch_run
    now = now or datetime.now(timezone.utc)
    stall = _stall_s(stall_s)
    report = {"examined": 0, "clarification_timeouts": 0,
              "approval_timeouts": 0, "stall_triggered": 0,
              "recovered": 0, "failed": 0}
    try:
        runs = store.list_active_runs()
    except Exception:
        logger.exception("看门狗列举活跃运行失败")
        return report
    from . import agent_supervisor as sup
    for run in runs or []:
        run_id = run.get("run_id") or run.get("id")
        status = run.get("run_status") or run.get("status") or ""
        report["examined"] += 1
        try:
            if status == "waiting_input":
                out = sup.handle_clarification_timeout(run_id, now=now)
                if out.get("handled"):
                    report["clarification_timeouts"] += 1
                    if out.get("dispatch"):
                        fresh = store.get_run(run_id)
                        if fresh:
                            dispatch(fresh)
                            report["recovered"] += 1
                continue
            if status == "waiting_approval":
                out = sup.handle_approval_timeout(run_id, now=now)
                if out.get("handled"):
                    report["approval_timeouts"] += 1
                continue
            if status not in _ACTIVE_STALL_STATUSES:
                continue
            progress_at, watchdog_at = _last_progress(events, run, now)
            silent_s = (now - progress_at).total_seconds()
            if silent_s < stall:
                continue
            diagnosis = _diagnose(run, now)
            report["stall_triggered"] += 1
            if diagnosis == "worker_lost" or status in ("queued", "interrupted"):
                events.emit(run_id, "watchdog.triggered", {
                    "diagnosis": diagnosis, "action": "redispatch",
                    "stall_s": round(silent_s, 1), "status": status,
                    "note": "运行无新事件且执行租约失效，重新派发恢复推进"})
                fresh = store.get_run(run_id)
                if fresh:
                    dispatch(fresh)
                events.emit(run_id, "watchdog.recovered", {
                    "diagnosis": diagnosis, "action": "redispatched",
                    "note": "已重新派发，运行将从检查点续跑"})
                report["recovered"] += 1
                continue
            # worker 存活但沉默：首轮发心跳留痕；再停滞一轮仍无进展 → 明确报错终结
            watchdog_recent = (
                watchdog_at is not None
                and (now - watchdog_at).total_seconds() < stall
                and watchdog_at >= progress_at)
            if not watchdog_recent:
                events.emit(run_id, "watchdog.triggered", {
                    "diagnosis": diagnosis, "action": "heartbeat",
                    "stall_s": round(silent_s, 1), "status": status,
                    "note": "运行仍在执行但暂无新进展事件，看门狗持续观察"})
                events.emit(run_id, "run.heartbeat", {
                    "note": "运行仍在执行，等待下一步进展",
                    "stall_s": round(silent_s, 1)})
                continue
            events.emit(run_id, "watchdog.triggered", {
                "diagnosis": diagnosis, "action": "fail",
                "stall_s": round(silent_s, 1), "status": status,
                "note": "连续停滞且无进展，看门狗终结运行并明示原因"})
            store.transition(
                run_id, "failed", stop_reason="watchdog_stall",
                event_payload={
                    "message": "运行长时间无进展，已由看门狗安全停止；"
                               "已完成的取证与产物保留，可重试",
                    "diagnosis": diagnosis,
                    "stall_s": round(silent_s, 1)})
            report["failed"] += 1
        except Exception:
            logger.exception("看门狗处理运行失败 run_id=%s", run_id)
    return report
