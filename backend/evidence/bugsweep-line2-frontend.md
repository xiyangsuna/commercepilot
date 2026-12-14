# CommercePilot Bug 扫荡 线2：前端逐页巡检报告

- 时间：2026-12-14 16:00–16:40 CST
- 巡检方式：Playwright（chromium-1248，`--no-proxy-server`）无头巡检；桌面 1280×900 + 移动 375×812
- 构建：`frontend && npm run build` 成功（tsc + vite，6.66s）；`grep -r localhost:8000 dist/assets` 无命中（08:08 与 08:29 两次构建均复检通过）
- 巡检模式（双模式）：
- **真实后端模式**：独立后端 uvicorn 127.0.0.1:18000 + 独立 SQLite（先 /tmp/bugsweep2/test.db，后因 /tmp tmpfs 被并行线测试分片占满改 ~/workspace/bugsweep2-tmp/test.db），自建流式反代 14173 托管 dist 并代理 /api（模拟 Caddy 试用栈）；管理员 admin / 所有者 sang 以 env 引导。未触碰 8000 用户服务。
- **Pages Mock 模式**：纯静态托管 dist（14174，无后端），演示账号 admin/admin123、operator/operator123 走 contract-mock。
- 注意：巡检期间并行线于 08:08、08:29 UTC 两次重建 dist 并修改后端/mock 源码，部分问题在扫荡中被并行线修复，报告逐项标注「扫荡中已修复（已复检）」或「当前构建仍存在」。

## 巡检页面清单与结论

Distinct 页面 69 个：运营端 20 页（九域）+ Agent 团队 10 个 Tab + 任务中心 5 个子页 + 管理后台 32 页 + 登录/注册 2 页。双模式 × 双端共约 247 次页面访问。

### 运营端（真实后端，桌面）— 全部正常渲染，无 pageerror、无白屏

| 域 | 页面 | 结论 |
|---|---|---|
| 今日运营 | 今日待办、通知中心 | 正常（今日待办曾受后端热点 500 拖累降级，见问题 B1；修复后复检正常） |
| 商品中心 | 选品决策、上架物料、在售商品、数据导入 | 正常 |
| 交易中心 | 订单管理、售后工单 | 正常 |
| 库存履约 | 库存台账、发货记录 | 正常 |
| 客户中心 | 客户档案、评价管理、客服处理 | 正常 |
| 营销中心 | 活动策划 | 正常 |
| 市场洞察 | 热点日报、经营告警 | 正常（热点日报曾受 B1 影响） |
| 数据分析 | 经营复盘、导出中心、操作日志 | 正常（复盘生成较慢，见 L5） |
| Agent 团队中心 | 团队总览、任务中心、办公能力包、待批准集合、协作流水线、协作图、运行回放、深度分析、知识库、我的运行 | 正常（真实模式任务中心无 undefined） |
| 认证 | 登录页、注册页 | 有问题 M3（注册回登录残留校验错误）、M1（未登录 SSE 401） |

### 管理后台（真实后端，桌面，导航点击逐页）— 32 页全部正常渲染

管理概览、用户管理、用户详情、个性化配置、组织管理、安全管控、用户终端、模型管理、数字员工、AI 资产管理、版本中心、Agent 平台、知识库管理、评估与发布门禁、LLM 配置状态、订阅与用量、数据统计、日志审计、网页发布、商家成本配置、客服政策库、店铺设置、自动化任务、运行记录、系统健康与备份、备份与恢复、开放平台、集成管理、通知连接器、项目连接器、数据源与连接器、店铺与渠道。

例外：版本中心加载期指标闪 0（M5）；全站 hash 后退失效（M2）。

### Mock 模式（Pages 展示）— 多数正常，undefined 集群

运营端 20 页 + 团队 10 Tab + 任务中心子页（新建任务/专家套件/技能/连接器/定时任务/IM 频道）+ 管理后台 32 页均可渲染、无 pageerror。问题：任务中心 undefined + 桌面溢出（S1，仍存在）；模型管理/数据统计/日志审计 undefined、¥NaN（M4，扫荡中已修复）；今日待办「已耗时 未知」（L1，已有人修）。

### 核心动线验证

