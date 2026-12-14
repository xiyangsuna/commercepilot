# Tasks: refactor-rc（校正版）

- [x] 后端 team.py：DOMAIN_AGENTS 校正（Order/Inventory/Campaign/Selector+下属动作）、resident outputs/pending.action/running/visible/primary_action/别名、overview.running、ignore_proposal 记录；team_router 忽略端点
- [x] 前端 api-rc.ts：resident/告警/订单指标、pending 决策分发、主动作、提案忽略、商家语言净化
- [x] ResidentAgentCard 横幅规则：仅待批准/运行中显形，删未就绪占位
- [x] MetricCard caliber/source/asOf/noData；Overview 经营指标条+上期对比、角标同口径、待办来源标注+直达过滤队列、Alerts 流、提案商家化+证据徽标+忽略、示例工单清理、快捷入口
- [x] TeamStatusBar 字段映射修正+进行中任务实时行+口径标注
- [x] 测试 test_refactor_rc.py（独立临时 DB）；tsc --noEmit；证据入 backend/evidence/refactor-rc/；OpenSpec validate/archive
