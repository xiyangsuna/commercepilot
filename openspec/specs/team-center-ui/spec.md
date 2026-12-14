# team-center-ui Specification

## Purpose

运营端 Agent 团队中心与各业务域驻场显形：团队总览/协作流水线/
运行回放/深度分析/知识库/我的运行一等域，驻场横幅仅当该域有
待批准事项或运行中任务时显形（计数+一键处理），域-Agent 映射
为交易=Order、库存=Inventory、营销=Campaign、商品=Selector
（Scout/PriceWatch 下属动作）、客户=Support、市场洞察=Trend/
Brand、数据分析=Reporter、今日运营=Supervisor；团队状态条
显示在岗/今日完成/待批准真实汇总与进行中任务实时行。

## Requirements

### Requirement: Agent 团队中心页面与 Tab 结构

运营端 SHALL 提供一等域「Agent 团队中心」（路由 key=`team`），
页面含 7 个页内 Tab：团队总览、协作流水线、协作图、运行回放、
深度分析、知识库、我的运行。深度分析 Tab SHALL 渲染既有
AnalysisStudio 组件，知识库 Tab SHALL 渲染既有 KnowledgePanel
组件（只读口径不变），我的运行 Tab SHALL 渲染既有 MyRuns
组件；三者均以 import 复用，MUST NOT 复制其逻辑或修改其源码。
页面 SHALL 支持经 props 传入初始 Tab 与初始 Agent（供驻场卡
跳转直达工作台）。

#### Scenario: 团队中心 Tab 切换

- **WHEN** 用户进入团队中心并依次切换 7 个 Tab
- **THEN** 每个 Tab 渲染对应内容，深度分析/知识库/我的运行
  三个 Tab 分别呈现既有组件的完整功能

#### Scenario: 驻场卡直达工作台

- **WHEN** 用户在某业务域页面点击驻场卡的「进入工作台」
- **THEN** 跳转团队中心总览 Tab 并自动打开该 Agent 的工作台抽屉

### Requirement: 团队总览 Agent 卡片网格

团队总览 SHALL 以卡片网格展示每个 Agent：角色名、职责描述、
负责业务域、今日产出数、待批准数、运行状态（在岗/空闲/运行中/
异常）。数据来自 GET `/api/team/overview`。总览顶部 SHALL 展示
团队汇总：在岗 Agent 数、今日完成数、待批准总数、今日成本
（如后端提供）。Supervisor 待办（GET `/api/team/supervisor/todos`）
SHALL 以待办列表呈现（含标题、关联 Agent、优先级、时间）。
通知频道状态（GET `/api/team/channels`）SHALL 以徽章呈现连接
状态。点击 Agent 卡片 SHALL 打开单 Agent 工作台抽屉。

#### Scenario: 总览加载成功

- **WHEN** `/api/team/overview` 返回 Agent 列表与汇总
- **THEN** 卡片网格按 Agent 逐卡渲染角色/职责/负责域/今日
  产出/待批准/状态，顶部汇总数值与接口一致

#### Scenario: 总览接口未就绪

- **WHEN** `/api/team/overview` 返回 404 或网络失败
- **THEN** 页面展示真实空状态并明示「团队接口尚未就绪」类
  文案，提供重新加载按钮，MUST NOT 展示任何编造的 Agent
  产出或状态数字

### Requirement: 单 Agent 工作台抽屉

工作台 SHALL 以右侧抽屉呈现，数据来自
GET `/api/team/agents/{id}/workbench`，含五个区块：工作记录
（时间线：动作/时间/状态）、产出物（标题/类型/时间，可展开
摘要）、待批准事项（标题/类型/时间）、历史运行（运行 id/
目标/状态/时间，点击可跳运行回放 Tab 并选中该运行）、成本
归集（按模型或按日汇总的成本与调用数；无成本数据时明示
「暂无成本数据」）。接口未就绪时 SHALL 展示抽屉骨架与真实
空状态说明，MUST NOT 编造工作记录。

#### Scenario: 工作台五区块渲染

- **WHEN** 用户点击某 Agent 卡片且工作台接口返回数据
- **THEN** 抽屉展示该 Agent 的工作记录、产出物、待批准事项、
  历史运行与成本归集，数值与接口一致

#### Scenario: 历史运行跳回放

