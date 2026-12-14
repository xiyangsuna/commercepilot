# Tasks

- [x] 1.1 products.py：档案实体落库（products/product_price_history 幂等建表）、手工建档、筛选列表+计数汇总、详情+价格历史、改价写历史、选品/物料自动建档去重、CSV 列名映射+哈希去重导入、平台适配器状态（needs_config）
- [x] 1.2 products_router.py：GET 列表 / POST 手工 / POST import / POST from-selection / POST from-listing / GET adapters / GET {id} / PUT {id}；中文业务错误
- [x] 1.3 前端 ProductsCenter.tsx：在售商品页（列表/筛选/手工录入/CSV 导入/详情抽屉含价格历史/空状态引导/适配器状态/从选品结论建档入口）；组件内 fetch 封装，错误用 friendlyError
- [x] 1.4 测试 test_products.py：手工建档校验、筛选计数、改价历史、选品/物料建档去重、CSV 导入去重+改价+坏行报告、适配器状态、路由全链；全绿
- [x] 1.5 验收真跑：造淘宝导出格式样本 CSV 导入→重复行去重→改价写历史→详情核对，全链路输出落 backend/evidence/domain-products/
- [x] 1.6 前端 build 通过；openspec validate --strict 通过后 archive -y
- [x] 2.1 渠道作用域：列表 channel 筛选+按渠道汇总计数（后端）与渠道切换（前端）
- [x] 2.2 SKU 价格表：product_skus 落库、SKU 增改（改价写带 sku_id 的价格历史）、建档/CSV 带 SKU、详情抽屉 SKU 区
- [x] 2.3 PriceWatch Agent：scan 巡检（真实样本价格带/分布复用 selection_deep、样本不足不提议、工具调用记录）、提议落库、approve 改价写历史、reject 留痕；页面提议区
- [x] 2.4 测试补：渠道筛选计数、SKU 改价历史、PriceWatch 提议→批准→改价落库、驳回、证据不足不提议；证据补一次真实 PriceWatch 运行记录
