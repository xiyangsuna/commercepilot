# tool-routing Specification

## Purpose

提升工具选择准确率、参数一次成功率与取证效率，并量化测量。

## ADDED Requirements

### Requirement: 工具选择路由

工具选择 SHALL 结合语义匹配（工具描述/能力标签）与历史成功率
加权；选择理由可审计，冷启动有先验权重。

#### Scenario: 同能力多工具择优

- **WHEN** 多个工具可满足同一证据需求
- **THEN** 系统按语义匹配与历史成功率选择并记录理由

### Requirement: 参数质量

参数 SHALL 经 schema 前置校验；商家记忆中的参数 SHALL 可复用
并明示来源；校验失败 SHALL 回喂修复重试（有上限）。

#### Scenario: 参数失败修复重试

- **WHEN** 参数校验失败
- **THEN** 系统修复参数并重试，修复过程事件可见

### Requirement: 并行取证

同一步内无依赖工具调用 SHALL 可并发执行，事件顺序确定且单飞
去重。

#### Scenario: 并发取证

- **WHEN** 同一步两个工具无依赖
- **THEN** 两者并发执行且事件保序

### Requirement: 结果压缩

长工具结果 SHALL 摘要进上下文并保留关键字段与证据引用（来源/
时间/哈希不丢），原文落库可回查。

#### Scenario: 长结果压缩

- **WHEN** 工具返回长结果
- **THEN** 上下文含摘要与关键字段，原文可回查

### Requirement: 动态预算

工具调用预算 SHALL 按步骤证据缺口动态分配，预算事件可见；写工
具审批不变。

#### Scenario: 缺口大步骤预算更多

- **WHEN** 某步骤证据缺口大
- **THEN** 该步获得更高工具调用预算且事件可见

### Requirement: 工具指标可测

工具选择命中率、参数一次成功率、平均调用数/任务 SHALL 以真实
任务集测量并落证据文件，含优化前后对比。

#### Scenario: 指标落证据

- **WHEN** 工具优化验收运行
- **THEN** tool-metrics.json 含命中率、参数一次成功率与平均调用数的前后对比
