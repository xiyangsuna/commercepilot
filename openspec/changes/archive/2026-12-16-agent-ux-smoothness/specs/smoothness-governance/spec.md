# smoothness-governance Specification

## Purpose

丝滑度治理指标协议：管理端运行治理聚合看门狗恢复、停滞报错、澄
清自动填充与证据修复成功率，让「卡死/无声等待」成为可观测、可回
归的指标；全部数字来自运行事件真实聚合，无数据时诚实空态。

## ADDED Requirements

### Requirement: 丝滑度指标聚合
管理端门禁指标 SHALL 包含 smoothness 聚合：watchdog 触发/恢复次
数、停滞报错运行数（failed 且 stop_reason 含 stall/watchdog）、
input.auto_filled 次数、evidence 修复成功率（repaired/diagnosed），
并给出统计口径说明（basis）。

#### Scenario: 管理端查看丝滑度
- **WHEN** 管理员打开评测与发布门禁页
- **THEN** 可见看门狗恢复、自动填充、证据修复成功率与人工触点卡片，数字与事件聚合一致

### Requirement: 诚实空态
agent_run_events 不存在或无相关事件时 SHALL 返回 available=false
或零计数并明示，不得编造指标。

#### Scenario: 无事件空态
- **WHEN** 尚无任何运行事件
- **THEN** 指标显示暂无样本而非伪造数值
