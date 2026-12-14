# deep-analysis-chain Specification

## Purpose

六阶段深度分析链条（任务理解→调查计划→取证→多专家分析→Critic
质疑→结论合成）：以真实工具取证、多专家发现、Critic 成对质疑与
硬门槛合成可追溯的经营决策结论；证据深度不足、互相冲突、过期或
含数字陷阱时拒绝给出入场判定，结论置信度同时输出证据强度原始分
与校准分，并以链条黄金集持续评测 Critic 拦截率、误杀率与校准误差。

## Requirements

### Requirement: 六阶段真实调查链条

系统 SHALL 提供六阶段深度分析链条（任务理解→调查计划→取证→
多专家分析→Critic 质疑→结论合成）。任务理解 SHALL 复述问题、
识别决策类型（类目进入/竞品对比/价格战/通用，命中词随输出）、
提取关键词并列出缺失信息与默认假设。调查计划 SHALL 给出子
问题清单（≥3），每子问题含所需证据、拟调用工具与证据标准；
计划 SHALL 可先返回前端确认/编辑（增删改子问题）后执行，
执行 SHALL 以确认计划为准驱动取证工具调度。取证 SHALL 逐个
真实调用选品数据、价格分布、热点/watchlist、品牌 SOV、知识库
playbook 与成本测算工具，每步记录来源、抓取时间、样本量与
关键数字；工具失败 SHALL 记录为缺失证据并明示原因，不得
静默吞掉或编造数据。无 LLM key 时 SHALL 用现有真实源与规则
引擎并明示口径。

#### Scenario: 计划先行可编辑

- **WHEN** 用户提交问题「车载收纳现在入场晚不晚」并生成计划
- **THEN** 返回任务理解（决策类型=类目进入、关键词=车载收纳、
  缺失信息清单）与 ≥3 个子问题（各带证据需求、工具与标准），
  用户删改子问题后确认执行，取证只调用确认计划引用的工具

#### Scenario: 取证真实记录

- **WHEN** 链条执行取证阶段
- **THEN** 每条证据含来源、抓取时间、样本量、关键数字与取证
  工具，工具调用记录含状态与耗时；某工具失败时该工具记录为
  failed 且缺失项进入结论的未知项

### Requirement: 多专家发现与 Critic 成对质疑

多专家阶段 SHALL 由选品、趋势、品牌、客服影响四专家并行产出
结构化发现，每条发现 SHALL 带证据引用 id 与口径标注；无 LLM
key 时 SHALL 用确定性规则专家（基于证据数字，标注规则口径），
有 LLM 时 SHALL 走 LLM 路径并校验引用（无效引用降级为推测），
LLM 失败 SHALL 降级规则专家并明示原因。Critic 阶段 SHALL 逐条
挑战专家发现的假设、寻找反证（样本不足、单平台偏差、成本
口径、演示占比等）并做敏感度扰动（给出翻转点）；每条质疑
SHALL 有成对回应（接受/反驳/需补证，含对结论的影响），质疑
与回应 SHALL 成对记录与展示。

#### Scenario: 发现可追溯

- **WHEN** 专家阶段完成
- **THEN** 每条发现的 evidence_ids 均指向取证阶段真实存在的
  证据 id（推测发现显式标注），且口径字段标明规则或 LLM

#### Scenario: 质疑回应成对

- **WHEN** Critic 对价格带发现提出样本不足质疑
- **THEN** 输出含该质疑（严重度/类型/建议补证）与其回应
  （立场与对结论的影响），未决质疑进入结论局限

### Requirement: 结论硬门槛与敏感度合成

结论合成 SHALL 输出置信度结论、证据链（结论→发现→证据结构）、
敏感度表（翻转点）、行动建议与风险/未知项。硬门槛：独立证据
来源 <2 个，或 Critic 阶段未跑完，或价格结论依赖的带价真实
样本不足时，系统 MUST NOT 给出 go/watch/no_go 结论，结论
SHALL 改为「证据不足」并逐项列出缺失项；门槛判定 SHALL 以
结构化字段输出（通过/失败与原因）。敏感度在无候选或样本不足
时 SHALL 明示不可得，不得编造曲线。

#### Scenario: 证据不足拒绝结论

- **WHEN** 真实源只返回单平台少量样本且独立来源 <2
- **THEN** 结论 verdict=insufficient_evidence，标题为「证据
  不足」，missing_items 逐项列出独立来源与样本缺口，六阶段
  记录仍完整落库

#### Scenario: 门槛通过给出判定

- **WHEN** 独立来源 ≥2、Critic 完成且带价样本达标
- **THEN** 结论给出 go/watch/no_go 之一，附置信度构成、敏感度
  翻转点、行动建议与风险未知项

### Requirement: 阶段落库与真实轮询

链条运行 SHALL 落库 analysis_chain_runs 与 analysis_stages
（stage/status/started_at/finished_at/duration_ms/input/output/
evidence_refs）。启动端点 SHALL 立即返回 run_id 并后台执行；
查询端点 SHALL 返回阶段记录与结论供前端轮询；前端时间线
SHALL 以真实阶段状态渲染，禁止假进度条。列表端点 SHALL 返回
历史 run 摘要。

#### Scenario: 轮询真实状态

- **WHEN** 前端启动链条后轮询 run 状态
- **THEN** 各阶段 status 随真实执行从 pending→running→
  completed 变化且带真实耗时，完成后结论区展示门槛状态

### Requirement: 快速初筛标注

既有快速路径（POST /api/analysis/start 与 deep/start）SHALL
保留，但响应 SHALL 标注 analysis_mode=quick_screen 与
mode_label=快速初筛，UI 文案 SHALL 同步标注并与深度分析分区；
快速路径结果 MUST NOT 冒充深度结论（深度结论仅认链条端点
的门槛判定）。

#### Scenario: 快速路径明示口径

- **WHEN** 调用旧分析启动端点
- **THEN** 响应含快速初筛标注与口径说明，前端快速初筛区标题
  明示「快速初筛」，深度结论区只展示链条结果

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
