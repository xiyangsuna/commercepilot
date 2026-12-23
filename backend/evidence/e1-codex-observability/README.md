# E1 观测接 Codex — 验收证据（2026-12-22）

- 规格：openspec/changes/2026-12-22-e1-codex-observability（validate --strict 通过）
- 试用栈回放：`trial_replay.py` 对试用 PG 已有 codex run 事件离线消费
  （零 credits，未真跑新任务），结果 `trial-replay.json`：
  - 观测覆盖率 90/90 = 100%（终态 codex run 全部 trace+scores 本地双写）
  - agent_evidence.data_time 6535/6535 = 100%（payload 优先、fetched_at 兜底）
  - v_run_cost：codex 90 行 / 385.09 credits；model_loop 1448 行 / 1001.97 credits
  - credits/verified = 3.9059（verified 12 个）；人民币未配置汇率不估算
  - Langfuse：not_configured，未连通（本地观测）诚实标注
  - 五指标聚合（90 run）：成功率 0.8333、幻觉率近似 0.1444、
    延迟 P50 80ms / P95 30821ms（事件间隔口径）、结构化校验失败率 0.1833、
    单次成本 4.2788 credits
  - 证据过期（>24h）6209/6535 = 95.01%（存量证据以历史数据为主，诚实呈现）
- 测试：新增 tests/codex_kernel/test_observability_adapter.py 10 例；
  SQLite 子集与真实 PG 15434 独立 schema 子集见汇报。
- 前端：生产构建通过，dist/assets grep localhost:8000 为空；
  面板视觉截图待协调者部署重启试用后端后补（数据已落库）。
