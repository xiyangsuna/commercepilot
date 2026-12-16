# CommercePilot Agent-first 平台改造技术方案

- 日期：2026-12-15
- 状态：已实施（2026-12-15，P0/P1/P2 全量落地，见文末「实施记录」）；2026-12-16 后续轮次「Codex 式工作台重写 + Freefall 集成」在本方案骨架上演进（Thread/Turn、steer、真实回答链路、两级模型、MCP 暴露），见 `docs/codex-workbench-freefall.md`
- 范围：运营端交互、后端 Agent 运行时、任务与事件协议、工具执行、人工控制、结果交付及验收
- 不在本轮范围：更换技术栈、重建电商业务系统、通用代码执行沙箱、无人值守对外发布

## 1. 核心判断与推荐方向

**不是给现有后台再加一个聊天窗口，而是让 Agent 承担“从经营目标到可验收结果”的任务主线。**

当前平台已经有规划器、工具循环、LangGraph、Critic、审批和回放，但用户首先看到的是业务菜单、数据列表和若干 Agent 卡片。执行过程分散在团队运行、分析链、循环、流水线、任务中心等不同入口中，无法持续回答：

1. 我交代的目标是什么，Agent 是否理解正确？
2. Agent 准备怎么做，哪些步骤需要我决定？
3. 当前谁在执行，调用了什么真实工具，得到哪些证据？
4. 为什么补查、停止或转交另一个专家？
5. 哪些结果已经形成，哪些动作尚未执行？
6. 我补充条件、批准、暂停或取消后，系统如何继续？

推荐产品定位：**电商经营 Agent 工作台 + 可信执行控制平面**。

主交互改成：

```text
经营目标 → 理解/澄清 → 可编辑计划 → 专家执行与取证 → Critic 校验
        → 结果/动作预览 → 人工批准 → 受控执行 → 业务回执 → 复盘沉淀
```

业务页面仍然保留，但成为 Agent 的数据来源、上下文入口和结果落点，而不是必须由用户逐页手工串联的流程。

### 1.1 三条优先级

| 优先级 | 要做的事 | 不应替代它的表面工作 |
|---|---|---|
| P0 | 统一任务、计划、运行、事件和结果语义，做出一个真正闭环 | 更多 Agent 名称、在线灯、聊天气泡 |
| P1 | 能补充条件、恢复、审批、取消，并看见真实工具与证据 | 假百分比进度、预写“正在思考”文案 |
| P2 | 多专家按任务需要协作，技能与记忆真正改变执行行为 | 固定让全部专家轮流发言 |

## 2. 当前实现与关键缺口

以下依据本次读取的代码，不把历史文档中的统计数字当作当前实测结果。当前本机已接通 PostgreSQL、Redis/Arq 和 Qoder CLI，基础设施不是本轮主要矛盾。

### 2.1 已具备、应继续复用的能力

| 能力 | 当前代码依据 | 本轮定位 |
|---|---|---|
| LLM / 规则双执行器 | `backend/app/agents/runtime.py:156` 的 `LLMExecutor` | 专家节点执行，继续复用确定性计算和证据约束 |
| 自主规划与工具循环 | `backend/app/agents/loop_engine.py:306`、`:1306` | 开放任务推理内核，不另造第二套 ReAct 引擎 |
| 证据去重、充分性检查、Critic | `loop_engine.py:156`、`:220`、`:1089` | 作为结果可信度基础，补齐持久化与产品解释 |
| LangGraph 审批和 checkpoint | `backend/app/agents/graph.py:104`、`:127`；`pipeline_graph.py:179`、`:322` | 任务生命周期、人工等待、断点恢复骨架 |
| 多专家并行分析 | `backend/app/agents/analysis_chain.py:988` | 复用专家逻辑，升级为任务级可观察的子运行 |
| 工具权限、超时、重试、审计 | `backend/app/tools_robust.py:35`、`:145` | 统一工具执行入口，补资源授权与副作用约束 |
| 技能与上下文工程 | `backend/app/skills_registry.py:31`、`:51`；`context.py:107` | 按任务加载、版本固定、注入防御与证据压缩 |
| 任务中心、团队总览、业务驻场入口 | `task_center_router.py:191`；`services/team.py:666`；`frontend/src/components/TeamCenter.tsx:59` | 整合为 Agent 主工作台，不再新增平行产品入口 |
| 事件与运行回放 | `backend/app/sse.py:225`；`LoopRoundsView.tsx:78` | 保留监控用途，建设可靠的单运行事件流 |

沿用现有架构决策：**LangGraph 管骨架，LoopEngine 管推理，服务层管确定性业务与数值**。参见 [现有架构决策](architecture-loop-decision.md)。

### 2.2 影响体验与真实性的缺口

| 当前表现 | 代码依据 | 改造结论 |
|---|---|---|
| 登录后默认进入“今日待办”，Agent 团队是众多业务域之一 | `frontend/src/App.tsx:109`、`:299` | 将 Agent 工作台提升为一级主入口 |
| 悬浮 Agent 主要调用固定业务 API；输入问题最终跳转深度分析 | `AgentEntry.tsx:10`、`:57`、`:103` | 承接真实 Task，发送当前资源上下文，直达运行现场 |
| 团队中心包含 10 个 Tab，深度分析又有固定链/循环/快速等路径 | `TeamCenter.tsx:59`；`AnalysisStudio.tsx:481`、`:640` | 以同一个任务详情承载多阶段执行，不让用户选引擎 |
| “active/on_duty”部分按今日活动和待审计数推导 | `services/team.py:634`、`:666` | 区分能力可用、正在执行、等待人工、今日活动，不等同在线 worker |
| 套件配置返回 agents/skills/tools/model_route，但分发主要按 loop_kind，办公路径显式 RulePlanner | `services/task_center.py:422`、`:719` | 使套件实际约束工具、模型、角色和技能；办公规则结果不得标为 LLM 自主执行 |
| 开放循环和任务中心通过临时守护线程启动 | `loop_engine.py:1664`；`services/task_center.py:788` | 纳入统一 Arq 调度、持久化状态、租约和可恢复控制 |
| 全局 SSE 每 2 秒查询快照差分；序号在每次连接内重新计数 | `backend/app/sse.py:225` | 它是通知/刷新信号，不是可靠的逐工具执行日志 |
| 前端 SSE 按事件类型只保留窗口内最新一条 | `frontend/src/live/client.ts:111` | 只允许对计数快照这样合并，运行事件不能丢弃同类型不同步骤 |
| 循环通常一轮工具结束后才存 rounds/evidence，没有统一持久化的操作控制协议 | `loop_engine.py:1381`、`:1589` | 工具开始、完成、重规划和人工控制需要实时事件与安全 checkpoint |
| 工具权限主要是 Agent 名称白名单，写幂等是“查结果再执行” | `tools_robust.py:154`、`:163` | Agent 白名单不是用户资源授权；补充并发占位、动作授权和结果未知语义 |
| 工具线程超时不等于底层动作被终止 | `tools_robust.py:136` | 不能宣称强取消成功，也不能对结果未知的写动作自动重试 |
| Qoder 有 credits 用量，但循环成本熔断主要看 cost_cny | `loop_engine.py:346`、`:1345`；`llm_client.py:310` | 单独建立 credits 预算；不能用“¥0”表示免费或预算未消耗 |
| 套件任务可将 blocked_by_critic 映射为 completed，审批主要更新批准状态 | `services/task_center.py:773`、`:835` | 分离运行完成、结果质量、批准状态、业务执行状态 |

