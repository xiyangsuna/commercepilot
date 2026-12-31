# 2026-12-31-batch6-react-query（定稿）

> **状态：定稿 · 批 5 已落地，2026-12-31 复核完成并实施完毕（见 tasks.md）。** 本目录只含审计与提案，未改任何代码、配置、依赖，未装包，未动 git 状态，未重启任何实例。
> 审计基线：仓库 HEAD `9a16c8a`（批 4 落地，含一条他人 deploy 提交）；批 5（Tailwind v4 + 运营收尾）在另一条线施工中，其提案目录 `openspec/changes/2026-12-31-batch5-ops-tailwind4/` 在本工作树为未跟踪草案。凡结论受批 5 影响，一律标「待批 5 落地复核」。
> 依据：`refactor-analysis.md` §1.1「服务端状态」行 + §2 批 6 行；仓库 `AGENTS.md`（openspec 工件口径；`frontend/src/api.ts` 门面单一体系——react-query 只能包在 api.ts 门面之后，不许另建请求体系；不用前端定时器伪造进度；保留 Run/SSE 持久化序号、断线续传）；用户定版口径：引入 `@tanstack/react-query` 清手写拉取存量、hooks 纪律转正；**明确不引全局状态库（zustand/redux 等）**；实时通道 `live/` 不走 react-query（SSE 订阅保持现状，react-query 只管请求/缓存型拉取）。
> `ecom-agent-products-research.md` 经全文检索：**未定位到**标注归属批 6 的可借鉴条目（grep `批 6|react-query|TanStack Query` 在该文件 0 命中），本提案不引用该文件条目。旁证仅一条且出自 refactor-analysis §3：StaffOS ADR-0006 定版口径含「TanStack Query 按页取数」（选型决定，非 JD 频次），与批 6 方向一致。

## Why

批 1–3 的 hooks 纪律只止住了增量，存量仍是手写三态：全仓 332 处 useEffect、1,417 处 useState（本轮实测，基线见下），其中加载型拉取靠各组件自写 `load()` + `loading/error/data` 三件套，刷新靠手动 reload、页面重挂、api.ts 门面内一层手写 GET 缓存、以及个别定时器轮询，多套口径并存（见审计二、三节）。批 6 引入 react-query 把「请求/缓存型拉取」的缓存、去重、失效、重试收敛到一处，组件只保留呈现三态；SSE 实时通道与一次性命令不进 react-query（分类见审计四节）。

---

## 一、审计方法与基线总量

方法：对 `frontend/src` 全量 `.ts/.tsx`（264 文件）做 grep 计数 + 逐文件模式分类（useEffect 内或其调用的同文件 `load*` 函数是否触达 `api.`/`reFetch`/`fetch(`），关键文件逐个实读。数字为本轮实测，与 refactor-analysis 引用盘点报告的旧数（useEffect 318 / useState 1,387，基线 b9cb7eaf）不可直接比增减——批 3/4 已拆分重组过文件。

| 指标 | 本轮实测 | 证据（一行） |
|---|---|---|
| useEffect 总数 | **332 处 / 107 文件** | `grep -rn useEffect frontend/src --include='*.ts' --include='*.tsx'` = 332 |
| useState 总数 | **1,417 处** | 同上 grep = 1417 |
| 手写三态声明 | `const [loading…/[busy…/[error…` 类 **190 处**；含 loading 态声明的文件 **70 个** | grep `const \[loading\|const \[busy\|const \[error` = 190；含 `useState…loading` 文件 = 70 |
| 加载型拉取文件（effect→load→api） | **33 文件**（含 App/AdminApp 双壳与 office-shot 截图入口）；另 PipelineWorkbench 为 effect 直调 api 无 load 函数 | 本轮逐文件模式分类：api+loadfn = 32 + office-shot 计入共 33，api_no_loadfn = 1（明细见第二节） |
| 非拉取 effect 文件 | 74 文件有 useEffect 但不触达 api/fetch（订阅、定时器、DOM、本地状态同步等） | 同上分类 no_api = 74 |
| 直连 fetch | 54 处 / 34 文件，其中绝大部分在 `api.ts` 与 `api/` 门面内部；门面外仅 3 文件 | grep `fetch(` = 54/34；门面外：`auth.ts`、`components/lab/api-client.ts`、`office-shot.tsx` |
| react-query / zustand / redux | **均未安装、零引用** | `frontend/package.json` 无 `@tanstack/react-query`（现有 @tanstack 仅 react-table/react-virtual）；grep `useQuery|useFetch` = 0 命中（useFetch 零，全仓无此自研 hook） |

