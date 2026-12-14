# refactor-rb 证据

库存/客户/营销真实商家工作流重构（对照调研第三、四、八节校正）。

## 验证结果
- 后端测试：`tests/test_refactor_rb.py` 17 项全绿（pytest-refactor-rb.txt），覆盖客户详情聚合/时间线/标签备注、未关联咨询队列、活动效果回看有/无订单两态与缺成本缺口、库存分页筛选/数量分层/可售天数、盘点单、调拨单、批量阈值、导出历史。独立临时 DB。
- 回归：`test_inventory_customers.py` + `test_marketing.py` 50 项全绿。
- 前端：`npx tsc --noEmit` exit 0（tsc.txt 为空即无错误）。未跑 build（按指令）。

## 样本口径核对（临时 DB 实测）
- 活动效果回看：3 单、销售额 ¥600、让利估算 ¥60（满200减30 触发 2 单）、毛利 ¥525（600−(20+5)×3）—— campaign-effect-review.json。
- 数量分层：盘点调整后在手 8、可用 7（待发货占用 1）、在途 5、可售天数 80（日均 0.1）—— inventory-list.json / sku-detail.json。
- 客户详情：购买 3 次 ¥600，时间线混排 note/order/ticket，含自定义标签与内部备注—— customer-detail.json。
- 未关联咨询：匿名工单单列队列，客户列表不含伪客户—— unlinked-consultations.json / customers-list.json。
- 盘点单：账面 10→实盘 8，盘亏 2 落流水—— stocktake-completed.json。

## 文件
- customers-list.json / customer-detail.json / unlinked-consultations.json / customer-export-record.json
- inventory-list.json / sku-detail.json / stocktake-completed.json
- campaigns-list.json / campaign-effect-review.json / campaign-detail.json
- pytest-refactor-rb.txt / tsc.txt
