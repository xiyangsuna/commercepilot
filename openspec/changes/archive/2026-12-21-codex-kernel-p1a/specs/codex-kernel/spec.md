# codex-kernel

## ADDED Requirements

### Requirement: Codex 内核桥接与事件落 PG
系统 SHALL 以 Codex app-server 0.179.0（pin）为内核，经宿主桥接层
执行 engine=codex 的 run：每用户 CODEX_HOME 按 P0 剥离集渲染，
app-server 通知经事件映射器落 agent_run_events（seq 单调、未知 type
以 unknown_passthrough 透传、断线补齐标注 gap_recovered 或诚实
interrupted 终态），落库后经既有事件总线扇出 SSE。默认引擎 SHALL
仍为 model_loop，codex 仅显式开关开启。

#### Scenario: 三例真跑全链路
- **WHEN** 以 engine=codex 发起选品/闲聊/客服三例
- **THEN** 首内容（热进程）≤2s、最大静默（含心跳）≤6s、reasoning_delta
  与 delegate_commentary 双通道均落 PG，终态与 P0 一致（选品/客服
  waiting_approval、闲聊 completed），credits 逐例入账

#### Scenario: 故障注入终态必达
- **WHEN** 运行中杀 app-server 进程或断开 MCP server
- **THEN** run 到达诚实终态（interrupted/failed/waiting_approval），
  无悬空 run，断线补齐标注正确

### Requirement: 宿主心跳与 commentary 桥接
系统 SHALL 在 run running 且距上一事件 ≥3.5s 时合成 host_heartbeat
落 PG+SSE（文案只报真实等待状态），审批等待期降频 15s，终态停；
Qoder sink 流式事件 SHALL 以 delegate_commentary /
delegate_tool_started / delegate_tool_completed /
delegate_turn_boundary / delegate_completed 五个 type 与 Codex
事件共用 seq 序列落 PG。

#### Scenario: delegate 长任务静默受控
- **WHEN** delegate_qoder 执行超过 3.5s 无 Codex 事件
- **THEN** host_heartbeat 与 delegate_* 事件使相邻 PG 事件间隔 ≤6s

### Requirement: 工具结果契约与防循环护栏
桥接层解析 Codex 工具结果 SHALL 收敛于 tool_result_parser 单点，
契约测试以 P0 真实样本覆盖正常/error/空/超长/格式漂移；解析失败
SHALL 诚实收尾且绝不静默重试 delegate，每 turn delegate ≤3 次，
护栏命中落 delegate_guardrail_tripped 事件。

#### Scenario: 格式漂移诚实收尾
- **WHEN** 工具输出包装格式漂移导致解析失败
- **THEN** turn 以 partial 诚实收尾并标注缺口，不重发委托

### Requirement: 工具面剥离与审批骨架
模型可见工具集 SHALL 恰为预期 MCP 清单 + update_plan + 无害内置，
forbidden（shell/exec/apply_patch/web_search/spawn_agent）=∅；
elicitation SHALL 生成既有审批卡（artifact 版本哈希绑定），
command/fileChange/permissions SHALL 默认 decline 留痕，审批超时
SHALL decline，决定 SHALL 以 (run_id, elicitation_id,
artifact_version_hash) 幂等防重放。

#### Scenario: 工具集断言
- **WHEN** 路由层记录 Codex 请求体 tools 并断言
- **THEN** 工具集与预期清单一致且 forbidden 为空
