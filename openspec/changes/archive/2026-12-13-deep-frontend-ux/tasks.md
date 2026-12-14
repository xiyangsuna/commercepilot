# Tasks

- [x] 1.1 ui/skeleton.tsx 扩展：SkeletonText/KpiSkeleton/TableSkeleton/ChartSkeleton/ListSkeleton/PageSkeleton
- [x] 1.2 ui/empty-state.tsx 新增 EmptyState（标题/说明/主次动作/图标），shared.tsx EmptyState 向后兼容扩展
- [x] 1.3 shared.tsx LoadingState 增加 variant（page/kpi/table/chart/list/cards），MetricCard 增加可选 onClick 下钻
- [x] 2.1 GlobalSearch.tsx：自包含触发按钮 + Ctrl/Cmd+K + 聚合现有接口 + 键盘导航 + onNavigate 跳转
- [x] 3.1 Overview：专属首屏骨架；热点类目分布柱状图点击下钻到类目明细；KPI 卡下钻；空状态动作按钮
- [x] 3.2 图表懒加载：OverviewCharts.tsx 独立组件 + React.lazy/Suspense 骨架占位，Overview chunk 不再静态 import charts 分包；二次打开 KPI 可见时间实测入证据
- [x] 4.1 各页最小接入：SupportDesk/SelectionLab/BusinessReview/HotspotBrand/AnalysisStudio 的 loading variant 与关键空状态动作
- [x] 5.1 移动端复查：index.css 防护 + 固定宽度修复；375px 实测（Playwright）溢出修复记录入证据
- [x] 6.1 npm run build（VITE_API_BASE=）通过；证据写入 backend/evidence/deep-frontend-ux/；openspec archive
