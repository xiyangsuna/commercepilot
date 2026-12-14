# Change: 交易中心订单管理域（订单实体/多平台导入/发货登记）

## Why

项目按正统电商业务域重组（今日运营/商品中心/交易中心/库存履约/
客户中心/营销中心/数据分析/智能支撑）。现有 sales.py 只是经营
复盘用的销售 CSV 导入管道（sales_records 聚合口径），没有订单
实体：商家无法按订单号查单、无法跟踪待发货/退款状态、无法登记
发货，客服工单与库存履约也无订单可挂。交易中心需要订单实体
模块作为交易域骨干，同时必须兼容既有复盘口径不回归。

## What Changes

- 新增订单实体（orders 表）：订单号、平台（淘宝/拼多多/抖音/京东/
  手工）、商品名、SKU/规格、数量、金额、买家昵称（脱敏存储可选）、
  下单时间、状态（待发货/已发货/已完成/退款中/已退款/已取消）、
  收货省市（可选）、来源（导入/手工）、导入批次 id、原始行 JSON。
  状态流转校验：合法流转表显式定义，非法流转拒绝并明示
  （如已完成→待发货），每次变更写状态日志。
- 新增订单导入 POST /api/orders/import：自动识别淘宝/拼多多/抖音
  导出表列名集并映射到订单字段，平台状态文案映射到内部状态；
  平台+订单号唯一去重，重复导入更新状态并计数，金额冲突标冲突
  清单不覆盖。导入成功后桥接写入既有 sales_records 口径（按订单
  派生销售行，哈希去重），使经营复盘接口与测试继续可用。
- 新增手工补录 POST /api/orders、状态变更 PUT /api/orders/{id}/status
  （流转校验+变更日志）、列表 GET /api/orders（平台/状态/时间范围/
  关键词筛选+汇总：订单数/金额/各状态计数）、详情 GET /api/orders/{id}
  （含状态变更日志与发货记录）。
- 新增发货登记 POST /api/orders/{id}/ship：物流公司+单号，状态
  →已发货，写 shipments 发货记录表供库存履约域读取；库存扣减由
  库存域负责，本域只写发货记录。
- 新增平台 API 适配器状态 GET /api/orders/adapters：淘宝/拼多多/
  抖音/京东均为 needs_config 并给出接入路径说明（商家授权/开放
  平台应用等），不伪造已连接。
- 新增运营端订单页 OrdersCenter.tsx：列表/筛选/导入/手工补录/
  状态流转/发货登记/空状态引导，错误走 friendlyError；导航与
  api.ts 接线由协调者合并（本变更交付补丁清单）。

## Impact

- 新增文件：backend/app/services/orders.py、orders_router.py、
  backend/tests/test_orders.py、frontend/src/components/OrdersCenter.tsx。
- 修改文件：backend/app/services/sales.py 仅桥接所需的最小改动
  （新增按订单派生写入函数，不改既有导入/汇总口径）；main.py 注册
  orders_router、App.tsx 交易中心导航（订单管理/售后工单入口）、
  api.ts 订单方法由协调者合并。
- 数据：新增 orders、order_status_log、shipments、order_import_batches
  表（幂等建表）；sales_records 桥接行以订单号+平台派生哈希去重，
  既有复盘接口与测试不回归。
