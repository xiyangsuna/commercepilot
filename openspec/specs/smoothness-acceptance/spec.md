# smoothness-acceptance Specification

## Purpose

丝滑度以量化指标验收：同一任务集改造前后对比（首内容、传输延迟、最大静默、进度覆盖、结论分节），并以全流程完整性为最高标准——故障注入下每任务终态必达且最大静默有界，指标达标才算完成。

## Requirements

### Requirement: 量化对比验收

系统 SHALL 以审计任务集（选品/客服/复盘/长任务 ≥4）在改造前
后各真跑一轮，产出对比表：首事件延迟、首内容事件延迟、事件
间隔 p50/p95、最大可见静默、同帧事件峰值、steer/中断响应
延迟、总时长。证据落 backend/evidence/agent-smoothness/。

#### Scenario: 指标达标

- **WHEN** 改造后验收运行完成
- **THEN** 首内容事件延迟较基线下降 ≥50%（规划期里程碑事件
  计入内容事件口径须明示）、事件产生→SSE 可见 p95 ≤200ms、
  最大可见静默 ≤6s、同帧渲染合并生效（渲染次数 ≤ 事件数/5），
  对比表逐项标注达标/未达标与原因

### Requirement: 回归不破

全情况矩阵（agent-ux 21 项）与障碍集（agent-resilience 20 项）
SHALL 回归通过；真实 PG 全量测试 0 failed；证据硬门、写审批、
Critic 终审、路线引擎、看门狗行为不变。

#### Scenario: 矩阵回归

- **WHEN** 验收阶段运行既有 harness
- **THEN** 21 矩阵与 20 障碍集结果与上一轮一致（全过），
  全量 pytest 0 failed

### Requirement: 试用站实测与截图

改造 SHALL 部署试用站并真跑端到端流式演示（选品任务全程），
截图落 docs/screenshots/v23-smoothness/（规划里程碑、工具进度、
结论分节、中断反馈、长等待状态行），前端构建 grep dist/assets
无 localhost:8000。

#### Scenario: 演示可复现

- **WHEN** 在试用站提交选品任务
- **THEN** 全程事件连续呈现：里程碑→计划增量→工具进度→
  结论分节，无 >6s 静默，截图逐项对应

### Requirement: 全流程完整性（中间不能断）

任何真实任务 SHALL 从受理到终态一口气跑完：每个断点（LLM 挂死、
工具抛错/慢、DB 写冲突、进程重启、SSE 断开、前端刷新、澄清/审批
等待、步间悬挂、模型流断开、路线穷尽）SHALL 有自动恢复或有界
推进（重试/换路/看门狗重派发/断点续跑/有界收尾），恢复过程
SHALL 以事件可见（重试次数、所换路线、恢复诊断），禁止静默
悬挂。断点清单见 docs/agent-smoothness-plan.md §5（B1–B12）。

#### Scenario: 故障注入终态必达

- **WHEN** 注入故障（工具抛错、LLM 超时阻塞、慢工具、run 人为
  停滞、SSE 断开重连、前端刷新重连）后运行任务
- **THEN** 每个任务最终到达终态（completed 或有界结论+行动卡），
  全程事件间隔 ≤20s 必有可见事件，恢复动作在事件流中可见

#### Scenario: 进程重启恢复

- **WHEN** 后端在 run 执行中途重启
- **THEN** 重启后非终态 run 被标记恢复中并重派发（checkpoint
  续跑，已完成步不重跑），用户可见恢复事件，任务最终到达终态