## 二、手写拉取存量盘点（按组，文件级证据）

### 2.1 高频/核心组（加载型，优先迁移候选）

| 文件 | useEffect | 备注 |
|---|---|---|
| `src/App.tsx` | 13（加载型 10 按粗筛） | 运营端壳：会话校验、首屏数据、连接管理，多职责混杂 |
| `src/components/agent/CodexWorkbench.tsx` | 13 | 对话工作台，拉取与 SSE/回放混杂，迁移时须先剥离实时部分 |
| `src/components/TeamCenter.tsx` | 12 | 含回放定时器（非拉取），拉取只是其一 |
| `src/components/AnalysisStudio.tsx` | 9 | 含真实轮询（见三节），与 analysis SSE 并存（`live/client.ts:454`） |
| `src/components/ProductsCenter.tsx` | 7 | 台账型列表，典型 query 形态 |
| `src/components/admin/AdminPagesParts.tsx` | 7 | 管理端 |
| `src/AdminApp.tsx` | 6 | 管理端壳 |
| `src/components/BusinessReview.tsx` | 6 | 含 1s 计时 effect（`setLoadSeconds`，仅耗时显示，非数据轮询） |
| `src/components/OrdersCenter.tsx` | 6 | 台账型列表 |
| `src/components/SelectionLab.tsx` | 5 | 工坊页 |
| `src/components/SupportDesk.tsx` | 5 | 工坊/客服页；全仓少数 loading 命名规整者 |
| `src/components/WorkbenchHome.tsx` | 4 | 首页多卡聚合拉取，批 6 首批候选（refactor-analysis 批 6 行：先高频页） |
| `src/components/Overview.tsx` | 4 | 唯一监听门面缓存广播的组件（见三节） |
| `src/components/VersionCenter.tsx` | 4 | |
| `src/components/ApprovalsQueue.tsx` | 3 | 审批中心，批 6 首批候选；含 230ms 延迟重拉（`:184` setTimeout→load） |
| `src/components/LoopCenter.tsx` | 3 | 闭环中心，批 6 首批候选 |
| `src/components/NotificationBell.tsx` | 3 | 未读数 + 列表按需拉取（打开才拉列表） |

### 2.2 长尾组（加载型，逐域跟随迁移）

`ChannelSwitcher`、`ConnectorStatusCard`、`EvalPanel`、`KnowledgePanel`、`RunningTasks`、`SourcesPanel`、`AutomationPanel`、`GlobalSearch`、`HypothesesPanel`、`ReviewsCenter`、`HotspotBrand`、`ListingMaterials`、`MarketingCenter`、`taskcenter/NewTaskPage`、`admin/AttributionPanel`、`admin/RealStoreLoopAdmin`、`admin/KnowledgeAdmin`、`admin/PolicyAdmin`、`governance/UserDetail`、`PipelineWorkbench`（effect 直调 api、无 load 函数）——均为「useEffect + 同文件 load + api 门面」同一形态，逐文件证据见本轮分类清单（api+loadfn 组）。

### 2.3 自研 hooks 现状与口径不一之处（核心发现）

