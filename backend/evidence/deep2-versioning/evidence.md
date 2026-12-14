# 版本中心证据（deep2-versioning）

生成时间：2026-12-14T02:32:51.127245+00:00（临时 DB + 真实评测门禁，数字为实测）

- 资产覆盖：83 项 / 13 类（{'Prompt 模板': 6, 'Skill': 4, 'Agent 配置': 11, '知识库条目': 32, '评测黄金集': 6, '客服政策': 5, '连接器配置': 9, '模型路由配置': 1, '微调模型版本': 2, '上架物料模板': 1, '自动化规则': 6}）
- prompt_chain：草稿 v2 → diff 字段 ['template'] → 门禁 ['候选内容校验', '黄金集回归门禁'] 全过 → 发布 v2 → 回滚生成 v3；时间线 {3: 'published', 2: 'rolled_back', 1: 'superseded'}；回滚后漂移=False
- skill_chain：草稿 v2 → diff 字段 ['prompt_points', 'version'] → 门禁 ['候选内容校验', 'Skill 迷你评估', '黄金集回归门禁'] 全过 → 发布 v2 → 回滚生成 v3；时间线 {3: 'published', 2: 'rolled_back', 1: 'superseded'}；回滚后漂移=False
- policy_chain：草稿 v2 → diff 字段 ['text'] → 门禁 ['候选内容校验', '黄金集回归门禁'] 全过 → 发布 v2 → 回滚生成 v3；时间线 {3: 'published', 2: 'rolled_back', 1: 'superseded'}；回滚后漂移=False
- cost_chain：草稿 v2 → diff 字段 ['purchase_cost_cny'] → 门禁 ['候选内容校验', '黄金集回归门禁'] 全过 → 发布 v2 → 回滚生成 v3；时间线 {3: 'published', 2: 'rolled_back', 1: 'superseded'}；回滚后漂移=False
- 门禁拦截（内容校验）：评测门禁未通过，已拦截发布：内容校验未通过：category 必须是 ['order_status', 'return', 'address_change', 'complaint', 'pre_sale', 'warranty', 'invoice'] 之一
- 门禁拦截（回归失败注入）：评测门禁未通过，已拦截发布：指标低于基线门槛：hit_rate 当前 0.5 vs 基线 1.0（下限 0.95）
- 运行钉住：run-66068059c5 钉住类型 ['agent_config', 'automation_rule', 'connector_config', 'evalset', 'finetune', 'knowledge', 'listing_template', 'merchant_cost', 'model_routing', 'prompt', 'skill', 'support_policy']，回放接口 found=True（run_payload）
- 审计：{'versioning.create': 6, 'versioning.gate_blocked': 2, 'versioning.publish': 4, 'versioning.rollback': 4, 'versioning.submit': 4, 'versioning.sync': 2}
- 截图：docs/screenshots/v13-versioning.png（总览）、v13-versioning-diff.png（时间线+diff），8001 口径临时实例（实际端口 8011，8001 被并行线占用）+ 临时 DB，Playwright 实拍
