# Proposal: domain-products 商品中心「在售商品」档案

## Why

项目按正统电商业务域重组（今日运营/商品中心/交易中心/库存履约/
客户中心/营销中心/数据分析/智能支撑）。商品中心目前只有选品决策
与上架物料两个环节，缺商家真实在售商品的档案台账：选品 go 结论
批准、上架物料生成之后，商品真正上架到淘宝/拼多多/抖音/京东后
没有一处记录「我在卖什么、卖多少钱、拿货价多少、处于什么生命
周期」。没有在售商品档案，后续交易/库存/复盘域无锚点，价格变动
也无据可查。需要补齐在售商品档案实体与建档入口。

## What Changes

- 新增在售商品档案实体（`products` 表 + `product_price_history`
  表，服务层幂等建表，不改既有 schema）：id、商品名、类目、平台
  （淘宝/拼多多/抖音/京东/其他）、商品链接、售价、拿货价（可空）、
  状态（在售/下架/草稿）、生命周期阶段（新品/成长期/成熟期/衰退期，
  可手工改）、来源（选品结论建档/物料建档/手工录入/CSV 导入）、
  关联选品结论 id 与物料 id、创建/更新时间。
- 自动建档：
  - `POST /api/products/from-selection`：接收选品候选快照
    （candidate + 可选 selection_id/平台/链接/售价覆盖），一键建档。
  - `POST /api/products/from-listing`：接收物料 id，读既有物料
    存储（`agents.listing.get_listing_material`）的产品参数建档。
  - 去重：同来源 id（selection_id / listing_id）或同平台+链接
    已建档时不重复建档，返回已有档案并明示 `deduplicated: true`。
- 手工录入与 CSV 导入：
  - `POST /api/products` 手工录入（售价必填 >0，拿货价可空 ≥0）。
  - `POST /api/products/import` CSV 导入：列名映射
    （商品名/标题、平台、链接/URL、售价/价格/一口价、拿货价/成本、
    状态、类目，含英文别名）；哈希去重（平台+链接+售价哈希，
    重复行跳过并报告）；同平台+链接但售价变化时更新售价并写
    价格历史（来源=导入）；坏行逐行报告原因，不静默吞。
- 价格变动记录：`PUT /api/products/{id}` 改售价时写入
  price_history（旧价/新价/时间/来源：手工或导入）；
  `GET /api/products/{id}` 返回档案 + 价格历史（含建档初始价）。
- 列表与筛选：`GET /api/products` 按平台/状态/生命周期/关键词
  筛选，含计数汇总（总数/按状态/按平台/按生命周期）；无数据时
  返回真实空列表（前端展示空状态与导入引导，不造假数据）。
- 平台 API 直连适配器接口：`GET /api/products/adapters` 返回各
  平台适配器状态（`needs_config`），写清商家授权接入路径
  （淘宝开放平台/拼多多开放平台/抖音电商开放平台/京东宙斯），
  不造假同步数据；直连未配置前以 CSV 导入为真实同步路径。
- 前端 `ProductsCenter.tsx`（在售商品页）：列表/筛选/手工录入
  表单/CSV 导入（粘贴或选文件）/详情抽屉（含价格历史与改价/
  改状态/改生命周期）/空状态导入引导/适配器状态展示/「从选品
  结论建档」入口（读既有 `/api/selection/deep/history` 列 go
  结论供建档）。错误用 `friendlyError`，不抛原始异常。组件内
  fetch 封装（`API_BASE` 同源逻辑）；App.tsx 导航与 api.ts
  方法由协调者合并（汇报给补丁）。
- 渠道作用域（P0）：`platform` 字段即渠道维度；列表接口支持
  `channel` 筛选（与 platform 等价）并返回按渠道汇总计数；
  页面提供渠道切换（全部/淘宝/拼多多/抖音/京东/其他，带计数）。
- PriceWatch Agent（商品中心常驻 Agent，非纯 CRUD）：
  `POST /api/products/price-watch/scan` 巡检在售商品售价 vs
  市场价格带（复用选品真实样本与 `selection_deep` 价格分布
  逻辑；带价样本 <3 时明示证据不足、不提议），产出调价提议
  （商品/现价/建议价/依据/预期毛利影响/工具调用记录）落
  `price_proposals` 表；`POST .../proposals/{id}/approve`
  人批准后改价并写价格历史（来源=PriceWatch 批准改价），
  `reject` 驳回留痕；页面含提议区（待批准列表+批准/驳回）。
- SKU 与价格表：档案含 SKU 列表（编码/规格/售价/拿货价，
  `product_skus` 表）；SKU 改价写价格历史（带 sku_id），
  档案级改价历史并存；手工建档与 CSV 导入可带 SKU。

## Impact

- Affected specs: domain-products（新增在售商品档案、自动建档
  去重、CSV 导入哈希去重、价格历史、平台适配器状态五项需求）。
- Affected code: 新增 `backend/app/services/products.py`、
  `backend/app/services/products_router.py`、
  `backend/tests/test_products.py`、
  `frontend/src/components/ProductsCenter.tsx`。
  main.py 注册、App.tsx 导航（商品中心分组新增「在售商品」）、
  api.ts 方法清单由协调者合并（汇报给出确切补丁）。
  SelectionLab 一键建档按钮由选品模块负责，本域只提供接口。
- API 兼容：全部为新增端点 `/api/products/*`，不改既有端点。
