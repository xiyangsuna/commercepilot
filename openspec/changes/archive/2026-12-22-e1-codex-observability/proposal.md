# Change: E1 观测接 Codex — 事件离线消费、本地 trace/scores 双写、成本统一视图

## Why

设计文档 `docs/design-eval-observability-and-memory-2026-12-22.md` §1 审计
确认结构性断层：默认引擎已切 Codex，但 Codex 路径未接 Langfuse、不产
五指标、不写 scores（观测覆盖率 0%）；`agent_evidence` 缺 `data_time`
列（新鲜度审计需翻 payload）；三套成本口径（Codex credits / Harness
credits / Langfuse cost_usd）无统一视图。sang 已确认 E1+M1 两线并行
开工，本线只动 E1 边界（观测），不碰记忆（M1 线）。

## What Changes

- 新增观测适配层 `backend/app/codex_kernel/observability_adapter.py`：
  事件订阅离线消费——后台轮询线程（+面板打开时同步追赶）扫描已终态
  （含 waiting_approval）的 codex run，从事件真源 `agent_run_events`
  组装本地 trace（trace_events，span 树：根/意图计划/工具/delegate/
  证据/审批/Critic/结论，delta 事件聚合计数不逐条落 span）与 scores
  （trace_scores：成功/质量/证据/幻觉近似/延迟/成本/审批/预算），
  五指标按既有 `services/metrics.compute_metrics_from_events` 口径
  计算并落 `codex_observation_state`。不侵入 supervisor 主链路：
  supervisor 零改动；观测失败只计数留痕，绝不影响任务执行。
  幂等：同 run 重复消费按适配层标记整批替换 trace/scores，
  事件 seq 前进（waiting_approval→终态）自动重消费。
- `agent_evidence` 补 `data_time` 列（适配层 migration 幂等加列 +
  存量回填：payload.data_time 优先、fetched_at 兜底并标注口径；
  新证据由消费/追赶扫尾回填，不改证据写入主链路）。
- 成本统一视图 `v_run_cost`：Codex credits（codex_cost_ledger）+
  Harness credits（runs.budget_used_json.credits_used）+ trace
  cost_usd 三口径归一到逐 run 一行（engine/credits/cost_usd/
  tokens/证据条数/质量/终态/口径标注）；人民币估算仅在配置
  CP_CREDIT_CNY_RATE 时给出，未配置为 NULL 并明示，不编造汇率；
  token 标注路由层数值不可信（沿用成本账本口径）。
- Langfuse 适配：有 key 时终态 run 本地双写后经既有
  `observability.backfill_run` 上报 trace+scores（只上报一次）；
  无 key 时本地完整落盘，状态诚实标注「未连通（本地观测）」，
  不阻塞、不冒充已连通。真实服务端连通验收属 E2。
- 观测覆盖率指标与管理后台观测面板：`GET /api/observability/panel`
  （admin）返回覆盖率（已观测/终态 codex run）、五指标聚合、
  credits/verified、证据 data_time 覆盖与过期占比、Langfuse 状态、
  最近 run 观测明细；`POST /api/observability/consume` 手动追赶
  （审计留痕）。前端管理后台 LLM 配置页新增观测面板卡（最小呈现，
  复用现有 admin 结构，零裸 JSON）。
- 开关：CP_OBS_POLLER=0 关闭后台轮询（测试/排障）；轮询间隔
  CP_OBS_POLL_SECONDS（默认 15s）。

## Impact

- 后端：新增 codex_kernel/observability_adapter.py；observability.py
  状态口径补 connection_state 诚实标注；platform_admin_router 新增
  panel/consume 两端点；main.py 启动接线 2 行（启动轮询线程）。
  supervisor/agent_memory/knowledge 零改动；审批三档、草稿呈现
  不回退。
- 数据：agent_evidence 加列（可空、回填）、trace_scores 加 source
  列、新增 codex_observation_state 表与 v_run_cost 视图，全部幂等
  migration，SQLite/PG 双兼容。
- 验收门：试用栈真实 run 观测覆盖 100%（run 有 trace+scores 本地
  双写）、面板可见、data_time 可查、成本统一视图可查。验证优先
  复用已有 run 事件回放（零 credits），真跑至多 1 例低成本。
- 诚实缺口：Langfuse 真实连通待 key（E2）；失败归因落表（E4）、
  DeepEval 门禁（E3）不在本期。
