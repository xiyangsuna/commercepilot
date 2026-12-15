import asyncio
import pytest
from app.task_queue import AnalysisTaskQueue, QueueFullError


def test_queue_concurrency_and_status():
    async def main():
        q = AnalysisTaskQueue(concurrency=2, max_size=10)
        async def job(n):
            await asyncio.sleep(0.05)
            return n * 2
        ids = []
        for i in range(4):
            ids.append(await q.submit(lambda i=i: job(i)))
        results = []
        for tid in ids:
            rec = await q.wait(tid, timeout=5)
            results.append(rec["result"])
        assert sorted(results) == [0, 2, 4, 6]
        assert q.max_concurrent_observed <= 2
        assert q.status(ids[0])["status"] == "completed"
        await q.shutdown()
    asyncio.run(main())


def test_queue_full_429():
    async def main():
        q = AnalysisTaskQueue(concurrency=1, max_size=2)
        gate = asyncio.Event()
        async def blocker():
            await gate.wait()
            return 1
        await q.submit(blocker)          # running
        await asyncio.sleep(0.05)
        await q.submit(blocker)          # queued 1
        await q.submit(blocker)          # queued 2 (full)
        with pytest.raises(QueueFullError) as ei:
            await q.submit(blocker)
        assert ei.value.status_code == 429
        gate.set()
        await asyncio.sleep(0.1)
        await q.shutdown()
    asyncio.run(main())


def test_async_analysis_end_to_end(client):
    from app.analysis_async import submit_analysis, analysis_status
    from app.task_queue import get_queue, reset_queue
    reset_queue()
    async def main():
        out = await submit_analysis("宠物用品能做吗", "both")
        assert out["status"] == "queued"
        rec = await get_queue().wait(out["analysis_id"], timeout=30)
        assert rec["status"] == "completed"
        st = analysis_status(out["analysis_id"])
        assert st["result_ready"] is True and st["status"] == "completed"
        await get_queue().shutdown()
    asyncio.run(main())
    reset_queue()


def test_arq_worker_owns_its_event_loop(monkeypatch):
    import arq
    import threading
    from app import task_queue

    finished = threading.Event()
    seen = {}

    class Worker:
        def __init__(self, **kwargs):
            seen["loop"] = asyncio.get_event_loop()
            seen["thread"] = threading.current_thread()

        def run(self):
            async def job():
                return "completed"
            seen["result"] = seen["loop"].run_until_complete(job())
            finished.set()

    monkeypatch.setattr(arq, "Worker", Worker)
    monkeypatch.setattr(task_queue, "_arq_worker_started", False)
    monkeypatch.setattr(task_queue, "arq_enabled", lambda: True)
    monkeypatch.setattr(task_queue.redis_util, "redis_url", lambda: "redis://localhost:6379/0")

    async def main():
        main_loop = asyncio.get_running_loop()
        assert task_queue.start_arq_worker()["started"] is True
        assert finished.wait(timeout=5)
        seen["thread"].join(timeout=5)
        assert seen["loop"] is not main_loop
        assert seen["loop"].is_closed()
        assert seen["result"] == "completed"

    asyncio.run(main())
