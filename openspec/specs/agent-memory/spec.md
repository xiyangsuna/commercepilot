# agent-memory Specification

## Purpose

Agent 记忆协议：线程内上下文与商家长期记忆（成本、偏好、历史结
论）跨任务复用，引用必须带出处，纠正以新版取代旧版并提示冲突，
记忆可查、可改、可删；记忆是上下文引用而非业务证据，结论证据仍
须真实数据源。

## Requirements

### Requirement: 跨线程引用带出处
新任务计划阶段 SHALL 自动召回相关商家记忆并以 memory.recalled
事件给出引用（记忆内容、类别、来源运行/录入方式）；引用 SHALL 标
注「记忆为上下文引用，结论证据仍需真实数据源」。

#### Scenario: 成本参数跨线程引用
- **WHEN** 商家此前确认进价 12.5 元，新选品任务未给成本
- **THEN** 计划引用该成本记忆并带出处，利润测算标注来源

### Requirement: 纠正与冲突提示
商家纠正记忆时新版 SHALL supersede 旧版；召回命中被取代关系时
SHALL 发 memory.conflict 提示新旧值差异，后续计算使用新版。

#### Scenario: 毛利率纠正
- **WHEN** 商家把毛利率由 30% 纠正为 35%
- **THEN** 新任务引用 35% 并提示与旧值 30% 的冲突记录

### Requirement: 记忆治理
记忆 SHALL 可在运营端查看、停用/启用、删除与清空，管理端 SHALL
可审计记忆变更；被删除/停用的记忆 SHALL 不再被召回。

#### Scenario: 删除后不再引用
- **WHEN** 商家删除一条成本记忆后发起新任务
- **THEN** 召回结果不含该记忆，成本缺口走默认填充并明示

### Requirement: 向量召回真启用与 recall_method 实测标注

系统 SHALL 提供 `knowledge.embed_text`（复用 fastembed
bge-small-zh-v1.5，512 维，与知识库 embedding 同模型同缓存）；
商家记忆写入 SHALL 同步索引 `merchant_memory_vectors`（PG 模式），
存量 active 记忆 SHALL 在召回时惰性回填缺失向量。召回在 PG 且
embedding 可用时 SHALL 以 pgvector 余弦相似度参与排序（与关键词
2-gram 分数融合），`recall_method` SHALL 按实际走通的路径标注
（如 `vector_hybrid+core_boost`）；embedding 或 pgvector 不可用时
SHALL 降级关键词召回并在标注中明示（如
`keyword_bigram+core_boost`），不得标注未实际使用的向量路径。
向量命中的引用 SHALL 带 vector_score，关键词命中的带 keyword
分数口径，引用仍标注「记忆为上下文引用（非业务证据）」。

#### Scenario: 语义相近但无共同词的记忆被向量召回

- **WHEN** 商家有一条「否决低毛利引流品，利润太薄不做」的否决记忆，
  新任务问「便宜货走量这个打法行不行」
- **THEN** PG+embedding 可用时该记忆经向量路进入召回结果，
  recall_method 含 vector 标注且引用带 vector_score

#### Scenario: embedding 不可用诚实降级

- **WHEN** embedding 模型不可用或非 PG 模式发起召回
- **THEN** 召回走关键词 2-gram，recall_method 不含 vector 字样，
  结果仍带出处与非证据标注

### Requirement: Codex 路径记忆召回注入

engine=codex 的 run 在 turn 开始前 SHALL 组装注入 prompt：core
画像记忆（类目/成本/偏好，active）常驻注入，场景相关记忆
（决策/否决/结论等）按本轮目标召回注入，去重并截断控长；注入段
每条 SHALL 带出处（类别、来源运行或录入方式、时间、置信度如有），
段首 SHALL 明示记忆为上下文非证据、不进证据硬门、结论仍须工具
取证并引用真实证据。注入 SHALL 落 `memory.recalled` 事件（条数、
条目摘要、citations、recall_method、
quality_scope=context_not_evidence），无记忆时 SHALL 落零条事件
诚实标注（不伪造注入）。记忆注入失败 SHALL NOT 阻断任务执行
（降级为仅目标 prompt 并在事件中标注原因）。

#### Scenario: 选品任务注入成本与否决记忆

- **WHEN** 商家已有成本记忆与一条否决记忆，发起 Codex 选品任务
- **THEN** prompt 含商家记忆段且每条带出处，memory.recalled 事件
  可见条数与摘要，结论证据仍来自工具取证而非记忆

#### Scenario: 无记忆新商家

- **WHEN** 商家无任何 active 记忆发起 Codex 任务
- **THEN** memory.recalled 落零条诚实标注，任务照常执行

### Requirement: Codex 任务终结沉淀

Codex run 到达终态（completed/waiting_approval 后的草稿决定终态）
SHALL 做沉淀判定：quality=verified 且带证据引用的结论经
`should_write_memory` 门槛沉淀为结论记忆并提取成本/偏好/决策/
否决候选；人工驳回审批 SHALL 沉淀 rejected 记忆（带驳回对象与
理由如有）；人工编辑草稿 SHALL 沉淀 preference 记忆（带编辑后
内容摘要）；decided_by=auto_approval_mode 的自动批准 SHALL NOT
沉淀偏好（沉淀报告记 skipped 及原因）。每条沉淀 SHALL 带
source_run_id 与 confidence，敏感字段拦截沿用（拦截记审计）。
partial/failed/interrupted 结论 SHALL NOT 沉淀为事实记忆。沉淀
结果 SHALL 落 `memory.sedimented` 事件（写入/拦截/跳过计数与
友好摘要，零裸 JSON），沉淀失败 SHALL NOT 改变 run 终态。

#### Scenario: verified 选品结论沉淀并可被下轮召回

- **WHEN** Codex 选品 run 以 verified 结论完成
- **THEN** merchant_memories 出现带 source_run_id 与 confidence
  的结论记忆，memory.sedimented 事件可见，下一任务召回可命中

#### Scenario: 驳回与 auto 批准的沉淀口径

- **WHEN** 商家人工驳回一张草稿卡，另一 run 在完全免审批档自动
  批准
- **THEN** 驳回沉淀 rejected 记忆；auto 批准不沉淀偏好且报告
  明示 skipped 原因

#### Scenario: partial 结论不沉淀

- **WHEN** run 以 partial 质量收尾
- **THEN** 不写入结论事实记忆，沉淀事件明示跳过原因