- **WHEN** 用户在工作台历史运行中点击某次运行
- **THEN** 抽屉关闭、切换到运行回放 Tab 并加载该运行的回放

### Requirement: 协作流水线可视化

协作流水线 Tab SHALL 展示多 Agent 协作链路：每条流水线为一行
节点链（节点卡含 Agent 名、动作、状态徽章、耗时），节点间以
连线连接，每步状态着色（已完成/运行中/待执行/失败/待审批）。
数据来自 GET `/api/team/pipelines`。流水线 SHALL 可展开查看
步骤明细（输入摘要/产出摘要/证据引用）。接口未就绪或无流水线
时 SHALL 展示真实空状态并说明流水线在团队运行后产生。

#### Scenario: 流水线链路渲染

- **WHEN** `/api/team/pipelines` 返回含多步的流水线
- **THEN** 每步以节点卡呈现且状态着色与接口一致，连线顺序
  与步骤顺序一致

### Requirement: LangGraph 协作图 SVG 可视化

协作图 Tab SHALL 以 SVG 渲染 LangGraph 图：节点按图结构布局
（后端提供坐标时用后端坐标，否则前端按拓扑分层自动布局），
节点按状态着色（空闲/运行中/已完成/失败/待审批），边以连线
呈现并标注条件边标签（如有）。数据来自 GET `/api/team/graph`。
点击节点 SHALL 展示节点详情（Agent/职责/最近状态/最近运行）。
接口未就绪时 SHALL 展示真实空状态，MUST NOT 用静态假图冒充
真实图结构；自动布局仅在后端返回真实节点/边数据时进行。

#### Scenario: 协作图节点状态着色

- **WHEN** `/api/team/graph` 返回节点与边且某节点状态为运行中
- **THEN** 该节点以运行中颜色高亮，其余节点按各自状态着色，
  点击节点展示其详情

### Requirement: 运行回放

运行回放 Tab SHALL 提供运行选择器（数据来自既有
GET `/api/team/runs`）与回放播放器：选中运行后加载
GET `/api/team/runs/{id}/replay` 的 trace 时间线，支持播放/
暂停/单步前进/后退/进度拖动；当前步高亮并展示 Agent、动作、
工具调用（工具名与状态）、耗时、成本（单步与累计）、输入与
输出（可展开查看结构化内容）。回放接口未就绪时 SHALL 回退到
既有 GET `/api/team/runs/{id}` 的 steps 构造时间线并明示
「回放接口未就绪，当前为步骤级回放」；运行列表为空时展示
真实空状态。

#### Scenario: 回放播放

- **WHEN** 用户选中一次已完成运行并点击播放
- **THEN** 时间线按步推进高亮，每步展示工具调用/耗时/成本，
  播放结束停在最后一步

#### Scenario: 回放接口未就绪回退

- **WHEN** `/api/team/runs/{id}/replay` 返回 404
- **THEN** 页面以运行详情 steps 构造步骤级回放并明示口径，
  工具调用与成本字段缺失处显示「—」而非编造

### Requirement: 业务域驻场 Agent 卡

系统 SHALL 提供 `ResidentAgentCard` 组件（props: `domain`,
`onNavigate`），供各业务域页面顶部驻场：展示该域负责 Agent
的名称、正在做什么（当前动作或「空闲」）、最近产出（标题与
时间）、待批准数；提供「进入工作台」按钮跳转团队中心对应
Agent 工作台。数据来自 GET `/api/team/resident/{domain}`。
接口未就绪或该域无驻场 Agent 时 SHALL 展示诚实降级文案
（如「该域 Agent 状态暂不可用」），MUST NOT 编造产出。

#### Scenario: 驻场卡展示域状态

- **WHEN** 业务域页面渲染驻场卡且接口返回该域 Agent 状态
- **THEN** 卡片展示 Agent 名、当前动作、最近产出与待批准数，
  点击按钮跳转团队中心并打开该 Agent 工作台

### Requirement: 今日运营团队状态条

系统 SHALL 提供 `TeamStatusBar` 组件，供今日运营驾驶舱顶部
使用：展示在岗 Agent 数、今日完成数、待批准总数（数据来自
GET `/api/team/overview` 汇总），点击跳转团队中心。接口未就绪
时 SHALL 显示「团队状态暂不可用」并保留跳转入口，MUST NOT
阻塞驾驶舱其余内容渲染。

