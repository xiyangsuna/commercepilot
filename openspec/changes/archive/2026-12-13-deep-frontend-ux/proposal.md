# Change: 前端体验深化（骨架屏/全局搜索/图表下钻/空状态引导/移动端复查）

## Why

深度优化方案第 11 节（P2 前端体验）：慢连接下各页 loading 只有通用三条骨架，
与真实布局无关、首屏感知差；跨页找一条工单/结论/热点要逐页翻；Overview
的 KPI 与类目分布不可下钻到明细；空状态多数只有一句话、没有下一步动作；
375px 移动端未系统复查，固定宽度输入框与表格存在溢出风险。

## What Changes

- 骨架屏：`ui/skeleton.tsx` 扩展页面级骨架组件（KPI 卡组、表格、图表、
  列表、整页布局骨架）；`shared.tsx` 的 `LoadingState` 增加 variant，
  全站既有 loading 态一次升级为与布局接近的骨架；Overview 首屏使用
  专属骨架（KPI 四卡 + 行动队列 + 侧栏卡）。
- 全局搜索：新增自包含 `GlobalSearch` 组件（自带触发按钮与 Ctrl/Cmd+K
  快捷键监听，props 仅需 `onNavigate`，可选 `onSelection`/`onAnalysis`）。
  组件内聚合现有接口搜索：工单（/api/support/tickets）、热点
  （/api/hotspots）、选品结论案例（/api/review/cases）、分析运行
  （/api/team/runs）、知识库 playbook（/api/knowledge/playbooks）、品牌
  （/api/brands）；物料无列表接口，按物料 ID 精确查询
  （/api/listing/materials/{id}）。键盘上下选择、回车跳转、Esc 关闭。
  App.tsx 挂载由协调者合并（本模块交付精确补丁说明，不直接改 App.tsx）。
- 图表下钻：Overview 新增「热点类目分布」柱状图（recharts，既有依赖），
  点击类目柱下钻到该类目热点明细列表（可去选品/深度分析，可清除下钻）；
  KPI 卡可点击下钻（待办→行动队列按类型筛选、待批工单→客服页、
  待审批运行→队列筛选、可行动热点→热点日报）。
- 空状态引导：新增 `ui/empty-state.tsx`（标题/说明/主次动作按钮/图标），
  `shared.tsx` 的 `EmptyState` 向后兼容地扩展 title 与动作 props；
  接入 Overview、SupportDesk、BusinessReview 等主要页面的关键空状态，
  给出下一步动作（如无待办→去选品、无工单→查看全部工单、无运行→发起运行）。
- 移动端适配复查：375px 下导航（抽屉）、卡片堆叠、表格横向滚动可用；
  修复固定宽度搜索框等明显溢出（max-w 约束、全局 overflow-x 防护、
  图表容器 min-width 归零）。

## Impact

- Affected specs: 新增 frontend-ux。
- Affected code: frontend/src/components/ui/skeleton.tsx（扩展）、
  frontend/src/components/ui/empty-state.tsx（新增）、
  frontend/src/components/GlobalSearch.tsx（新增）、
  frontend/src/components/shared.tsx（LoadingState variant / EmptyState 扩展 /
  MetricCard 可点击，均向后兼容）、
  frontend/src/components/Overview.tsx（专属骨架、类目下钻、KPI 下钻、空状态动作）、
  SupportDesk/SelectionLab/BusinessReview/HotspotBrand/AnalysisStudio 等页面
  仅做骨架 variant 与空状态动作的最小接入、frontend/src/index.css（移动端防护）。
- 不改：App.tsx / api.ts / backend 代码 / README；不改视觉主题（浅色 shadcn
  保持）；不引入新依赖（recharts、lucide-react 均为既有依赖）。
- App.tsx 合并补丁（协调者执行）：import GlobalSearch 并在 AppShell
  headerExtra 内挂载 `<GlobalSearch onNavigate={navigate} onSelection={goSelection} onAnalysis={goAnalysis} market={market} />`。
