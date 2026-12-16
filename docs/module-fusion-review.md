# 全模块优化与融合审查清单（Codex 式工作台重写 + Freefall 集成）

> 审查线产出（2026-12-16）。背景：Agent-first 已收官（CI #76 全绿 1399 passed）；
> 本轮后端线落地 Thread/Turn+Steer+流式+会话授权，前端线按 Codex App 蓝本重写
> Agent 工作台，Freefall 线落地浏览器工具+dry-run+两级模型。本清单逐模块给出
> 处置：**融入工作台 / 合并降级为数据页 / 保留独立 / 借模式优化**。
> 判断标准：(a) 天然是线程任务的 → 融入为线程任务模板与成果落点；
> (b) 与新工作台重复的 → 合并或降级为业务数据区；
> (c) 可借 Codex/Freefall 模式（实时流、steer、dry-run 预览、会话授权）优化的 → 标注优化点。
>
> **定版（2026-12-16 11:22 用户反馈「页面拥挤」后父代理定口径，用户授权全权推进）**：
> 能力聚合到主界面、其他模块降级聚合。本清单由「待拍板」转为「定版执行」，三档标记：
> **已落地**（上一轮低风险融入 + 本轮业务页侧定版）/ **定版执行**（本轮已定结论、按线分工落地中）/
> **仍待观察**（依赖真实使用数据或后端迁移进度，不阻塞定版主线）。
> 定版五条：①五大闭环融入主界面一等入口（建议卡 + 快捷 chip，前端线在工作台实现）；
> ②九域数据页降级为「业务数据」分组二级页；③成果中心/任务与运行并入线程列表筛选，
> 待我处理并入边栏角标 + 线程内审批（深链页保留批量/历史）；④Agent 团队中心降级为辅助页
> （每 Tab 去向见下表）；⑤旧任务中心 6 子页按迁移表退役（路径与时间表见下）。

## 处置汇总

| 处置 | 运营端 | 管理端 |
| --- | --- | --- |
| 融入工作台（主界面一等入口 + 线程模板） | 五大闭环（选品决策、上架物料、客服处理、热点日报、经营复盘）在工作台主界面以建议卡 + 快捷 chip 为一等入口（前端线实现）；深度分析、订单异常巡检、价格巡检、补货建议、告警处置、活动复盘、差评归因同为线程模板。业务页只保留一行紧凑交接入口 | 0（管理端不做线程任务，保持治理平面） |
| 并入线程列表筛选 / 边栏角标 | 任务与运行→`filter=all`、成果中心→`filter=delivered`、待我处理日常审批→`filter=waiting` + 工作台边栏角标；筛选 chips 本体由前端线在工作台落地，业务页与旧链接已按契约跳转 | — |
| 合并降级为数据页 | 九域数据页收敛为单一「业务数据」分组二级页；团队中心降级为辅助页（知识库/办公能力包为一级 Tab，其余 8 Tab 为兼容迁移面板）；旧任务中心 6 子页按迁移表退役；今日页旧目标框已迁统一线程；驻场卡与团队状态条退出业务页常驻渲染；历史待批准区保留至旧队列清零 | 5 项：运行记录、LLM 配置状态、连接器三入口、用户详情、个性化配置边界 |
| 保留独立（业务数据二级页） | 16 项：今日待办数据区、通知中心、在售商品、数据导入、订单管理、售后工单、库存台账、发货记录、客户档案、评价管理、活动策划、经营告警、导出中心、操作日志、知识库（运营只读）、办公能力包 | 全部治理模块（模型/技能/Agent 配置、工具治理、评测门禁、审计、连接器、发布、用户组织安全、成本政策等） |
| 借模式优化 | 9 项：客服 steer/dry-run、物料 dry-run 预览、选品流式证据、审批会话授权、浏览器工具入口、热点流式简报、复盘流式生成、Cmd+K 全局搜索、通知事件流 | 7 项：浏览器工具分级治理、评测门禁新指标、会话授权审计、两级模型配置、运行口径统一、定时线程触发、浏览器登录态配置 |

## 运营端逐模块审查

### Agent 区（新工作台本体）