**本轮重点是把已有技术能力接成用户可感知、可干预、可验证的执行闭环。**不是否定已有代码，也不是把全部业务规则改成 LLM。

## 3. 目标场景与首批落脚点

### 3.1 首批只做两个完整闭环

#### 闭环 A：经营异常巡检 → 处置建议 → 人工确认 → 业务草稿

用户目标：

> 检查最近 7 天订单和库存异常，优先处理影响发货的问题，给我可执行方案；先不要给客户发消息，也不要下采购单。

| 阶段 | Agent / 服务行为 | 用户必须看到 |
|---|---|---|
| 理解 | Supervisor 提取时间窗、店铺、优先级和禁止动作 | 任务理解卡与约束，缺少店铺范围时澄清 |
| 规划 | 形成订单异常、库存缺口、风险审查等有依赖的步骤 | 可编辑计划；读查询与拟写动作分开标记 |
| 执行 | 订单/库存角色调用站内查询与确定性计算 | 真实资源 ID、数据时间、查询结果与错误 |
| 协作 | 缺货原因影响订单处置时，传递结构化证据给对应角色 | 真实 handoff 边，而非预画固定拓扑 |
| 审查 | Critic 核验范围、证据和建议是否违反禁止动作 | 质疑与补查记录，不能被解释成通用销售建议 |
| 交付 | 生成异常清单、补货建议、客服回复草稿 | 结果卡和预览，明确“尚未发送/尚未采购” |
| 受控动作 | 对已批准的指定草稿写入站内工单/草稿 | 明确回执与业务深链；失败时保留待处理状态 |

先支持站内草稿与工单创建；不把“批准补货建议”直接等价为对外采购，不把“批准回复文案”直接等价为自动发送。

数据为空时提供缺失项和导入入口，不生成假的异常订单。演示数据只在明确标识的测试环境使用。

#### 闭环 B：选品研究 → 证据补查 → 物料草稿 → 审批交付

用户目标：

> 帮我判断宠物喂食器是否适合进入；需要真实价格和成本依据，通过后生成上架物料草稿，不要自动上架。

复用现有选品、分析、Listing 和流水线逻辑：有真实来源才推进结论；缺联盟 Key、价格样本或商家成本时进入“等待补充”，允许上传成本文件、修改范围或连接数据源后续跑。

**这条闭环不以外部 Key 缺失为借口演示假成功。**用户补齐数据前，交付“已查证部分 + 尚缺条件 + 下一步选项”。

### 3.2 暂缓内容

- 同时建设大量新 Agent、所有业务域一口气改造。
- 泛化桌面控制、任意 Bash/SQL 执行、抓取任意用户输入 URL。
- 自动退款、自动下单、自动对外发消息和批量上架。
- 为“多 Agent”强制让所有专家参与每个任务。
- 第一版建设通用低代码 DAG 编辑器；先做计划卡和实际运行图。

## 4. 总体架构

```mermaid
flowchart LR
    UI[Agent 主工作台 / 业务页助手] --> API[任务与人工控制 API]
    API --> DB[(PostgreSQL: 任务/运行/事件/产物/审批)]
    API --> OB[事务 Outbox]
    OB --> Q[Redis / Arq]
    Q --> C[运行协调器: LangGraph]
    C --> S[Supervisor: 目标理解/计划/委派]
    S --> L[LoopEngine: 规划/取证/补查]
    L --> G[统一工具网关]
    G --> B[已有业务服务 / 受控连接器]
    L --> M[LLMClient / Qoder CLI]
    L --> K[知识库与上下文工程]
    C --> CR[Critic: 证据/风险/结果校验]
    CR --> A[人工审批 / 版本化动作预览]
    A --> G
    C --> EV[持久化运行事件]
    EV --> SSE[按 run_id 订阅与重放]
    SSE --> UI
```

职责边界：

- **Supervisor**：理解目标、拆解任务、选专家、根据新证据调整计划；不能直接绕过工具和审批修改业务数据。
- **专家角色**：只处理授权子任务，使用受控工具，交付证据、发现或产物；不是各自完整复制 Supervisor。
- **LangGraph**：生命周期和安全等待点；人工等待期间不占用 worker，不持有数据库事务。
- **LoopEngine**：局部开放推理与补证；模型提议下一步，系统裁决权限、预算、可执行性和停止条件。
- **确定性服务**：利润、库存、异常判定、数据导入与业务写入；数值仍不交给模型编造。
- **PostgreSQL**：运行事实与业务事实真源。
- **Redis/Arq**：排队、调度、短期缓存和通知，不承担唯一运行状态。

不引入新的 Agent 框架。先复用现有 LangGraph、LoopEngine、LLMClient、Arq 与工具健壮层，仅为统一生命周期和事件协议增加必要模块。

## 5. 前端改造方案

### 5.1 信息架构：Agent 成为一级主线

运营端主导航建议：

