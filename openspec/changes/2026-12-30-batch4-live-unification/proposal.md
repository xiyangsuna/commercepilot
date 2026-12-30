# 2026-12-30-batch4-live-unification

## Why

重构分析 §1.1「实时通道」行与内核定稿 §1.6 砍掉清单、差异清单 D4/D11 共同
定版：前端实时通道三套并存（live/、api.ts 内分析 SSE、codex-workbench/
event-stream.ts），且 Codex 前端有两份实现（codex-workbench/ 子系统与
components/agent/CodexWorkbench.tsx，后者已走 live/ 单通道并为现行维护面）。
三套通道意味着三个重连/续传/静默治理点，≤1s 首回执 / ≤2s 最大静默验收
无法在单点落地；417KB 近孤子系统 codex-workbench/ 不许两份都留。

## What Changes

1. **实时合一（D11）**：live/ 成为唯一 EventSource 创建点。
   - api.ts 的 subscribeAnalysisEvents 实现迁入 live/client.ts（分析频道），
     api.ts 改为从 live/ 再导出，调用方（AnalysisStudio）零改动。
   - live/client.ts 新增原始 Run 事件频道（subscribeRawRunEvents）：承接
     Lab 控制台所需的未归一化 Run 事件帧（seq 去重、after_seq 续传、
     stream.reset 游标校准、指数退避重连、终态关流），语义与原
     event-stream.ts 的 SseEventStream 逐项等价。
   - codex-workbench/event-stream.ts 删除。
2. **codex-workbench 前端删除并入 Lab（D11）**：frontend/src/codex-workbench/
   整目录删除；其 Run 控制台实现迁入 frontend/src/components/lab/
   （LabWorkbench 为唯一实现），管理端 AdminApp 的 Lab 与运营端既有
   codex-workbench 路由均改渲染 Lab 实现，能力不退化（线程列表、事件流
   呈现、审批卡、steer/interrupt、回放模式、延迟探针均保留；回放播放器与
   延迟探针迁 lab/replay-player.ts，PgEvent 归一化迁 lab/pg-event.ts，
   artifact-presenter 迁 components/agent/artifact-presenter.ts 并同步
   专项测试 import）。api-client.ts 中 engine:'codex' 的旧建 Run 客户端
   随目录删除一并清理（问 Agent 抽屉的 model_loop 建 Run 路径在 api.ts，
   不受影响、不许动）。
3. **D4 分析 SSE 退役（后端）**：backend/app/sse.py 的三组 SSE 端点
   （分析 trace 事件 / 全局 live 快照差分 / 深度链阶段事件）迁入
   backend/app/live_router.py 统一承载，端点路径、帧格式、seq 与
   Last-Event-ID 续传、done 帧 terminal 双义语义逐项不变；sse.py 删除，
   main.py 与既有测试的 import 随迁（断言不变）。
4. **剩余巨型文件拆分**：AssistantChat.tsx、AnalysisStudio.tsx、
   admin/AgentPlatform.tsx、admin/AdminPages.tsx、admin/AgentGovernance.tsx
   按 3b 已验证拆法（纯数据/纯函数抽 .ts、子组件抽 Parts .tsx），行为与
   口径不变，oxlint warnings 不涨。

## 不做什么

- 不改后端接口语义与 Run/SSE 语义（持久化序号、断线续传、去重为红线）。
- 不动问 Agent 抽屉的 engine=model_loop 定版与 provider 链。
- 不引新依赖、不引 react-router/全局状态库；不做 Tailwind v4（批 5）与
  react-query（批 6）。
