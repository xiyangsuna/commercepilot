"""分析流水线压测脚本（v0.3 observability-eval：性能报告）。

方式：本地 FastAPI TestClient（进程内 ASGI，无网络），SHOPME_OFFLINE=1
走离线回退路径（真实源不可用→演示回退），与 CI 测试同口径。
并发打 POST /api/analysis/start，产出并发数/P50/P95/成功率/单次成本
（Rule 模式成本 0，cost_note=rule_zero），写入 docs/eval/perf-report.md。

用法：cd backend && ../.venv/bin/python scripts/perf_bench.py [--concurrency 5] [--requests 20]
亦可对真实 uvicorn 运行：--base-url http://127.0.0.1:8000（需先启动服务）。
"""
import argparse
import json
import math
import os
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
PROJECT = BACKEND.parent
sys.path.insert(0, str(BACKEND))

QUESTIONS = [
    "宠物智能喂食器现在入场晚不晚", "车载吸尘器值得做吗", "防晒喷雾卖多少钱合适",
    "露营灯哪个市场更好", "桌面加湿器有没有市场", "猫砂盆能不能做",
    "固体香薰值得做吗", "折叠椅现在入场晚不晚", "电动牙刷定价策略",
    "座椅收纳有没有市场",
]


def percentile(values, q):
    vals = sorted(values)
    if not vals:
        return None
    idx = min(len(vals) - 1, max(0, math.ceil(q * len(vals)) - 1))
    return round(vals[idx], 1)


def bench_testclient(concurrency, total):
    os.environ.setdefault("SHOPME_OFFLINE", "1")
    os.environ.setdefault("COMMERCEPILOT_DB_PATH", str(BACKEND / "data" / "perf_bench.db"))
    from fastapi.testclient import TestClient
    from app import db
    db.init_db()
    # 并发写优化：WAL 日志模式（持久化于 DB 文件，属部署调优，不改 db.py）
    c = db.conn()
    c.execute("PRAGMA journal_mode=WAL")
    c.commit()
    c.close()
    # 外网桩：B站需求源在离线压测中立即失败回退，避免网络超时污染延迟口径
    from app.sources import bilibili_demand
    def _offline_demand(keyword, limit=5):
        raise ConnectionError("perf bench offline stub")
    bilibili_demand.search_demand = _offline_demand
    from app.services.knowledge import load_seed_playbooks
    load_seed_playbooks()
    from app.main import app

    def one(i):
        q = QUESTIONS[i % len(QUESTIONS)]
        t0 = time.time()
        try:
            with TestClient(app) as c:
                r = c.post("/api/analysis/start", json={"question": q, "market": "both"})
            ok = r.status_code == 200 and r.json().get("status") == "completed"
            cost = 0.0
            if ok:
                from app.services.metrics import compute_run_metrics
                cost = compute_run_metrics("analysis", r.json()["id"])["cost_usd_per_run"]
            return {"ok": ok, "ms": (time.time() - t0) * 1000, "cost": cost,
                    "status": r.status_code}
        except Exception as e:
            return {"ok": False, "ms": (time.time() - t0) * 1000, "cost": 0.0,
                    "error": f"{type(e).__name__}: {e}"}

    with ThreadPoolExecutor(max_workers=concurrency) as ex:
        return list(ex.map(one, range(total)))


def bench_http(base_url, concurrency, total):
    import httpx

    def one(i):
        q = QUESTIONS[i % len(QUESTIONS)]
        t0 = time.time()
        try:
            r = httpx.post(f"{base_url}/api/analysis/start",
                           json={"question": q, "market": "both"}, timeout=120)
            ok = r.status_code == 200 and r.json().get("status") == "completed"
            return {"ok": ok, "ms": (time.time() - t0) * 1000, "cost": 0.0,
                    "status": r.status_code}
        except Exception as e:
            return {"ok": False, "ms": (time.time() - t0) * 1000, "cost": 0.0,
                    "error": f"{type(e).__name__}: {e}"}

    with ThreadPoolExecutor(max_workers=concurrency) as ex:
        return list(ex.map(one, range(total)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--concurrency", type=int, default=5)
    ap.add_argument("--requests", type=int, default=20)
    ap.add_argument("--base-url", default="", help="对真实 uvicorn 压测（缺省 TestClient）")
    ap.add_argument("--out", default=str(PROJECT / "docs" / "eval" / "perf-report.md"))
    args = ap.parse_args()

    t0 = time.time()
    if args.base_url:
        results = bench_http(args.base_url, args.concurrency, args.requests)
        mode = f"真实 uvicorn（{args.base_url}）"
    else:
        results = bench_testclient(args.concurrency, args.requests)
        mode = "本地 TestClient（进程内 ASGI，SHOPME_OFFLINE=1 离线回退路径，SQLite WAL，外网需求源已桩）"
    wall = time.time() - t0
    ok = [r for r in results if r["ok"]]
    lat = [r["ms"] for r in results]
    report = {
        "mode": mode, "concurrency": args.concurrency, "requests": args.requests,
        "success": len(ok), "success_rate": round(len(ok) / len(results), 4) if results else 0,
        "p50_ms": percentile(lat, 0.5), "p95_ms": percentile(lat, 0.95),
        "mean_ms": round(statistics.mean(lat), 1) if lat else None,
        "max_ms": round(max(lat), 1) if lat else None,
        "wall_s": round(wall, 2),
        "throughput_rps": round(len(results) / wall, 2) if wall else None,
        "cost_usd_per_run_avg": round(sum(r["cost"] for r in results) / len(results), 6) if results else 0,
        "cost_note": "rule_zero（Rule 执行器无模型调用成本）",
        "failures": [r for r in results if not r["ok"]][:5],
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }
    md = f"""# 性能压测报告（v0.3）

> 实测生成：`backend/scripts/perf_bench.py`。方式：{report['mode']}。
> 口径说明：离线回退路径不含真实源网络延迟；Rule 执行器单次成本为 0
> （cost_note=rule_zero）。LLM 执行器成本以 Langfuse trace 的 cost_usd 为准。

| 指标 | 实测值 |
|---|---|
| 并发数 | {report['concurrency']} |
| 总请求 | {report['requests']} |
| 成功率 | {report['success_rate']:.1%}（{report['success']}/{report['requests']}） |
| P50 延迟 | {report['p50_ms']} ms |
| P95 延迟 | {report['p95_ms']} ms |
| 平均延迟 | {report['mean_ms']} ms |
| 最大延迟 | {report['max_ms']} ms |
| 总耗时 | {report['wall_s']} s |
| 吞吐 | {report['throughput_rps']} req/s |
| 单次成本（均值） | ${report['cost_usd_per_run_avg']}（{report['cost_note']}） |
| 生成时间 | {report['generated_at']} |

## 复现

```bash
cd backend && ../.venv/bin/python scripts/perf_bench.py --concurrency 5 --requests 20
# 对真实服务：先启动 uvicorn，再加 --base-url http://127.0.0.1:8000
```

原始结果 JSON：

```json
{json.dumps(report, ensure_ascii=False, indent=2)}
```
"""
    Path(args.out).write_text(md, encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print(f"written: {args.out}")


if __name__ == "__main__":
    main()
