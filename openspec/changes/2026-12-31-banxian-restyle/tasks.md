# 全站换肤任务（2026-12-31 范围变更后重列；试点步 1–8 已完成于上一轮，本轮执行 11 起）

## 试点（已完成，tokens 地基保留）
- [x] 1. `frontend/src/index.css`：:root 34 项换值 + 新增 token（渐变/状态边色/重点卡影/阴影 lg-xl/圆角 scale/字号）+ @theme 引用 + 硬编码 6 处收口。
- [x] 2. `ui/button.tsx`：主按钮渐变实底、新增 dashed 变体。
- [x] 3. `ui/badge.tsx` + `ui/alert.tsx`：8 行状态色迁 token；badge 基础圆角 rounded-sm。
- [x] 4. `ui/card.tsx` rounded-xl；`ui/empty-state.tsx` 规格；`ui/skeleton.tsx` 圆角对齐。
- [x] 5. `index.css` enterprise-table-wrap 圆角对齐。
- [x] 6. 壳层试点：`shells/AppShell.tsx` + `components/agent/ThreadSidebar.tsx` 导航紫字+圆点槽、账号区状态点。
- [x] 7. `components/PlatformLinkBadge.tsx` 状态点共用口径。
- [x] 8. `components/WorkbenchHome.tsx` 试点：kicker + H1 渐变字、KPI 重点卡。
- [x] 10（试点口径清点）. 全仓旧蓝 hex/HSL 清零；`blue-*`/原色板残留登记为页面级推广待办；Lab cw-* 当时豁免（本轮作废，见 16）。

## 本轮：全站呈现与布局重做（用户纠正：「整站全部页面都要做成 banxianai.top 那样，不只是换颜色」）
- [x] 11. 提案范围修订（proposal/spec/tasks 记录范围变更与作废口径）。
- [x] 12. 地基微调：`index.css` 页头字号档上移（display 28 / display-lg 32）、淡入上移动效、body 行高 1.65、新增 bx-* 呈现工具类（bx-card/bx-card-feature/bx-kicker/bx-icon-tile/bx-capsule）。
- [x] 12a. 动效层（2026-12-31 用户追加，原话：「有动效展示，页面更加具有动态感官很重要」；覆盖 banxian 清单「动效克制」旧口径——克制指手法克制，不是没有动效）：全站统一动效 tokens/工具类由协调方定稿——页面/区块入场 fade-up + 子区块 50ms 错落（.page-shell 子元素规则）、卡片 hover 阴影加深/可点击卡轻抬升、筛选胶囊/页签/开关切换过渡（transition-all + TabsContent 淡入）、进度条填充 500ms 过渡与状态点脉冲（接现有 live 通道事件，不造假动画）；Lab cw-* 同口径（消息入场、卡 hover、运行点脉冲、抽屉入场）。纪律：150–300ms（入场放宽 500ms）、transform/opacity 为主、reduced-motion 降级。交付须带录屏/GIF 证据或动效清单逐项实测说明，只定义 CSS 不算完成。
- [x] 13. 共享组件：`ui/card.tsx` rounded-2xl + p-6 + 卡名 text-card-title；`ui/tabs.tsx` 与 `shared.tsx` SegmentedControl 改筛选胶囊组（选中紫渐变白字）；`shared.tsx` PageShell 页头（kicker + 大标题 + 副标题）、SectionCard、MetricCard 套餐式卡片；`ui/table.tsx` 行距放宽。
- [x] 14. 壳层：`shells/AppShell.tsx` 疏朗化（导航项高度/圆角、品牌字标渐变、主区内边距、账号卡）；默认落点工作台壳（`agent/ThreadSidebar.tsx` + `agent/CodexWorkbench.tsx`）侧栏/账号区/顶栏/主区同口径重排。
- [x] 15. 工作台首页按新口径重排呈现：页头区、KPI 套餐式卡片、分区卡片组织与留白节奏。
- [x] 16. Lab 工作台全套：`components/lab/`（LabWorkbench + styles.css cw-* + lab/components/*）按同一 tokens 与呈现语言重做，视觉与主站统一。
- [x] 17. 审批中心（ApprovalsQueue）+ 闭环中心（LoopCenter/LoopRoundsView）+ 今日总览（Overview/OverviewCharts）。
- [x] 18. 生产工坊各页：选品（SelectionLab/Parts）、物料（PipelineWorkbench/ListingMaterials/Parts）、客服（SupportDesk）、热点（HotspotBrand/HotspotList）、复盘（BusinessReview）、活动（MarketingCenter）及工坊附属面板。
- [x] 19. 日常运营各页：订单（OrdersCenter）、售后（AftersaleCenter）、库存/发货（InventoryCenter）、商品（ProductsCenter）、客户（CustomersCenter）、评价（ReviewsCenter）、告警（AlertsCenter）、团队（TeamCenter）、gap 各页（通知/导出/导入/日志/备份/店铺设置）、任务与运行附属页。
- [x] 20. 管理端全部页面：AdminApp + admin/* + governance/* + taskcenter/* + 连接器/模型管理各页。
- [x] 21. 登录页（LoginPage）+ 注册页（RegisterPage）+ Agent 工作台区（agent/* 非 Lab 部分）+ 全局浮层（AskAgentDrawer/GlobalSearch）。
- [x] 22. 全仓残留清点：grep 蓝系/原色板装饰类（`blue-`、`slate-`、`emerald-`/`amber-`/`red-` 非状态语境）清零或逐项登记理由。
- [x] 23. 验收：build + tsc 零错误、既有测试全过、oxlint 不新增 error；逐页逐功能点测（入口/字段/按钮/跳转全核、零 pageerror）。
- [x] 24. 截图全套：每页 before（线上现版）/after（本地新构建）同视口成对，存 `~/workspace/commercepilot-preview/restyle-full/`。
- [x] 25. push main（逐笔读回验证）→ Railway 自动部署后线上逐页再验 → showcase 同步更新并在线验证 → 8790 本地实例切最终代码重启。

## 收尾记录（2026-12-31）
- 三组并行施工（A Lab 工作台 / B 运营业务页 / C 管理端+登录）+ 协调方地基与集成修复（list-kit PageHeader 升 text-display；WorkbenchHome KpiCard 窄卡截断两轮修复；TeamStatusBar/ResidentAgentCard/shared 残留原色板收口）。
- 验收：build + tsc 零错误；前端测试 3/3 + 4/4；oxlint 0 errors（192 warnings，未高于基线）；本地预览逐页点测 59 页（登录/Lab 落点/运营 21 页/管理 36 页）零 pageerror、零导航缺失，Tab 切换共 61 次无错；before/after 同视口成对截图存 ~/workspace/commercepilot-preview/restyle-full/（按组分 a-lab/ b-ops/ c-admin/）。
- 动效证据：motion/ 下 5 段 GIF（首页入场+hover、订单胶囊切换、Lab 入场+模块切换、闭环进度条、管理端入场+切页）。
- push main 四笔：682b665（地基）/ 7463455（A）/ fa6a709（B）/ d4327de（C）；Railway 已部署（线上 main 资源哈希与本地 dist 一致 main-f3-Bse7X.js，health provider=qoder）；showcase（GitHub Pages）已同步同哈希；8790 已切最终代码重启（provider=qoder、llm_enabled=true）。
- 已知口径差：本地点测的 before/after 预览实例为各自新播种 DB，个别页计数类指标（如选品候选数）因数据状态不同而异，非呈现回归，已逐项核对截图确认结构完整。
