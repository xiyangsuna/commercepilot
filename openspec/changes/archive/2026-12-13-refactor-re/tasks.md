# Tasks: refactor-re

## 1. OpenSpec
- [x] 1.1 proposal + spec delta（order-management / customer-service / listing-generation）+ tasks，按真实产品对照调研 P0-4、P1-12、P1-15 编写
- [x] 1.2 openspec validate refactor-re --strict 通过

## 2. 售后后端（aftersale_router.py）
- [x] 2.1 GET /api/aftersale：订单聚合（退款中/已退款订单 + 退货退款工单关联/单列）、stage 派生（refund/return/negotiating）、views 计数、stage/keyword/platform 筛选、凭证如实占位
- [x] 2.2 GET /api/aftersale/{id}：订单信息 + 协商历史时间线（订单状态日志+工单事件混排）+ 可执行动作
- [x] 2.3 POST /api/aftersale/{id}/decide：agree/reject/transfer，经订单状态机写状态与日志事件，非法流转 409；纯工单件批准/驳回工单

## 3. 客服后端（support.py / support_deep_router.py）
- [x] 3.1 草稿政策引用改政策名渲染（_rule_draft/DRAFTS 去 POL 编号）；policy_names 派生
- [x] 3.2 buyer_profile_for 聚合（订单数/金额/等级/最近咨询/风险标注/缺失明示）+ GET .../buyer-profile
- [x] 3.3 ticket_timeline 事件流（审批/发送回执/客户回复回流/升级/复用/改类）+ GET .../timeline
- [x] 3.4 overview 增计数条字段（待批准/超时/已发送，演示单独口径）

## 4. 前端（api-re.ts / AftersaleCenter / SupportDesk / ListingMaterials）
- [x] 4.1 frontend/src/api-re.ts：售后/画像/时间线 API + cp_listing_prefill 交接类型与写入工具
- [x] 4.2 AftersaleCenter：页签队列计数/搜索筛选/列选择持久化/批量栏/URL 同步五件套；详情抽屉（订单/时间线/原因/凭证占位/同意·拒绝·转客服）
- [x] 4.3 SupportDesk 三栏重写：左队列计数条+批量批准、中对话审批（政策名）+事件时间线、右买家画像；删 KPI 墙/说明段/蓝条；示例工单文案
- [x] 4.4 ListingMaterials 预填式：预填主动作写 cp_listing_prefill（含来源标注）+导航回调；版本对比/质量评分保留；类目属性/运费发货/渠道发布字段进草稿与预填；PipelineWorkbench 透传回调
- [x] 4.5 npx tsc --noEmit 通过；错误一律 friendlyError；无黑话

## 5. 测试与证据
- [x] 5.1 backend/tests/test_refactor_re.py：售后聚合/阶段派生/decide 流转与冲突/转客服、画像聚合与缺失、时间线回流、草稿政策名；独立临时 DB 跑通
- [x] 5.2 backend/evidence/refactor-re/：真实运行响应样本（售后聚合/decide/画像/时间线/测试与 tsc 输出）
- [x] 5.3 OpenSpec archive refactor-re -y（Purpose 改真实描述）+ validate --all --strict
