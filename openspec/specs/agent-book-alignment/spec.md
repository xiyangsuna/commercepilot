# agent-book-alignment Specification

## Purpose

对照 ai-agent-book 十章的能力对齐：上下文工程、案例记忆、SSE 事件流、RAG 质量与 Harness 文档。

## Requirements

### Requirement: 上下文工程显式化
每 Agent 上下文组装 SHALL 显式分层（静态前缀利于 KV Cache、证据压缩
策略、上下文预算与截断、注入防御），评估集含长上下文用例证明结论
质量不崩。

#### Scenario: 长证据池用例
- **WHEN** 证据池超过预算
- **THEN** 压缩后结论引用覆盖率不低于基线

### Requirement: 案例记忆检索
分析历史 SHALL 沉淀案例记忆，后续分析检索引用先例（实测案例命中）。

#### Scenario: 先例引用
- **WHEN** 新分析与历史案例相似
- **THEN** 报告引用先例案例 id

### Requirement: SSE 事件流
分析进度 SHALL 经 SSE 推送前端（轨迹事件实时），断线可重连续看；
轮询兼容保留。

#### Scenario: 实时进度
- **WHEN** 分析运行中
- **THEN** 前端经 SSE 逐条收到轨迹事件

### Requirement: Harness 与工具规范文档
系统 SHALL 提供 harness 设计文档（状态管理/工具注册/执行器边界/运行
生命周期）与工具设计规范（感知/执行/协作分类、描述质量、按需加载），
docs/agent-book-mapping.md 逐章回填实现位置与验证证据。

#### Scenario: 映射回填
- **WHEN** v0.3 完成
- **THEN** 映射文档每章含实现文件与测试/报告证据链接

### Requirement: RAG 检索质量
知识检索 SHALL 多路检索+重排序+Query Rewrite，实测 Recall@k 与引用
精确率并进评估报告。

#### Scenario: 检索指标
- **WHEN** 运行检索评估
- **THEN** 报告给出 Recall@5 与引用精确率数字
