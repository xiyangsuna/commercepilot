# observability-eval Specification Delta (E1)

## ADDED Requirements

### Requirement: Codex 事件离线消费观测（不侵入主链路）

系统 SHALL 以事件订阅离线消费方式观测 Codex 默认路径：后台轮询
（可关 CP_OBS_POLLER=0）与面板追赶扫描已终态（含 waiting_approval）
的 codex run，从事件真源 agent_run_events 组装本地 trace 与 scores
双写。supervisor 主链路 SHALL 零侵入；观测失败 SHALL 只计数留痕，
MUST NOT 影响任务执行与终态。同一 run 重复消费 SHALL 幂等（适配层
标记整批替换，不重复累积 trace/scores）；run 事件 seq 前进后
SHALL 自动重消费刷新。

#### Scenario: 终态 codex run 被观测双写

- **WHEN** 一个 codex run 到达终态且观测消费运行
- **THEN** 本地 trace_events 含该 run 的根 span 与计划/工具/证据/
  审批/Critic/结论 span，trace_scores 含成功/质量/证据/成本等分数，
  回放完整性校验可通过

#### Scenario: 观测失败不影响任务

- **WHEN** 观测消费对某 run 抛错
- **THEN** 错误被计数并记录在观测状态中，run 终态与结论不受影响，
  后续 run 继续被消费

### Requirement: Codex run 五指标与观测覆盖率

每个被观测的 codex run SHALL 产出五指标（成功率、幻觉率近似、
延迟 P50/P95、单次成本 credits、结构化校验失败率，沿用既有
compute_metrics_from_events 口径）并落观测状态表。系统 SHALL 提供
观测覆盖率指标 = 已观测终态 codex run / 全部终态 codex run，
目标 100%，口径与分母在面板明示。

#### Scenario: 覆盖率可查

- **WHEN** 管理员打开观测面板
- **THEN** 覆盖率分子/分母/百分比可见，未观测 run 计数明示，
  五指标聚合与 credits/verified 可见

### Requirement: agent_evidence data_time 列

agent_evidence SHALL 具备 data_time 列（证据数据时间，与 MCP 硬门
provenance 三字段对齐）。存量行 SHALL 回填（payload.data_time
优先，fetched_at 兜底并可区分口径）；新证据 SHALL 由观测消费/
追赶扫尾回填。面板 SHALL 展示 data_time 覆盖率与过期证据占比，
支持新鲜度审计直接查列、不用翻 payload。

#### Scenario: 新鲜度审计查列

- **WHEN** 按 data_time 查询证据新鲜度
- **THEN** 列可直接过滤排序，过期占比可算，缺失行计数明示

### Requirement: 成本统一视图 v_run_cost

系统 SHALL 提供 v_run_cost 视图逐 run 归一三套成本口径：Codex
credits、Harness credits、trace cost_usd，并带 engine、token 分项、
证据条数、结果质量、终态与口径标注。人民币估算 SHALL 仅在配置
CP_CREDIT_CNY_RATE 时给出，未配置 SHALL 为 NULL 并明示未配置，
MUST NOT 编造汇率；token 数值 SHALL 标注路由层口径不可信。

#### Scenario: 统一成本查询

- **WHEN** 查询 v_run_cost 中某 codex run 与某 harness run
- **THEN** 两行同 schema 可比 credits，口径标注齐全，
  credits/verified 可由视图聚合

### Requirement: Langfuse 适配诚实标注

配置 Langfuse key 时，终态 codex run SHALL 在本地双写后上报
Langfuse trace+scores（同一 run 只上报一次，失败计数不阻塞）；
未配置 key 时 SHALL 本地完整落盘且状态诚实标注「未连通（本地
观测）」，MUST NOT 冒充已连通，MUST NOT 阻塞运行。

#### Scenario: 无 key 本地观测

- **WHEN** 未配置 Langfuse 且 codex run 终态
- **THEN** 本地 trace+scores 完整，面板 Langfuse 状态为未连通
  （本地观测），运行不受影响

### Requirement: 管理后台观测面板

管理后台 SHALL 提供观测面板数据接口（admin-only）与最小前端呈现：
覆盖率、五指标聚合、credits/verified、证据新鲜度、Langfuse 状态、
最近 run 观测明细（质量/credits/证据/trace 与 scores 是否齐备）。
呈现 SHALL 面向普通用户友好，MUST NOT 出现裸 JSON 字符串。

#### Scenario: 面板可见真实数据

- **WHEN** 管理员打开管理后台观测面板
- **THEN** 上述指标以真实落库数据呈现，无数据时诚实空状态，
  不编造演示数字