```text
Agent 工作台（默认首页）
任务与运行
待我处理（澄清 / 审批 / 执行异常）
成果中心
业务数据（保留商品、订单、库存、客户、营销、市场、复盘）
```

管理后台仍负责模型、技能、工具、连接器、权限与评测配置，不把普通用户任务执行页面塞进治理菜单。

首页顶部不是单纯 KPI，而是“把事情交给 Agent”的目标输入区：

- 输入目标、时间窗、店铺/渠道范围、附件和期望产物。
- 展示执行模式：LLM 规划、规则执行、混合或降级。
- 展示可用能力与缺失条件，不只显示“模型已连接”。
- 最近任务、等待人工、可继续的失败任务和已交付成果位于下方。
- 确定性“查看统计”仍可走快捷查询；多步骤目标才创建任务，避免每次查数字都启动昂贵 Agent。

### 5.2 运行现场：三栏式统一任务详情

```text
┌─────────────────────────────────────────────────────────────┐
│ 任务目标 | 运行状态 | 模型/预算 | 暂停/继续/取消 | 当前约束      │
├───────────────┬─────────────────────────┬───────────────────┤
│ 计划与协作     │ 实时执行时间线            │ 证据与结果        │
│ 计划版本       │ 理解/计划变更             │ 来源/数据时间     │
│ 步骤依赖       │ 专家子任务                │ 工具返回摘要      │
│ 当前负责角色   │ 工具开始/完成/失败        │ 风险/质疑         │
│ 阻塞原因       │ 补查/停止依据             │ 草稿与动作 Diff   │
│ 实际运行图     │ 用户补充/人工批准         │ 业务执行回执      │
├───────────────┴─────────────────────────┴───────────────────┤
│ 补充约束、上传证据、回复澄清；影响计划时先预览变更             │
└─────────────────────────────────────────────────────────────┘
```

移动端将三栏改为“过程 / 计划 / 证据 / 结果”分区，不能依赖宽屏才能完成审批。

关键交互：

1. 创建任务后立刻返回任务页；规划在后台进行，不让提交请求等待模型冷启动。
2. 首次理解与计划可修改：时间窗、范围、期望成果、步骤、禁止动作。
3. 执行中可补充信息；新消息形成消息版本，不修改已执行步骤的历史。
4. 计划变化显示新增/跳过/重跑步骤，以及预算和动作范围变化。
5. 产物支持完整预览、证据引用、版本对比、下载和业务深链。
6. 用户的“批准文案”和“执行对外动作”是两个不同决定。
7. 刷新、离开页面或重新登录后，通过任务 ID 找回同一次运行，而不是重新执行。

**展示执行摘要，不展示或伪造模型的私有思维链。**“为什么选择这个工具”采用简短决策依据、来源和约束，不要求模型输出内部思考全文。

### 5.3 各组件的具体改法

| 文件 / 组件 | 改造落点 |
|---|---|
| `frontend/src/App.tsx` | 默认进入 Agent 工作台；统一 task_id/run_id 深链与导航；业务页面仍保留 |
| `components/TeamCenter.tsx` | 拆分工作台、任务列表、运行详情；团队统计/拓扑作为运行详情辅助视图，不再承载十种并列主任务入口 |
| `components/taskcenter/NewTaskPage.tsx` | 升级目标输入、异步澄清、创建后进入任务详情；去掉逐字符触发可能收费的路由预览 |
| `components/AgentEntry.tsx` | 页面助手创建统一任务，带上明确的 domain/resource_ids/selection；不再统一跳转深度分析 |
| `components/AnalysisStudio.tsx` | 将理解/计划/证据/敏感度等有价值区域提取复用；隐藏引擎选择，纳入统一运行视图 |
| `components/LoopRoundsView.tsx` | 从轮次日志升级为真实工具事件、补查依据、阻塞原因、credits/时间预算展示 |
| `components/ApprovalsQueue.tsx` | 显示动作对象、旧值/新值、风险、产物版本、授权范围和业务回执；批量审批限制在同类同风险动作 |
| `components/TeamStatusBar.tsx`、`ResidentAgentCard.tsx` | 状态来自实际子运行/租约，不把今日有活动标成正在工作 |
| `components/RunningTasks.tsx`、`MyRuns.tsx`、`RunsPanel.tsx` | 收敛为一个统一运行列表和查询模型，避免重复计数 |
| `frontend/src/live/client.ts` | 保留全局通知；新增按运行订阅，运行事件保序、不按类型覆盖 |
| `frontend/src/api.ts`、`types.ts` | 使用统一 DTO 与生命周期枚举，减少各组件局部 normalize/fetch 协议 |
| 管理端模型/技能/Agent 配置页 | 展示实际生效版本、测试结果与运行引用，配置变更只影响新运行或显式重规划 |

建议新增的前端组件仅为实现以上职责：`AgentWorkspace`、`AgentRunDetail`、`PlanView`、`RunTimeline`、`EvidencePanel`、`ArtifactPreview`、`ActionApprovalCard`。优先提取现有组件，不重复造整套 UI。

### 5.4 状态与反馈原则

- 任务、运行、计划、产物、审批分别持有服务端版本，客户端不自行猜状态。
- 使用单个运行状态 reducer 合并事件；按 event_id 去重，按 seq 更新。
- 工具执行前无完成百分比；展示“已完成 3/5 个已知步骤”。发生重规划时更新分母并说明原因。
- 没有 token 流时，显示“模型请求处理中、已等待 N 秒”，不打字机播放预生成文本。
- EventSource 断线不代表任务停止；显式显示断线，并恢复事件与快照。
- Markdown 渲染禁用原始 HTML，链接协议白名单，工具参数和业务敏感字段脱敏。
- 支持键盘、屏幕阅读器和 reduced-motion；避免高频 aria-live 播报每条 token。

## 6. 后端改造方案

### 6.1 统一 Task / Run，而不是新增第六套运行引擎

保持三类不同语义：

| 对象 | 语义 | 建议数据落点 |
|---|---|---|
| Task | 用户经营目标，包含消息、范围、成果要求与所有者 | 扩展现有 `tc_tasks` |
| Run | 一次具体执行；重试或修改目标后可产生新的 attempt | 扩展现有 `runs`，成为统一执行根记录 |
| Job | 队列派发与 worker 执行单元，不是用户成果 | 复用现有 `tasks` / Arq，关联 run_id 和 attempt_id |
| Plan / Step | 当前计划版本、步骤依赖与执行记录 | 第一版存入 Run 的版本化结构与 checkpoint，不另建通用工作流平台 |
| Artifact | 报告、客服草稿、补货方案、物料等可交付结果 | 扩展现有 `artifacts` 的版本、摘要和来源关联 |

