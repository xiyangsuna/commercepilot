# 2026-12-31-batch7-kernel-convergence · 批 7 内核收敛提案

> **草案 · 待批 4–6 落地后复核定稿**
> 性质：前置审计 + 提案草案。本文件只基于只读代码审计撰写，未改任何代码、未跑测试、未动 git 状态。审计基准：本地克隆 `commercepilot-refactor-audit/repo`，远端 main head `98258224`（批 3b）口径由任务交接给出，本轨未重验远端。
> 定稿依据：`kernel-workflow-design.md` §1.6 定稿与差异清单（批 7 的 9 条：D2/D3/D5/D6/D7/D8/D9/D14/D15）、§1.6 架构裁定四条、`refactor-analysis.md`（该文件批次表只到批 6，批 7 行不在其中——批 7 的定义以 kernel-workflow-design §三计数为准：新批 7 共 9 条，排批 6 之后）、`ecom-agent-products-research.md` 第三部分（借鉴 3 流程级仿真、借鉴 16 工具层强制 gates、同异点「工具层强制护栏」「流程级仿真测试」两条）。
> 已定版不推翻（本提案不重验、不改口径）：model_loop 的 Qoder 传输 = gateway/CLI（`call_qoder_cli`）、默认模型 Auto；客服草稿执行器 `backend/app/agents/llm_support.py`；触发源登记 D10 已落地；D13 客服 interrupt 契约位 `backend/app/agents/support_interrupt.py` 已落地（`auto_send=False`）。

## Why

内核定稿一句话：「一个 Run 真源、一张事件表、一套 checkpoint、一本成本账、一套取消语义」；编排真源 = LangGraph，五条核心链手工编排为状态图；LangChain 只做抽象层；codex_kernel / Qoder CLI agent / LoopEngine 降为执行器插件、只经统一 Run/事件/预算契约接非核心任务。审计证实（见下）：五项「双轨」全部真实存在且各有独立读写方，不是文档臆测——双运行记录、双 checkpoint、双成本账（实际为三处以上记账点）、双取消实现、审批三处记录。批 7 的工作就是把这五项双轨逐项收敛，并完成 D15 真源化、D8 护栏下沉、D14 仿真评测门。

---

## 一、现状审计结论（逐项带文件级证据）

### A1 · 双运行记录：loop_runs 与 agent_runs（对应 D2）

| 维度 | loop_runs（LoopEngine 自有） | agent_runs（统一 Run） |
|---|---|---|
| 表定义 | `backend/app/agents/loop_engine.py:2308 ensure_loop_schema()`：`loop_runs(id, task_kind, question, status, mode, stop_reason, steps, max_steps, cost_cny, cost_cap_cny, rounds_json, evidence_json, conclusion_json, gate_json, error, created_at, finished_at)` | `backend/app/agent_run_store.py:126 _RUN_COLUMNS` + `:164 _create_schema()`：主表 `runs(run_id, task_id, parent_run_id, attempt_id, thread_id, turn_index, version, plan_version, plan_json, run_status, result_quality, approval_status, execution_status, stop_reason, owner_id, config_snapshot_json, budget_json, budget_used_json, lease_owner, lease_expires_at, fencing_token, heartbeat_at, cancel_requested, pause_requested, last_event_seq, create_idem_key, …)`，配套 `tc_tasks / agent_run_events / agent_outbox / tool_executions / agent_approvals / agent_checkpoints / agent_messages / agent_evidence / agent_threads` 等 |
| 写入方 | `loop_engine.py`：`_create_run_row()`（INSERT）、`_loop_write()`（UPDATE）、`_persist_rounds()`（逐轮写 rounds/evidence/cost）、`_execute()`（终态写 conclusion/gate）；入口 `run_loop_task() / run_loop_custom() / start_loop_task()` | `agent_run_store.py:create_task_run()`（同事务写 tc_tasks+runs+outbox+`run.queued` 事件）、`transition() / set_plan() / create_retry_run() / new_attempt()`；执行方 `agent_supervisor.py`、`agent_coordinator.py` |
| 读取方（API） | `backend/app/agents/loop_router.py`：`GET /api/loop/runs`、`GET /api/loop/runs/{run_id}`、`GET /api/loop/runs/{run_id}/replay`，`POST /api/loop/{analysis,hotspot,support}/start`；另 `agents/chain_health.py:list_loop_runs(limit=1)`、`live_router.py:list_loop_runs(limit=5)`、`services/task_center.py:run_loop_task/run_loop_custom` 直调 | `backend/app/agent_runs_router.py`：`POST /api/agent/tasks`、`GET /api/agent/runs*`、SSE 事件流、plan/confirm、commands、approvals decision；`codex_kernel_router.py` 另一建 Run 入口 |
| 读取方（前端） | `frontend/src/components/AnalysisStudio.tsx` 经 `loopFetch` 调 `/api/loop/analysis/start` 与 `/api/loop/runs/{id}` 轮询；`frontend/src/components/LoopRoundsView.tsx` 消费 loop 结论形态 | `frontend/src/api.ts`：`agentPost('/api/agent/tasks')`、`GET /api/agent/runs/{id}` 等（normalizeRunSnapshot 一套） |
| 重叠字段 | status / stop_reason / steps / cost（loop: `cost_cny/cost_cap_cny`；runs: `budget_json/budget_used_json` 的 credits 口径）/ evidence（loop: `evidence_json` 内嵌；runs: `agent_evidence` 表）/ conclusion（loop: `conclusion_json/gate_json`；runs: artifact + conclusion 事件） | 同左 |
| 差异 | loop_runs 无 owner_id、无版本/租约/fencing、无事件 seq、无审批关联；状态词自有（running/failed + stop_reason 枚举）；与统一 Run 仅靠弱回挂：`run_loop_task()` docstring 与代码——payload 带 `root_run_id` 时写进 `state.payload`，结论经 `conclusion.root_run_id` 回溯（`loop_engine.py:2392` 附近），**loop_runs 表本身无 root_run_id 列** | runs 有完整状态机（queued/planning/running/waiting_input/waiting_approval/pausing/paused/cancelling/终态集，`agent_dto.py:RunStatus/RUN_TRANSITIONS`）、Attempt/Outbox/租约 |

