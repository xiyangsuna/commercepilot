# 2026-12-30-frontend-workbench-loop-entries

## Why
前端导航按功能平铺（选品/物料/客服/热点/复盘等 21 个导航项），产品真正的核心对象——
真实店铺最小闭环（草稿登记 → 逐项审批 → 使用登记 → D+7/D+14 回填）——只有一个深链页
（ApprovalsQueue），没有一级入口；登录后也没有一屏能同时看到「待我处理多少、
真实样本进度多少、回填是否到期」的工作台首页。结果是系统功能完整度持续上升，
而真实样本长期为 0：最该被天天打开的页面不在导航的第一层。

本提案为已实施的前端重构阶段 A 补立规格（分支 refactor/frontend-phase-a，
提交 3943542），把新增的两个一级入口的口径写成可验收场景，后续阶段 B/C 另行提案。

## What Changes
- 导航定义自 App.tsx 抽出为 frontend/src/shells/navigation.ts（RouteKey、ROUTE_KEYS、
  parseHashRoute、buildNavGroups），App.tsx 以再导出保持原有类型 import 方零改动；
  原 21 个导航项的 key/label/icon/badge/顺序逐项比对完全一致。
- 新增一级导航组「工作台」，含三项：工作台首页、待我处理、真实闭环。
- 新增工作台首页 frontend/src/components/WorkbenchHome.tsx：待我处理数与售后待处理数
  由 App 以与导航角标完全同源的计数传入；真实样本进度、回填率、跳过数、严重逃逸数
  与 D+7/D+14 到期提醒走既有接口 api.realStoreDashboard()，不新增后端接口。
- 新增真实闭环一级页 frontend/src/components/LoopCenter.tsx（只读）：数据走既有
  api.realStoreDashboard / realStoreTasks，与管理后台真实闭环看板同源；
  登记/审批/使用/回填等写操作仍在管理端完成，本页不新增任何写路径。
- 接口未接通（管理端接口对运营端无权限/离线）时明示空状态与未接通原因，
  不展示模拟数字；观察窗未开始（无 T0）时显示引导文案。
- 不做：不改登录后默认落点（仍为 Codex 工作台，属外部行为变更，另行确认）；
  LoopRoundsView 本体不动（它是自主循环单次运行的轮次视图，由 AnalysisStudio
  以 LoopRunData 挂载，没有独立页面的数据入口，不强行提级）；
  沿用 frontend/src/api.ts 与 types.ts，不另建请求或身份体系。

## Impact
- frontend: src/App.tsx（748 → 576 行）、src/shells/navigation.ts（新增）、
  src/components/WorkbenchHome.tsx（新增）、src/components/LoopCenter.tsx（新增）。
- backend: 无改动，无新接口。
- 验证（2026-12-30，分支 refactor/frontend-phase-a）：npm ci 成功（250 包）；
  npm run build 通过（tsc -b 类型校验 + vite build，9.99s，dist 136 文件约 3.8MB）；
  npm run lint 0 errors（warnings 227 条，main 基线 226 条，净增 1 条为
  LoopCenter 的 react(set-state-in-effect)，与代码库既有同类模式一致，见 tasks）；
  npm run test:login-errors 3/3、npm run test:artifact-presenter 4/4 全过。
