# resilience-governance Specification

## Purpose

管理端治理路线策略与绕路决策，运营端可见路线切换。

## ADDED Requirements

### Requirement: 路线策略配置

管理端 SHALL 可配置路线预算、数据源优先级与工具路由权重，配
置落库带版本历史，变更影响后续运行。

#### Scenario: 调整数据源优先级生效

- **WHEN** 管理员调整数据源优先级并保存
- **THEN** 后续运行按新优先级尝试路线且审计可查配置版本

### Requirement: 绕路决策审计

每次路线切换 SHALL 在管理端审计可见：from/to/reason/收益评估/
结果；指标卡含绕路成功率、工具命中率、参数一次成功率、平均路
线数。

#### Scenario: 审计可查

- **WHEN** 发生路线切换
- **THEN** 管理端审计列表出现该决策条目

### Requirement: 运营端路线条目

运营端执行流 SHALL 以人话条目呈现路线切换（无原始参数串），与
工具卡同级可展开详情。

#### Scenario: 执行流可见切换

- **WHEN** 路线切换发生
- **THEN** 运营端执行流出现人话路线条目

### Requirement: 治理边界

管理端 SHALL 仅治理配置与审计，不直接执行业务写动作。

#### Scenario: 管理端无业务执行入口

- **WHEN** 管理员查看韧性面板
- **THEN** 仅见配置与审计，无业务写动作执行按钮
