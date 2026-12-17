# item-lifecycle Specification

## Purpose

计划、工具调用、反思、结论统一为 Codex 式 item 生命周期：
started → delta* → completed，前端原地演进同一条目，消除追加行
洪流与跳变。

## ADDED Requirements

### Requirement: Item 生命周期事件

系统 SHALL 为计划、工具调用、反思轮次、结论发出 item 生命周期
事件：item.started（item_id、kind、标题）、item.delta（增量内容
或阶段进度）、item.completed（终态与结果摘要）。既有细粒度事件
（tool.started/tool.completed 等）保留并携带 item_id 关联。

#### Scenario: 工具卡原地演进

- **WHEN** 工具开始执行
- **THEN** 前端出现一张工具卡（started），执行中同卡更新阶段与
  已耗时（delta/progress），完成时同卡变终态（completed），
  时间线不新增行

### Requirement: 长工具进度增量

预计或实际执行超过 3s 的工具调用 SHALL 周期性发出 tool.progress
（至少每 3s：阶段、已耗时、可得的真实子进度如已取条数/帧数）；
不得编造百分比进度，无真实子进度时只报阶段与已耗时。

#### Scenario: 选品分析长工具

- **WHEN** selection.analyze 执行超过 3s
- **THEN** 工具卡每 ≤3s 更新一次阶段/已耗时，用户可见其在推进

### Requirement: 规划阶段里程碑与计划增量

规划 SHALL 发出真实里程碑事件：理解目标（上下文组装完成）→
模型规划中（调用发出）→ 校验计划（响应收到）→ 修复计划（如
发生）→ 计划就绪（plan.created）。计划步骤 SHALL 以增量方式
呈现：校验通过的步骤逐条以 item.delta 追加到计划条目（或等价
的 plan.step_added），不等整份计划渲染才出现第一步。

#### Scenario: 首步快速可见

- **WHEN** 规划完成校验
- **THEN** 第一步在计划条目中立即可见，后续步骤增量追加，
  首个有内容事件（非心跳）延迟显著低于整份计划一次性渲染

### Requirement: 结论分节增量

结论 SHALL 按节增量发出（conclusion.delta）：每节含标题、正文、
证据引用；Critic 终审通过一节发一节；被 Critic 拦截的节以
critic.revision 明示修正后重发。全部节发完后 conclusion.emitted
收尾（带 verdict 与 evidence_ids 全集）。

#### Scenario: 结论逐节出现

- **WHEN** 结论含 3 节且 Critic 逐节通过
- **THEN** 前端逐节增量渲染结论正文，每节带证据引用，
  不等全部节就绪才整段出现

### Requirement: 重试与换路原地呈现

工具重试、路线切换 SHALL 在同一 item 内以 attempt 增量呈现
（attempt 序号、失败原因、替代路线名），不以独立行洪流刷屏；
route.* 事件保留供审计与管理端使用。

#### Scenario: 换源重试

- **WHEN** 主数据源失败触发换源路线
- **THEN** 工具卡原地显示「第 2 次尝试·换公开抽取源」，
  时间线不新增多行
