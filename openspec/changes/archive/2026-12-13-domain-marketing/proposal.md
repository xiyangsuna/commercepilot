# Proposal: domain-marketing 营销中心-活动策划域

## Why

项目按正统电商业务域重组（今日运营/商品中心/交易中心/库存履约/
客户中心/营销中心/数据分析/智能支撑）。营销中心目前只有热点日报
（热点与内容），缺少商家日常运营的另一半：活动策划。商家在决定
「双11 要不要上满减、上几折、券发多大」时，需要先把活动排进
日历、把优惠方案的毛利算清楚、把方案存下来挂到活动上、活动
结束后能对照订单复盘。没有这条链，促销决策只能拍脑袋，且容易
出现让利后亏本卖货。需要新增活动策划域：活动日历/大促计划、
优惠方案确定性测算、方案保存与活动挂钩、活动复盘数据接口。

## What Changes

- 新增活动实体与 CRUD（`backend/app/services/marketing.py` +
  `marketing_router.py`）：活动含名称、平台、开始/结束日期、
  活动类型（大促/日常促销/清仓/新品首发）、目标 GMV/订单量
  （可空）、状态（筹备中/进行中/已结束/已取消）、备注。
  接口 GET/POST/PUT/DELETE `/api/marketing/campaigns`，
  详情 GET `/api/marketing/campaigns/{id}` 含挂载的优惠方案。
  落库表 `marketing_campaigns`（自建 schema，幂等）。
- 内置大促节点参考日历：GET `/api/marketing/reference-calendar`
  返回 618、双11、双12、年货节等行业常见节点（典型档期窗口），
  明确标注「行业参考日历，非商家数据，具体档期以平台当年公告
  为准」，仅供排期参考，不冒充商家活动数据。
- 优惠方案测算 POST `/api/marketing/promo/calc`（确定性纯计算，
  不进 LLM）：输入商品售价、购买件数、拿货价（显式传入优先；
  否则经 `merchant_config.resolve` 按平台+类目解析；命中默认
  成本时明示「使用默认成本参数（待确认）」；拿货价完全缺失时
  拒绝毛利结论并列明缺失项）、优惠方案（满减：满 X 减 Y，可
  每满叠加；折扣：N 折；优惠券：面额+使用门槛；每方案带可
  叠加标记）、运费/平台扣点/广告占比/退货率/退货损耗率（显式
  传入优先，缺省取成本配置，配置亦缺失时按 0 计算并列入
  assumptions_missing 明示）。输出：不促销基线、每方案独立
  结果、叠加组合结果（按 折扣→满减→优惠券 顺序，仅可叠加
  方案参与），每项含让利后单件实收、单件毛利、毛利率、与
  不促销对比（毛利变化、毛利率变化）、保本销量变化（回本
  单量与保总毛利所需销量涨幅）、风险提示（毛利率低于阈值
  警告、单件亏损警告、未达满减/券门槛明示）。口径与选品
  `calc_profit` 一致：扣点/广告/退货损耗按实收价计提。
- 方案保存：POST `/api/marketing/promo/plans` 保存测算输入与
  结果快照（名称 + 可选关联活动 id，关联时校验活动存在），
  GET 列表（可按活动过滤）与详情，DELETE 删除；活动详情可
  挂方案。落库表 `marketing_promo_plans`。
- 活动复盘挂钩：GET `/api/marketing/campaigns/{id}/review-data`
  返回活动期间订单聚合（订单数、GMV、客单价、目标达成率）。
  防御式读订单表：订单域表不存在或活动期间无订单时明示
  「无订单数据」并给出原因，不造假、不回填演示数字；订单表
  存在时按列探测（金额列/日期列/平台列）聚合。
- 定价引擎 POST `/api/marketing/pricing/suggest`：成本参数
  （复用 merchant_config.resolve，默认成本明示）+ 目标毛利率
  反推建议售价、保本价与价格梯度；结合 selection_deep 真实
  价格分布做价格带定位（无样本明示）；逐渠道按扣点给出渠道
  价差建议。定价与促销分离：定价引擎管日常价，促销测算管
  活动让利。
- Campaign Agent：测算结果附 agent_advice（规则生成：毛利
  影响解读、风险提示、方案排序与推荐、动作清单），标注规则
  口径；LLM 桥接可用且显式开启时可生成解读文案（可选，
  不阻塞，数字不变）。
- 广告诊断：POST `/api/marketing/ads/import` 导入投放 CSV
  （计划/展现/点击/花费/成交金额/成交单数列名映射），
  GET `/api/marketing/ads/diagnosis` 输出漏斗诊断
  （CTR/CPC/转化率/ROI/CPA/客单价、类目参考区间对比（无
  基准明示）、P0/P1/P2 规则动作建议）。
- 前端新增 `frontend/src/components/MarketingCenter.tsx`：
  活动页含参考日历节点、活动列表与 CRUD 表单、优惠测算器
  （方案编辑 + 结果对比表与毛利率对比条形图 + 风险提示）、
  方案保存与方案列表、活动详情（挂方案 + 复盘数据诚实空态）。
  错误展示用 friendlyError，禁止原始异常外抛。组件内 fetch
  封装（API_BASE 同源逻辑），api.ts 方法补丁清单随汇报给
  协调者；App.tsx 导航补丁（营销中心：活动策划、热点与内容）
  随汇报给出，热点页本身不改。
- main.py 注册由协调者合并（两行）；本变更只新增
  `marketing.py`、`marketing_router.py`、
  `backend/tests/test_marketing.py`、`MarketingCenter.tsx`。

## Impact

- Affected specs: marketing-campaigns（新增活动 CRUD 与参考
  日历、优惠测算、方案保存与挂钩、复盘数据四项需求）。
- Affected code: 新增 `backend/app/services/marketing.py`、
  `backend/app/services/marketing_router.py`、
  `backend/tests/test_marketing.py`、
  `frontend/src/components/MarketingCenter.tsx`；
  复用 `merchant_config.resolve/shipping_for` 与选品毛利口径，
  不修改既有模块。main.py 与 api.ts/App.tsx 由协调者合并
  （汇报给出确切补丁）。
- API 兼容：全新命名空间 `/api/marketing/*`，不与既有端点
  冲突；测算为确定性计算，同输入同输出，可回归测试。
