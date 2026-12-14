# domain-products Specification

## ADDED Requirements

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