| 模块 | 处置 | 理由 | 风险/备注 |
| --- | --- | --- | --- |
| Agent 工作台（`agent`，Codex 式三栏） | 融入工作台（本体） | 线程/对话流/成果的统一主线，五大闭环的执行现场 | 前端线重写中；业务页只经深链与交接层对接，不改其内部实现 |
| 任务与运行（`agent-runs`） | 并入线程列表筛选【已落地】 | 与线程列表同源；旧路由重定向到 `#agent?filter=all`，导航不再一级露出 | 筛选 chips 本体由前端线在工作台落地（契约见对接契约节） |
| 待我处理（`agent-approvals`，ApprovalsQueue） | 并入边栏角标 + 线程内审批【已落地】 | 日常审批在工作台线程内完成，边栏角标同源计数；本页降级为深链保留面（批量审批 + 历史队列），顶部已加迁移说明与跳转按钮 | 历史待批准区为过渡兜底，清零后退役【仍待观察】 |
| 成果中心（`agent-results`） | 并入线程列表筛选【已落地】 | 旧路由重定向到 `#agent?filter=delivered`（保留 `domain` 查询）；成果在线程内预览/下载，业务页紧凑条「成果」计数直达该筛选 | `AgentResults` 组件保留在 `agent/`（前端线可复用为抽屉），路由不再独立成页 |
| 运行现场（`agent-run` 深链） | 融入工作台 | 线程首轮/续跑的执行现场，steer/审批/证据在此 | 深链契约 `#/agent/runs/{id}` 已稳定；线程深链 `#/agent/threads/{id}` 本轮补齐 |

### 今日运营

| 模块 | 处置 | 理由 | 风险/备注 |
| --- | --- | --- | --- |
| 今日待办（Overview） | 保留独立（业务数据二级页）+ 紧凑入口 | 经营指标与行动队列是商家每日数据面；「发起运营分析」目标框已迁统一线程（建线程进工作台运行现场），legacy `runTeam` 内联运行与节点抽屉退役【已落地】 | 历史运行详情抽屉保留（旧运行审批仍可处理），随旧队列清零退役【仍待观察】 |
| 团队状态条（TeamStatusBar） | 退出常驻渲染【已落地】 | 与工作台边栏状态、紧凑融入条计数重复；组件文件保留，App 不再挂载 | 一轮真实使用无回退诉求后删组件【仍待观察】 |
| 通知中心（NotificationsCenter） | 保留独立 + 借模式优化 | 通知是事件收件箱，天然独立；可借事件流模式做实时推送与已读同步 | 与顶栏 NotificationBell 数据口径需保持一致 |

### 商品中心

| 模块 | 处置 | 理由 | 风险/备注 |
| --- | --- | --- | --- |
| 选品决策（SelectionLab） | 融入工作台一等入口【定版执行】 | 闭环一：查竞品/算利润/下结论天然是线程任务；页面保留为候选数据与测算面，结论走线程模板（入场判断/候选对比），成果回落选品结论 | 页面内深度选品（分布/对比/敏感性）与线程工具能力重叠，后续收敛为工具而非页面逻辑【定版执行·后续批次】 |
| 上架物料（PipelineWorkbench + ListingMaterials） | 融入工作台一等入口【定版执行】 | 闭环二：物料生成与审批门天然是线程任务；页面保留四步数据面，生成走线程，审批门与工作台审批流对齐 | 流水线 gates 与统一 approvals 是两套审批，定版统一到 approvals（双轨审批统一第 6 项）；dry-run 预览可借 Freefall 模式先行 |
| 在售商品（ProductsCenter） | 保留独立 + 融入入口 | 商品台账是业务数据面；价格巡检/调价核对/物料优化融入为线程模板，待审调价提议保留页面内业务审批 | 调价提议（proposals）与统一 approvals 双轨，融合方向：提议由线程产出、批准走统一审批【定版执行·后续批次】 |
| 数据导入（ImportWizard） | 保留独立 | 导入是确定性数据操作，不适合 Agent 化 | 可借 dry-run 模式做导入预检预览（优化项） |

### 交易中心

| 模块 | 处置 | 理由 | 风险/备注 |
| --- | --- | --- | --- |
| 订单管理（OrdersCenter） | 保留独立 + 融入入口 | 订单台账保留；异常巡检/已选订单处理融入线程模板，页内 Order Agent 巡检横幅与线程巡检同源后可收敛 | 页内巡检（scan）与线程巡检双通道，定版保留线程巡检一条【定版执行·后续批次】 |
| 售后工单（AftersaleCenter） | 保留独立 + 融入入口 | 售后协商是业务队列；积压梳理/处置方案融入线程模板，草稿回落本页 | 与客服处理同属 support 域，模板已区分售后/咨询 |

