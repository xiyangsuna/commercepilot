# Change: 任务执行韧性与推理优化（替代路线引擎 / 思考优化 / 工具调用优化 / 障碍验收 / 韧性治理）

## Why

用户 2026-12-16 20:01 指令：「核心功能就是需要真正能执行一个任务
不断，想办法有没有替代的路子去搜寻，继续优化思考调用工具的能
力」。上一轮（agent-ux-smoothness）解决了卡死、澄清、证据修复与
负担问题，但执行韧性仍停留在「证据修复 3 轮」单层机制：数据源
单一路径失败时缺乏系统性的替代路线搜寻，规划/反思/工具选择的
质量也未量化优化。本轮以「一条路走不通就自动找替代路线继续执
行到底」为核心，障碍任务集验收：单路阻断下绕路成功率、任务完
成率、0 中断、0 无声放弃。

## What Changes

- 替代路线引擎（route-engine）：路线类型五类（换数据源/换工具/
  换查询策略/换执行策略/换模型角色重试），每条路线含触发条件、
  尝试预算、收益评估；路线切换事件 route.attempted/route.switched/
  route.exhausted 执行流可见；全部穷尽才有界收尾+行动卡。证据修
  复整合为路线类型之一。
- 思考优化（thinking-optimization）：规划粒度/依赖/并行识别/自
  检；反思结构化（缺什么/哪条路线补/置信度）；多跳证据链拼接；
  assumed 假设验证与推翻重规划。规划成功率与反思纠错率可测。
- 工具调用优化（tool-routing）：语义路由+历史成功率加权选择；
  参数 schema 前置校验+记忆复用+失败修复重试；同一步并行取证；
  长结果压缩保关键字段；按证据缺口动态预算。命中率/参数一次成
  功率/平均调用数可测。
- 韧性验收（resilience-acceptance）：障碍任务集 ≥10（数据源不可
  用/工具报错/查询无结果/模型超时/证据冲突/组合阻断），指标落
  backend/evidence/agent-resilience/；上一轮 10 问题+21 矩阵回归。
- 韧性治理（resilience-governance）：管理端路线策略配置（预算/
  数据源优先级/路由权重）、绕路决策审计、韧性指标卡；运营端执
  行流路线条目人话呈现。

## Impact

- Affected specs: route-engine（新）、thinking-optimization（新）、
  tool-routing（新）、resilience-acceptance（新）、
  resilience-governance（新）；evidence-repair 行为整合入路线引擎
  （事件兼容）。
- Affected code: backend/app/agent_routes.py（新）、
  agent_thinking.py（新）、agent_tool_routing.py（新）、
  agent_evidence_repair.py、agent_supervisor.py、agent_loops.py、
  工具注册表/网关、agent_events.py；frontend admin 韧性面板、
  agent 事件映射；docs 与 README 指标。
- 红线不变：证据硬门（替代路线数据同样带来源+时间+哈希）、写动
  作审批、真实数据口径；绕路不许编造证据。
