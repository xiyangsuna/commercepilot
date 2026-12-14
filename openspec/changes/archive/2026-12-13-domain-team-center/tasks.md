# Tasks: domain-team-center

## 1. 团队聚合服务
- [x] 1.1 backend/app/services/team.py：复用 platform_admin_router.AGENT_ROSTER + 业务域归属映射；防御式读取层（表可用性探测+空降级+sources 明示）；自有表 supervisor_todos/selection_investigations/purchase_drafts 幂等建表
- [x] 1.2 总览聚合：每 Agent 今日运行数（trace 去重 run）/今日产出物数（分 Agent 口径+output_basis 明示）/待批准（工单/选品审批门/提案/运行内待批按域归属）/最近状态；团队汇总（在岗/今日完成/待批准总数/今日成本）
- [x] 1.3 工作台：历史运行（trace 按 agent 聚合+运行种类/状态）、产出物（步骤结论/草稿/物料/报告/结论/playbook 引用）、待批准事项（可跳转目标引用）、成本归集（llm_usage 按 agent 今日/累计，口径明示）
- [x] 1.4 流水线四链（选品/客服/分析六阶段/上架）最近真实状态（无运行 idle 明示）；运行回放（trace 时间线+分析链阶段+pipeline 产物合并，404 语义）；驻场卡七域
- [x] 1.5 Supervisor 编排：today 生成（客服待批/选品建议/库存预警/订单异常/活动提醒，来源 Agent+依据引用+同日去重）；approve 按类型动作（客服不自动发送/选品生成调查任务/库存生成采购草稿/其余待人工）；reject 留痕；409/404 语义
- [x] 1.6 协作图（route_goal 内省+图构建定义映射+STAGES，节点最近状态）；渠道状态（适配器 needs_config+商品/订单防御式计数）

## 2. 路由与测试
- [x] 2.1 backend/app/team_router.py：8 组端点（overview/workbench/pipelines/replay/resident/supervisor today+todos+approve+reject/graph/channels），文件头注明 main.py 挂载方式；不改 main.py/api.ts
- [x] 2.2 backend/tests/test_team.py：总览待批准归属/工作台成本/404、流水线状态与 idle、回放合并、驻场卡、Supervisor 生成去重与三类批准动作、409、图与渠道；pytest 全绿

## 3. 收尾
- [x] 3.1 证据 backend/evidence/domain-team-center/：真实数据（团队运行+分析链+工单+库存/订单样本）跑 overview/supervisor 生成/回放样本 JSON + 测试结果 + 合并指令
- [x] 3.2 OpenSpec validate --strict 通过后 archive -y 归档
