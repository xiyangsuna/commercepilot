# smooth-flow Specification

## Purpose

Agent 任务丝滑流协议：任何问题从受理到结论端到端自动推进，等待
状态永远可见（问题卡或状态文案），停滞由看门狗恢复或明示报错，
人工触点被显式标注且除写动作审批外可一键完成；用户只需点审批，
其余环节不打断。

## ADDED Requirements

### Requirement: 自动推进到结论
任务受理后系统 SHALL 自动完成规划、计划确认、工具取证、反思补查、
Critic 校验与结论发出，全程无需用户逐步确认；终结状态 SHALL 为结
论、有界结论或审批等待之一，不得停在无状态文案的中间态。

#### Scenario: 模糊问题自动推进
- **WHEN** 用户提交「帮我看看最近什么好卖」等模糊目标
- **THEN** 系统按推荐假设自动填充澄清并继续执行，事件含 input.auto_filled 与 plan.revised，最终产出结论

### Requirement: 看门狗停滞处置
运行超过 60 秒无新事件时系统 SHALL 发出 watchdog.triggered 并尝试
恢复（重派发/续跑），恢复成功发 watchdog.recovered；无法恢复时
SHALL 以明示报错终结（failed + 原因文案），不得无声卡死。

#### Scenario: 模型规划超时恢复
- **WHEN** 规划阶段模型长时间无响应导致运行停滞
- **THEN** 看门狗触发恢复或明示报错终结，事件流可见诊断与处置动作

### Requirement: 等待状态可见
任何等待（澄清、审批、工具执行）SHALL 有可见载体：问题卡、审批
卡或带已等待时长的状态文案（message.status）；工具完成事件 SHALL
带 human_summary 人话摘要，原始参数串仅进 detail。

#### Scenario: 规划等待有状态文案
- **WHEN** 模型规划耗时超过数秒
- **THEN** 事件流持续产生带 elapsed_s 的 message.status，前端显示「模型规划中」而非空白

### Requirement: 人工触点标注
需要用户介入的事件 SHALL 带 touchpoint 标注（required 与类型）；
澄清自动填充的 touchpoint.required SHALL 为 false（可改但不阻塞），
写动作审批为唯一 required=true 的常规触点。

#### Scenario: 触点可计数
- **WHEN** 验收统计一轮运行的人工触点
- **THEN** 仅 approval.required 等 required=true 事件计入，自动填充不计入
