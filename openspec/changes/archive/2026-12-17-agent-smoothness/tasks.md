# Tasks: Agent 流程丝滑度对标改造

勾选只认代码+测试证据。

## 1. 研读与审计

- [x] 1.1 Codex 深度研读报告（docs/research-codex-smoothness.md）
- [x] 1.2 OpenAI Agents SDK 深度研读报告（docs/research-agents-sdk-smoothness.md）
- [x] 1.3 试用站 4 任务实测审计（docs/agent-smoothness-audit.md + evidence 量化基线）
- [x] 1.4 对标映射与改造方案（docs/agent-smoothness-plan.md），阶段汇报父代理

## 2. 后端：事件管线

- [x] 2.1 进程内事件总线（emit 即时推送，DB 真源+重放不变，轮询降级对账）
- [x] 2.2 SSE 心跳收紧（≤5s）与长等待状态事件（阶段+已耗时，≤5s 间隔）
- [x] 2.3 item 生命周期事件（item.started/delta/completed + 既有事件带 item_id）
- [x] 2.4 规划里程碑事件与计划步骤增量（plan.step_added）
- [x] 2.5 长工具 tool.progress 周期增量（阶段/已耗时/真实子进度）
- [x] 2.6 结论分节增量（conclusion.delta，Critic 逐节放行）
- [x] 2.7 重试/换路 attempt 原地事件（item 内 attempt 增量）
- [x] 2.8 后端单元/集成测试（总线推送延迟、重放连续性、事件契约）

## 3. 前端：丝滑渲染

- [x] 3.1 run 通道帧合并派发（rAF 批量应用，保序去重不变）
- [x] 3.2 item 原地更新渲染（工具卡/计划/结论同卡演进，终态 memo）
- [x] 3.3 单时钟源（消除多组件 1s 定时器）与静默阶段文案
- [x] 3.4 滚动纪律（钉底跟随/上翻不打扰/回到底部入口/滚动锚定）
- [x] 3.5 中断/steer 乐观反馈（300ms 内可见）与终态保留
- [x] 3.6 RUN_EVENT_TYPES 白名单登记新事件；前端构建无 localhost:8000

## 4. 验收

- [x] 4.1 改造后同任务集真跑量化对比（evidence/agent-smoothness 对比表）
- [x] 4.2 全情况矩阵 21 + 障碍集 20 回归
- [x] 4.3 真实 PG 全量测试（分片 --timeout=180 -n 2）0 failed
- [x] 4.4 OpenSpec validate --all --strict 通过并归档
- [x] 4.5 试用站部署实测 + v23 截图（docs/screenshots/v23-smoothness/）
- [x] 4.6 文档同步（README、borrow-list、dev-challenges、interview 数字）
- [x] 4.7 全流程完整性故障注入测试（test_agent_full_flow_integrity：工具抛错/LLM 超时/慢工具/停滞恢复/终态必达/静默≤20s）
- [x] 4.8 断点加固逐项验证（B1–B12：LLM 硬超时、emit 耗尽降级、启动恢复扫描、重试可见、前端静默对账）