### 库存履约

| 模块 | 处置 | 理由 | 风险/备注 |
| --- | --- | --- | --- |
| 库存台账（InventoryCenter ledger） | 保留独立 + 融入入口 | 台账/盘点/调拨/采购是确定性操作；补货建议融入线程模板 | forecast 页签已有补货建议，与线程补货产物重复 → forecast 降级为数据视图、生成走线程【定版执行·后续批次】 |
| 发货记录（shipments 页签） | 保留独立 + 融入入口 | 发货台账保留；发货异常巡检融入线程模板 | — |

### 客户中心

| 模块 | 处置 | 理由 | 风险/备注 |
| --- | --- | --- | --- |
| 客服处理（SupportDesk） | 融入工作台一等入口【定版执行】 | 闭环三：工单梳理/回复草稿天然是线程任务；页面保留工单队列与发送面，草稿生成走线程，批准后回本页发送 | 发送仍在本页业务动作（批准≠发送两步保持）；steer 可用于草稿迭代（优化项） |
| 客户档案（CustomersCenter） | 保留独立 + 融入入口 | 客户台账保留；分层跟进/话术草稿融入线程模板 | 客户标识只传 ID 进线程上下文，不传敏感原文 |
| 评价管理（ReviewsCenter） | 保留独立 + 融入入口 | 评价数据面保留；差评归因/物料修补融入线程模板 | 归因标签规则与线程工具可共用同一归因口径 |

### 营销中心

| 模块 | 处置 | 理由 | 风险/备注 |
| --- | --- | --- | --- |
| 活动策划（MarketingCenter） | 保留独立 + 融入入口 | 活动台账/优惠向导保留；活动复盘/优化方案融入线程模板 | 广告诊断页签可借浏览器工具取数（优化项，needs_config 时诚实空状态） |

### 市场洞察

| 模块 | 处置 | 理由 | 风险/备注 |
| --- | --- | --- | --- |
| 热点日报（HotspotBrand + HotspotList + BrandPanel） | 融入工作台一等入口【定版执行】 | 闭环四：热点简报/转选品天然是线程任务；页面保留日报数据面，简报生成走线程并回落 | 品牌观察真实数据未接入时保持诚实空状态，不生成竞品结论 |
| 经营告警（AlertsCenter） | 保留独立 + 融入入口 | 告警规则与台账保留；告警扫描/高级别处置融入线程模板 | 告警「转待办」与线程处置双通道，定版收敛为线程处置【定版执行·后续批次】 |

### 数据分析

| 模块 | 处置 | 理由 | 风险/备注 |
| --- | --- | --- | --- |
| 经营复盘（BusinessReview + HypothesesPanel） | 融入工作台一等入口【定版执行】 | 闭环五：周复盘/动作清单/异常归因天然是线程任务；页面保留指标与结论数据面，复盘报告走线程并回落 | 页内规则归纳结论与线程复盘结论需标注来源，避免双结论冲突 |
| 导出中心（ExportCenter） | 保留独立 | 确定性导出操作 | 成果导出与业务导出入口可互链 |
| 操作日志（ActivityTimeline） | 保留独立 | 审计型数据面 | 与管理端审计日志口径对齐（run_id 关联） |

### Agent 团队中心（TeamCenter，10 个 Tab）