`loop_runs`、`analysis_chain_runs`、`pipeline_runs` 第一阶段保留为已有执行路径的细节记录，必须关联统一根 Run；不能继续各自作为前端主状态真源。迁移完成后，旧路径仅保留必要历史读取，不长期维护两套主动执行入口。

### 6.2 后端模块落点

| 文件 / 模块 | 具体改造 |
|---|---|
| `services/task_center.py` | 统一目标输入、上下文、消息和套件选择；将临时线程改为标准派发；分离结果质量与批准状态 |
| `task_center_router.py` | 保留 Task 创建/列表入口，新增澄清、消息、计划确认及人工控制命令 |
| `agents/graph.py` | 接入统一任务生命周期、子任务委派、人工等待和 checkpoint；不只按关键词固定专家链 |
| `agents/loop_engine.py` | 抽取可暂停的一轮执行边界；统一上下文、套件工具约束、预算、事件、恢复与取消检查 |
| `agents/runtime.py` | 专家任务输入输出规范化，继续使用 `ExpertOutput`，补子任务/证据/产物关联 |
| `agents/analysis_chain.py` | 保留专家和 Critic 能力，输出规范化的子任务、发现和证据；不强迫全部任务走固定六阶段 |
| `agents/pipeline_graph.py` | 复用批准等待和动作推进，明确“草稿定稿”与“业务写入/外发”的不同审批门 |
| `agents/tools_registry.py`、`tools_robust.py` | 统一服务/MCP 工具元数据、资源授权、结果 schema、幂等占位和副作用状态 |
| `task_queue.py`、`async_jobs.py` | 统一长任务调度、租约、heartbeat、恢复；同步耗时函数不能直接阻塞 Arq 事件循环 |
| `sse.py` | 保留全局快照通道；增加单运行持久化事件补发，支持 Last-Event-ID |
| `services/team.py`、`team_router.py` | 改为读取统一运行事实和角色能力；聚合计数不承担生命周期判定 |
| `context.py`、`skills_registry.py` | 将版本化技能和证据上下文真正接入规划/专家执行，不仅用于列表展示 |
| `agents/llm_client.py`、`model_providers.py` | 真实模型参数快照、credits 预算、可用能力声明、错误分类与降级事件 |
| `db.py` / 增量迁移 | 运行索引、事件、审批、工具执行、事务 Outbox；检查现有数据后再迁移 |

建议仅新增 `agent_coordinator.py`、`agent_run_store.py`、`agent_events.py` 和对应路由模块承接统一运行职责。它们复用已有引擎与服务，不能再包含一套平行规划/执行循环。

### 6.3 Supervisor 与计划协议

模型生成的是候选计划，Pydantic 校验及执行授权在服务端完成。

计划最少包含：

- goal、success_criteria、scope、constraints、unknowns。
- plan_version、step_id、agent_role、depends_on。
- allowed_tools、expected_output、required_evidence。
- side_effect、approval_required、budget_allocation。

校验规则：

1. DAG 无环、工具存在、参数符合 schema、步骤依赖可满足。
2. 工具授权集合必须是用户权限、任务范围、套件和 Agent 权限的交集。
3. 参数中资源 ID 必须来自用户选择或受权查询结果；不能由 LLM 编造。
4. 只读步骤可按预授权计划执行；业务写入按风险等级进入人工等待。
5. 信息不足时生成澄清项，不硬套一个“通用分析”任务。
6. 明确指定套件/技能/模型时，执行必须使用或明确拒绝，不静默替换。
7. 解析路由结果应读取 `chat_json` 的结构化结果，不能混淆外层响应与模型 JSON。

完整计划不应每轮重新生成。只对受新证据、失败或用户变更影响的步骤进行版本化重规划。

### 6.4 多 Agent 协作：从名字展示到实际委派

- Supervisor 按任务选择 1–3 个必要专家；简单任务允许一个角色完成。
- 订单异常与库存缺口查询可并行，库存结果影响订单处置时通过依赖串联。
- 每个专家具有真实 child_run_id、输入摘要、能力/工具白名单、模型/技能版本、状态和产物。
- 专家上下文隔离：只传子目标、相关证据和必要资源，不传全部历史及其他专家的私有推理。
- 共享的是带来源的证据与结构化发现；Coordinator 统一合并结果，避免多个线程同时修改 `LoopState`。
- 并行只读工具可并发；有依赖或副作用的工具按计划和审批序列执行。
- Critic 可以建议补查，最终是否补查由预算、工具可用性和证据增量共同裁决。
- 前端协作图由实际 `delegated/started/completed/handoff` 事件生成；规划图与实际图分开。

不把“团队名册 11 个角色”表述为“11 个常驻独立智能体在线”。角色是配置，运行是事实，worker 是基础设施。

## 7. 生命周期、恢复与人工控制

### 7.1 运行状态机

```mermaid
stateDiagram-v2
    [*] --> queued
    queued --> planning
    planning --> waiting_input
    waiting_input --> planning: 用户补充
    planning --> running: 计划确认/已有只读授权
    running --> waiting_input: 缺关键数据
    running --> waiting_approval: 形成受控动作
    waiting_approval --> running: 批准匹配版本
    waiting_approval --> planning: 修改/驳回后重规划
    running --> pausing: 请求暂停
    pausing --> paused: 到达安全边界
    paused --> running: 恢复
    running --> cancelling: 请求取消
    queued --> cancelling
    waiting_input --> cancelling
    waiting_approval --> cancelling
    paused --> cancelling
    cancelling --> cancelled: 已停止调度并记录在途结果
    running --> completed
    running --> failed
    running --> interrupted: worker失联
    interrupted --> queued: 安全恢复
```

预算耗尽或证据不足可以完成本次执行，但必须给出独立的 `result_quality=insufficient_evidence`、`stop_reason`；`completed` 只表示本次执行收尾，不表示经营结论通过或对外动作已执行。

