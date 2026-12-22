# Tasks: codex-kernel-p1d-frontend

## 1. 映射层与事件流

- [x] 1.1 item-to-parts.ts：PG 事件 → 视图模型（§1.3 类型表全覆盖，未知 type 容错）
- [x] 1.2 event-stream.ts：SSE + seq 游标断线重连补齐；回放播放器（真实时间戳倍速）
- [x] 1.3 replay-fixtures/：P0 录制事件转换生成（selection/chat/support 三例）
- [x] 1.4 api-client.ts：P1a 接口薄适配（发问/steer/interrupt/审批决定/事件流）

## 2. 组件（研究 7.1 清单 P0+P1）

- [x] 2.1 ThreadList 域分组 + Thread/Composer + Reasoning 双通道折叠
- [x] 2.2 ToolCard 具名 renderer + DelegateCard 嵌套 + PlanPanel + HeartbeatStatus
- [x] 2.3 ApprovalCard 三档 + ModelSelector + ArtifactDrawer + 上下文环 + steer 队列卡
- [x] 2.4 快捷键与深浅主题；友好错误文案（不抛原始异常）

## 3. 集成与验收

- [x] 3.1 独立路由 #codex-workbench 注册（App.tsx 只加分发，旧工作台零改动）
- [x] 3.2 全流程实测：回放 + 本地 mock SSE（steer/interrupt/断线补齐/审批决定）
- [x] 3.3 截图 5–6 张 Playwright 真实渲染逐张目检（v26-codex-workbench）
- [x] 3.4 构建 grep dist/assets 无 localhost:8000；旧工作台冒烟；试用栈部署验证
- [x] 3.5 逐元素对照表全勾落证据（frontend/evidence/codex-workbench-p1d/）

## 4. P1a 接口对齐与真实联调（2026-12-21）

- [x] 4.1 api-client.ts 对齐 P1a 实际接口（/api/codex/* + SSE 复用 /api/agent/runs/{id}/events）
- [x] 4.2 event-stream.ts 帧适配（occurred_at→offset、payload 归一化、approval.required 去重、stream.reset、终态关流）
- [x] 4.3 item-to-parts/CodexWorkbench 映射小修（elicitation 卡渲染、草稿审批状态以 approvals 为准、用户消息去重、结论兜底）
- [x] 4.4 真实联调 4 例（闲聊+steer+重连 / 客服拒绝 / 客服中断 / 客服批准+抽屉），证据 frontend/evidence/codex-workbench-p1d/live-*
- [x] 4.5 构建 grep 无 localhost:8000；试用栈部署（Caddy 读 dist）；旧工作台默认引擎冒烟
- [x] 4.6 真实联调截图 live-01..06 逐张目检（docs/screenshots/v26-codex-workbench/）
