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


def _redispatch_count_since_progress(events, run, progress_at) -> int:
    """自最近进展以来看门狗已重派次数（防 worker_lost 无限重派循环）。"""
    run_id = run.get("run_id") or run.get("id")
    last_seq = int(run.get("last_event_seq") or 0)
    try:
        rows = events.list_events(run_id, after_seq=max(0, last_seq - 100),
                                  limit=100)
    except Exception:
        return 0
    n = 0
    for ev in rows or []:
        if ev.get("type") != "watchdog.recovered":
            continue
        at = _parse_ts(ev.get("occurred_at"))
        if at is not None and progress_at is not None and at > progress_at:
            n += 1
    return n


def _diagnose(run, now) -> str:
    lease_exp = _parse_ts(run.get("lease_expires_at"))
    heartbeat = _parse_ts(run.get("heartbeat_at"))
    if not run.get("lease_owner") or (lease_exp is not None and lease_exp < now):
        return "worker_lost"
    # 心跳线程每 30s 写 heartbeat_at：>90s 无心跳视为 worker 已死
    # （进程重启后旧租约未过期场景）；重派发由租约 fencing 防双跑，
    # 新 worker 在旧租约过期后接管，不会重复执行。
    if heartbeat is not None and (now - heartbeat).total_seconds() > 90:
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
            if status in ("waiting_input", "waiting_approval"):
                if status == "waiting_input":
                    # D9 优先级：计数（approvals input_reply）未达上限
                    # 时不按超时擅自推进——supervisor 的
                    # handle_clarification_timeout 内有同口径守卫，
                    # 此处先判避免无谓调用（handled=False 时落到下方
                    # 等待心跳分支，运行保持挂起等待答复）。
                    out = sup.handle_clarification_timeout(run_id, now=now)
                    if out.get("handled"):
                        report["clarification_timeouts"] += 1
                        if out.get("dispatch"):
                            fresh = store.get_run(run_id)
                            if fresh:
                                dispatch(fresh)
                                report["recovered"] += 1
                        continue
                else:
                    out = sup.handle_approval_timeout(run_id, now=now)
                    if out.get("handled"):
                        report["approval_timeouts"] += 1
                        continue
                # 等待期间心跳可见（完整性加固）：未超时时每 ≥30s 发
                # run.heartbeat，等待状态不呈静默；心跳不计入进展，
                # 不干扰超时判定。
                _prog_at, _wd_at = _last_progress(events, run, now)
                if _wd_at is None or (now - _wd_at).total_seconds() >= 30:
                    events.emit(run_id, "run.heartbeat", {
                        "note": ("等待补充信息（问题卡可改，超时按推荐值"
                                 "自动推进）" if status == "waiting_input"
                                 else "等待人工审批（超时按不执行收尾）"),
                        "waiting_status": status,
                        "waiting_s": round(
                            (now - _prog_at).total_seconds(), 1)})
                continue
            if status == "cancelling":
                # 取消中 worker 丢失：停滞超阈值直接按取消终结
                progress_at, _wd = _last_progress(events, run, now)
                if (now - progress_at).total_seconds() >= stall:
                    events.emit(run_id, "watchdog.triggered", {
                        "diagnosis": _diagnose(run, now),
                        "action": "cancel_finish",
                        "stall_s": round(
                            (now - progress_at).total_seconds(), 1),
                        "status": status,
                        "note": "取消中执行者丢失，看门狗按取消终结"})
                    try:
                        store.transition(
                            run_id, "cancelled",
                            stop_reason="cancelled_after_worker_loss")
                    except Exception:
                        store.mark_run_terminal_direct(
                            run_id, "cancelled",
                            stop_reason="cancelled_after_worker_loss",
                            error="watchdog cancel_finish direct")
                    report["failed"] += 1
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
                # 重派有界：连续重派 ≥3 次仍无进展说明派发链路本身
                # 失效（如 outbox 不可领取），无限重派只会让运行在
                # 恢复循环里永久挂起——升级为明示终结（2026-12-17
                # 审计 S1 批准后卡死：看门狗每 10s 空转恢复）。
                if _redispatch_count_since_progress(
                        events, run, progress_at) >= 3:
                    events.emit(run_id, "watchdog.triggered", {
                        "diagnosis": diagnosis, "action": "fail",
                        "stall_s": round(silent_s, 1), "status": status,
                        "note": "多次重新派发仍无进展，看门狗终结运行并明示原因"})
                    try:
                        store.transition(
                            run_id, "failed", stop_reason="watchdog_stall",
                            event_payload={
                                "message": "运行多次恢复仍无进展，已由看门狗安全停止；"
                                           "已完成的取证与产物保留，可重试",
                                "diagnosis": diagnosis,
                                "stall_s": round(silent_s, 1)})
                    except Exception:
                        store.mark_run_terminal_direct(
                            run_id, "failed", stop_reason="watchdog_stall",
                            error=f"watchdog redispatch exhausted: {diagnosis}")
                    report["failed"] += 1
                    continue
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
            try:
                store.transition(
                    run_id, "failed", stop_reason="watchdog_stall",
                    event_payload={
                        "message": "运行长时间无进展，已由看门狗安全停止；"
                                   "已完成的取证与产物保留，可重试",
                        "diagnosis": diagnosis,
                        "stall_s": round(silent_s, 1)})
            except Exception:
                # transition 持续失败时直写终态，禁止悬挂
                store.mark_run_terminal_direct(
                    run_id, "failed", stop_reason="watchdog_stall",
                    error=f"watchdog stall direct: {diagnosis}")
            report["failed"] += 1
        except Exception:
            logger.exception("看门狗处理运行失败 run_id=%s", run_id)
    return report