### 7.2 四类状态必须分离

```text
run_status: queued / planning / running / waiting_input / waiting_approval /
            pausing / paused / cancelling / cancelled / completed / failed / interrupted
result_quality: verified / partial / insufficient_evidence / not_applicable
approval_status: not_required / pending / approved / rejected / expired
execution_status: not_requested / pending / running / succeeded / failed / unknown
```

避免用户看到“已完成”就误以为已发送客服消息、已上架或已采购。

### 7.3 长任务与可恢复执行

- Task 和 Run 创建先在 PG 落库，派发采用事务 Outbox；独立投递器将待派发记录送入 Arq。
- job_id 使用 `run_id + attempt_id`，重复投递安全去重；Redis 不可达时保留待派发，不假装运行中。
- worker 获取运行租约，写 heartbeat 和 fencing token；失联后由恢复器判断是否可安全重派。
- checkpoint 至少在计划确认、工具执行前后、补查、人工等待和结果校验后保存。
- 人工等待时释放 worker；用户补充/审批后重新调度恢复，不让一个 Python 线程等待数小时。
- 执行快照与 checkpoint 绑定相同 attempt、plan_version 和资源版本；部分恢复不能重复已确认的写动作。
- 第一阶段从已完成轮次恢复，允许重做安全只读查询；不要宣称现有 LoopState 内存天然可跨进程续跑。

### 7.4 暂停与取消的真实语义

“暂停”发生在安全边界；“取消”首先停止后续计划、工具调度和业务写入。

- 对受控 Qoder 子进程增加进程句柄和取消信号；单纯 `subprocess.run(timeout=...)` 不足以完成运行级取消管理。
- 对远端只读 HTTP 请求设置明确 timeout；关闭本地请求不代表服务商停止计费。
- 对已经提交的写请求不能承诺撤销；若超时且无回执，标为 `unknown`，先查询外部状态或人工核对，不自动重发。
- 已发生的业务动作保留审计；需要补偿时创建新的明确补偿任务，不把取消当作数据库回滚。
- 取消后迟到的读结果可以记录，但不得触发新的计划或自动写动作。
- 用 fencing token 和状态版本拦截旧 worker 的迟到提交。

## 8. 工具、证据、审批与结果交付

### 8.1 统一工具元数据

扩展现有 ToolSpec，而不是把任意服务函数都暴露给模型：

```text
name / description / input_schema / output_schema
permission_scope / resource_scope
side_effect: read | draft | commit
risk_level / approval_required
idempotency_policy / retry_policy / timeout_s
result_provenance / availability / supported_domains
```

`category=execution` 不必然意味着写业务数据，例如利润计算仍是安全计算。必须另外标注副作用。

调用路径固定为：

```text
模型提议 → schema校验 → 用户/资源/套件授权 → 预算检查 → 审批检查
        → 幂等占位 → 工具执行 → 结果校验 → 证据/回执 → 事件落库
```

- 业务写工具采用原子唯一键占位，记录 `pending/running/succeeded/failed/unknown`；不能只查缓存是否已有结果。
- 幂等键关联 run、step、资源、审批后的 artifact hash 和动作版本，防跨任务误去重。
- 只读调用按已批准范围重试；写调用只在明确未提交或外部原生幂等保障下重试。
- 禁止模型自行扩大店铺/客户范围，禁止用 Agent 名称白名单替代用户授权。
- MCP 来源只从管理端批准的连接器目录选择；不要任意加载用户文本中的服务器地址。

### 8.2 证据与结果质量

Evidence 至少携带：`evidence_id/run_id/tool_call_id/source/domain/resource_ref/fetched_at/content_hash/is_demo/quality_scope`。

- 将用户目标、附件、站内订单、外部商品价格、模型推断分开标注。
- 用户上传数据是用户提供的依据，不自动等价于已验证外部真实来源。
- “缺数据”的结果属于业务信号，不与网络异常或无权限混为一谈。
- 引用 ID 存在不代表支持断言；需要检查来源、时间窗、实体、数字和结论适用范围。
- 证据独立性按源系统/实体/采集方式判定，不靠给同一数据起两个 source 名称。
- 每条经营结论关联证据；关键数字从服务结果固定映射到产物，不能由 LLM重写。

产物为版本化 Artifact：类型、完整内容、证据引用、生成模式、校验结果、业务引用、审批状态、执行回执都可追溯。

### 8.3 人工审批绑定具体动作版本

审批对象必须包含：

- run_id、step_id、artifact_id/version/hash。
- 目标资源、拟变更内容、影响范围、风险等级。
- 审批人身份、授权范围、有效期、业务资源版本。
- 拒绝/编辑理由和后续处理策略。

批准后重新校验资源与权限。数据、文案或计划变化使原批准失效；409/412 明确提示“内容已变化，需要重新确认”。

编辑稿件产生新 Artifact 版本，不覆盖审计记录。没有真实外部连接器时，只能写站内草稿/任务，不在 UI 显示“已发送”。

## 9. API 与实时事件契约

以下为拟议接口，不是当前已实现接口。沿用已有 `/api/taskcenter/tasks` 作为业务目标入口，增加统一 AgentRun API。

### 9.1 接口集合

| 接口 | 职责 |
|---|---|
| `POST /api/taskcenter/tasks` | 持久化目标，返回 task_id/run_id，异步开始理解与计划 |
| `GET /api/taskcenter/tasks/{task_id}` | 获取目标、消息、运行和产物摘要 |
| `POST /api/taskcenter/tasks/{task_id}/messages` | 回复澄清、补充条件/附件；不直接重跑全部任务 |
| `GET /api/agent/runs/{run_id}` | 统一状态快照、版本、允许操作、当前步骤和结果 |
| `POST /api/agent/runs/{run_id}/plan/confirm` | 确认/编辑计划，携带 expected_version |
| `POST /api/agent/runs/{run_id}/commands` | pause/resume/cancel/retry；状态校验后异步处理 |
| `GET /api/agent/runs/{run_id}/events` | 按运行 SSE 订阅，支持 Last-Event-ID / after_seq |
| `GET /api/agent/runs/{run_id}/evidence` | 分页获取证据及授权后的详情 |
| `GET /api/agent/runs/{run_id}/artifacts` | 查询完整产物、版本、业务回执 |
| `POST /api/agent/approvals/{approval_id}/decision` | approve/reject/edit，绑定版本和动作哈希 |

