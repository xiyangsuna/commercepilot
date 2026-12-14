# refactor-framework 证据

- 待批准集合聚合：GET /api/team/approvals（四类分组：调价提议/客服草稿/改进提案/活动方案，过期标记 7 天）
- 批量决定：POST /api/team/approvals/batch-decide（单条失败不阻断整批）
- 进行中任务：GET /api/team/running（深度分析链+协作流水线）
- 测试：tests/test_refactor_framework.py 4 passed
- 前端：顶栏（渠道切换/搜索/通知铃铛/账号，技术徽章移除）、AgentEntry 常驻入口、ApprovalsQueue 待批准集合页签、RunningTasks 实时流、list-kit 五件套、面包屑对齐
