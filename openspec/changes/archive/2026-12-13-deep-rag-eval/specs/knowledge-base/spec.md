# knowledge-base Specification

## ADDED Requirements

### Requirement: Embedding 向量检索与可切换向量路
知识检索向量路 SHALL 支持 embedding 模型向量（fastembed +
bge-small-zh-v1.5）与既有 TF-IDF 轻量向量两路，融合接口不变
（doc_id → 余弦相似度）。向量种类 SHALL 可经开关切换
（EMBEDDING_ENABLED 与 vector_kind 参数），每次检索 SHALL 明示
实际生效的向量种类。embedding 模型或依赖不可用时 SHALL 如实
降级 TF-IDF 并给出状态说明，MUST NOT 静默冒充 embedding 结果。

#### Scenario: embedding 不可用时降级明示
- **WHEN** fastembed 或模型文件不可用且请求 embedding 向量路
- **THEN** 检索回退 TF-IDF 路，返回中明示实际向量种类与降级原因

#### Scenario: 向量路可切换
- **WHEN** 以 vector_kind=tfidf 与 vector_kind=embedding 分别检索同一查询
- **THEN** 两路均返回带余弦分的融合结果且种类标识与请求一致（embedding 可用时）

### Requirement: 向量持久化与增量更新
embedding 文档向量 SHALL 持久化到本地索引文件（numpy 格式，
位于 gitignore 覆盖的数据目录），并按文档内容哈希增量更新：
新增或内容变更的文档重编码，未变更文档复用已存向量，被删除
文档从索引剔除。索引缺失或损坏时 SHALL 全量重建并记录原因。

#### Scenario: 文档变更触发增量重编码
- **WHEN** 某 playbook 内容变更后再次检索
- **THEN** 仅该文档向量被重编码，其余文档向量复用持久化索引

### Requirement: 向量路 A/B 达标门
向量路默认种类切换 SHALL 以同一黄金检索集的 A/B 实测为准：
对比 TF-IDF 与 embedding 的 Recall@5、MRR 与引用精度，
embedding 的 Recall@5 不低于 TF-IDF 且引用精度不降时才可切为
默认，否则 SHALL 保留 TF-IDF 默认并在报告中写明结论与差距。
A/B 报告 SHALL 入 docs/eval/ 并含逐用例配对明细。

#### Scenario: A/B 未达标保留 TF-IDF
- **WHEN** A/B 实测 embedding 的 Recall@5 低于 TF-IDF 或引用精度下降
- **THEN** 默认向量路保持 TF-IDF，报告明示未达标指标与数值
