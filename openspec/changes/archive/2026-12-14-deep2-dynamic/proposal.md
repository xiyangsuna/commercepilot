# Change: 第二轮深度优化 R 线 — 前端页面动态优化（数据活/交互活/视觉活）

## Why

页面数据靠手动刷新、KPI 数字跳变、列表增删无过渡、Agent 运行与待批准计数不能实时感知。已有单分析 SSE 与 GET 缓存先行，需要全局实时层让关键数据自动更新且不拖慢首屏。

## What Changes

- 后端 sse.py 扩展全局实时流 GET /api/live/events：轮询真实数据源做快照差分，事件含 snapshot、approvals.count_changed、tasks.changed、agent.progress、loop.round、alerts.changed、hotspots.changed；断线 Last-Event-ID 续传语义以快照重发兜底。
- 前端 live/ 实时层：单例 SSE 客户端（指数退避重连、中文连接状态）、事件合并节流（rAF/100ms 窗口）、订阅 hook、增量列表合并工具（新行标记）。
- AnimatedNumber 组件（rAF 滚动、reduced-motion 直达），接入 KpiCard 与 TeamStatusBar 主要数字。
- 动态增强：LoopRoundsView 轮次进度与证据条增长动画、AgentGraph 节点点亮流转、TeamStatusBar 呼吸状态点、列表新行高亮入场、计数角标跳动、图表过渡（CSS transition on transform/opacity 与 Recharts 动画时长）、拖拽排序（ApprovalsQueue 待批准队列本地持久化顺序）、筛选防抖渐变（HotspotList）。
- 性能护栏：动画仅 transform/opacity、SSE 合并渲染、缓存先行不变；性能复测对比。
- 验收：Playwright 连拍帧序列落 backend/evidence/deep2-dynamic/，移动端 375px 巡检。

## Impact

- Affected specs: dynamic-live-ui（新）
- Affected code: backend/app/sse.py、backend/tests/test_sse_dynamic.py、frontend/src/live/、frontend/src/components/AnimatedNumber.tsx、App.tsx/AppShell 接线、LoopRoundsView/AgentGraph/TeamStatusBar/KpiCard/ApprovalsQueue/HotspotList、frontend/src/index.css、backend/evidence/deep2-dynamic/
- 约束：8000 不重启（8001 临时实例验证）；构建无 localhost:8000；api.ts 缓存逻辑不回退（仅新增订阅接口）；零异常外抛；prefers-reduced-motion；不推送。
