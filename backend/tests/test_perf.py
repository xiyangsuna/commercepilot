"""v0.3 性能测试（轻量）：并发 5 个分析请求成功率与 P95 宽松断言。

真压测见 backend/scripts/perf_bench.py → docs/eval/perf-report.md。
离线口径：SHOPME_OFFLINE=1（conftest）+ B站需求源桩 + SQLite WAL。
"""
import math
import time
from concurrent.futures import ThreadPoolExecutor

QUESTIONS = ["宠物智能喂食器现在入场晚不晚", "车载吸尘器值得做吗", "防晒喷雾卖多少钱合适",
             "露营灯哪个市场更好", "桌面加湿器有没有市场"]


def _p95(values):
    vals = sorted(values)
    return vals[min(len(vals) - 1, max(0, math.ceil(0.95 * len(vals)) - 1))]


def test_concurrent_analysis_success_and_p95(client, monkeypatch):
    from app import db
    c = db.conn()
    c.execute("PRAGMA journal_mode=WAL")
    c.commit()
    c.close()
    from app.sources import bilibili_demand
    monkeypatch.setattr(bilibili_demand, "search_demand",
                        lambda keyword, limit=5: (_ for _ in ()).throw(ConnectionError("offline stub")))

    def one(i):
        t0 = time.time()
        r = client.post("/api/analysis/start",
                        json={"question": QUESTIONS[i % len(QUESTIONS)], "market": "both"})
        body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        # 产品口径：软等超时返回 202 + poll_url，后台继续执行；并发压测
        # 按端到端完成计（轮询至终态），不把 202 误判为失败
        deadline = t0 + 180
        poll_url = body.get("poll_url") or f"/api/jobs/{body.get('task_id')}"
        while r.status_code == 202 and time.time() < deadline:
            time.sleep(0.2)
            body = client.get(poll_url).json()
            if body.get("status") == "completed":
                result = body.get("result") or {}
                body = {**result, "status": "completed"}
                break
            if body.get("status") in ("failed", "interrupted"):
                break
        ok = body.get("status") == "completed"
        return ok, (time.time() - t0) * 1000

    with ThreadPoolExecutor(max_workers=5) as ex:
        results = list(ex.map(one, range(5)))
    success_rate = sum(1 for ok, _ in results if ok) / len(results)
    assert success_rate == 1.0, f"并发分析成功率 {success_rate}（期望 1.0）"
    p95 = _p95([ms for _, ms in results])
    assert p95 < 60000, f"P95 {p95:.0f}ms 超过宽松上限 60000ms（真压测见 docs/eval/perf-report.md）"