| 模块 | 处置 | 理由 | 风险/备注 |
| --- | --- | --- | --- |
| 团队总览（overview） | 迁移面板【已落地】 | 新家：工作台边栏状态（状态点 + 待处理角标）；角色治理归管理后台「数字员工」。面板按钮直达两处，旧总览可展开保留 | 退役：工作台边栏状态经一轮真实使用确认后删旧视图 |
| 任务中心（tasks，taskcenter 6 子页） | 迁移面板【已落地】 | 6 子页去向：新建任务→工作台 composer；定时→管理后台「自动化任务」；技能→管理后台 Agent 平台注册表；套件→工作台线程模板（五大闭环建议卡）；连接器→管理后台集成管理；IM→管理后台集成管理。旧中心保留在面板展开区 | 退役时间表见下「旧任务中心退役路径」 |
| 办公能力包（office，OfficePack） | 保留为辅助页一级 Tab【已落地】 | 办公能力是工具面而非任务面 | 后续可作为线程工具目录在工作台内呈现【仍待观察】 |
| 待批准集合（approvals） | 迁移面板【已落地】 | 不再重复挂载 ApprovalsQueue；日常审批去工作台 `filter=waiting`，批量/历史去待我处理深链页 | — |
| 协作流水线（pipelines） | 迁移面板【已落地】 | 执行归工作台线程计划清单；定义治理归管理后台 AI 资产管理。旧视图可展开保留 | 退役：管理端资产面承接定义后删旧视图 |
| 协作图（graph，AgentGraph） | 迁移面板【已落地】 | 协作图在工作台运行现场内（与证据/审批同屏）。旧视图可展开保留 | 退役：运行现场协作视图确认后删旧视图 |
| 运行回放（replay） | 迁移面板【已落地】 | 回放在运行现场事件流；带 runId 时面板按钮直达该运行现场。旧回放可展开保留 | 退役：事件流回放确认后删旧视图 |
| 深度分析（analysis，AnalysisStudio） | 融入工作台 + 历史保留【已落地】 | 新分析走工作台线程模板（多专家 + 证据链）；面板默认展开分析历史与旧分析面，深链种子（`goAnalysis`）不被折叠挡住 | 旧分析面随历史结论迁入成果筛选后退役【仍待观察】 |
| 知识库（knowledge，KnowledgePanel） | 保留为辅助页一级 Tab（默认落地）【已落地】 | 运营侧知识只读面，与管理端知识库管理分工明确 | 线程引用知识时回链本页条目 |
| 我的运行（runs，MyRuns + RunningTasks） | 迁移面板【已落地】 | 运行列表并入工作台线程列表筛选；面板默认展开历史运行与选品结论回填查询 | 历史回填查询迁入成果筛选后退役【仍待观察】 |
| 驻场卡（ResidentAgentCard） | 退出业务页常驻渲染【已落地】 | 等待/成果计数由紧凑融入条一行承载，详情在工作台；组件文件保留，App 不再挂载，消除双条叠加 | legacy 一键批准通道随旧队列清零一并退役【仍待观察】 |
| 浮动页面助手（AgentEntry） | 保留独立（快捷通道） | 任意页面的快捷交接；与融入条共用交接层与模板库，Agent 区页面隐藏避免双入口 | 与紧凑融入条二选一的长期评估【仍待观察】 |

### 全局组件

| 模块 | 处置 | 理由 | 风险/备注 |
| --- | --- | --- | --- |
| 全局搜索（GlobalSearch） | 保留独立 + 借模式优化 | 借 Codex Cmd+K 模式：搜索结果直达线程/运行/业务对象 | 与工作台 Cmd+K 需统一快捷键与结果口径 |
| 通知铃铛 / 渠道切换 / 连接设置 | 保留独立 | 全局基础设施 | — |
| KpiCard（无引用） | 合并降级（死代码） | 全仓零引用 | 退役确认后同批删除【仍待观察】 |

## 管理端逐模块审查（治理控制台）

管理端定位不变：治理平面，不承载线程任务。融合方向是把新能力（浏览器工具、
dry-run、两级模型、会话授权、流式/steer 指标）纳入治理面。

