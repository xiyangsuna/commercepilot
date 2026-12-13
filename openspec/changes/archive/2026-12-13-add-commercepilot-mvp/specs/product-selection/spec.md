# product-selection Specification

## Purpose

选品分析：跨境（Amazon/TikTok Shop/Shopee/TEMU + 1688 货源）与国内
（淘宝/京东/拼多多/抖音/小红书）双市场，五维评分、利润测算与
Go/No-Go 结论，帮卖家算清「值不值得做」。

## ADDED Requirements

### Requirement: 五维评分
`POST /api/selection/analyze {keyword, market, budget_cny}` SHALL 返回
候选商品列表，每候选含需求、竞争、毛利、趋势、风险五维分（0–100）与
加权总分；权重 SHALL 可调（请求可传 weights），默认权重在文档中明示；
结果按总分降序。

#### Scenario: 评分排序
- **WHEN** 分析返回多个候选
- **THEN** 列表按加权总分降序排列

#### Scenario: 调整权重改变排序
- **WHEN** 把毛利权重调到最高
- **THEN** 高毛利候选排名上升

### Requirement: 利润测算
`POST /api/selection/profit` SHALL 按公式测算：单件利润 = 售价 − 货源价
− 运费 − 平台费（售价×费率）− 广告费（售价×广告率）− 退货损耗
（售价×退货率×损耗率）；输出毛利率与回本单量
（固定投入 ÷ 单件利润，单件利润≤0 时回本单量记为 null 并提示亏损）。

#### Scenario: 亏损品类
- **WHEN** 测算参数使单件利润为负
- **THEN** 毛利率为负、回本单量为 null 且结论提示亏损

#### Scenario: 边界值
- **WHEN** 售价为 0 或费率为负
- **THEN** 返回入参校验错误而非计算结果

### Requirement: Go/No-Go 结论
每候选 SHALL 给出 `go` / `watch` / `no_go` 结论与理由：总分与毛利率
双阈值判定，理由 MUST 引用具体分数或利润数字；`go` 结论的下单建议
SHALL 带 `pending_approval` 审批状态。

#### Scenario: 高分高毛利给 go
- **WHEN** 候选总分≥70 且毛利率≥25%
- **THEN** 结论为 `go` 且理由含总分与毛利率数字
