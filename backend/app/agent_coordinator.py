"""运行协调器（Agent-first P0，方案 §6.2/§7.3/§7.4）。

只负责统一生命周期：Outbox 派发（Arq job_id=run_id:attempt_id 去重，
无 Arq 时守护线程兜底）、租约/heartbeat/fencing、人工命令
（pause/resume/cancel/retry）、失联恢复。推理与计划执行在
agent_supervisor.execute_run(run_id)（懒导入，另一线实现），
本模块不含第二套规划/执行循环。
"""
from __future__ import annotations

import asyncio
import logging
import os
import os
import threading

from . import agent_events, agent_run_store as store, task_queue
from .agent_dto import TERMINAL_RUN_STATUSES, CommandRequest, RunCommand, RunStatus

logger = logging.getLogger("commercepilot.agent_coordinator")

TASK_NAME = "agent_run_execution"


def _worker_id() -> str:
    return f"agent-worker-{os.getpid()}-{threading.get_ident()}"


def _arq_entry(ctx, run_id, attempt_id=""):
    """Arq/命名任务入口（task_queue 约定 fn(ctx, *args)）。"""
    run_execution(run_id, attempt_id or "")
    return {"run_id": run_id, "attempt_id": attempt_id}


# 注册命名任务：main 导入路由→本模块时即注册，Arq worker 启动时可见
task_queue.register_task_function(TASK_NAME, _arq_entry)


# ---------------------------------------------------------------- 派发
def _enqueue_arq(run_id, attempt_id):
    job_id = f"{run_id}:{attempt_id}"
    async def _go():
        return await task_queue.get_queue().submit_named(
            TASK_NAME, (run_id, attempt_id), task_id=job_id,
            meta={"kind": TASK_NAME, "run_id": run_id,
                  "attempt_id": attempt_id})
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        asyncio.run(_go())
        return
    # 已有事件循环（异步上下文）：在独立线程跑，避免嵌套 loop
    err = {}
    def _runner():
        try:
            asyncio.run(_go())
        except Exception as e:  # pragma: no cover - 线程异常回传
            err["e"] = e
    t = threading.Thread(target=_runner, daemon=True)
    t.start()
    t.join(timeout=30)
    if "e" in err:
        raise err["e"]


def _dispatch_one(item) -> bool:
    run_id, attempt_id = item["run_id"], item["attempt_id"] or ""
    run = store.get_run(run_id)
    if run is None:
        store.mark_outbox(item["id"], "failed")
        return False
    if RunStatus(run["run_status"]) in TERMINAL_RUN_STATUSES:
        # 终态运行不再派发（重复派发去重：副作用只发生一次）
        store.mark_outbox(item["id"], "dispatched")
        return True
    # engine 分发点（Codex 内核 P1）：默认 codex run 由 CodexSupervisor
    # 接管执行；显式 model_loop run 走旧路径回退。
    try:
        from .codex_kernel import engine_switch as _es
        if _es.is_codex_run(run_id):
            from .codex_kernel.supervisor import get_supervisor
            get_supervisor().start_run_async(run_id)
            store.mark_outbox(item["id"], "dispatched")
            return True
    except Exception:
        logger.exception("codex 引擎分发失败 run_id=%s", run_id)
        store.mark_outbox(item["id"], "failed")
        return False
    try:
        if task_queue.arq_enabled():
            _enqueue_arq(run_id, attempt_id)
        else:
            threading.Thread(
                target=lambda: _run_inline_bounded(run_id, attempt_id),
                daemon=True, name=f"agent-run-{run_id[:12]}").start()
        store.mark_outbox(item["id"], "dispatched")
        return True
    except Exception:
        logger.exception("运行派发失败 run_id=%s", run_id)
        store.mark_outbox(item["id"], "failed")
        return False


_INLINE_SEMAPHORE = threading.BoundedSemaphore(
    max(1, int(os.environ.get("CP_AGENT_INLINE_CONCURRENCY", "2"))))


