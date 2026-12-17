# event-streaming Specification

## Purpose

运行事件从产生到前端可见的管线：进程内事件总线即时推送、单队列保序、DB 真源可重放对账，事件传输延迟与最大静默时长有量化上界，任何新事件类型不得在订阅层被静默吞掉。

## Requirements

### Requirement: 事件即时推送

事件落库后 SHALL 经进程内事件总线即时推送到 SSE 订阅者，事件
产生到 SSE 帧写出的延迟 p95 SHALL ≤ 200ms；数据库轮询仅作对账
兜底（周期 ≥ 5s 且仅在总线静默时补拉），不得成为常规路径的
延迟来源。事件真源仍为 agent_run_events，after_seq 重放语义不变。

#### Scenario: 工具完成事件即时可见

- **WHEN** 工具执行完成并写入 tool.completed 事件
- **THEN** 已连接的 SSE 订阅者在 200ms 内收到该事件帧，不等待
  轮询周期

#### Scenario: 断线重连补发不丢不重

- **WHEN** 订阅者断线后以 after_seq 重连
- **THEN** 服务端先补发游标后全部事件（保序、event_id 去重），
  再切换到即时推送，seq 连续无缺口

### Requirement: 心跳与静默可见性

SSE 层 SHALL 至少每 5s 发送一次心跳帧（注释帧或 status 事件）；
运行处于长等待（模型调用/长工具）时，后端 SHALL 至少每 5s 发出
带真实阶段与已耗时的状态事件（message.status / tool.progress），
前端据此呈现「仍在执行·阶段·已等待 Xs」，任何运行阶段的可见
静默 SHALL ≤ 6s。

#### Scenario: 规划期长等待可见

- **WHEN** 规划模型调用超过 10s 未返回
- **THEN** 前端每 ≤5s 收到带阶段（理解目标/模型规划/校验计划）
  与已耗时的状态事件，状态行文案随真实阶段变化

### Requirement: 事件契约兼容

新增事件类型 SHALL 登记进事件契约（agent_events EVENT_CONTRACT
扩展）与前端 RUN_EVENT_TYPES 白名单；既有事件类型与字段不得
删除或改名，旧客户端忽略未知事件不报错。

#### Scenario: 旧事件回归

- **WHEN** 上一轮矩阵 harness 以旧事件集重放运行
- **THEN** 全部既有断言仍通过
