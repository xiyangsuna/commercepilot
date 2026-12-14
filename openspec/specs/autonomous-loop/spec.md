# autonomous-loop Specification

## Purpose

自主循环 Agent 能力：LangGraph 收敛为编排骨架后，深度分析、热点解读、客服对话三类开放任务的推理引擎。提供规划→工具取证→反思证据充分性→不足继续查→产出结论的自主循环，以步数预算、成本上限、证据增量检查、Critic 终审门禁四道硬缰绳约束不失控；逐轮轨迹进 trace 可回放；与固定六阶段链同黄金集 A/B 评估。

## Requirements

### Requirement: 自主循环推理引擎

系统 SHALL 提供 LoopEngine：对开放任务执行
「规划→工具取证→反思证据充分性→不足继续查→产出结论」的
自主循环。规划器 SHALL 支持 LLM 规划（经 LLMClient 工具
调用协议调度工具注册表）与规则规划（按证据缺口优先级固定
策略迭代取证）两种实现；无 LLM key 时 MUST 使用规则规划
并在产出中标注 rule 模式，MUST NOT 假装 LLM 推理；LLM
规划中途失败时 SHALL 降级规则规划并明示 degraded 原因。
循环引擎 SHALL 以服务/节点形式（run_loop_task / loop_node）
可被 LangGraph 编排骨架调用，LangGraph 流水线本身不承担
开放推理节点的固定流程。

#### Scenario: 证据不足时继续查

- **WHEN** 某轮取证后反思发现证据缺口（缺证据种类/带价样本
  不足/独立来源不足）且仍有工具可补
- **THEN** 循环进入下一轮并调度能补该缺口的工具，而不是
  直接产出结论

#### Scenario: 无 key 规则版循环诚实标注

- **WHEN** 未配置 LLM key 运行循环任务
- **THEN** 规划器为规则规划，运行记录与结论标注 mode=rule
  及规则口径说明

### Requirement: 四道缰绳硬约束

循环 SHALL 受四道硬约束，触发时停止循环并在运行记录中
明示 stop_reason 与触发细节：

- 步数预算：步数上限可配置，默认 12 步；达到上限即停
  （stop_reason=step_budget）。
- 成本上限：LLM 用量逐轮落成本台账（llm_usage 事件），
  累计成本达到上限（默认取 LLM 配置 max_cost_cny，可
  配置）即停（stop_reason=cost_cap），明示累计成本与上限。
- 证据增量检查：证据以指纹去重计数，连续两轮无新证据
  即停（stop_reason=no_new_evidence）。
- Critic 终审门禁：结论 MUST 过 Critic 门禁才放行；不过
  门禁时结论降为「证据不足」并逐项列明拦截原因
  （status=blocked_by_critic），MUST NOT 给出 go/watch/
  no_go 或等价放行结论。

#### Scenario: 步数预算触发

- **WHEN** 规划器持续要求取证且步数达到配置上限
- **THEN** 循环停止，stop_reason=step_budget，步数等于上限

#### Scenario: 成本上限触发

- **WHEN** LLM 累计成本达到配置上限
- **THEN** 循环停止，stop_reason=cost_cap，成本台账可按
  run_id 查到逐轮用量

#### Scenario: 证据增量停滞触发

- **WHEN** 连续两轮工具返回的证据指纹与既有证据全部重复
  （无新证据）
- **THEN** 循环停止，stop_reason=no_new_evidence

#### Scenario: Critic 门禁拦截

- **WHEN** 循环产出结论但证据不满足 Critic 硬门槛
  （如独立来源 <2 或带价样本不足）
- **THEN** 结论为「证据不足」，gate.reasons 列明原因，
  运行状态为 blocked_by_critic

### Requirement: 三类开放任务入口

系统 SHALL 为深度分析、热点解读、客服对话三类开放任务各
提供自主循环入口（POST /api/loop/analysis/start、
/api/loop/hotspot/start、/api/loop/support/start），返回
run_id 后后台执行，GET /api/loop/runs/{run_id} 可轮询
轮次与结论。客服循环产出 MUST 为待人工审批草稿，
MUST NOT 自动发送。

#### Scenario: 客服循环只产草稿不发送

- **WHEN** 客服循环完成分流、政策取证与草稿生成
- **THEN** 工单状态为待审批（pending_approval），无发送记录

### Requirement: 循环轨迹可观测与回放

每轮循环的计划、工具调用、证据增量、反思结论与预算状态
SHALL 写入 trace 存储；GET /api/loop/runs/{run_id}/replay
SHALL 返回可逐轮展开的回放数据（轮次序与 trace 事件一致）。

#### Scenario: 回放逐轮展开

- **WHEN** 对已完成循环运行请求回放
- **THEN** 返回轮次列表，每轮含计划、工具结果、证据增量与
  反思结论，轮次序与执行序一致

### Requirement: 循环与固定链 A/B 评估

系统 SHALL 在链条黄金集（只读引用 A 线 chain_golden）上
对自主循环与固定链做同集 A/B 对比，输出命中率、置信校准
（ECE）、延迟、成本与循环指标（平均步数、证据增量曲线、
预算内完成率、Critic 拦截率），报告写入
docs/eval/loop-ab-report.md，原始证据落
backend/evidence/deep2-loop/，数字如实报告（含循环更慢
更贵的代价）。

#### Scenario: A/B 报告产出

- **WHEN** 运行循环 A/B 评测
- **THEN** 报告含两臂的命中率/校准/延迟/成本对比表与循环
  四指标，样本数与运行口径注明
