# agent-team-center Specification

## Purpose

运营端「Agent 团队中心」的数据面：按 Agent 归集今日运行、产出、
待批准与 LLM 成本，提供协作流水线状态、运行回放、业务域驻场卡、
Supervisor 每日编排待办、协作图结构与渠道适配器状态，让商家
看见 11 个 Agent 各自在干什么、产出了什么、有哪些事项等他批准。
Agent 名册以管理后台 AGENT_ROSTER 为单一数据源；其他域数据
防御式读取（不可用时空降级并明示）；Supervisor 批准不自动发送
客服回复、不自动下单、不自动批准选品链审批门。

## Requirements

### Requirement: 团队总览聚合

系统 SHALL 提供 GET /api/team/overview：以管理后台名册
AGENT_ROSTER 的 11 个 Agent 为单一数据源，每 Agent 返回角色、
职责、负责业务域、今日运行数（trace_events 当日按 agent 去重
run 数）、今日产出物数（分 Agent 口径统计并明示口径）、待批准
数（工单待批归 Support、选品审批门归对应阶段 Agent、自动化
提案归 Supervisor、运行内待批按类型归属）、最近运行状态。
响应 SHALL 含团队汇总（在岗数、今日完成、待批准总数、今日
成本）与 sources 可用性明示；域表不存在时 SHALL 返回空计数
并标注不可用，MUST NOT 报错。域归属：Supervisor→今日运营、
Scout/Selector/Critic/Listing/Launch→商品中心、Support→客户
中心、Trend/Brand→市场洞察、Reporter→数据分析、Knowledge→
知识库。

#### Scenario: 总览反映真实待批准

- **WHEN** 存在 2 张 pending_approval 工单与 1 条 pending 提案
- **THEN** Support 待批准数为 2、Supervisor 待批准数为 1，团队
  待批准总数为 3

#### Scenario: 无数据域不报错

- **WHEN** 库存/订单等域表尚不存在时调用 overview
- **THEN** 接口返回 200，相关计数为 0 且 sources 明示该域不可用

### Requirement: Agent 工作台

系统 SHALL 提供 GET /api/team/agents/{agent_id}/workbench：
返回该 Agent 的历史运行列表（来自 trace_events 按 agent 聚合
并标注运行种类与状态）、产出物列表（运行步骤结论/工单草稿/
上架物料/报告/选品结论/playbook 等真实引用）、待批准事项
（每项带可跳转目标引用 kind+id）、成本归集（今日与累计的
token/费用/调用数，来自 trace_events 的 llm_usage 台账按
agent 字段归集，响应明示口径；规则引擎零成本时如实为 0）。
agent_id 不在名册中 SHALL 返回 404。

#### Scenario: 工作台成本归集

- **WHEN** 某 Agent 今日有 2 条 llm_usage 台账记录
- **THEN** workbench 成本今日调用数为 2，费用等于两条记录之和

#### Scenario: 未知 Agent 返回 404

- **WHEN** 请求不存在的 agent_id
- **THEN** 返回 404 且不产生副作用

### Requirement: 协作流水线视图

系统 SHALL 提供 GET /api/team/pipelines：四条预定义协作链
（选品链 Scout→Selector→Critic→结论、客服链 Support→人工
审批→发送、深度分析链六阶段、上架链 Selector→Listing→护栏
→导出），每步返回最近真实状态（取最近一次相关运行的阶段
状态：已完成/等待审批/进行中/失败），无任何相关运行时该步
SHALL 标 idle 并明示无运行记录，MUST NOT 伪造进度。

#### Scenario: 分析链阶段状态来自最近运行

- **WHEN** 最近一次深度分析链运行的 critic 阶段已完成、合成
  阶段进行中
- **THEN** 分析链 critic 步状态为已完成、合成步为进行中，其余
  已完成阶段如实呈现

#### Scenario: 无运行标 idle

- **WHEN** 从未运行过上架链
- **THEN** 上架链各步状态为 idle 并注明无运行记录

### Requirement: 运行回放

系统 SHALL 提供 GET /api/team/runs/{run_id}/replay：返回运行
时间线（每步事件类型、Agent、节点、工具调用信息、耗时、
token 与成本、输入/输出摘要），并合并深度分析链阶段记录
（analysis_stages，含阶段耗时与证据引用数）与选品上架链产物
记录。汇总 SHALL 含总耗时、总成本、参与 Agent 与运行状态。
run_id 不存在（无轨迹且无运行记录）SHALL 返回 404。