| # | 发现 | 证据 |
|---|---|---|
| H1 | **全仓没有共享的 useFetch/useQuery 类 hook**；「拉取+加载+错误」没有统一封装，33 个加载型文件各写一份 load+三态 | grep `useFetch|useQuery|useApi|useLoad` = 0（useLoader 除外，见 H2） |
| H2 | 仅有的自研拉取 hook 是 **两份同名不同签的 `useLoader`**，各自文件内私有、未导出共享：一份无 deps 参数（reload 以空依赖 useCallback 固化，靠注释要求调用方稳定化 load），一份带 `deps: unknown[]` 参数且返回少一个 `setData` | `components/admin/AgentGovernanceParts.tsx:35` `useLoader(load, fallback)`，调用 8 处（:88/:238/:241/:334/:462/:564/:672/:921）；`components/admin/AgentPlatformParts.tsx:77` `useLoader(load, fallback, deps=[])` |
| H3 | 门面层有 **两套请求实现**：`api.ts` 的 `req/reqRaw/reqText`（:464/:513/:543，自带 GET 缓存与 inflight 去重）与 `api/aftersale.ts:9` 的 `reFetch`（独立 fetch 实现，无缓存/去重，错误口径自带一套）；`api/support.ts:2` import 的是 reFetch 而非 req——同为领域模块，底层口径分叉 | `api.ts:464,513,543`；`api/aftersale.ts:9-40`；`api/support.ts:2,88-125` |
| H4 | 其余领域模块（36 个文件，`api/*.ts`）经 `api.ts:1610-1645` 以 `export *` 再导出为门面，函数为普通 async 函数（无缓存语义，缓存只在 req 的 GET 路径里） | `frontend/src/api/` 36 文件；`api.ts` 1,645 行，尾部 36 条 `export * from './api/…'` |
| H5 | 领域外直连：`components/lab/api-client.ts` 自带一套 fetch+AbortController 超时（批 4 产物）【待批 5 落地复核：与批 5 无直接交集，但属批 4 落地文件，定稿时复核其与门面的关系】；`auth.ts` 直连 fetch（身份体系，AGENTS.md 明令不另建——现状属既有实现，批 6 不动） | `components/lab/api-client.ts:32`；`auth.ts`（grep fetch 命中） |
| H6 | 既有领域 hooks 仅三类且都不管请求拉取：`live/hooks.ts`（SSE 订阅 4 个 hook）、`components/agent/useNow.ts`（时钟）、`components/ui/list-kit.tsx`（列可见性/URL 筛选） | `live/hooks.ts:12,49,56,63`；`components/agent/useNow.ts:27`；`components/ui/list-kit.tsx:56,121` |

## 三、缓存 / 失效 / 轮询现状

| 机制 | 现状 | 证据 |
|---|---|---|
| 门面 GET 缓存（手写 SWR） | `api.ts` 内建：fresh 30s 内直接命中；30s–10min 命中旧数据 + 后台静默刷新 + 广播 `CACHE_UPDATED_EVENT`；localStorage 持久化（键 `cp-get-cache-v1`，最多 40 条）；GET inflight 去重 | `api.ts:402-490`（`GET_CACHE_FRESH_MS=30000`、`GET_CACHE_STALE_MS=10*60*1000`、`getCache/getInflight`、req :464） |
| 缓存广播消费方 | 全仓只有 1 个组件监听广播重渲染，其余组件命中缓存后拿到的永远是 effect 执行那一刻的快照——**这正是手写缓存与组件状态脱节的实证** | `components/Overview.tsx:238-239` addEventListener(CACHE_UPDATED_EVENT)；其余 0 文件 |
| 手动刷新 | 组件各自 `load/reload` 回调 + 按钮（如 ListToolbar 刷新钮调 useLoader 的 reload）；H2 两份 useLoader 都暴露 reload | `AgentPlatformParts.tsx` ListToolbar onRefresh；各加载型文件 load 定义 |
| 页面重挂刷新 | 无缓存感知的组件靠路由切换/重挂载重新跑 effect——双入口为状态驱动导航（无路由库），「重挂」即壳层条件渲染切换 | `App.tsx`/`AdminApp.tsx` 壳结构；navigation 现状见 refactor-analysis §1.1 路由行 |
| 失效（invalidation） | **没有按 key 的失效机制**：写操作（POST）后不失效 GET 缓存，靠 30s fresh 期过期或用户手动刷新；POST 走 reqRaw 不碰缓存 | `api.ts:464-490` 非 GET 分支直接 reqRaw，无 cache.delete/set 逻辑 |
| 真实数据轮询（后端状态驱动，合法） | ①`taskcenter/NewTaskPage.tsx:71` 每 2.5s `loadTasks()`；②`AnalysisStudio.tsx:134,325` 每 1.5s `poll()`（任务/链状态）；③`api.ts:497-511` `pollJobResult` 门面内 1s 间隔轮询 job 状态（queued/running→completed/failed，带 deadline 与失败信封） | 各行号如左 |
| 连接重试定时器（非数据轮询） | App/AdminApp 未连接时每 10s 重试 `connect()`（live 连接，非拉取数据）；live/client.ts 内重连退避定时器多处 | `App.tsx:145`、`AdminApp.tsx:101`；`live/client.ts:33,72,100,109…` |
| 进度类定时器（与拉取无关，不进批 6） | `shared.tsx:386` 500ms elapsed 计时；`BusinessReview.tsx:338` 1s loadSeconds 计数；`useNow.ts` 1s 时钟；TeamCenter/Lab 的回放播放定时器 | 各行号如左。口径：AGENTS.md 禁止「用前端定时器伪造进度」——上述为真实耗时显示/回放播放，未定位到以定时器伪造数据进度的实现；批 6 不得借 react-query 的 refetchInterval 把展示型计时改造成伪造进度 |
| 长任务等待 | 后端 Run/SSE 为主通道（live/），job 轮询（pollJobResult）为门面内兜底，两者均不经组件 effect | `api.ts` pollJobResult；`live/client.ts` 全文 |

