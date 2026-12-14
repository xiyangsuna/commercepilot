# Change: 第二轮深度优化 C 线 — 九域接口延迟测量与慢接口优化

## Why

试用要求重复打开毫秒级、首开只受隧道下限。上一轮只测了分析并发，未逐接口测九域页面数据延迟，也未对慢接口做根因优化。本变更在独立端口 8001 + 临时 DB 上逐个测量九域主要 GET 接口冷/热延迟，对中位 >200ms 的接口定位根因并在服务层优化（缓存/查询合并），并复跑并发 5/10 压测与上一轮对比。

## What Changes

- 测量：8001 临时实例逐接口冷/热各 ≥5 次，中位与 p95，出延迟表（证据 backend/evidence/deep2-perf/）。
- 优化：慢接口根因分析（N+1、重复聚合、无缓存等），服务层缓存/查询合并，目标热请求 <50ms 量级；main.py 仅缓存相关段落且逐行说明。
- 压测：并发 5/10 两档跑核心接口，成功率/p95 报告，与上一轮（并发 5 成功率 100%）对比。
- 测试：backend/tests/test_perf.py 及 test_perf_*.py 覆盖缓存命中/失效与延迟断言。

## Impact

- Affected specs: trial-performance
- Affected code: backend/app/services/ 性能相关、main.py 缓存段落、backend/tests/test_perf*.py
- 约束：试用 8000 不重启、不压测；全部测量在 8001 临时实例；数字只写实测并注明条件；不推送。