def _run_inline_bounded(run_id: str, attempt_id: str) -> None:
    """进程内执行并发上限：保护受理接口延迟（§13.2 p95≤1s），
    Arq 模式下由独立 worker 进程执行不受此限。"""
    with _INLINE_SEMAPHORE:
        run_execution(run_id, attempt_id)


def dispatch_pending() -> int:
    """领取并派发待投递 Outbox 记录，返回成功派发数。"""
    store.ensure_schema()
    items = store.claim_outbox(limit=20)
    ok = 0
    for item in items:
        if _dispatch_one(item):
            ok += 1
    return ok


# ---------------------------------------------------------------- 执行
def _heartbeat_loop(run_id, token, stop_evt):
    while not stop_evt.wait(30):
        try:
            if not store.heartbeat(run_id, token):
                return
        except Exception:
            logger.exception("heartbeat 失败 run_id=%s", run_id)
            return


def _fail_run(run_id, token, reason, exc=None):
    run = store.get_run(run_id)
    if run is None:
        return
    try:
        st = RunStatus(run["run_status"])
    except ValueError:
        return
    if st in TERMINAL_RUN_STATUSES:
        return
    if st == RunStatus.cancelling:
        # 用户已请求取消：异常收尾不得覆盖为 failed，按取消终结
        try:
            store.transition(run_id, RunStatus.cancelled, **{"fencing_token": token},
                             stop_reason="cancelled",
                             event_payload={"error": f"{type(exc).__name__}: {exc}"[:300]}
                             if exc else {})
        except Exception:
            logger.exception("取消收尾异常 run_id=%s", run_id)
        return
    try:
        store.transition(
            run_id, RunStatus.failed, fencing_token=token,
            stop_reason=reason,
            event_payload={"error": f"{type(exc).__name__}: {exc}"[:300]}
            if exc else {})
    except store.InvalidTransition:
        # cancelling 等状态下改走取消收尾
        try:
            store.transition(run_id, RunStatus.cancelled,
                             fencing_token=token, stop_reason=reason)
        except Exception:
            logger.exception("运行失败收尾异常 run_id=%s", run_id)
            _mark_failed_direct(run_id, reason, exc)
    except Exception:
        logger.exception("运行失败收尾异常 run_id=%s", run_id)
        _mark_failed_direct(run_id, reason, exc)


def _mark_failed_direct(run_id, reason, exc=None):
    """失败收尾直写兜底：transition 持续失败时直写 failed 终态，
    并尽力补一条 run.degraded 事件说明（完整性加固）。"""
    try:
        marked = store.mark_run_terminal_direct(
            run_id, "failed", stop_reason=reason,
            error=f"{type(exc).__name__}: {exc}"[:300] if exc else reason)
    except Exception:
        marked = False
    if marked:
        try:
            from . import agent_events
            agent_events.emit(run_id, "run.degraded", {
                "phase": "fail_run_direct",
                "note": "状态迁移失败已直写 failed 终态，运行有界终止",
                "reason": reason})
        except Exception:
            pass


