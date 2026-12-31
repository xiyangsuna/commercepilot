# Spec：批 7 内核收敛 · 统一 Run / 事件 / 成本 / 取消对外契约增量

> **草案 · 待批 4–6 落地后复核定稿**
> 本 spec 只写批 7 的行为规格增量：统一 Run、事件、checkpoint、成本、取消、审批记录、工具护栏、插件接入与仿真评测门的对外契约。既有 Run/SSE 语义（持久化 seq、after_seq + Last-Event-ID 续传、stream.reset、去重）与统一错误信封不在本 spec 重述，按既有规格与 AGENTS.md 红线保持不变。标【待批 4 落地复核】的条目在批 4 落地后按实际代码复核定稿。

## 场景 1：一个 Run 真源

- 任何执行（页面、定时、API、问 Agent、链间交接、执行器插件）在干活前先经 `POST /api/agent/tasks` 建 Run；`trigger_source ∈ {page, schedule, api, ask_agent, loop_internal}` 未登记者不许建 Run（D10 既有口径）。
- run 级运行记录只有 `runs` 一套。LoopEngine 的轮次、证据与结论作为该 Run 的节点级明细可查（经 root_run_id 结构化关联），不再存在可独立查询的第二套 run 级记录；`/api/loop/runs*` 旧端点在迁移期按公告转发到统一 Run 视图或明示下线，不许静默返回旧口径数据。
- Run 状态机、终态集合封闭：迁移只许经 `store.transition`（expected_version + fencing_token）；任何执行器（含图与插件）不许自设状态名或终态名。

## 定版注记（2026-12-31 核心轨）

- LangChain 口径定版：不引 `langchain` 本体包；模型/provider 抽象层由现有 litellm + `agents/model_router` 承担，tool 定义由现有工具注册表承担。后续若需 LangChain 组件，只许以"模型/provider 适配与 tool 定义"名义单独提案，不许带入 AgentExecutor 类流程黑盒。
- 事件增补（本节即 EVENT_CONTRACT 增补登记处，agent_events.py 的契约表由其维护线同步）：`input.gave_up`（字段：rounds / max_rounds / missing_items / clarifications / action / assumption / note；waiting_input 追问达上限仍缺项时落，见场景 6）；`loop.concluded`（字段：loop_run_id / task_kind / status / stop_reason / verdict / rounds / evidence_count / cost_cny；loop 结论摘要回写统一 Run 的双写对账事件，见场景 1）。
- 审批 action 类型增补冻结：`confirm_plan`（plan 确认决策，decision=confirm）、`input_reply`（waiting_input 答复，decision=reply），与既有草稿审批同表同 decided_by/decided_at 口径（场景 6）。
- D9 优先级定版：计数 > 超时。新口径运行（已有 input_reply 计数记录）计数未达上限（默认 3，CP_WAITING_INPUT_MAX_ROUNDS 可调）时，看门狗不许仅凭超时按默认假设推进；存量零计数运行仍按旧超时口径收尾。

## 场景 2：一张事件表

- 事件只许经 `agent_events` 发射并落 `agent_run_events`，类型只许出自 EVENT_CONTRACT 及其增补表；增补事件类型须先改契约文件并过契约测试。批 7 预期增补（定稿时逐个确认）：预算熔断 `budget.tripped`、澄清放弃 `input.gave_up`（暂名）、插件子运行登记类事件。
- payload 落库前脱敏是事件层的责任，发射方不许自带敏感字段；长文本截断口径沿用既有纪律。
- 前端消费只经 live/ 订阅 Run 事件【待批 4 落地复核：以批 4 落地后的 live/ 频道形态为准】；原始事件流只进管理端 Lab。

## 场景 3：一套 checkpoint（恢复凭据唯一）

- 产品级恢复只认 `agent_checkpoint` 语义层 checkpoint：kind 集合封闭为现有八种（plan_confirmed / tool_before / tool_after / replan / waiting_input / waiting_approval / result_verified / step_done），新增 kind 须改 openspec。
- LangGraph 图内 checkpointer 只供单次图执行与图内 interrupt 续跑，不对外提供恢复入口；图暂停（interrupt）时必须同步落一条对应 kind 的内核 checkpoint，恢复方凭 run_id + 内核 checkpoint 即可判定恢复点，不许要求恢复方持有 thread_id。
- step_outputs 只存摘要（>500 字符截断）为硬约束，对图暂停快照同效。
- 恢复语义明示：内核 checkpoint 恢复 = 按 completed_step_ids 跳过已完成步续跑；commit 步的已执行结果以 tool_executions 记录为准对账，不许凭 checkpoint 假设未执行。

