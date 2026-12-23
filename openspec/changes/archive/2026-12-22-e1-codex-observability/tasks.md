# Tasks

- [x] 1.1 observability_adapter.py：E1 schema migration（agent_evidence.data_time 加列+回填、trace_scores.source、codex_observation_state、v_run_cost 视图，SQLite/PG 双兼容幂等）
- [x] 1.2 适配层消费：consume_run（事件→trace span 树+scores+五指标，幂等替换）/ consume_pending（终态扫描追赶）/ 后台轮询线程（CP_OBS_POLLER 开关，失败计数不阻塞）
- [x] 1.3 Langfuse 适配：有 key 终态上报一次（backfill_run 复用），无 key 本地落盘+未连通诚实标注；observability.status 补 connection_state
- [x] 1.4 面板数据接口：GET /api/observability/panel + POST /api/observability/consume（admin-only，审计）；main.py 启动接线
- [x] 1.5 前端观测面板卡（AdminPages LLM 配置页 + api.ts，零裸 JSON，生产构建 grep localhost:8000 为空）
- [x] 2.1 测试 test_codex_observability.py：消费双写/幂等/五指标/data_time 回填/v_run_cost/覆盖率/无 key 标注/观测失败隔离/面板接口
- [x] 2.2 相关子集回归（observability/langfuse/codex_kernel/admin）SQLite + 真实 PG 15434 独立库
- [x] 3.1 试用栈已有 run 事件回放验证覆盖率 100%（零 credits 优先，真跑至多 1 例低成本并报 credits）
- [x] 3.2 面板可见验证（接口实测 + 前端构建）；证据落 backend/evidence/e1-codex-observability/