**react-query 策略建议口径（定稿时写入 spec）**：
- `staleTime` 对齐现有手写口径起步：默认 30s（= 现 GET_CACHE_FRESH_MS），慢变字典/配置类可单独放宽到 5min；`gcTime` 10min（= 现 STALE 上限量级）。迁移期逐域对照，不许全局一刀切改短造成请求风暴。
- 门面手写 GET 缓存的去留是批 6 的关键裁定项（见五节 R1）：react-query 接管组件侧缓存后，`req` 的 SWR+localStorage 层与 react-query 形成双层缓存——草案推荐**分域切换时同步摘除该域 GET 在 req 层的缓存依赖**不可行（缓存按 path 在门面内、组件按域），故推荐：第一步先保留门面缓存、react-query 的 queryFn 只调门面函数并把 staleTime 设为不小于门面 fresh 期，避免双层叠加放大请求；待全域迁完后单独一刀评估摘除门面 SWR 层（保留 inflight 去重与 bootstrap 种子逻辑须另行裁定）。**此项须维护者定稿时确认，不在本草案拍板。**
- 失效：写操作一律走 useMutation，`onSuccess` 按 query key 规范（五节）`invalidateQueries` 对应领域前缀；替代现「等 30s 过期/手动刷新」。
- 轮询型：三节三处真实轮询迁 react-query 时用 `refetchInterval` 承接原间隔（2.5s/1.5s 量级逐处对齐原值，终态自动停——以返回状态判定，参照 pollJobResult 的 completed/failed 停轮询语义）；job 轮询在门面内，不迁组件层。

## 四、数据分类判定（逐类）

| 类 | 判定 | 范围与理由（证据） |
|---|---|---|
| 列表拉取（分页/筛选/搜索） | ✅ 进 react-query（useQuery） | Orders/Products/Inventory/Customers/Reviews 等台账页 + api/ 领域模块的 list 函数；key 带筛选参数对象，正好承接 list-kit 的 useUrlFilters 状态 |
| 详情拉取（按 id） | ✅ 进（useQuery，key 含 id） | aftersale 详情、support 工单详情/时间线/买家画像（`api/support.ts:88-96`）、governance UserDetail 等 |
| 聚合/看板拉取（多卡同源） | ✅ 进（多 useQuery 并行或单聚合 query，逐页裁定） | WorkbenchHome、Overview、BusinessReview、LoopCenter——数字同源要求靠共享 key 去重，正是手写现状最弱处 |
| 真实轮询型 | ✅ 进（useQuery + refetchInterval，终态停） | NewTaskPage 任务列表、AnalysisStudio 任务/链状态（见三节）；间隔对齐原值 |
| 一次性命令 POST（审批、发布、决定、生成触发等写操作） | ❌ 不用 useQuery；用 useMutation 承接（仍属 react-query，但只做提交+失效，不做缓存拉取） | api 层 POST 共 **162 处**（`grep "method: 'POST'" api.ts api/*.ts` = 162）；含审批 decide、sources refresh（`api.ts:789-800`）等。注：生成类长任务 POST 返回 job handle 的，等待走既有 pollJobResult/SSE，不在 mutation 里自造轮询 |
| SSE 实时订阅 | ❌ **不进 react-query，保持 live/ 现状**（用户定版口径） | `live/client.ts` 全部 EventSource 创建点（live events :77、run 通道 :353、analysis events :456）+ `live/hooks.ts` 4 个订阅 hook；批 4 刚合一，不许批 6 再扰动 |
| 上传 / 导入 | ❌ 不进 query；提交走 mutation 或保持现状逐处裁定，进度走真实后端状态 | gap/ImportWizard、CustomersCenter/InventoryCenter 等含 FormData/导入流（grep FormData 命中文件组） |
| 下载 / 导出 | ❌ 不进 react-query（浏览器直下/对象 URL，不是缓存型数据） | gap/ExportCenter、analysisStudioModel.ts 的 createObjectURL 下载、OrdersCenter 打印/导出等 |
| 身份/会话 | ❌ 不进（不另建身份体系，AGENTS.md 红线） | `auth.ts` 直连与 App/AdminApp 的会话校验 effect 保持现状 |
| 时钟/回放/DOM 类 effect | ❌ 与拉取无关，不动 | useNow、回放定时器、焦点/滚动 effect 等（74 个非拉取 effect 文件的主体） |

