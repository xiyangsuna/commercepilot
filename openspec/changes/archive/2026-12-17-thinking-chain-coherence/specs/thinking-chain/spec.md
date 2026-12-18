# thinking-chain Specification

## Purpose

思考链从任务开始到完成回执一条线连贯可见：推理摘要流式呈现、
计划状态聚合更新、修订原因人话化、中途推理带结构化证据引用、
反思与终局同口径；任务丝滑到达终态，指标不回退。

## ADDED Requirements

### Requirement: 流式推理摘要

模型层支持流式时系统 SHALL 下发 reasoning.delta 事件（item_id
关联轮次，completed 落权威全文）；非流式模型下 plan.phase 里程
碑 SHALL 细化为带内容的阶段摘要（由确定性运行状态生成，如已读
证据数/当前比对对象），不得编造推理内容。前端推理区 SHALL 双区
渲染（稳定前缀锁定、尾部可变），增量不引起已呈现文本跳变。

#### Scenario: 非流式规划期有内容摘要

- **WHEN** 规划模型调用超过 10s 未返回
- **THEN** 前端每 ≤5s 收到带真实状态内容的阶段摘要（阶段+已读
  证据/待比对项），而非空白等待

#### Scenario: 流式推理增量落权威

- **WHEN** 模型流式返回推理文本
- **THEN** reasoning.delta 增量上屏，轮次结束时 completed 载荷
  为权威全文且与增量拼接一致

### Requirement: 计划聚合更新事件

系统 SHALL 在每次计划或步骤状态变更时下发 plan.updated 聚合事
件，载荷为完整步骤状态表（step_id/title/status）与
plan_version；前端计划卡 SHALL 只消费该通道原地更新。plan.
revised SHALL 登记进事件契约（EVENT_CONTRACT_ALL）并保证字段集
plan_version/added_steps/rerun_steps/reason/human_summary。

#### Scenario: 步骤状态变更原地更新

- **WHEN** 某计划步从 pending 变为 running 再到 degraded
- **THEN** 前端经 plan.updated 收到完整状态表，计划卡原地更新该
  步状态，不新增事件行洪流

#### Scenario: 契约完整性

- **WHEN** 运行事件契约一致性测试
- **THEN** plan.revised/plan.updated/reasoning.delta 均在契约表
  与前端注册表中，无未登记事件被吞

### Requirement: 计划修订原因人话化

计划修订 SHALL 附 human_summary，说清「因为缺什么所以改什么」
（如「成本假设被新证据推翻，研究步重跑」）；修订原因 SHALL 与
触发修订的缺口/证据可追溯对应，前端在计划卡内同步呈现。

#### Scenario: 修订原因可读

- **WHEN** 计划因新证据推翻假设而修订
- **THEN** plan.revised.human_summary 以人话说明推翻点与重跑步，
  用户无需读 diff 字段即可理解

### Requirement: 中途推理结构化证据引用

plan.round 与 reflection.round SHALL 携带 based_on_evidence_ids
与 tool_result_refs（tool_call_id→evidence_ids 映射）；下一轮
rationale SHALL 引用上轮工具产出（规则路径确定性拼接；LLM 路径
prompt 要求引用 evidence id 并校验引用存在性，引用不存在时降级
为无引用表述并记录）。前端 SHALL 在推理行内渲染证据角标，点开
即证据卡。

#### Scenario: 反思引用证据

- **WHEN** 步末反思判定证据不足
- **THEN** reflection.round.based_on_evidence_ids 列明判定所依
  证据，note 三段文案与引用对应

#### Scenario: 引用校验

- **WHEN** LLM rationale 引用了不存在的 evidence id
- **THEN** 该引用被校验拦截并降级表述，事件记录校验结果，不呈
  现虚假引用

### Requirement: 反思与终局统一口径

步末反思与终局判定 SHALL 共用同一充分性函数（证据种类+独立来
源数+闭环专属项）；反思 sufficient=False 时 note SHALL 必含
「缺 X，因为 Y，所以查 Z」三段，missing_detail SHALL 包含终局
会查的全部缺项；补查判定修复成功后 SHALL NOT 被异口径复检推
翻，补查文案与实际走向一致。

#### Scenario: 反思说缺带价终局同口径

- **WHEN** 步末反思判定缺带价样本并走换数据源路线
- **THEN** 终局缺口清单逐项对应同一缺项，不出现「反思说够、终
  局说不够」

### Requirement: 工具失败呈现联动

工具卡 SHALL 按 error_kind 渲染可行动状态（如「已自动换路线」
「改参重试中」），与 route.* 事件联动呈现；失败回喂的结构化分
类（error_kind/retryable/suggested_action/fallback_tools）SHALL
在思考链中可见，任务不因单工具失败断档。

#### Scenario: 工具失败换路线可见

- **WHEN** 工具因 needs_config 失败并触发换源路线
- **THEN** 工具卡显示失败分类与「已换数据源重试」，路线事件与工
  具卡同屏连贯呈现

### Requirement: 丝滑度不回退

本包改造后 24 任务复跑 SHALL 满足：首内容中位 ≤0.3s、最大静默
中位 ≤4.5s、>10s 静默 0 次、终态必达 24/24、思考链断裂不高于
审计后水平（21/24 零断裂）；故障注入 24 项 SHALL 全过（终态必
达+最大静默 ≤20s 硬验收）。

#### Scenario: 复跑指标达标

- **WHEN** 24 任务集在改造后真跑
- **THEN** 丝滑度四项指标全部达标且思考链断裂任务数 ≤3
