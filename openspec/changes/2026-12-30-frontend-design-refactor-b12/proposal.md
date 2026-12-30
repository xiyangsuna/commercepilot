# 2026-12-30-frontend-design-refactor-b12

## Why
前端实测盘点（199 文件 / 60,367 行）与三方对齐表（27 项：一致 7 / 偏了 16 / 独有 4）
共同指向同一结论：技术栈选型成立（React 19.3.1 / Vite 8.4.2 / TS 7.0.2 均为当前
稳定线，后端整表保留），问题集中在信息架构与呈现层——默认落点是对话页、导航按
系统域平铺十余个入口、AI 入口三处同达、无统一设计 tokens、无全站三态规范。
本提案落实重构分批表的批 1（地基与入口）与批 2（闭环主线），即首样本里程碑
之前的全部前端批次；批 3–6（生产工坊、接口/类型收编、实时合一、Tailwind v4、
react-query）严格排在首样本之后，另行提案，不在本变更范围。

设计依据：`design-proposal` 设计稿（模块重排、视觉 tokens、4 张页面稿、动效规范），
裁定依据：技术栈可行性分析分批表批 1/2 行；偏差清单：三方对齐表「偏了」16 项中
属批 1/2 的 #1、#2、#6、#7、#8、#9、#10、#15、#16、#17、#18。

## What Changes
批 1 · 地基与入口：
- 设计 tokens 落地：index.css CSS 变量对齐设计稿第 3 节（主色 #2563EB、状态色
  success #059669 / warning #D97706 / danger #DC2626、页面底 #F7F8FA、分割线
  #E5E8EE、正文 #0F172A、次级 #64748B）；Tailwind 仍 v3，批 5 升 v4 时平移 @theme。
- 导航收敛：shells/navigation.ts 仍为唯一路由真源，分组由 11 组收敛为四段式——
  「处理与闭环」（工作台首页 / 审批中心 / 闭环中心）、「生产工坊」（选品决策 /
  上架物料 / 客服草稿 / 热点日报 / 经营复盘 / 活动策划 / 商品库 / 数据导入）、
  「日常运营」（订单 / 售后工单 / 库存台账 / 发货记录 / 客户档案 / 评价管理 /
  经营告警）、「系统」（团队与知识 / 导出中心 / 操作日志）；工程类入口不占业务
  导航前段。全部既有路由 key 保持可达（深链与旧 hash 不变），仅分组与文案调整：
  待我处理→审批中心、真实闭环→闭环中心、在售商品→商品库。
- 默认落点改为工作台首页：无深链/无暂存模块时，工作台首帧打开 home 模块；
  运行深链（#/agent/runs/{id}）、线程深链、cwask/cwmodule 截图参数仍直达对话。
- Codex 对话降为顶栏「问 Agent」**侧抽屉**（二选一已定版，只做抽屉、不做
  独立视图——保留整页独立视图等于一级同达入口继续存在，对齐表 #6 会复发；
  依据 Codex 内核形态调研改法 A）：抽屉只做随问随答与页面上下文内起草，
  只用业务语言状态呈现（已收到/处理中/待补充/已生成草稿/已完成/失败），
  不渲染事件流/trace/工具调用。模块内原「让 Agent 处理本页」改为带模板
  打开抽屉。**实时通道纪律：抽屉只接 live/ 一条通道（useRunSubscription →
  /api/agent/runs/{id}/events），创建走 api.ts 的 createAskTask；
  codex-workbench/event-stream.ts 自本批起冻结新增引用**（存量两份 Codex
  实现的取舍仍留批 4）。完整 Run 控制台（事件流、trace、工具调用、成本）
  移入管理端作管理员 Lab（AdminApp 新增 lab 路由，全屏渲染 CodexWorkbench
  console 变体）；运营端线程列表点击与运行深链（#/agent/runs/{id}、
  cw-open-run）统一转去 Lab，runId 经 sessionStorage 暂存由 Lab 首帧消费。
- 通知中心退出一级导航：顶栏铃铛（NotificationBell，下拉+未读数+全部已读）
  挂入工作台顶栏；通知中心页路由保留可深链。
- 今日待办退出一级导航：待办内容并入工作台首页「今日待办」区；Overview 页
  路由保留可深链，不再出现在导航。
- 工作台首页按设计稿 ① 重做：四张 KPI 卡（状态词只进 pill、样本进度带进度条）、
  D+7/D+14 回填提醒卡、今日待办清单、待审批预览；加载骨架（延迟出现防闪烁）、
  空状态（事实+动作）齐全；数字与导航角标同源、样本数据走既有
  api.realStoreDashboard()，未接通明示占位不编数字。
- hooks 纪律（本批起执行）：新增/迁移页面一律把「拉取+加载+错误+空态」收进
  组件内 useCallback+useEffect 的既有模式或领域 hooks，禁止再新增裸 fetch
  effect；不引 react-query（批 6）、不引全局状态库、不引 react-router。

批 2 · 闭环主线：
- 审批中心升一级并按设计稿 ② 升级：页头口径（待审批总数、审批模式说明）、
  来源队列分面计数（统一待批按运行域、历史队列按类别）、沿用既有批量审批
  （同类同风险）与逐项审批卡、等待补充区；提交反馈沿用 toast + 列表刷新，
  数据走既有 getWorkspace/getRun/decideApproval 与 api.teamApprovals，
  不改后端接口语义。App 侧原「日常审批已并入工作台」提示条移除（审批中心
  即正式入口）。
- 闭环中心按设计稿 ③ 升级：KPI 图形化（进度条+状态 pill，状态词不占大字位）、
  闭环时间线（T0 → D+7 → D+14）、退出检查表状态色（达标/未达标/样本不足三态，
  缺失值灰色占位与真实值区分）、登记口径长文默认折叠、空状态给动作按钮
  （去管理后台登记样本）；证据账本/成本账本以二级入口挂在本页（跳管理端对应
  视图，不新建页面）。数据口径与既有 LoopCenter 完全一致（realStoreDashboard /
  realStoreTasks），本页仍只读、无新写路径。
- 首页/导航/审批三处数字同源核对：待审批角标、首页待我处理卡、审批中心
  页头计数同源（actionCount + agentWaiting）。

不做：不换框架/构建/后端；不引路由库、状态库、react-query；不改后端接口与
Run/SSE 语义；不做平台直连、客服自动发送等产品线功能（对齐表 #12、#19 属
产品线，不在本变更）；Tailwind v4 迁移在批 5；实时通道合一在批 4。

## Impact
- frontend: src/index.css（tokens）、src/shells/navigation.ts（分组收敛）、
  src/codex-workbench/CodexWorkbench.tsx（默认模块=home、顶栏问 Agent+铃铛槽位）、
  src/App.tsx（向工作台传 headerExtra=通知铃铛、审批页头）、
  src/components/WorkbenchHome.tsx（按稿重做）、
  src/components/ApprovalsQueue.tsx（审批中心口径升级，组件本体保留）、
  src/components/LoopCenter.tsx（按稿升级）。
- backend: 无改动，无新接口。
- 验证：npm run build（tsc 零错误）；test:login-errors、test:artifact-presenter
  全过；npm run lint 0 errors 且 warnings 不高于基线 227；本地起服务逐项点测
  （导航每入口可达可返回、默认落点、审批/闭环数据真实加载或明示占位、
  失败路径友好文案无白屏）并截图留证。
- 回滚：批 1、批 2 各自独立提交点；壳与首页可单独回退到阶段 A 状态
  （bdcc387），不影响业务组件。
