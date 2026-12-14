# Tasks

- [x] 1.1 marketing.py：活动实体 CRUD（marketing_campaigns 表、枚举/日期/目标校验、删除解绑方案）、行业参考日历、优惠测算（满减/折扣/优惠券+叠加组合、merchant_config.resolve 成本解析、默认成本明示、缺失拒绝、保本销量变化、风险提示）、方案保存/列表/详情/删除（marketing_promo_plans 快照）、复盘数据防御式聚合（订单表探测）
- [x] 1.2 marketing_router.py：campaigns CRUD+详情、reference-calendar、promo/calc、promo/plans CRUD、campaigns/{id}/review-data；422/404 中文业务文案
- [x] 1.3 测试 test_marketing.py：活动 CRUD 全链路+非法拒绝、参考日历口径、三方案手算校验、默认成本明示、成本缺失拒绝、叠加与门槛未达、方案保存挂钩、复盘无订单空态与有订单聚合；pytest 全绿
- [x] 1.4 前端 MarketingCenter.tsx：参考日历、活动 CRUD、优惠测算器（结果对比表+毛利率对比图+风险提示）、方案保存/列表、活动详情与复盘空态；组件内 fetch，错误用 friendlyError；前端 build 通过
- [x] 1.5 验收证据 backend/evidence/domain-marketing/：满减/折扣/优惠券三方案真实计算输出、默认成本明示验证、活动 CRUD 全链路记录；openspec validate --strict 通过后 archive -y
- [x] 1.6 定价引擎 POST /api/marketing/pricing/suggest：目标毛利率反推建议价/保本价/梯度、真实价格带定位（selection_deep 分布，无样本明示）、渠道价差建议；与促销测算分离
- [x] 1.7 Campaign Agent：测算结果附 agent_advice（规则生成：毛利影响解读/风险提示/方案排序/推荐/动作清单，标注规则口径；LLM 桥接可选不阻塞）
- [x] 1.8 广告诊断：POST /api/marketing/ads/import（CSV 列名映射）、GET /api/marketing/ads/diagnosis（CTR/CPC/转化率/ROI 漏斗、类目参考对比无基准明示、P0/P1/P2 规则建议）；页面含定价引擎区与广告诊断区；证据补定价+诊断样本