## 场景 4：一本成本账

- 每 Run 开跑前 reserve（credits / steps / tool_calls 三维），终态 settle；超限按缰绳熔断并落 `budget.tripped` 事件。reserve/settle 是唯一的预算缰绳实现，任何执行器不许自设第二套上限来源（codex 侧 env/PG/默认三级上限口径在合一后降为合一账的配置来源之一，不再独立判限）。
- 成本只许写合一账：一行 run 成本记录至少含 credits、tokens 分项（input/output/reasoning/total）、engine 列、delegate_calls、evidence_count、budget_tripped；token 或金额口径不可得时（如 Qoder 路线 token 不可得）必须明示标注，不许以 0 冒充免费。
- USD（trace cost_usd）与 CNY（loop cost_cny）明细只许作为合一账的来源明细列并列保存，不许默默换算成 credits；对外展示口径以合一账 + `v_run_cost` 投影视图为准，视图字段与合一账逐字段一致。
- 历史账本（codex_cost_ledger 等）在迁移对账期后转只读，查询入口统一走合一账。

## 场景 5：一套取消语义

- 取消只许一个语义源：CancelToken 树。取消沿 run → step → tool/LLM 子令牌传播；在途工具/流式 LLM 在轮询点收到信号后收场；迟到结果一律丢弃；在途写动作记 unknown 待对账，禁止"假装撤销"。
- store 的 cancel_requested/pause_requested 标志是令牌状态的持久化镜像：只许由取消/暂停命令路径单向写入，执行侧只许经统一查询函数读取消状态，不许各执行路径自查标志位或自查令牌。
- 取消命令的对外行为不变：`agent_controls.cancel_run` 口径——置 cancelling、无在途租约直接 finalize（unknown 写登记 + 释放租约 + cancelled + run.cancelled 事件）、有在途等执行线安全边界收尾。
- LoopEngine 直跑路径同受本契约约束：未建统一 Run 的 loop 不许启动；loop 的停止只许经统一 Run 的命令端点，不许另设 loop 专用停止语义。

## 场景 6：审批记录统一（D7）与追问上限（D9）

- 三种人工介入粒度（批产出物 / 批计划 / 补信息）共用 `agent_approvals` 一张表与一种决策记录：决策人、决策时间、资源版本、决策类型（approve / edit / reject / confirm_plan / input_reply 等，定稿时冻结枚举）字段同口径。
- commit 类动作（SideEffect=commit）必须先有 approvals 记录且状态 approved 才许执行（既有红线不变）；plan 确认门与 waiting_input 答复的决策可在 approvals 中按 run_id 一跳查全。
- waiting_input 澄清追问上限 3 次：计数随 Run 落账；第 3 次答复仍缺项时按缺失项降级收尾（明示所采假设）并落事件，不许继续挂起；计数未达上限前，看门狗不许仅凭超时把未计数运行按默认假设推进（计数与超时的优先级定稿时写死）。

## 场景 7：工具护栏强制点（D8）

- 工具审批声明只有一个定义点：工具注册表（ToolSpec）的单一字段（字段名定稿时在 approval_required / needs_approval 中冻结其一）；Supervisor 校验、MCP registry、codex 审批模式只许从该字段派生，不许自设第二声明。commit 工具未获批准一律拒绝执行，拒绝口径沿用 `approval_required` 结果形态。
- 工具执行器（tools_robust.execute_tool）在执行前强制三项，缺一不许执行：①fencing_token 与当前 Run 租约一致；②预算 caps 自查（credits/steps/tool_calls 按 Run 预算，不依赖调用方回调）；③执行结果必须附 provenance（source / data_time / 内容哈希口径沿用 MCP 层既有包装），无 provenance 的结果不许写入 evidence、不许支撑结论。
- 三条运行路径同效：Supervisor、LangGraph 图节点、LoopEngine/插件执行器调用同一工具时，审批、fencing、provenance、caps 的行为逐项一致；不许存在绕过 execute_tool 的工具直调路径（登记在案的等价适配层除外，须过同一契约测试）。

