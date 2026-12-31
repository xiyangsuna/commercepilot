# D5 成本字段映射表（批 7 定版 · 2026-12-31）

> 口径总则：**并列列保存，不许默默换算**。credits（缰绳真源）/ tokens 四分项 / cost_usd / cost_cny 四套口径各存各列，互不折算；换算只许在展示层明示汇率时进行（如面板 `CP_CREDIT_CNY_RATE` 估算，缺省不估算）。run 级成本真源 = `runs.budget_json / budget_used_json` 的 reserve/settle（agent_run_store），其余均为明细来源或只读投影。

## 字段映射表

| 合一账字段 | 并列列（存储） | 来源优先级（高→低） | 写入点（现状） | 不可得口径 |
|---|---|---|---|---|
| credits | `runs.budget_used_json.credits_used`；`codex_cost_ledger.credits` | ① codex_cost_ledger.credits（codex 引擎）② store settle 的 credits_used（harness/model_loop）③ 0（无记录，credits_source=no_cost_record） | store.settle_budget（缰绳结算）；codex_kernel/supervisor `_finalize`/`_record_terminal` → cost_ledger.record_run_cost（双写点，收敛待核心轨） | 无成本记录时以 credits_source 三态明示，不冒充免费 |
| tokens_input | `codex_cost_ledger.tokens_input` | ① codex tokenUsage 事件累计（cost_ledger.token_totals，total 口径优先、last 求和兜底）② llm_usage trace 的 tokens_in（仅明细，不进 ledger 列） | cost_ledger.record_run_cost | **Qoder 路线 token 不可得**：面板/视图以标注明示（「token 为路由层数值，不计真实成本」/ budget_panel 的「Qoder token 不可得（credits 计费）」），不许以 0 冒充已计量 |
| tokens_output | `codex_cost_ledger.tokens_output` | 同 tokens_input（trace 侧为 tokens_out） | 同上 | 同上 |
| tokens_reasoning | `codex_cost_ledger.tokens_reasoning` | tokenUsage 的 reasoningTokens / outputTokensDetails.reasoningTokens | 同上 | 无 reasoning 分项的引擎记 0 并以 token_note 标注口径 |
| tokens_total | `codex_cost_ledger.tokens_total` | totalTokens；缺失时 input+output 兜底（token_totals 既有口径） | 同上 | 同上 |
| cost_usd | trace_events.cost_usd 聚合（v_run_cost 子查询） | llm_client.record_usage 落 trace_events（llm_usage 事件）的 cost_usd 为明细来源 | agents/llm_client.record_usage（D5 明细来源写入点，见其 docstring 去向注释） | 无 USD 口径的路线记 0，cost_note 标注 credits_only/来源 |
| cost_cny | loop_runs.cost_cny（loop 旁路）；llm_usage payload.cost_cny（明细） | ① loop 口径仅对 loop run 有效 ② llm payload.cost_cny | loop_engine 循环内记账；llm_client.record_usage | **v_run_cost 视图暂无 cost_cny 列**（差异登记 D5-V2），合一前不许把 CNY 折算进 credits/USD |
| engine | `codex_run_map.engine`（视图缺省 model_loop） | engine_switch 登记为准 | codex_kernel/engine_switch | 未登记者按 model_loop 呈现（视图既有口径） |
| delegate_calls | `codex_cost_ledger.delegate_calls` | codex supervisor 计数（单调不减 upsert） | cost_ledger.record_run_cost | 非 codex 引擎记 0（语义=无 delegate 调用） |
| evidence_count | `codex_cost_ledger.evidence_count`；`agent_evidence` 实时计数 | 视图口径：ledger 快照优先，agent_evidence 计数兜底（差异登记 D5-V3） | record_run_cost 入账时快照；add_evidence 实时表 | — |
| budget_tripped | `codex_cost_ledger.budget_tripped / budget_trip_kind` | ① codex 侧缰绳（moat reins）② store 预算 exhausted（get_budget 口径，视图未投影，差异登记 D5-V4） | record_run_cost；store reserve/settle | — |
| budget 上限（缰绳） | `runs.budget_json`（max_credits/max_steps/max_tool_calls） | per-run budget 为唯一判限来源（定版目标）；codex 侧 env（CP_CODEX_BUDGET_CREDITS/TOKENS）> PG 配置 > 默认 60/2,000,000 为**存量第二来源**，合一后降为合一账配置来源（收敛待核心轨，本轨不动） | store.create_task_run；cost_ledger.budget_limits | — |

