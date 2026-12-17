# OpenAI Agents SDK「流程丝滑度」对标研究

> 对象：`openai/openai-agents-python`（PyPI 包名 `openai-agents`，MIT 许可证），官方文档 `openai.github.io/openai-agents-python`。
> 目的：为 CommercePilot（FastAPI + React、SSE 事件流的电商多 Agent 产品）提炼可借鉴的流畅性机制。
> 方法：研读官方文档（Streaming / Guardrails / Human-in-the-loop / Sessions / Tracing / Handoffs / Models / API 参考）与源码结构（`src/agents/run.py`、`src/agents/run_internal/`、`src/agents/stream_events.py`、`src/agents/tool.py`、`src/agents/run_state.py` 等）。文末附来源链接。
> 说明：本文只做研究，不改动任何产品代码。CommercePilot 现状一栏基于任务给定的已知事实，逐项标注「待核」，落地前需对照代码复核。

---

## 0. 总览：SDK 丝滑的三个根源

在逐项展开前，先给出贯穿全 SDK 的三条设计主线——它们是后面每一项「为什么丝滑」的共同答案：

1. **单一事件队列 + 双粒度事件**。流式运行只有一个生产者（后台 Runner 任务）往一条 `asyncio.Queue` 里按序投递事件，消费者（`stream_events()`）顺序消费。事件分两层粒度：token 级的原始增量（打字机效果）和 item 级的语义完成事件（进度时间线）。UI 永远面对一条有序、无竞态的事件流，不需要自己拼时序。
2. **一切皆工具调用、一切皆状态机**。Handoff 是伪装成工具的调用，审批暂停是状态机里的一个正常状态（`NextStepInterruption`），工具失败默认变成「给模型看的一句话」而不是异常。主循环因此从不「断掉」：要么继续下一轮，要么明确地暂停/终止，每种结局都有对应的事件或结果字段。
3. **能并行的都并行、能后置的都后置**。多个工具调用并发执行，输入护栏与主模型并发跑，追踪与会话持久化在后台批量处理；但「完成」的判定严格等到流真正排空（`is_complete`），避免 UI 抢先收尾。

---

## 1. Runner 循环与 `run_streamed` 事件流

### SDK 怎么做

**入口与循环骨架。** 公开入口在 `src/agents/run.py`：`Runner.run()`（异步，返回 `RunResult`）、`Runner.run_sync()`、`Runner.run_streamed()`（返回 `RunResultStreaming`）。内部由 `AgentRunner._run_impl` 驱动一个 `while True` 循环（`src/agents/run_internal/run_loop.py`），每轮（turn）= 一次模型调用 + 其本地副作用（工具执行 / handoff / 护栏判定）。每轮结束由 `src/agents/run_internal/turn_resolution.py` 的 `execute_tools_and_side_effects()` 产出一个 `SingleStepResult`，其 `next_step` 是四状态机之一（`src/agents/run_internal/run_steps.py`）：

- `NextStepRunAgain`：有工具结果要回填，再调一次模型；
- `NextStepHandoff`：切换当前 Agent，继续循环；
- `NextStepFinalOutput`：产出最终输出，循环终止；
- `NextStepInterruption`：有工具等待人工审批，暂停并把中断项交还调用方。

非流式路径走 `run_single_turn()`；流式路径走 `start_streaming()`，两者共用同一套 turn 解析逻辑，区别只在模型响应是整包拿到还是逐事件拿到。

**事件流的队列机制。** `RunResultStreaming` 内部持有一条 `asyncio.Queue[StreamEvent | QueueCompleteSentinel]`。后台任务每产生一个事件就入队；`result.stream_events()` 是异步迭代器，逐个出队 `yield`，遇到哨兵 `QueueCompleteSentinel` 时结束。turn 解析出的新 item 通过 `stream_step_result_to_queue()` 批量转成事件入队。生产者与消费者生命周期解耦：消费者提前 `break` 并不会自动停掉后台运行，官方明确要求显式调用 `result.cancel()`（立即停）或 `result.cancel(mode="after_turn")`（等当前 turn 干净收尾再停），再排空清理流。

**三类事件（`src/agents/stream_events.py`）。** `StreamEvent` 是三元联合类型，按 `.type` 分发：

| `type` | 类 | 粒度 | 载荷 |
|---|---|---|---|
| `raw_response_event` | `RawResponsesStreamEvent` | token 级增量 | `data`：Responses API 原始事件，如 `response.created`、`response.output_text.delta`、`response.function_call_arguments.delta` |
| `run_item_stream_event` | `RunItemStreamEvent` | item 级完成 | `name`（语义名，见下）+ `item`（完整的 `RunItem`） |
| `agent_updated_stream_event` | `AgentUpdatedStreamEvent` | 控制面 | `new_agent`：handoff 后当前 Agent 已切换 |

`RunItemStreamEvent.name` 是固定的 11 值 `Literal`，构成 UI 可依赖的稳定契约：`message_output_created`、`handoff_requested`、`handoff_occured`（官方保留的历史拼写，勿改）、`tool_called`、`tool_search_called`、`tool_search_output_created`、`tool_output`、`reasoning_item_created`、`mcp_approval_requested`、`mcp_approval_response`、`mcp_list_tools`。`item` 本身带 `type`（如 `tool_call_item`、`tool_call_output_item`、`message_output_item`），可用 `ItemHelpers.text_message_output(item)` 等辅助函数取文本。

**时序语义（关键细节）。**

- 原始增量先行、语义事件殿后：一段文本的 `response.output_text.delta` 会逐个到达；整条消息生成完毕后才发 `message_output_created`。工具参数的增量片段同样先以 raw 事件出现，完整的 `tool_called`（含完整参数）在该 item 定型后才发。UI 因此可以「先打字机、后定型」，两层互不阻塞。
- `message_output_created` ≠ 运行结束：Agent 可能先写一段话、再调工具、再写一段话，每段都有自己的 `message_output_created`，只有最后一段是 `final_output`。官方文档专门提醒 UI 要预先决定「哪些中间消息展示给用户」，并警告 raw 事件可能含工具参数片段、run item 可能含完整参数与工具结果，**SDK 事件应留在服务端**，转发给客户端前要做内容审查。
- 流结束 ≠ 最后一个 token：会话持久化、审批记账、历史压缩都可能在最后一个可见 token 之后完成。必须把 `stream_events()` 消费到迭代器自然结束，此时 `result.is_complete` 才反映最终状态。暂停审批时迭代器也会正常结束，待审批项从 `result.interruptions` 读取。

### 为什么丝滑