**结论**：双记录属实且回挂是 payload 级弱关联，不是外键。D2「loop_runs 降为统一 Run 下节点级明细」需要先补结构化关联列/映射，不能只改读法。

### A2 · 双 checkpoint：内核 checkpoint 与 LangGraph checkpointer（对应 D3）

- 内核语义层：`backend/app/agent_checkpoint.py`——`CHECKPOINT_KINDS = {plan_confirmed, tool_before, tool_after, replan, waiting_input, waiting_approval, result_verified, step_done}`（8 种封闭）；`save_run_checkpoint() / restore_point() / restore_diagnostics() / completed_steps() / should_skip_step() / mark_step_completed() / carry_commit_steps()`；`_summarize_outputs()` 对 step_outputs 做 >500 字符截断；兼容 supervisor 双键（completed_step_ids/completed_steps、step_outputs/step_cache）。持久化经 `agent_run_store.py:save_checkpoint()/load_checkpoint()` 落 `agent_checkpoints(id, run_id, kind, payload_json, created_at)`。
- 图内 checkpointer：`backend/app/agents/graph.py:_make_checkpointer()` 与 `backend/app/agents/pipeline_graph.py:_make_checkpointer()` 各一份同构实现——PG 模式 `langgraph.checkpoint.postgres.PostgresSaver`、否则 `langgraph.checkpoint.sqlite.SqliteSaver`（文件走 `config.checkpoint_path()`）；`build_graph(checkpointer=…)` / `build_pipeline_graph(checkpointer=…)` 编译时注入；恢复凭 `config={"configurable": {"thread_id": …}}` + `langgraph.types.interrupt/Command(resume=…)`。`analysis_graph.py` 只见 StateGraph 构建，**未定位到**其独立 checkpointer 注入（与 graph/pipeline 两图口径不一致，定稿前需复核）。
- 租约恢复是第三条恢复路径（不算 checkpoint，但同属"怎么恢复"）：`agent_run_store.py:acquire_lease(ttl_s=120)/heartbeat()/release_lease()` + fencing_token，`agent_coordinator.py` / `agent_watchdog.py` 扫 stale 租约重派。

**结论**：双恢复凭据属实——同一"客服/选品"类流程，图内暂停靠 thread_id + LangGraph 快照续跑，图外 Supervisor 靠 agent_checkpoints + restore_point 续跑，两套凭据互不感知。D3 口径不变：图内 checkpointer 只供图内续跑，产品级恢复入口只认内核 checkpoint。

### A3 · 双成本账（实际为多记账点）（对应 D5）

- 账本 1 · store 预算（缰绳）：`agent_run_store.py:_budget_state()/get_budget()/reserve_budget()/settle_budget()`——预算存 `runs.budget_json`（max_credits/max_steps/max_tool_calls），用量存 `runs.budget_used_json`（credits/steps/tool_calls 各 reserved+used）；reserve/settle 同事务发 `budget.updated` 事件（payload action=reserve/settle）。调用方：`agent_supervisor.py`（多处 reserve/settle）、`agent_delegation.py:reserve_budget/settle_budget`（父子 run 双结算）、`codex_kernel/supervisor.py:_finalize→store.settle_budget`、`agents/loop_engine.py` 经 hooks 调 store reserve/settle（loop hooks 路径）。
- 账本 2 · codex 成本账：`backend/app/codex_kernel/cost_ledger.py`——`codex_cost_ledger(run_id PK, task_id, owner_id, engine='codex', credits, delegate_calls, tokens_input/output/reasoning/total, token_events, evidence_count, budget_credits, budget_tokens, budget_tripped, budget_trip_kind, result_quality, terminal_state, …)` + `codex_budget_config(key,value)`；`record_run_cost()`（credits/delegate_calls 单调不减 upsert）、`run_cost()`、`compare_runs()`（与 Harness 侧 store 结算对照）；预算上限解析 env（`CP_CODEX_BUDGET_CREDITS/CP_CODEX_BUDGET_TOKENS`）> PG 配置 > 默认 60 credits / 2,000,000 tokens，与 store 的 per-run budget 是**两套上限来源**。写入方：`codex_kernel/supervisor.py:_finalize/_record_terminal → cost_ledger.record_run_cost`。
- 视图 · v_run_cost（已存在的半步合一）：`backend/app/codex_kernel/observability_adapter.py:_VIEW_SQL / ensure_e1_schema()`——`CREATE VIEW v_run_cost` 以 `runs` 为主表，LEFT JOIN `codex_run_map`（engine）、`codex_cost_ledger`（credits 优先）、`trace_events` 聚合 cost_usd、`agent_evidence` 计数；credits_source 三态标注（codex_cost_ledger / harness_budget_settle / no_cost_record）。**注意**：视图 SQL 用 `json_extract`（SQLite 方言），PG 口径靠适配层，批 7 改视图须补 PG 回归。
- 账本 3 · loop 侧 CNY 口径：`loop_engine.py:LoopConfig.cost_cap()`（max_cost_cny，缺省取 llm_config）、`LoopState.cost_cny`、`loop_runs.cost_cny/cost_cap_cny`；缰绳在循环内以 stop_reason=cost_cap 停，与 store credits 缰绳并行触发（同一 loop run 可能同时被两套缰绳记账）。
- 账本 4 · LLM 用量台账：`backend/app/agents/llm_client.py:record_usage()/cost_ledger()`（注意与 codex_kernel/cost_ledger.py **同名不同物**）——以 `llm_usage` trace_events 聚合 tokens_in/out、cost_usd。
- 展示侧再聚合：`backend/app/agent_budget_panel.py` 按 engine 分桶汇总（Qoder 标「token 不可得、以 credits 计量」），说明消费端已经在为多账买单。

