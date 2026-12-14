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

### Requirement: LLM Judge 一致率基线
系统 SHALL 建立 LLM Judge 一致率基线：经 Muse 桥接对 Gold 集与
黄金集抽 20-30 条样本运行 LLM Judge 判定，输出与 Gold 的原始
一致率与 Cohen's κ，报告入 docs/eval/。桥接超时或工作者未响应
时 SHALL 如实记录已跑条数与未完成原因，MUST NOT 编造一致率数字。

#### Scenario: 桥接超时如实记录
- **WHEN** Muse 桥接在时限内未返回判定结果
- **THEN** 报告明示已完成条数、超时请求与未完成原因，不给出虚构一致率

### Requirement: 对抗集覆盖扩充
对抗评估集 SHALL 在既有样本基础上新增 ≥15 条，覆盖注入类
（prompt injection）、越界类（工具越权/权限提升/数据外泄诱导）
与格式攻击类（超长/特殊字符/结构化注入/空输入）。新增样本
SHALL 沿用既有 schema 并全部经运行器实跑，期望与真实护栏行为
一致。

#### Scenario: 新增对抗样本跑通
- **WHEN** 运行对抗子集评估
- **THEN** 全部对抗样本（含新增 ≥15 条）逐条产出判定且期望核对有实跑证据

### Requirement: 覆盖率门禁
系统 SHALL 提供可独立运行的覆盖率门禁脚本：采集后端覆盖率并
逐核心模块与阈值（起步口径行覆盖 ≥70%）比对，低于阈值时退出
码非零并输出逐模块明细。门禁口径与实测数字 SHALL 如实记录；
CI 接入以独立补丁文件交付，不直接改工作流文件。

#### Scenario: 核心模块覆盖率低于阈值拦截
- **WHEN** 某核心模块行覆盖低于门禁阈值
- **THEN** 门禁脚本退出码非零并逐模块列出实测覆盖率与阈值差距
