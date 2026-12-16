# Tasks: agent-first-platform

## 0. 契约先行
- [x] 0.1 OpenSpec 变更建立并 validate --strict 通过
- [x] 0.2 统一 DTO 与四类状态枚举（agent_dto.py）固定，前后端共用口径
- [x] 0.3 审查 agent-mapping-closure 遗留改动，吸收/废弃逐项记录

## 1. P0 后端统一运行底座
- [x] 1.1 agent_run_store.py：runs 扩展列、agent_run_events/agent_outbox/
      tool_executions/agent_approvals 增量建表（备份核查唯一键、失败不删原表）
- [x] 1.2 agent_events.py：PG 事务内串行 seq 分配、状态版本与事件同事务、脱敏
- [x] 1.3 agent_coordinator.py：状态机迁移校验、outbox 派发、Arq job 去重、
      租约/heartbeat/fencing、恢复器
- [x] 1.4 agent_supervisor.py：计划协议 Pydantic 校验（DAG 无环/授权交集/
      资源 ID 受权来源）、版本化重规划
- [x] 1.5 §9.1 接口集合 + 幂等键 + 所有者授权；SSE 按运行订阅
      （Last-Event-ID/after_seq、快照 last_event_seq）
- [x] 1.6 LoopEngine 轮次边界事件与预算（步数/墙钟/credits 预留结算）
- [x] 1.7 闭环 A：异常巡检 → 处置建议 → 人工确认 → 站内草稿/工单回执
- [x] 1.8 上下文工程接线（组装文本进请求/注入净化/状态栏/压缩门禁）
- [x] 1.9 后端契约与状态机回归测试

## 2. P0 前端工作台
- [x] 2.1 Agent 工作台默认首页 + 目标输入（异步受理、能力/缺失条件展示）
- [x] 2.2 三栏运行现场（计划/时间线/证据结果）+ 移动端分区
- [x] 2.3 AgentEntry 创建统一任务带上下文直达运行现场
- [x] 2.4 live/client.ts 按运行订阅（event_id 去重、seq 保序、不按类型覆盖）
- [x] 2.5 统一 DTO（api.ts/types.ts）与运行状态 reducer
- [x] 2.6 前端构建验证（无 localhost:8000）

## 3. P1 可控执行
- [x] 3.1 暂停/取消/恢复命令与安全边界、迟到结果拦截
- [x] 3.2 checkpoint 保存/恢复（计划确认/工具前后/补查/人工等待/校验后）
- [x] 3.3 消息修订与版本化重规划（计划变更预览）
- [x] 3.4 审批绑定 artifact 版本/hash+资源版本（409/412 失效提示）
- [x] 3.5 工具幂等原子占位与 unknown 语义（写动作不盲重试）
- [x] 3.6 闭环 B：选品研究 → 证据补查 → 物料草稿 → 审批交付
- [x] 3.7 Qoder 子进程取消句柄
- [x] 3.8 故障注入测试（重复派发/取消迟到/审批冲突/worker 中断）

## 4. P2 协作与复盘
- [x] 4.1 专家真实委派（child_run_id、上下文隔离、handoff 事件协作图）
- [x] 4.2 技能 manifest 版本固定并约束工具与验证
- [x] 4.3 长期记忆写入规则（只写复核结论/成功回执/用户纠正）
- [x] 4.4 credits 预算精细化与评估面板数据
- [x] 4.5 基线对照报告（单 Agent/固定链 vs 协作：效果/工具数/credits/p95）
- [x] 4.6 双执行器同集对比（Qoder 臂）+ 门禁显著性标注

## 5. 验收与收口
- [x] 5.1 §13.2 指标实测（受理 p95/事件可见 p95/事件完整性/写动作安全/
      恢复幂等/可追溯性）证据落 backend/evidence/agent-first/
- [x] 5.2 §13.3 核心演示脚本 7 步跑通（有来源测试数据）
- [x] 5.3 全量验证：PG 测试 0 failed、前端构建、openspec validate --all --strict
- [x] 5.4 截图（工作台/运行现场/审批卡/移动端）落 docs/screenshots/ 新目录
- [x] 5.5 文档刷新：方案状态、completeness-matrix、agent-book-mapping
- [x] 5.6 归档本 change 与 agent-mapping-closure，修正 Purpose 占位句
- [x] 5.7 试用栈部署（本地全量验证后）并验证 health 与 owner 登录