**结论**：不是"双账"是"两本账 + 一视图 + 两套旁路口径（CNY、USD trace）"。重复记账点至少三处：①同一 codex run 在 store settle credits 又在 codex_cost_ledger record credits，v_run_cost 靠 COALESCE 优先级消歧；②loop run 的 cost_cny 与 store credits 双写；③trace_events 的 cost_usd 与前两者无换算关系。D5 合一账必须先定"唯一写入点 + 口径换算/并列列"再动表。

### A4 · 双取消语义（对应 D6）

- 实现 1 · store 标志位 + 状态机（控制面）：`agent_run_store.py:set_cancel_requested()/is_cancel_requested()/set_pause_requested()/is_pause_requested()`（runs.cancel_requested/pause_requested 列）；`backend/app/agent_controls.py:cancel_run()`——置标志 → 调令牌树 → transition 到 cancelling → 无在途租约则 `finalize_cancel()`（在途写记 unknown、释放租约、迁移 cancelled、发 run.cancelled）；`pause_run()/resume_run()` 同文件。执行侧轮询点：`agent_supervisor.py:_CancelRequested`、loop hooks `_control_stop()`（`loop_engine.py:1494` 附近，轮次边界查 is_cancel_requested/is_pause_requested → stop_reason=cancelled/paused）。
- 实现 2 · CancelToken 树（进程内）：`backend/app/agent_cancel.py`——`CancelToken`（run→step→tool/LLM 子令牌、回调、父取消传播）、`register_run()/get_run_token()/ensure_run_token()/cancel_run()/unregister_run()` 进程内注册表；`register_run` 时挂 on_cancel 钩子调 `agents/model_providers.py:cancel_qoder(run_id)`。纯内存：进程重启即失，靠 store 标志位兜底——这正是定稿"令牌树为语义真源、标志位降为持久化镜像"需要倒置现行主从的证据（现行实际是双写双查）。
- 实现 3 · 子进程/客户端句柄：`agents/model_providers.py:cancel_qoder(run_id)`（run_id→在途 Popen 注册表，terminate→3s→kill；`call_qoder_cli(..., run_id=…)` 执行中被终止抛 `QoderCancelledError`）；`agents/llm_client.py:LLMClient.chat(run_id=…)` 登记取消归属、QoderCancelledError 映射 `LLMCancelled`（不 fallback、不重试）。loop 侧**没有**取消端点：loop_router 无 cancel 路由，loop 只能靠缰绳自然停或借道统一 Run 的 hooks 标志（仅当 loop 经 supervisor hooks 运行时）——独立 `/api/loop/*` 直跑的 loop 未定位到停止机制，**记为未定位到**（loop 侧停止机制缺位本身即 D6 的一部分）。

**结论**：统一 Run 侧已是"标志+令牌"双写（agent_controls 同时调两者），但语义真源未定、loop 直跑路径不在覆盖内。D6 收敛 = 定令牌树为语义真源、标志为镜像、loop 直跑补同一取消入口。

### A5 · 执行器接入现状：codex_kernel 与 Qoder agent（对应裁定 3 / 插件化）