- **一条队列定序**：所有事件（模型增量、工具完成、Agent 切换）共用一条 FIFO 队列，UI 状态机只需顺序消费，不会出现「工具结果比工具调用先渲染」的竞态，也不需要前端做乱序缓冲。
- **双粒度各取所需**：打字机用 raw 增量（首字延迟最低），进度条/时间线用 item 事件（语义稳定、不会被 token 碎片刷屏）。两种需求在同一条流里同时满足，这是很多自研事件流做不到的——要么只有 token 流、进度靠猜，要么只有阶段事件、文本要等整段。
- **完成语义诚实**：`is_complete` 与迭代器结束严格对齐，后台收尾工作不会被 UI 抢先判定为「已完成」而丢数据；`cancel(mode="after_turn")` 让用户点「停止」时当前 turn 仍能干净落盘，而不是半截状态。

### CommercePilot 可移植性评估

- **按模式重写（强烈推荐）**：三类事件的分层与 11 个语义名可以直接借鉴为 CommercePilot SSE 事件的契约设计（MIT 允许借鉴设计；事件名本身是接口事实，可直接采用同名或映射）。CommercePilot 已有 `agent_events.py` 事件流 + SSE（待核其事件分类是否区分 raw 增量与 item 完成两层），若目前只有阶段级事件，补一层「模型文本增量」事件是提升体感最明显的一步；若已有增量层，则应核对是否有等价的「item 定型」事件供前端 `runReducer.ts` 做状态定型。
- **按模式重写**：后台任务 + 队列 + 哨兵的解耦模式、以及「消费到迭代器结束才算完成」的纪律，可直接移植到 FastAPI 的 SSE 生成器：SSE 连接断开时显式取消后台 run 并等待清理，而不是任由任务游离。
- **不适用**：`RawResponsesStreamEvent.data` 原样透传 Responses API 事件这一做法绑定 OpenAI 的事件格式；CommercePilot 是多模型供应商（规划模型 + Decider 等，待核），应在模型适配层把各供应商的增量统一翻译成自有事件类型，而不是透传任一供应商的原始格式。

---

## 2. 工具调用：并行执行、结果回填、错误处理

### SDK 怎么做

**工具定义。** `@function_tool` 装饰器（`src/agents/tool.py`，新版别名 `@tool`）把普通 Python 函数转成 `FunctionTool` 数据类：从类型注解 + docstring 自动生成 JSON Schema（`function_schema()`，基于 Pydantic `TypeAdapter`），默认 `strict_mode=True` 走严格结构化模式。关键配置项：`failure_error_function`、`timeout` / `timeout_error_function`、`is_enabled`（布尔或按 turn 动态判定的回调）、`needs_approval`（布尔或按调用判定的异步函数）、`tool_input_guardrails` / `tool_output_guardrails`、名称/描述覆盖。工具可声明首参为 `RunContextWrapper` / `ToolContext` 注入运行时上下文。

**并行执行。** 模型是否在一轮里发出多个工具调用由 `ModelSettings.parallel_tool_calls` 控制（底层 OpenAI 客户端默认开启）。运行时执行在 `src/agents/run_internal/tool_execution.py` 的 `execute_function_tool_calls()`：内部 `_FunctionToolBatchExecutor` 为每个工具调用创建独立 `asyncio.Task` 并发执行，记录各自的顺序号。同步函数工具通过 `asyncio.to_thread(...)` 卸载到工作线程，不阻塞事件循环（v0.8.0 起）。取消语义经过专门设计：某个工具失败时，取消其余兄弟任务，等待最多约 0.25 秒让它们清理，并对 `CancelledError` 给出有限步数自清理机会；失败优先级 `CancelledError < Exception < BaseException`。注意这说的是「失败时整批收尾」的策略；正常情况下各工具结果按完成情况收集。

**结果回填。** 每个工具的返回值被包装成 `ToolCallOutputItem`（底层是 Responses 格式的 `function_call_output`，以 `call_id` 与调用配对），连同本轮的调用 item 一起追加进运行的 item 列表；随后 `next_step = NextStepRunAgain`，下一轮模型调用的输入即包含这些工具结果。`Agent.tool_use_behavior` 可改变回填策略：默认把结果喂回模型继续推理；`stop_on_first_tool` 直接把首个工具结果当最终输出（省一次模型调用）；`StopAtTools([...])` 对指定工具停。

**工具输出增量——SDK 没有原生支持。** 工具函数返回单个结果，Runner 不会把生成器 `yield` 的中间值或上下文变更转成流事件。官方给出的进度上报模式是：通过本地上下文（`RunContextWrapper.context`）传入回调或队列，工具在执行中往队列里发布进度，应用层自行把这些进度转发给 UI；工具本身仍只返回一个最终结果给 Agent。这是「有意为之」的边界：模型只消费最终结果，进度是应用层的事。

**错误处理。** 默认行为：工具抛异常时，`failure_error_function` 把异常转换成一段**给模型看的文本**作为工具结果回填，运行不中断，模型可以换参数重试或改走其他路径。把 `failure_error_function=None` 则恢复「抛异常终止运行」的 fail-fast 语义。参数不合 Schema 时 SDK 抛 `ModelBehaviorError`，同样可被错误函数转成带约束说明的提示文本（官方示例的做法是把字段边界用文字重述给模型，因为 SDK 的报错本身不指明哪个字段错）。此外还有运行级 `tool_error_formatter` 统一格式化错误输出，MCP 工具另有可配置的失败处理。工具级护栏（见 §4）还可在执行前后拦截、替换输出或触发 tripwire。

### 为什么丝滑

- **延迟取最大值而非求和**：一轮里 3 个独立查询并发跑，总耗时 ≈ 最慢的一个，而不是三者相加。这是「感觉快」最直接的来源。
- **失败不等于断流**：默认错误转文本让模型有机会自愈（改参数、换工具、降级回答），用户看到的是「换了个办法继续」，而不是红色报错后流程死亡。fail-fast 变成显式可选而非默认。
- **事件与执行对齐**：每个工具先发 `tool_called`、后发 `tool_output`（同一 `call_id`），前端可以精确地把每个工具 chip 从「运行中」翻到「已完成/已失败」，多个并行工具互不干扰。
- **进度通道与结果通道分离**：长工具的中间进度走应用层队列，不污染模型上下文，也不破坏「工具结果是单个完整值」的回填契约。

### CommercePilot 可移植性评估

