# thinking-optimization Specification

## Purpose

提升规划质量、反思深度与多跳推理能力，并以真实任务集量化。

## ADDED Requirements

### Requirement: 规划质量

规划 SHALL 控制分解粒度与任务复杂度匹配、校验步骤依赖顺序、识
别无依赖步骤的并行机会，并自检计划覆盖用户目标的每个子问题。

#### Scenario: 跨域任务规划覆盖自检

- **WHEN** 用户提出跨域组合任务
- **THEN** 计划覆盖每个子问题且无依赖步骤标记可并行

### Requirement: 结构化反思

步末反思 SHALL 输出结构化结果：缺失证据种类、建议补充路线、当
前置信度（0-1 带依据）；新证据与前步结论冲突时 SHALL 触发修正
事件并调整后续计划。

#### Scenario: 证据冲突触发纠错

- **WHEN** 新证据与前步结论冲突
- **THEN** 反思发出纠错事件，受影响结论被修正或降置信

### Requirement: 多跳证据链

后续步骤计划 SHALL 显式引用前步证据 id 形成证据链，结论引用覆
盖率保持硬门标准。

#### Scenario: 跨域证据链拼接

- **WHEN** 后步依赖前步结论
- **THEN** 后步计划引用前步证据 id 且结论可追溯

### Requirement: 假设验证与推翻

自动填充的 assumed 假设 SHALL 登记管理；后续证据验证或推翻假
设时 SHALL 发事件，推翻时重规划受影响步骤。

#### Scenario: 假设被推翻重规划

- **WHEN** 新证据推翻既有假设
- **THEN** 系统明示推翻并重规划受影响步骤，不静默沿用旧假设

### Requirement: 思考指标可测

规划一次通过率与反思纠错率 SHALL 以真实任务集测量并落证据文
件，含优化前后对比。

#### Scenario: 指标落证据

- **WHEN** 思考优化验收运行
- **THEN** thinking-metrics.json 含规划一次通过率与反思纠错率的前后对比