- codex_kernel 接入点（已部分走统一 Run）：`backend/app/codex_kernel/supervisor.py:CodexSupervisor.execute_run(run_id)` 以统一 run_id 执行，内部用 `agent_events.emit` 发事件（host_heartbeat / budget_tripped / critic_* / conclusion.emitted / approval_requested 等）、`store.settle_budget` 结算、`cost_ledger.record_run_cost` 记 codex 账（即 A3 的双写点）、`_budget_interrupt` 做预算硬停；`codex_kernel/event_mapper.py:EventMapper/RunEventState` 把 RPC 通知映射为 Run 事件；`codex_kernel/engine_switch.py:codex_run_map / resolve_engine / default_engine`（默认 engine 口径 env `CP_DEFAULT_ENGINE`，缺省 codex）做双引擎登记；`codex_kernel/approval_mode.py + approval_bridge.py` 做 per-run 审批模式登记与自动批准。入口：`agent_coordinator.py` 按 engine_switch 分发、`codex_kernel_router.py`（/api/codex/*）、`responses_router.py`（Responses 兼容层，执行经 delegate 挂靠 Qoder）。**差距**：它有自己的 supervisor 循环、自己的预算中断、自己的成本账与审批模式表——是"经同一 Run 表接入的第二内核"，不是"经统一契约接入的插件"。
- Qoder agent 在 model_loop 之外的调用面：①`agents/model_router.py:QoderSdkAdapter → agents/qoder_sdk_runner.py:run_model_session`（SDK 长会话 + `agents/mcp_tool_bridge.py` 工具桥），被 `agent_supervisor.py` 多处直调（model-driven harness 主路径之一）；②`mcp_servers/delegate_server.py:delegate_qoder → qoder_sdk_runner.run_model_session`（MCP 委托通道，codex_kernel 经此挂靠）；③`agents/llm_client.py → model_providers.call_qoder_cli`（model_loop 定版传输，不在本项范围）；④`codex_kernel/responses_router.py / commentary_bridge.py` 经 delegate sink 消费 Qoder 流；⑤`backend/app/eval/runner.py` 的 Qoder 臂（评测用途）。即 Qoder SDK agent 至少有 supervisor 直调与 MCP delegate 两条**绕过 codex_kernel 插件口径**的接入路径，且各自的预算/事件回写口径不一（sdk_runner 经 sink 回事件、supervisor 直调段自理）。

**结论**：插件化不是从零接入，而是"收口"：统一插件契约（建 Run/子运行 → 事件只经 agent_events → 预算只经 store reserve/settle → 成本只写合一账）后，codex_kernel 的 supervisor 循环与 Qoder 的两条直调路径都要改走该契约或登记为契约内的执行器实现。

### A6 · LangGraph / LangChain 依赖与五链编排现状（对应 D15）

- 依赖清单（只读 `backend/requirements.txt`，仓库无 backend/pyproject.toml）：有 `langgraph`、`langgraph-checkpoint-sqlite`、`langgraph-checkpoint-postgres>=2.0`、`openai-agents`、`litellm==1.113.4`、`qoder-agent-sdk==1.0.20`；**没有 `langchain` 本体包**（grep backend/app 仅在注释/自更新评分表里出现 "langchain-ai/langgraph" 字样，无 `import langchain`）。即裁定 2 的"LangChain 只做抽象层"目前连抽象层依赖都未引入——现状是直接用 LangGraph + 各厂商 SDK + litellm。批 7 若引 langchain 本体属新依赖，须单独提案与维护者确认；不引则须在提案中明示"抽象层以现有 litellm/model_router 承担、LangChain 组件按需再议"（本草案倾向后者，见 D15 方案）。
- 现有三图：`agents/graph.py`（TeamState 团队图，节点含审批 interrupt）、`agents/analysis_graph.py`（AnalysisState：plan→gather→analyze→critic）、`agents/pipeline_graph.py`（PipelineState：selection→gate_selection→sourcing→profit→listing→gate_listing→launch→gate_launch，三 interrupt 门 GATES={selection_go, listing_final, launch_plan}）。
- 五链编排落点（逐链实测）：
  - 选品：三路并存——Supervisor 规则/LLM 计划（`agent_supervisor.py:_rule_plan/build_plan`，plan.steps + validate_plan 校验）→ `agent_loops.py:run_selection_research/execute_selection_commit`；pipeline_graph 的 selection_stage（调 `services/selection.analyze`）；LoopEngine task_kind=analysis 的深研。
  - Listing：`agents/listing.py:generate_listing + agents/listing_router.py`（/api/listing/materials*，非 Run 编排）；pipeline_graph 的 listing_stage；审批后 writer 在 `agent_approvals.py`（deliver_listing_draft 一类）。
  - 客服：LoopEngine task_kind=support（`loop_engine.py:build_support_tools/_conclude_support`，调 `services/support.generate_draft`）；agent_loops 闭环 A（异常巡检→工单）；Supervisor 的 support 步。草稿执行器 llm_support 为定版，不动。
  - 热点：`automation.py:_hotspot_scan`（定时，默认 6h）→ `services/hotspots` 打分 → `services/reports` 成报（非 Run 编排）；LoopEngine task_kind=hotspot 承接深研解读。
  - 复盘：`services/review.py`（review_report/profit_attribution/support_weekly/record_prediction）+ `real_store_loop.py` 回填/退出检查——确定性服务直调，**未定位到**其 Run/图编排入口（复盘链是五链中编排最"散"的一条，图化时需从服务层新建骨架）。
- Supervisor 本体：`agent_supervisor.py` 的 Plan/PlanStep（step_id/agent_role/side_effect/budget_allocation/depends_on）、`validate_plan`（授权交集/审批门/预算三校验）、step 子运行委派、checkpoint 恢复（_load_checkpoint 一类）——是当前事实上的核心编排真源，与三图、LoopEngine 三路并存，边界靠 AGENTS.md 人工纪律。

**结论**：D15 不是"从零上 LangGraph"，是"三图扩到五链 + Supervisor 编排职责并入图内节点 + 其余两路降级"。工作量大头在客服/热点/复盘三链的图化与 Supervisor 计划/校验能力的节点化迁移。

### A7 · D8 护栏现状：调用层分布与"下沉工具执行器"的差距

- 生成后护栏（内容层，已较齐）：`backend/app/agents/guardrails.py`——`check_draft`（超政策承诺/敏感词/编造订单号 ORDER_RE）、`apply_guardrail`（命中→降级规则稿）、`validate_claims`（断言无有效 evidence 引用→标推测降级）、`check_selection_conclusion`（go 无证据→trip）、`build_sdk_output_guardrail`（openai-agents output_guardrail 适配）。调用方遍布生成路径：`services/support.py`（多处 generate 后 apply_guardrail）、`agents/nodes.py`、`agents/runtime.py:LLMExecutor`、`agents/loop_engine.py`（support/analysis 结论前 validate_claims）、`agents/analysis_chain.py`、`main.py` 客服草稿路径、`agents/listing.py:apply_listing_guardrails`（敏感词/品牌词，生成后质检）。
- 发布前/审批层：审批门本身（approvals + writers，见 A8 的 D7）与 `codex_kernel/moat.py`（Critic 门：validate_claims + check_draft 打回）、`codex_kernel/responses_router.py:_emit_guardrail` / `commentary_bridge.py:DelegateSink.guardrail`（delegate 侧护栏命中只落 `delegate_guardrail_tripped` 事件留痕）。
- 工具执行器层（定稿要求下沉到的层）：`backend/app/tools_robust.py:execute_tool/execute_tool_async` 已有执行器内强制点——ToolSpec（side_effect read/draft/commit、`approval_required`、idempotency_policy、permission_scope、capability/result_provenance 元数据）+ 执行管线（schema 校验 → permission_scope/授权交集 → budget_check 回调 → 审批检查（approval_required 且 approved 非 True 拒绝；commit 且 approved=False 拒绝）→ tool_executions 原子 claim → commit 不重试/超时 unknown）。**但**：①fencing 未在 execute_tool 内校验（fencing 在 store.transition/lease 层，工具执行不带 fencing_token 校验）；②provenance 只是 ToolSpec 的声明字段与 MCP 层包装（`mcp_servers/base.py` 给结果附 provenance{source,data_time,hash}），execute_tool 不强制校验结果 provenance；③caps（能力上限/预算）靠调用方传 budget_check 回调，不传即不查；④三条运行路径（Supervisor 经 tools_robust、LoopEngine 自有 LoopTool 集、MCP/delegate 路径）中只有第一条完整经过 execute_tool——LoopTool（`loop_engine.py:LoopTool/build_*_tools`）是另一套工具定义，MCP 工具经 `mcp_servers/registry.py` 的 approval_mode 口径（commit→prompt），与 ToolSpec.approval_required 是**两套审批声明**（另加 codex_kernel/approval_mode 的 per-run 模式，共三处声明点）。

**结论**：与成品出处（commerce-agents 把 fencing/provenance/caps 写进工具调用执行器、三条运行路径同效；ecom 研究借鉴 16 / 同异点「工具层强制护栏」）的差距 precisely 在：强制点存在但只覆盖一条路径、且 fencing/provenance/caps 三项未在执行器内闭环。D8 = 声明收敛到 ToolSpec 单一 `needs_approval` 语义字段（与现有 approval_required 的关系在定稿时二选一写死）+ 三项强制下沉 execute_tool + 三路径同效。

### A8 · D7 审批记录与 D9 追问上限现状

- D7：审批决策记录三处——①`agent_approvals.py` + `agent_run_store.agent_approvals` 表（草稿类 commit 动作的主记录，含资源版本比对/过期/改稿 edit_action/批准后 writer 执行）；②plan 确认：`agent_runs_router.py` 的 confirm_plan 动作 + `set_plan` 的 requires_confirmation 门控 + checkpoint kind=plan_confirmed，决策不落 approvals 表；③waiting_input 答复：`agent_runs_router.py` send_message → `agent_run_store.add_message` 落 `agent_messages`，不落 approvals 表。另有 codex_kernel/approval_mode 的 per-run 模式登记（第四处"审批相关"状态）。
- D9：waiting_input 超时由 `agent_watchdog.py` 处理（澄清超时 → supervisor 按明示默认假设推进；`agent_supervisor.py` 有 waiting_input 历史运行的自动填充推进函数）；**未定位到**任何"追问次数"计数/上限实现（grep waiting_input 全量无 counter 字段）——现状是纯时间超时口径，无 K4 的 3 次上限。

### A9 · D14 仿真评测现状

- 现有评测资产：`backend/app/eval/`——`runner.py`（黄金集执行：golden_{analysis,hotspot,retrieval,selection,support}.jsonl + gold_gold.jsonl 人工 Gold、rule/llm 双执行器、rule_judge/trace_judge/llm_judge、candidates 生成 `generate_candidates→backend/eval/candidates.jsonl` 候选队列、release_check）；`gate.py:run_gate`（E3 回归门：确定性全跑对比 baseline.json 容差 + codex24 录制回放 + DeepEval 轨迹指标三段，零 credits）；`chain_eval.py/chain_golden.py`（选品链黄金用例与混淆/校准统计——最接近"链级"评测，但只覆盖选品分析一段）；`nightly.py`（每晚抽样真跑，预算 credits 口径）；`deepeval_adapter.py`（轨迹指标：工具正确性/计划遵循/白名单）；`ab.py / rag_ab.py` 等专项。
- 与"流程级仿真评测门"（Fin Simulations 出处，借鉴 3：上线前仿真跑全流程路径、覆盖审批批/改/拒分支、改版一键回归）的差距：①现有用例是"单题输入→输出判分"，没有一条用例能驱动完整 Run 走完 触发→生成→审批（批/改/拒三分支）→发布→回填 的状态机；②审批分支、失败回落分支无仿真替身（mock writer/mock 审批人）机制——`task_center_router.py` 有 `/api/taskcenter/im/simulate` 端点，但那是 IM 模拟入口，**未定位到**其与五链流程仿真的关系，按无关处理；③gate.py 的门禁对象是"代码变更回归"，不是"链骨架/节点改版上线门"，两者触发点与判红口径未打通。

**结论**：D14 不需要新评测框架，需要在现有 runner/gate 之上补一层"流程仿真用例集 + 仿真运行器（真状态机 + 假外部）"，并把通过与否接进链改版的上线门。

---

## 二、9 条 D 项收敛方案

> 每条格式：目标态 / 改动文件清单（预期，定稿复核时以批 4–6 落地后的实际文件为准）/ 迁移与兼容 / 风险与回滚。

### D15 · LangGraph 编排真源化（先行，其余各条随之）

- 目标态：五链骨架各一张 LangGraph StateGraph（节点表 = kernel-workflow-design §2.3 五表），节点类型四分（确定性服务/模型生成/人工门 interrupt/写动作 writer）；Supervisor 的 build_plan/validate_plan 能力并入图内"规划节点 + 前置校验服务"，Supervisor 不再独立持有链骨架；失败回落按节点 RetryPolicy 等价声明 + 三档回落（重试→partial 降级→转人工）写进节点表。
- 改动文件（预期）：`backend/app/agents/graph.py`、`analysis_graph.py`、`pipeline_graph.py`（三图扩/改）、新增预期 `agents/support_graph.py`、`agents/hotspot_graph.py`、`agents/review_graph.py`（命名定稿时定）、`agent_supervisor.py`（编排职责迁出，保留执行/校验服务函数）、`agent_coordinator.py`（派发改走图入口）、`agents/loop_engine.py`（降为图内循环实现，见 D2）。
- LangChain 口径：本草案**不引 langchain 本体**（现状无此依赖，litellm + `agents/model_router.py` 已承担 provider 适配，tools_registry 已承担 tool 定义）；若定稿复核时认为需要 LangChain 组件，只许以"模型/provider 适配与 tool 定义"名义单独提案，不许带入 AgentExecutor 类流程黑盒（其同名自有类 `agents/runtime.py:AgentExecutor` 是本仓自研执行器抽象，与 LangChain 无关，命名冲突在定稿时登记说明）。
- 迁移/兼容：逐链迁移、一链一开关（engine_switch 式登记或 config 开关），旧路径保留至该链仿真门（D14）通过后才下线；Run/事件/审批对外契约不变（spec.md），前端无感。
- 风险与回滚：最大风险是 Supervisor 计划语义（plan diff、重规划、thinking 登记）在图化时丢失——每链迁移前先用现有测试 + D14 仿真用例锁定行为；回滚 = 切回旧编排开关，图代码保留不删（一个版本周期）。

### D2 · LoopEngine 运行记录收敛

- 目标态：run 级记录只剩 `runs`；loop_runs 降为节点级明细——loop 每轮 rounds/evidence/conclusion 以结构化关联（root_run_id 列化）挂到统一 Run 下，LoopEngine 本体成为图内开放步骤的循环实现与非核心任务执行器（经插件契约，见执行器插件化节）。
- 改动文件（预期）：`agents/loop_engine.py`（ensure_loop_schema 加 root_run_id 列或改写 agent_run_events/明细表，二选一定稿时定；run_loop_task 强制要求/创建统一 Run）、`agents/loop_router.py`（/api/loop/runs* 改为统一 Run 视图的兼容转发或下线公告）、`services/task_center.py`、`live_router.py`、`agents/chain_health.py`（读取方迁移）、前端 `AnalysisStudio.tsx`/`LoopRoundsView.tsx`（改读统一 Run 口径，**待批 4 落地复核**其最终消费形态）。
- 迁移/兼容：先双写期（loop_runs 继续写、同时回写统一 Run 明细）→ 读方逐个切 → 停写 loop_runs（表保留只读一个周期再议删除）。
- 风险与回滚：replay（build_replay 依赖 trace_events + loop_runs 互校）是易漏消费方；回滚 = 读方切回 loop_runs（双写期内随时可回）。

### D3 · LangGraph 检查点降级

- 目标态：产品级恢复入口唯一 = `agent_checkpoint.restore_point`；图内 checkpointer 只在单次图执行/图内 interrupt 续跑时使用，不对外暴露 thread 级恢复 API；图暂停时必须同步落一条内核 checkpoint（kind=waiting_approval/waiting_input）作为对外恢复凭据。
- 改动文件（预期）：`agents/graph.py`、`agents/pipeline_graph.py`（及 D15 新增图）的 `_make_checkpointer` 收敛为一份共享实现（预期落 `agents/graph_common.py` 或既有共享模块，定稿时定）、图暂停/恢复桥接代码、`agent_checkpoint.py`（必要时补图暂停映射，不新增 kind）。
- 迁移/兼容：先补"图暂停→内核 checkpoint"双写，再关图外 thread 恢复入口；存量 thread 快照不迁移（未完成图运行按旧路径跑完或人工收尾，定稿时给清单口径）。
- 风险与回滚：interrupt 恢复语义（被中断节点从头重跑、副作用须幂等）与内核 checkpoint 的 step 级跳过语义不同，桥接处须逐图验证；回滚 = 恢复图外恢复入口（双写期内可回）。

### D5 · 成本双账合一

- 目标态：一本账——以 `runs` 的 budget/budget_used（reserve/settle）为缰绳与 run 级成本真源；codex_cost_ledger 的 token 分项、engine、delegate_calls、evidence_count、budget_tripped 并入同一 run 成本记录（engine 作列保留）；v_run_cost 视图改为合一账的只读投影（口径不变，数据源收敛）；loop 的 cost_cny 与 llm_client 的 cost_usd 台账作为"明细来源"只许写合一账的明细字段，不再自成一本可被单独查询的账。
- 改动文件（预期）：`agent_run_store.py`（budget 字段扩展/成本记录）、`codex_kernel/cost_ledger.py`（record_run_cost 改写合一账或降为适配层）、`codex_kernel/supervisor.py`（记账点收敛）、`codex_kernel/observability_adapter.py`（v_run_cost 视图 SQL，含 PG 方言回归）、`agent_budget_panel.py`（消费方口径）、`agents/loop_engine.py`（cost_cny 回写点）、`agents/llm_client.py`（record_usage 去向）。
- 迁移/兼容：先定字段映射表（credits/token 三分项/USD/CNY 四口径的并列列与换算规则——**不许默默换算**，Qoder token 不可得继续明示标注）；双写一周期并以 v_run_cost 对账（同 run 两账差异须为 0 或有登记原因）；历史 codex_cost_ledger 只读保留。
- 风险与回滚：计费口径是敏感面，迁移期任何对账差异先停切读、回滚读方到 v_run_cost 旧视图；不做历史数据回填改写。

### D6 · 取消双实现收敛

- 目标态：一套语义——CancelToken 树为语义真源（取消沿 run→step→tool/LLM 传播、迟到结果丢弃、在途写记 unknown）；store cancel_requested 标志降为其持久化镜像（由令牌状态变更单向写入，执行侧只读令牌语义的统一查询函数）；loop 直跑路径补同一取消入口（经统一 Run 的 commands 端点，未建统一 Run 的 loop 不许启动，与 D2 联动）。
- 改动文件（预期）：`agent_cancel.py`、`agent_controls.py`、`agent_run_store.py`（标志写入收敛）、`agent_supervisor.py`（轮询点改统一查询）、`agents/loop_engine.py`（_control_stop 改统一查询 + loop_router 补取消路由或随 D2 下线）、`agents/model_providers.py`（cancel_qoder 保持为令牌钩子实现，不再被单独直调——现行直调方 grep 收敛）。
- 迁移/兼容：先加统一查询函数（内部双查、令牌优先）→ 各执行侧逐个切换 → 标志写入收敛为镜像单写。
- 风险与回滚：取消是安全路径，切换逐点做且每点保留旧查法一个版本；回滚 = 查询函数切回双查。

### D7 · 审批记录统一

- 目标态：三粒度（批产出/批计划/补信息）共用 `agent_approvals` 一张表与一种决策记录：plan 确认与 waiting_input 答复以 action 类型入 approvals（决策人/时间/版本字段同口径）；codex_kernel/approval_mode 的 per-run 模式登记降为 approvals 的策略来源标注，不再是独立状态。
- 改动文件（预期）：`agent_run_store.py`（create_approval 扩展 action 类型）、`agent_approvals.py`、`agent_runs_router.py`（confirm_plan/send_message 改落 approvals 并保留原响应形态）、`agent_supervisor.py`（plan 门控读 approvals）、`codex_kernel/approval_mode.py`（登记口径）。
- 迁移/兼容：新记录双写（messages 保留、approvals 新增）→ 读方（审批中心/看门狗/恢复逻辑）切 approvals → messages 降为对话流水不再承载决策语义。前端审批中心呈现已在批 2 完成，本条只动后端记录口径，**呈现衔接点待批 4 落地复核**。
- 风险与回滚：waiting_input 的看门狗超时推进依赖现有记录形态，切换前先补回归用例锁定；回滚 = 读方切回双写期口径。

### D8 · 工具审批声明收敛 + 护栏强制点下沉工具执行器

- 目标态（出处：commerce-agents 工具层强制 gates，ecom 研究借鉴 16、同异点「工具层强制护栏」）：①审批声明单一字段——ToolSpec 上以一个字段（定稿时在 `approval_required` 与定稿词 `needs_approval` 间二选一并给出别名下线期）为唯一声明，MCP registry 的 approval_mode 与 supervisor 校验改为从 ToolSpec 派生，不许再自设；②强制点下沉——fencing_token 校验、provenance 强制（结果无 provenance 不许进结论/证据）、caps（预算/步数/工具数上限，不依赖调用方传回调，执行器内按 run 预算自查）三项在 `tools_robust.execute_tool` 内闭环；③三条运行路径同效——Supervisor、LangGraph 图节点、LoopEngine/插件执行器调工具一律经 execute_tool（LoopTool 集改经网关或登记为网关的等价适配）。
- 改动文件（预期）：`tools_robust.py`、`agents/tools_registry.py`、`mcp_servers/registry.py`、`mcp_servers/base.py`、`agent_supervisor.py`（校验点收敛）、`agents/loop_engine.py`（LoopTool 适配）、`codex_kernel/approval_mode.py`（声明派生）。
- 迁移/兼容：先字段对齐与派生（不改行为）→ 再逐项开强制（fencing→provenance→caps，每项独立开关与独立验收）→ 最后收编 LoopTool 路径。
- 风险与回滚：强制点误杀是主要风险（历史调用方未传 fencing/未附 provenance 会被拒）——每项强制先以"记录不拦截"模式跑一轮，统计命中后再转拦截；回滚 = 关该项开关。

### D9 · waiting_input 追问上限

- 目标态：澄清追问上限 3 次（K4）：同一 Run 的 waiting_input 往返计数落 Run/approvals 记录（与 D7 共用记录），第 3 次仍缺项 → 按缺失项降级收尾（明示假设、落 `input.gave_up` 类事件——事件名定稿时入 EVENT_CONTRACT 增补表），不许无限挂起，也不许未计数就被看门狗按超时推进。
- 改动文件（预期）：`agent_supervisor.py`（澄清发起/答复计数）、`agent_watchdog.py`（超时口径与计数口径的优先级）、`agent_run_store.py` 或 `agent_approvals.py`（计数落点，随 D7 定）。
- 迁移/兼容：存量 waiting_input 运行按旧超时口径收尾，新运行起计数。
- 风险与回滚：低；计数口径错误最多导致提前降级，回滚 = 上限配置调大等价停用。

### D14 · 流程级仿真评测门

- 目标态（出处：Fin Simulations，ecom 研究借鉴 3；Decagon/Sierra 同向）：五链各有一组流程仿真用例——用例驱动真 Run 状态机 + 假外部（mock 工具结果/模拟审批人按脚本批/改/拒/模拟 writer 只记账不真写），覆盖：正常全程、审批三分支、失败回落三档、取消中途、checkpoint 恢复续跑；链骨架/节点改版上线前必过该链仿真集 + 既有 gate.py 回归门，未过不许上线（门禁判红口径并入 release_check 一类入口，定稿时定）。
- 改动文件（预期）：`backend/app/eval/` 新增预期 `flow_sim.py` + `flow_cases/` 用例集（命名定稿时定）、`eval/gate.py` / `eval/runner.py`（接入门禁段）、`backend/eval/candidates.jsonl` 口径不变（仿真失败产出可进候选队列评审，但不自动入黄金集——守 AGENTS.md 黄金集人工同意红线）。
- 迁移/兼容：先给一条链（建议客服链，interrupt 形态已有 D13 契约位）做样板，跑通后复制其余四链；仿真环境用独立测试库，不碰业务库（守 AGENTS.md）。
- 风险与回滚：仿真替身与真实 writer 行为漂移是主要风险——仿真用例须与真实路径共用状态机与校验代码，只替换外部副作用层；门禁先以 advisory 跑一轮再转硬门。

### 执行器插件化（裁定 3 的落地节，横跨 D15/D2/D5/D6）

- 目标态：统一插件契约（spec.md §插件契约）——codex_kernel、Qoder SDK agent、LoopEngine 三者只许：经 `POST /api/agent/tasks` 建 Run/子运行接入、以子运行回写同一 Run 的事件（只经 agent_events）、预算只经 store reserve/settle、成本只写合一账、取消只认统一令牌语义；只接非核心任务（开放问答、深研、一次性摘要/改写）；核心链节点不许整包委托。
- 改动文件（预期）：`codex_kernel/supervisor.py`（自有循环改经契约或登记为契约内执行器）、`codex_kernel/engine_switch.py`（双引擎登记并入插件注册口径）、`agents/model_router.py` / `agents/qoder_sdk_runner.py`（supervisor 直调路径收口）、`mcp_servers/delegate_server.py`（delegate 通道登记为插件入口）、`agent_coordinator.py`（分发按插件注册表）。
- 迁移/兼容：先立插件注册表与契约测试（现有调用先登记后改造），再逐执行器收口；codex_kernel 本体保留（定版），砍的只是其第二套口径。
- 风险与回滚：codex 路径是现行默认引擎之一，收口期间保持 engine 开关可回退 model_loop/codex 旧分发。

---

## 三、与批 4 结果的衔接点（待批 4 落地复核）

以下结论在批 4（实时合一，前端为主）施工中，**本审计时批 4 尚未落地**，细节须等其落地后复核定稿，本草案先标位：

1. **【待批 4 落地复核】** D4 分析 SSE 退役与 live/ 单点：批 4 提案（`openspec/changes/2026-12-30-batch4-live-unification/`）已含后端 `sse.py` 迁入 `live_router.py` 与前端 live/ 合一。批 7 的事件契约（spec.md）以批 4 落地后的 live/ 为唯一前端消费口径；若批 4 实际迁移动作与其提案有出入，D2/D15 的前端消费改造点（AnalysisStudio/LoopRoundsView 改读统一 Run）须按落地代码重对。
2. **【待批 4 落地复核】** codex-workbench 前端删除、Lab 为唯一维护面后，codex_kernel 的前端事件呈现契约（event_mapper 的消费方）只剩 Lab 与问 Agent 抽屉——插件化节中 event_mapper 的去留/形态按批 4 落地后的 Lab 实现复核。
3. **【待批 4 落地复核】** D7 的审批中心呈现衔接：批 2 已完成呈现、批 4 动过其实时反馈通道；approvals 记录口径变更后的前端字段消费以批 4 落地代码为准复核。
4. **【待批 4–6 落地复核】** 批 5 的 Tailwind v4 与批 6 的 react-query 迁移不影响批 7 后端契约，但 D2 的前端读方迁移（loop 轮询 → 统一 Run 订阅）应排在批 6 之后按其落地形态实施，避免前端双轨期叠加。
5. 批 7 全部条目排批 6 之后、首样本里程碑不被阻塞（kernel 定稿既有口径），本草案不改变该顺序。
6. **【2026-12-31 核心轨实施注记】** 本轨（D2/D3/D6/D7/D9 + D15 前置校验抽取）只动后端：D2 的 loop_router 读方仅新增 root_run_id 透出，未改读口径，故不依赖第 1–4 项的前端落地形态，第 1–4 项衔接点保持待复核不销标。LangChain 口径定版（同 tasks §0）：**不引 langchain 本体包**，抽象层由现有 litellm + `agents/model_router` 承担；批 7 spec.md 已同步增补 `input.gave_up` / `loop.concluded` 事件与 D9 优先级口径。

## 四、不做什么

- 不退役 codex_kernel 本体（裁定 3 定版）；不引 AgentExecutor 类流程黑盒；不引代码执行沙箱（K9 不借鉴项）；不动 D10/D13 已落地口径与 llm_support 定版；不改 Run/SSE 对外语义（持久化 seq、断线续传、去重为红线）；不在本提案内处理平台直连、自动发送（U4）等产品线事项。

## 五、未定位到清单（审计缺口，定稿前须补查或按缺位处理）

1. 独立 `/api/loop/*` 直跑 loop 的停止/取消机制——未定位到（A4）。**【2026-12-31 核心轨定稿补查：确认缺位，销标】** loop_router 无 cancel 路由、loop_engine 仅在带 root_run_id 的 hooks 路径查 store 标志，直跑 loop 无停止机制属实。已在核心轨 D6/D2 一并补齐：直跑 loop 启动时经 `_ensure_root_run` 建/挂统一 Run（trigger_source=loop_internal），取消经统一 commands 路径（agent_controls → agent_cancel.request_cancel）在轮次边界经统一查询生效（契约测试 test_loop_direct_run_links_root_and_cancels）。
2. `analysis_graph.py` 的独立 checkpointer 注入——未定位到（A2）。**【2026-12-31 核心轨定稿补查：确认无注入，销标】** `build_analysis_graph` 原以 `g.compile()` 无参编译、无 interrupt 节点，与 graph/pipeline 两图口径不一致属实。收敛口径：该图无暂停点、不需要图内续跑凭据，缺省仍无 checkpointer；已加显式 `checkpointer` 参数，注入时只许用共享 `agents/graph_common.make_checkpointer` 构造的实例。
3. waiting_input 追问次数的任何计数实现——未定位到（A8，确认为缺位）。**【2026-12-31 核心轨：已按缺位补齐，见 D9】** 计数落 agent_approvals 的 input_reply 记录，上限 3 次配置化（CP_WAITING_INPUT_MAX_ROUNDS），第 3 次仍缺项落 `input.gave_up` 事件降级收尾；优先级定版：计数 > 超时（计数未达上限时看门狗不按超时推进；零计数存量运行按旧超时口径）。
4. 复盘链的 Run/图编排入口——未定位到（A6，按"无编排、服务直调"处理）。
5. `/api/taskcenter/im/simulate` 与五链流程仿真的关系——未定位到（A9，按无关处理）。
6. `refactor-analysis.md` 中的"批 7 行"——该文件批次表只到批 6，未定位到批 7 行；批 7 定义以 kernel-workflow-design 为准（见文首）。
