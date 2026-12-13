# multi-judge-eval Specification

## Purpose

多路 Judge 评估体系：规则/Trace/LLM/Gold 校准一致率、Badcase 归因、精准回归与 A/B 对比，让评估结论可信可解释。

## Requirements

### Requirement: 多路 Judge 与 Gold 一致率
评估 SHALL 组合规则 Judge、Trace Judge、LLM Judge（有 key 时，缺席
明示）与人工 Gold 校准集（≥12 条），输出各 Judge 与 Gold 的一致率。

#### Scenario: 一致率报告
- **WHEN** 运行评估
- **THEN** 报告含每路 Judge 的一致率与分歧样本数

### Requirement: Badcase 自动归因
失败用例 SHALL 自动归因分类（模型错误/Prompt 问题/检索供给错误/工具
故障/Judge 误判），归因结果回流评估集并产出归因报告样本。

#### Scenario: 归因分类
- **WHEN** 评估出现失败用例
- **THEN** 每条失败带归因类别与依据，报告汇总类别分布

### Requirement: 精准回归与发布门禁
系统 SHALL 支持按变更模块选跑评估子集（精准回归），发布检查脚本对比
基线，低于门槛拦截并给差异明细。

#### Scenario: 发布拦截
- **WHEN** 新提示词/模型评估低于基线门槛
- **THEN** 发布检查失败并输出逐项差异

### Requirement: AI 用例生成与 flaky 管理
失败轨迹 SHALL 自动生成候选评估用例进入人工审核队列；flaky 用例自动
隔离、重试并报告，不静默吞。

#### Scenario: 候选用例入队
- **WHEN** 运行产生失败轨迹
- **THEN** 生成候选用例（去重打标）出现在审核队列 API
