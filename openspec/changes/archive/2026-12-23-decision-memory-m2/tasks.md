# Tasks

- [x] 1.1 decision_records/decision_audit/登记失败表 + 存量三表链接列迁移（幂等、PG/SQLite 双模式）
- [x] 1.2 存量尽力回填 run_id/artifact_id + 置信度/依据标注 + 回填报告
- [x] 2.1 审批落账：ApprovalBridge.decide accept（含 auto 标注）+ approve_and_execute，approval_id 幂等、失败隔离计数
- [x] 2.2 场景推断/预期指标提取/观察窗口与有效期默认（标注默认待确认口径）
- [x] 3.1 结果回填：单条（人工/销售对账/数据未连接诚实空状态）+ 到期 sweep + 过期失效不删除
- [x] 3.2 status 流转已验证/已证伪 + 归因置信度；injectable_experiences 接点（证伪/过期零注入）
- [x] 4.1 管理 API：决策查/删/纠正/回填/统计/审计 + 记忆治理纠正删除（admin-only）
- [x] 4.2 管理后台决策/记忆页：出处/置信度/有效期/预期 vs 实际友好呈现，零裸 JSON
- [x] 5.1 测试：登记率 100%、回填流转、证伪零注入、删除纠正审计、存量回填置信度
- [x] 5.2 本线子集+相关回归（PG 15434 独立库）、前端构建 grep localhost:8000 为空、截图 v29-e3-m2、回填报告证据；不推送
