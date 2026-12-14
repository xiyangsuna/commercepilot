# 证据：domain-team-center-ui Agent 团队中心-前端

日期：2026-12-13

## 交付文件

| 文件 | 行数 | 说明 |
|---|---|---|
| `frontend/src/components/TeamCenter.tsx` | 1610 | 团队中心页（7 Tab + 工作台抽屉） |
| `frontend/src/components/ResidentAgentCard.tsx` | 210 | 业务域驻场 Agent 卡 |
| `frontend/src/components/TeamStatusBar.tsx` | 142 | 今日运营驾驶舱团队状态条 |

未改动：`App.tsx`、`api.ts`、`AnalysisStudio.tsx`、`KnowledgePanel.tsx`、
`MyRuns.tsx`、`Overview.tsx` 及各业务域页面（接线由协调者合并）。

## 组件结构说明

### TeamCenter.tsx

- 页头 PageShell（面包屑「运营端 / Agent 团队中心」+ 核心流程条）。
- Tab 栏（role=tablist）：团队总览 / 协作流水线 / 协作图 / 运行回放 /
  深度分析 / 知识库 / 我的运行。深度分析、知识库、我的运行三个插槽
  首次访问后保持挂载（hidden 切换），切 Tab 不丢组件状态；分别渲染
  既有 `AnalysisStudio`（props: market/seed/onSelection/onListing）、
  `KnowledgePanel`、`MyRuns`（props: onAnalysis/onGoToday）。
- 团队总览 Tab：
  - 顶部 4 张 MetricCard：在岗 Agent（/总数）、今日完成、待批准、今日成本。
  - 通知频道徽章行（`/api/team/channels`）：已连接/待配置/连接失败。
  - Agent 卡片网格（sm 两列）：角色名+中文名、职责（两行截断）、负责域
    徽章、状态徽章（运行中/在岗/空闲/待审批/异常）、正在做什么、
    今日产出/待批准/今日成本三数、最近产出；整卡可点击（键盘可达）
    打开工作台抽屉。
  - Supervisor 待办侧栏（`/api/team/supervisor/todos`）：标题/优先级/
    关联 Agent/状态/时间；接口失败时降级明示，不阻塞总览。
- 单 Agent 工作台（右侧 Sheet 抽屉，sm:max-w-2xl）：
  - 档案区（角色/负责域/今日产出/待批准/正在做）。
  - 工作记录时间线（动作/状态/耗时/时间/详情）。
  - 产出物列表（标题/类型/时间，摘要可展开）。
  - 待批准事项（琥珀色卡，注明批准在今日行动待办队列处理）。
  - 历史运行（点击 → 关闭抽屉、切运行回放 Tab 并选中该运行）。
  - 成本归集（合计 + 按模型/日期分桶表；无成本时明示暂无成本数据）。
- 协作流水线 Tab：每条流水线一行节点链（节点卡：Agent/动作/状态徽章/
  耗时，状态着色：完成绿、运行蓝脉冲、待审批琥珀、失败红、待执行灰），
  节点间连线+箭头，横向滚动；可展开步骤明细（输入/产出/证据）。
- 协作图 Tab：SVG 渲染 LangGraph 图。后端提供节点坐标时用后端坐标，
  否则按拓扑最长路径分层自动布局（环边迭代上限兜底）。节点状态着色
  （图例齐全），边为贝塞尔连线+箭头，运行中节点的出边高亮流动；
  条件边标签标注在边中点。点击节点（键盘可达）展示详情（职责/
  最近运行/入边/出边）并可跳该 Agent 工作台。
- 运行回放 Tab：
  - 运行选择器（既有 `api.runs()`）+ 播放器：播放/暂停/上一步/下一步/
    回到开始/Slider 进度拖动；每步约 1.4 秒推进。
  - 累计指标：累计耗时、累计成本、工具调用数、当前 Agent。
  - trace 时间线：每步 Agent 徽章、动作、状态、耗时、成本、工具调用
    （工具名+状态）、类型；输入/输出可展开（结构化 JSON 原文呈现，
    缺失时明示「未记录」）；点击任意步跳转。
  - 回放接口 404 时回退既有 `api.runDetail(id)` 的 steps 构造步骤级
    回放，并明示口径（工具调用与单步成本显示「—」）。
- Props：`market`（必填）、`analysisSeed?`、`onSelection?`、
  `onListing?`、`onAnalysis?`、`initialTab?`、`initialAgentId?`
  （变化时自动打开对应工作台，驻场卡直达）、`initialRunId?`、
  `onNavigate?`。导出类型 `TeamTabKey`、`TeamCenterProps`、
  `DOMAIN_LABELS`。

### ResidentAgentCard.tsx

- Props：`domain`（必填）、`onNavigate(route, agentId?)`（必填，
  route 恒为 'team'）、`onOpenWorkbench?(agentId)`（可选，优先）、
  `domainLabel?`、`className?`。
- 展示：Agent 名+中文名、域驻场标注、状态徽章、待批准徽章（>0 时）、
  正在做什么（无则「当前空闲，等待新任务」）、最近产出（标题+时间）、
  「进入工作台 →」按钮。
- 数据 `GET /api/team/resident/{domain}`；404 显示「驻场状态接口尚未
  就绪」+重试+去团队中心；其他失败 friendlyError+重新加载。

### TeamStatusBar.tsx

- Props：`onNavigate(route)`（必填，route 恒为 'team'）、`className?`。
- 展示：在岗 Agent 数（/总数）、今日完成、待批准（>0 时琥珀色+「需处理」
  徽章），右侧「进入团队中心 →」按钮。
