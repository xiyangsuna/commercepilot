"""异步任务队列与背压（v0.3，书 Ch6 异步与事件驱动）。

asyncio Queue + 并发上限（env ANALYSIS_CONCURRENCY，默认 3）；
队列满（env ANALYSIS_QUEUE_MAX，默认 20）抛 QueueFullError（429 语义）；
任务状态可查（queued/running/completed/failed）。
"""
import asyncio
import os
import time
import uuid
from datetime import datetime, timezone


def _now():
    return datetime.now(timezone.utc).isoformat()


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
                rec["error"] = f"{type(e).__name__}: {e}"
                rec["status"] = "failed"
            finally:
                self._running_now -= 1
                rec["finished_at"] = _now()
                q.task_done()

    def status(self, task_id: str):
        rec = self.tasks.get(task_id)
        if not rec:
            return None
        return {k: rec[k] for k in ("task_id", "status", "error", "meta",
                                     "submitted_at", "started_at", "finished_at")}

    def result(self, task_id: str):
        rec = self.tasks.get(task_id)
        return rec.get("result") if rec else None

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
        return {"concurrency": self.concurrency, "max_size": self.max_size,
                "queued": q.qsize() if q else 0, "running": self._running_now,
                "max_concurrent_observed": self.max_concurrent_observed,
                "tasks": len(self.tasks),
                "completed": sum(1 for t in self.tasks.values() if t["status"] == "completed"),
                "failed": sum(1 for t in self.tasks.values() if t["status"] == "failed")}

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
