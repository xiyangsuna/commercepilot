# Tasks

## 批 4 · 实时合一 + codex-workbench 删除并入 Lab + 巨型文件拆分 + D4/D11

- [x] live/ 新增分析频道：subscribeAnalysisEvents 实现迁入 live/client.ts，api.ts 改再导出，AnalysisStudio 零改动
- [x] live/ 新增原始 Run 事件频道 subscribeRawRunEvents（seq 去重/续传/reset 校准/退避/终态关流/forceReconnect）
- [x] codex-workbench 实现迁入 components/lab/（event-stream 拆为 live 原始频道 + lab/replay-player.ts + lab/pg-event.ts；api-client 建 Run 改 engine:'model_loop' 定版、线程过滤纳入 model_loop+历史 codex）
- [x] frontend/src/codex-workbench/ 整目录删除；AdminApp Lab 与 App 运营端路由改渲染 Lab 实现；artifact-presenter 随 Lab 迁入 components/lab/ 并同步测试 import
- [x] D4：backend/app/sse.py 端点与辅助函数迁入 backend/app/live_router.py，sse.py 删除，main.py 与 3 个测试文件 import 随迁（断言不变）
- [x] 巨型文件拆分：AssistantChat 2484→508（+assistantChatModel.ts 458 + AssistantChatParts.tsx 1555 + assistantChatContext.ts）/ AnalysisStudio 1592→1229（+analysisStudioModel.ts 249 + AnalysisStudioParts.tsx 131）/ AgentPlatform 1775→57（+Parts 1725）/ AdminPages 1317→120（+Parts 1224）/ AgentGovernance 1079→52（+Parts 1037）
- [x] grep 机检：event-stream.ts 不存在且无 import；EventSource 创建点只在 live/client.ts（4 处，均为 live/ 通道）；codex-workbench import 引用为 0（仅注释提及旧名与路由键名保留）
- [x] 门禁：npm run build + tsc 零错误；test:login-errors 3/3；test:artifact-presenter 4/4；oxlint 0 errors / 227 warnings（= 基线）；后端 test_sse+test_sse_dynamic+test_routers_b+test_agent_runs_core 48 passed
- [x] 运行时逐项点测（8790 实例，QODER_CLI_PATH 口径重启）：见验证实测
- [ ] 直推远端 main（快照推送口径），推后读回 head 与关键文件；展示页线上验证

## 验证实测（2026-12-30 夜）

- 前端：npm run build 通过（tsc 零错误）；test:login-errors 3/3；test:artifact-presenter 4/4；oxlint 0 errors / 227 warnings（拆分中途曾涨至 233，按 3b 经验把上下文与纯函数移出 .tsx 后回到基线）。
- 后端（CP_ENV_FILE=/tmp/empty.env，.venv pytest）：test_sse.py + test_sse_dynamic.py + test_routers_b.py + test_agent_runs_core.py 合计 48 passed（断言逐字不变，仅 import 改指 live_router）。
- grep 机检：EventSource 创建点收敛前 3 文件（live/client.ts、api.ts、codex-workbench/event-stream.ts）→ 收敛后仅 live/client.ts 1 文件；codex-workbench/ 目录不存在。
- 运行时点测（Playwright 真点，截图 ~/workspace/commercepilot-preview/b4-*.png）：运营端登录+工作台首页 PASS；选品/Listing/客服/热点/复盘五工坊路由逐个 PASS（真实数据加载、无 pageerror）；审批中心、闭环中心导航真点 PASS；分析页 PASS；管理端 Agent 平台（含拆分后的 AgentGovernance 运行治理 Tab）、管理概览 PASS、无 pageerror。
- LLM 真跑：llm/status enabled=true / provider=qoder / model=Auto；问 Agent 抽屉真发一条（trigger_source=ask_agent、engine=model_loop），Run run_718be85c3e… 子运行实时推进，父 Run 终态 completed（result_quality=partial，诚实口径）；管理端 Lab 中该 Run 线程居首、全部步骤显示已完成，Lab 实时通道（live/ 原始频道）到达验证通过。
- 未验/说明：Lab 内新建 Run 的 codex 引擎旧路径已按定版改为 model_loop（本机 codex 二进制缺失为既有环境缺口，与本批无关）；断线续传为 live/ 既有机制（subscribeRun 的 after_seq/Last-Event-ID + 原始频道的 seq 去重/reset 校准），本批以契约测试（test_agent_runs_core）+ 代码等价迁移兜底，未做断网手测。
