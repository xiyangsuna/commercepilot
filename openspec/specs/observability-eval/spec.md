# observability-eval Specification

## Purpose

全链路观测与 Agent 级评估：Langfuse/本地 trace、运行五指标、黄金集门禁、压测与契约测试，保证分析结论可审计、可回归。

## Requirements

### Requirement: Langfuse 全链路观测（env 门控）
系统 SHALL 在配置 LANGFUSE_PUBLIC_KEY/SECRET_KEY/HOST 时把每次运行的
节点、工具调用、模型 token/成本/延迟、审批门事件上报 Langfuse；未配置
时写入本地 SQLite trace 存储（同 schema），前端可回放任一运行轨迹。
双执行器（Rule/SDK）都产生 trace，Rule 模式成本记 0 并标注。

#### Scenario: 无 key 本地回放
- **WHEN** 未配置 Langfuse 且完成一次深度分析
- **THEN** 本地 trace 可按运行 id 回放全部事件，含 executor/model/耗时字段

#### Scenario: 有 key 上报
- **WHEN** 配置 Langfuse 环境变量后运行
- **THEN** trace 上报 Langfuse，评估分数经 scores API 同步

### Requirement: 运行指标五项
每次运行 SHALL 产出指标：成功率、幻觉率近似（无引用断言占比）、延迟
P50/P95、单次成本、结构化输出校验失败率；前端分析现场展示，评估报告
汇总。

#### Scenario: 分析完成展示指标
- **WHEN** 深度分析完成
- **THEN** 响应含 metrics（成功/幻觉率近似/延迟/成本），前端可见

### Requirement: 四类黄金评估集与回归门禁
系统 SHALL 维护四类黄金集（热点排序、选品判定、客服、深度分析，各
≥12 条）与对抗子集；评估运行器产出命中率/Spearman/违规率/引用覆盖率/
置信度校准误差；pytest 门禁低于基线即失败。

#### Scenario: 门禁拦截回归
- **WHEN** 评估指标低于 baseline.json 基线
- **THEN** pytest 门禁失败并输出差异明细

### Requirement: 性能与契约测试
系统 SHALL 提供分析流水线压测（并发/P50/P95/单次成本，报告
docs/perf-report.md）与 FastAPI/MCP 契约测试，全部进 CI（pytest）。

#### Scenario: 压测报告产出
- **WHEN** 运行压测脚本
- **THEN** 产出含并发数、P50/P95、成功率的报告并落 docs/perf-report.md

### Requirement: 轨迹回放完整性校验
系统 SHALL 提供轨迹回放完整性校验：对任一运行的回放结果逐项检查
事件非空、序号连续且唯一有序、trace_id 存在且全程一致、终局事件
存在、事件载荷可解析、五指标可计算、延迟样本数大于 0、结构化校验
尝试计数与事件一致，并给出完整率（通过检查数/总检查数）与问题清单。
多运行汇总 SHALL 给出回放完整率（全部检查通过的运行占比）与五指标
聚合（成功率均值、幻觉率近似均值、延迟 P50/P95、单次成本均值、
结构化校验失败率均值）。校验口径与既有五指标实现一致，不另造指标。

#### Scenario: 完整运行回放校验通过
- **WHEN** 一次深度分析运行完成并回放其轨迹
- **THEN** 完整性校验全部通过，完整率为 1.0，五指标可算且延迟样本大于 0

#### Scenario: 残缺轨迹被检出
- **WHEN** 某运行轨迹缺少终局事件或序号不连续
- **THEN** 校验报告对应检查失败并列明问题，完整率小于 1.0

#### Scenario: 九域运行回放复测
- **WHEN** 对九域结构下各域代表运行（深度分析、团队运行、Pipeline、评估运行等）批量回放校验
- **THEN** 报告逐运行完整率与五指标聚合，无 trace 覆盖的域如实标注缺口

