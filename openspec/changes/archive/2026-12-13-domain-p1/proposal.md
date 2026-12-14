# Change: P1 经营闭环补齐（评价管理+经营告警+结论事后验证）

## Why

九域重组 P1 阶段：订单/商品/库存等骨干域由并行子代理建设，但经营闭环
仍有三处断点——(1) 买家评价无处沉淀，差评无法归因到物料修补动作；
(2) 库存低水位、退款率突升、价格异动、热点异常、数据源失效等经营风险
没有统一告警入口，只能靠人肉巡检；(3) 选品/分析结论下完即忘，没有
「结论→预期指标→事后对账」的验证闭环，复盘无法回答「当初的判断对不对」。
本变更补齐这三块，使客户中心、市场洞察、数据分析三域形成闭环。

## What Changes

- 新增评价管理（客户中心）：评价实体（平台、商品名、可空关联在售商品
  id、评分、评价内容、评价时间、买家昵称脱敏存储、情感标签
  好评/中评/差评（评分映射+关键词规则）、归因标签
  质量/物流/描述不符/价格/服务/包装/尺码/其他（关键词规则打标，
  主归因+全部命中标签）、处理状态 未处理/已回复/已改进）。
  POST /api/reviews/import（CSV 列名映射+哈希去重+导入报告）、
  GET /api/reviews（平台/情感/归因/状态/商品筛选+情感与归因分布统计）、
  PUT /api/reviews/{id}（改处理状态/归因/情感）、
  POST /api/reviews/{id}/improve-suggestion（按归因规则生成物料修补
  建议：标题/详情/规格说明/包装/服务动作；可生成待办记录落
  review_improvements 并防御式写 supervisor_todos，不存在时返回待办草稿）。
- 新增经营告警（市场洞察）：告警规则引擎五规则——库存低水位（读
  inventory_skus）、订单退款率突升（近 7 天 vs 前 7 天，读 orders，
  无订单时回退 sales_records 口径并明示）、商品价格异动（读
  product_price_history，7 天内涨跌幅阈值）、热点速度异常（复用
  watchlist 命中+热点 velocity/heat 阈值）、数据源失效（读
  source_status/list_sources 状态）。POST /api/alerts/scan 执行扫描
  产出告警（级别/域/依据数据/建议动作，同规则同实体未关闭告警去重
  刷新不重复建），GET /api/alerts 列表（状态/级别/域筛选+汇总），
  PUT /api/alerts/{id}/ack 确认/关闭，POST /api/alerts/{id}/to-todo
  转今日待办（防御式写 supervisor_todos，不存在时返回待办草稿）。
  依赖表不存在时对应规则跳过并在扫描报告中明示，不伪造告警。
- 新增结论事后验证（数据分析）：假设登记（结论来源类型/结论 id/
  商品/结论内容/预期毛利率/预期销量/验证期限）。POST /api/hypotheses
  手工登记，POST /api/hypotheses/sync-conclusions 自动登记（防御式读
  cases 分析结论与 review_predictions 选品预测，未登记者批量登记、
  已登记者跳过），GET /api/hypotheses（列表+验证状态
  待验证/已验证成立/已验证不成立/数据不足+到期标记），
  POST /api/hypotheses/{id}/verify 用订单/销售数据对账（防御式读
  sales_records 实际销量/金额/成本算实际毛利率，orders 兜底销量；
  数据不足明示缺项不下结论）。报表对象库 GET /api/reports/objects
  聚合既有 reports 表、analysis_runs 已完成运行、复盘结论与假设验证
  记录为统一对象列表（各源可用性明示）。
- 新增运营端三组件：ReviewsCenter.tsx（评价页）、AlertsCenter.tsx
  （告警页）、HypothesesPanel.tsx（结论验证面板，协调者接线进经营
  复盘页）；错误走 friendlyError；不改 App.tsx/api.ts/main.py，
  交付导航与 api 补丁清单。

## Impact

- 新增文件：backend/app/services/reviews.py、alerts.py、hypotheses.py、
  p1_router.py、backend/tests/test_p1_domains.py、
  frontend/src/components/ReviewsCenter.tsx、AlertsCenter.tsx、
  HypothesesPanel.tsx。
- 修改文件：无（main.py 注册 p1_router、App.tsx 导航、api.ts 方法由
  协调者合并；本变更交付补丁清单）。防御式只读 orders/products/
  product_price_history/inventory_skus/sales_records/source_status/
  cases/review_predictions/reports/analysis_runs，不改其 schema。
- 数据：新增 reviews、review_improvements、alerts、alert_scans、
  hypotheses 表（幂等建表）；买家昵称脱敏存储（首字+***）。
