# Tasks: domain-orders

## 1. 订单服务
- [x] 1.1 backend/app/services/orders.py：orders/order_status_log/shipments/order_import_batches 幂等建表；状态机合法流转表+校验；买家昵称脱敏（可选开关，默认脱敏）
- [x] 1.2 三平台列名集识别（淘宝/拼多多/抖音）+状态文案映射；平台+订单号去重、重复导入更新状态计数、金额冲突清单；导入批次 id 与报告（新建/更新/冲突/失败）
- [x] 1.3 sales.py 最小桥接：新增 upsert_sales_from_order 按订单派生 sales_records 行（哈希去重、已退款计退款金额），不改既有导入/汇总口径
- [x] 1.4 手工补录/状态变更/列表筛选汇总/详情（含日志+发货记录）/发货登记（写 shipments）/适配器状态（needs_config+接入路径）

## 1b. Agent 工作面强化（调研校正）
- [x] 1.5 Order Agent 异常巡检 POST /api/orders/anomaly-scan：超时未发货（阈值小时可参）/退款激增（近 N 天 vs 前周期）/地址异常，异常清单+口径+处置建议；POST /api/orders/{id}/anomaly-ticket 一键转客服工单（防御式）
- [x] 1.6 退款/售后原因字典 GET/POST/PUT /api/orders/reason-dictionary（默认七种子）+ PUT /api/orders/{id}/reason 打标 + GET /api/orders/reason-stats 原因分布
- [x] 1.7 结算字段（结算金额/结算状态）落库+导入映射兼容；列表汇总按渠道（平台）汇总

## 2. 路由与测试
- [x] 2.1 backend/app/services/orders_router.py：POST /api/orders/import、POST /api/orders、PUT /api/orders/{id}/status、GET /api/orders、GET /api/orders/{id}、POST /api/orders/{id}/ship、GET /api/orders/adapters（main.py 注册由协调者合并，路由文件头注明挂载方式）
- [x] 2.2 backend/tests/test_orders.py：三平台导入/去重更新/冲突/状态映射/流转校验/手工补录/筛选汇总/发货登记/适配器/复盘桥接，pytest 全绿且既有复盘测试不回归

## 3. 前端
- [x] 3.1 frontend/src/components/OrdersCenter.tsx：列表/汇总/筛选/导入（含报告展示）/手工补录/状态流转（仅合法目标）/发货登记/详情日志/空状态引导，friendlyError；不改 App.tsx/api.ts，交付导航与 api 补丁清单
- [x] 3.2 前端 npm run build 通过（共享文件未合并前以临时本地接线验证后还原）

## 4. 收尾
- [x] 4.1 证据 backend/evidence/domain-orders/：三平台样本导出表各一份真实导入（行数/去重/状态映射/冲突清单/复盘桥接验证）+ 测试与构建结果 + 合并指令
- [x] 4.2 OpenSpec archive -y 归档变更 + validate --all --strict 通过