- **按模式重写（核心借鉴）**：「一批工具并发执行 + 失败时取消兄弟 + 结果按 `call_id` 配对回填」的批执行器模式，可移植到 CommercePilot 的工具执行层（待核：现工具执行是串行还是并发、单工具失败时其余工具与整轮的命运如何）。这与 CommercePilot 既有的「路线引擎找替代路线」是互补关系：批内并发解决同轮延迟，路线引擎解决跨轮绕行。
- **按模式重写**：`failure_error_function` 的「错误转模型可见文本」应成为 CommercePilot 工具层的默认策略（待核：现工具异常是向上抛终止 run，还是转成证据/提示让规划模型绕行）。建议按错误类别分级：参数错误 → 回填约束说明让模型改参；数据源未连接/无数据 → 回填结构化缺口信息触发补数路径；不可恢复错误 → 才终止并产出行动卡。
- **按模式重写**：工具进度上报走独立通道（SSE 的进度类事件，与工具结果事件分离），长耗时工具（爬取、批量查询）在执行中周期性发进度，避免前端长时间无事件只能靠心跳撑场面。
- **可直接集成（薄层）**：`function_tool` 式的「注解生成 Schema + Pydantic 校验」与 CommercePilot 的 Python 技术栈同源，工具定义层可按此模式统一（不必引入 SDK 本体，其工具类型与 Responses 格式耦合较深）。

---

## 3. Handoffs：Agent 间交接不中断流

### SDK 怎么做

**交接即工具。** 当 Agent A 声明 `handoffs=[B]` 时，SDK 向 A 的工具列表注入一个合成工具 `transfer_to_b`（命名规则 `transfer_to_<agent>`）。模型在推理中决定调用它；Runner 在 `turn_resolution.py` 的 `execute_handoffs()` 中拦截该调用，切换 `current_agent` 为 B，`next_step = NextStepHandoff`，循环继续——**同一次运行、同一条事件队列、同一个 trace**，不新建运行、不重连流。

**交接的定制面。** `handoff()` 工厂函数（`src/agents/handoffs/__init__.py`）产出 `Handoff` 数据类，可配置：

- `tool_name_override` / `tool_description_override`：改工具名与描述，影响模型何时选择交接；
- `input_type`：交接调用参数的 Schema（如交接原因、优先级），模型生成的 JSON 经本地校验后传给回调；
- `on_handoff`：交接触发时的回调（同步/异步），典型用途是审计记录、预取数据；回调成功返回后交接才继续；
- `input_filter`：接收 `HandoffInputData`（含 `input_history` 运行前历史、`pre_handoff_items` 本轮前 item、`new_items` 本轮 item 含交接调用本身、可选 `input_items` 仅改模型可见输入而不动会话历史、`run_context`），返回改写后的数据，决定 B 看到多少历史。SDK 内置 `remove_all_tools` 等过滤器（`src/agents/extensions/handoff_filters.py`）剥离工具痕迹；`RunConfig.nest_handoff_history` / `handoff_history_mapper` 提供把历史折叠成摘要消息的全局策略。默认 B 看到全部历史；
- `is_enabled`：按上下文动态开关某条交接边；
- `failure_error_function`：交接调用本身失败（如参数校验不过、`on_handoff` 抛错）时的恢复处理——转成模型可见文本让源 Agent 继续，而不是整轮崩溃；注意它不回滚回调已产生的副作用，输入过滤在调用成功后才执行。

**事件呈现。** 交接在流中产生三段信号：先是 `RunItemStreamEvent(name="handoff_requested")`（模型请求交接；注意交接调用**只**发这个事件，不再重复发 `tool_called`，同轮的普通工具调用照常发 `tool_called`），交接完成后发 `handoff_occured`，同时发 `AgentUpdatedStreamEvent(new_agent=B)` 告知当前 Agent 已切换。B 的文本增量随即在同一条流里继续到达。

**与「Agent as Tool」的区别。** `agent.as_tool()` 把子 Agent 包成 `FunctionTool`，运行时是嵌套的一次 `Runner.run`，子 Agent 的输出作为工具结果返回、控制权回到主 Agent；handoff 则是控制权整体转移、由 B 直接面对用户。两者可混用；嵌套调用中的审批中断会冒泡到外层运行的 `interruptions`（见 §7）。

### 为什么丝滑

- **交接不重连**：用户侧看到的是一条连续的流，只是「说话的人」换了；不需要前端处理新连接、新会话、新 run 的拼接，中间文本（A 交接前说的话、B 接手后说的话）都在同一时间线上。
- **三段事件给足过渡动画**：`handoff_requested` 可触发「正在转接专家…」的即时反馈，`AgentUpdatedStreamEvent` 触发头像/名称切换，用户不会面对一段无解释的空白等待。
- **历史可见性可控**：默认全历史保证 B 不「失忆」，`input_filter` 又能在工具痕迹过重时瘦身，避免 B 的首轮模型调用被冗长工具记录拖慢或带偏——交接后的第一响应速度因此可控。
- **交接失败可恢复**：`failure_error_function` 让一次坏交接退化为「源 Agent 继续处理」，而不是整轮失败。

### CommercePilot 可移植性评估

- **按模式重写**：CommercePilot 是多专家协作 + Critic 终审的架构（待核：专家间是主控调度还是控制权转移）。若现实现是「主控 Agent 逐个调用专家并汇总」（as_tool 模式），可借鉴的点是事件层：专家开始/完成、控制权变化都应有与 `handoff_requested` / `agent_updated_stream_event` 等价的显式事件，前端时间线据此渲染专家切换，而不是靠解析文本猜测。若存在真正的控制权转移场景（如客服处理转人工前由专员 Agent 接管对话），handoff 模式可直接按模式移植。
- **按模式重写**：`input_filter` 的「历史瘦身」思想适用于专家调用的上下文组装：给每个专家只喂与其职责相关的证据子集（而非全量历史），降低首 token 延迟与上下文污染。CommercePilot 的证据硬门禁（source+time+hash）与此天然契合——过滤器即「按专家裁剪证据包」。
- **不适用**：`transfer_to_<agent>` 由模型自主决定交接的机制，CommercePilot 的专家编排若由规划层确定性调度（待核），则不应把路由决策交给模型自由发挥；可借鉴的是其事件与失败恢复模式，而非决策方式。

---

## 4. Guardrails：与主流程并行、tripwire 收尾

### SDK 怎么做

**三类护栏，各守一站。**

- **输入护栏**（`InputGuardrail`）：检查初始用户输入。函数接收与 Agent 相同的输入，返回 `GuardrailFunctionOutput(output_info, tripwire_triggered)`，包装为 `InputGuardrailResult`；`tripwire_triggered=True` 时 Runner 抛 `InputGuardrailTripwireTriggered`。
- **输出护栏**（`OutputGuardrail`）：只对**产出最终输出的那个 Agent** 运行，在其输出定型后执行（不支持并行参数）；触发时抛 `OutputGuardrailTripwireTriggered`。
- **工具护栏**（`ToolInputGuardrail` / `ToolOutputGuardrail`）：挂在 `FunctionTool` 上，每次调用前后执行；可放行、替换输出为提示消息、或抛 `ToolInputGuardrailTripwireTriggered` / `ToolOutputGuardrailTripwireTriggered` 终止运行。需审批的工具默认在审批通过后、执行前跑输入护栏；`ToolExecutionConfig(pre_approval_tool_input_guardrails=True)` 可改为审批前先检（审批后仍复检）。托管工具与 handoff 调用不走工具护栏管线。