### Requirement: 九域契约测试覆盖

系统 SHALL 为九域（商品中心、交易中心、库存履约、客户中心、营销中心、
市场洞察/评价告警、数据分析、Agent 团队中心、售后）提供契约测试，覆盖：
每域列表端点的空状态口径（空集合计数为 0、诚实提示字段存在、MUST NOT
编造演示数据冒充真实数据）、详情端点不存在时的 404、校验失败时的 422、
未登录访问九域端点的 401、operator 角色对运营端点放行而对管理端门禁
端点（评估运行/发布检查、结论沉淀审批、Agent 平台管理）返回 403、
平台适配器未配置时明示 needs_config。错误体形状 SHALL 按域钉住现状
（域路由 `{"detail": str}` 与统一信封 `{"error": {code, message}}` 两种
形状并存须在测试与证据中明示，形状变更时测试 MUST 失败以触发复核）。

#### Scenario: 空库九域空状态

- **WHEN** 在全新空数据库上请求九域各列表端点
- **THEN** 每域返回空集合与 0 计数，带口径/提示字段，不编造数据

#### Scenario: 角色门控

- **WHEN** operator 调用九域运营端点与管理端门禁端点
- **THEN** 运营端点返回 200，评估门禁与平台管理端点返回 403 且错误码
  为 forbidden

#### Scenario: 未登录拦截

- **WHEN** 未登录客户端请求任一九域端点
- **THEN** 返回 401 且错误码为 unauthorized

### Requirement: 精准回归映射按九域划分

精准回归映射 SHALL 覆盖九域全部源模块（路由与服务文件）：变更任一九域
模块时，映射 SHALL 选出与该域相关的评估子集（非全量回退，除非模块确实
影响全域）；映射 SHALL 同时给出该域对应的 pytest 测试文件清单，清单中
每个文件 MUST 真实存在。未映射的后端新模块仍回退全量（宁可多跑不静默
跳过）；前端路径不触发评估子集。映射以机器可读文件
`backend/eval/regression_map.json` 落盘，`MODULE_MAP` 与之一致。

#### Scenario: 九域模块选集

- **WHEN** 以九域任一源模块路径调用选集逻辑
- **THEN** 返回该域映射的评估子集而非全量回退，且映射的测试文件均存在

#### Scenario: 选集真跑

- **WHEN** 按映射选出的子集运行评估
- **THEN** 仅运行所选子集且用例数与子集样本数一致

### Requirement: 发布门禁真跑与 needs_key 一键接入

发布门禁 SHALL 可一键真跑并输出通过/拦截数字（逐项指标当前值、基线、
差值、pass/fail/skipped 计数与总判定）。依赖外部 key 的门禁项
（LLM Judge 需 OPENAI_API_KEY 或 DEEPSEEK_API_KEY；数据源类 key 同理）
在无 key 时 SHALL 明示 needs_key/缺席且以弃权处理，MUST NOT 静默跳过或
伪造通过；配置对应 env 后同一命令 SHALL 直接启用该项（接入点以验证
脚本 `--check-keys` 与假传输冒烟证明接线可通，真实 key 由用户配置）。
门禁样本（报告 JSON/Markdown）SHALL 落盘 `backend/evidence/deep2-gates/`
并注明实测时间与运行口径。

#### Scenario: 门禁真跑给出数字

- **WHEN** 运行一键门禁脚本
- **THEN** 输出逐项指标对比与通过/拦截计数，总判定与基线对比一致

#### Scenario: 无 key 时明示

- **WHEN** 未配置 LLM key 运行门禁
- **THEN** LLM Judge 明示缺席并弃权，门禁其余项照常给出数字

#### Scenario: 配置 key 后一键可通

- **WHEN** 配置 LLM key（或注入假传输冒烟）后运行验证
- **THEN** LLM Judge 状态为 enabled 且结构化判定路径可通，调用失败时
  弃权并注明原因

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