- 数据 `GET /api/team/overview` 汇总；404/失败时显示不可用文案+重试，
  不阻塞驾驶舱其余内容。

### 通用纪律落实

- 组件内 fetch 封装（`API_BASE` + credentials include，参考
  AnalysisStudio 的 chainFetch）：错误体中文业务文案直显，其余映射
  友好文案；状态码/路径只进 console.warn。UI 错误全部经
  `friendlyError` 或 NotReady 空状态，无原始异常外抛。
- 404 与其他错误分开处理：404 →「接口尚未就绪」真实空状态
  （明示接入后显示真实数据、不填充演示数字）+ 重新加载。
- 响应防御式归一化：容忍别名字段（agents/items、today_outputs/
  outputs_today、from/source、steps/events/timeline 等）与缺失；
  缺失数值显示「—」，缺失列表显示真实空状态，汇总可由 Agent 列表
  派生时派生（在岗数、待批准合计），派生口径与接口一致。

## 接口契约假设（后端并行建设，前端已做别名容忍）

| 接口 | 前端期望（主字段） | 已容忍别名 |
|---|---|---|
| GET /api/team/overview | `{agents:[{id,name,label,role,responsibility,domains[],status,today_outputs,pending_approvals,current_action,last_output,today_cost_cny}], summary:{online_agents,today_completed,pending_approvals,today_cost_cny}}` | items/team/members；outputs_today；duty/description；domain 单值；totals/stats |
| GET /api/team/agents/{id}/workbench | `{agent:{...}, work_records:[{action,status,created_at,detail,duration_ms}], artifacts:[{title,kind,created_at,summary}], pending_approvals:[{title,kind,created_at,detail}], runs:[{run_id,goal,status,created_at}], costs:{total_cny,by_model:[{label/model,cost_cny,calls}],by_day:[...]}}` | records/activities；outputs/deliverables；pending/approvals；history_runs；cost_summary；by_model 对象形式 |
| GET /api/team/pipelines | `{pipelines:[{id,title,status,created_at,steps:[{agent,action,status,duration_ms,input_summary,output_summary,evidence}]}]}` | items/chains；nodes/stages；goal/name；conclusion/summary |
| GET /api/team/runs/{id}/replay | `{steps:[{seq,agent,action,type,status,tool_call:{name,status},duration_ms,cost_cny,input,output,ts}]}` | events/timeline/trace；tool 字符串；payload 内嵌字段；cost_usd |
| GET /api/team/resident/{domain} | `{agent:{id,name,label,status}, doing, latest_output:{title,created_at}, pending_approvals}` | resident/owner；current_action；recent_output/last_output（字符串或对象） |
| GET /api/team/supervisor/todos | `{todos:[{id,title,agent,priority,status,created_at,detail}]}` | items/pending；summary/action |
| GET /api/team/graph | `{nodes:[{id,label,agent,status,responsibility,last_run,x,y}], edges:[{from,to,label}]}` | graph.nodes；source/target；condition；position{x,y}；无坐标时前端拓扑分层布局 |
| GET /api/team/channels | `{channels:[{id,label,status,configured}]}` | items；platform/name |

注意：协作图节点 `agent` 字段应携带可用于
`/api/team/agents/{id}/workbench` 的 Agent id（前端「进入该 Agent
工作台」以此 id 打开抽屉；id 不匹配时抽屉显示接口未就绪空状态）。

## 构建结果

- OpenSpec：`openspec validate domain-team-center-ui --strict` →
  `Change 'domain-team-center-ui' is valid`。
- 前端全量构建：`npm run build`（tsc -b && vite build）于
  2026-12-13 22:24 CST 前后通过（2957 modules transformed，
  built in 20.34s），当时 tsc 覆盖含本变更三文件（tsconfig include
  src 全量），本变更文件 0 错误。
- 其后并行订单域 `OrdersCenter.tsx` 改为直接引用尚未合并的
  `api.orders*` 方法，当前全量构建被其 15 个 TS2339 错误挡住
  （待协调者合并订单域 api.ts 补丁后恢复）；单独复查
  `tsc -b | grep TeamCenter/ResidentAgentCard/TeamStatusBar`
  本变更三文件 0 错误。此阻塞与本变更无关。
- oxlint（三文件）：0 errors，12 warnings（11× set-state-in-effect
  为数据加载与 initial* prop 同步的既有代码风格，Overview/MyRuns
  亦有同类；1× only-export-components 为导出 TeamTabKey/DOMAIN_LABELS
  类型与常量）。

## 给协调者的接线指令（摘要，详见汇报）

1. App.tsx：RouteKey 加 'team'；lazy import TeamCenter；导航加
   「Agent 团队中心」一级项（建议新组或智能支撑组首项，图标 Users/
   Bot）；渲染 TeamCenter 并传 market/analysisSeed/goSelection/
   goListing/goAnalysis/navigate；维护 teamAgentId 状态供驻场卡直达。
2. Overview.tsx 顶部（KPI 区之前）插入 TeamStatusBar。
3. 各业务域页面顶部插入 ResidentAgentCard（domain 对应域 key）。
4. api.ts 可选补丁：新增 teamOverview/teamWorkbench/teamPipelines/
   teamReplay/teamResident/teamSupervisorTodos/teamGraph/teamChannels
   方法（组件内 fetch 已可用，补丁为后续统一收口，非阻塞）。