| 模块 | 处置 | 理由 | 风险/备注 |
| --- | --- | --- | --- |
| 管理概览（overview + GovMetricsStrip） | 保留独立 + 借模式优化 | 治理指标总览；可增线程/steer/授权指标卡 | 指标口径与运营端 workspace 同源 |
| 用户管理 / 用户详情 / 个性化配置 | 保留独立（合并候选） | 用户治理保留；用户详情可抽屉化并入用户管理，个性化与店铺设置边界需厘清 | 管理端合并排期【仍待观察】 |
| 组织管理 / 安全管控 / 用户终端 | 保留独立 | 组织与安全治理 | 会话授权（session_grants）的安全策略归口在此（优化项） |
| 模型管理（ModelProvidersAdmin） | 保留独立 + 借模式优化 | 增两级模型（PLANNER/DECIDER）配置与回退标注 | 未配置 decider 时诚实标注单模型回退 |
| LLM 配置状态（llm） | 合并降级（候选） | 与模型管理信息重叠 | 并入模型管理状态区【仍待观察】 |
| 数字员工（gov-employees） | 保留独立 | Agent 角色治理，与运营端团队总览降级后在此收口 | — |
| AI 资产管理（gov-assets） | 保留独立 | 提示词/技能资产治理 | 线程模板（五大闭环）应在此登记版本 |
| 版本中心（versions） | 保留独立 | 配置快照与版本治理，运行钉住版本 | 线程模板版本纳入同一版本面 |
| Agent 平台（platform，MCP/Skill/工具治理） | 保留独立 + 借模式优化 | 工具治理主面；增浏览器工具分级（read/commit）、域名白名单、dry-run 试调用 | 浏览器工具默认关、写动作必经审批，与运营端入口联动 |
| 知识库管理（knowledge） | 保留独立 | 知识治理，与运营只读面分工 | — |
| 评估与发布门禁（eval） | 保留独立 + 借模式优化 | 增 steer 生效延迟、流式首 token、dry-run 零副作用三项门禁指标 | 指标须实测落证据，不造假 |
| 订阅与用量 / 数据统计 | 保留独立 | 用量与成本治理 | 两级模型记账沿用预算口径 |
| 日志审计（audit） | 保留独立 + 借模式优化 | 增 session_grant 创建/撤销/使用事件与 thread_id 关联 | 审计事件来自后端事件流，不另造日志 |
| 网页发布（gov-publish） | 保留独立 | 发布治理 | — |
| 商家成本配置 / 客服政策库 / 店铺设置 | 保留独立 | 业务参数治理，线程结论引用时标注版本 | 默认值须标「默认·待确认」 |
| 自动化任务（automation） | 保留独立 + 借模式优化 | 定时触发与线程调度对齐（旧任务中心 schedules 的迁移落点） | 触发产出走统一线程，不走旧队列 |
| 运行记录（runs，RunsPanel） | 合并降级（候选） | 与运营端任务与运行重复视图 | 管理端保留治理视角（全用户/审计），运营视角已收敛到工作台【已落地】；管理端保留治理视角 |
| 系统健康与备份 / 备份与恢复 | 保留独立 | 运维治理 | — |
| 开放平台 / 集成管理 / 通知连接器 / 项目连接器 / 数据源与连接器 / 店铺与渠道 | 保留独立（合并候选） | 连接器治理保留；三处连接器入口可合并为一个连接器中心；浏览器工具登录态配置归口于此（needs_config 诚实空状态） | 管理端合并排期【仍待观察】；密钥只存 env 变量名 |

## 借 Codex/Freefall 模式的优化点（跨模块）

1. **steer 插话**：客服草稿迭代、上架物料修改、选品方向调整——业务页融入条建线程后，
   在运行现场 steer 修正，不必重建任务。落点：工作台（前端线已实现），业务页无需改动。
2. **dry-run 预览**：上架物料、调价提议、数据导入、浏览器写动作——先产预览 artifact，
   零副作用有测试证明后才允许批准执行。落点：物料/商品/导入页的批准前预览（后续轮次）。
3. **会话授权（两级安全）**：高频低风险 commit 工具（如客服草稿落库）在本线程内
   一次授权、后续免批；授权管理在工作台，策略归口管理端安全管控，审计落事件流。
4. **流式输出**：选品证据、热点简报、复盘报告生成过程流式可见；无原生流 provider
   不造假 delta（后端线已约束）。
5. **浏览器工具**：商品/订单页「打开商家后台核价/核单」入口——域名白名单、截图取证、
   写动作审批、登录态缺失 needs_config。入口位置与白名单归属【仍待观察】，随 Freefall 治理面一并定。
6. **Cmd+K**：全局搜索与工作台命令面板统一，结果直达线程/运行/业务对象。

## 本轮已落地（低风险融入）

