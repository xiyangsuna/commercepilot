# domain-products Specification

## Purpose

商品中心在售商品与价格管理：商家真实在售商品档案（手工/CSV 导入/
选品结论/上架物料四路建档、SKU 矩阵、库存与可售天数、上架就绪诊断、
批量上下架与批量改价、操作日志）、价格管理（渠道价表、PriceWatch
调价提议待审集合、价格历史、定价建议）、保存视图列表工作流与导出；
平台 API 直连未配置前以 CSV 导入为真实同步路径，不造假数据。

## Requirements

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

### Requirement: 商品列表分页搜索排序与保存视图

GET /api/products SHALL 支持 page/page_size 分页、q 搜索（兼容
keyword，按商品名/类目匹配）、view 保存视图筛选（全部/在售/
下架/草稿/待补价/库存预警）、status 状态筛选、sort 排序
（创建时间/售价/更新时间），响应含 total、page、page_size、
total_pages、views 计数（全集口径）与既有 summary/渠道计数；
不传分页参数时保持既有全量兼容。库存预警口径 SHALL 明示为
库存已维护且（库存≤5 或可售天数<7）。

#### Scenario: 商品分页排序与视图计数
- **WHEN** 建档 5 个商品（3 在售 2 下架）后按售价降序分页查询
- **THEN** 返回售价最高的前 2 条、total 为 5、在售视图计数为 3

### Requirement: 商品批量上下架与批量改价

系统 SHALL 支持 POST /api/products/batch-status 批量上下架
（product_ids+目标 status，逐条校验、成功写操作日志、响应含
逐条 results，目标状态非法返回校验错误）与
POST /api/products/batch-price 批量改价（items 数组含
product_id/售价/可选成本价，逐条校验售价大于 0，成功写价格
历史与操作日志，响应含逐条成功/失败明细）。

#### Scenario: 批量改价部分失败
- **WHEN** 批量改价清单含 1 条售价为 0 的条目
- **THEN** 该条失败并给出中文原因，其余条目改价成功且价格历史新增记录

### Requirement: 商品库存图片可售天数与就绪诊断

商品档案 SHALL 支持可空 stock 库存与 image_url 图片链接字段
（建档/编辑可填，库存为负拒绝；未维护时明示「未维护」而非 0）。
列表与详情 SHALL 返回可售天数 sellable_days：按商品名匹配近
30 日订单销量计算日均销量，库存÷日均销量；库存未维护或近
30 日无销量时 SHALL 为 null 并明示口径（前端显示「-」）。
详情 SHALL 返回上架就绪诊断 readiness 五项检查（标题/图片/
类目/价格/库存，每项含通过与否与中文说明）。SKU SHALL 支持
库存字段并可通过既有 SKU 更新端点编辑。

#### Scenario: 可售天数计算
- **WHEN** 商品库存 60 且近 30 日同名订单销量合计 30
- **THEN** 可售天数为 60 天（日均 1）

#### Scenario: 就绪诊断缺项
- **WHEN** 商品未填图片与库存时查询详情
- **THEN** readiness 图片与库存两项未通过并给出补齐说明

### Requirement: 商品操作日志与价格历史汇总

系统 SHALL 维护 product_operation_log 操作日志表：建档、档案
编辑、状态变更（含批量）、批量改价、SKU 新增/修改、内部备注
SHALL 写真实日志。商品详情 SHALL 返回 operation_log 时间线
（合并建档/价格历史/操作日志，按时间正序）与缺项明示。系统
SHALL 支持 GET /api/products/price-history 返回跨商品价格历史
汇总（商品名/渠道/旧价/新价/来源/时间，分页），供价格管理
视图使用。商品内部备注 SHALL 通过 POST /api/products/{id}/notes
添加并进入操作日志。

#### Scenario: 批量下架留痕
- **WHEN** 批量下架某商品后查询其详情
- **THEN** 操作日志含批量下架事件

### Requirement: 商品导出

系统 SHALL 支持 POST /api/products/export 按当前筛选同步生成
CSV 并落导出历史（文件名/行数/口径/时间），
GET /api/products/export/history 返回历史，
GET /api/products/export/{id}/download 下载；CSV 含商品名/
类目/渠道/售价/成本价/库存/状态/SKU 数等列，缺失为空。

#### Scenario: 商品导出下载
- **WHEN** 按在售视图导出商品
- **THEN** CSV 行数等于在售商品数且历史可查、可下载

### Requirement: 商品页与价格管理真实工作流（运营端）

商品页 SHALL 骨架瘦身：页头为标题+总量计数+主操作+溢出菜单，
无说明段落/蓝条/KPI 卡墙；首屏为保存视图页签（带计数）+工具栏
（搜索/筛选/排序/列选择器持久化）+表格，筛选同步 URL。身份列
显示缩略图或类目首字占位块，不得用假图。勾选后浮现批量栏
（批量上下架/批量改价 Bulk Editor 表格内编辑）。表格含可售天数
列（无数据显示「-」并标注口径）。空状态三态：无数据给导入/录入、
无结果给清筛选、无权限给原因横幅。错误经 friendlyError 展示，
运营端不得出现内部黑话与未就绪占位文案。

#### Scenario: 无数据空状态
- **WHEN** 系统内无商品时打开商品页
- **THEN** 显示空状态并提供 CSV 导入与手工录入按钮

### Requirement: 商品详情与价格管理页签（运营端）

商品详情抽屉 SHALL 含基本信息、就绪诊断条件卡、SKU 矩阵编辑
（编码/规格/售价/成本价/库存整表保存）、价格历史与操作日志；
编辑表单含标题/类目/渠道/售价/成本价/库存/图片链接/状态。
商品中心 SHALL 内置「价格管理」页签：渠道价表、调价提议待审
集合（逐条审+批量发布，无提议不占位）、价格历史汇总、定价建议
（复用 /api/marketing/pricing/suggest，缺成本明示不可算）。

#### Scenario: 批量改价保存
- **WHEN** 商家勾选 2 个商品进入批量改价、修改售价并保存
- **THEN** 两商品售价更新、价格历史新增且页面提示逐条结果

#### Scenario: 调价待审集合
- **WHEN** PriceWatch 产出 2 条待审提议
- **THEN** 价格管理页签显示待审集合可逐条批准或批量发布