护栏函数本身可以是任意代码（调分类器、跑一个廉价模型 Agent 等），不必是 Agent。

**并行 vs 阻塞（输入护栏）。** `run_in_parallel=True`（默认）：护栏与首轮模型调用用 `asyncio.gather` 并发启动，延迟最优；代价是 tripwire 触发时模型可能已消耗 token、甚至已执行工具，此时 Runner 取消模型任务（v0.8.0 专门修复了「并行护栏 trip 时取消模型任务」）。`run_in_parallel=False`：护栏先跑完再放行主流程，tripwire 时主模型零消耗、零工具副作用，适合成本敏感或防注入场景。流式运行下，并行护栏意味着用户可能先看到几段文本、随后流抛错——官方明确提醒：必须先过检才展示的场景应设阻塞模式。另注意：护栏函数自身抛异常（如分类服务 500）与 tripwire 是两回事，前者按普通异常传播，只捕获 tripwire 异常会漏掉它。

**Handoff 后的输入护栏。** 默认输入护栏只查第一个 Agent。自较新版本起，`RunConfig(run_handoff_input_guardrails=True)` 可让每个交接目标 Agent 的输入护栏在其首轮模型调用前**阻塞式**执行（即便该护栏声明了并行）；tripwire 时目标模型不被调用（但源 Agent 的工具与 `on_handoff` 回调可能已运行）。该模式与服务端托管历史（`conversation_id` 等）不兼容，组合使用会抛 `UserError`。

**Tripwire 触发时流如何收尾。** 这是设计最细的一环：

- 异常从 `stream_events()` 的迭代中抛出，流以异常终止；异常对象的 `run_data` 保留截至终止时已完成的全部护栏结果（`input_guardrail_results` / `output_guardrail_results` / 工具护栏结果列表），流式结果对象上也有同样的累积列表——UI 能准确告诉用户「哪条规则拦下了」。
- 会话持久化分情形处理：输出 tripwire 拒绝的是候选最终输出，Runner 会把已完成的工具调用/结果 item（及回放所需的推理上下文）写入会话，但**排除被拒的输出**；若最终输出来自终局工具（`tool_use_behavior` 使工具结果成最终输出），SDK 只在能从校验字段重建调用/结果对时保留该对，且结果载荷替换为占位文本 `"Output withheld by an output guardrail."`（可通过 `RunConfig.output_guardrail_blocked_message` 定制，格式化函数拿不到被拒内容本身，防泄漏）；无法安全脱敏时整段丢弃。护栏函数抛异常（未给出判定）则按「判定未知」处理：先持久化已完成 item 再抛错，会话写失败时以写错误优先。流式与非流式遵循同一持久化顺序；输出护栏执行中调用 `cancel()` 会取消护栏且不触发终局会话写入。
- 输入侧一个易踩的坑：即便输入护栏拒绝，会话默认仍保存该用户输入，后续同会话运行可能把它再喂给模型；要彻底隔离需在应用层预检后再调 Runner。

### 为什么丝滑

- **检查不挡路**：默认并行让护栏的延迟与模型首字延迟重叠，用户几乎感知不到检查存在；需要强保证时一键切阻塞，取舍显式且按护栏粒度配置。
- **拦截有交代**：tripwire 不是无声死亡——异常携带完整的已完成检查结果，前端能渲染「被哪条规则拦截 + 已完成了什么」，而不是笼统报错。
- **状态不被污染**：被拒输出不进会话、工具痕迹以脱敏占位保留回放有效性，下一轮对话不会因上一轮的拦截而结构损坏（缺失的工具结果对是 Responses API 的硬错误，SDK 专门为此做了重建/丢弃策略）。

### CommercePilot 可移植性评估

- **按模式重写（高价值）**：CommercePilot 的 Critic 终审门禁在定位上接近「输出护栏」（待核：Critic 是在最终结论定型后串行执行、还是与结论生成并行预检）。可借鉴点有三：① 把可提前的检查（证据完整性、引用覆盖率等确定性校验）与结论生成并行化，Critic 只做最终裁决，缩短尾部等待；② 拦截时产出结构化的「拦截原因 + 已完成项」事件，前端渲染可行动的修复卡片，而不是整轮失败；③ 被拦截的候选结论不写入会话/记忆，但保留脱敏的执行痕迹以便复盘——与 CommercePilot「结论被拒时给出缺失清单 + 已尝试修复」的既有规则正好咬合。
- **按模式重写**：工具级护栏对应 CommercePilot 写操作前的参数校验与权限检查：把校验做成工具管线的固定一站（执行前检参数、执行后检结果），并支持「替换输出为提示」而非只有放行/终止二选一。
- **不适用/慎用**：输入护栏默认并行、可能先出文本后拦截的语义，对 CommercePilot 的写审批场景不合适——涉及写操作与对外发送的检查应采用阻塞模式（先检后行），这与 CommercePilot「写审批先于执行」的既有纪律一致，无需改动。

---

## 5. Tracing：span 结构与事件流的对应

### SDK 怎么做

**两层结构。** `Trace` 表示一次端到端工作流执行，属性含 `workflow_name`、`trace_id`（格式 `trace_<32 位字母数字>`）、可选 `group_id`（把多轮对话/多运行归为一组）、`metadata`。`Span` 表示有起止时间的操作，含 `started_at` / `ended_at`、`trace_id`、`parent_id` 与类型化的 `span_data` 载荷（如 `AgentSpanData`、`GenerationSpanData`）。当前 trace 与当前 span 通过 Python `contextvar` 跟踪，新 span 自动挂到最近的父 span 下，异步并发下靠上下文传播保持树形正确。

**默认 span 层级。** 每次 `Runner.run/run_sync/run_streamed` 自动被一个 `trace()` 包裹，其内自上而下：

- `task_span()`：每次 Runner 调用一层；
- `turn_span()`：每个模型轮次一层；
- `agent_span()`：每个 Agent 活跃期一层（记录 Agent 名、工具、交接关系、输出类型）；
- `generation_span()`：每次模型生成（记录输入、输出、模型、token 用量）；
- `function_span()`：每次函数工具调用（记录参数与结果）；
- `handoff_span()`：每次交接（源/目标 Agent）；
- `guardrail_span()`：每次护栏执行（含是否 tripwire）；
- 另有 `response_span()`（底层 Responses 调用）、语音相关的 `transcription_span()` / `speech_span()` 等，及用户可加的 `custom_span()`。

