# dynamic-live-ui Specification

## Purpose

前端实时动态层：后端全局 SSE 流（GET /api/live/events）以真实数据源快照差分推送待批准计数、任务状态、Agent 运行进度、循环轮次、经营告警与热点流变化，前端单例客户端合并节流后驱动页面无刷新更新；KPI 数字滚动、列表增量高亮、角标跳动、图表平滑过渡、拖拽排序与筛选防抖构成交互动态，循环轮次与 Agent 协作流水线可视化点亮流转；全部动画仅用 transform/opacity 并尊重 prefers-reduced-motion，断线指数退避重连且中文状态明示，缓存先行首屏不回退。

## Requirements

### Requirement: Global live event stream
The system SHALL provide GET /api/live/events streaming real-data snapshot-diff events (approvals, tasks, agent progress, loop rounds, alerts, hotspots) with heartbeat and reconnect support.

#### Scenario: counts change
- **WHEN** a pending approval count changes in the database
- **THEN** subscribers receive approvals.count_changed with the new counts without page refresh

### Requirement: Reconnect with friendly status
The frontend SHALL auto-reconnect with backoff and show Chinese status text (e.g. 实时连接已断开，正在重连…) without exposing raw errors.

#### Scenario: connection drops
- **WHEN** the SSE connection drops
- **THEN** the UI shows the reconnecting status and recovers automatically when the server returns

### Requirement: Animated numbers and transitions
KPI values SHALL animate via AnimatedNumber, new list rows SHALL highlight on entry, and charts SHALL transition smoothly, all respecting prefers-reduced-motion.

#### Scenario: KPI changes
- **WHEN** a KPI value changes
- **THEN** the displayed number scrolls to the new value instead of jumping, unless reduced motion is preferred

### Requirement: Drag reorder persisted
At least one queue SHALL support drag reorder persisted locally.

#### Scenario: reorder approvals
- **WHEN** the user drags an approval item to a new position
- **THEN** the order persists across reloads via localStorage

### Requirement: Performance guardrails
Live updates SHALL NOT regress first paint: cache-first rendering stays, animations use transform/opacity only, and SSE updates are merged/throttled before render.

#### Scenario: repeat open
- **WHEN** the user reopens the app with cached data
- **THEN** cached content renders immediately while live updates stream in afterwards
