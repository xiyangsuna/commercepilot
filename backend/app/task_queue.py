"""异步任务队列与背压（v0.3，书 Ch6 异步与事件驱动）。

asyncio Queue + 并发上限（env ANALYSIS_CONCURRENCY，默认 3）；
队列满（env ANALYSIS_QUEUE_MAX，默认 20）抛 QueueFullError（429 语义）；
任务状态可查（queued/running/completed/failed）。

企业级底座：任务状态全程落库（tasks 表），进程重启后未完成任务由
recover_interrupted() 标记 interrupted 明示可重跑；状态查询内存无
记录时回落数据库，结果重启后仍可查。

借用 Arq+Redis：配置 REDIS_URL 且可达时，命名任务经 Arq 持久化队列
执行（Redis 同时做结果缓存）；未配置/不可达时回落本模块的 DB 持久化
进程内队列，接口（submit_named/status/result）不变。
"""
import asyncio
import os
import time
import uuid
from datetime import datetime, timezone

from . import db, redis_util
from .logging_config import get_logger

logger = get_logger("commercepilot.task_queue")

# 命名任务注册表：Arq 模式按名入队，兜底模式本地执行同一函数
TASK_FUNCTIONS = {}


def register_task_function(name, fn):
    TASK_FUNCTIONS[name] = fn
    return fn


def arq_enabled() -> bool:
    return bool(redis_util.redis_url()) and redis_util.redis_available()


def _now():
    return datetime.now(timezone.utc).isoformat()


def public_task_error(exc: Exception) -> str:
    """对外任务错误：保留业务中文文案，隐藏原始异常类名与堆栈细节。"""
    message = str(getattr(exc, "public_message", "") or "").strip()
    if message:
        return message[:300]
    message = str(exc).strip()
    if message and any("\u4e00" <= ch <= "\u9fff" for ch in message):
        return message[:300]
    return "任务执行失败，请稍后重试；如持续出现，请联系管理员。"


class QueueFullError(Exception):
    """队列满：调用方应返回 HTTP 429 并明示。"""
    status_code = 429

    def __init__(self, queue_max):
        super().__init__(f"分析队列已满（上限 {queue_max}），请稍后重试")
        self.queue_max = queue_max


def concurrency_limit() -> int:
    try:
        return max(1, int(os.environ.get("ANALYSIS_CONCURRENCY", "3")))
    except ValueError:
        return 3


def queue_max_size() -> int:
    try:
        return max(1, int(os.environ.get("ANALYSIS_QUEUE_MAX", "20")))
    except ValueError:
        return 20


