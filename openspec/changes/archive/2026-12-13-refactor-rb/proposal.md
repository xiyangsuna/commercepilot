# refactor-rb

## Why
库存、客户、营销三域对照成熟电商后台（Medusa Admin / Saleor / Shopify / 千牛抖店）与《CommercePilot 真实产品对照调研》第三、四、八节重构：现页面有说明段落、「核心流程」蓝条与 KPI 卡墙等教学式骨架，列表缺保存视图/列选择/批量栏/URL 同步五件套，库存缺数量口径分层与盘点调拨，客户缺时间线与分群标签且把未标识联系人聚合为「客户」，活动页被行业日历与定价引擎占位、缺效果回收。商家真实工作流是「队列定位 → 抽屉看全貌 → 批量处置」，本次按该范式重构三域：指标标注口径+窗口+数据截至时间，空状态三态分工（无数据给导入/新建、无结果给清筛选、无权限给原因），禁止装饰性假数据与运营端内部黑话。

## What Changes
- 骨架瘦身（P0-1）：三中心删除说明段落、核心流程蓝条、KPI 卡墙；页头=标题+总量计数+主操作+溢出菜单；首屏=保存视图页签（带计数）+工具栏+表格。
- 列表五件套（P1-8）：保存视图页签、搜索+多选筛选、列选择器（localStorage 持久化）、批量操作栏、URL 同步筛选；空状态三态。优先复用协调者共享组件 `ui/list-kit.tsx`，未落地时按同名接口预留本地实现并在汇报注明。
- 统一分页口径：`GET /api/customers`、`GET /api/inventory`、`GET /api/marketing/campaigns` 支持 `page`/`page_size` 返回 `total`/`total_pages`，含搜索/筛选/排序参数。
- 库存（P1-13）：数量口径分层列（可用/在手/已占用/在途，由订单待发货与在途采购推导并标注口径）；盘点单（创建→录入实盘→差异调整落流水）；调拨单（渠道间调拨，单渠道明示）；SKU 详情抽屉含变动流水时间线；补货建议以可售天数为核心列（无销量标注「无销量数据」）；批量调整预警阈值。
- 客户（P1-14/P3-25）：详情时间线（订单/咨询/工单/内部备注混合流）；标签与分群（系统人群：复购/高价值/风险，规则明示；自定义标签可增删）；未标识联系人不再聚合为客户，单列「未关联咨询」队列；客户内部备注（与买家可见严格分离）。
- 活动（P0-6/P0-5）：首屏=「我的活动」队列（状态页签：进行中/待开始/已结束，带效果回收列：活动期订单数/销售额/让利成本/毛利影响）；行业大促日历降为末位页签参考；优惠创建改类型优先向导（商品折扣/订单满减/买赠/免邮四类入口，测算沿用 promo/calc）；删除定价引擎页签，留「价格管理已移至商品中心」跳转占位。
- 效果回看：`GET /api/marketing/campaigns/{id}/effect-review` 基于真实订单聚合订单数/销售额/让利成本估算（关联方案快照口径）/毛利影响（商家成本配置口径），无订单明示无数据，缺成本列缺口清单。
- 导出（P1-17）：客户/库存 CSV 导出 + 导出历史（生成记录、行数、下载）。
- 驻场映射与黑话清场：库存页 Inventory Agent、营销页 Campaign Agent，页面无写死错位文案与「接口尚未就绪」占位；运营端不出现内部编号/API_KEY 名；指标标注口径+窗口+数据截至时间。

## Impact
- 后端：backend/app/services/inventory_router.py、marketing_router.py、inventory.py、marketing.py、customers.py（客户聚合所在文件，客户路由已在 inventory_router 挂载）。
- 前端：frontend/src/components/InventoryCenter.tsx、CustomersCenter.tsx、MarketingCenter.tsx，新增 frontend/src/api-rb.ts；不改 main.py、api.ts、App.tsx、types.ts。
- 测试与证据：backend/tests/test_refactor_rb.py（独立临时 DB）、backend/evidence/refactor-rb/。
- 数据：新增盘点单/调拨单/客户标签/客户备注/导出历史表（自建 schema，幂等）；订单与成本只读聚合，缺数据明示口径与缺口。
