# tool-robustness Specification

## Purpose

工具调用健壮性：超时/重试/幂等/权限域/审计与故障注入，保证 Agent 工具层在故障下可降级、可审计。

## Requirements

### Requirement: 工具健壮性层
每工具 SHALL 声明超时、退避重试、幂等（写工具幂等键）、按 Agent 的
权限域；每次工具调用写审计日志并入 trace。故障注入测试证明超时→
重试→降级（缓存/演示并明示）路径。

#### Scenario: 故障注入降级
- **WHEN** 注入工具超时故障
- **THEN** 系统重试后降级并在 trace 与响应中明示降级原因

#### Scenario: 权限域拦截
- **WHEN** Agent 调用权限域外工具
- **THEN** 调用被拒并写审计事件

### Requirement: 结构化输出校验与重试修正
所有 Agent 输出 SHALL schema 校验，不合规自动重试修正（上限明示），
校验失败率计入运行指标。

#### Scenario: 不合规输出修正
- **WHEN** Agent 输出不合规
- **THEN** 系统重试修正，失败率指标更新

### Requirement: 异步队列与背压
分析任务 SHALL 经异步队列执行（并发上限 env 可配），队列满返回 429
并明示；压测给出并发证据。

#### Scenario: 背压
- **WHEN** 并发超过上限
- **THEN** 新任务排队或 429，状态可查
