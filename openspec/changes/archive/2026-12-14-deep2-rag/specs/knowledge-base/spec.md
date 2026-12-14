# knowledge-base Specification

## ADDED Requirements

### Requirement: 黄金检索集规模与覆盖
黄金检索集 SHALL ≥30 条查询，覆盖选品、定价、客服政策、热点
运营、物料 Listing、开店场景，并 SHALL 含同义改写查询、口语
难查询与多期望用例（单查询期望 ≥2 条）。每条期望 SHALL 可溯源
到对应 playbook 的标题或步骤。既有条目扩充时 SHALL 保留并标注
子集口径，保证与历史评测同口径可比。

#### Scenario: 扩充集多期望用例解除精度上限
- **WHEN** 某查询标注 2 条期望且 top5 命中其中 2 条
- **THEN** 该用例引用精确率按命中 2/返回数计算，可高于单期望的 0.2 上限

#### Scenario: 改写查询不依赖文档原词
- **WHEN** 查询以同义改写表述（如「客人想把东西寄回来」指退货）
- **THEN** 评测逐用例记录两路命中情况，改写类表现单独可见

### Requirement: 多 k 检索评测与成本口径
检索评测 SHALL 同集同参实测 Recall@1、Recall@3、Recall@5、MRR、
引用精确率与 token 成本，并对 TF-IDF 与 embedding 两路分别
报告。token 成本 SHALL 以 top5 检索上下文（标题+步骤）估算并
明示估算口径，MUST NOT 冒充真实计费。评测报告 SHALL 含与上一
轮基线的对比（同子集同口径）与逐用例明细，原始数据 SHALL 落
证据目录。

#### Scenario: 多 k 指标同次检索产出
- **WHEN** 运行多 k 评测
- **THEN** 每查询一次检索同时产出 Recall@1/3/5、倒数秩、引用精确率与上下文 token 数

#### Scenario: 达标门在扩充集复测
- **WHEN** 黄金集扩充后重跑向量路对比
- **THEN** 按既有达标门（embedding Recall@5 不低于 TF-IDF 且引用精度不降）判定默认向量路，结论与数值入报告

### Requirement: 检索改进以评测数字定去留
检索改进（分块、重排、查询扩展、阈值调优等）SHALL 逐项单变量
A/B 后定版：主指标（Recall@5、引用精确率）任一下降的改进 SHALL
回退；保留的改进 SHALL 在报告中记录改进前后数字。MUST NOT 以
未实测的预期收益保留改进。

#### Scenario: 无效改进回退
- **WHEN** 某改进使 Recall@5 或引用精确率下降
- **THEN** 该改进被回退，报告记录其前后数值与回退结论

### Requirement: 证据卡中文业务标签
分析链证据卡在运营端的可见层（卡面徽标、关键数字、展开详情）
SHALL 全中文业务标签渲染：key_numbers 键、证据 kind、取证工具、
平台与 detail 键 MUST NOT 直显英文字段名，detail MUST NOT 直显
原始 JSON。标签映射 SHALL 以后端注册表为单一事实源，前端优先
使用 payload 携带的标签，缺席时使用与注册表对齐的映射；未知键
SHALL 以中文兜底标签展示其值，MUST NOT 泄漏英文原键。

#### Scenario: 关键数字中文展示
- **WHEN** 证据 key_numbers 含 priced_count
- **THEN** 证据卡显示「带价样本数」而非 priced_count

#### Scenario: 展开详情无原始 JSON
- **WHEN** 展开证据卡详情
- **THEN** detail 以中文标签描述列表呈现，页面无英文字段名与原始 JSON 文本
