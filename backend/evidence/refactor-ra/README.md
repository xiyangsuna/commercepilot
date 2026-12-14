# R-A 商品+订单真实商家工作流重构证据

演练口径：全部样本来自本地临时库演练数据（非真实商家数据），用于验证
接口形状、批量操作明细、详情富化与导出生成的真实计算路径。

## 文件
- `api-samples.json`：真实运行响应样本——订单列表（分页/排序/视图计数）、
  批量发货（成功+失败明细、单号待补）、订单详情富化（items/
  amount_breakdown/logistics/after_sales/operation_log 含内部备注）、
  商品批量改价、商品详情（readiness/operation_log/可售天数）、
  订单/商品导出记录与 CSV 头部、价格历史汇总。

## 验证结果
- 后端测试：`tests/test_refactor_ra.py` 15 passed（独立临时 DB）；
  既有 `tests/test_orders.py` + `tests/test_products.py` 34 passed 无回归。
- 前端：`npx tsc --noEmit` 通过（frontend/）。
- OpenSpec：`validate refactor-ra --strict` 通过；归档后 `validate --all --strict` 通过。
- 黑话清场：两组件与 api-ra.ts 无「种子工单/POL 编号/API_KEY/issue_type/
  接口尚未就绪」等内部语言；无说明段落/核心流程蓝条/KPI 卡墙。

## 新端点
- POST /api/orders/batch-ship、POST /api/orders/batch-archive、
  POST /api/orders/{id}/notes、POST /api/orders/export、
  GET /api/orders/export/history、GET /api/orders/export/{id}/download；
  GET /api/orders 支持 q/view/page/page_size/sort 并返回 views 计数；
  GET /api/orders/{id} 富化 items/amount_breakdown/logistics/after_sales/
  operation_log/risks/tags。
- POST /api/products/batch-status、POST /api/products/batch-price、
  POST /api/products/{id}/notes、GET /api/products/price-history、
  POST /api/products/export、GET /api/products/export/history、
  GET /api/products/export/{id}/download；
  GET /api/products 支持 q/view/page/page_size/sort 并返回 views 与可售天数；
  GET /api/products/{id} 富化 readiness/operation_log/missing_fields。