创建、消息、命令和审批必须支持幂等请求键。列表与详情、SSE、下载都执行任务所有者/店铺/角色授权，不只校验“已登录”。

### 9.2 创建任务示例

```json
{
  "instruction": "检查最近7天发货异常，生成处置方案，不要自动联系客户",
  "context": {
    "domain": "orders",
    "shop_id": "shop_001",
    "resource_ids": ["order_101", "order_102"],
    "time_range": {"kind": "last_days", "days": 7}
  },
  "constraints": {
    "allow_external_send": false,
    "allow_purchase": false
  },
  "budget": {"max_steps": 12, "max_wall_seconds": 300, "max_credits": 3},
  "expected_artifacts": ["anomaly_report", "support_draft"]
}
```

预算数值仅为接口示例，不代表用户已授权的实际额度。资源 ID 示例由服务端授权查询验证，不能直接信任前端。

创建返回 `202`：

```json
{
  "task_id": "task_001",
  "run_id": "run_001",
  "status": "queued",
  "version": 1,
  "next_action": "wait_for_plan"
}
```

### 9.3 统一运行事件

```json
{
  "schema_version": 1,
  "event_id": "evt_0042",
  "seq": 42,
  "task_id": "task_001",
  "run_id": "run_001",
  "attempt_id": "attempt_01",
  "step_id": "step_inventory",
  "agent_role": "Inventory",
  "type": "tool.completed",
  "occurred_at": "2026-12-15T10:00:00Z",
  "payload": {
    "tool_call_id": "call_010",
    "tool": "inventory.forecast",
    "status": "succeeded",
    "summary": "已生成指定SKU的补货建议",
    "evidence_ids": ["ev_021"],
    "artifact_ids": ["artifact_003"]
  }
}
```

事件类型覆盖：

```text
run.queued / run.started / run.completed / run.failed
run.paused / run.cancelled / run.interrupted / run.degraded
input.required / input.received
plan.created / plan.confirmed / plan.revised
agent.delegated / agent.started / agent.completed / agent.handoff
tool.started / tool.completed / tool.failed / tool.outcome_unknown
evidence.added / critic.completed
approval.required / approval.decided / approval.expired
artifact.created / artifact.revised / action.receipt
budget.updated
```

事件在发生真实状态变化时产生；不是由前端计时器补全一套故事。

### 9.4 持久化和断线补发

- 新增 `agent_run_events`，作为产品运行日志；保留 `trace_events` 用于详细诊断和 Langfuse，不把全部原始 trace直接暴露给用户。
- 每个 Run 的 seq 在 PG 事务内串行分配；状态版本更新和事件插入同事务提交。
- 现有 `db.next_trace_seq` 是 `MAX(seq)+1`，不宜直接用于并行专家的可靠事件序号。
- 首次获取快照包含 `last_event_seq`，随后订阅它之后的事件，避免快照与订阅间丢失。
- 重连通过 Last-Event-ID 或 after_seq 重放；传输可重复，客户端去重，不能承诺网络 exactly-once。
- Redis通知只负责唤醒；即使丢通知，消费者仍能从 PG 查到事件。
- 过期游标返回明确重置指引，重新获取快照；服务器不会悄悄跳过缺失事件。
- SSE 采用心跳、反代关闭缓冲和有限连接管理；单用户页面共享连接，按 run_id 分发，避免 HTTP/1.1 每任务一连接耗尽浏览器槽位。

Qoder 当前没有产品侧原生 token流透传。第一版先提供请求开始/完成和工具/计划事件，不为了动画包装虚假流式能力。

## 10. 模型、技能、记忆与预算

### 10.1 Qoder 默认配置的定位

目前项目已经设置：

```text
QODER_MODEL=Ultimate
QODER_CONTEXT_WINDOW=1000000
QODER_REASONING_EFFORT=high
```

本轮继续保留默认值与显式覆盖机制。它们是模型调用参数，不意味着自动获得任务规划、工具权限、跨轮记忆或恢复能力。

- 每次运行固定实际 provider/model/context_window/reasoning_effort/tool_protocol 与配置版本。
- Qoder 工具调用仍经提示词 JSON 协议交给宿主执行，不宣称其具备原生 OpenAI tool_calls。
- CLI 自有工具/MCP保持禁用；业务执行权限始终由 CommercePilot 控制。
- 1M 是可选模型上下文容量，不应每轮塞满全部订单和历史。使用摘要、证据检索、重要性排序和定向详情加载。
- CLI 本机登录只适用于明确授权的本人自用，不传递登录凭据给远端或其他用户。

### 10.2 成本与运行预算

统一预算包括：步数、墙钟、并发、工具调用次数、provider 计费单位。

- API provider：记录真实 token 与费用；支持 CNY/USD预算。
- Qoder：记录 credits；token不可得时标“不可得”，不能把0当成免费。
- 调用前预留估计 credits，调用后按实际值结算；估计只是保守控制，不能保证上游精确硬扣费。
- 总预算由根 Run 管理，子运行从同一预算池预留，避免各专家单独花满一份额度。
- 超限停止后续调用，交付已完成部分；已发生的一次调用可能超过剩余额度，需明确展示。
- 模型失败采用有限修复/重试；必须记录降级与原因。用户要求“仅LLM”时失败后等待决定，不擅自给规则结论伪装完成。

### 10.3 技能与记忆必须改变执行

技能不只是配置列表：运行固定 manifest版本，按需注入 prompt_points，限制可用工具，并为调用结果执行领域验证。

记忆分两层：

- 短期：任务消息、计划、已执行步骤、证据和 checkpoint。
- 长期：已有 `cases/playbooks` 和人工批准的经验，带业务范围、来源、版本和有效期。

只把经过复核的结论、成功回执和用户纠正写入长期记忆；失败推测与过期数据不能静默成为下一任务的事实。查询和引用尊重用户/店铺授权，支持修改和删除。

## 11. 存储与安全边界

### 11.1 数据模型增量

