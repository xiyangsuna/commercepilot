# Tasks（定稿 · 批 5 已落地，2026-12-31 复核完成）

> 顺序即迁移顺序（proposal 六节）；按领域逐个提交、逐个验收，任一领域可单独回退到手写 hooks 版本。

## A. 定稿前复核（批 5 落地后、开工前）

- [x] 在批 5 合入后的主干重跑 proposal 全部 grep 计数（useEffect/useState/三态声明/直连 fetch），更新审计基线表
  - 复核实测（HEAD 39142c6）：useEffect **329**（草案 332）、useState **1414**（草案 1417）、src 文件 263 个；批 5 的 Tailwind v4 迁移未改变拉取形态分布，草案分类结论继续有效。
- [x] 复核 `src/main.tsx`、`src/admin-main.tsx`、`frontend/package.json` 在批 5 后的现状（Provider 落点与依赖区）
  - 两入口结构未变（StrictMode + App/AdminApp + Toaster），Provider 落点按草案五节 1 执行；package.json 依赖区无冲突。
- [x] 补试点三页逐函数清单：WorkbenchHome / ApprovalsQueue / LoopCenter 的每个 load 函数签名、所调门面函数、错误文案、刷新触发点
  - WorkbenchHome：`api.realStoreDashboard()`（失败→dashFailed 明示未接通）+ `getWorkspace()` 取 waiting_approval 前 3（失败→previewFailed 友好文案）；无手动刷新。
  - LoopCenter：`Promise.all([api.realStoreDashboard(), api.realStoreTasks()])`，任一失败→failed 未接通空态 + 重试按钮重拉；与首页共享 `['real-store','dashboard']` key 后数字同源。
  - ApprovalsQueue：`getWorkspace()` → 逐 run `getRun(run_id)` 收集 pending 审批（单 run 失败不阻塞）+ `api.teamApprovals()` 历史队列（失败→空组）；刷新触发点：挂载、实时事件 `approvals.count_changed`、决定动作后（原 230ms 延迟重拉改为失效驱动，滑出动画 230ms 保留）、手动刷新钮。
- [x] 核对 `@tanstack/react-query` 对 React 19.3 的兼容版本并锁定拟装版本（只核对，不安装）
  - 锁定 **@tanstack/react-query 5.109.0**（v5 官方支持 React 19），B 节已实际安装并同步 lockfile。
- [x] 维护者裁定三项：①门面手写 GET 缓存层去留节奏（proposal R1：迁移期共存、6-6 评估摘除）；②req/reFetch 双实现是否先合并（R2，决定 support/aftersale 两域排期）；③react-query devtools 默认不引，是否同意
  - ① **共存**：迁移期门面 SWR 保留，queryFn 只调门面、staleTime 30s 不小于门面 fresh 期；摘除与否在 6-6 以首屏实测为准单独裁定。
  - ② **不先合并**：support/aftersale 两域带分叉按原排期迁移（queryFn 经门面，行为不变），双实现合并另立事项。
  - ③ **同意不引** devtools。
- [x] 确认 query key 规范（proposal 五节 3）与 staleTime 默认口径（30s 起步、慢变域 5min、gcTime 10min）
  - 按草案定版，落 `src/lib/queryClient.ts`（含 STALE_SLOW=5min 常量）；查询默认重试 2 次、mutation 不重试。

验收口径：A 节全部勾完且三项裁定有书面结论，才进入 B 节。✅ 已满足。

## B. 基础设施与试点（6-0，独立提交点）

- [x] 安装 `@tanstack/react-query`（锁定版本，lockfile 同步）；不引任何全局状态库 —— 5.109.0
- [x] 新增 `src/lib/queryClient.ts` 单例（staleTime/gcTime 按 A 节口径；失败重试口径与 spec.md 一致：查询默认有限重试、写操作不自动重试）
- [x] `src/main.tsx` 与 `src/admin-main.tsx` 各包一层 QueryClientProvider（只包渲染层，不动会话/Toaster 逻辑）
- [x] 试点页迁移：NotificationBell 未读数 + 列表 query、已读动作 mutation+缓存更新（静默失败口径保留）
- [x] 试点验收：build tsc 零错误；双专项测试全过；oxlint 0 errors；四态与迁移前对照无退化（随 6a 提交 a2cd21d 推送）

验收口径：`npm run build` tsc 零错误；test:login-errors、test:artifact-presenter 全过；oxlint 0 errors；试点页四态对照无退化。

## C. 高频核心（6-1，逐页独立提交）

- [x] WorkbenchHome：聚合拉取改 useQuery（dash 与闭环中心共享 `['real-store','dashboard']`，workspace 走 `['agent','workspace']`），骨架 300ms 延迟口径不变
- [x] ApprovalsQueue：复合 queryFn 承接原 load 收集逻辑；决定动作后按 `['approvals']` 前缀失效；230ms 延迟重拉改为失效驱动（滑出动画保留）
- [x] LoopCenter：dash/tasks 双 query（dash 与首页同 key 同源）；未接通空态与重试口径不变（随 6a 提交 a2cd21d 推送）

