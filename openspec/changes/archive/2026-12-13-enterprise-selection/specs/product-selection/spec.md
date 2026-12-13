# product-selection Specification (delta)

## MODIFIED Requirements

### Requirement: 五维评分
`POST /api/selection/analyze {keyword, market, budget_cny}` SHALL 返回
候选商品列表，每候选含需求、竞争、毛利、趋势、风险五维分与加权总分；
真实路径下五维分 MUST 由真实信号计算（样本量/销量/需求证据、
店铺集中度/同款数量、需求与热点速度、价格离散度/数据完整度、
商家成本利润），无信号的维度 MUST 明示缺失（分数为 null 并列入
`missing_signals`）且降低候选置信度，不得填常数；总分按可用维度
权重归一化计算；权重 SHALL 可调，结果按总分降序。

#### Scenario: 评分排序
- **WHEN** 分析返回多个候选
- **THEN** 列表按加权总分降序排列

#### Scenario: 调整权重改变排序
- **WHEN** 把毛利权重调到最高
- **THEN** 高毛利候选排名上升

#### Scenario: 信号缺失明示
- **WHEN** 某候选无销量与需求证据
- **THEN** demand 维度按可用子信号计算或为 null，缺失项列入
  `missing_signals` 且置信度低于信号齐全的候选

### Requirement: Go/No-Go 结论
每候选 SHALL 给出结论与理由：`go` / `watch` / `no_go` /
`insufficient_data`。`go` MUST 同时满足总分≥70、毛利率≥25%、
置信度≥0.5，且带价样本与商家拿货价齐全；无带价样本或无拿货价时
MUST 返回 `insufficient_data` 并列明缺失项，不得回退演示价格或
演示成本给出结论。理由 MUST 引用具体分数或利润数字；`go` 结论的
下单建议 SHALL 带 `pending_approval` 审批状态。

#### Scenario: 高分高毛利给 go
- **WHEN** 候选总分≥70、毛利率≥25%、置信度≥0.5 且成本口径齐全
- **THEN** 结论为 `go` 且理由含总分与毛利率数字

#### Scenario: 无带价样本拒绝结论
- **WHEN** 真实源返回商品但无带价样本
- **THEN** 候选结论为 `insufficient_data`，结果 `selection_status`
  为 `insufficient_data` 并列明缺失「带价商品样本」，`fallback_demo`
  为 false

#### Scenario: 无拿货价拒绝 go
- **WHEN** 有带价样本但商家未配置拿货价且无 1688 工厂价
- **THEN** 利润不可算、结论为 `insufficient_data`，缺失项含「拿货价」

## ADDED Requirements

### Requirement: 真实候选聚合
真实路径（`use_real=true`）下候选 MUST 由真实搜索结果按标题聚类
聚合生成（同款/同类商品归簇），每候选含样本数、带价样本数、店铺数、
平台与簇价格带；无真实结果时 MUST 返回空候选与数据不足状态，
不得回退种子候选。`use_real=false` 为显式离线种子模式，仅供评估
确定性用途，结论 MUST 标注非真实市场数据。

#### Scenario: 真实聚合出候选
- **WHEN** 真实源返回 24 条带价商品
- **THEN** 候选由聚类生成且每候选 `provenance.is_demo` 为 false、
  样本数与真实条数一致

#### Scenario: 无真实结果
- **WHEN** 真实源全部不可用或返回 0 条
- **THEN** 候选为空、`selection_status` 为 `insufficient_data`、
  缺失项列明原因，不出现种子候选

### Requirement: 成本口径标注
每候选结论 MUST 标注成本口径与来源：商家手动录入、供应商报价导入、
1688 工厂价或缺失；利润测算 MUST 使用商家成本配置（拿货价、运费、
平台扣点、广告占比、退货率），不得使用写死的演示参数。费率类字段
部分缺失时利润可测算但结论不得为 `go`，缺失字段列入缺失项。

#### Scenario: 商家配置驱动利润
- **WHEN** 商家为该平台+类目配置了拿货价与费率
- **THEN** 利润按配置计算且 `provenance.cost_basis` 标注来源

#### Scenario: 费率部分缺失
- **WHEN** 拿货价已配置但广告占比未配置
- **THEN** 利润可测算、结论最高为 `watch`、缺失项含广告占比