**导出管线。** 全局 `TraceProvider` 创建 trace/span，`BatchTraceProcessor` 批量收集，`BackendSpanExporter` 上送 OpenAI Traces 后台（`platform.openai.com/traces`）。可用 `set_trace_processors()` 换成自定义处理器（如 OpenTelemetry 导出器）。`RunConfig.tracing_disabled` / `set_tracing_disabled(True)` / 环境变量可关闭；`trace_include_sensitive_data=False` 可让 span 不记录敏感载荷（注意：它只影响 trace，不影响事件流本身）。用 `with trace("name", group_id=...)` 可把多次运行收进同一条 trace。

**与事件流的对应关系。** 两者是同一执行过程的两种投影：事件流是「瞬时信号序列」（给 UI 实时消费），trace 是「带时长的区间树」（给事后复盘与成本/延迟归因）。对应锚点：`generation_span` 的区间覆盖从发请求到响应定型的全程，其内部的 raw 增量事件是过程信号，区间结束时对齐 `message_output_created` / `tool_called` 等 item 事件；`function_span` 的起止对齐 `tool_called` → `tool_output` 这一对事件；`handoff_span` 对齐 `handoff_requested` → `AgentUpdatedStreamEvent`；`guardrail_span` 记录每次检查的裁决，与 tripwire 异常中的结果列表互为印证。并行工具在 trace 里是同父的兄弟 span，甘特图上直接看出并发与长尾。

### 为什么丝滑

- **实时与复盘共用一套事实**：UI 时间线和事后 trace 不会各说各话——同一个工具调用在两处以相同的 `call_id` / span 出现，卡顿定位从「用户说卡了」变成「看这条 trace 哪个 span 长」。
- **零配置的归因能力**：哪一轮模型慢、哪个工具长尾、护栏花了多久，默认就有数据；`turn_span` + `generation_span` 的分层能区分「模型在想」与「工具在跑」这两类等待，前端甚至可据此在等待期给出准确文案。
- **批量异步导出不拖慢主流程**：span 写入走批处理器，不阻塞事件流的投递节奏。

### CommercePilot 可移植性评估

- **按模式重写（与既有 Langfuse 集成对齐）**：CommercePilot 已集成 Langfuse（待核：现 span 层级是否覆盖 turn/agent/tool/guardrail 四层、是否与 SSE 事件共享同一 ID 体系）。建议按 SDK 的层级补齐：run → turn → agent → generation/function/handoff/guardrail，并让 SSE 事件携带对应的 `span_id` / `trace_id`，使前端时间线每一行可直达 Langfuse 对应 span。这一项的成本主要是埋点纪律，不是新组件。
- **可直接集成（概念层）**：`group_id` 把多轮任务归组、trace 元数据带业务键（店铺、任务类型）的用法可直接套用到 Langfuse 的 session/metadata 设计。
- **不适用**：上送 OpenAI Traces 后台的默认导出器与 CommercePilot 的自托管诉求不符；SDK 的可替换处理器设计恰好说明应走自有导出（Langfuse/OTel），不必引入其后端。

---

## 6. 结构化输出：`output_type` 与流式部分解析

### SDK 怎么做

**声明与校验。** `Agent(output_type=MyModel)` 接受 Pydantic 模型、dataclass、`TypedDict` 等可被 `TypeAdapter` 包装的类型。SDK 内部用 `AgentOutputSchema`（`src/agents/agent_output.py`，实现 `AgentOutputSchemaBase`）封装：由类型生成 JSON Schema（默认严格模式，`strict_json_schema=True`，需符合 OpenAI 结构化输出支持的子集），随模型请求以 Responses 的文本格式约束下发；模型返回后，`process_model_response` / 最终输出判定阶段调用 `validate_json()` 解析并校验，成功则 `RunResult.final_output` 是类型化实例，失败则抛校验类错误——**不会产出半填充对象**，运行以错误收尾（应用层可捕获后带错误原因重试）。非对象类型（如 `list[...]`）会被包装成对象 Schema 再解包。传 `AgentOutputSchema(MyClass, strict_json_schema=False)` 可放宽严格约束；子类化 `AgentOutputSchemaBase` 可完全自定义 Schema 与解析。无 `output_type` 时最终输出为纯文本字符串，最终输出判定为「文本消息且无工具调用/交接」。

**流式下的部分解析——SDK 不提供。** 这是需要说清的边界：`run_streamed` 下，结构化输出的 JSON 以 `response.output_text.delta` 碎片形式到达，一个字段可能被切在多个事件里、一个事件也可能含多个字段的片段；SDK 不在事件流里附带「部分解析后的对象」。官方建议是：等流成功结束且无待审批项后，从校验通过的 `result.final_output` 中挑选要展示的字段；`message_output_created` 的 item 携带的是完整定型内容。想要「字段逐个浮现」的 UI，应用层需自行累积增量并用容错 JSON 解析器做部分解析，且要意识到未校验的部分内容可能被最终结果推翻。

### 为什么丝滑

- **不确定性在边界收口**：要么拿到完全合规的类型化对象，要么拿到明确的校验错误，下游代码永远不需要对半成品做防御性解析。对流程体验的意义是：UI 渲染结构化卡片时不会出现字段缺失导致的布局跳动或空洞。
- **判定与生成同轮完成**：结构化输出的校验发生在该轮 turn 解析内，通过即 `NextStepFinalOutput`，不额外增加一轮模型往返（除非校验失败需重试）。

### CommercePilot 可移植性评估

- **按模式重写**：CommercePilot 的规划/Decider 两级模型与结构化结论（待核：现结构化输出的校验失败如何处理——整轮失败、带因重试、还是降级文本）。借鉴点：① 校验失败时把精确的校验错误回喂模型重试一次（而非直接判死），与 §2 的错误回填哲学一致；② 严格 Schema 优先、放宽需显式声明，避免模型输出形状漂移。
- **按模式重写（前端体验）**：若前端要做「结论卡片字段渐进浮现」，需在服务端做容错部分解析并以独立的「预览」事件下发，明确标注未校验状态，最终以定型事件覆盖——不要把未校验 JSON 直接当正式结论渲染。SDK 的克制（不提供部分解析）提示了这条风险边界。
- **不适用**：Responses API 的严格结构化输出约束依赖供应商支持；CommercePilot 的多供应商模型层需在适配层做等价约束（JSON mode + 本地校验 + 重试），模式可借、实现自理。

---

## 7. 会话状态管理：Session、RunState 与 interruptions

