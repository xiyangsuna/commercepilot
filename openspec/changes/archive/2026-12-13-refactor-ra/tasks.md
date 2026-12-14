# Tasks: refactor-ra

## 1. OpenSpec
- [x] 1.1 proposal + spec delta（order-management / domain-products）+ tasks，按真实产品对照调研校正范围编写
- [x] 1.2 openspec validate refactor-ra --strict 通过

## 2. 订单后端（orders.py / orders_router.py）
- [x] 2.1 状态机补 pending_pay（文案映射/流转）；双轴状态派生；归档标记列；发货时限（48h）计算
- [x] 2.2 金额构成字段 goods_amount/freight_amount/discount_amount 增量列+导入别名+手工补录可填
- [x] 2.3 POST /api/orders/batch-ship（逐单校验/部分失败/单号待补）+ POST /api/orders/batch-archive
- [x] 2.4 GET /api/orders/{id} 富化：items/amount_breakdown/logistics/after_sales/operation_log/风险/标签；内部备注 order_notes + POST /api/orders/{id}/notes；打标写日志
- [x] 2.5 GET /api/orders 分页/q/view/sort + views 计数；导出 POST /api/orders/export + history + download

## 3. 商品后端（products.py / products_router.py）
- [x] 3.1 stock/image_url 增量列+SKU stock；product_operation_log 表与各写路径落痕；内部备注端点
- [x] 3.2 GET /api/products 分页/q/view/sort + views 计数 + 可售天数（近30日订单销量口径）
- [x] 3.3 POST /api/products/batch-status + POST /api/products/batch-price；GET /api/products/price-history 汇总
- [x] 3.4 详情富化：readiness 五项诊断 + operation_log 时间线 + 缺项明示；导出 POST /api/products/export + history + download

## 4. 前端（api-ra.ts / ProductsCenter / OrdersCenter）
- [x] 4.1 frontend/src/api-ra.ts：本域全部 API 调用（分页/视图/批量/详情/备注/导出/定价建议），错误保留状态供无权限横幅判断
- [x] 4.2 两页骨架瘦身（页头=标题+计数+主操作+溢出菜单；删说明段/蓝条/KPI 墙）；import list-kit 共享组件（SavedViewTabs/ColumnPicker/BatchBar/useUrlFilters）；空状态三态
- [x] 4.3 OrdersCenter：状态队列页签/双轴徽章/倒计时/单号复制/净毛分列/批量栏（发货弹窗/导出/归档/打印拣货单）/异常横幅+异常视图；详情双列抽屉+时间线+内部备注+售后置顶卡
- [x] 4.4 ProductsCenter：缩略图身份列/批量上下架/批量改价 Bulk Editor/SKU 矩阵编辑/可售天数列/就绪诊断卡；价格管理页签（渠道价表/调价待审集合逐条审+批量发布/价格历史/定价建议）
- [x] 4.5 npx tsc --noEmit 通过（frontend/）；错误一律 friendlyError；无黑话与未就绪占位文案

## 5. 测试与证据
- [x] 5.1 backend/tests/test_refactor_ra.py：批量发货成功/部分失败/单号待补、详情富化、分页筛选排序、双轴/视图计数、内部备注、批量改价/上下架、可售天数/诊断、导出生成下载；独立临时 DB 跑通
- [x] 5.2 backend/evidence/refactor-ra/：真实运行响应样本（批量发货/详情/导出/测试与 tsc 输出）
- [x] 5.3 OpenSpec archive refactor-ra -y（Purpose 改真实描述）+ validate --all --strict
