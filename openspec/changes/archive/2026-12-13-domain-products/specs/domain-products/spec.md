# domain-products Specification (delta)

## ADDED Requirements

### Requirement: 在售商品档案实体

系统 SHALL 提供在售商品档案，字段含 id、商品名、类目、平台
（淘宝/拼多多/抖音/京东/其他）、商品链接、售价、拿货价（可空）、
状态（在售/下架/草稿）、生命周期阶段（新品/成长期/成熟期/衰退期，
可手工改）、来源（选品结论建档/物料建档/手工录入/CSV 导入）、
关联选品结论 id 与物料 id、创建/更新时间。手工建档 SHALL 校验
商品名非空、平台在枚举内、售价 >0、拿货价（若填）≥0，校验失败
SHALL 返回中文业务错误。生命周期默认「新品」，状态默认「在售」
（无售价的自动建档为「草稿」）。

#### Scenario: 手工建档成功

- **WHEN** 商家手工录入商品名、平台=淘宝、链接、售价 129、拿货价 58
- **THEN** 返回档案 id 与全部字段，来源=手工录入，生命周期=新品，
  价格历史含建档初始价一条

#### Scenario: 校验失败拒绝

- **WHEN** 手工录入售价为 0 或商品名为空
- **THEN** 返回 422 中文错误，不产生档案

### Requirement: 自动建档与去重

系统 SHALL 提供 `POST /api/products/from-selection`（接收选品
候选快照）与 `POST /api/products/from-listing`（接收物料 id 并
读既有物料存储的产品参数）一键建档。去重：同来源 id（选品结论
id / 物料 id）或同平台+链接已建档时 SHALL NOT 重复建档，SHALL
返回已有档案并明示 `deduplicated: true` 与去重原因。物料不存在
时 SHALL 返回 404 中文错误。

#### Scenario: 选品 go 结论建档

- **WHEN** 以候选快照（商品名/类目/售价/拿货价）调用 from-selection
- **THEN** 建档成功，来源=选品结论建档，关联选品结论 id 落档

#### Scenario: 重复建档去重

- **WHEN** 同一物料 id 第二次调用 from-listing
- **THEN** 返回第一次建档的档案，`deduplicated: true`，档案总数不变

### Requirement: CSV 导入哈希去重

系统 SHALL 提供 `POST /api/products/import` 导入 CSV：列名映射
覆盖商品名/标题、平台、链接/URL、售价/价格/一口价、拿货价/成本、
状态、类目（含英文别名）；平台/状态支持中文值。去重 SHALL 按
平台+链接+售价哈希：哈希重复行跳过并计数报告；同平台+链接但
售价变化时 SHALL 更新售价并写价格历史（来源=导入）；缺商品名
或售价不可解析的行 SHALL 逐行报告失败原因。导入结果 SHALL 报告
总行数、新建数、去重跳过数、改价数、失败行明细。

#### Scenario: 淘宝导出 CSV 导入

- **WHEN** 导入含 5 行商品（其中 1 行为完全重复行）的淘宝格式 CSV
- **THEN** 新建 4 条、去重跳过 1 条、失败 0 条，报告数字可核对

#### Scenario: 导入改价

- **WHEN** 再次导入同一商品链接但售价已变
- **THEN** 不新建档案，售价更新且价格历史新增一条（来源=导入）

### Requirement: 价格变动记录

`PUT /api/products/{id}` 修改售价时 SHALL 写入 price_history
（旧价/新价/时间/来源=手工）；售价未变化时 SHALL NOT 写历史。
`GET /api/products/{id}` SHALL 返回档案与价格历史（按时间升序，
含建档初始价）。改状态/生命周期/类目/链接/拿货价 SHALL 同步
更新 updated_at。

#### Scenario: 改价留痕

- **WHEN** 把售价从 129 改为 119
- **THEN** 详情价格历史新增一条（旧价 129、新价 119、来源=手工），
  档案售价为 119

### Requirement: 列表筛选与平台适配器状态

`GET /api/products` SHALL 支持按平台/状态/生命周期/关键词筛选，
并返回计数汇总（筛选后总数、按状态/平台/生命周期计数）。无数据
时 SHALL 返回真实空列表与零计数，不造假数据。
`GET /api/products/adapters` SHALL 返回各平台适配器状态
（`needs_config`）与商家授权接入路径（淘宝开放平台等），并明示
直连未配置前以 CSV 导入为同步路径；SHALL NOT 造假同步数据。

#### Scenario: 空状态真实

- **WHEN** 尚无任何档案时查询列表
- **THEN** items 为空、total=0，适配器全部为 needs_config 并附接入路径

### Requirement: 渠道作用域与 SKU 价格表

`platform` 字段 SHALL 作为渠道维度：`GET /api/products` SHALL
支持 `channel` 筛选（与 platform 等价）并返回按渠道汇总计数
（全部档案口径，供渠道切换徽标）。档案 SHALL 含 SKU 列表
（编码/规格/售价/拿货价）；SKU 改价 SHALL 写价格历史（带
sku_id，来源=手工），与档案级价格历史并存于详情。手工建档
与 CSV 导入 SHALL 可携带 SKU（CSV 列：SKU编码/规格）。

#### Scenario: 按渠道筛选与计数

- **WHEN** 以 channel=taobao 查询且库中有淘宝 2 条、拼多多 1 条
- **THEN** items 只含淘宝 2 条，渠道汇总为淘宝 2、拼多多 1

#### Scenario: SKU 改价留痕

- **WHEN** 把某 SKU 售价从 59 改为 49
- **THEN** 详情价格历史新增一条带该 sku_id 的记录（旧价 59、
  新价 49），SKU 售价为 49

### Requirement: PriceWatch 调价提议（Agent 工作面）

系统 SHALL 提供 PriceWatch 巡检
`POST /api/products/price-watch/scan`：对在售商品以选品真实
样本价格带（p25/中位/p75）与价格分布（空白带）为依据比对
现价；带价样本 <3 时 SHALL 明示证据不足且不产提议。提议
SHALL 含商品、现价、建议价、依据（含样本量与价格带）、预期
毛利影响（缺拿货价时明示不可算）与工具调用记录，落
`price_proposals` 表（pending）。`POST
/api/products/price-watch/proposals/{id}/approve` 人批准后
SHALL 改价并写价格历史（来源=PriceWatch 批准改价）；
`reject` SHALL 驳回留痕（批准人/时间/备注）；已决提议再次
决策 SHALL 返回冲突错误。页面 SHALL 含 PriceWatch 提议区
（待批准列表、批准/驳回、巡检入口与证据不足明示）。

#### Scenario: 高于价格带产提议并批准落库

- **WHEN** 商品现价 199、竞品带价样本 p75=129 且样本 ≥3，巡检后批准提议
- **THEN** 提议建议价进入主流价格带，批准后档案售价更新且
  价格历史新增一条（来源=PriceWatch 批准改价）

#### Scenario: 证据不足不提议

- **WHEN** 某商品可得带价样本 <3
- **THEN** 巡检结果将该商品列入证据不足清单，不产生提议
