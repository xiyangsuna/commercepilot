# Tasks

- [x] 1.1 owner_keys 解析层：canonical=users.id、username 映射、operator→默认商家、未知文本不猜测合并、双读 variants
- [x] 1.2 owner 迁移：merchant_cost_configs/playbooks/cases 补 owner_id（存量归默认商家）、文本 owner 改写、快照备份、dry-run/执行/按 batch 回滚、双读校验报告、CLI 脚本
- [x] 1.3 记忆/决策读写 owner canonical 化 + 读侧双读（agent_memory/decision_records/router/memory_adapter）
- [x] 2.1 M3 注入召回：仅已验证未过期、场景+关键词+置信度+新近度排序、条数上限、auto/纠正降权标注、出处完整
- [x] 2.2 注入接线：Codex memory_adapter 决策段 + 旧路径 attach_recall_to_run；memory.recalled 载荷 + decision_injections 记录 + 审计；失败隔离降级
- [x] 3.1 经验验证补齐：回填判定自动教训、sweep 复用 M2 定时补可注入数、数据未连接诚实空状态保持
- [x] 4.1 管理 API：注入记录查询、owner 迁移 dry-run/执行/回滚（admin-only）
- [x] 4.2 管理后台记忆页：注入记录页签+状态概览+owner 迁移面板，白底默认，零裸 JSON
- [x] 5.1 测试：防污染零注入/降权标注/上限/出处、owner 映射迁移双读回滚防串户幂等、闭环登记→回填→验证→再注入
- [x] 5.2 本线子集+相关回归（PG 15434 独立库）、前端构建 grep localhost:8000 为空、白底截图 v30-e4-m3、闭环实证证据；不推送
