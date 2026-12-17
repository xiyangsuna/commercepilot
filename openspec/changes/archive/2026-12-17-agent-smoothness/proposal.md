# Change: Agent 流程丝滑度对标改造（Codex / OpenAI Agents SDK 对标）

## Why

用户 2026-12-17 11:05 实测：「整个 agent 流程跑的还是不顺畅，不丝滑，
你去深度看看 codex 怎么实现的，open AI agent sdk，去实现看看呢」。
上一轮（韧性轮）指标全绿但体感仍不顺畅，说明问题在事件管线与呈现
节奏，而非任务完成率。本轮先复现量化不顺畅（试用站真跑 4 类任务，
测首 token 延迟、事件间隔、最大静默、批量刷屏），再深度对标
openai/codex（Apache-2.0）与 OpenAI Agents SDK（MIT）的流式事件
模型与呈现机制，逐项映射改造。审计证据见
docs/agent-smoothness-audit.md，研读见 docs/research-codex-smoothness.md
与 docs/research-agents-sdk-smoothness.md，方案见
docs/agent-smoothness-plan.md。

已定位的核心根因（审计量化确认）：

- SSE 为 2 秒轮询数据库 + 整批下发（agent_runs_router._stream）：
  事件已落库仍要等下一个轮询周期（平均 +1s、最大 +2s 延迟），且
  一批事件同一帧涌入前端造成跳变刷屏。
- 规划期 Qoder 非流式单次约 60s，只有 15s 一次的 message.status
  心跳，首个有内容事件延迟过长；无 Codex 式 reasoning/item 增量。
- 长工具执行无 tool.progress 增量（仅浏览器帧事后补发），工具卡
  长时间静止。
- 前端 run 通道逐事件同步派发渲染，无帧合并；多个组件各自 1s
  定时器重渲染；事件以追加行呈现而非 Codex 式 item 原地更新。
- 结论整段一次性出现，无增量呈现。

## What Changes

- event-streaming（事件推送管线）：进程内事件总线即时推送 SSE
  （emit 后 <100ms 可见），DB 仍为真源支持 after_seq 重放；轮询
  降级为兜底对账。新增 item 生命周期事件语义：item.started /
  item.delta / item.completed（映射既有 plan/tool/message/conclusion
  事件，旧事件兼容）。长工具周期性 tool.progress（阶段+已耗时）。
  规划阶段真实里程碑事件（理解目标→模型调用→校验→修复），心跳
  间隔收紧并带阶段文案。
- item-lifecycle（条目生命周期）：计划、工具、反思、结论统一为
  item：started→delta*→completed 原地演进；重试/换路在同一 item
  内以 attempt 呈现，不新增行洪流；结论按节增量发出
  （conclusion.delta 分节，Critic 通过一节发一节，证据引用随节）。
- smooth-rendering（前端丝滑渲染）：run 事件帧合并派发（rAF 批量
  应用 reducer，一帧一次渲染）；item 原地更新渲染（工具卡
  started→progress→completed 同卡演进，含已耗时与阶段）；全局单
  时钟（共享 1s tick，消除多定时器重渲染）；自动滚动仅在用户钉
  在底部时跟随，上翻阅读不打扰；delta 文本直接增量追加（不做
  假打字机）；连接状态与静默时长可见（超过阈值显示「仍在执行」
  阶段说明而非静止）。
- smoothness-acceptance（丝滑验收）：改造前后同任务集量化对比
  （首 token 延迟、首内容事件延迟、事件间隔 p50/p95、最大静默、
  同帧事件峰值、steer 响应延迟）；全情况矩阵回归；真实 PG 全量
  测试；试用站部署实测与 v23 截图。

## Impact

- Affected specs: event-streaming（新）、item-lifecycle（新）、
  smooth-rendering（新）、smoothness-acceptance（新）；agent-runtime
  / agent-run-protocol 事件契约扩展（向后兼容，旧事件保留）。
- Affected code: backend/app/agent_events.py（事件总线+item 事件）、
  agent_runs_router.py（SSE 推送）、agent_supervisor.py（规划阶段
  事件、工具进度、结论分节）、agent_loops.py、agent_watchdog.py
  （静默阈值对齐）；frontend/src/live/client.ts（帧合并）、
  components/agent/runReducer.ts（item 原地更新）、AssistantChat /
  RunStatusLine / PlanView / 工具卡组件；docs 与 README 指标。
- 红线不变：证据硬门（source+time+hash）、写动作审批、Critic
  终审、无真实数据不下结论、两级模型、路线引擎、看门狗；增量
  呈现只呈现真实已产生的内容，不做假流式/假进度。
