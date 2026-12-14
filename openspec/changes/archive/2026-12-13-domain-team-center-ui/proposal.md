# Proposal: domain-team-center-ui Agent 团队中心-前端

## Why

运营端按正统电商业务域重组后，Agent Team 是产品的一大技术支柱，必须
可见地驱动产品而非埋在管理后台配置里。当前 Agent 只以运行记录与分析
页的形式散落出现：商家看不到每个 Agent 今天在做什么、产出了什么、
哪些事项等自己批准，也看不到多 Agent 协作链路与 LangGraph 图结构，
更无法回放一次运行的每步工具调用与成本。需要新建运营端一等域
「Agent 团队中心」，把团队总览、协作流水线、协作图、运行回放、
深度分析、知识库、我的运行收进同一入口，并在每个业务域页面顶部
驻场展示该域 Agent 的工作状态，在今日运营驾驶舱顶部给出团队状态条。

后端团队接口由并行子代理建设（`/api/team/overview`、
`/api/team/agents/{id}/workbench`、`/api/team/pipelines`、
`/api/team/runs/{id}/replay`、`/api/team/resident/{domain}`、
`/api/team/supervisor/todos`、`/api/team/graph`、
`/api/team/channels`）。前端必须在接口未就绪（404/未连接）时展示
真实空状态并明示，不造假数据、不填充演示数字。

## What Changes

- 新增 `frontend/src/components/TeamCenter.tsx`：团队中心页，页内
  Tab 共 7 个：
  - 团队总览：Agent 卡片网格（角色/职责/负责域/今日产出/待批准/
    状态），数据 `/api/team/overview`；顶部团队汇总指标（在岗
    Agent 数/今日完成/待批准/今日成本）与 Supervisor 待办
    （`/api/team/supervisor/todos`）；点击卡片打开单 Agent 工作台。
  - 协作流水线：链路可视化（节点卡 + 连线 + 每步状态），数据
    `/api/team/pipelines`；每条流水线可展开查看步骤明细
    （执行 Agent/耗时/产出/状态）。
  - 协作图：LangGraph 图 SVG 可视化（节点状态着色、边连线、
    节点点击查看详情），数据 `/api/team/graph`。
  - 运行回放：选运行（`/api/team/runs` 既有接口）→ trace 时间线
    播放（播放/暂停/步进/进度条），每步展示工具调用/耗时/成本/
    输入输出展开，数据 `/api/team/runs/{id}/replay`；回放接口
    未就绪时回退到既有运行详情 steps 并明示口径。
  - 深度分析 Tab：渲染既有 `AnalysisStudio` 组件（只 import，
    不改该组件），props 与 App 现有接法一致（market/seed/
    onSelection/onListing）。
  - 知识库 Tab：渲染既有 `KnowledgePanel` 组件（只读口径不变）。
  - 我的运行 Tab：渲染既有 `MyRuns` 组件。
  - 频道状态条：`/api/team/channels` 在总览区以小徽章展示通知
    频道连接状态（钉钉/飞书/企微等，未配置时明示待配置）。
- 单 Agent 工作台：TeamCenter 内右侧抽屉（Sheet），含工作记录/
  产出物/待批准事项/历史运行/成本归集五个区块，数据
  `/api/team/agents/{id}/workbench`；接口未就绪时各区块真实空状态。
- 新增 `frontend/src/components/ResidentAgentCard.tsx`：业务域驻场卡
  （props: `domain`, `onNavigate`），展示该域 Agent 正在做什么/
  最近产出/待批准数，一键跳转团队中心对应 Agent 工作台；数据
  `/api/team/resident/{domain}`。支持 `onOpenWorkbench` 可选回调，
  无回调时经 `onNavigate('team', agentId)` 交给协调者接线。
- 新增 `frontend/src/components/TeamStatusBar.tsx`：今日运营驾驶舱
  顶部团队状态条（在岗 Agent 数/今日完成/待批准），数据
  `/api/team/overview` 汇总；可点击跳转团队中心；接口未就绪时
  显示「团队状态暂不可用」诚实降级，不阻塞驾驶舱。
- 组件内 fetch 封装（参考 AnalysisStudio 的 deepFetch/chainFetch
  写法：`API_BASE` + credentials include + 友好错误映射），错误
  统一经 `friendlyError`，禁止原始异常外抛（状态码/路径/堆栈不
  上屏）。后端响应字段做防御式归一化（容忍别名字段与缺失），
  缺失数值显示「—」而非 0 冒充。
- `api.ts` 方法补丁清单与 `App.tsx` 导航补丁（Agent 团队中心一级
  域，路由 key=`team`）随汇报交付协调者，本变更不直接改
  `App.tsx`/`api.ts`（文件边界纪律）。

## Impact

- 前端新增：`TeamCenter.tsx`、`ResidentAgentCard.tsx`、
  `TeamStatusBar.tsx`（均在 `frontend/src/components/`）。
- 不改：`App.tsx`、`api.ts`、`AnalysisStudio.tsx`、
  `KnowledgePanel.tsx`、`MyRuns.tsx`、`Overview.tsx` 及各业务域
  页面（接线由协调者按汇报指令合并）。
- 后端：无改动；消费并行建设的 `/api/team/*` 新接口与既有
  `/api/team/runs`、`/api/team/runs/{id}`。
- 证据：`backend/evidence/domain-team-center-ui/`（组件结构说明、
  接口契约假设、构建结果）。