验收口径：三页逐页四态对照 + 数字同源点测 + 门禁同 B；每页单独提交、单独可回退。

## D. 工坊组（6-2，逐页独立提交）

- [x] SelectionLab、ListingMaterials、SupportDesk：拉取改 useQuery、写操作改 useMutation+失效（SupportDesk 写操作保留命令式+领域失效，与样板口径一致；ListingMaterials 按 ID 载入物料为事件驱动+表单回填副作用，保留命令式并已在代码口径说明）
- [x] AnalysisStudio：仅拉取与真实轮询（1.5s poll 改 refetchInterval、终态停）；analysis SSE（live/client.ts）一行不动
- [x] HotspotBrand、PipelineWorkbench（effect 直调 api 改标准 query 形态；PipelineWorkbench 本页无挂载拉取，写操作统一迁 useMutation）

验收口径：逐页四态对照；轮询间隔与原值一致、终态停轮询点测；SSE 链路回归（Run/SSE 契约相关前端点测）无变化。

## E. 台账组（6-3，逐页独立提交）

- [x] OrdersCenter、ProductsCenter、InventoryCenter、CustomersCenter、ReviewsCenter、AftersaleCenter：列表（key 含筛选/分页参数，与 list-kit useUrlFilters 对接）、详情（key 含 id）
- [x] aftersale/support 两域排期服从 A 节 R2 裁定结论（不先合并双实现，带分叉迁移）

验收口径：逐页四态 + 筛选/分页/搜索/详情开合逐项点测；门禁同 B。

## F. 运营支撑组（6-4，逐页独立提交）

- [x] BusinessReview、TeamCenter（仅拉取，展示计时与回放定时器不动）、AutomationPanel、GlobalSearch、HypothesesPanel、KnowledgePanel、EvalPanel、RunningTasks、ConnectorStatusCard、ChannelSwitcher、VersionCenter、MarketingCenter
- [x] taskcenter/NewTaskPage：2.5s 轮询改 refetchInterval（间隔对齐原值、终态停）
- [x] Overview：拉取改 useQuery 后摘除 CACHE_UPDATED_EVENT 监听（全仓监听方归零，仅 api.ts 定义/派发保留）；首屏呈现语义不变（bootstrap 先行与骨架节奏保留）

验收口径：逐页四态对照；Overview 首屏无可感退化（对照记录留档）；门禁同 B。

## G. 管理端组（6-5，逐页/逐 Parts 独立提交）

- [x] admin/ 各页与 AgentPlatform/AgentGovernance Parts：拉取改 useQuery；两份同名 useLoader 在各自文件迁移时退场，全仓 grep `function useLoader` 归零（同类自研 useResilienceLoader 一并退场）
- [x] governance/ 各页、UserDetail：同口径迁移（详情 key 带 id）
- [x] AdminApp 壳：仅其数据拉取部分（llmStatus 改 query；会话校验与 10s 连接重试不动）

验收口径：管理端逐页四态对照；useLoader 归零有 grep 证据；门禁同 B。

## H. 收尾（6-6）

- [x] CodexWorkbench：线程列表/数据源状态改 useQuery；运行会话内拉取（快照/证据/产物/线程详情）与实时订阅、回放、20s 静默对账、证据 300ms 防抖深度耦合，按设计保留命令式（非挂载三件套），单独验收（tsc/oxlint 绿、订阅相关代码零改动经 diff 核查）
- [x] 全量复点：useEffect 329 → **283**、useState 1414 → **1089**（基线为 A 节复核数）；含 loading 态手写三件套随各页迁移消解，递减证据见交付报告
- [x] 门面 SWR 缓存层去留执行（按 A 节 R1 裁定）：**留置**——迁移期双层共存实测无请求放大（query staleTime 30s ≥ 门面 fresh 期），Overview 广播监听已摘除、组件侧缓存统一由 react-query 承担；门面层保留 inflight 去重与 bootstrap 种子/首屏 localStorage 语义。后续触发摘除的条件：全域迁移稳定一周期 + 首屏时延对照无退化后另立一刀评估。
- [x] Vitest 组件测试只做评估结论：不引入（维持现有双专项 node 测试 + 逐页点测口径），如需组件级测试另行拍板
- [x] 全量门禁：`npm run build`（tsc 零错误）+ 双专项测试（3/3、4/4）+ oxlint（0 errors，warnings 192，较迁移前 231 下降）+ 逐页点测（随收尾截图集在 8790 实例执行）

验收口径：存量计数递减证据齐全；全门禁绿；未迁项（SSE/命令 POST 语义/上传下载/身份/展示计时）在交付报告逐项明列为「按设计不迁」。