### D8 定版裁定（2026-12-31 实施轨定版）

- **审批声明字段定版为 `ToolSpec.approval_required`，不改名。** `needs_approval` 不采用，理由：①`approval_required` 已是全仓实际消费口径——网关审批门（tools_robust.execute_tool）、计划校验（plan_validation 要求 commit 步 approval_required=True）、连接器/浏览器/闭环工具规格与存量测试均围绕该字段，改名无任何语义增益；②改名必然经历双名并存期，期间「哪个字段生效」本身就是第二声明点，与 D8「单一声明」目标直接冲突；③MCP registry 的 `approval_mode` 已改为从该字段派生（`approval_required=True → prompt`，其余 `→ approve`；catalog 内 commit 规格以 approval_required=True 声明，连接器 send 类存量规格以 side_effect=commit 蕴含同一声明、派生等价读取，保证 commit→prompt 既有映射行为不变），supervisor 侧校验点的派生收敛随核心轨跟进（见实施报告待收敛清单）。
- **强制点模式开关定版：`CP_TOOL_GUARD_MODE=audit|enforce`。** fencing/caps 在 execute_tool 执行前校验，provenance 在出口判定；audit（默认）只记录不拦截，enforce 拦截。逐项转 enforce 前须先以 audit 跑一轮统计命中（迁移口径不变）。

## 场景 8：执行器插件契约

- 插件清单（定版）：codex_kernel、Qoder SDK agent、LoopEngine。三者只接非核心任务（开放式问答、深研类、一次性摘要/改写）；五条核心链的骨架节点、审批门、评测门、成本缰绳不许整包委托插件。
- 插件接入四必须：①先经统一入口建 Run 或子运行（child_run_id 口径沿用既有委派）；②事件只经 agent_events 回写同一 Run；③预算只经 store reserve/settle，成本只写合一账；④取消只认场景 5 的统一语义，终态只许经 store.transition 迁移。
- 插件注册表为唯一登记点：未登记的执行器不许建 Run；engine 选择（现行 engine_switch 双引擎口径）并入插件注册口径，不再单列第二套分发登记。
- codex_kernel 本体长期保留为引擎层插件（定版）；其自有 supervisor 循环、预算中断与成本记账在批 7 内改经本契约或登记为契约内实现，不许保留契约外的第二套 Run/成本/审批状态。

## 场景 9：LangGraph 编排真源（D15）

- 五条核心链（选品 / Listing / 客服 / 热点 / 复盘）的骨架只许以 LangGraph 状态图定义，节点表（节点 / 类型 / 失败回落 / 产出物 / 证据要求）即图节点表；人工门只许设在生成后与发布前两处（选品深研的计划确认门为既有例外），形态为队列式审批与流程内 interrupt 双形态并存（客服链 D13 契约位口径不变，auto_send=False）。
- 每节点声明失败回落：节点级重试（次数/退避/异常类型）→ 降级产出（partial + 缺失项明示）→ 转人工收尾，三档缺一不可；不许静默失败。
- Supervisor 的规划/校验以图内节点与前置校验服务形态存在，不许在图外另持链骨架；LangChain 组件只许用于模型/provider 适配与 tool 定义，不许引入流程黑盒编排（AgentExecutor 类）进入核心链。

## 场景 10：流程级仿真评测门（D14）

- 每条核心链有一组流程仿真用例：驱动真实 Run 状态机与校验代码，只替换外部副作用层（工具外部结果、writer 落写、审批人决策均由脚本替身承担，替身只记账、零真实副作用、独立测试库）。
- 每链用例至少覆盖：正常全程、审批 approve / edit / reject 三分支、失败回落三档各一、运行中途取消、checkpoint 恢复续跑。
- 上线门：链骨架或节点改版上线前，该链仿真集与既有 eval gate 回归门必须全过，未过不许上线；仿真失败产出可进 candidates 候选队列评审，不许自动进入黄金集（黄金集变更守人工同意红线）。

## 场景 11：页面与消费端不退化

- 批 7 的全部收敛不改变前端可见的 Run 状态语义与审批中心字段含义；记录口径变更（D2/D5/D7）须给消费方提供等价视图或兼容字段至少一个版本周期。
- 任一收敛切换点异常时可回退到切换前口径（双写/双查窗口内），回退不许丢失已落账的 Run、事件、成本与审批记录。