| 落地项 | 内容 | 文件 |
| --- | --- | --- |
| 交接层 | `createThreadHandoff`：优先 `POST /api/agent/threads`（title+结构化 context），404/405/501 回退 `createAgentTask`；域匹配/产物 kind/模板库单一真源；深链助手 | `frontend/src/components/agentHandoff.ts` |
| 业务页融入条 | 顶部「让 Agent 处理」：模板一键建线程、自定义指令、待我处理计数、成果回落；带当前筛选/选中对象 ID | `frontend/src/components/AgentHandoffBar.tsx` + 14 个业务页接入（选品/上架/商品/订单/售后/库存/客户/评价/客服/营销/热点/告警/复盘/今日） |
| 成果回落 | 本域最近成果（workspace.delivered 产物，域 kind 优先）在业务页可达，点击进运行现场；全部成果去成果中心 | 同上（`loadDomainAgentSummary`） |
| 待我处理统一 | 导航角标 = 历史队列 + workspace 等待（与待我处理页两区同源）；今日页指标同口径；待我处理页支持 `?domain=` 域过滤；融入条计数同源 | `frontend/src/App.tsx`、`Overview.tsx`、`ApprovalsQueue.tsx` |
| 浮动入口收敛 | AgentEntry 改用同一交接层/模板库；Agent 区页面隐藏浮动按钮避免双入口 | `frontend/src/components/AgentEntry.tsx`、`App.tsx` |
| 驻场卡去重 | 域匹配改为引用交接层真源 | `frontend/src/components/ResidentAgentCard.tsx` |
| 路由兼容 | 新增别名（workspace/runs/tasks/approvals/results/dashboard→新页；task-center/office→团队中心 Tab）；线程深链 `#/agent/threads/{id}` 解析并存 sessionStorage；旧路径全部保留 | `frontend/src/App.tsx` |
| 紧凑融入条（定版去拥挤） | 默认一行：域标签 + 首选模板 chip + 待处理/成果计数 + 展开按钮；自定义指令、其余模板、成果回落、批量审批入口收进展开区。待处理→工作台 `filter=waiting`，成果→`filter=delivered`（均带 domain） | `frontend/src/components/AgentHandoffBar.tsx`、`agentHandoff.ts`（`openWorkbenchFilter`） |
| 导航定版 | 工作台为唯一一等入口并承载待处理角标（历史队列 + 统一 Agent 等待同源）；九域收敛为单一「业务数据」分组；任务与运行/成果中心/待我处理不再一级露出；辅助组只留「知识库 · 办公能力」 | `frontend/src/App.tsx`（navGroups） |
| 路由定版重定向 | agent-runs/runs/tasks→`agent?filter=all`；agent-results/results→`agent?filter=delivered`（保留 domain）；task-center/taskcenter→`agent?filter=all`；首屏与 hashchange 双路归一；筛选存 sessionStorage 供工作台消费 | `frontend/src/App.tsx`（`legacyRedirectTarget`） |
| 团队中心降级 | 一级 Tab 只留知识库/办公能力包（默认落知识库）；其余 8 Tab 为兼容迁移面板（说明新家 + 直达按钮 + 旧视图可展开保留）；待批准集合不再重复挂载队列 | `frontend/src/components/TeamCenter.tsx` |
| 待我处理页定版 | 保留深链与域过滤；顶部加「已并入工作台审批」说明与「去工作台处理」按钮；批量审批与历史队列保留 | `frontend/src/App.tsx`（approvals 分支） |
| 双条去重 | 驻场卡与今日团队状态条退出业务页常驻渲染（组件保留），业务页顶部只剩紧凑融入条一行 | `frontend/src/App.tsx` |
| 今日目标框迁移 | 「发起运营分析」改走统一线程（`createThreadHandoff` → 工作台运行现场）；legacy `runTeam` 内联运行、节点点亮抽屉退役 | `frontend/src/components/Overview.tsx` |

## 对接契约（供父代理/并行线）

- **建线程**：`POST /api/agent/threads`，body = CreateTaskRequest 口径 + `title`；
  响应 `{thread_id, task_id, run_id, turn_index, status, version, next_action}`（后端已落地）。
  业务页交接层在端点不可用时回退 `/api/agent/tasks`，回执含 `via` 标记通道。
- **上下文 schema**：`context.domain`（业务域）、`context.resource_ids`（选中对象 ID 数组）、
  `context.time_range={kind:'last_days',days}`、`context.selection={route, ...页面筛选快照}`；
  约束默认 `allow_external_send/allow_purchase/allow_listing=false`。
