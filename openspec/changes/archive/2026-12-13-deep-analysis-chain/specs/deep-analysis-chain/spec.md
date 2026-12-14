# deep-analysis-chain Specification (delta)

## ADDED Requirements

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