#### Scenario: 状态条汇总与降级

- **WHEN** 驾驶舱加载且 overview 接口可用
- **THEN** 状态条三项数值与接口汇总一致；接口不可用时状态条
  显示不可用文案且驾驶舱正常渲染

### Requirement: 错误友好与数据诚实

团队中心全部组件 SHALL 经 `friendlyError` 展示错误，MUST NOT
把状态码、接口路径、堆栈或英文异常原文展示给运营用户（细节
仅进控制台）。后端响应字段 SHALL 防御式归一化：容忍别名字段
与缺失字段；缺失的数值 SHALL 显示「—」而非 0，缺失的列表
SHALL 显示真实空状态。所有加载失败 SHALL 提供重新加载入口。

#### Scenario: 接口报错友好展示

- **WHEN** 任一团队接口返回 500
- **THEN** 页面展示中文友好文案与重新加载按钮，不出现状态码
  或路径原文

### Requirement: 驻场横幅显形规则

业务域驻场横幅 SHALL 仅当该域存在待批准事项或运行中任务时
显形，显示计数与一键处理入口（待批准可直接批准/驳回或直达
对应处理页）；无待批准且无运行中任务时 SHALL 不渲染横幅。
横幅 MUST NOT 显示「接口尚未就绪」类占位文案；接口失败时
SHALL 静默不渲染并将错误记入控制台。横幅 SHALL 显示该域
驻场 Agent 的真实名称与职责、最近产出（真实条目）与一键执行
主动作（如巡检生成今日编排）。

#### Scenario: 有待批准时显形

- **WHEN** 某域有待批准事项且用户打开该域页面
- **THEN** 横幅出现，显示待批准计数与每条事项的批准/驳回按钮

#### Scenario: 无事时不显示

- **WHEN** 某域无待批准事项且无运行中任务
- **THEN** 页面不渲染驻场横幅，不占位

### Requirement: 域-Agent 映射校正

驻场映射 SHALL 为：交易中心=Order Agent、库存履约=Inventory
Agent、营销中心=Campaign Agent、商品中心=Selector（Scout 与
PriceWatch 为其下属动作）、客户中心=Support、市场洞察=Trend/
Brand、数据分析=Reporter、今日运营=Supervisor。resident 接口
SHALL 返回该映射下的 Agent 条目（含职责文案），下属动作以
sub_actions 列出。

#### Scenario: 订单域驻场为 Order Agent

- **WHEN** 请求 GET /api/team/resident/orders
- **THEN** agents 首项为 Order Agent，职责为订单处置相关文案

### Requirement: resident 可操作字段与运行中任务

resident SHALL 新增 outputs（每项 kind/title/at/ref{kind,id,
route}）、pending 每项的 action（kind/id/actionable，审批门含
gate）与 source_agent、running（每项 agent/task/current_tool/
started_at/elapsed_seconds/ref）、visible（pending_count>0 或
running 非空时为 true）、primary_action、doing_text，并保留
agents/doing/recent_outputs/pending 等旧字段。域别名
（selection/listing/support/hotspots/review 等）SHALL 解析到
canonical 域并返回 requested_domain。overview SHALL 新增
running 列表与 summary.running_count，团队状态条据此显示
进行中任务实时行（谁在调什么工具、已耗时）。

#### Scenario: 运行中任务显形

- **WHEN** 某域有运行中的分析链或团队运行
- **THEN** resident.running 含该任务的 Agent、当前阶段与
  已耗时秒数，visible=true

#### Scenario: 状态条进行中行

- **WHEN** overview.running 非空
- **THEN** 团队状态条显示「进行中：{Agent} {当前工具} · 已耗时
  {时长}」实时行

### Requirement: 提案忽略记录

运营端忽略自动化提案时 SHALL 可选择反馈原因（如不适合我的
店铺/时机不对/证据不足/其他），后端 SHALL 记录忽略原因并将
提案置为 rejected，重复忽略已决策提案 SHALL 返回冲突错误。

#### Scenario: 带原因忽略提案

- **WHEN** 用户选择「证据不足」忽略某待审批提案
- **THEN** 提案状态变为 rejected，忽略记录含该原因与操作者