| 动线 | 结果 |
|---|---|
| 错误密码登录 | 正常：友好文案「用户名或密码错误」，无状态码外泄 |
| 空表单登录校验 | 正常：字段级提示 |
| 注册新用户 → 回登录 → 登录 | 注册成功；回登录页残留校验错误（M3）；新账号可登录 |
| 运营账号访问管理后台 | 正常拦截：403 角色不匹配页 |
| 选品 查竞品（真实） | 正常：23 个聚类候选、带价 42 条、结论门禁文案完整；按钮在自动查询期间 disabled 约 10s（L5） |
| 选品 → 手工录入候选 / 深度分析跳转 | 正常 |
| 上架物料生成（真实+Mock） | 正常 |
| 客服分流生成草稿 → 批准 | 正常（真实+Mock 均批准成功） |
| 待批准集合批准 | 正常 |
| 深度分析提交 | 正常 |
| 经营复盘 | 正常（生成约 9s） |
| 按钮探针（刷新/查询/筛选类，28 组） | 均有响应（状态变化或发出请求）；静态扫描无 noop onClick；未发现死按钮 |
| SSE 实时连接 | 流式代理下「实时数据已连接」正常；未登录时 401 重连（M1） |

## 问题清单

### S1（严重）Mock 任务中心总览 undefined + 桌面横向溢出 109px

- 页面：Mock 模式 Agent 团队中心 → 任务中心（含其全部子页顶部指标卡）
- 复现：静态托管打开运营端 → 演示账号登录 → Agent 团队 → 任务中心
- 现象：指标卡显示「共 undefined 个任务」「undefined/undefined」（专家套件/可用技能/定时任务/IM 绑定）；1280 桌面出现页面级横向滚动条，scrollWidth=1389（溢出 109px）。溢出元凶即文本节点 "undefined/undefined"（right=1389）撑破 MetricCard 且不换行。
- 截图：mock-team-tab-任务中心-任务中心.png、mock-team-tab-任务中心-overflow.png、mock-team-tab-任务中心-recheck.png（08:29 构建复检仍在）
- 根因：`frontend/src/mock/handlers.ts:3292` 的 `/api/taskcenter/overview` 返回扁平数字（`suites: <number>`），而前端 `components/taskcenter/api.ts` Overview 类型与真实后端（`backend/app/services/task_center.py:1739`）均为嵌套 `{total, enabled}`。Mock 契约漂移。防御面：`components/taskcenter/TaskCenter.tsx:60-65` 直接模板拼接未做空值兜底；MetricCard 值文本无 truncate/break。
- 修复建议：Mock handler 改为嵌套结构对齐真实后端；MetricCard 值加 `break-all/truncate` 防御。

### B1（严重，后端根因/前端症状）热点热度解析 TypeError → 四接口 500

- 症状：巡检中段真实模式今日待办/热点日报/经营复盘大面积降级（移动端今日待办文本仅 236 字、热点日报 131 字），控制台 `Failed to load resource: 500`。
- 报错原文（后端日志）：`File "backend/app/services/hotspots.py", line 34, in _heat / TypeError: can only concatenate str (not "int") to str`；受影响接口 `/api/hotspots`、`/api/overview/bootstrap`、`/api/dashboard/summary`、`/api/reports/daily`。
- 根因：真实源热度字符串（如「144 万热度」）未稳健解析即参与运算，一条坏记录打挂整个热点链。前端表现：友好降级为空状态（无白屏、无异常外抛），但今日待办核心区基本空白。
- 修复状态：并行线已于 08:17 UTC 改写为 `_numeric()` 稳健解析（万/亿/千后缀、逗号、回退默认值）；重启后端后四接口均 200，前端复检恢复。残留：后端冷启动后首个 bootstrap 约 70s（同步刷新热点源），首屏长时间加载，建议预热/异步化（归线1）。
- 截图：real-mobile-ops-today-今日待办.png、real-mobile-ops-hotspots-热点日报.png（500 时期）；real-mobile-recheck-今日待办.png（修复后）。

### M1（中）未登录即建 SSE 连接，登录页 401 重连风暴

