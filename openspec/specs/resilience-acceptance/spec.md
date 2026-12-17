# resilience-acceptance Specification

## Purpose

以障碍任务集验证单路阻断下 Agent 能自动绕路完成或有界收尾，并以绕路成功率、任务完成率、用户触点与事件覆盖率等指标量化韧性，同时回归上一轮丝滑度矩阵确保不退化。

## Requirements

### Requirement: 障碍任务集

验收 SHALL 含 ≥10 个故意单路阻断的任务：数据源不可用、工具报
错、查询无结果、模型超时、证据冲突、组合阻断。每任务期望为绕
路完成或有界收尾，0 中断、0 无声放弃（终态明确且事件流无长
空洞）。

#### Scenario: 工具报错绕路

- **WHEN** 首选工具注入故障
- **THEN** Agent 切换替代工具或路线完成取证，事件流记录切换

#### Scenario: 模型超时恢复

- **WHEN** 模型调用超时
- **THEN** 系统重试或降级路线继续，不无声挂起

### Requirement: 韧性指标

验收 SHALL 报告绕路成功率、平均尝试路线数、任务完成率、用户触
点数与路线切换事件覆盖率，证据落
backend/evidence/agent-resilience/。

#### Scenario: 指标汇总

- **WHEN** 障碍任务集跑完
- **THEN** obstacle-matrix.json 含逐任务结果与汇总指标

### Requirement: 上一轮回归

上一轮 10 问题与 21 项全情况矩阵 SHALL 复跑且不退化（0 卡死、
触点口径不变）。

#### Scenario: 指标汇总

- **WHEN** 障碍任务集跑完
- **THEN** obstacle-matrix.json 含逐任务结果与汇总指标

#### Scenario: 回归不退化

- **WHEN** 复跑上一轮矩阵
- **THEN** 21 项全过且 10 问题 0 卡死
