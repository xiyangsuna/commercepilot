# Change: 热点日报 + 经营复盘深度优化（模块 D）

## Why

深度优化方案（2026-12-13 晚）第 4/5 节：热点日报现有商家化排序
但每条推荐没有「为什么推给你」的解释，热点到选品仍需手工抄词，
热点也无法直接转成可拍的内容选题，推送卡片只能看不能操作；
经营复盘现有命中率与品类毛利排行，但答不出「预测利润和实际
差在哪、是价格还是退货拖的」，类目强弱没有命中率维度，复盘
结论沉淀不进知识库 playbook，下一次选品引用不到，周报靠手工
拼。模块 D 把这两条日常闭环做深：热点可解释、可选题、可一键
带入选品、卡片可操作；复盘可归因、可按类目看、可沉淀、可
自动出周报。所有深化保持诚实口径：数据不足明示缺项、模板
口径明示、连接器未配置如实报 needs_config。

## What Changes

热点（深化 1-4）：

- 命中解释：基于 watchlist.match_hotspot 扩展 explain_hotspot，
  每条推荐热点标注原因清单——命中 watchlist 词（词+类型）、
  类目与关注类目相关、速度异常（velocity 相对本批热点的
  z 分，z≥1 标注异常并给出数值）；rank_hotspots 输出附
  explanation 字段（向后兼容新增字段）。
- 内容选题生成：热点 → 小红书/抖音选题（标题角度/钩子/大纲
  结构），规则模板生成 3 个角度（痛点型/测评型/场景型）；
  LLM 可用时经现有 LLMClient 生成并标注 mode=llm，无 key
  或失败时回退模板并明示 mode=template 与原因。
- 热点一键带入选品：后端记录带入事件（hotspot_seed_events
  表：话题/关键词/市场/来源/时间），返回选品参数；前端
  Overview/HotspotBrand 按钮记录事件后复用 App 已有
  onSelection→selectionSeed 机制跳转选品（不改 App）。
- 推送卡片操作：构造飞书交互卡片与钉钉 actionCard payload，
  按钮含「去选品/忽略/加 watchlist」，动作 value/URL 携带
  结构化动作；卡片动作分发（mock 全链路）：去选品记录带入
  事件、忽略记录忽略事件、加 watchlist 真实写入 watchlist。

复盘（深化 5-8）：

- 利润偏差四因素归因：预测 vs 实际利润用链式替代法拆解
  价格/销量/退货/广告四因素贡献（确定性公式，四因素贡献
  之和恒等于总偏差，成本等其余差异单列 other_residual）；
  预测参数可登记（review_predictions 表），实际值由
  sales_records 聚合（均价/销量/退款率/单位成本），广告
  实际支出可登记（ad_spend_records 表）；缺项明示
  missing 列表，缺关键项时不给归因结论。
- 类目维度复盘：按类目聚合命中率（go 案例经 outcome 商品
  →销售类目映射，映射不到标注未映射数）、毛利/毛利率、
  退款率、预测偏差（有预测登记的类目）；强弱类目标注
  （毛利率与命中率双高=强类目等规则明示）。
- 结论沉淀：由归因与类目复盘规则生成结论草稿（带证据
  数字），经批准（approved=true）后调用现有
  knowledge.import_playbook 写入 playbook 并记录沉淀
  （review_conclusions 表：草稿/批准/写入状态、playbook
  id）；未批准拒绝写入。选品侧引用通路：
  playbook_references_for(keyword) 经 knowledge.search
  返回可引用 playbook（只建数据通路与记录，不改
  selection.py / knowledge.py）。
- 周报生成：周复盘报告 Markdown（命中率、归因摘要、类目
  强弱、客服周报、沉淀记录）；连接器推送尝试经现有
  connectors registry notify，未配置如实返回
  needs_config 与缺失 env，不伪造送达。

前端：BusinessReview 增加归因拆解图（四因素贡献条）与类目
复盘表、结论沉淀区、周报区；HotspotBrand/Overview 热点动作
区增加命中解释展示、选题生成与一键带入按钮。前端新调用在
组件内 fetch 封装（不改 api.ts/App.tsx）。

## Impact

- 改：backend/app/services/watchlist.py、review.py、sales.py、
  reports.py；新增 backend/app/services/review_deep_router.py
  （协调者合并 main.py 时挂载）；frontend/src/components/
  HotspotBrand.tsx、BusinessReview.tsx、Overview.tsx（仅热点
  动作区最小改动）；新增 backend/tests/test_review_deep.py。
- 数据：新增表 hotspot_seed_events、hotspot_action_events、
  review_predictions、ad_spend_records、review_conclusions
  （均 IF NOT EXISTS 增量建表，不改既有表结构）。
- 接口：/api/hotspots/deep/*、/api/review/deep/*（见 spec）。
- 不改：main.py、api.ts、App.tsx、knowledge.py、selection.py、
  README、docs/capability-matrix.md（协调者统一合并）。
- 证据：两周样本销售数据（明示样本口径）跑出归因+类目复盘+
  沉淀记录+周报+卡片 mock 全链路，落 backend/evidence/deep-review/。