| 对象 | 改造建议 |
|---|---|
| `tc_tasks` | 目标、范围、消息版本、创建者、活动 Run 引用 |
| `runs` | task_id、parent_run_id、attempt_id、version、plan_version、运行/质量状态、配置快照、lease/heartbeat/cancel_requested、预算累计 |
| `artifacts` | 版本、内容哈希、证据引用、业务资源关联、审批与执行状态 |
| `agent_run_events`（新增） | run_id+seq唯一、schema_version、事件类型、脱敏payload、时间 |
| `tool_executions`（新增） | call_id、幂等键、参数哈希、授权资源、状态、外部request_id/回执、unknown标记 |
| `agent_approvals`（新增） | 动作范围、artifact版本/hash、资源版本、审批人、状态与有效期 |
| `agent_outbox`（新增） | PG事务内记录派发/恢复指令，投递重试与去重 |
| 现有知识、业务、checkpoint表 | 继续复用，不复制一套“Agent订单/Agent库存” |

这是运行控制所需的有限增量，不建设通用数据平台。上线前备份、核查已有唯一键和历史数据；迁移失败不删除原表或卷。

### 11.2 必须落实的安全要求

1. 用户身份从鉴权会话获取，worker使用持久化的执行身份和权限快照；不能默认升级为 system。
2. 执行前再次校验当前授权，防任务排队后权限撤销仍能写入。
3. 平台数据与附件作为不可信数据，不允许覆盖系统指令、授权集合或审批约束。
4. 工具不开放任意SQL、Shell、文件路径或任意URL；如需外部连接，只用受管连接器与网络访问策略。
5. 附件在受控目录存储，限数量/大小/解压规模/解析时间；类型以内容校验，不只看扩展名；文件不自动执行。
6. 事件、日志、模型提示、成果下载中保护密钥与个人信息，按授权最小化发送给模型。
7. 写命令做CSRF/Origin校验及幂等、版本检查；审计记录用户、Agent、工具、对象和结果。
8. 批准仅批准特定动作，不允许模型把批准解释成后续全部动作的永久授权。

## 12. 分期实施与交付顺序

以下是工作量初估，不是承诺日期；以熟悉项目的前后端工程师各1名为参考，外部接口权限与数据准备另计。

| 阶段 | 交付 | 初估 | 验收门 |
|---|---|---|---|
| P0：统一闭环 | Task/Run DTO、任务详情、目标输入、计划确认、Arq派发、持久化事件；闭环A只读巡检与站内草稿 | 8–12个工作日 | 用户从目标到可引用草稿全程不需切换多个业务页；断线重连不重新执行 |
| P1：可控执行 | 暂停/取消/恢复、消息修订、版本审批、工具幂等/unknown、业务回执；闭环B与现有流水线接入 | 8–12个工作日 | 取消/驳回不执行后续写动作；真实缺数据会等待补充；重启不会重复写 |
| P2：协作与复盘 | 有必要的专家并行/委派、技能版本约束、批准经验记忆、credits预算与评估面板完善 | 5–8个工作日 | 与单Agent/固定链基线比较效果、成本和延迟，有量化收益再扩大 |

预算与安全约束在P0必须有最小可用版本，P2是精细化而非第一次开始限制成本。

实施顺序：

1. 固定首批场景、状态协议和事件schema；先写契约与验收用例。
2. 打通后端统一Run、持久化派发与单运行事件；前端可用固定契约做布局联调。
3. 接现有LoopEngine与确定性业务工具；先只读和草稿，验证真实数据路径。
4. 上线统一运行页与首批上下文助手；关闭旧入口的新任务创建，保留历史可读。
5. 再做人工控制、审批动作、恢复与多专家协作。

不做一次性重写。每阶段只迁移已验收场景，其他业务功能继续保留；最终主动执行入口收敛，不把迁移桥接永久化。

## 13. 测试、评测与验收标准

### 13.1 工程测试

复用现有 `test_loop_engine.py`、`test_loop_router.py`、`test_task_queue.py`、`test_team.py`、`test_context.py`、`test_tools_robust.py`、`test_sse.py`、`test_sse_dynamic.py` 和Qoder专项测试，新增统一运行契约与真实浏览器E2E。

覆盖：

- 任务创建立即持久化、重复提交返回同一任务，不重复调用模型。
- 计划schema/工具/权限校验，套件停用及工具禁用在执行侧真正生效。
- 多专家事件序号唯一、子任务上下文隔离、预算共享。
- worker中断与重派，已完成写动作不重做，未知结果不盲重试。
- 断网、SSE重复/乱序、刷新、游标过期和快照补齐。
- 暂停等待安全点、取消的迟到结果、审批冲突/过期/资源变更。
- 模型格式错误、Qoder登录失效、CLI超时、数据源缺Key、无数据、工具失败及credits熔断。
- 证据注入、越权资源引用、附件解析异常和敏感信息泄露。
- 运营端和管理后台已有业务黄金路径回归，不只做类型检查。

### 13.2 建议验收指标

以下均为建议门槛，需要实施时以统一测试集测量，不是当前平台已达到的指标。

| 指标 | 建议门槛 / 口径 |
|---|---|
| 任务受理延迟 | 本地健康PG/Redis下p95≤1秒，受理不等待LLM理解完成 |
| 工具状态可见延迟 | 工具开始/完成事件提交至前端可见p95≤1秒；不把模型耗时计入事件传输指标 |
| 事件完整性 | 断线重连、并行执行和刷新后无缺失、无重复UI事件；序号与事件库可交叉校验 |
| 写动作安全 | 测试集中未批准、被取消或版本失配的写动作执行次数为0 |
| 恢复幂等 | 故障注入下重复派发不重复产生同一业务副作用 |
| 可追溯性 | 关键经营断言与动作100%关联证据/资源/审批/回执；无支持的断言明确标推测 |
| Agent能力可感知 | 首次用户能在一页回答“目标、计划、当前工具、证据、待我决定、最终产物”六个问题 |
| 任务成功率 | 对已具备授权和数据的首批场景，golden集目标≥90%；缺数据/拒绝/安全拦截单独统计 |
| 多Agent收益 | 和单Agent/固定链对照效果、工具数、credits、p95耗时；无收益的并行不默认启用 |
| 模型真实性 | 页面LLM/规则/混合标记与实际调用记录一致，不用模型已连接代替执行证据 |