- **深链**：运行 `#/agent/runs/{run_id}`；线程 `#/agent/threads/{thread_id}`（App 存
  `sessionStorage['cp:agent-thread-id']`，工作台已消费）；待我处理域过滤
  `#agent-approvals?domain={domain}`。
- **线程列表筛选（定版契约，前端线在工作台落地 chips）**：`#agent?filter=all|waiting|delivered`
  可带 `&domain={domain}`；hash 为真源，App 另存
  `sessionStorage['cp:agent-list-filter']` 与 `['cp:agent-list-filter-domain']` 供工作台首帧消费
  （与线程深链同一机制）。`waiting` = 等待补充 + 等待批准；`delivered` = 已交付成果；
  `all` = 全部线程。业务页紧凑条与全部旧路由重定向已按此契约跳转。
- **待处理口径**：统一 Agent 等待 = `workspace.waiting_input + waiting_approval`（按域用
  `DOMAIN_MATCH` 过滤，无 domain 的历史运行按相关计入）；导航角标 = 历史队列
  （live `approvals_total + awaiting_approval` 或 bootstrap 汇总）+ 统一 Agent 等待，
  与待我处理页「统一审批 + 历史待批准」两区一一对应。
- **成果口径**：`workspace.delivered` 运行的 `listArtifacts` 产物，域 kind 优先
  （`ARTIFACT_KINDS_BY_DOMAIN`），过滤后为空时回退展示全部 kind，避免有成果不可见。

## 定版执行与退役路径（原待拍板 11 项的定版结论）

1. **Agent 团队中心降级**【已落地】：导航一级入口移除，降级为辅助页「知识库 · 办公能力」；
   10 Tab 去向见运营端审查表（知识库/办公能力包保留为一级 Tab，其余 8 个为迁移面板）。
2. **旧任务中心退役**【定版执行】：6 子页迁移落点——新建任务→工作台 composer（已落地，
   `#task-center` 重定向工作台）；定时→管理后台自动化任务；技能→管理后台 Agent 平台注册表；
   套件→工作台线程模板；连接器/IM→管理后台集成管理。时间表：①本轮：旧中心保留在迁移面板
   展开区、导航与深链已指向新家；②管理端三落点（自动化/Agent 平台/集成管理）经真实使用确认
   承接后，删除 taskcenter 6 子页与 `/api/taskcenter/*` 调用；③删除后 `#task-center` 继续
   重定向工作台，不 404。后端 taskcenter 接口退役与前端删除同批（后端线排期）。
3. **今日页旧目标框迁移**【已落地】：改走统一线程，legacy 内联运行退役（见已落地表）。
4. **驻场卡退役**【已落地第一步】：退出常驻渲染；legacy 通道与一键批准随旧队列清零删组件
   【仍待观察】。
5. **历史待批准区退役**【仍待观察】：旧队列清零后下线 ApprovalsQueue 历史区与
   `/api/team/approvals`；清零前保留（真实数据不丢）。
6. **双轨审批统一**【定版执行】：方向定版为产出走线程、批准走统一审批、业务页只做数据面；
   上架流水线 gates、商品调价 proposals、告警转待办三处按域逐个迁移（每域迁移需后端
   产出通道对齐，属后续批次，不阻塞本轮定版主线）。
7. **导航重组**【已落地】：工作台 + 业务数据 + 辅助三层；今日待办保留为业务数据二级页
   （与工作台首页不合并：数据面与对话面分工）；任务与运行降级为线程列表筛选。
8. **管理端合并**【仍待观察】：运行记录治理视角收口、LLM 配置状态并入模型管理、
   连接器三入口合并、用户详情抽屉化——管理端治理合并另行排期，不阻塞运营端定版。
9. **浏览器工具业务入口**【仍待观察】：商品/订单页商家后台操作入口位置、域名白名单与
   登录态配置归属（管理端连接器中心），随 Freefall 治理面一并定。
10. **成果中心域过滤**【已落地】：以 `#agent?filter=delivered&domain=` 契约替代原
    `#agent-results?domain=`，旧链接自动重定向并保留 domain。
11. **死代码清理**【仍待观察】：KpiCard 等零引用组件、驻场卡/状态条组件文件，
    在各自退役确认后同批删除。

## 仍待观察（汇总）

