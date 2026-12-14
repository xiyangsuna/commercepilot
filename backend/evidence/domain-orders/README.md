# domain-orders 证据报告（交易中心-订单管理）

运行：`cd backend && ../.venv/bin/python evidence/domain-orders/run_evidence.py`
原始结果：`evidence-result.json`；样本导出表：`samples/{taobao,pinduoduo,douyin}-export.csv`
（样本为按三平台商家后台列名构造的测试导出表，含坏行/冲突行以验证报告口径）。

## 验收数字（真实运行）

| 平台 | 总行 | 新建 | 状态更新 | 冲突 | 失败 | 复盘桥接新增 |
|---|---|---|---|---|---|---|
| 淘宝 | 5 | 4 | 0 | 0 | 1（金额 abc 不可解析） | 4 |
| 拼多多 | 3 | 3 | 0 | 0 | 0 | 3 |
| 抖音 | 4 | 3 | 0 | 0 | 1（状态文案不可识别） | 3 |
| 淘宝复导 | 3 | 0 | 1（TB1001 待发货→已发货） | 2（TB1002 金额、TB1003 状态回退） | 0 | — |

- 状态映射：等待卖家发货→待发货、卖家已发货→已发货、交易成功→已完成、退款成功→已退款、退款中→退款中、已取消→已取消。
- 去重：平台+订单号唯一；复导不产生重复订单，金额冲突保留原金额（TB1002 保持 39.90）。
- 复盘桥接：sales_records 10 行、金额 669.70、退款 49.90（已退款订单计退款金额）；`/api/review/report` 200。
- 订单汇总：10 单 / ¥669.70 / 结算 ¥148.60；按渠道：淘宝 4 单 ¥318.60（结算 124.00）、抖音 3 单 ¥215.50（结算 24.60）、拼多多 3 单 ¥135.60。
- 发货登记：PDD2001 登记中通快递后状态=已发货，shipments 1 条（供库存履约域读取）。
- 退款打标：TB1004 打标「质量问题」，原因分布 quality 1 单占比 50%（退款口径 2 单）。
- 异常巡检真实运行：扫描 12 单，异常 2 条——超时未发货 EV-OLD-1（120.0h > 48h 阈值）、地址异常 EV-ADDR-1（省市缺失）；一键转工单成功（TKT-9f946103，pending_approval）。退款激增口径由单元测试以受控日期验证（test_anomaly_scan_and_ticket）。
- 适配器：淘宝/拼多多/抖音/京东均 needs_config + 接入路径说明。

## 测试与构建

- `pytest tests/test_orders.py`：14 passed。
- 回归：`pytest tests/test_orders.py tests/test_review_deep.py tests/test_review_watchlist.py tests/test_support.py`：50 passed（既有复盘/客服测试不回归）。
- 前端：临时接线（api.ts 订单方法 + App.tsx 交易中心导航 + main.py 注册路由）下 `npm run build` 通过（tsc+vite，OrdersCenter chunk 产出）；验证后共享文件已还原，等待协调者按下方补丁合并。

## 端点清单

- POST /api/orders/import — 导出表导入（自动识别淘宝/拼多多/抖音，JSON {csv_text, platform?, filename?, mask_buyer?}）
- POST /api/orders — 手工补录
- GET /api/orders — 列表（platform/status/date_from/date_to/keyword 筛选 + summary：订单数/金额/结算/各状态计数/按渠道汇总）
- GET /api/orders/{id} — 详情（含状态日志、发货记录、退款原因）
- PUT /api/orders/{id}/status — 状态流转（校验+日志）
- POST /api/orders/{id}/ship — 发货登记（写 shipments）
- GET /api/orders/shipments — 发货记录（库存履约域读取口径）
- POST /api/orders/anomaly-scan — Order Agent 异常巡检
- POST /api/orders/{id}/anomaly-ticket — 异常一键转售后工单
- GET/POST /api/orders/reason-dictionary、PUT /api/orders/reason-dictionary/{code} — 原因字典
- PUT /api/orders/{id}/reason — 退款订单打标
- GET /api/orders/reason-stats — 原因分布（供复盘）
- GET /api/orders/adapters — 平台 API 适配器状态

## 给协调者的合并指令

1. backend/app/main.py（在 analysis_deep_router 注册后追加）：
   ```python
   from .services.orders_router import router as _orders_router
   app.include_router(_orders_router)
   ```
2. frontend/src/api.ts：在 `api` 对象中「深度优化：平台底座（G）」段之前加入订单方法
   （ordersList/ordersImport/ordersCreate/ordersDetail/ordersChangeStatus/ordersShip/
   ordersAdapters/ordersAnomalyScan/ordersAnomalyTicket/ordersReasonDictionary/
   ordersReasonStats/ordersTagReason/ordersAddReason），实现与临时接线版一致：
   GET 走 req() 查询串拼接，写操作 POST/PUT JSON，全部 requireLive()。
   （临时接线版代码已验证构建通过，协调者可按 OrdersCenter.tsx 的调用签名补齐：
   ordersList({platform,status,keyword,date_from,date_to})、ordersImport(csvText, platform)、
   ordersShip(id, carrier, trackingNo)、ordersAnomalyScan({overdue_hours}) 等。）
3. frontend/src/App.tsx：
   - lazy 引入 OrdersCenter；RouteKey 增加 'orders'；lucide 引入 ClipboardList；
   - navGroups 在「今日运营」后、「智能支撑」前新增分组：
     ```ts
     {
       label: '交易中心',
       items: [
         { key: 'orders', label: '订单管理', icon: ClipboardList },
         { key: 'support', label: '售后工单', icon: Headphones, badge: pendingTickets },
       ],
     },
     ```
     （售后工单复用既有 support 路由；「今日运营」内的客服处理入口可保留或由协调者按域图统一去重。）
   - 路由渲染增加 `{route === 'orders' && <OrdersCenter />}`。
4. 无需改 types.ts（OrdersCenter 内置域类型）。

## 遗留问题

- 订单导入为单行一订单口径：同一订单多商品行（淘宝子订单拆行）当前按订单号合并为一行，后续可扩展子订单行模型。
- 退款激增口径基于下单日期窗口，退款发生时间未单独建模；样本量小（<3 单窗口）时不触发激增判定。
- 平台 API 适配器均为 needs_config（需商家授权），当前数据来源为导出表导入+手工补录。
- 桥接 sales 行以 order|平台|订单号 哈希去重；若商家此前已用旧 sales 导入导过同一批订单，两个口径可能并存，建议后续统一走订单导入。