- 页面：运营端/管理后台登录页（未登录停留）
- 复现：打开登录页停留 12s → 4 次 `GET /api/live/events 401`，控制台 4 条 `Failed to load resource: 401`，按 1s→15s 退避无限重试。
- 根因：`frontend/src/App.tsx:123` 在会话判断（`if (!session) return <LoginPage/>`）之前无条件调用 `useLiveSnapshot()` → `live/client.ts:66` 直接 `new EventSource('/api/live/events')`，未做登录态门控。AdminApp 同样路径经 AppShell 外层 hooks 触发（登录页亦见 401）。
- 影响：控制台噪音、无效请求、与登录限流/审计噪音叠加；登录成功瞬间也有一发 401。
- 修复建议：LiveClient.start 前校验 session 存在；401 时停止重试直至登录态变化。

### M2（中）路由不进 URL：管理后台后退/改 hash 无效，运营端刷新丢页面

- 复现（管理后台）：用户管理 → 日志审计 → 浏览器后退：URL hash 变回 #users，但页面仍停留在日志审计（截图 real-flow-admin-back-button.png）；手动改 hash=#costs 页面不导航（real-flow-admin-hash-manual.png）。
- 根因：`AdminApp.tsx:56-65,120` 只在挂载时读 hash、导航时写 hash，全仓无 `hashchange` 监听（仅 list-kit 有局部监听）。
- 复现（运营端）：订单管理页刷新 → 回到今日待办（real-flow-ops-refresh.png）；后退直接离开 SPA。运营端 route 纯 useState，未同步 URL。
- 修复建议：AdminApp 加 hashchange 监听回写 route；运营端至少把 route 同步到 hash 以支持刷新/分享/后退。

### M3（中）注册成功回登录页残留校验错误

- 复现：登录页先空提交（触发「请输入用户名/密码」）→ 立即注册 → 注册成功自动回登录页：用户名已回填，但红字「请输入用户名」「请输入密码」仍在（截图 real-flow-register-result.png、real-flow-register-stale-sequence.png）。
- 根因：`components/LoginPage.tsx` 的 onRegistered 只 setUsername/setPassword/setRegisteredName/setSubmitError，未 `setErrors({})`；切到注册模式时也未清 errors。
- 修复建议：onRegistered 与模式切换时清空 errors。

### M4（中）Mock 模型管理/数据统计/日志审计 undefined 与 ¥NaN

- 08:08 构建现象：模型管理「提供商预设 undefined / 代表模型 undefined 个」；数据统计「全部用户 undefined」「¥NaN」「NaN 次」；日志审计「敏感 undefined 条」（截图 mock-admin-models-模型管理.png、mock-admin-gov-stats-数据统计.png、mock-admin-audit-日志审计.png）。
- 08:29 构建复检：三页均已干净（mock-admin-模型管理-recheck.png 等）。判定为并行线已修复 Mock 契约；协调者合并时请确认 handlers.ts 当前版本即修复版并重新构建 Pages。

### M5（中）版本中心加载期指标闪 0 + 接口慢

- 现象：进入版本中心后约 15s 内指标卡显示「版本化资产 0 / 待审批发布 0 / 草稿版本 0 / 源内容漂移 0」，随后才变 89（截图 real-admin-versions-check.png）。0 与真实空数据不可区分，用户会误判无资产。
- 根因：`components/VersionCenter.tsx` 数据未到时以 0 占位渲染 MetricCard（无骨架/加载态区分）；后端版本聚合接口慢（归线1 性能）。
- 修复建议：加载期用 Skeleton 或「—」，禁止以 0 冒充已加载。

### M6（中）发版后已打开会话懒加载 chunk 404 无自愈

- 现象：巡检中并行线重建 dist 后，已登录移动会话切页全部落入 ErrorBoundary「这个页面暂时打不开」（截图 real-mobile-ops-today-今日待办.png 08:08 批次），控制台 `TypeError: Failed to fetch dynamically imported module:.../ResidentAgentCard-CutvvSFR.js`（404）。点「重试」仍用旧 chunk 映射必再失败，只有「刷新页面」可恢复。
- 根因：React.lazy chunk 哈希变更后旧会话无 chunk-load-error 自动刷新兜底。
- 修复建议：ErrorBoundary/lazy 包装识别 chunk 加载失败时自动整页刷新一次（带防循环标记）；ErrorBoundary「重试」对 chunk 错误应等同刷新。

### L1（低）「已耗时 未知」