### SDK 怎么做

**Session：跨运行的对话历史。** `Session` 是协议接口（`src/agents/memory/`），核心方法 `get_items()` / `add_items()` / `pop_item()` / `clear_session()`；内置 `SQLiteSession`，另有 Redis、SQLAlchemy、OpenAI Conversations 等实现。把 `session=` 传给 Runner 后：运行前自动取历史并拼到本轮输入之前，运行后自动把本轮新 item（用户输入、助手消息、工具调用与结果）写入会话，调用方无需手动 `result.to_input_list()` 拼接（手动模式仍保留：`RunResultBase.to_input_list()` 返回可直接喂给下一轮的输入列表）。`RunConfig.session_input_callback` 可自定义「历史 + 新输入」的合并方式；`SessionSettings(limit=...)` 控制取回历史的条数。Session 与服务端托管延续（`conversation_id` / `previous_response_id` / `auto_previous_response_id`）互斥，同轮只能选一种。

**Interruptions：审批暂停是一等状态。** 工具以 `needs_approval=True`（或按调用判定的异步函数，参数不可检时 fail-closed）声明需审批；托管 MCP 用 `require_approval`。流程：

1. 模型发出工具调用，Runner 评估审批规则；
2. 若 `RunContextWrapper` 中已有该调用的既存决定（如先前的 `always_approve`），直接放行不再打扰；
3. 否则运行暂停，`next_step = NextStepInterruption`，结果的 `interruptions` 列表给出 `ToolApprovalItem`（含 `agent.name`、`tool_name`、`arguments` 等）；
4. 调用方 `result.to_state()` 得到 `RunState`，对每个中断项 `state.approve(item)` / `state.reject(item, rejection_message=...)`（可带 `always_approve` / `always_reject` 形成粘性决定），再 `Runner.run(agent, state)` 或 `Runner.run_streamed(agent, state)` 以原始顶层 Agent 恢复；
5. 恢复后从暂停点继续（已批准的工具执行、结果回填、后续轮次照常），若再遇需审批调用则再次暂停。拒绝时模型收到拒绝消息，可改道处理。

流式下同一流程成立：先把 `stream_events()` 消费到结束，再看 `interruptions`，恢复时用 `run_streamed` 继续流式输出。嵌套 `as_tool` 内的中断会冒泡到外层运行的 `interruptions`，在外层 `RunState` 上统一裁决。若暂停期间用户发来新输入，可用 `state.add_input(...)` 把输入暂存，恢复时 Runner 在下一次模型调用前接纳它。恢复时应传同一个 session（或同 ID 同后端的实例），且不要在暂停未决时用同一 session 开新运行（会把消息插进工具调用与结果之间，破坏配对）。

**RunState：可序列化的运行快照。** `RunState`（`src/agents/run_state.py`）快照了恢复所需的全部状态：当前 Agent、已生成 item、模型响应、用量、trace 信息、审批决定、上下文等，并带 Schema 版本号（`CURRENT_SCHEMA_VERSION`）做兼容管理。`state.to_json()` / `state.to_string()` 序列化存入数据库或队列，`await RunState.from_json(agent, data)` / `from_string(...)` 在另一进程/数天后恢复。序列化选项：`context_serializer` / `context_deserializer` 自定义上下文编解码、`strict_context=True` 强制上下文可序列化、`context_override` 恢复时替换上下文（避免持久化敏感数据）。官方明确警告：快照不自带认证，`from_json/from_string` 不校验提交者身份，只能反序列化可信存储中的快照；长时审批应把 Agent 定义/SDK 版本标记与快照一同存储，恢复时用匹配版本。另有程序化审批回调（如部分工具类型的 `on_approval` 类钩子）可在代码内直接裁决而不暂停，适合规则明确的场景。

### 为什么丝滑

- **暂停不是异常、恢复不是重跑**：审批等待期间运行状态完整落盘，用户隔多久批复都不影响流程；恢复后从断点继续，已执行的工具不重跑、已生成的文本不重发，体感上是「流程停在审批卡上，点完继续走」，而不是「重新开始」。
- **粘性决定减少打扰**：`always_approve` 让同类低风险调用后续自动放行，且决定随快照持久化、跨进程有效——审批负担随使用递减。
- **历史管理零样板**：Session 自动拼历史、自动落盘，应用层不必在每轮手动搬运 item 列表，也就少了「拼错顺序导致模型失忆」一类隐性卡顿。
- **中断信息结构化**：`ToolApprovalItem` 带齐工具名、参数、所属 Agent，前端审批卡可直接渲染，无需回查运行内部状态。

### CommercePilot 可移植性评估

- **按模式重写（高价值，与既有写审批对齐）**：CommercePilot 已有写审批机制（待核：审批暂停时运行状态如何保存、恢复时是否从断点续跑还是整轮重跑、决定是否有粘性）。建议对照 RunState 模式补齐三点：① 暂停点快照显式建模（当前专家/阶段、已生成证据与 item、待批工具调用、已做决定），存 PG 并带版本号，恢复时校验版本兼容；② 审批决定结构化回填（拒绝时带理由给模型改道，而非仅终止）；③ 同类低风险写操作支持「本任务内总是允许」的粘性决定，减少重复打扰——但涉及真实店铺写操作时粘性范围须保守（建议仅限单任务、单工具、单参数形态）。
- **按模式重写**：Session 的「运行前拼历史、运行后落盘」与 `session_input_callback` 的合并钩子，可对应 CommercePilot 的任务上下文组装：把「历史证据 + 本轮输入」的合并做成单一可测的函数，而不是散落在各专家调用处。
- **可直接集成（设计层）**：快照不认证的安全警告同样适用：CommercePilot 的审批恢复接口必须校验快照归属与完整性（任务归属、签名/版本号），不能信任客户端回传的状态。
- **不适用**：SQLiteSession 等具体实现与 CommercePilot 的 PG 持久化不匹配，只借协议形状（get/add/pop/clear 四个操作）即可。

---

## 8. 模型流式：delta 如何转成 SDK 事件；max_turns 与循环终止

### SDK 怎么做

**模型边界。** `Model` 抽象类（`src/agents/models/interface.py`）定义两个核心方法：`get_response(...) -> ModelResponse`（整包）与 `stream_response(...) -> AsyncIterator[TResponseStreamEvent]`（流式），入参统一含 `system_instructions`、Responses 格式的 `input` item 列表、`ModelSettings`、工具列表、输出 Schema、handoffs、追踪参数及 `previous_response_id` / `conversation_id` 等。默认实现 `OpenAIResponsesModel` 调 Responses API；另有 Chat Completions 适配、LiteLLM / any-llm 桥接等在边缘做格式转换，循环本体始终说 Responses item 语言。

