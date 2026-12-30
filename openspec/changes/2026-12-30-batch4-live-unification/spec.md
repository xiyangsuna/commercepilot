# Spec：批 4 实时合一 + codex-workbench 删除并入 Lab + 巨型文件拆分 + D4/D11

## 场景 1：实时订阅入口只剩 live/ 一套
- frontend/src 下 EventSource 创建点只出现在 frontend/src/live/client.ts。
- frontend/src/codex-workbench/event-stream.ts 不存在，全仓无 import 残留。
- api.ts 不再自建 EventSource；subscribeAnalysisEvents 经 live/ 分析频道
  实现，签名与回调口径（onEvent/onOpen/onFallback、15s 无事件降级、
  连续 3 次错误降级）不变。

## 场景 2：Run/SSE 语义不退化
- Run 事件订阅保留：持久化 seq、after_seq + Last-Event-ID 续传、
  event_id/seq 去重、seq 保序、stream.reset 后快照补齐、断线指数退避。
- Lab 原始事件频道保留：seq 去重、stream.reset 游标回退校准、终态事件
  （run.completed/failed/interrupted）后主动关流、forceReconnect 带游标重连。
- 后端三组 SSE 端点路径与帧语义不变（/api/analysis/{id}/events、
  /api/live/events、/api/analysis/chain/{run_id}/events）。

## 场景 3：codex-workbench 删除、Lab 不退化
- frontend/src/codex-workbench/ 目录不存在；全仓无 codex-workbench import。
- 管理端 Lab（route=lab）渲染 components/lab/ 的 LabWorkbench：可建 Run、
  看事件流实时推进、审批卡可决策、steer/interrupt 可用、回放模式可用。
- 运营端 codex-workbench 路由与业务模块渲染改走同一 Lab 实现。
- test:artifact-presenter 4/4（import 随迁至 components/agent/）。

## 场景 4：D4 后端迁移
- backend/app/sse.py 不存在；backend/app/live_router.py 承载原三组端点与
  全部辅助函数（collect_events/event_stream/live_snapshot/diff_snapshots/
  chain_event_stream 等），函数名与行为不变。
- 既有测试 test_sse.py / test_sse_dynamic.py / test_routers_b.py 仅改
  import 来源，断言逐字不变且全过；test_agent_runs_core.py 全过。

## 场景 5：巨型文件拆分行为等价
- AssistantChat / AnalysisStudio / AgentPlatform / AdminPages /
  AgentGovernance 五文件各自拆分（纯数据/纯函数抽 .ts、子组件抽
  Parts .tsx），页面行为、文案、请求口径不变。

## 场景 6：门禁
- npm run build 通过、tsc 零错误；test:login-errors 3/3、
  test:artifact-presenter 4/4；oxlint 0 errors / warnings ≤ 227。
- 后端相关测试全过（CP_ENV_FILE=/tmp/empty.env）。
- 运行时逐项点测：问 Agent 抽屉发一条真提问，Run 在抽屉/Lab 内实时推进
  至 completed（LLM 真跑）；本批动过的入口逐个真点可达可返回、数据真实
  加载；失败只许友好文案+空状态+重试。