- 工作台筛选 chips 与五大闭环建议卡/chip 的真实使用效果（前端线落地后观察一轮）。
- 历史待批准旧队列清零进度（决定历史区与 legacy 通道退役时点）。
- 双轨审批三域迁移的后端对齐进度。
- 管理端五项合并、浏览器工具业务入口、死代码清理的排期。
- 浮动页面助手与紧凑融入条的长期二选一。

## 风险与验证

- 线程端点为本轮新落地：交接层对 404/405/501 与网络失败回退 tasks 通道，
  其余错误如实抛出，不静默降级掩盖校验/权限问题。
- 域过滤依赖运行 `domain` 字段；历史无 domain 运行按「可能相关」计入，
  过渡期本域计数可能偏多（与驻场卡既有口径一致，宁多报不漏报）。
- 导航角标为历史队列与统一 Agent 等待相加：若后端后续把统一运行镜像进旧队列，
  需复核是否双计（当前两区为不同集合，待我处理页分区展示）。
- 融入条每页一次 workspace 拉取 + 事件刷新，产物回落最多拉 6 个运行的产物，
  成本可控；统一服务不可用时仅融入条降级，业务页不受影响。
- 验证：`npm run build`（tsc + vite）通过；`grep -rl localhost:8000 dist/assets/` 无命中。

## 附录：路由兼容核验表（定版轮，43 条全过）

核验方法：镜像 `App.tsx` 的 `parseHashRoute` + `legacyRedirectTarget` + hashchange 归一逻辑
逐条求落地路由，并断言落地路由在 `ROUTE_KEYS` 内且 App 有渲染分支（脚本 /tmp/route-verify.mjs，
结果如下）。别名类（approvals/workspace/dashboard）路由落地正确、hash 不改写（既有行为）。

| 输入 hash | 最终 hash | 落地路由 | 结果 |
| --- | --- | --- | --- |
| `#agent` | `#agent` | agent | ✓ |
| `#agent?filter=all` | `#agent?filter=all` | agent | ✓ |
| `#agent?filter=waiting` | `#agent?filter=waiting` | agent | ✓ |
| `#agent?filter=delivered&domain=selection` | `#agent?filter=delivered&domain=selection` | agent | ✓ |
| `#/agent/runs/run_123` | `#/agent/runs/run_123` | agent-run | ✓ |
| `#/agent/threads/th_456` | `#/agent/threads/th_456` | agent | ✓ |
| `#agent-runs` | `#agent?filter=all` | agent | ✓ |
| `#runs` | `#agent?filter=all` | agent | ✓ |
| `#tasks` | `#agent?filter=all` | agent | ✓ |
| `#agent-results` | `#agent?filter=delivered` | agent | ✓ |
| `#results` | `#agent?filter=delivered` | agent | ✓ |
| `#agent-results?domain=support` | `#agent?filter=delivered&domain=support` | agent | ✓ |
| `#agent-approvals` | `#agent-approvals` | agent-approvals | ✓ |
| `#agent-approvals?domain=orders` | `#agent-approvals?domain=orders` | agent-approvals | ✓ |
| `#approvals` | `#approvals`（别名） | agent-approvals | ✓ |
| `#workspace` | `#workspace`（别名） | agent | ✓ |
| `#dashboard` | `#dashboard`（别名） | today | ✓ |
| `#task-center` | `#agent?filter=all` | agent | ✓ |
| `#taskcenter` | `#agent?filter=all` | agent | ✓ |
| `#office` | `#office` | team（办公能力包 Tab） | ✓ |
| `#analysis` | `#analysis` | team（深度分析迁移面板） | ✓ |
| `#knowledge` | `#knowledge` | team（知识库 Tab） | ✓ |
| `#team` | `#team` | team | ✓ |
| `#today` `#selection` `#listing` `#products` `#orders` `#aftersale` `#inventory` `#shipments` `#customers` `#support` `#reviews` `#marketing` `#hotspots` `#alerts` `#review` `#notifications` `#exports` `#imports` `#activity` | 同输入 | 各业务数据二级页 | ✓（19 条） |
| `#unknown-legacy-path`（未知旧路径） | 同输入 | agent（兜底，不白屏） | ✓ |

结论：旧路径全部有确定落地、无 404/白屏；重定向目标（工作台筛选、待我处理深链页、
团队中心辅助页）均存在渲染分支。