- Mock 今日待办 TeamStatusBar 两条「进行中：Agent 执行中 已耗时 未知」（mock-ops-today-今日待办.png）。`api-rc.ts:136 fmtElapsed(null)` 返回「未知」，`TeamStatusBar.tsx:174`/`ResidentAgentCard.tsx:132` 拼成「已耗时 未知」。按分工不重复改。附带：Mock 两条进行中任务同名「Agent 执行中」，信息量低。

### L2（低）待办计数口径难对账

- Mock：侧栏「今日待办 19」vs 卡片「今日待办 6 / 行动队列共 12 项 / 待批准 11」。真实：徽标 10 vs 行动队列 6 项。各数有口径标注但用户难以对账，建议统一口径或在徽标处注明构成。

### L3（低）「今日（UTC 日期）」口径

- 今日待办/团队状态条按 UTC 日期汇总并已如实标注；国内用户 0–8 点看到的是「昨日」数据。建议改 Asia/Shanghai 业务日（后端）。

### L4（低）Mock 静态环境控制台噪音

- Mock 登录页控制台有 `/api/auth/register/status 404`、`/api/live/events 404`、`/api/auth/login 501`（静态服务器返回）。功能不受影响（Mock 回退正常），但 Pages 展示版控制台不干净；Mock 传输层可短路 register/status 与 live/events。

### L5（低）慢操作反馈

- 选品页挂载即自动查竞品，「查竞品」按钮 disabled 约 10s 且无取消；经营复盘移动端 4s 时仍「正在生成经营复盘…」（桌面约 9s 完成）。均有加载文案，非卡死；建议自动查询可取消、复盘加进度阶段提示。

### L6（低）移动端宽表需横滚

- 页面级无横向溢出（见下表），但日志审计表 960px、今日行动表 716px 等在 375 宽下靠容器内横滚查看（mock-mobile-admin-audit-日志审计.png）。可用但体验差，建议移动端表格改卡片式或固定首列。

## 移动端溢出清单（375px）

页面级横向溢出（scrollWidth > innerWidth）：**无**（真实+Mock，运营 20 页 + 团队 10 Tab + 管理 32 页，part3 全量测量均为 0）。桌面仅 S1 一处 109px。

容器内横滚（页面不溢出、表格需左右滑）：

| 页面 | 表宽 | 截图 |
|---|---|---|
| Mock 今日待办 行动队列表 | 716px | mock-mobile-ops-today-今日待办.png |
| Mock 管理概览 治理事项表 | 378px | mock-mobile-admin-overview-管理概览.png |
| Mock 日志审计 审计表 | 960px | mock-mobile-admin-audit-日志审计.png |
| 真实 经营复盘 跟进行动表 | 388px | real-mobile-ops-review-经营复盘.png |

其他移动端瑕疵：团队 Tab 栏「待批准集合」按钮右缘 380px（超出 5px，Tab 栏可横滚，影响小，mock-mobile-team-tab-任务中心-任务中心.png）；移动导航抽屉、顶栏、底部 Agent 入口均正常，无遮挡死区。

## 控制台与文案总览

- pageerror：全程 0。
- console error：仅网络类（401 SSE、404 chunk、500 热点链、Mock 静态 404/501），无 JS 运行时错误。
- 白屏：无（chunk 404 时为友好 ErrorBoundary 页，非白屏）。
- 占位残留：UI 文案无 lorem/TODO/FIXME；undefined/NaN 仅 Mock 契约漂移集群（S1、M4）；无 [object Object]、Invalid Date。
- 静态扫描：无 noop onClick、无 alert/console.log 残留；AutomationPanel 开关 disabled 为只读设计且有文案说明，非死按钮。

## 环境说明（非产品问题）

- 巡检中 /tmp tmpfs（512M）被并行线测试分片占满，导致一轮登录 500（`sqlite3.OperationalError: database or disk is full`，截图 real-flow-admin-hash-fail.png）；已迁移测试 DB 至 workspace 后恢复。前端对该 500 的提示为友好文案「服务内部错误…提供请求编号」，表现正确。
- 首轮代理未流式转发 SSE 造成「实时连接已断开」假象，改流式代理后验证 SSE 本身正常；报告已剔除该伪影。

## 截图目录

`backend/evidence/bugsweep-line2-shots/`（85 张）：问题页与关键动线均有图，命名含模式-页面。原始巡检数据：/tmp/bugsweep2/results*.json（会话内），results4 已落 `backend/evidence/bugsweep-line2-results4.json`。
