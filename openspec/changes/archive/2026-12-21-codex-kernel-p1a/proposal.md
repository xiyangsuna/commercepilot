# Change: Codex 内核 P1a — 内核桥接 + 事件落 PG

## Why

P0 Spike 7/7 关收官（2026-12-21）：Codex app-server 0.179.0 原样做内核、
剥离集断言 PASS、Qoder 经 delegate_qoder 挂靠三例真跑成立。sang
2026-12-21 14:21 批准 P1 方案按 P1a→P1d 开工。P1a 是地基阶段：把 P0
spike 骨架生产化为宿主桥接层，事件流形状（type 表 + seq 语义）定版后
P1b 审批事件与 P1d 前端映射层才能定型。

P0 三条实测约束必须消化：① Codex 0.179 不转发 MCP progress，宿主
3.5s 心跳是必需件；② Qoder commentary 需宿主侧桥接进 PG 事件流；
③ 工具结果解析须契约测试 + 防循环护栏（冒烟事故多耗 15.3181 credits）。

## What Changes

- codex-kernel（新能力）：CodexSupervisor 进程池（每用户 CODEX_HOME
  剥离集渲染、懒启动、健康探针、空闲回收、冷启串行化+owner 预热、
  pin 0.179.0）、stdio JSON-RPC 客户端、事件映射器（通知→
  agent_run_events、seq 宿主单调分配、未知 type 透传、断线补齐
  gap_recovered/interrupted）、宿主 3.5s 心跳、Qoder commentary
  桥接（delegate_* 五 type）、工具结果解析单点 + 契约测试、审批桥
  骨架（elicitation→agent_approvals、command/fileChange/permissions
  默认 decline、超时 decline、防重放）、engine 开关（默认 model_loop）。
- 本地 Responses 路由层（确定性薄层占位 Codex provider 位：意图路由→
  update_plan 拆解→delegate_qoder 调度→核对证据收尾；不冒充模型推理，
  Responses provider direct 接受度未验、等 key）。
- MCP 最小集：selection server（P0 五个选品只读工具真实实现）+
  delegate server（delegate_qoder 包装 qoder_sdk_runner +
  ModelToolBridge，委托目录与白名单同源生成），Streamable HTTP 挂进
  FastAPI，required=true；证据硬门 provenance 三字段在 server 内执行。
- 新路由 /api/codex/*（发问/steer/interrupt/审批决定/指标），挂既有鉴权。
- 旧 model_loop 代码路径零语义改动，只加 engine 分发点；默认引擎仍
  model_loop，codex 仅显式开关开启。

## Impact

- 后端：新增 backend/app/codex_kernel/、backend/app/mcp_servers/、
  backend/app/codex_kernel_router.py；main.py 只加注册行；
  agent_coordinator 只加 engine 分发点。
- 依赖：@openai/codex@0.179.0 精确 pin（~/workspace/tools/codex-0.179.0）；
  官方 MCP Python SDK FastMCP（既有依赖）。
- 验收：三例真跑（首内容≤2s 热进程/最大静默≤6s/思考双通道/终态与
  P0 一致/credits 入账）、工具集断言 PASS、故障注入终态必达、双写
  校验、真实 PG 全量绿、契约测试入套件。