## 五、接入面设计（草案）

1. **QueryClientProvider 落点**：双入口各包一层——`src/main.tsx`（运营端，渲染 App + Toaster）与 `src/admin-main.tsx`（管理端，渲染 AdminApp + Toaster）在 `createRoot().render` 处包 `QueryClientProvider`，QueryClient 实例放新文件 `src/lib/queryClient.ts`（lib/ 已存在）单例导出，两入口共用同一份默认配置。office-shot/pm-shot 截图入口不接（一次性渲染，无缓存语义）【待批 5 落地复核：main.tsx/admin-main.tsx 均 import './index.css'，批 5 的 Tailwind v4 迁移会改 index.css 与构建配置，入口文件本身结构预计不变，定稿时复核两文件与 package.json 依赖区现状】。
2. **新依赖**：`@tanstack/react-query`（与既有 @tanstack/react-table 8.21 / react-virtual 同家，版本定稿时按 React 19.3 兼容线选最新稳定版并锁 lockfile）；**不引** zustand/redux/任何全局状态库（定版口径）；devtools 不进生产包（默认不引，定稿时如需引仅 dev 动态加载，草案默认不引）。
3. **query key 规范（草案）**：`['<领域>', '<资源>', ...参数]`，领域段与 `api/` 领域模块文件名一一对齐（orders/products/inventory/aftersale/support/governance/taskcenter/…共 36 域）；参数段只放可序列化标量/对象（筛选、分页、id）；禁止把函数、Date 实例、整对象引用塞进 key。失效一律按领域前缀 `invalidateQueries({ queryKey: ['<领域>'] })`。
4. **与批 3a api/ 领域模块的衔接**：queryFn **只调门面函数**——即组件经 `api.ts` 再导出的领域函数（如 `ordersApi.*`/`gapApi.*` 既有命名以各模块现状为准），不许在 queryFn 里写 fetch、不许绕过门面直调 `api/*.ts` 内部实现、不许新建第二套请求封装。H3 的 reFetch/req 双实现分叉**不在批 6 顺手合并**（属门面内部收敛，单列风险项 R2，定稿时裁定是否先行）。
5. **hooks 纪律转正**：批 6 起新拉取一律 useQuery/useMutation；存量自研 useLoader（H2 两份）在其所在文件迁移时退场，不再新增第三份；组件内只许保留呈现三态（isPending/isError/data 的映射到既有 LoadingState/ErrorState/EmptyState 口径，见 spec.md），不许再自写 loading/error useState 三件套。

## 六、分批迁移顺序（批 6 内部）

节奏：按领域逐个替换、逐个单独提交、逐个验收（refactor-analysis 批 6 行原案）；每步迁移前后跑存量计数（第二节口径）留递减证据。