## v_run_cost 视图核对（observability_adapter._VIEW_SQL，只登记不改）

| 编号 | 视图现状 | 与映射表关系 | 处置 |
|---|---|---|---|
| D5-V1 | credits = COALESCE(ledger.credits, budget_used.credits_used, 0)，credits_source 三态（codex_cost_ledger / harness_budget_settle / no_cost_record） | **一致**：与映射表 credits 优先级 ①②③ 逐项吻合 | 无 |
| D5-V2 | 视图无 cost_cny 列 | **差异**：映射表要求 cost_cny 并列列；loop cost_cny 与 llm payload.cost_cny 在视图不可见 | 登记；改视图须与 PG 方言回归一并做（json_extract 为 SQLite 方言），不在本轨 |
| D5-V3 | evidence_count = COALESCE(ledger.evidence_count, agent_evidence 计数, 0) | **差异（口径标注）**：ledger 为入账时快照，入账后新增证据会使视图值滞后于实时计数；映射表已按视图口径登记优先级 | 登记；是否改实时优先待维护者定 |
| D5-V4 | budget_tripped 只取 ledger；harness/model_loop 的 store exhausted 未投影 | **差异**：非 codex run 的熔断在视图恒 0 | 登记，同 D5-V2 一并处理 |
| D5-V5 | tokens_* 只取 ledger，非 codex run 恒 0，token_note 为全行统一文案 | **部分一致**：Qoder 不可得标注在 budget_panel 侧完整（tokens_available=False + 明示），视图侧仅靠 token_note 一句带过，0 值与「不可得」不可区分 | 登记；建议视图补 tokens_available 标注列，随 D5-V2 一并处理 |
| D5-V6 | cost_usd = SUM(trace_events.cost_usd) 全事件类型聚合 | **基本一致**：明细来源主要是 llm_usage（record_usage），但聚合未限定 event_type='llm_usage'，其他带 cost_usd 的 trace 事件也会入账 | 登记；是否收窄到 llm_usage 待对账期核 |
| D5-V7 | engine/cost 字段与 engine_switch、budget_panel 消费口径 | **一致**：agent_budget_panel 的 provider 分桶与 Qoder 标注（tokens 不可得、以 credits 计量）与映射表逐项对账无冲突 | 无 |

## codex_kernel/supervisor.py 记账点盘点（只登记，改写收敛依赖核心轨 store 扩展）

| # | 位置 | 动作 | 收敛方向（不在本轨动） |
|---|---|---|---|
| S1 | `_finalize`（约 L734） | `store.settle_budget(run_id, credits_actual=credits, usage={steps, tool_calls})` | 保留：这就是合一账缰绳结算点 |
| S2 | `_finalize`（约 L895） | `cost_ledger.record_run_cost(...)`（credits/delegate_calls/token 事件/evidence_count/budget_tripped 全量入账，terminal_state="") | 待核心轨：record_run_cost 改写合一账同一写入点或降为适配层 |
| S3 | `_record_terminal`（约 L1102） | `cost_ledger.record_run_cost(...)` 终态回填（terminal_state + quality） | 同 S2；与 S2 同 run 双程入账靠 ledger 单调不减 upsert 消歧，合一后须保留该语义 |
| S4 | `_finalize` 内 `engine_switch.update_run_map(credits=...)` | codex_run_map 记 credits 副本（v_run_cost 不读此列，仅 run_map 内部口径） | 登记：第三处 credits 副本，合一时须销账或明示只读 |