class AnalysisTaskQueue:
    def __init__(self, concurrency=None, max_size=None):
        self.concurrency = concurrency or concurrency_limit()
        self.max_size = max_size or queue_max_size()
        self._queue = None
        self._workers = []
        self.tasks = {}          # task_id -> {status, result, error, ...}
        self.max_concurrent_observed = 0
        self._running_now = 0

    def _ensure_queue(self):
        if self._queue is None:
            self._queue = asyncio.Queue(maxsize=self.max_size)
        return self._queue

    async def submit(self, coro_fn, task_id: str = None, meta: dict = None) -> str:
        """提交任务。coro_fn: 无参 async callable 或同步 callable（线程执行）。
        队列满抛 QueueFullError（429 语义）。"""
        q = self._ensure_queue()
        tid = task_id or f"task-{uuid.uuid4().hex[:10]}"
        if q.full():
            raise QueueFullError(self.max_size)
        self.tasks[tid] = {"task_id": tid, "status": "queued", "result": None,
                           "error": None, "meta": meta or {},
                           "submitted_at": _now(), "started_at": None,
                           "finished_at": None}
        try:
            db.save_task(tid, (meta or {}).get("kind", "analysis"), "queued",
                         meta or {}, self.tasks[tid]["submitted_at"])
        except Exception:
            logger.exception("任务落库失败 task_id=%s", tid)
        q.put_nowait((tid, coro_fn))
        self._ensure_workers()
        return tid

    def _ensure_workers(self):
        alive = [w for w in self._workers if not w.done()]
        self._workers = alive
        while len(self._workers) < self.concurrency:
            self._workers.append(asyncio.create_task(self._worker()))

    async def _worker(self):
        q = self._ensure_queue()
        while True:
            tid, coro_fn = await q.get()
            rec = self.tasks[tid]
            rec["status"] = "running"
            rec["started_at"] = _now()
            try:
                db.update_task(tid, status="running", started_at=rec["started_at"])
            except Exception:
                logger.exception("任务状态落库失败 task_id=%s", tid)
            self._running_now += 1
            self.max_concurrent_observed = max(self.max_concurrent_observed, self._running_now)
            try:
                if asyncio.iscoroutinefunction(coro_fn):
                    result = await coro_fn()
                else:
                    result = await asyncio.to_thread(coro_fn)
                    if asyncio.iscoroutine(result):
                        result = await result
                rec["result"] = result
                rec["status"] = "completed"
            except Exception as e:
                logger.exception("任务执行失败 task_id=%s", tid)
                rec["error"] = public_task_error(e)
                rec["status"] = "failed"
            finally:
                self._running_now -= 1
                rec["finished_at"] = _now()
                try:
                    db.update_task(tid, status=rec["status"], result=rec.get("result"),
                                   error=rec.get("error"),
                                   finished_at=rec["finished_at"])
                except Exception:
                    logger.exception("任务结果落库失败 task_id=%s", tid)
                q.task_done()

    def status(self, task_id: str):
        # DB 为状态真源（Arq worker 在另一线程更新 DB，内存缓存会陈旧）
        try:
            row = db.get_task(task_id)
        except Exception:
            row = None
        if row:
            return {"task_id": row["task_id"], "status": row["status"],
                    "error": row["error"], "meta": row["meta"],
                    "submitted_at": row["submitted_at"],
                    "started_at": row["started_at"],
                    "finished_at": row["finished_at"],
                    "persisted": True,
                    "recovered": row["status"] == "interrupted"}
        rec = self.tasks.get(task_id)
        if not rec:
            return None
        out = {k: rec[k] for k in ("task_id", "status", "error", "meta",
                                     "submitted_at", "started_at", "finished_at")}
        out["persisted"] = False
        return out

    def result(self, task_id: str):
        rec = self.tasks.get(task_id)
        if rec and rec.get("result") is not None:
            return rec.get("result")
        cached = redis_util.cache_get(f"task-result:{task_id}")
        if cached is not None:
            return cached
        try:
            row = db.get_task(task_id)
        except Exception:
            row = None
        return row.get("result") if row else None

    async def submit_named(self, name: str, args: tuple = (), task_id: str = None,
                           meta: dict = None) -> str:
        """命名任务入队：Arq 可用走 Redis 持久化队列，否则本地 DB 队列执行。"""
        tid = task_id or f"task-{uuid.uuid4().hex[:10]}"
        meta = dict(meta or {})
        meta.setdefault("kind", name)
        if arq_enabled():
            pool = await get_arq_pool()
            queued = await pool.queued_jobs()
            if len(queued) >= self.max_size:
                raise QueueFullError(self.max_size)
            try:
                db.save_task(tid, name, "queued", meta, _now())
            except Exception:
                logger.exception("任务落库失败 task_id=%s", tid)
            await pool.enqueue_job(name, *args, _job_id=tid)
            self.tasks[tid] = {"task_id": tid, "status": "queued", "result": None,
                               "error": None, "meta": meta, "submitted_at": _now(),
                               "started_at": None, "finished_at": None}
            logger.info("Arq 入队 task_id=%s name=%s", tid, name)
            return tid
        fn = TASK_FUNCTIONS.get(name)
        if fn is None:
            raise ValueError(f"未注册的命名任务: {name}")
        return await self.submit(lambda: fn(None, *args), task_id=tid, meta=meta)

    async def wait(self, task_id: str, timeout: float = 30.0):
        t0 = time.time()
        while time.time() - t0 < timeout:
            rec = self.tasks.get(task_id)
            if rec and rec["status"] in ("completed", "failed"):
                return rec
            await asyncio.sleep(0.02)
        return self.tasks.get(task_id)

    def stats(self):
        q = self._queue
        persisted = {}
        try:
            for st in ("queued", "running", "completed", "failed", "interrupted"):
                persisted[st] = len(db.list_tasks(status=st, limit=1000))
        except Exception:
            persisted = {}
        return {"concurrency": self.concurrency, "max_size": self.max_size,
                "queued": q.qsize() if q else 0, "running": self._running_now,
                "max_concurrent_observed": self.max_concurrent_observed,
                "tasks": len(self.tasks),
                "completed": sum(1 for t in self.tasks.values() if t["status"] == "completed"),
                "failed": sum(1 for t in self.tasks.values() if t["status"] == "failed"),
                "persisted": persisted}

    async def shutdown(self):
        for w in self._workers:
            w.cancel()
        self._workers = []


