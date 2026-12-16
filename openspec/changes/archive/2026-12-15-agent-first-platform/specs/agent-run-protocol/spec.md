# agent-run-protocol Specification

## Purpose

统一 Agent 任务/运行/事件协议：Task 承载经营目标，Run 为统一执行根记录，
持久化事件流（agent_run_events）为产品运行日志真源，四类状态分离
（运行/结果质量/批准/业务执行），人工控制命令经状态机与版本校验后异步
处理。本规范由 Agent-first 平台改造（2026-12-15）新增。

## ADDED Requirements

### Requirement: 四类状态分离
统一 Run SHALL 分别持有 run_status、result_quality、approval_status、
execution_status 四类状态；run_status=completed 仅表示本次执行收尾，
SHALL NOT 被解释为经营结论通过或对外动作已执行；预算耗尽或证据不足
SHALL 以 result_quality=insufficient_evidence 与 stop_reason 明示。

#### Scenario: Critic 拦截不映射为完成
- **WHEN** 运行结论被 Critic 拦截
- **THEN** run_status 收尾且 result_quality=insufficient_evidence，
  前端不显示为经营结论已通过

### Requirement: 持久化运行事件与序号
每个 Run 的产品事件 SHALL 写入 agent_run_events，(run_id, seq) 唯一；
seq SHALL 在数据库事务内串行分配，状态版本更新与事件插入同事务提交；
事件 payload SHALL 脱敏（密钥与个人信息不落事件）。

#### Scenario: 并行专家事件序号唯一
- **WHEN** 两个专家子运行并行产生事件
- **THEN** 事件 seq 严格递增且无重复，事件库与前端展示可交叉校验

### Requirement: 事务 Outbox 派发与去重
Run 创建 SHALL 先在 PostgreSQL 落库并同事务写 agent_outbox 派发记录；
投递器 SHALL 以 job_id=run_id+attempt_id 投递 Arq，重复投递 SHALL
去重；Redis 不可达时派发记录保留待投递，SHALL NOT 假装运行中。

#### Scenario: 重复派发不重复副作用
- **WHEN** 同一派发记录被重复投递两次
- **THEN** 运行只执行一次，业务副作用不重复产生

### Requirement: 租约与 fencing
worker 执行 Run SHALL 持有租约并周期写 heartbeat 与 fencing token；
旧 worker 的迟到提交 SHALL 被 fencing token 与状态版本拦截；
失联运行 SHALL 由恢复器判断可否安全重派后进入 interrupted→queued。

#### Scenario: 取消后迟到结果不触发写动作
- **WHEN** 运行已取消且旧 worker 迟到提交工具结果
- **THEN** 结果仅记录，SHALL NOT 触发新计划或自动写动作

### Requirement: 计划协议校验
Supervisor 候选计划 SHALL 经 Pydantic 校验：DAG 无环、工具存在且参数
符合 schema、工具授权集合为用户权限/任务范围/套件/Agent 权限交集；
计划中资源 ID SHALL 来自用户选择或受权查询结果；信息不足 SHALL
生成澄清项进入 waiting_input，不硬套通用分析。

#### Scenario: 编造资源 ID 被拒绝
- **WHEN** 计划引用未经受权查询的资源 ID
- **THEN** 计划校验失败并返回可读原因，不进入执行

### Requirement: 人工控制命令
pause/resume/cancel/retry 命令 SHALL 经状态机校验与幂等键处理后异步
执行；暂停 SHALL 在安全边界生效；取消 SHALL 停止后续调度与业务写入；
已提交写请求无回执时 execution_status SHALL 标 unknown 且不自动重发。

#### Scenario: 暂停到达安全边界
- **WHEN** 运行中收到暂停命令
- **THEN** run_status 进入 pausing，当前工具轮次结束后进入 paused，
  恢复后从 checkpoint 继续而非重跑全任务

### Requirement: 审批绑定动作版本
审批对象 SHALL 绑定 run_id、step_id、artifact 版本与 hash、目标资源
版本与授权范围；批准后 SHALL 重新校验资源与权限；内容或资源变化
SHALL 使原批准失效并以 409/412 明确提示需要重新确认。

#### Scenario: 批准后内容变化
- **WHEN** 已批准的草稿被编辑产生新版本
- **THEN** 原批准失效，执行被拒绝并提示重新确认

### Requirement: 工具幂等原子占位
业务写工具 SHALL 以原子唯一键占位记录 tool_executions
（pending/running/succeeded/failed/unknown）；幂等键 SHALL 关联 run、
step、资源与审批后 artifact hash；unknown 状态的写动作 SHALL NOT
自动重试，须先查询外部状态或人工核对。

#### Scenario: 写工具超时未知
- **WHEN** 写工具调用超时且无回执
- **THEN** tool_executions 记 unknown，运行不自动重发该写动作

### Requirement: 按运行事件订阅与补发
单运行 SSE SHALL 支持 Last-Event-ID / after_seq 重放；快照 SHALL
携带 last_event_seq，订阅其后事件无缺失；传输可重复，客户端按
event_id 去重、按 seq 更新；过期游标 SHALL 返回明确重置指引。

#### Scenario: 断线重连补齐
- **WHEN** 客户端断线期间产生 5 条事件后重连
- **THEN** 客户端补齐 5 条事件且 UI 无重复、无缺失

### Requirement: 预算预留与结算
根 Run SHALL 统一管理步数/墙钟/credits 预算，子运行从同一预算池
预留；Qoder 调用 SHALL 按 credits 预留与结算，token 不可得时标
「不可得」而非 0；超限 SHALL 停止后续调用并交付已完成部分。

#### Scenario: credits 超限交付部分结果
- **WHEN** 运行累计 credits 达到预算上限
- **THEN** 后续模型调用停止，已完成证据与产物可交付且超限原因可见
