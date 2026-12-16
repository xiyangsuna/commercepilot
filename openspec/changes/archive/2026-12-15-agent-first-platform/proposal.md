# Change: Agent-first 平台改造（统一任务/运行/事件闭环）

## Why

用户 2026-12-15 确认按 `docs/agent-first-platform-technical-proposal.md`
（Agent-first 平台技术方案，提交 fec55f8）实施改造。现状：规划器、工具循环、
LangGraph、Critic、审批、回放均已具备，但执行分散在团队运行/分析链/循环/
流水线/任务中心多个入口，状态语义混杂（blocked_by_critic 可映射为 completed）、
SSE 为快照差分非可靠事件日志、开放循环靠临时守护线程、工具写幂等为
「查结果再执行」、credits 预算未与 cost_cny 分离。本 change 按方案 §12
分期 P0→P1→P2 把已有能力接成「经营目标 → 理解/澄清 → 可编辑计划 →
专家执行与取证 → Critic 校验 → 结果/动作预览 → 人工批准 → 受控执行 →
业务回执 → 复盘沉淀」的统一闭环。

同时吸收上一条被叫停线 `agent-mapping-closure` 中与本方案同向的核验结论与
改动（上下文工程接线、案例记忆接线、SSE 前端接线、工具可见性、MCP 健康
口径统一、双执行器对比），其证据保留在
`backend/evidence/agent-mapping-2026-12-15/`，本 change 完成后一并归档。

## What Changes

- P0 统一闭环：
  - 统一 Task/Run DTO 与四类状态分离（run_status / result_quality /
    approval_status / execution_status）；`runs` 扩展为统一执行根记录
    （task_id、parent_run_id、attempt_id、version、plan_version、配置快照、
    lease/heartbeat/fencing、预算累计）；`loop_runs`/`analysis_chain_runs`/
    `pipeline_runs` 保留为细节记录并关联根 Run，旧入口停止创建新任务、
    历史保留可读。
  - 新增 `agent_run_events`（run_id+seq 唯一，PG 事务内串行分配序号，
    状态版本与事件同事务）、`agent_outbox` 事务派发、Arq 统一调度
    （job_id=run_id+attempt_id 去重、租约/heartbeat/fencing token）。
  - 新增 `agent_coordinator.py`、`agent_run_store.py`、`agent_events.py`、
    `agent_dto.py`、`agent_supervisor.py` 与 §9.1 接口集合
    （/api/agent/runs/*、plan/confirm、commands、events SSE 支持
    Last-Event-ID/after_seq、evidence、artifacts、approvals decision；
    创建/消息/命令/审批支持幂等键与所有者授权）。
  - Supervisor 计划协议（Pydantic 校验：DAG 无环、工具授权交集、资源 ID
    必须来自用户选择或受权查询、版本化重规划）。
  - 闭环 A：经营异常巡检 → 处置建议 → 人工确认 → 站内草稿/工单；
    禁止动作约束；数据为空给缺失项与导入入口，不造假。
  - 前端：Agent 工作台为默认首页、三栏运行现场（计划/时间线/证据结果，
    移动端分区）、AgentEntry 创建统一任务带上下文、live/client.ts 按运行
    订阅保序不覆盖、统一 DTO。
  - 预算与安全最小版：步数/墙钟/credits 预留结算、工具授权交集、事件脱敏。
  - 上下文工程接线（吸收 agent-mapping-closure A/C 项）：context.py 组装
    文本真实进入模型请求、工具结果入口注入净化、统一状态栏、
    compress_evidence 替代硬截断并接覆盖率门禁。
- P1 可控执行：暂停（安全边界）/取消（停后续调度、迟到结果不触发写动作、
  fencing 拦截旧 worker）/恢复（checkpoint：计划确认、工具前后、补查、
  人工等待、结果校验后）；消息修订与版本化重规划；审批绑定 artifact
  版本/hash+资源版本（变化使批准失效，409/412 明确提示）；工具幂等原子
  占位（`tool_executions` 表 pending/running/succeeded/failed/unknown，
  写动作 unknown 不盲重试）；闭环 B（选品研究 → 证据补查 → 物料草稿 →
  审批交付，缺数据等待补充）；Qoder 子进程取消句柄。
- P2 协作与复盘：专家真实委派（child_run_id、上下文隔离、实际 handoff
  事件生成协作图，规划图与实际图分开）；技能 manifest 版本固定并真正
  约束工具与验证；长期记忆只写复核结论/成功回执/用户纠正；credits
  预算精细化与评估面板；与单 Agent/固定链基线对照（效果/工具数/
  credits/p95 耗时）量化报告；双执行器同集对比（Qoder 臂）与门禁
  显著性标注（吸收 agent-mapping-closure D 项）。

## Impact

- Affected specs: agent-platform、agent-runtime、agent-team-center、
  autonomous-loop、deep-analysis-chain、frontend-ux、dynamic-live-ui、
  agent-book-alignment（MODIFIED）；新增 agent-run-protocol（ADDED）。
- Affected code: backend 新增 agent_* 模块与路由；services/task_center.py
  派发改造；agents/loop_engine.py 轮次边界与预算；tools_robust.py 工具
  元数据与幂等占位；sse.py 单运行事件补发；context.py/cases.py 接线；
  frontend App/AgentEntry/TeamCenter/live client 与新组件；backend/tests
  新增契约与故障注入测试；docs 三份状态刷新。
- 约束：借用铁律（先查官方平台与 GitHub 成熟项目，决策落
  docs/borrow-list.md）；复用 LangGraph/LoopEngine/LLMClient/Arq/
  tools_robust，不引入新 Agent 框架、不造第二套 ReAct；数据迁移先备份
  核查唯一键、增量迁移、失败不删原表；生产构建 grep 无 localhost:8000；
  每个修复带回归测试、不弱化断言；不动试用栈 env，部署前本地全量验证。
