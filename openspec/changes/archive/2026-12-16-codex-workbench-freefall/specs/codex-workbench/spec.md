# codex-workbench Specification

## Purpose

Codex 式 Agent 工作台协议：Thread 承载持续经营对话、Turn 为一次推进
（统一 Run），用户可在运行中 steer 插话纠正、Esc 协作式中断，模型
输出以 token delta 事件流式呈现，写动作审批支持会话级授权；前端按
Codex App 蓝本呈现窄边栏线程列表、对话流紧凑活动行与内嵌审批卡。

## ADDED Requirements

### Requirement: Thread 与 Turn 语义
系统 SHALL 以 Thread 组织多轮经营对话，以 Turn（统一 Run）表示一次
推进；新 Turn SHALL 继承上一轮结论与成果引用并可追溯；旧任务入口
创建的历史 SHALL 保留可读。

#### Scenario: 多轮追问续跑
- **WHEN** 用户在已完成线程追加新目标
- **THEN** 新 Turn 携带上一轮结论引用进入计划上下文，事件流可追溯引用来源

### Requirement: Steer 插话
运行中用户消息 SHALL 经 steer 接口幂等落库并产生 steer.received
事件，在下一步边界注入计划上下文并产生 steer.applied 事件；终态
运行 SHALL 拒绝 steer 并返回明确错误码。

#### Scenario: 运行中纠正方向
- **WHEN** 运行执行工具期间用户发送 steer 消息
- **THEN** 当前工具完成后、下一规划步前应用该消息，事件含 received 与 applied 两条且序号连续

### Requirement: 协作式取消
中断 SHALL 沿取消令牌树传播到在途工具调用；迟到工具结果 SHALL 经
fencing 拦截且不触发写动作；写请求超时无回执 SHALL 标记 unknown。

#### Scenario: 中断后迟到结果不写
- **WHEN** 用户中断后某工具迟到返回写意图
- **THEN** 该写动作不执行，运行以 cancelled 收尾且审计可见拦截记录

### Requirement: 流式输出事件
支持流式的 provider SHALL 以 message.delta 事件逐段输出（seq 保序、
断线可按 after_seq 补发）；无原生流的 provider SHALL NOT 产生假
delta，前端 SHALL 显示诚实等待状态。

#### Scenario: 断线重连补发 delta
- **WHEN** 前端在流式输出中断线重连
- **THEN** 按 last_event_seq 补发缺失 delta，文本拼接无重复无缺失

### Requirement: 会话级工具授权
用户 SHALL 可为本线程授予某 commit 工具的会话级授权，授权后该工具
在本线程内免逐次审批；授权 SHALL 可撤销、落审计事件、跨线程不生效；
撤销后 SHALL 恢复逐次审批。

#### Scenario: 授权撤销后恢复审批
- **WHEN** 用户撤销某工具的会话授权后 Agent 再次调用该工具
- **THEN** 调用进入等待审批，审计含 grant.revoked 与新的审批请求

### Requirement: Codex 式工作台呈现
前端 SHALL 以窄边栏（新建任务、线程按时间分组、底部用户区）、对话
流（工具调用紧凑行含状态、计划清单实时勾选、成果文件卡）、底部
圆角输入框（模型选择、steer、停止）呈现；审批 SHALL 以卡片内嵌
对话流；全部状态 SHALL 来自事件流，无假进度与假流式。

#### Scenario: 工具行状态与事件一致
- **WHEN** 工具开始执行
- **THEN** 对话流出现运行中工具行，事件到达后更新为完成/失败，与事件库交叉校验一致
