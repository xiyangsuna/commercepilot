# observability-eval Specification Delta (E4)

## ADDED Requirements

### Requirement: 线上失败/低分运行自动归因落表

系统 SHALL 对终态 Codex 运行中失败或低分者（失败/中断、质量非
verified、预算熔断、审批驳回、Critic 降级、低分越阈）自动归因
落 `run_failure_attribution`：run_id 外键、根因环节（意图/拆解/
工具/证据/结论/未知）、标签（budget_tripped/approval_rejected/
evidence_gap）、置信度、信号引用、标注方式、事件 seq 水位。
归因基于 trace/scores/证据链信号，规则优先；模型可选，无 key
SHALL 标注 not_configured，MUST NOT mock。verified 干净运行
MUST NOT 归因；归因失败 SHALL 隔离不阻塞主链路；事件前进后
SHALL 幂等刷新。

#### Scenario: partial 运行归因到证据环节

- **WHEN** 一次运行以 partial 终结且证据缺口已诊断、结论引用
  证据为空
- **THEN** 归因落表分类为证据环节、带 evidence_gap 标签与
  信号引用，置信度与根因说明可见

#### Scenario: verified 干净运行不归因

- **WHEN** 一次运行 completed 且 verified、无低分信号
- **THEN** 不产生归因行，聚合分母不含该运行

#### Scenario: 无模型 key 诚实降级

- **WHEN** 未配置模型 key 时触发归因
- **THEN** 规则归因照常落表，model_status 明示未配置，
  不出现伪造的模型结论

### Requirement: 归因聚合与管理后台归因视图

系统 SHALL 提供 admin-only 归因聚合 API 与管理后台归因视图：
按环节的分布计数与占比、归因覆盖率（已归因/失败低分运行）、
归因列表（运行/状态/质量/分类/标签/置信度/根因）、单条详情
（信号清单、证据引用、回放时间线入口可复现该运行轨迹）。
前端 SHALL 友好呈现、零裸 JSON，默认白色背景（深色仅可选
主题，不得为默认）。operator 与未登录访问归因 API SHALL 分别
返回 403 与 401。

#### Scenario: 分布与列表一致

- **WHEN** 管理员打开归因视图
- **THEN** 分布计数之和等于列表总数，覆盖率口径明示分母

#### Scenario: 单条详情可回放复现

- **WHEN** 管理员点开一条归因详情
- **THEN** 信号与证据引用逐条可见，并可经回放入口查看该运行
  事件时间线

### Requirement: 归因样本回流 golden 候选

系统 SHALL 支持把归因样本一键或批量生成 golden 回流候选：
候选落 `attribution_golden_candidates` 表并可导出
`backend/eval/attribution_candidates.jsonl`，每条标注来源
run_id、归因分类、任务目标、期望行为与状态 pending_review，
指纹去重（同运行同分类不重复生成），归因行 SHALL 标记已回流。
候选入正式 golden 前 SHALL 经人工审核，MUST NOT 自动入集。
存量样本不足目标条数时 SHALL 诚实标注实际条数与缺口，
MUST NOT 编造样本。

#### Scenario: 批量生成候选去重

- **WHEN** 对同一批归因样本重复生成回流候选
- **THEN** 第二次不产生重复候选，返回已存在计数

#### Scenario: 候选可追溯来源

- **WHEN** 查看任一回流候选
- **THEN** 来源 run_id、归因分类与期望行为可见，状态为待审核
