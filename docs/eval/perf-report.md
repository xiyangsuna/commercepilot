# 性能压测报告（v0.3）

> 实测生成：`backend/scripts/perf_bench.py`。方式：本地 TestClient（进程内 ASGI，SHOPME_OFFLINE=1 离线回退路径，SQLite WAL，外网需求源已桩）。
> 口径说明：离线回退路径不含真实源网络延迟；Rule 执行器单次成本为 0
> （cost_note=rule_zero）。LLM 执行器成本以 Langfuse trace 的 cost_usd 为准。

| 指标 | 实测值 |
|---|---|
| 并发数 | 5 |
| 总请求 | 20 |
| 成功率 | 100.0%（20/20） |
| P50 延迟 | 4143.6 ms |
| P95 延迟 | 7825.9 ms |
| 平均延迟 | 4674.4 ms |
| 最大延迟 | 9831.5 ms |
| 总耗时 | 24.37 s |
| 吞吐 | 0.82 req/s |
| 单次成本（均值） | $0.0（rule_zero（Rule 执行器无模型调用成本）） |
| 生成时间 | 2026-12-13T09:28:38.842332+00:00 |

## 复现

```bash
cd backend && ../.venv/bin/python scripts/perf_bench.py --concurrency 5 --requests 20
# 对真实服务：先启动 uvicorn，再加 --base-url http://127.0.0.1:8000
```

原始结果 JSON：

```json
{
  "mode": "本地 TestClient（进程内 ASGI，SHOPME_OFFLINE=1 离线回退路径，SQLite WAL，外网需求源已桩）",
  "concurrency": 5,
  "requests": 20,
  "success": 20,
  "success_rate": 1.0,
  "p50_ms": 4143.6,
  "p95_ms": 7825.9,
  "mean_ms": 4674.4,
  "max_ms": 9831.5,
  "wall_s": 24.37,
  "throughput_rps": 0.82,
  "cost_usd_per_run_avg": 0.0,
  "cost_note": "rule_zero（Rule 执行器无模型调用成本）",
  "failures": [],
  "generated_at": "2026-12-13T09:28:38.842332+00:00"
}
```
