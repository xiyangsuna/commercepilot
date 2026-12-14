# knowledge-base Specification

## Purpose

知识库是 Agent 的经验记忆：国内外帖子与课程资源沉淀为带引用的
playbook，分析时检索引用。前端分工：运营端知识库页只读检索查看，
导入与复盘结论沉淀审批在管理后台「知识库管理」。

## Requirements

### Requirement: 来源真验证
知识来源 SHALL 逐个真请求验证（V2EX 公开 API、RSS、GitHub 配方、
公开课程目录等）；需登录或不可达的来源 SHALL 如实标注，MUST NOT
冒充已接入。验证结论记录于 docs/v02-knowledge-probe.md。

#### Scenario: 课程源需登录
- **WHEN** 某课程平台搜索接口要求登录
- **THEN** 矩阵标注 needs_login 并提供手动导入路径

### Requirement: Playbook 结构与种子
Playbook 条目 SHALL 含 scene/title/steps/source_url/source_type/
market/evidence/origin。种子库 SHALL ≥20 条且每条 source_url 真实
可达；origin=fetched 仅用于实抓内容，策展条目标 curated。

#### Scenario: 种子引用完整性
- **WHEN** 读取种子 playbook
- **THEN** 每条均有非空 source_url 与 steps

### Requirement: 分析引用经验
分析与选品/Listing 节点 SHALL 按 scene+market+关键词检索 playbook，
命中条目作为 kind=playbook 证据被结论引用（带链接）。

#### Scenario: 定价分析引用技巧
- **WHEN** 分析涉及定价且知识库有定价 playbook
- **THEN** 报告证据链包含该 playbook 条目链接

### Requirement: 手动导入抽取
系统 SHALL 支持粘贴文章 URL 或文本导入，规则式抽取标题与要点并
打标 scene/market，origin=imported；抽取失败 SHALL 返回明确错误。
导入入口 SHALL 位于管理后台「知识库管理」页（知识治理动作，
导入接口 admin-only）；运营端知识库页 SHALL 只保留检索与详情
查看，MUST NOT 提供导入表单，并 SHALL 明示导入位置。

#### Scenario: 粘贴文本导入
- **WHEN** 管理员在管理后台知识库管理粘贴一篇选品经验文本并指定场景
- **THEN** 生成 playbook 条目且可在知识库检索到

#### Scenario: 运营端只读检索
- **WHEN** operator 打开运营端知识库页
- **THEN** 可按关键词/场景/市场检索并查看条目详情，页面无导入入口并明示导入在管理后台

### Requirement: 知识治理在管理后台
管理后台 SHALL 提供「知识库管理」页，集中承载知识治理动作：
playbook 列表检索、经验导入、复盘结论沉淀审批（草稿列表 +
批准/驳回）与已沉淀记录查询。结论批准后写入 playbook 的规则
与 deep-review 沉淀要求一致；运营端经营复盘 SHALL 只展示结论
草稿预览并提示沉淀审批在管理后台，MUST NOT 提供批准按钮
（批准接口 admin-only）。

#### Scenario: 管理员批准沉淀
- **WHEN** 管理员在知识库管理对一条结论草稿点击批准并沉淀
- **THEN** 结论写入 playbook，沉淀记录含 playbook id 且可在已沉淀记录中查到

#### Scenario: 运营端复盘只预览草稿
- **WHEN** operator 在经营复盘看到结论草稿
- **THEN** 页面只读展示草稿内容并提示沉淀审批在管理后台，无批准按钮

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
