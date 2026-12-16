# Agent-first P2 基线对照报告

- 生成时间：2026-12-15T16:25:47.001100+00:00
- 场景：闭环 A/B golden 用例（hotspot, selection, support, analysis, adversarial，共 99 例）
- 环境：临时 DB + 规则模式三臂；Qoder 臂经 LLMClient qoder provider

## 三臂对照（效果 / 工具数 / credits / p95）

| 臂 | n | 成功率 | 95% CI | 证据覆盖 | 平均证据条数 | 工具调用(总/均) | credits | p95 耗时 |
|---|---|---|---|---|---|---|---|---|
| 单 Agent（规则串行） | 99 | 1.0 | [0.9626, 1.0] | 0.8788 | 0.91 | 83/0.84 | 0.0 | 4.1 ms |
| 固定链（analysis_chain） | 46 | 0.0 | [0.0, 0.0771] | 1.0 | 8.02 | 872/18.96 | 0.0 | 1332.5 ms |
| 协作（Supervisor 委派） | 99 | 1.0 | [0.9626, 1.0] | 1.0 | 12.27 | 225/2.27 | 0.0 | 4716.7 ms |

### 各臂口径与限制

- **单 Agent（规则串行）**：规则执行器单角色串行；成功=rule+trace Judge 通过；证据=工具调用/有效引用计数；跳过 0 例。
- **固定链（analysis_chain）**：analysis_chain 固定六阶段；成功=链完成且产出判定（选品数值类须与期望 verdict 一致）；证据=链 gather 证据条数；跳过 53 例。
- **协作（Supervisor 委派）**：统一运行 Supervisor 路径（规则规划）；成功=交付到人工门（completed 且质量达标，或 waiting_approval/waiting_input 且已产出产物+证据）；strict_success 单列；证据=agent_evidence 条数；工具=tool.completed 事件数；跳过 0 例。
- 协作臂委派事件 288 次、真实 child run 288 个（Supervisor 已接线 agent_delegation.delegate，委派即创建真实 child run）。
- 协作臂结果分布：{'delivered_to_human_gate': 50, 'strict_success': 49}；strict 成功率 0.4949 (CI [0.3985, 0.5918])；失败原因分布：{}。
- 固定链判定分布：{'insufficient_evidence': 46}；Critic 诚实拦截率 1.0（离线环境证据以演示/种子数据为主、真实价格样本不足，链拒绝下结论；接通真实数据源后应复测）。

## 双执行器同集对比（Qoder 臂 vs 规则臂）

- 子集：每套件前 2 例，配对 n=9；credits 上限 10.0，实际消耗 10.077059。
- 规则臂：命中率 1.0 (CI [0.7009, 1.0])
- Qoder 臂：命中率 0.0 (CI [0.0, 0.2991])，p95 41483.0 ms
- 配对差异（Qoder−规则）：均值 -1.0，95% CI [-1.0, -1.0]，显著=True
- 小样本子集：CI 较宽，结论不可外推；Qoder 臂按 credits 小额上限截断，跳过用例不计入分母

## 结论边界

- 三臂成功定义不同（各臂口径已明示），跨臂比较须结合证据覆盖与工具数解读；
- 无收益的并行不默认启用（方案 §13.2）：以本报告数字决定是否扩大协作，小样本 CI 宽时不下强结论。