def run_execution(run_id, attempt_id="", fencing_token=None):
    """单次运行执行：取租约 → 进入 planning → supervisor 执行 → 收尾。"""
    store.ensure_schema()
    token = fencing_token
    if token is None:
        token = store.acquire_lease(run_id, _worker_id())
        if token is None:
            logger.info("运行已被其他 worker 持有，跳过 run_id=%s", run_id)
            return
    stop_evt = threading.Event()
    hb = threading.Thread(target=_heartbeat_loop, args=(run_id, token, stop_evt),
                          daemon=True)
    hb.start()
    # 协作式取消令牌树根：cancel 命令经 agent_controls 向此令牌发信号
    from . import agent_cancel
    agent_cancel.register_run(run_id)
    try:
        run = store.get_run(run_id)
        if run is None:
            return
        st = RunStatus(run["run_status"])
        if st in TERMINAL_RUN_STATUSES:
            return
        if st == RunStatus.queued:
            store.transition(run_id, RunStatus.planning, fencing_token=token)
        elif st == RunStatus.interrupted:
            store.transition(run_id, RunStatus.queued, fencing_token=token)
            store.transition(run_id, RunStatus.planning, fencing_token=token)
        elif st == RunStatus.cancelling:
            store.transition(run_id, RunStatus.cancelled, fencing_token=token,
                             stop_reason="cancelled_before_execution")
            return
        # planning/running/waiting_*/paused：supervisor 按当前状态续跑
        try:
            # 经 sys.modules 解析（importlib），保证测试注入的替身与真实模块
            # 判定一致，不受包属性导入顺序影响
            import importlib
            agent_supervisor = importlib.import_module("app.agent_supervisor")
        except ImportError as e:
            _fail_run(run_id, token, "supervisor_unavailable", e)
            return
        agent_supervisor.execute_run(run_id)
        # 执行后收尾：经控制面安全边界落地暂停/取消（记录在途 unknown 写）
        from . import agent_controls
        agent_controls.apply_control_boundary(run_id, fencing_token=token)
    except store.FencingError:
        logger.warning("fencing 拦截旧 worker 提交 run_id=%s", run_id)
    except Exception as e:
        logger.exception("运行执行异常 run_id=%s", run_id)
        _fail_run(run_id, token, "execution_error", e)
    finally:
        stop_evt.set()
        try:
            from . import agent_cancel
            agent_cancel.unregister_run(run_id)
        except Exception:
            pass
        try:
            store.release_lease(run_id, token)
        except Exception:
            pass


# ---------------------------------------------------------------- 人工命令
def _result(run, command, **extra):
    out = {
        "run_id": run["run_id"],
        "task_id": run["task_id"],
        "command": command.value if isinstance(command, RunCommand) else command,
        "run_status": run["run_status"],
        "result_quality": run["result_quality"],
        "approval_status": run["approval_status"],
        "execution_status": run["execution_status"],
        "version": run["version"],
        "attempt_id": run["attempt_id"],
        "accepted": True,
    }
    out.update(extra)
    return out


def _dispatch_run(run):
    store.enqueue_outbox(run["run_id"], run["attempt_id"], "dispatch",
                         {"run_id": run["run_id"],
                          "attempt_id": run["attempt_id"]})
    dispatch_pending()


def handle_command(run_id, cmd: CommandRequest, actor) -> dict:
    """人工控制命令：幂等键去重与版本校验外层 + agent_controls 执行。

    pause/resume/cancel/retry 分别改调 agent_controls 的
    pause_run/resume_run/cancel_run/retry_run（内部处理状态机过桥、
    restore_point 跳过集、派发与取消收尾）；本层保留幂等键去重
    （同 key 返回上次结果）与 expected_version 乐观锁校验。
    """
    store.ensure_schema()
    if isinstance(cmd, dict):
        cmd = CommandRequest(**cmd)
    run = store.get_run(run_id)
    if run is None:
        raise store.NotFound(f"运行不存在: {run_id}")
    idem = cmd.idempotency_key
    if idem:
        prev = store.load_checkpoint(run_id, f"command:{idem}")
        if prev:
            return prev["payload"].get("result") or {}
    if (cmd.expected_version is not None
            and int(cmd.expected_version) != run["version"]):
        raise store.VersionConflict(
            f"版本冲突（期望 {cmd.expected_version}，当前 {run['version']}），"
            "请刷新后重试")
    from . import agent_controls
    command = cmd.command
    if command == RunCommand.pause:
        result = agent_controls.pause_run(run_id, actor, reason=cmd.reason)
    elif command == RunCommand.resume:
        result = agent_controls.resume_run(run_id, actor)
    elif command == RunCommand.cancel:
        result = agent_controls.cancel_run(run_id, actor, reason=cmd.reason)
    elif command == RunCommand.retry:
        result = agent_controls.retry_run(run_id, actor)
    else:  # pragma: no cover - RunCommand 枚举已限定
        raise store.InvalidTransition(f"未知命令: {command}")
    if idem:
        store.save_checkpoint(run_id, f"command:{idem}",
                              {"result": result, "command": command.value})
    return result


