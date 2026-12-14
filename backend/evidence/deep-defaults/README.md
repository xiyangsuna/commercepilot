# 默认配置包验收证据（2026-12-13）

## 空库启动播种（临时库实测，端口 8001）
- GET /api/merchant/costs → 3 条默认成本：汽车用品 ¥18 / 宠物用品 ¥45 / 家居日用 ¥12，均 source=default
- GET /api/watchlist → 8 条：类目 汽车用品/宠物用品/家居日用 + 关键词 车载收纳/汽车香薰/座椅缝隙收纳/后备箱收纳/宠物智能喂食器
- 启动日志：default seeding: {'merchant_costs': {'seeded': 3}, 'watchlist': {'seeded': 8}, 'policies': {'seeded': 2, 'total': 7}}（政策 7 条含保修/发票新增）
- 自动化：AUTOMATION_ENABLED 未设置时默认开启（代码默认 1，显式 0 关闭；单测覆盖）
- 知识库：seed_playbooks.json 新增「选品五维口径」「客服话术规范」两条基础 playbook（共 32 条）

## 诚实标注
- 选品默认成本：cost_basis=merchant_default、cost_note=「使用默认成本参数（待确认）」、置信度成本完整度打六折（单测断言 conf_default < conf_user）
- 用户编辑成本后 source 转 user，重播种不覆盖（单测 test_user_edit_turns_source_user_and_survives_reseed）
- 管理后台：成本列表默认项「默认·可改」徽章；政策库 system_seed v1「默认·可改」徽章
- 类目别名兜底：关键词「车载收纳」可匹配「汽车用品」默认成本（category_alias）

## 口径说明
- 临时库实测选品「车载收纳」返回 insufficient_data：当前真实源（苏宁）0 带价样本，属数据源限制；带价样本下默认成本标记由单测 test_selection_candidate_carries_default_note 覆盖（6 个带价样本跑通并带明示标记）。
- 默认拿货价为类目典型估算（汽车用品 ¥18 等），非真实供应商报价，UI 与结论均明示待确认。
