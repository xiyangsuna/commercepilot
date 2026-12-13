# agent-team Specification (delta)

## ADDED Requirements

### Requirement: Critic 质疑 Agent
团队 SHALL 新增 Critic Agent（团队共 9 个 Agent：Supervisor、Scout、
Trend、Brand、Selector、Support、Reporter、Critic、以及 Pipeline
中的 Listing/Launch 专家）。Critic SHALL 专职挑结论毛病：证据不足、
口径不一致、幸存者偏差、价格带误读、样本偏差；输出结构化质疑并
触发补查或进入报告反方证据。Critic MUST NOT 直接改写专家结论。

#### Scenario: Critic 质疑价格带误读
- **WHEN** Selector 以 1688 工厂价当终端价计算毛利
- **THEN** Critic 提出口径不一致质疑并要求利润复核标注口径

### Requirement: 调查计划调度
Supervisor 在深度分析模式 SHALL 先产调查计划再调度 Scout 取证，
并依据 Critic 质疑决定补查或合成；计划与调度决策 SHALL 写入
推理轨迹。

#### Scenario: 计划驱动取证
- **WHEN** 调查计划要求价格带样本 ≥20
- **THEN** Scout 取证任务包含多平台商品搜索且轨迹记录该决策