**delta 到事件的转换管线（流式一轮的完整时序）。**

1. Runner 调 `model.stream_response(...)`，逐个拿到 Responses 流事件（`response.created` → `response.output_item.added` → `response.output_text.delta` / `response.function_call_arguments.delta` / `response.reasoning_summary_text.delta` 等 → `response.output_item.done` → `response.completed`）；
2. 每个原始事件被原样包装为 `RawResponsesStreamEvent(data=...)` 入队——不加工、不合并、不延迟，首个 delta 到达即可上屏；
3. 同时 Runner 在内部累积这些事件，重建本轮的 `ModelResponse`（输出 item 列表 + 用量 + `response_id`）；
4. 流结束后 `process_model_response()` 把 `ModelResponse` 分类解析为 `ProcessedResponse`（新 item、待执行的函数工具调用、handoff 调用、MCP 审批请求等分类清单）；
5. `execute_tools_and_side_effects()` 执行副作用：先为每个定型 item 发 `RunItemStreamEvent`（如 `tool_called`、`message_output_created`），工具并发执行（§2），完成后发 `tool_output`；交接则发交接三段事件（§3）；
6. 依据 `next_step` 决定再跑一轮（把工具结果拼进输入调下一次 `stream_response`）、交接、产出最终输出或暂停审批。最终输出时跑输出护栏（§4），随后会话持久化与收尾，队列投哨兵，`stream_events()` 结束。

非流式路径只是把第 1–3 步换成 `get_response()` 整包返回，后续管线完全相同——这是 SDK 的重要一致性：流式与非流式不是两套逻辑。

**终止条件。** 循环在四种情形下结束：① `NextStepFinalOutput`（模型给出符合 `output_type` 的最终输出，或无 `output_type` 时给出纯文本且无工具/交接调用；`tool_use_behavior` 为 stop 类时工具结果直接成最终输出）；② `NextStepInterruption`（暂停审批，结果带 `interruptions`，属「未完成」而非失败）；③ 超过 `max_turns`（默认 `DEFAULT_MAX_TURNS = 10`，以模型轮次计、不以 token 计；超限抛 `MaxTurnsExceeded`，异常 `run_data` 保留已完成结果，v0.8.0 起支持 max_turns 错误处理器做兜底产出）；④ 护栏 tripwire 或不可恢复异常（§4）。`ModelSettings` 另提供单次调用级控制：`timeout` 约束每次尝试的完整时长（流式/非流式均适用）、`retry` 策略让 Runner 对失败的模型调用按策略重试（与 OpenAI 客户端自身的 HTTP 重试叠加时需注意总尝试数）。`Runner.run` 还支持 `previous_response_id` / `conversation_id` 的服务端延续，跳过本地历史拼装。

### 为什么丝滑

- **首字延迟最小化**：raw 事件零加工直达队列，模型吐第一个字用户就看到，中间没有「攒够一段再发」的缓冲层。
- **增量与定型双轨并行**：累积重建 `ModelResponse` 的工作与事件投递同步进行，定型事件（工具调用完整参数等）在流结束瞬间即可发出，不额外等待。
- **终止可预期**：`max_turns` 给无限工具循环兜底，且超限不是静默截断——异常带已完成数据，应用可渲染「已完成的部分 + 继续按钮」；暂停审批与失败严格区分，UI 不会把「等你批」误报为「出错了」。
- **流式/非流式同构**：同一套 turn 解析逻辑保证两种模式行为一致，调试非流式得到的行为结论可迁移到流式。

### CommercePilot 可移植性评估

- **按模式重写**：模型适配层统一产出「增量事件 + 累积定型」双轨：增量即时转发 SSE，定型后发语义事件；不同供应商（规划模型、Decider 等，待核其流式支持程度）在适配层抹平差异，循环层只认统一事件类型。
- **按模式重写**：`max_turns` 式的轮次预算 + 超限兜底产出，可与 CommercePilot 既有的看门狗/路线引擎组合：轮次预算管「模型自循环」类失控，看门狗管「无事件静默」类失控，路线引擎管「单路不通」类绕行，三者分工明确（待核：现是否有等价的轮次预算，还是只靠看门狗与超时）。
- **按模式重写**：单次模型调用的 `timeout` + Runner 级重试策略值得借鉴为模型层的标准配置，避免某次调用挂死拖住整条流；重试时应发「正在重试」类事件保持 UI 活性，而不是静默等待。
- **不适用**：`previous_response_id` / `conversation_id` 服务端延续绑定 OpenAI 平台，CommercePilot 的自托管多供应商架构应继续用本地历史管理（§7 的 Session 模式）。

---

## 9. 对照表：SDK 机制 → CommercePilot 现状差距

> CommercePilot 现状基于任务给定事实：后端有 `agent_events.py` 事件流 + SSE、15s 心跳、两级模型（规划 + Decider）、Critic 终审门禁、写审批、路线引擎 `agent_routes.py`、看门狗 10s sweep、前端 `runReducer.ts`。每行「现状」均需对照代码复核，标注。

