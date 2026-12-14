# Tasks: deep-review

- [x] 1.1 watchlist.py：explain_hotspot（命中词/类目相关/速度 z 分）+ rank_hotspots 附 explanation
- [x] 1.2 watchlist.py：content_topics（小红书/抖音模板 3 角度 + LLM 可选回退明示）
- [x] 1.3 watchlist.py：hotspot_seed_events / hotspot_action_events 记录与查询；卡片动作分发
- [x] 1.4 reports.py：飞书/钉钉热点卡片 payload 构造（选品/忽略/加 watchlist 三按钮）
- [x] 2.1 sales.py：商品实际值聚合（销量/均价/退款率/单位成本）+ ad_spend_records 登记
- [x] 2.2 review.py：review_predictions 登记 + 四因素链式替代归因（恒等式/缺项明示）
- [x] 2.3 review.py：类目维度复盘（命中率映射/毛利/偏差/强弱口径）
- [x] 2.4 review.py：结论草稿生成 + 批准写入 knowledge playbook + 沉淀记录 + 引用检索通路
- [x] 2.5 reports.py：周复盘 Markdown + 连接器推送尝试（needs_config 如实）
- [x] 3.1 review_deep_router.py：/api/hotspots/deep/* 与 /api/review/deep/* 全端点
- [x] 4.1 前端 BusinessReview：归因拆解图 + 类目表 + 结论沉淀区 + 周报区（组件内 fetch）
- [x] 4.2 前端 HotspotBrand/Overview：命中解释 + 选题 + 一键带入按钮（复用 onSelection）
- [x] 5.1 backend/tests/test_review_deep.py 全绿；既有测试不回归
- [x] 5.2 证据：两周样本数据跑归因+类目+沉淀+周报+卡片 mock，落 backend/evidence/deep-review/
- [x] 5.3 openspec validate --strict 通过后 archive -y
