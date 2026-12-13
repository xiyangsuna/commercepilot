# observability-eval Specification

## Purpose

全链路观测与 Agent 级评估：Langfuse/本地 trace、运行五指标、黄金集门禁、压测与契约测试，保证分析结论可审计、可回归。

## Requirements

### Requirement: Langfuse 全链路观测（env 门控）
系统 SHALL 在配置 LANGFUSE_PUBLIC_KEY/SECRET_KEY/HOST 时把每次运行的
节点、工具调用、模型 token/成本/延迟、审批门事件上报 Langfuse；未配置
时写入本地 SQLite trace 存储（同 schema），前端可回放任一运行轨迹。
双执行器（Rule/SDK）都产生 trace，Rule 模式成本记 0 并标注。

#### Scenario: 无 key 本地回放
- **WHEN** 未配置 Langfuse 且完成一次深度分析
- **THEN** 本地 trace 可按运行 id 回放全部事件，含 executor/model/耗时字段

#### Scenario: 有 key 上报
- **WHEN** 配置 Langfuse 环境变量后运行
- **THEN** trace 上报 Langfuse，评估分数经 scores API 同步

### Requirement: 运行指标五项
每次运行 SHALL 产出指标：成功率、幻觉率近似（无引用断言占比）、延迟
P50/P95、单次成本、结构化输出校验失败率；前端分析现场展示，评估报告
汇总。

#### Scenario: 分析完成展示指标
- **WHEN** 深度分析完成
- **THEN** 响应含 metrics（成功/幻觉率近似/延迟/成本），前端可见

### Requirement: 四类黄金评估集与回归门禁
系统 SHALL 维护四类黄金集（热点排序、选品判定、客服、深度分析，各
≥12 条）与对抗子集；评估运行器产出命中率/Spearman/违规率/引用覆盖率/
置信度校准误差；pytest 门禁低于基线即失败。

#### Scenario: 门禁拦截回归
- **WHEN** 评估指标低于 baseline.json 基线
- **THEN** pytest 门禁失败并输出差异明细

### Requirement: 性能与契约测试
系统 SHALL 提供分析流水线压测（并发/P50/P95/单次成本，报告
docs/perf-report.md）与 FastAPI/MCP 契约测试，全部进 CI（pytest）。

#### Scenario: 压测报告产出
- **WHEN** 运行压测脚本
- **THEN** 产出含并发数、P50/P95、成功率的报告并落 docs/perf-report.md