| # | SDK 机制 | CommercePilot 现状 | 差距与建议 |
|---|---|---|---|
| 1 | 三类事件分层：raw 增量 / run item 定型 / agent 更新，统一队列定序 | 有 `agent_events.py` + SSE 事件流；事件是否区分「模型文本增量」与「item 定型」两层未知 | 若只有阶段级事件，补增量层是体感收益最大的一项；定型事件应成为 `runReducer.ts` 状态翻转的唯一依据，避免前端靠文本猜状态 |
| 2 | `message_output_created` 多段中间消息语义 + 「SDK 事件留服务端、转发前审查」纪律 | SSE 直接面向前端；中间消息与最终结论的区分方式未知 | 明确中间消息的展示策略；工具参数/结果类事件转发前端前做脱敏与裁剪，只发进度语义 |
| 3 | 消费到迭代器结束才算完成；`cancel(mode="after_turn")` 干净停止 | 有 15s 心跳保活；客户端断开时后台 run 的取消与清理语义未知 | 补「断开即取消 + 等待清理」的显式路径；完成判定与后台收尾（落盘、记账）对齐后再发终局事件 |
| 4 | 同轮多工具并发执行（批执行器），失败取消兄弟并限时清理 | 工具执行并发度未知；路线引擎负责跨轮绕行 | 补同轮并发：独立查询类工具并行跑，延迟取最大值；失败语义分级（整批取消 vs 部分成功保留）需显式定义 |
| 5 | `failure_error_function`：工具错误默认转模型可见文本，模型自愈；`None` 才 fail-fast | 工具异常处理方式未知；已有「证据不足先诊断补数」的规则 | 把错误回填做成工具层默认：参数错回填约束、数据缺口回填结构化缺口信息触发补数、不可恢复才终止并出行动卡 |
| 6 | 工具进度走上下文队列独立通道，结果仍是单值回填 | 长工具执行期间前端靠 15s 心跳感知活性（推测） | 长工具（爬取、批量拉数）周期性发进度事件（已处理 N/M、当前来源），心跳只兜底不承载进度 |
| 7 | Handoff 三段事件（requested/occured/agent_updated），交接不重连 | 多专家协作 + Critic 终审；专家切换是否有显式事件未知 | 专家开始/完成/控制权变化一律发显式事件，前端时间线据此渲染；专家上下文按职责裁剪证据子集（input_filter 思想） |
| 8 | 输入护栏默认与主模型并行，阻塞模式可选；tripwire 异常带完整已完成检查结果 | Critic 终审门禁（串行终审，推测）；拦截后的事件形态未知 | 确定性校验（证据完整性、引用覆盖）与结论生成并行预检，Critic 只做裁决；拦截时发结构化「原因 + 已完成项 + 修复入口」事件 |
| 9 | 输出 tripwire 时被拒输出不进会话，工具痕迹脱敏占位保留回放有效性 | 被拒结论的落盘策略未知 | 被拒候选结论不写记忆/会话正文，仅保留脱敏执行痕迹供复盘，避免污染后续轮次 |
| 10 | Trace 层级 run→turn→agent→generation/function/handoff/guardrail，事件与 span 同源 ID | 已集成 Langfuse（据项目记忆）；span 层级与 SSE 事件的 ID 对应关系未知 | 补齐 turn 层与 guardrail 层 span；SSE 事件携带 span_id，前端每行时间线可直达 Langfuse |
| 11 | `output_type` 严格 Schema 校验，失败抛错不产半成品；流式不提供部分解析 | 两级模型（规划 + Decider）产出结构化结论；校验失败处理未知 | 校验失败带精确错误回喂重试一次；前端若做字段渐进浮现，须走服务端容错解析 + 「预览未校验」标注，定型事件覆盖 |
| 12 | `RunState` 快照暂停/恢复：断点续跑、粘性决定、版本化序列化 | 有写审批；暂停状态保存与恢复粒度未知 | 审批暂停做显式快照（阶段、证据、待批调用、已做决定）存 PG 并带版本；拒绝带理由回填模型改道；低风险写操作支持单任务内粘性批准 |
| 13 | Session 自动拼历史/落盘，合并钩子 `session_input_callback` | 任务上下文组装方式未知 | 把「历史 + 本轮输入」合并收敛为单一可测函数，专家调用统一经此组装 |
| 14 | `max_turns` 轮次预算（默认 10）+ 超限带已完成数据兜底；模型调用 timeout + Runner 级重试 | 有看门狗 10s sweep 管静默失控；轮次预算与模型重试策略未知 | 三件套分工：轮次预算防自循环、看门狗防静默、路线引擎防单路不通；模型重试时发「重试中」事件保持 UI 活性 |
| 15 | 流式/非流式共用同一 turn 解析管线 | SSE 流式路径与非流式（批处理/评测）路径是否同构未知 | 抽共用 turn 解析层，流式只是多一层事件投递，避免两条路径行为漂移 |

### 优先级建议（按体感收益 / 改造成本排序）

1. **P0 — 事件双粒度补齐（行 1、6）**：增量层 + 工具进度事件，直接决定「丝滑感」，改动集中在事件层与前端 reducer。
2. **P0 — 工具错误回填默认化（行 5）**：把「失败即断流」改为「失败给模型改道机会」，与既有补数规则天然衔接。
3. **P1 — 同轮工具并发（行 4）**：纯延迟收益，需先定义部分失败语义。
4. **P1 — 审批快照断点续跑（行 12）**：写审批体验从「重跑」变「续跑」，改动在状态层。
5. **P1 — Critic 并行预检 + 结构化拦截事件（行 8、9）**：缩短尾部等待、拦截有交代。
6. **P2 — Trace 与事件同源 ID（行 10）、轮次预算（行 14）、流式/非流式同构（行 15）**：可观测与健壮性长线。

### 借鉴方式总判

- **可直接集成**：几乎没有整块可搬的代码——SDK 的循环与 Responses item 数据模型深度耦合，CommercePilot 是 LangGraph 编排 + 多供应商模型 + PG 持久化的既有架构，引入 SDK 本体会造成双运行时。MIT 许可证的价值在于：其事件命名、状态机形状、批执行器与快照设计均可合法借鉴重写，无需顾虑许可。
- **按模式重写**：本文 §1–§8 的绝大多数机制属此类——借契约与语义（事件分类、NextStep 四状态、错误回填、并行护栏、RunState 快照、span 层级），在 CommercePilot 自有栈内实现。
- **不适用**：Responses API 原始事件透传、服务端托管会话（`conversation_id`）、OpenAI Traces 后台、托管工具（hosted tools）——均为平台绑定项，CommercePilot 应以自有等价物替代。

---

## 附：主要来源

- Streaming（官方文档）：https://openai.github.io/openai-agents-python/streaming/
- Guardrails（官方文档）：https://openai.github.io/openai-agents-python/guardrails/
- Human-in-the-loop（官方文档）：https://openai.github.io/openai-agents-python/human_in_the_loop/
- Streaming events API 参考：https://openai.github.io/openai-agents-python/ref/stream_events/
- Handoffs API 参考：https://openai.github.io/openai-agents-python/ref/handoffs/
- Agent output API 参考：https://openai.github.io/openai-agents-python/ref/agent_output/
- Model interface API 参考：https://openai.github.io/openai-agents-python/ref/models/interface/
- Models（官方文档）：https://openai.github.io/openai-agents-python/models/#runner-managed-retries
- Tracing（仓库文档）：https://github.com/openai/openai-agents-python/blob/main/docs/tracing.md
- Sessions（仓库文档）：https://github.com/openai/openai-agents-python/blob/HEAD/docs/sessions/index.md
- v0.8.0 发布说明（HITL、同步工具线程卸载、并行护栏取消修复）：https://github.com/openai/openai-agents-python/releases/tag/v0.8.0
- 源码级结构参考：https://woaitqs.fun/research/openai-agents-python.html ；工具执行管线参考：https://leeroopedia.com/index.php/Implementation:Openai_Openai_agents_python_Execute_Tools_And_Side_Effects

> 版本注记：SDK 迭代较快（文档含 0.24–0.27 区间的新特性，如 handoff 输入护栏、工具护栏预审批检查等），落地借鉴时以当时最新文档为准；本文描述的事件名、状态机与队列模式在多个版本间保持稳定。
