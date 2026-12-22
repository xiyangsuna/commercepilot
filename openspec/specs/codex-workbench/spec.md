# codex-workbench Specification

## Purpose

Codex 式 Agent 工作台协议：Thread 承载持续经营对话、Turn 为一次推进
（统一 Run），用户可在运行中 steer 插话纠正、Esc 协作式中断，模型
输出以 token delta 事件流式呈现，写动作审批支持会话级授权；前端按
Codex App 蓝本呈现窄边栏线程列表、对话流紧凑活动行与内嵌审批卡。

## Requirements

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

### Requirement: PG 事件映射与未知类型容错
前端 SHALL 将 PG 事件流（turn_started/plan_updated/item_started/
item_completed/message_delta/reasoning_delta/plan_delta/tool_progress/
token_usage/turn_diff/turn_completed/engine_error/engine_warning/
host_heartbeat/delegate_commentary/delegate_tool_started/
delegate_tool_completed/delegate_turn_boundary/delegate_completed/
gap_recovered/approval_requested/approval_decided/unknown_passthrough）
映射为工作台视图；未知 type SHALL 被忽略且不导致界面崩溃。

#### Scenario: 未知事件到达
- **WHEN** 事件流出现前端未识别的 type
- **THEN** 该事件被忽略，其余事件继续正常渲染

### Requirement: 事件到达即渲染
前端 SHALL 在事件到达后立即渲染对应增量（思考流、工具卡状态、结论
流式文本），不引入前端侧额外静默；运行中无真实事件时 SHALL 以
host_heartbeat 呈现真实等待状态（已等待秒数/当前工具），不编造进度。

#### Scenario: 长委托等待
- **WHEN** delegate 长时间执行且只有心跳事件到达
- **THEN** 界面持续显示「委托执行中 · 已等待 Ns」类真实状态

### Requirement: SSE 断线重连与 seq 补齐
事件流客户端 SHALL 以 seq 为游标订阅 SSE；断线后 SHALL 带最后 seq
重连补齐缺口事件，补齐后视图与连续订阅一致（无重复、无丢失）。

#### Scenario: 运行中断线
- **WHEN** SSE 连接在 run 运行中中断后恢复
- **THEN** 客户端以最后 seq 重连，缺口事件补齐，工具卡与结论完整呈现

### Requirement: steer 队列与 interrupt
运行中用户输入 SHALL 进入 steer 队列卡（可 Send now/编辑/取消）；
Send now SHALL 在 turn 边界注入（steer 接口）；interrupt SHALL 立即
中断当前 turn 并呈现 interrupted 终态。队列为真实宿主状态，不再标注
「示意」；后端未就绪的回放模式下队列行为以本地状态真实呈现并标注
回放边界。

#### Scenario: 运行中补充指令
- **WHEN** turn 运行中用户发送补充消息
- **THEN** 消息进入队列卡，Send now 后经 steer 注入并在流中可见

### Requirement: 审批卡三档作用域
审批卡 SHALL 提供 Allow once / Allow for session / 拒绝 三档，决定
SHALL 经审批决定接口回传并以 approval_decided 事件回显终态；
重复点击 SHALL 不重复提交。Enter 批准、Esc 拒绝。

#### Scenario: 批准草稿
- **WHEN** 用户在审批卡点击 Allow once
- **THEN** 决定提交后端，卡片呈现已批准终态，草稿状态随事件更新

### Requirement: 模型选择器诚实空态
模型选择器 SHALL 以「Qoder 挂靠」为默认可选项；百炼/Kimi/GLM/火山
Responses profile 在 key 未接入前 SHALL 显示「待接入」且不可选中
执行；effort SHALL 提供 Low/Medium/High/XHigh 四档。

#### Scenario: 查看模型菜单
- **WHEN** 用户打开模型选择器
- **THEN** Qoder 挂靠可选中，Responses 四项显示待接入且禁用

### Requirement: 成果抽屉与证据溯源
成果抽屉 SHALL 呈现草稿 artifact（id/kind/status/结论）与证据列表
（source + data_time + content_hash）及 Sources 汇总；无成果时 SHALL
呈现诚实空状态，不编造数据。

#### Scenario: 结论完成后打开抽屉
- **WHEN** run 产出草稿与证据后用户打开成果抽屉
- **THEN** 草稿与逐条证据（来源/时间/哈希）可见

### Requirement: 独立路由与旧工作台隔离
新工作台 SHALL 以独立路由 #codex-workbench 上线；旧工作台组件与
路由 SHALL 保持零改动；生产构建产物 SHALL 不含 localhost:8000
API 基址。

#### Scenario: 切换新旧工作台
- **WHEN** 用户在旧工作台与 #codex-workbench 间切换
- **THEN** 两者均可正常打开，旧工作台功能不受影响

### Requirement: 友好错误呈现
前端 SHALL 永不向用户展示原始异常（状态码/堆栈/英文报错）；错误
SHALL 以友好中文文案 + 恢复动作呈现，细节仅进 console。

#### Scenario: 后端不可达
- **WHEN** 事件流连接失败
- **THEN** 界面显示中文提示与重试动作，console 保留技术细节
