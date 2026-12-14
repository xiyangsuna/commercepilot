# Change: Agent 团队中心后端（团队数据聚合 + Supervisor 每日编排）

## Why

运营端新建「Agent 团队中心」一等域：商家要看见 11 个 Agent 各自
在干什么、今天产出了什么、有哪些事项等他批准，并能回放任意一次
运行的完整轨迹（工具调用/耗时/成本）。现有数据面已齐备但分散：
runs/trace_events（团队与分析运行轨迹）、客服工单（待批准）、
选品链 pipeline_runs（审批门）、自动化提案 proposals、热点、
知识库 playbook、LLM 成本台账（trace_events.llm_usage 按 run/agent
记录）、深度分析链 analysis_chain_runs/analysis_stages。缺一层
面向「团队」的聚合与编排接口：按 Agent 归集产出/待批准/成本、
协作流水线状态、业务域驻场卡、Supervisor 每日待办编排、协作图
结构与渠道适配器状态。管理后台（platform_admin_router）已建
AGENT_ROSTER 名册（11 个 Agent），本变更复用该名册为单一数据源，
不另建一份。

## What Changes

- 新增 `backend/app/services/team.py`：团队聚合逻辑。导入
  platform_admin_router.AGENT_ROSTER 并叠加业务域归属
  （Supervisor→今日运营、Scout/Selector/Critic/Listing/Launch→
  商品中心、Support→客户中心、Trend/Brand→市场洞察、Reporter→
  数据分析、Knowledge→知识库）。防御式读取：其他域表不存在或
  读取失败时返回空集合并在 `sources` 中明示可用性，不报错。
- 新增 `backend/app/team_router.py`（main.py 注册由协调者合并）：
  - GET /api/team/overview：每 Agent 角色/职责/负责域/今日运行数/
    今日产出物数（口径明示）/待批准数（工单待批、选品审批门、
    自动化提案按域归属）/最近运行状态；团队汇总（在岗数、今日
    完成、待批准总数、今日成本）。
  - GET /api/team/agents/{agent_id}/workbench：工作记录（历史
    运行）、产出物（结论/草稿/报告引用）、待批准事项（带可跳转
    目标引用）、成本归集（今日/累计，来自 llm_usage 台账按
    agent 字段，口径明示）。
  - GET /api/team/pipelines：四条协作流水线（选品链、客服链、
    深度分析六阶段链、上架链）+ 每步最近真实状态（取最近一次
    相关运行的阶段状态，无运行标 idle 并明示）。
  - GET /api/team/runs/{run_id}/replay：运行回放时间线（trace
    事件的工具调用/耗时/成本/输入输出摘要），合并深度分析链
    阶段记录（analysis_stages）与 pipeline 产物。
  - GET /api/team/resident/{domain}：业务域驻场卡（products/
    orders/inventory/customers/marketing/insight/analysis）：
    该域 Agent 最近活动、最近产出、待批准事项清单。
  - POST /api/team/supervisor/today：Supervisor 每日编排，汇总
    各域生成今日待办提案（客服待批/选品建议/库存预警/订单
    异常/活动提醒），每条标注来源 Agent 与依据引用 id，落库
    supervisor_todos，同日同源去重。GET 列表；POST approve 按
    类型执行后续动作（客服待批→仅跳转工单审批不自动发送；
    选品建议→生成选品调查任务记录；库存预警→生成采购草稿
    记录；其余→已批准待人工处理）；POST reject 驳回留痕。
  - GET /api/team/graph：LangGraph 协作图结构（团队图/分析图/
    选品上架图/深度分析链），节点与边与真实编排一致（路由函数
    内省 + 图构建定义静态映射并注释来源），节点带最近状态。
  - GET /api/team/channels：渠道列表（淘宝/拼多多/抖音/京东/
    跨境）+ 适配器状态（needs_config/已连接，取自商品/订单域
    适配器定义）+ 各渠道商品/订单计数（防御式统计）。
- 新增自有表（team.py 幂等建表）：supervisor_todos、
  selection_investigations（选品调查任务）、purchase_drafts
  （采购草稿）。不改既有表结构。
- 新增 backend/tests/test_team.py；证据
  backend/evidence/domain-team-center/（真实数据跑 overview/
  supervisor 生成/回放样本）。

## Impact

- Affected specs: agent-team-center（新增）
- Affected code: backend/app/team_router.py（新）、
  backend/app/services/team.py（新）、backend/tests/test_team.py
  （新）。不改 main.py（协调者合并注册）、不改 api.ts、不改
  既有服务与表结构；只读消费既有域数据，写操作仅限自有三表。
- 安全边界：Supervisor 批准动作不自动发送客服回复、不自动
  下单采购、不自动批准 pipeline 审批门；仅生成任务/草稿记录
  或标记待人工处理。