#### Scenario: 回放合并分析链阶段

- **WHEN** 对一次深度分析链运行请求回放
- **THEN** 时间线含六阶段记录且每阶段带状态与耗时，汇总成本
  与轨迹事件成本之和一致

### Requirement: 业务域驻场卡

系统 SHALL 提供 GET /api/team/resident/{domain}（domain 取
products/orders/inventory/customers/marketing/insight/
analysis）：返回该域驻场 Agent 列表、正在做什么（最近一次
运行/活动）、最近产出、待批准事项数与清单。未知 domain
SHALL 返回 404。域数据不可用时 SHALL 返回空清单并明示。

#### Scenario: 客户中心驻场卡

- **WHEN** 存在待批准工单时请求 resident/customers
- **THEN** 返回 Support 驻场信息且待批准清单含该工单引用

### Requirement: Supervisor 每日编排待办

系统 SHALL 提供 POST /api/team/supervisor/today：汇总各域
真实数据生成今日待办并落库 supervisor_todos——客服待批
（pending_approval 工单）、选品建议（热点与已完成分析链的
Go 结论、选品链待批审批门）、库存预警（库存 alerts 防御式
读取）、订单异常（超时未发货/退款中订单，防御式读取）、活动
提醒（临近开始的营销活动）。每条待办 SHALL 标注来源 Agent、
业务域与依据引用 id；同日同类型同引用 SHALL 去重不重复
生成。GET /api/team/supervisor/todos SHALL 支持按状态筛选
列出待办。

#### Scenario: 生成待办并去重

- **WHEN** 连续两次调用 supervisor/today 且数据未变
- **THEN** 第二次不新增重复待办，返回去重跳过计数

#### Scenario: 待办标注来源与依据

- **WHEN** 生成一条库存预警待办
- **THEN** 待办含来源 Agent、SKU 引用 id 与库存/阈值依据

### Requirement: 待办批准与驳回

系统 SHALL 提供 POST /api/team/supervisor/todos/{id}/approve
与 reject。批准 SHALL 按类型执行后续动作：客服待批仅标记
跳转工单审批（MUST NOT 自动发送回复）；选品建议生成选品
调查任务记录（落 selection_investigations）；库存预警生成
采购草稿记录（落 purchase_drafts，建议量明示为启发式待人工
确认，MUST NOT 自动下单）；无自动动作的类型标记已批准待
人工处理。批准/驳回 SHALL 记录操作者与时间；对已决待办
重复决策 SHALL 返回 409；待办不存在 SHALL 返回 404。

#### Scenario: 批准选品建议生成调查任务

- **WHEN** 批准一条选品建议待办
- **THEN** 生成一条选品调查任务记录且待办状态为已批准并含
  任务引用

#### Scenario: 批准客服待批不自动发送

- **WHEN** 批准一条客服待批待办
- **THEN** 工单状态保持 pending_approval，待办动作结果明示
  需在工单审批处人工批准发送

#### Scenario: 重复决策冲突

- **WHEN** 对已批准待办再次批准
- **THEN** 返回 409 且状态不变

### Requirement: 协作图结构

系统 SHALL 提供 GET /api/team/graph：返回协作图（团队路由图、
深度分析图、选品上架图、深度分析链阶段图）的节点与边，节点
标注对应 Agent 与最近状态，结构 SHALL 与真实编排一致（团队
图边由 route_goal 路由内省推导，分析图/上架图节点边与图构建
定义一致并注释来源文件，分析链阶段取 analysis_chain.STAGES）。

#### Scenario: 图节点带真实最近状态

- **WHEN** Critic 今日有轨迹事件
- **THEN** 图中 Critic 节点状态为今日活跃并带最近活动时间

### Requirement: 渠道状态

系统 SHALL 提供 GET /api/team/channels：返回淘宝/拼多多/
抖音/京东/跨境五渠道的适配器状态（needs_config 或已连接，
取自商品与订单域适配器定义，MUST NOT 伪造已连接）与各渠道
商品数、订单数（防御式统计，表不存在时计数为 0 并明示）。

#### Scenario: 未授权渠道如实标注

- **WHEN** 商家未完成平台授权
- **THEN** 对应渠道适配器状态为 needs_config 并给出接入路径
  说明