### 13.3 核心演示脚本

1. 使用有明确来源的测试订单/库存数据，不要求先获得电商联盟Key。
2. 从首页一句话创建巡检目标，确认范围与禁止动作。
3. 观察订单/库存步骤、真实工具参数摘要和证据。
4. 人为制造一个缺失条件，看到等待补充；补充后继续而非新跑整个任务。
5. 看到Critic结论、版本化处置草稿；驳回一项、批准一项站内草稿写入。
6. 打开业务回执深链，核对真实工单/草稿存在。
7. 刷新页面、重连事件、重启worker，确认同一任务与历史仍在。

展示重点是实际完成任务与人工控制，不是让多个机器人在页面上轮流说话。

## 14. 主要风险与取舍

| 风险 | 处理方式 |
|---|---|
| 一次性全面改造导致功能回退 | 两个闭环先验收，业务服务保留，按场景迁移入口 |
| 新协议又形成一套孤立运行系统 | 复用tc_tasks/runs/artifacts；协调器只负责统一生命周期，不重造推理引擎 |
| 更强模型但工具/数据不足 | 能力预检、澄清、缺失项、证据门禁；不伪造成功 |
| 并行写入、事件乱序、重复副作用 | PG事务、版本/租约、串行合并、原子幂等与动作回执 |
| 取消“看起来成功”但外部仍执行 | 明确unknown/in-flight状态，回执对账，不承诺不可能的回滚 |
| Qoder冷启动、计费与非原生工具协议 | 请求异步、真实事件、有限修复、credits预算、保留协议与延迟标注 |
| SSE缓存合并丢失关键事件 | 区分监控快照和运行日志；业务事件持久化、按seq重放 |
| Agent输出被误当最终经营事实 | 质量状态、证据、人工确认和发布回执分别展示 |

## 15. 最终建议

**第一步不是继续堆功能，而是做出一个“经营目标驱动、真实执行可见、人工能够接管”的 Agent 运行工作台。**

前端重点落在目标入口、统一任务现场、证据和动作预览；后端重点落在统一运行协议、持久化执行、工具授权、可恢复人工控制以及真正改变行为的技能/专家配置。先用两个可验收闭环证明能力，再扩展任务域。

本文只提出改造方案。当前本地/服务器运行切换、PostgreSQL/Redis数据卷及Qoder默认参数保持不变；实施需要后续确认，不在本次文档任务中修改业务代码。


## 16. 实施记录（2026-12-15）

按 §12 分期 P0→P1→P2 全量实施，OpenSpec 变更 `agent-first-platform` 归档，
新增规范 `agent-run-protocol`。逐项落地位置与证据：

| 方案项 | 落地位置 | 证据 |
|---|---|---|
| 统一 Task/Run DTO 与四类状态 | `backend/app/agent_dto.py`、`agent_run_store.py`（runs 扩展 26 列） | `tests/test_agent_runs_core.py` 37 项（SQLite+PG 双绿） |
| 持久化事件/Outbox/租约 fencing | `agent_events.py`（PG 原子递增 seq）、`agent_coordinator.py` | 同上（并行 emit seq 唯一、outbox 去重、fencing 拦截） |
| §9.1 接口集合 | `agent_runs_router.py`（含 SSE Last-Event-ID/after_seq、stream.reset、collaboration、budget-view） | 同上 + `test_agent_acceptance.py` |
| Supervisor 计划协议 | `agent_supervisor.py`（Pydantic 校验/授权交集/受权资源/版本化重规划） | `tests/test_agent_loops.py` 15 项 |
| 闭环 A/B | `agent_loops.py`（7 个网关工具） | 同上（未批准 0 工单、批准回执深链、缺数据 waiting_input、补充成本/售价后同 run 续跑） |
| 上下文工程接线 | `context.py` 组装文本进请求、注入净化、状态栏、压缩覆盖率门禁；`cases.py` 先例接线 | `test_context.py` + loops 毒化证据用例 |
| 工具幂等/unknown | `tools_robust.py` 原子占位 + `tool_executions` | loops/controls 用例（commit 超时 unknown 不重试） |
| 暂停/取消/恢复/checkpoint | `agent_controls.py`、`agent_checkpoint.py` | `tests/test_agent_controls.py` 25 项 |
| 审批绑定版本 | `agent_approvals.py`（409/412/410、guarded_write、资源版本 resolver 已注册订单/工单） | controls + acceptance 写动作安全计数=0 |
| Qoder 取消句柄 | `model_providers.py` Popen+取消注册表、`llm_client.py` 取消不 fallback | `test_qoder_provider.py` |
| 前端工作台/三栏现场 | `frontend/src/components/agent/`（9 组件+reducer+安全 Markdown） | 构建通过；截图 `docs/screenshots/v17-agent-first/` |
| 专家委派/协作图 | `agent_delegation.py`（真实 child run、上下文隔离、handoff 事件） | `tests/test_agent_p2.py` 16 项 |
| 技能版本固定/记忆门控 | `skills_registry.py` pin+工具约束+输出验证；`agent_memory_rules.py` | p2 用例 |
| credits 预算/评估面板 | `agent_budget_panel.py`、管理端门禁指标 | p2 + `test_agent_admin.py` 15 项 |
| 基线对照 | `backend/scripts/agent_baseline_compare.py` | `backend/evidence/agent-first/baseline-compare.md`（三臂+Qoder 双执行器同集，含 95% CI） |
| 管理端治理同步 | `agent_admin.py` + 治理端点（配置版本/运行引用/工具治理/门禁指标/审计 by-run） | `test_agent_admin.py` 15 项 |
| §13 验收 | `tests/test_agent_acceptance.py` 15 项 + `agent_perf_probe.py` | `backend/evidence/agent-first/acceptance-metrics.json`（受理 p95 0.41s、事件可见 p95 0.096s、事件完整性/写动作安全/恢复幂等/可追溯性全过） |

诚实边界：真实价格源（联盟 Key）未接通时闭环 B 以 user_provided 价/成本
依据交付且质量标 partial；多模态/蒸馏仍待用户密钥；固定链臂在离线种子
数据下被 Critic 诚实拦截（接通真实数据源后复测）；Qoder 臂小样本子集
结论不可外推（报告已明示 CI 与口径）。
