# Change: 商品与订单真实商家工作流重构（R-A，按真实产品对照调研校正）

## Why

对照成熟电商后台（Medusa Admin / Saleor / Shopify / 千牛抖店）与
《CommercePilot 真实产品对照调研》第三、四、八节，商品中心与交易中心
现存「模板病」：逐页说明段落+核心流程蓝条+KPI 卡墙压首屏、列表缺保存
视图/列选择/批量栏/URL 同步、订单无状态队列与双轴状态、无批量发货、
详情无时间线与内部备注、商品无缩略图/可售天数/就绪诊断、定价埋在
营销中心、导出与打印缺位。本变更按校正清单 P0-1、P0-5、P1-8~11、
P1-17、P3-25、P3-28 重构两页为真实商家工作流：页头=标题+总量计数+
主操作+溢出菜单；首屏=保存视图页签+工具栏+表格；详情双列+时间线；
指标标注口径；空状态三态；禁止装饰性假数据与内部黑话。

## What Changes

- 骨架瘦身（P0-1）：ProductsCenter/OrdersCenter 删除说明段落、核心
  流程蓝条、KPI 卡墙；页头收敛为标题+总量计数+主操作+溢出菜单
  （导入/导出/导出历史）；首屏为保存视图页签+工具栏+表格。
- 列表五件套（P1-8）：保存视图页签（带计数）、搜索+多选筛选、列
  选择器（localStorage 持久化）、批量操作栏（勾选浮现）、URL 同步
  筛选（URLSearchParams）；空状态三态（无数据→导入/新建；无结果→
  清筛选；无权限→原因横幅）。共享组件由协调者提供
  frontend/src/components/ui/list-kit.tsx（SavedViewTabs/ColumnPicker/
  BatchBar/useUrlFilters），本域 import 复用。
- 订单页重做（P1-9）：状态页签队列（全部/待付款/待发货/已发货/
  退款中/待评价/异常，带计数自动进出）；双轴状态徽章（付款×履约
  分开）；批量栏（批量发货/导出/归档）；发货倒计时（下单后 48h
  时限，超时标红）；订单号一键复制；金额列净/毛分离（实付与商品
  金额分列，缺失显示「-」）；Order Agent 巡检降为「异常」保存视图
  +顶部异常横幅（有异常才显示），删除固定巡检大区。后端补
  pending_pay 待付款状态、双轴派生、视图计数、批量发货、批量归档。
- 订单详情（P1-10/P3-25）：双列布局（主列行项目/支付构成/履约
  物流/售后卡；侧栏买家/地址/风险/标签）+时间线（下单→付款→
  发货→签收→售后事件+内部备注混排，含操作者与时间）+条件警示卡
  （进行中售后置顶）。后端补内部备注（order_notes 表+添加端点，
  与买家可见严格分离）与详情富化（items/amount_breakdown 缺项
  明示/logistics/after_sales/operation_log）。
- 商品页（P1-11）：身份列缩略图（无图用类目首字占位块，不用假图）；
  批量上下架+批量改价（Bulk Editor 式表格内编辑保存）；SKU 矩阵
  编辑；库存可售天数列（库存÷近 30 日日均销量，无销量数据显示
  「-」并标注口径）；上架就绪诊断清单（标题/图片/类目/价格/库存
  五项检查，条件卡）。后端补 stock/image_url 字段、批量状态/批量
  改价、操作日志、可售天数与就绪诊断计算、视图计数。
- 价格管理（P0-5）：商品中心内新增「价格管理」页签：渠道价表、
  调价提议待审集合（逐条审+批量发布，PriceWatch 提议改此形态，
  无提议不占位）、价格历史；承接定价建议（复用
  /api/marketing/pricing/suggest）。
- 导出（P1-17）：订单/商品导出 CSV 后端端点（同步生成+导出历史
  记录，口径明示），生成后可下载，导出历史列表可查。
- 打印（P3-28）：订单批量打印拣货单（浏览器打印视图 window.print
  +打印样式，只含勾选订单拣货信息）。
- 驻场与黑话：订单页驻场映射为 Order Agent（页面不写死 Support
  文案）；删除一切「接口尚未就绪」占位文案；运营端不出现种子工单/
  POL 编号/API_KEY 名/issue_type 等内部语言。错误一律
  friendlyError，后端中文业务文案可直显。

## Impact

- 修改文件：backend/app/services/products_router.py、orders_router.py、
  products.py、orders.py、frontend/src/components/ProductsCenter.tsx、
  OrdersCenter.tsx；新增 frontend/src/api-ra.ts、
  backend/tests/test_refactor_ra.py、backend/evidence/refactor-ra/。
  import 协调者共享组件 ui/list-kit.tsx（尚未出现时按约定接口预留
  import 并在汇报注明）。
- 不改 main.py/api.ts/App.tsx/types.ts：新端点加在已有 router 文件
  内；前端类型在组件/api-ra 内定义。
- 数据兼容：新增列/表均为幂等增量迁移；金额构成与可售天数缺数据
  时明示缺项不编造；待付款为新增状态不影响既有流转校验。