def _actor_name(actor):
    if isinstance(actor, dict):
        return actor.get("username") or actor.get("id") or ""
    return getattr(actor, "username", "") or ""


def _now_iso():
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat()


# ---------------------------------------------------------------- 恢复器
def recover_interrupted_runs() -> dict:
    """租约过期且非终态的运行恢复：running→interrupted→queued 安全重派；
    cancelling→cancelled；planning/pausing 清租约后重新派发。"""
    store.ensure_schema()
    report = {"interrupted": 0, "requeued": 0, "cancelled": 0,
              "redispatched": 0, "examined": 0}
    for run in store.list_stale_leased_runs():
        report["examined"] += 1
        run_id = run["run_id"]
        st = RunStatus(run["run_status"])
        try:
            if st == RunStatus.running:
                store.transition(run_id, RunStatus.interrupted,
                                 stop_reason="worker_lease_expired")
                report["interrupted"] += 1
                store.new_attempt(run_id)
                run2 = store.transition(run_id, RunStatus.queued,
                                        event_payload={"recovered": True})
                _dispatch_run(run2)
                report["requeued"] += 1
            elif st == RunStatus.cancelling:
                store.transition(run_id, RunStatus.cancelled,
                                 stop_reason="cancelled_after_worker_loss")
                report["cancelled"] += 1
            elif st in (RunStatus.planning, RunStatus.pausing,
                        RunStatus.queued, RunStatus.interrupted):
                store.release_lease(run_id, run["fencing_token"])
                if st == RunStatus.interrupted:
                    store.new_attempt(run_id)
                    run2 = store.transition(run_id, RunStatus.queued,
                                            event_payload={"recovered": True})
                    _dispatch_run(run2)
                    report["requeued"] += 1
                else:
                    _dispatch_run(store.get_run(run_id))
                report["redispatched"] += 1
        except Exception:
            logger.exception("运行恢复失败 run_id=%s", run_id)
    return report


# ---------------------------------------------------------------- 后台派发循环
_dispatcher_started = False
_dispatcher_lock = threading.Lock()


def _dispatcher_loop():
    import time
    last_recover = 0.0
    last_watchdog = 0.0
    while True:
        try:
            dispatch_pending()
        except Exception:
            logger.exception("dispatcher 派发轮次异常")
        now = time.monotonic()
        if now - last_recover >= 30:
            last_recover = now
            try:
                recover_interrupted_runs()
            except Exception:
                logger.exception("dispatcher 恢复轮次异常")
        # 看门狗：澄清/审批超时兜底 + 运行停滞诊断恢复（禁止无声挂起）
        if now - last_watchdog >= 10:
            last_watchdog = now
            try:
                from . import agent_watchdog
                agent_watchdog.sweep()
            except Exception:
                logger.exception("dispatcher 看门狗轮次异常")
        time.sleep(2)


def _register_resolvers_once():
    try:
        from .agent_approvals import register_default_resolvers
        register_default_resolvers()
    except Exception:
        pass


def start_dispatcher() -> dict:
    _register_resolvers_once()
    """启动后台派发循环（每 2s dispatch_pending、每 30s recover）。

    重复启动守卫；test profile 默认不启动（测试直调 dispatch_pending
    保持确定性），设 CP_AGENT_DISPATCHER=1 可强制开启。
    """
    global _dispatcher_started
    with _dispatcher_lock:
        if _dispatcher_started:
            return {"started": True, "already": True}
        try:
            import sys
            from .config import profile
            under_pytest = "pytest" in sys.modules
            if (profile() == "test" or under_pytest) \
                    and os.environ.get("CP_AGENT_DISPATCHER") != "1":
                return {"started": False,
                        "reason": "测试环境默认不启动后台派发（直调 dispatch_pending）"}
        except Exception:
            pass
        store.ensure_schema()
        threading.Thread(target=_dispatcher_loop, daemon=True,
                         name="agent-dispatcher").start()
        _dispatcher_started = True
        logger.info("agent dispatcher 已启动")
        return {"started": True}