_QUEUE = None


def get_queue() -> AnalysisTaskQueue:
    global _QUEUE
    if _QUEUE is None:
        _QUEUE = AnalysisTaskQueue()
    return _QUEUE


def reset_queue():
    global _QUEUE
    _QUEUE = None


def recover_interrupted() -> dict:
    """重启恢复：未完成任务与分析占位行标记 interrupted（明示可重跑）。

    Arq 模式下 Redis 中排队任务重启后仍会被 worker 执行，故只标记
    running（worker 中断）任务；兜底模式 queued 任务随进程丢失一并标记。
    """
    if arq_enabled():
        n_tasks, n_analyses = db.mark_interrupted_tasks(_now(), statuses=("running",))
    else:
        n_tasks, n_analyses = db.mark_interrupted_tasks(_now())
    if n_tasks or n_analyses:
        logger.warning("重启恢复：%d 个任务、%d 个分析标记 interrupted",
                       n_tasks, n_analyses)
    return {"interrupted_tasks": n_tasks, "interrupted_analyses": n_analyses}


# ---- Arq worker（Redis 可用时启用，守护线程运行） ----
_arq_pool = None
_arq_worker_started = False


async def get_arq_pool():
    global _arq_pool
    if _arq_pool is None:
        from arq import create_pool
        from arq.connections import RedisSettings
        _arq_pool = await create_pool(RedisSettings.from_dsn(redis_util.redis_url()))
    return _arq_pool


def _arq_wrap(name, fn):
    async def _run(ctx, *args):
        tid = ctx.get("job_id")
        try:
            db.update_task(tid, status="running", started_at=_now())
        except Exception:
            logger.exception("Arq 任务状态落库失败 task_id=%s", tid)
        try:
            result = fn(ctx, *args)
            if asyncio.iscoroutine(result):
                result = await result
        except Exception as e:
            logger.exception("Arq 任务执行失败 task_id=%s", tid)
            try:
                db.update_task(tid, status="failed",
                               error=public_task_error(e), finished_at=_now())
            except Exception:
                logger.exception("Arq 任务失败状态落库失败 task_id=%s", tid)
            raise
        try:
            db.update_task(tid, status="completed", result=result, finished_at=_now())
        except Exception:
            logger.exception("Arq 任务结果落库失败 task_id=%s", tid)
        redis_util.cache_set(f"task-result:{tid}", result, ttl_s=86400)
        return result
    _run.__name__ = name
    return _run


def start_arq_worker() -> dict:
    """启动 Arq worker（守护线程）。Redis 不可用时返回未启动（走 DB 兜底）。"""
    global _arq_worker_started
    if _arq_worker_started:
        return {"started": True, "already": True}
    if not arq_enabled():
        return {"started": False, "reason": "REDIS_URL 未配置或 Redis 不可达，走 DB 兜底队列"}
    from arq import Worker, func as arq_func
    from arq.connections import RedisSettings
    import threading
    functions = [arq_func(_arq_wrap(name, fn), name=name)
                 for name, fn in TASK_FUNCTIONS.items()]
    def run_worker():
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            worker = Worker(functions=functions,
                            redis_settings=RedisSettings.from_dsn(redis_util.redis_url()),
                            max_jobs=concurrency_limit(), max_tries=1,
                            handle_signals=False)
            worker.run()
        finally:
            loop.close()

    threading.Thread(target=run_worker, daemon=True, name="arq-worker").start()
    _arq_worker_started = True
    logger.info("Arq worker 已启动 functions=%s", list(TASK_FUNCTIONS))
    return {"started": True, "functions": list(TASK_FUNCTIONS)}
