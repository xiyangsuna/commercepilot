# Design: Codex 内核 P1a

依据 docs/codex-kernel-p1-plan.md §0/§1.2/§1.3/§1.6/§1.7/§1.8/§1.10/§2/§3.1/§3.2
与 P0-REPORT 第 2/5/6 节。关键落法：

- 事件落库复用 agent_events.emit（seq 由底座事务内单调分配，落库后经
  agent_event_bus 扇出 SSE），映射器只做 type 映射与 payload 结构化，
  不自建 seq 分配，避免与底座唯一键语义冲突。
- run 生命周期复用 agent_run_store 状态机（queued→planning→running→
  waiting_approval/completed/failed/interrupted）与租约；engine 分发点
  在 agent_coordinator._dispatch_one：codex run 跳过 model_loop 派发，
  由 codex 执行线程接管（恢复派发同理）。
- Responses 路由层经 client_metadata.thread_id 解析 run_id（P0 请求体
  实测字段）；delegate 调用 args.context 内嵌 run_id 标记供 MCP 侧
  commentary 桥接定位 run（MCP 协议本身不带 run 上下文）。
- elicitation 审批：创建 agent_approvals 卡并阻塞等待决定（10 分钟
  超时 decline）；delegate 执行审批与草稿发布审批两级分离，终态
  waiting_approval 指草稿审批。防重放以 (run_id, elicitation_id,
  artifact_version_hash) 幂等键落 codex_approval_decisions。
- MCP 以 Streamable HTTP 挂载于 /mcp/selection 与 /mcp/delegate，
  Responses 端点 /internal/codex/v1/responses；内部端点以
  X-CP-Internal-Token 头校验（token 由宿主生成并渲染进 CODEX_HOME
  config 的 http_headers，不落证据）。
- 诚实缺口：Responses provider direct 接受度未验，路由层为确定性
  薄层并在 reasoning 文案明示委托关系。
