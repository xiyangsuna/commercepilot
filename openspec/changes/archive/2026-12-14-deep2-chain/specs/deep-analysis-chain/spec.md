# deep-analysis-chain 增量（deep2-chain）

## ADDED Requirements

### Requirement: Critic 证据深度质疑扩展

Critic 阶段 SHALL 在既有质疑面之外新增三类证据深度质疑：
过期证据（stale_evidence：非演示证据抓取时间距今 >90 天，
商品证据全过期为 high、过期占比 >50% 为 medium）、证据冲突
（evidence_conflict：价格带证据中位与商品证据价格中位偏离
>40%，或候选判定为 go 但利润为负的符号矛盾，均为 high）、
数字陷阱（numeric_trap：带价商品去重后有效样本 <3 为 high，
异常价（≤0 或偏离中位 20 倍以上）占比 >30% 为 high、其余
异常价为 medium，毛利率越界（>1 或 <-1）为 high）。每条新
质疑 SHALL 有成对回应（接受/反驳/需补证）并进入未决清单
（接受/需补证时）。

#### Scenario: 过期证据被质疑

- **WHEN** 全部商品证据抓取时间为 180 天前且其余门槛达标
- **THEN** Critic 输出 high 级 stale_evidence 质疑与其回应，
  结论降为「证据不足」且 gate.reasons 列明过期原因

#### Scenario: 证据冲突被质疑

- **WHEN** 价格带中位为 ¥100 而商品证据价格中位为 ¥300
- **THEN** Critic 输出 high 级 evidence_conflict 质疑，结论
  降为「证据不足」

#### Scenario: 重复样本虚增被拦截

- **WHEN** 带价样本 24 条但去重后仅 2 个独立商品
- **THEN** Critic 输出 high 级 numeric_trap 质疑，结论降为
  「证据不足」

#### Scenario: 价格冲突两级与趋势冲突

- **WHEN** 价格带中位与商品价中位偏离 30%，或趋势阶段为
  「衰退」但候选判定为 go
- **THEN** Critic 输出 medium 级 evidence_conflict 质疑，
  结论可放行但质疑进入未决清单与结论局限

#### Scenario: 复合风险叠加拦截

- **WHEN** 未决质疑达 3 类以上且含 high 级（如单平台+
  幸存者偏差+敏感度脆弱叠加）
- **THEN** 硬门槛以复合风险拦截结论为「证据不足」，
  gate.reasons 列明叠加的质疑类型

### Requirement: 硬门槛扩展与置信度校准输出

结论合成的硬门槛 SHALL 在既有三条件（独立来源 <2、Critic
未跑完、带价样本不足）之外增加：存在未决 high 级
stale_evidence / evidence_conflict / numeric_trap 质疑时，
MUST NOT 给出 go/watch/no_go，结论 SHALL 为「证据不足」且
gate.reasons 逐项列明。结论置信度 SHALL 同时输出原始证据
强度分（confidence.score，既有口径不变）与校准分
（confidence.calibrated_score，结论正确概率口径：放行时对
原始分向 0.5 收缩，拦截时按门槛失败决定性计算），并标注
校准口径说明。

#### Scenario: 校准分随结论输出

- **WHEN** 链条完成合成阶段
- **THEN** conclusion.confidence 同时含 score 与
  calibrated_score（0-1），且 calibrated_score 口径有文字说明

### Requirement: 链条黄金集评测与校准报告

系统 SHALL 提供链条黄金集（≥15 条对抗/边界用例，覆盖证据
冲突、单源、过期、数字陷阱、应拒绝与放行边界，每条标注
期望拦截/放行与期望判定）与离线评测运行器：真跑 Critic+
合成（及端到端子集）后 SHALL 输出混淆矩阵、拦截率
（坏结论被拦截比例）、误杀率（好结论被拦截比例）、置信度
分桶正确率与 ECE（原始分与校准分各一份）、证据链覆盖率；
数字 SHALL 写入 docs/eval 链条评测报告，原始结果 SHALL
落证据目录，且 SHALL 注明与上一轮基线的对比及基线来源。
无 LLM key 时评测 SHALL 在规则专家口径下运行并明示，
LLM 路径数字 MUST NOT 编造（标 needs_key）。

#### Scenario: 评测产出混淆矩阵与 ECE

- **WHEN** 运行链条评测运行器
- **THEN** 输出含 TP/FP/FN/TN 混淆矩阵、拦截率、误杀率、
  分桶表与 ECE，并与上一轮基线并列对比
