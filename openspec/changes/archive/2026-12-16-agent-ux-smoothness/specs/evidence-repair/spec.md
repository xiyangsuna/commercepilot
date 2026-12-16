# evidence-repair Specification

## Purpose

证据不足处置协议：结论证据不足时先诊断缺口成因并自动修复（扩查、
换源、记忆/默认填充），修复不了才给用户行动卡；拒绝出结论是最后
手段且必须附缺失清单、已尝试修复与下一步入口。证据硬门不变：无
真实证据不下断言，网页抽取数据标注待核验。

## ADDED Requirements

### Requirement: 缺口诊断
证据不足时系统 SHALL 发 evidence.gap_diagnosed，逐项给出缺口类型
（源未连接/查询太窄/抽取失败/成本缺失/真缺）、成因与修复计划，
并声明最大修复轮次。

#### Scenario: 无数据品类诊断
- **WHEN** 选品目标品类在已连接数据源中无带价样本
- **THEN** gap_diagnosed 指出 candidate_no_data 缺口与扩查/换源修复计划

### Requirement: 自动修复
可修复缺口 SHALL 自动执行修复动作（evidence.repair_attempted）：
查询太窄自动扩查、抽取失败换源补查、成本缺失以商家记忆或默认参
数填充并明示来源；修复成功发 evidence.repaired 并继续出结论。

#### Scenario: 成本缺失填充
- **WHEN** 选品缺进价/毛利率参数
- **THEN** 系统以记忆中的成本参数或标注「默认·待确认」的默认值填充，结论中明示来源

### Requirement: 行动卡与有界结论
真缺或用户侧缺口（源未连接、需登录/密钥）SHALL 发 evidence.
action_required 行动卡（缺什么、为什么、入口路径、一键填充字段）；
能基于已有证据给出的部分 SHALL 给有界结论，不得死胡同拒绝。

#### Scenario: 源未连接给行动卡
- **WHEN** 目标数据需未连接的平台数据源
- **THEN** 运行以有界结论收尾并附行动卡指向连接入口，已修复尝试可查
