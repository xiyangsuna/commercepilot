# Change: 售后拆分、客服三栏与物料预填（R-E，按真实产品对照调研校正）

## Why

对照《CommercePilot 真实产品对照调研》第三、四、八节：售后工单（交易域）
与客服处理（客户域）现双入口打开同一 SupportDesk 页面，两边都不专业
（P0-4）；客服页 8 张 KPI 卡过载、政策编号 POL-* 外露、缺买家画像侧栏
与发送回流闭环（P1-15）；上架物料生成结果独立堆叠展示，商家看不到
「上架后的样子」，表单密度远低于真实商品编辑（P1-12）。本变更按
Sidekick「预填+待审」与千牛客服三栏标准重构三处：售后独立工作台
（订单聚合、协商历史、退款原因、凭证、同意/拒绝退款）、客服三栏
（会话队列+对话审批+买家画像）、物料预填式（生成结果预填进商品
编辑表单并高亮标注来源，商家保存才落库）。

## What Changes

- 售后工单独立页（P0-4）：新增 AftersaleCenter（交易中心），按订单
  聚合退款中/已退款订单与退货退款类售后工单；状态页签队列
  （全部/退款/退货/协商中，带计数）；详情抽屉含订单信息、协商历史
  时间线、退款原因、凭证占位（无凭证明示「买家未上传凭证」）、
  同意退款/拒绝退款/转客服动作。后端新增 aftersale_router：
  GET /api/aftersale（聚合列表+页签计数+筛选）、
  GET /api/aftersale/{id}（详情+协商时间线）、
  POST /api/aftersale/{id}/decide（agree/reject/transfer，写订单状态
  与状态日志事件）。列表五件套：保存视图页签/搜索筛选/列选择
  （localStorage 持久化）/批量栏/URL 同步筛选。
- 客服处理三栏（P1-15）：SupportDesk 改三栏工作台——左会话队列
  （待批准/超时/已发送计数条替代 KPI 墙，批量批准保留）、中对话与
  草稿审批（买家原文、草稿、政策名引用、相似复用、改类回填）、
  右买家画像侧栏（等级/历史订单数与金额/最近咨询/风险标注，来自
  客户聚合接口，缺失明示）。发送后回执与客户后续回复回流进会话
  时间线（工单事件流）。骨架瘦身：删除说明段、流程蓝条、KPI 墙、
  键盘说明条（快捷键功能保留）。
- 政策引用商家化：运营端与草稿正文只显示政策名（如「七天无理由
  退货」），POL 编号不外露；后端草稿模板改按政策名渲染，工单响应
  增 policy_names 与买家画像/时间线接口
  （GET /api/support/deep/tickets/{id}/buyer-profile、
  GET /api/support/deep/tickets/{id}/timeline）。
- 物料预填式（P1-12）：生成结果主动作改为「预填到商品编辑」——把
  标题/类目/价格/SKU 建议/主图文案/卖点/详情/关键词写入
  localStorage 交接键 cp_listing_prefill（含字段级来源标注与高亮
  标记数据），经导航回调跳商品中心新建商品，商品页读取预填由 R-A
  实现，商家保存才落库；保留三版本对比与质量评分展示；表单字段
  密度补强：类目属性、运费发货设置、渠道发布状态，保存进物料
  草稿（本地草稿+预填交接，后端物料 PUT 白名单外字段如实标注）。
- 黑话清场：种子工单→「示例工单（演示数据）」、POL 编号不外露、
  内部字段名转中文；错误一律 friendlyError。

## Impact

- 修改文件：frontend/src/components/SupportDesk.tsx（重写三栏）、
  frontend/src/components/ListingMaterials.tsx（预填式）、
  frontend/src/components/PipelineWorkbench.tsx（仅透传预填导航回调）、
  backend/app/services/support.py（政策名渲染、画像/时间线聚合）、
  backend/app/services/support_deep_router.py（画像/时间线端点、
  计数条字段、policy_names）。
- 新增文件：frontend/src/components/AftersaleCenter.tsx、
  frontend/src/api-re.ts、backend/app/services/aftersale_router.py、
  backend/tests/test_refactor_re.py、backend/evidence/refactor-re/。
- 协调者接线：main.py 注册 aftersale_router（两行）；App.tsx 售后
  路由改挂 AftersaleCenter、客服路由保留 SupportDesk、上架页给
  PipelineWorkbench 传 onPrefillToProducts 跳商品中心（商品页读取
  cp_listing_prefill 由 R-A 实现）。
- 不改 main.py、api.ts、App.tsx、types.ts、ProductsCenter.tsx。