| 步 | 范围 | 理由 |
|---|---|---|
| 6-0 | 基础设施：装包、queryClient.ts、双入口 Provider、key 规范成文；选 1 个低风险页试点（NotificationBell 未读数或 SourcesPanel） | 先证接入面与门面共存无副作用，再扩面 |
| 6-1 | 高频核心：WorkbenchHome（首页聚合）→ ApprovalsQueue（审批）→ LoopCenter（闭环） | refactor-analysis 明示先高频页：审批、闭环、工坊；三页数字同源最受益于共享缓存 |
| 6-2 | 工坊组：SelectionLab、ListingMaterials、SupportDesk、AnalysisStudio（仅其拉取与真实轮询，SSE 部分不动）、HotspotBrand、PipelineWorkbench | 工坊五页已在批 3 套统一模板，hooks 形态相近，可成组推进 |
| 6-3 | 台账组：OrdersCenter、ProductsCenter、InventoryCenter、CustomersCenter、ReviewsCenter、AftersaleCenter | 列表/详情典型形态，承接 list-kit 筛选状态 |
| 6-4 | 运营支撑组：Overview（最后摘 CACHE_UPDATED_EVENT 监听）、BusinessReview、TeamCenter（仅拉取部分）、AutomationPanel、GlobalSearch、HypothesesPanel、KnowledgePanel、EvalPanel、RunningTasks、ConnectorStatusCard、ChannelSwitcher、VersionCenter、MarketingCenter、taskcenter/NewTaskPage（轮询迁移） | Overview 涉及门面缓存广播消费，须在门面缓存裁定（R1）明确后动 |
| 6-5 | 管理端组：AdminApp 壳内各页、admin/ 三件 Parts（含两份 useLoader 退场）、governance/ 各页、UserDetail | 管理端文件多、单页拉取密度低，排最后批量收 |
| 6-6 | 收尾：CodexWorkbench 拉取部分剥离迁移（实时/回放部分不动）；全量复点存量计数；评估摘除门面 SWR 缓存层（R1 裁定后执行或明确留置）；评估是否补 Vitest 组件测试（refactor-analysis §1.3：Vite 8 需 Vitest 4.1+ 配套，本步只评估、不预先拍板） | CodexWorkbench 混杂度最高，单独一步、单独验收 |

## 七、风险与回滚

| # | 风险 | 处置 |
|---|---|---|
| R1 | **双层缓存**：门面 req 的 SWR+localStorage（fresh 30s/stale 10min、bootstrap 种子、乐观 live 态）与 react-query 缓存叠加，可能造成数据新旧口径不一致、首屏行为变化（现首屏靠 localStorage 缓存毫秒级渲染，react-query 默认无持久化会退化） | 迁移期保守共存（五节策略）；Overview 的广播监听在 6-4 才动；摘除门面缓存层单列 6-6 评估，须维护者裁定；首屏退化若实测出现，停步上报，不许自行引 react-query 持久化插件扩范围 |
| R2 | 门面双请求实现（req vs reFetch，H3）：queryFn 经门面调用时两域行为不一致（缓存/去重/错误信封细节） | 批 6 不顺手合并；在 tasks 定稿复核项中列明，维护者裁定先合并还是带分叉迁移（support/aftersale 两域排在其裁定之后） |
| R3 | StrictMode 双渲染下 effect 拉取与 query 行为差异、壳层（App/AdminApp）会话 effect 与 Provider 顺序问题 | 6-0 试点页先验双入口各一页；Provider 只包渲染层、不动会话逻辑 |
| R4 | 批 5 未落地：入口文件、index.css、package.json 依赖区将被批 5 改动，本草案的接入面行号与依赖现状在定稿时全部重跑复核 | 全部标「待批 5 落地复核」；定稿动作见 tasks.md A 节 |
| R5 | 轮询迁移把真实轮询改出请求风暴或把展示计时误迁 | 间隔逐处对齐原值（2.5s/1.5s/1s 量级）、终态停轮询；展示型计时（elapsed/loadSeconds/useNow）明确不在迁移范围 |
| 回滚 | 按领域逐个提交即回滚点：任一领域异常，revert 该领域提交即回到手写 hooks 版本（门面函数签名未变，组件层回退不牵动后端与 api/）；基础设施步（6-0）回滚 = 摘 Provider + 卸包 + 删 queryClient.ts，无数据/接口牵连 | 与 refactor-analysis 批 6 行「任一领域可单独回退」一致 |

## 八、未定位到 / 未核实项（明列）

- `ecom-agent-products-research.md` 中归属批 6 的可借鉴条目：**未定位到**（全文 grep 0 命中，见文首）。
- 全仓统一的自研 useFetch 类 hook：**未定位到**（不存在，见 H1）。
- 以前端定时器伪造数据进度的实现：**未定位到**（现存定时器均为真实轮询/真实耗时显示/连接重试/回放播放，见三节）。
- 各组件 load 函数的逐个签名与错误文案清单：本轮只做到文件级分类，未逐函数登记（33 个加载型文件）；定稿前在 tasks A 节补试点域（WorkbenchHome/ApprovalsQueue/LoopCenter）的逐函数清单。
- `@tanstack/react-query` 与 React 19.3.1 的确切兼容版本：本轮未查官方发布页（只读审计不装包），定稿时核对后锁定。
- 批 5 落地后的入口文件/package.json/index.css 现状：**待批 5 落地复核**（R4）。
