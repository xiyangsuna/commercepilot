# Agent Harness 对标重构研究：让模型思考过程可见、让循环由模型驱动

> 服务对象：CommercePilot（FastAPI + React，SSE 事件流，电商多 Agent 产品）
> 研究日期：2026-12-18
> 触发问题：用户实测反馈「问问题时 Agent 没有可见的模型思考过程就直接给结果」，要求对标 Codex 前后端、Qoder Agent SDK、better harness 等重构 Agent 循环。
> 与既有研读的关系：本文是增量研究，不重复 `docs/research-codex-smoothness.md`（Codex 丝滑度机制全量）与 `docs/research-agents-sdk-smoothness.md`（Agents SDK 丝滑度全量）已覆盖的内容；既有结论直接引用，本文只补「循环结构 / 思考可见性 / 工具结果回喂 / 上下文管理」四个维度在 harness 层面的增量，以及 Qoder 流式可行性的新证据。借用决策只给建议，不直接改 `docs/borrow-list.md`。
> 方法：研读官方文档与公开源码（Codex GitHub 仓库、Qoder 官方 SDK 文档与 PyPI 包页、OpenAI Agents SDK 官方文档、Claude Code/Agent SDK 公开资料、OpenHands/SWE-agent/Aider 公开源码与论文），并对照本机 qodercli 1.1.111 的 `--help` 输出与 CommercePilot 现有代码（`backend/app/agents/llm_client.py`、`model_providers.py`、`agent_supervisor.py`、`agents/loop_engine.py`）。

---

## 0. 核心结论（先说答案）

### 0.1 用户看不到思考过程的根因：三层叠加，全部可定位到代码

| # | 根因 | 代码证据 | 效果 |
|---|---|---|---|
| 1 | **Qoder 被归类为非流式 provider**，流式接口对它只发「等待」状态和最终结果，不产生任何 delta | `llm_client.py:56` `NON_STREAMING_PROVIDERS = {"qoder", "claude_code", "muse_bridge"}`；`chat_stream()` 非流式分支只 yield `status(waiting)` → 整包 `chat()` → `final` | 规划期 56–61s 内前端只能靠 4s 心跳 + 确定性阶段摘要（`_stage_summary`）撑场面，用户看到的是「系统在转」而不是「模型在想什么」 |
| 2 | **Qoder 调用用 `-o json` + `communicate()` 整包等待**，子进程 stdout 在进程退出前不被逐行消费 | `model_providers.py:1170` 命令为 `-p <prompt> -o json`；`_run_subprocess()` 用 `proc.communicate(timeout=...)` 一次性读完 | 即使 qodercli 内部在流式生成，CommercePilot 也把增量全部攒到进程结束才拿到——流式能力被接入方式主动丢弃 |
| 3 | **主循环不是模型驱动的 think→tool→observe 循环，而是「一次规划 JSON → 确定性执行计划步骤」** | `agent_supervisor.py` 的规划路径：`emit_llm_stream()` 拿一次模型输出 → 解析为计划 JSON → 校验/修复 → 按计划逐步执行工具；`reasoning.delta` 只在真流式 delta 存在时才发，且把文本 delta 直接当 reasoning 发（`agent_supervisor.py:791-800`） | 模型只在「出计划」和「出结论」两个点上出现，中间每一步「为什么调这个工具、看到结果后怎么想」没有模型参与，自然也没有思考过程可展示。`agents/loop_engine.py` 里其实有一套模型驱动工具循环（`chat_json` + `tool_calls` + 步数缰绳），但它不是工作台主路径 |

**一句话：不是前端没画思考，而是后端在 Qoder 路径上根本没有产生思考增量，且循环结构决定了模型大部分时间不在场。** 对标对象（Codex / Claude Code / Qoder SDK）的共同点恰恰是：模型在循环里每一步都重新采样，思考、工具意图、工具结果观察全部以事件流形式实时上屏。

### 0.2 Qoder 流式结论（详见第 3 节）

**可用（两条路线，推荐分两步走）。** 官方 Qoder Agent SDK 存在且完整：TypeScript `@qoder-ai/qoder-agent-sdk`、Python `qoder-agent-sdk`、Java `com.qoder.sdk:qoder-agent-sdk` 三语言齐备，Python 包在 PyPI 已发布到 1.0.17 一带（本研究打开的包页为 1.0.16，搜索索引显示 1.0.17）。SDK 通过本地 qodercli 子进程的 JSONL 双向协议工作，开启 `include_partial_messages` 后可拿到 `stream_event` 增量：`text_delta`（文本）、`thinking_delta`（推理）、`input_json_delta`（工具参数）三类，正是用户要的「可见思考过程」。CLI 本身也支持 `-o stream-json` 逐行 JSON 消息流。

需要实测确认的两点（文档未完全承诺）：① 目标模型（如 Ultimate/Qwen 系列）在当前账号下是否真发 `thinking_delta`；② 纯 CLI `-o stream-json` 是否包含 token 级 partial 事件，还是只有消息级事件（第三方适配器的做法暗示默认是消息级，token 级 partial 是 SDK 模式的显式开关）。

### 0.3 对标重构的方向（一句话）

把主循环从「计划先行、确定性执行」改为 **Codex/Claude 式的模型驱动循环**：`组装上下文 → 模型流式采样（思考增量/文本/工具调用增量）→ 权限门 → 工具执行 → 结果作为 observation 回喂 → 模型再采样`，计划降级为模型用 `update_plan` 工具维护的可见待办（而不是执行前的一次性 JSON 契约）；CommercePilot 既有的证据硬门、预算缰绳、路线引擎、Critic 不丢，改造成循环的「缰绳与观察者」：证据门校验 observation、路线引擎在模型卡住时介入、Critic 做终局裁决。Qoder 接入先走 CLI `stream-json` 逐行消费（小步、保契约），再评估 Python SDK + 进程内 MCP 工具桥（大步、真循环）。

---

## 1. Codex harness 增量（循环结构视角）

> 既有 `research-codex-smoothness.md` 已全量覆盖 app-server 协议、Item 生命周期、steer/interrupt、审批、压缩、重试与 TUI 渲染。本节只补它没有展开的「模型驱动循环本体」：循环长什么样、工具结果以什么格式回喂、上下文如何截断、前端如何呈现 reasoning。

### 1.1 循环本体：`run_turn` 是「采样—派发—回喂—再采样」的 while 循环

Codex 核心（`codex-rs/core/src/session/turn.rs` 的 `run_turn`）的循环骨架可以概括为：

```
loop {
    构建请求：instructions + history（已完成 item 序列）+ tools 定义
    流式采样：逐个接收 ResponseEvent
        ├─ 文本增量 → agentMessage item 的 delta
        ├─ 推理摘要增量 → reasoning item 的 summaryTextDelta
        └─ 工具调用 item 完成（OutputItemDone）→ 立即落盘 + 后台 spawn 执行（流式重叠）
    等待在飞工具全部落盘（FuturesOrdered 按发出顺序收集）
    排空 pending_input（steer 在此边界注入）
    if 模型不再请求工具 && 无 pending_input { break }
    // 否则把工具输出 append 进 history，回到循环顶部再采样
}
```

与 CommercePilot 现状的关键差异有三：

1. **工具选择者是模型本身**。没有「规划器先产出完整计划、执行器照单执行」的两段式；模型在每次采样中自己决定下一步调什么工具（或直接回答）。计划（`update_plan` 工具）是模型在循环中维护的一个普通工具调用产物，只用于向用户展示进度，不构成执行契约——模型可以随时改计划，改计划本身就是一次工具调用事件。
2. **循环的终止条件由模型输出决定**：一次采样若不再产生工具调用（且无 steer 待处理），turn 结束。harness 只提供缰绳（步数/token 预算、中断、审批），不预先决定步数。
3. **每一步的「思考」天然可见**：每次采样先产出 reasoning item（摘要增量流），再产出工具调用或文本。用户看到的节奏是「想一想 → 调工具 → 看结果 → 再想一想」，这正是用户期望的体感。

### 1.2 工具结果回喂格式

- 工具调用以结构化 item 落盘（`function_call` / `local_shell_call` 等，带 `call_id`）；工具结果以配对的 `function_call_output { call_id, output }` item 追加进 history，下一次采样的输入即包含它。**配对不变量**：每个已落盘的调用必有输出，中断/取消时合成 `"aborted"` 类输出兜底（既有报告第 5 节已述）。
- **输出截断在回喂前发生**：大输出（长命令日志）在写入 history 时按 token 预算截断（保留头尾、标注截断），完整输出仍在 UI 事件与 rollout 中可查——即「给模型看的」与「给用户看的」是两份不同粒度的副本。这与 CommercePilot 已有的 `compress_result`（结构感知压缩）思路同源，Codex 的增量经验是：截断策略应是 harness 的固定管线一站，而不是各工具自理。
- 工具结果回喂时不做自然语言包装——就是结构化输出本身。模型对「工具失败」的感知来自输出内容（如退出码、stderr），harness 不额外生成「失败提示词」；但错误类输出会被格式化为模型可读的简洁文本（类比 Agents SDK 的 `failure_error_function`，见第 4 节）。

### 1.3 上下文管理增量

既有报告第 7 节已述 90%/95% 双阈值与远程/本地两条压缩路径。补三点循环视角的细节：

- **history 只由已完成 item 构成**：delta 永不进 history；半截 item 在流断裂/中断时直接丢弃，下一轮采样基于「已完成项 + 已落盘工具输出」重建。这保证了循环每一步的输入都是干净的结构化序列，而不是半截文本。
- **压缩发生在采样边界**：turn 前、工具步后、或轮间（post-turn 模式），永不在一次采样中途切。压缩产物保留用户消息原文，只压模型与工具产出。
- **前缀稳定性是刻意的**：工具结果按模型发出顺序落盘（而非完成顺序）、压缩复用相同工具与指令，都是为了让 history 前缀逐轮不变，最大化服务端提示缓存命中——循环的每一步都为下一次采样的首 token 延迟服务。

### 1.4 前端如何呈现 reasoning 与工具进度

- **reasoning 是独立 item 类型**，有自己的 `item/started → summaryTextDelta* → item/completed` 生命周期；UI 把它渲染为可折叠的「思考」区块，流式期间展开、完成后可折叠。呈现的是**推理摘要**（模型产出的可读摘要文本，`summary` 参数控制粒度），不是原始思维链——这与 CommercePilot「只呈现执行摘要、不展示原始思维链」的既有红线一致。
- **phase 区分**：`agentMessage` 带 `commentary`（中途汇报）/`partial_answer`/`final_answer` 三阶段，UI 据此分层：commentary 弱化呈现、final 突出。模型被鼓励「先说一句打算干什么，再调工具」，这句 commentary 就是用户感知到的「它在想」。
- **工具进度**：工具 item 在参数流尚未结束时就以 `item/started` 上屏占位（带人话化的 `commandActions`），输出以 `outputDelta` 流式回显，终态带耗时。长工具从「决定调用」那一刻起全程可见。

**对 CommercePilot 的增量启示**：既有借用清单已落地 Item 三段生命周期、reasoning.delta/completed 事件与双区渲染（见 borrow-list「思考链连贯性轮」），缺的不是事件契约，而是**循环里没有模型逐歩采样来产生这些事件**。事件层已备好，循环层是本次重构的主战场。

---

## 2. CommercePilot 现状循环 vs 模型驱动循环（对照）

| 维度 | CommercePilot 现状（主路径） | Codex/Claude 式模型驱动循环 |
|---|---|---|
| 循环形态 | 一次规划调用产出计划 JSON → 校验/修复 → 按计划确定性执行 → 反思/补查 → 结论 | while 循环：每一步模型采样决定下一步动作，工具结果回喂后再采样 |
| 工具选择者 | 规划模型（计划期一次决定）+ decider 小步判断 + 路线引擎 | 模型在每次采样中自主选择；harness 只做权限门与预算缰绳 |
| 思考可见性 | Qoder 路径无增量（非流式归类 + 整包等待）；只有阶段心跳与事后反思事件 | 每步 reasoning 摘要增量实时上屏，commentary 汇报意图 |
| 计划的角色 | 执行契约（步骤、预算分配、依赖校验） | 模型维护的可见待办（`update_plan` 工具），可随时改 |
| 结果回喂 | 工具结果进证据池，下一轮规划/反思时以证据包形式注入 | 工具输出作为 observation 直接 append 进对话历史，下一次采样即见 |
| 卡住时怎么办 | 路线引擎生成替代路线（确定性） | 模型看到失败 observation 后自选换路；harness 另有 stuck 检测兜底 |
| 确定性保障 | 数值全由确定性服务计算、证据硬门、预算账本（强项） | 靠权限门/沙箱/审批；数值正确性靠工具本身（弱项，电商场景不可丢） |

**重构不是推倒重来**：CommercePilot 的确定性服务层、证据硬门、预算账本是电商场景的立身之本，模型驱动循环必须把它们保留为工具实现与缰绳层；要换的是「谁决定下一步」——从计划契约换成模型采样，计划退化为展示层待办。

---

## 3. Qoder Agent SDK 与流式可行性（重点）

### 3.1 官方 SDK 全景：三语言齐备，定位是「Qoder harness 的 SDK 化」

Qoder 官方文档明确：Agent SDK 把 Qoder 产品家族背后的 harness（任务规划、工具调用、上下文与会话管理、权限控制、长短期记忆）以 SDK 形式开放，可嵌入 TypeScript、Python、Java 应用。

| 语言 | 包名 | 运行时要求 | 入口 |
|---|---|---|---|
| TypeScript | `@qoder-ai/qoder-agent-sdk`（npm） | Node.js 18+ | `query()` 返回异步消息迭代器 |
| Python | `qoder-agent-sdk`（PyPI，另有 CN 变体 `qodercn-agent-sdk`） | Python 3.10+ | `query()` 单次 / `QoderSDKClient` 长连接会话 |
| Java | `com.qoder.sdk:qoder-agent-sdk`（Maven Central） | JRE 8+ | `QoderClient.query()` / `openSession()` |

架构上三者一致：**SDK 是应用面 API，qodercli 是 agent 运行时**。SDK 拉起本地 qodercli 子进程，经 stdin/stdout 上的 JSONL 双向协议通信：应用侧发用户消息与控制请求（初始化、中断、权限裁决、hook、进程内 MCP 调用），qodercli 回 system/assistant/task/hook/result 消息，开启 partial 后另有流式增量事件。TS/Python 包自带兼容版本的 qodercli 运行时（Python 平台 wheel 约 68–98MB，内含 CLI），也可用 `cli_path` 指定本机已装的 qodercli（如本项目 `~/workspace/tools/qoder` 的 1.1.111）。鉴权三选一：PAT（`QODER_PERSONAL_ACCESS_TOKEN`，与现接入一致）、Service Account、本地 qodercli 登录态；凭据经一次性临时载荷传递，不进消息流。

这纠正了 borrow-list 与 model-providers.md 中的旧结论（「官方 SDK qoder-agent-sdk 面向 Agent 会话不适用单步 chat，故用 CLI 脚本面」）：该结论在「SDK 只有会话面」时成立，但现行 SDK 支持 `max_turns=1` 的单次 `query()`、工具集收窄（`tools`/`disallowed_tools`）与系统提示定制，单步 chat 契约可以用 SDK 模拟；而更重要的是，SDK 的会话面恰恰提供了本次重构需要的流式与循环能力，旧结论的取舍前提已经变化。

### 3.2 流式能力证据链

**证据一：SDK 官方「Streaming Output」文档**（docs.qoder.com/cli/sdk/streaming-output）。默认每轮回复以单条完整消息交付；开启 partial messages（TS `includePartialMessages` / Python `include_partial_messages`）后，SDK 以细粒度增量推送：

- `stream_event` + `delta.type === 'text_delta'` → 文本打字机；
- `delta.type === 'thinking_delta'` → 推理过程（`delta.thinking`）单独渲染；
- `delta.type === 'input_json_delta'` → 工具调用参数增量（`delta.partial_json`），可实时渲染模型正在写的工具入参。

**证据二：CLI 官方「Run in Scripts」文档**（docs.qoder.com/cli/run-in-scripts）。无头模式 `--output-format` 三档：`text` / `json`（单个 JSON 对象，当前 CommercePilot 用法）/ `stream-json`（逐行 JSON 消息流，实时消费中间过程）；`--input-format stream-json` 支持经 stdin 持续发送结构化消息。经 stream-json 协议被宿主程序驱动时（如 Agent SDK），确认请求转发给宿主裁决——即 CLI 的 stream-json 正是 SDK 的底层传输。

**证据三：本机 qodercli 1.1.111 的 `--help` 实测**。参数表含 `-o, --output-format`、`--input-format`、`--thinking <mode>`（auto/adaptive/enabled/disabled）、`--thinking-budget <tokens>`、`--reasoning-effort`、`--tools`（`""` 禁用全部内置工具）、`--max-model-request-retries`、`--no-session-persistence` 等，与官方文档一致。现接入已用 `--tools ""` + `--strict-mcp-config` 禁用 Qoder 自有工具面，流式接入可沿用同一安全姿态。

**证据四：第三方适配器实证**。开源项目 open-design 的 Qoder 适配层以 `qodercli -p --output-format stream-json` 调用，解析 `system/init`、`assistant`、`result` 等 JSONL 记录并映射为文本增量事件，保留 result 中的 usage/cost/duration/stop reason。这说明 CLI stream-json 在真实产品中已被用于实时呈现；同时其映射方式（从 assistant 内容块提取文本增量）暗示：**纯 CLI stream-json 的默认粒度是消息级（assistant 消息逐条到达），token 级 partial（thinking_delta 等）是 SDK 模式显式开启 `include_partial_messages` 后的能力**。两条路线的粒度差异需实测确认，见 3.5。

### 3.3 SDK 的循环与治理面（与 CommercePilot 的契合点）

- **循环本体**：qodercli 内部即标准 agent loop——组装上下文（任务+历史+指令+工具定义）→ 流式采样 → 文本直接上屏 / 工具调用先过策略与 hook → 执行（独立调用可并发）→ 结果 append 进历史 → 下一轮；无工具调用或达上限/中断/错误时收尾发 `result`。模型只提议工具调用，执行与否由 qodercli 决定。
- **自定义工具**：Python 用 `@tool()` 装饰器 + `create_sdk_mcp_server()` 把宿主函数暴露为进程内 MCP 工具（全名 `mcp__{server}__{tool}`），handler 为 async 函数，可拿到取消信号（`ToolInvocationContext.signal`）。这意味着 CommercePilot 的工具注册表可以**以进程内 MCP 形式桥接进 Qoder 循环**，工具实现仍在 CommercePilot 进程内执行，证据落库、预算记账不离开宿主。
- **权限回调**：`can_use_tool`（Python）/ `canUseTool`（TS）在每次工具调用前被 SDK 调用，宿主返回 Allow/Deny（可改写输入）；`AskUserQuestion` 也走同一回调。无回调且运行时要求裁决时 SDK **失败关闭**（不自动执行）。这与 CommercePilot 的写审批门天然同构：`can_use_tool` 可直连既有审批引擎（decider 风险分级 + 人工审批卡），Qoder 循环的每一次写工具调用都过 CommercePilot 的门。
- **工具面收窄**：`tools` 决定模型可见的工具集（未列出的不提供给模型），`allowed_tools` 是自动批准名单，`disallowed_tools` 是黑名单。做单步 chat 模拟时可用 `tools=[]`（或 CLI 的 `--tools ""`）+ `max_turns=1`；做真循环时只暴露 CommercePilot 的 MCP 工具，内置文件/shell 工具全部不提供。
- **会话控制**：`QoderSDKClient` 支持多轮、steer（消息优先级 `now` 立即打断当前响应 / `next` 下一合适点 / `later` 等本轮结束）、`interrupt()`、取消排队消息、运行时改权限、后台任务管理、rewind。steer 的三档优先级与 Codex 的 pending_input 边界注入 + instant_interrupt 是同一设计空间的不同实现，可直接映射到 CommercePilot 已有的 steer 语义。
- **上下文与会话**：qodercli 自管活会话状态，接近上限时自动压缩旧历史；会话可持久化并 resume，SDK 另提供外部 `session_store` 协议把 transcript 镜像到宿主存储。注意：压缩是 qodercli 的黑盒行为（细节不可见），CommercePilot 的证据引用链（source+time+hash）不能依赖它——证据仍应由宿主侧工具结果结构化回喂并落库，qodercli 的上下文压缩只影响模型可见历史，不影响宿主证据账本。
- **子代理与 hooks**：`options.agents` 可定义自定义子代理（各自 prompt/工具收窄/maxTurns/effort），经内置 `Agent` 工具委派；hooks（PreToolUse 等）是确定性回调，可拦截/审计。CommercePilot 的专家编排若迁到 Qoder 循环，子代理定义可映射专家角色，但专家间的证据隔离口径需宿主侧另行保障。

### 3.4 两条接入路线对比

| 维度 | 路线 A：CLI `-o stream-json` 逐行消费 | 路线 B：Python SDK `qoder-agent-sdk` |
|---|---|---|
| 改动面 | `model_providers.py` 的 `_run_subprocess` 改为逐行读 stdout 的流式 runner；`llm_client.py` 把 qoder 移出 `NON_STREAMING_PROVIDERS`，`chat_stream` 逐行产出 delta | 新增 SDK 适配层：`query()`/`QoderSDKClient` 驱动，消息映射到既有事件契约；工具经进程内 MCP 桥接，`can_use_tool` 桥接审批引擎 |
| 流式粒度 | 消息级确定可达（assistant 逐条）；token 级 partial（含 thinking_delta）待实测 | 文档承诺 token 级：text/thinking/input_json 三类 delta（`include_partial_messages=True`） |
| 循环归属 | 循环仍在 CommercePilot（单步 chat 契约不变，工具协议仍是提示词 JSON 或宿主循环） | 循环在 qodercli 内（模型自主调 MCP 工具），CommercePilot 退为工具宿主+治理面 |
| 工具协议 | 维持现提示词 JSON 协议（模型输出 `{"tool_calls":[...]}` 由宿主解析） | 原生工具调用（模型产出 tool_use，SDK 经 MCP 调宿主函数），告别提示词 JSON 解析的脆弱性 |
| 审批 | 无（现姿态 `--permission-mode dont_ask` + `--tools ""`，工具全由宿主执行） | `can_use_tool` 逐调用裁决，可桥接既有审批卡与 decider 分级 |
| steer/中断 | 现有 Popen 取消注册表（terminate/kill），粒度粗 | `interrupt()` + 消息优先级 steer，协议级优雅中断 |
| 成本记账 | result 消息带 usage/credits，沿用现台账 | result 带 usage；SDK 另有 Cost and Usage 文档口径，需核对 credits 字段一致性 |
| 依赖与体积 | 无新依赖（已装 qodercli） | pip 依赖 `qoder-agent-sdk`（平台 wheel 68–98MB，含捆绑 CLI；或 `cli_path` 指现有安装）；许可证为 Qoder Product Service Terms（专有条款，非开源许可证） |
| 风险 | stream-json 协议细节（事件种类、partial 有无）需实测锁定；逐行解析需防 stdout 污染（日志走 stderr） | SDK/CLI 版本耦合（能力门如 `plan_mode_v1`、`background_tasks_v1`，版本不匹配抛 `UnsupportedCliCapabilityError`）；进程级会话与 CommercePilot 的 run 生命周期需对齐（一个 run 一个会话进程的开销）；黑盒上下文压缩与证据口径的边界需守住 |

**推荐**：先 A 后 B。路线 A 以最小改动让 Qoder 路径产生真增量事件（先解决用户投诉的「看不到过程」），并实测锁定 stream-json 的事件全集与 thinking 可见性；路线 B 作为循环重构的载体，在 A 的实测结论基础上决定是否把循环交给 qodercli + MCP 工具桥。两条路线共用同一套事件映射（stream-json/SDK 消息 → CommercePilot 事件契约），A 的映射层可复用到 B。

### 3.5 流式可行性结论与待实测清单

**结论：可用。** Qoder 官方 SDK 与 CLI 均提供文档化的流式输出，thinking 增量有明确的事件类型（`thinking_delta`）与开启方式；本机 CLI 版本（1.1.111）的参数面与文档一致。CommercePilot 现状的非流式是接入选择（`-o json` + 整包等待 + 非流式归类），不是 Qoder 的能力上限。

落地前必须实测锁定的五点（spike 验收项）：

1. **thinking 可见性**：目标模型（Ultimate 及各候选模型）在当前账号/PAT 下，SDK `include_partial_messages=True` 是否真发 `thinking_delta`，发的是摘要还是原始推理片段，粒度与延迟如何。
2. **CLI stream-json 粒度**：`-p -o stream-json --tools ""` 时事件全集是什么（system/assistant/result 之外是否有 stream_event partial），assistant 消息是整段到达还是分段到达，首个事件延迟多少。
3. **工具调用流式**：路线 B 下模型调用 MCP 工具时，`input_json_delta` 是否逐段到达，`can_use_tool` 回调的时序（参数齐备后回调还是流式中回调）、回调超时（文档提及 control request 超时约 60s 量级）与 CommercePilot 审批等待时长的兼容性。
4. **取消与 steer 语义**：`interrupt()` 后 result 的状态字段、已执行工具的副作用边界、steer `priority="now"` 对在飞工具的影响；路线 A 下逐行读取时 terminate 的收尾完整性。
5. **记账口径**：流式模式下 result 的 usage/total_credits 与现 `-o json` 口径是否一致，取消/中断时是否仍回 usage。

---

## 4. OpenAI Agents SDK 增量

> 既有 `research-agents-sdk-smoothness.md` 已覆盖 Runner 循环、四状态机、双粒度事件、工具批执行、错误回填、handoff、护栏、tracing、RunState 快照。本节只补循环/思考/回喂/上下文四个维度的增量。

### 4.1 思考可见性：reasoning 是原始事件层的事，SDK 不做摘要加工

- Responses 模型的推理以 `response.reasoning_summary_text.delta` 等原始事件到达，SDK 以 `RawResponsesStreamEvent` 原样透传；定型后产生 `RunItemStreamEvent(name="reasoning_item_created")`。即：**增量层给的是模型供应商的原始推理摘要流，SDK 不合成、不改写**——UI 要呈现「思考」，就消费 raw 事件里的 reasoning delta，或等 reasoning item 定型后整段呈现。
- 官方明确提醒 raw 事件留在服务端、转发客户端前审查（可能含工具参数片段与敏感内容）；进度呈现应发应用层批准过的状态文案。这条纪律与 CommercePilot 的事件脱敏要求一致：reasoning 增量转发前端前应过一层过滤（长度、敏感词、证据引用校验），不能把供应商原始流直通浏览器。

### 4.2 工具结果回喂的两个增量细节

- **回喂即 append**：工具结果包装为 `ToolCallOutputItem`（底层 `function_call_output`，`call_id` 配对）后与调用 item 一起 append 进运行的 item 列表，下一轮模型输入即包含全部历史 item——与 Codex 同构。`tool_use_behavior` 可改变回喂策略（`stop_on_first_tool` 把首个工具结果直接当最终输出，省一次采样）。
- **工具输出没有原生增量**：工具函数只返回单个最终值，中间进度必须走应用层队列（上下文回调）另行上报——SDK 有意把「给模型的结果」与「给用户的进度」分成两条通道。CommercePilot 已有 `tool.progress` 事件，正是这条通道的等价物；增量启示是把这条边界写进工具契约：工具实现只返回结构化结果，进度经统一的 progress 回调发事件，禁止工具自己拼「给模型看的进度文本」。

### 4.3 上下文管理：SDK 不自动压缩，历史是应用层的责任

- OpenHands SDK 论文的对比表明确指出：OpenAI Agents SDK（与 Google ADK）**没有自动上下文凝缩**，开发者需手动管理窗口上限。SDK 提供的是原语：`Session`（历史拼装/落盘）、`to_input_list()`（手动续轮）、`session_input_callback`（合并钩子）、handoff 的 `input_filter` / `nest_handoff_history`（交接时瘦身历史）。**压缩策略本身要应用层自建**——这正是 CommercePilot 已有结构感知压缩（`compress_result`）的价值所在，对标结论是「模式可借、实现自理」，与既有报告一致。
- 增量可借的一点：`input_filter` 的「按接收者裁剪历史」思想——给每个专家/子循环只喂其职责相关的证据子集（按证据种类过滤），而不是全量历史；过滤发生在循环组装上下文的一站，可测、可审计。

### 4.4 生命周期钩子：循环的观察点是正式 API

既有报告未展开 hooks。SDK 提供 `RunHooks` / `AgentHooks`（`on_agent_start/end`、`on_llm_start/end`、`on_tool_start/end`、`on_handoff` 等），钩子在循环固定点触发，可注入上下文、记录审计、甚至改道。对 CommercePilot 的增量价值：把现在散落在 supervisor 各处的「步末反思、证据引用校验、预算记账」收敛为循环钩子管线（pre-model 组装、post-tool 证据校验、post-step 反思），与 Qoder/Claude 的 PreToolUse/PostToolUse 钩子同构——三家收敛到同一形状，说明这是 harness 的标准件。

---

## 5. Claude Code harness 模式

Claude Code 是 Anthropic 的闭源产品，但其 harness 形状经官方文档与 Agent SDK 公开资料高度透明（Agent SDK 即同一 harness 的库形态，TS/Python 双语言）。对 CommercePilot 最有参考价值的四点：

### 5.1 循环：gather → act → verify 三相融合，工具结果决定下一步

官方描述：每个任务在「收集上下文（搜索/读文件）→ 采取行动（编辑/运行）→ 验证结果（跑测试/看输出）」三相间循环，每次工具结果回喂后决定下一步，直到完成；用户可随时 Esc 中断或排队修正。循环本体是标准的模型驱动 loop：模型产出文本与一个或多个 `tool_use` 块（可并行），harness 执行后把 `tool_result` append 回对话，再采样。没有独立的规划阶段——规划以 `TodoWrite` 工具（任务清单）的形式在循环内维护，清单本身是模型可见、可改的上下文锚点，防止长任务目标漂移。

### 5.2 权限模型：固定求值顺序 + 模式分级（最值得借的一块）

每次工具调用的权限判定顺序是固定的：**PreToolUse hooks → deny 规则 → ask 规则 → 权限模式 → allow 规则 → `canUseTool` 回调**。deny 规则即使在 bypass 模式下也生效；hooks 的 deny 在所有步骤之前。权限模式分级：`default`（读免问、写与命令询问）、`acceptEdits`（文件编辑与常见文件命令免问）、`plan`（只读探索、产出计划不落盘）、`dontAsk`（未在名单内直接拒绝、不回调）、`auto`（分类器后台审查）、`bypassPermissions`（全放行但 deny/hooks 仍在）。审批回调 `canUseTool` 可返回 allow（可改写输入）/deny（带消息、可中断），审批卡可带「记住此选择」的权限更新建议。

对 CommercePilot 的映射：现有 side_effect 分级 + decider 风险分 + 人工审批三层，正好对应「规则 → 模式 → 回调」的求值链；增量借鉴是把求值顺序**写死成一条可审计的管线**（hook 拦截 → 硬拒绝名单 → 风险分级 → 审批回调），每一步的裁决落事件，避免现在多处判断的顺序漂移。`plan` 模式的等价物对电商场景很有用：选品/改价类任务可先以只读模式跑出「拟执行计划+证据」给用户看，用户确认后再切执行模式——比现在「计划 JSON 校验通过即执行」更贴近用户心智。

### 5.3 上下文压缩：先清工具输出、再摘要对话

Claude Code 的自动压缩策略是分级的：窗口接近上限时**先清除旧的工具输出**（最大的上下文消费者），仍不够再把对话摘要成简报续跑；`/compact <聚焦指令>` 可让用户引导摘要保留什么；`PreCompact` hook 在压缩前触发。长规则沉淀在 CLAUDE.md（常驻指令文件），不依赖对话记忆。子代理在**全新上下文**中运行：只有委派 prompt 进去、只有最终消息回来——重型搜索的噪声不进主上下文。

对 CommercePilot 的映射：证据池等价于「工具输出」——压缩时应先折叠旧证据的原文（保留引用 id+hash+结构化字段），再考虑摘要推理轨迹；商家常驻画像（类目/成本/偏好）等价于 CLAUDE.md，应常驻注入而非靠历史召回（与既有记忆系统借用决策一致）。子代理的「只回最终消息」与 CommercePilot 专家间只传结论与证据引用的既有设计同构，可保留。

### 5.4 思考与呈现

扩展思考（extended thinking）以 thinking 块形式在流中可见，UI 呈现为可折叠的思考区；Agent SDK 开启 `includePartialMessages` 后 `stream_event` 给出 token 级增量（与 Qoder SDK 同名开关、同构设计——两家 SDK 形状高度收敛，本身就是「harness 标准件」的证据）。检查点（checkpoint）在每次编辑前快照文件，Esc 两次可回滚对话与文件——电商场景的等价物是「写动作前快照商家侧状态（价格/库存/文案版本）」，CommercePilot 已有产物版本机制，可与审批卡绑定呈现。

---

## 6. 开源 agent harness 项目

### 6.1 OpenHands（MIT）：事件溯源 + 凝缩即事件——上下文管理最成熟

OpenHands 的 V1 核心抽为 `OpenHands/software-agent-sdk`（MIT，MLSys 2026 论文）。四个可借的设计：

1. **事件溯源状态模型**：会话是不可变类型化事件的 append-only 日志 + 一个小的可变状态快照；Agent 是无状态的不可变配置对象，`step()` 读状态视图、经回调发新事件。确定性回放与断点恢复因此成为结构性能力。CommercePilot 已有 PG 事件表 + seq 重放，形状接近；增量是把「Agent 无状态、状态只在事件日志里」推到循环层：循环每步的输入应能由事件日志重建（现在靠 checkpoint + 内存态，重启恢复路径更脆）。
2. **Condensation 即事件**：压缩不是删历史，而是 append 一条 `Condensation` 事件（被遗忘的事件 id 列表 + 摘要 + 偏移）；给模型看的上下文是日志的投影（View），应用凝缩事件后得到。原日志永远完整，审计与回放不受压缩影响；切点永不拆散工具调用与其结果。默认 `LLMSummarizingCondenser` 论文报告可降 API 成本约 2× 且不降性能。**这是本次研究里对 CommercePilot 上下文管理最直接的借鉴**：证据折叠应以「折叠事件」形式落库（被折叠的 evidence_id 列表 + 结构化摘要），而不是原地改写证据池。
3. **错误即 observation**：未知工具、坏 JSON、Schema 错误、工具异常全部变成 `AgentErrorEvent` 回喂模型自修；上下文溢出变成 `CondensationRequest` 而不是崩溃；另有 stuck 检测（重复动作/无进展检测）作为独立机制。CommercePilot 的路线引擎是「卡住后确定性换路」，OpenHands 的增量是「先让模型看到错误 observation 自修，stuck 检测判定真卡住后再介入」——两层分工比单层路线引擎更省成本。
4. **安全分析器**：工具调用执行前过 security analyzer（风险分级），与 CommercePilot 的 decider 风险分级同构，验证了「动态风险分级」是标准件。

契合度评估：OpenHands 是编码场景的完整平台（Docker 沙箱、浏览器、GUI），整体引入与 CommercePilot 的电商治理面重叠；**借模式不借运行时**（与既有 borrow-list 对 OpenHands 的处置一致）。其 SDK 的事件/凝缩设计以 MIT 许可可合法重写借鉴。

### 6.2 SWE-agent（MIT）：ACI——工具接口设计决定循环质量

SWE-agent（Princeton，NeurIPS 2024）的核心贡献是 Agent-Computer Interface：给模型用的工具接口要像给人用的 UI 一样精心设计——100 行窗口的文件查看器、带 linter 的编辑命令（语法错误直接拒绝并回喂）、只返回文件名的搜索、结构化的观察格式。循环本体极简（格式化任务 → 查询模型 → 解析动作 → 执行 → append 观察 → 重复，至 submit 或达上限），但每一步的 trajectory（动作/观察/思考/耗时）完整落盘。上下文管理用可插拔的 HistoryProcessor 管线（LastNObservations、关闭窗口摘要、缓存控制等）在每次采样前处理消息列表。

可借清单：① **工具观察格式工程**：CommercePilot 的工具结果回喂应像 ACI 一样按「模型消费效率」设计——结构化字段在前、长文本截断标注、错误信息一句话说清哪错了；这与既有 `compress_result` 的方向一致，SWE-agent 提供了「接口消融实验证明格式值钱」的证据强度。② **HistoryProcessor 管线**：把上下文处理做成可组合的处理器链（截断/摘要/缓存标记各一站），每站可单测——比现在散落的压缩逻辑更可维护。③ **trajectory 全量落盘**：每步的思考/动作/观察/耗时结构化记录，CommercePilot 的 trace_events 已接近，增量是把「模型当步的思考摘要」也纳入 trajectory（流式接入后自然可得）。

注意：SWE-agent 官方已声明进入维护模式、重心转 mini-swe-agent；借模式时以 mini-swe-agent 的极简循环（约百行级核心、线性消息 append、轨迹即消息历史）为「最小可用循环」参照——它证明模型驱动循环可以非常薄，复杂性应放在工具接口与缰绳上，而不是循环本体。

### 6.3 Aider（Apache-2.0）：repo-map 与 architect/editor 两级分工

Aider 是终端结对编程工具，循环是单 Agent REPL：组装上下文 → 流式查询 LLM → 按编辑格式解析 → 应用编辑 → lint/test 反馈回喂重试 → git 提交 → 交还用户。两个对 CommercePilot 有增量价值的设计：

1. **Repo Map**：用 tree-sitter 提取符号图、PageRank 排序，在 token 预算内给模型一张「全局地图」（关键类/函数签名），而不是把全部文件塞进上下文。电商映射：给模型一张「商家经营地图」——在预算内常驻注入结构化摘要（店铺类目结构、核心 SKU 指标、数据源可用性、近期结论索引），细节按需经工具拉取。这与 Claude 的 CLAUDE.md 常驻 + 按需检索同构，是「上下文选择（Select）」的标准打法。
2. **Architect/Editor 两模型分工**：强推理模型出方案、廉价编辑模型落编辑，编辑格式按模型适配（diff/udiff/whole 等）。CommercePilot 已有 planner/decider 两级（借自 Freefall），Aider 的增量证据是：两级分工的收益来自「推理与执行用不同模型+不同输出格式」，与本次循环重构兼容——循环内可用 decider 做小步判断、planner 做深度采样，输出格式（工具调用 JSON）按模型适配。

Aider 不借的部分：其上下文管理弱（不自动摘要、窗口满靠用户手动 /drop /clear），git 提交即检查点的模式只适用于代码场景；整体是结对工具而非自主循环，不适合做 CommercePilot 的循环载体。

### 6.4 其他参照（简述）

- **Cline**（Apache-2.0，VS Code 插件）：逐动作审批卡（预览+理由+批准/改后批准）与 plan/act 双模式，与 CommercePilot 审批体验借用已对齐（borrow-list 已记），循环层无新增量。
- **mini-swe-agent**（MIT）：极简循环参照，见 6.2。

---

## 7. 各 harness 循环结构对照表

| 维度 | Codex | Qoder（SDK/CLI） | OpenAI Agents SDK | Claude Code | OpenHands | SWE-agent / mini | Aider | CommercePilot 现状 |
|---|---|---|---|---|---|---|---|---|
| **受理方式** | app-server 双向 JSON-RPC（stdio JSONL）；`turn/start` 立即返回 Turn 对象，事件异步流 | SDK：本地 qodercli 子进程 JSONL 双向协议，`query()`/`QoderSDKClient`；CLI：`-p` 无头 + `-o stream-json` 逐行流 | 进程内库：`Runner.run_streamed()` 后台任务 + 单队列事件流 | CLI/Agent SDK：`query()` 异步迭代器；无头模式 stream-json | 事件溯源会话：`Conversation` + 事件日志订阅，本地/远程同 API | 批处理/单任务 runner，YAML 配置驱动 | 终端 REPL / 程序化 `Coder.run_stream()` | POST 创建 run → 后台执行 → SSE 事件流（seq 重放） |
| **思考可见性** | reasoning item 摘要增量（`summaryTextDelta`）实时上屏，可折叠；commentary 汇报意图 | SDK partial：`thinking_delta` 增量；CLI stream-json 消息级（token 级待实测） | raw 事件透传 `reasoning_summary_text.delta`；定型发 `reasoning_item_created` | thinking 块流式可见；SDK partial 给 token 级增量 | 思考以事件落日志，UI 按事件渲染 | trajectory 记录每步 thought（事后回放为主） | 流式文本即思考与编辑混合输出 | **Qoder 路径无增量**（非流式归类+整包等待）；仅阶段心跳与事后反思事件 |
| **工具选择者** | 模型每次采样自主选择；`update_plan` 亦为普通工具 | 模型自主选择（内置+MCP 工具）；宿主以 `tools` 收窄可见集 | 模型自主选择；`tool_choice` 可强制 | 模型自主选择（可并行多个 `tool_use`） | 模型自主选择（CodeAct 式动作） | 模型自主选择（ACI 动作集） | 模型产出编辑（解析式，非工具调用） | 规划模型一次决定计划步骤 + decider 小步 + 路线引擎（模型不在逐步循环内） |
| **结果回喂** | `function_call_output` 按 `call_id` 配对 append；大输出回喂前截断；悬空调用合成输出 | 工具结果 append 进历史进下一轮；大结果可缩短（运行时自理） | `ToolCallOutputItem` append；错误默认转模型可见文本；`tool_use_behavior` 可改策略 | `tool_result` append 进对话；错误以结果形式回喂 | 观察事件回喂；错误即 `AgentErrorEvent` 观察 | 观察 append 进消息历史；格式经 ACI 工程化 | lint/test 错误回喂重试 | 工具结果进证据池，下一轮规划/反思以证据包注入；引用校验剥离不存在引用 |
| **上下文管理** | history 只含已完成 item；90%/95% 双阈值压缩（远程 blob/本地摘要）；用户原文保留；前缀稳定保缓存 | qodercli 自管：接近上限自动压缩；会话持久化/resume；外部 session_store 镜像 | 无自动压缩（应用层自理）；Session 拼装 + handoff `input_filter` 瘦身 | 先清旧工具输出、再摘要对话；`/compact` 可引导；子代理全新上下文只回最终消息 | **Condensation 即事件**：日志不删、投影给模型；切点不拆工具对；默认 LLM 摘要凝缩 | HistoryProcessor 管线（最近 N 观察/窗口摘要/缓存标记） | repo-map 预算注入；不自动摘要（手动 /drop /clear） | 结构感知结果压缩（保溯源字段）；证据折叠已有机制；商家记忆分层（常驻画像+可检索归档） |
| **前端呈现** | Item 三段生命周期驱动；reasoning/工具卡独立推进；帧率限流+双区渲染防跳变 | SDK 消息流由宿主渲染；Qoder 产品面有 Quest 式澄清卡/状态四态 | 双粒度事件（raw 打字机 + item 定型）；官方提醒 raw 留服务端审查后转发 | 终端/IDE 呈现 thinking 块、工具卡、权限卡；检查点回滚菜单 | Web UI 订阅事件日志渲染；可回放 | trajectory 检查器回放 | 终端流式输出 + diff 呈现 | assistant-ui 工作台；reasoning 双区渲染已备；**缺增量来源** |
| **中断/转向** | `turn/steer` 安全边界注入（`expectedTurnId` 校验）+ instant_interrupt 抢占；中断合成输出+上下文标记 | `interrupt()`；steer 三档优先级（now/next/later）；取消排队消息 | `cancel()`/`cancel(mode="after_turn")` 干净收尾 | Esc 中断（取消在跑工具）；排队修正；检查点 rewind | 状态机停/恢复；事件日志支持断点续跑 | 上限/异常终止（批处理取向） | Ctrl-C 中断当轮 | steer 通道已有；Qoder 取消为进程 terminate（粗粒度） |
| **权限/审批** | 服务端发起审批请求四段式；决策谱系 accept/acceptForSession/decline/cancel | `can_use_tool` 回调裁决；无回调失败关闭；AskUserQuestion 同通道 | `needs_approval` → Interruption 状态机；RunState 快照断点续跑；粘性决定 | 固定求值序 hooks→deny→ask→模式→allow→回调；模式分级；deny 恒生效 | 安全分析器风险分级 + 确认模式 | 沙箱隔离（Docker）为主 | 用户在环（结对） | side_effect 分级 + decider 动态风险分 + 人工审批卡（已具备，顺序待管线化） |

**读表结论**：八个对象在「工具选择者=模型、结果回喂=append 观察、思考=独立增量事件」三点上完全收敛；CommercePilot 是唯一「工具选择者=计划契约」的异类。上下文管理上 OpenHands 的「凝缩即事件」与 Claude 的「先清工具输出再摘要」是最成熟的两种打法；审批上 Claude 的固定求值序与 Qoder/Codex 的回调式裁决最完整。CommercePilot 的证据硬门与确定性数值层是表中所有对象都没有的电商特需，必须保留并嵌入新循环。

---

## 8. 对 CommercePilot 的可借鉴清单

> 借用方式三档：**直接集成**（包依赖/官方 SDK 薄适配）、**模式重写**（借契约与机制、在自有栈实现）、**不借**（注明理由）。本表可直接转写进 `docs/borrow-list.md` 的新章节（本文不直接改该文件）。

| # | 借鉴项 | 来源 | 借用方式 | 优先级 | 落点建议 |
|---|---|---|---|---|---|
| 1 | Qoder CLI `stream-json` 逐行消费：子进程 stdout 逐行解析，assistant/tool/result 事件映射为既有事件契约；qoder 移出非流式名单 | Qoder 官方 CLI | **直接集成**（官方 CLI 薄适配，沿用现有 PAT/工具禁用姿态） | P0 | `model_providers.py` 新增流式 runner（逐行读+取消注册表兼容）；`llm_client.chat_stream` 产出 delta；先做 3.5 的实测 spike 锁定事件全集 |
| 2 | Qoder Python SDK `qoder-agent-sdk`：`include_partial_messages` 拿 thinking/text/input_json 三类 delta；进程内 MCP 桥接 CommercePilot 工具；`can_use_tool` 桥接审批引擎 | Qoder 官方 SDK | **直接集成**（pip 包依赖；许可证为 Qoder Product Service Terms，专有条款，集成前确认商用条款） | P0（在 #1 实测后决策） | 新增 `qoder_sdk_client` 适配层；工具桥把工具注册表生成 MCP 工具（名 `mcp__cp__{tool}`）；`tools` 只暴露 CP 工具、内置工具不提供；`max_turns` 与预算缰绳对齐 |
| 3 | 模型驱动主循环：`组装上下文→流式采样→权限门→工具执行→observation 回喂→再采样`，终止由模型无工具调用/预算/上限决定 | Codex `run_turn`、Claude 循环、Qoder loop（三家同构） | **模式重写** | P0 | supervisor 主路径改造：计划 JSON 从执行契约降级为 `update_plan` 式可见待办（模型用工具维护）；确定性服务仍是工具实现；`loop_engine.py` 既有模型循环可作为改造基底评估复用 |
| 4 | reasoning 增量事件契约补齐：区分 thinking 增量 / commentary / 文本增量三类，reasoning item 独立生命周期（started→delta→completed 权威） | Codex reasoning item + phase；Qoder `thinking_delta` | **模式重写**（事件层已有 reasoning.delta/completed，需拆分来源语义：现在把文本 delta 当 reasoning 发，应改为按 delta 类型分流） | P0 | `emit_llm_stream` 按 provider 增量类型分流：thinking→reasoning.delta，text→message.delta（commentary 标 phase）；前端思考区只渲染 reasoning 通道 |
| 5 | 工具参数增量预览：工具调用参数流式到达时先上屏工具卡（人话动作+参数骨架），参数齐备后执行 | Codex `ToolCallInputDelta`、Qoder `input_json_delta` | **模式重写** | P1 | 工具 item 在参数闭合前发 started（带工具名与部分参数摘要）；长文案类工具参数增量可预览生成中内容 |
| 6 | 权限求值管线化：hooks 拦截 → 硬拒绝名单 → 风险分级（decider）→ 审批回调，顺序写死、每步落事件；新增只读「计划模式」（先出拟执行计划+证据，用户确认后执行） | Claude 权限求值序与 plan 模式；Qoder `can_use_tool` 失败关闭 | **模式重写**（既有分级与审批复用，只做管线化） | P1 | 工具网关（tools_robust）前置统一权限管线；写类任务支持 plan 模式两段式（plan 轮只读工具集） |
| 7 | 凝缩即事件：证据/历史折叠以「折叠事件」落库（被折叠 id 列表+结构化摘要+偏移），原日志不删，给模型的是投影视图；切点不拆工具调用与结果对 | OpenHands Condenser | **模式重写** | P1 | 证据折叠改造：新增 `context.condensed` 事件类型与投影组装函数；摘要保留 evidence_id+hash 引用链（与既有硬门兼容） |
| 8 | 分级压缩顺序：先折叠旧工具输出/证据原文，再摘要推理轨迹；用户目标与已确认参数永不折叠 | Claude 压缩策略；Codex 用户原文保留 | **模式重写** | P1 | 上下文组装层实现两级折叠；与 #7 的凝缩事件合并落地 |
| 9 | 错误即 observation + stuck 检测两层分工：工具错误先以结构化观察回喂模型自修；重复动作/无进展达阈值才触发路线引擎介入 | OpenHands AgentErrorEvent + stuck 检测；Agents SDK 错误回填 | **模式重写**（与既有路线引擎衔接：路线引擎从「第一响应」降为「stuck 后介入」） | P1 | 工具层错误分级回填（参数错回约束、数据缺口回结构化缺口、不可恢复才出行动卡）；新增 stuck 检测（同工具同参数重复、连续无新证据步数） |
| 10 | HistoryProcessor 式上下文管线：截断/摘要/缓存标记/证据裁剪做成可组合处理器链，每站可单测 | SWE-agent | **模式重写** | P2 | 上下文组装收敛为处理器链函数；专家调用按职责裁剪证据子集（Agents SDK `input_filter` 思想合并于此） |
| 11 | 工具观察格式工程（ACI）：结果回喂按模型消费效率设计——结构化字段在前、长文本头尾截断标注、错误一句话定位 | SWE-agent ACI | **模式重写**（既有 `compress_result` 升级为统一观察格式化一站） | P2 | 工具结果统一经 observation formatter 再回喂；完整原文落库可回查（已有 blob 机制） |
| 12 | 商家经营地图（repo-map 映射）：token 预算内常驻注入结构化经营摘要（类目结构/核心指标/数据源可用性/结论索引），细节经工具按需拉取 | Aider repo-map；Claude CLAUDE.md 常驻 | **模式重写** | P2 | 上下文组装的常驻段：由确定性服务生成经营地图（数值仍确定性计算），预算可配 |
| 13 | 循环钩子管线：pre-model 组装 / pre-tool 权限 / post-tool 证据校验 / post-step 反思收敛为固定钩子点 | Agents SDK RunHooks；Claude/Qoder hooks | **模式重写** | P2 | supervisor 步末反思、引用校验、预算记账迁入钩子管线，与 #6 权限管线共用钩子注册表 |
| 14 | trajectory 全量结构化落盘（含当步思考摘要、动作、观察、耗时），支持回放复盘 | SWE-agent trajectory | **模式重写**（trace_events 已有基础，补思考摘要字段） | P2 | 流式接入后 reasoning.completed 文本落 trace；管理端可按步回放 |
| 15 | Codex app-server 本体 / OpenAI Agents SDK 运行时 / OpenHands 平台 / Aider 本体 | 各开源项目 | **不借**：与既有 Supervisor/LangGraph 执行面及证据硬门重叠，引入即双运行时；Aider 为结对工具非自主循环；Codex 为 Rust 实现且绑定 Responses 协议 | — | 维持既有借用决策（借机制不借运行时）；Qoder SDK 是例外——它就是现用模型供应商的官方 harness，集成它等于借供应商的循环而非引入第三方运行时，但仍以工具桥+权限回调保住治理面 |
| 16 | 原始思维链直通前端 | — | **不借**：呈现推理摘要/执行摘要即可（Codex 呈现 summary、Claude 呈现 thinking 块均有加工与折叠）；原始流直通有敏感内容与证据引用失真风险 | — | reasoning 通道转发前过过滤层（长度/敏感词/引用校验），与既有红线一致 |

### 建议写入 borrow-list.md 的条目（供协调者转写）

> **Harness 对标重构借用决策（2026-12-18）**：研读对象 Codex app-server（Apache-2.0）、Qoder Agent SDK（官方 SDK，Qoder Product Service Terms）、OpenAI Agents SDK（MIT）、Claude Code/Agent SDK（公开资料）、OpenHands software-agent-sdk（MIT）、SWE-agent（MIT，维护模式）、Aider（Apache-2.0）。决策：① Qoder 流式直接集成——先 CLI `-o stream-json` 逐行消费（官方 CLI 薄适配），实测后评估 Python SDK `qoder-agent-sdk` + 进程内 MCP 工具桥 + `can_use_tool` 审批桥；② 模型驱动主循环、reasoning 三通道事件、权限求值管线、凝缩即事件、错误即 observation+stuck 检测、ACI 观察格式、商家经营地图均为模式重写（未复制第三方源码）；③ Codex/Agents SDK/OpenHands/Aider 运行时本体不借（与既有执行面重叠）；④ 原始思维链不直通前端，只呈现经滤的推理摘要。明细见 `docs/research-harness-2026-12-18.md`。

---

## 9. 目标循环设计建议（重构蓝图）

```
run 受理（立即返回 runId，SSE 首发 run.started + 目标回显）
└─ 主循环（模型驱动，缰绳在 harness）：
   while 未终止:
     1. 组装上下文（钩子管线）：
        常驻段：系统指令 + 商家经营地图 + 用户目标原文（永不折叠）
        历史段：已完成 item 投影（凝缩事件应用后）+ 证据引用索引
        工具段：本轮可用工具集（按权限模式收窄：plan 模式只读）
     2. 模型流式采样：
        thinking 增量 → reasoning.delta（思考区实时渲染）
        文本增量 → message.delta（phase=commentary 汇报意图）
        工具调用参数增量 → tool item started（卡片先上屏）
        采样完成 → reasoning.completed / 工具调用定型
     3. 权限管线（每工具调用）：
        hooks 拦截 → 硬拒绝名单 → decider 风险分级 → 审批回调（写类）
        拒绝 → 生成拒绝 observation 回喂（模型可改道），不终止循环
     4. 工具执行：读类并发、写类串行；进度经 tool.progress 上报；
        结果经 observation formatter（结构化+截断标注）→ 证据落库（source/time/hash）
     5. 回喂与反思：observation append 进历史；步末钩子做证据引用校验与预算记账；
        stuck 检测：重复动作/无新证据达阈值 → 路线引擎介入（换源/换工具/换查询）
     6. 终止判定：模型给出最终答复（无工具调用）→ Critic 终审（逐 claim 放行结论增量）；
        预算/步数达限 → 有界收尾（已完成部分+缺口+行动卡）；中断 → 合成终态+上下文标记
   steer：进 pending 队列，工具批次落盘后、下次采样前注入（now 档抢占当前采样）
```

与现状的迁移关系：计划 JSON 校验/修复管线退役为「模型用 `update_plan` 工具维护待办 + 前端计划卡渲染」；确定性计划骨架（`_stage_summary` 等）保留为无模型流时的兜底填充；路线引擎、Critic、证据硬门、预算账本全部保留，位置从「主流程」变为「缰绳与终审」。LoopEngine 的既有模型循环（步数/成本/无进展三道缰绳）可作为主循环改造的基底候选，需评估其与 supervisor 事件契约的合并成本。

---

## 10. Qoder 接入实施顺序建议

1. **Spike（先行）**：用现 PAT 与本机 qodercli 1.1.111 跑通 3.5 五项实测，产出事件全集记录（脱敏后落 evidence），锁定 thinking 可见性与 stream-json 粒度。验收标准：首个增量事件延迟、增量 cadence、thinking 是否出现、取消收尾完整性、credits 口径一致性，五项有实测数字。
2. **路线 A 落地**：流式 runner + 事件映射 + 移出非流式名单；前端思考区接 reasoning 通道（双区渲染已有）。验收：Qoder 规划期用户能看到逐段到达的 assistant/thinking 增量，不再只有心跳。
3. **循环改造**：主循环切模型驱动（第 9 节蓝图），Qoder 路径的工具协议从提示词 JSON 迁到结构化工具调用（路线 A 下仍可保留提示词协议过渡，但工具调用定型事件需由宿主合成）。
4. **路线 B 评估**：以 SDK + MCP 工具桥做一轮对照（同任务集比对首字延迟、工具调用成功率、审批桥延迟、credits 消耗），数据支持后再决定是否切换循环载体；切换时保留 CLI 路径为降级通道。

---

## 11. 主要来源

**Qoder（官方一手）**

- Agent SDK 总览（三语言包名与定位）：https://docs.qoder.com/cli/sdk/overview
- Streaming Output（partial messages 与三类 delta）：https://docs.qoder.com/cli/sdk/streaming-output
- How it works（JSONL 架构、agent loop、上下文压缩、会话）：https://docs.qoder.com/cli/sdk/how-it-works
- Run in Scripts（无头模式与 stream-json）：https://docs.qoder.com/cli/run-in-scripts
- CLI Commands and Parameters（`--output-format`/`--tools` 等参数面）：https://docs.qoder.com/cli/cli-reference
- Permission Control（`can_use_tool`、工具收窄、失败关闭）：https://docs.qoder.com/cli/sdk/permissions
- Approval and User Input（审批与 AskUserQuestion 同通道）：https://docs.qoder.com/cli/sdk/user-input
- Tools（自定义工具与进程内 MCP）：https://docs.qoder.cn/en/cli/sdk/tools
- Subagents（`options.agents` 定义）：https://docs.qoder.com/cli/sdk/agents
- Python SDK 包页（版本、wheel、自定义工具、hooks、会话控制）：https://pypi.org/project/qoder-agent-sdk/1.0.17/
- 本机实测：`~/workspace/tools/qoder` 的 @qoder-ai/qodercli 1.1.111 `--help` 输出（2026-12-18）
- 第三方适配实证（CLI stream-json 的产品级用法）：https://github.com/nexu-io/open-design/blob/HEAD/docs/agent-adapters.md

**Codex（官方一手 + 既有研读）**

- 仓库：https://github.com/openai/codex （Apache-2.0；`codex-rs/app-server` 协议与 `core/src/session/turn.rs` 循环）
- App Server 开发者文档（镜像）：https://doc.jarvisuni.com/openai/codex/app-server
- 既有全量研读：`docs/research-codex-smoothness.md`（协议、steer/interrupt、压缩、重试、TUI 渲染）

**OpenAI Agents SDK（官方一手 + 既有研读）**

- Streaming 文档：https://openai.github.io/openai-agents-python/streaming/
- JS 版 Streaming（reasoning 原始事件与「raw 留服务端」纪律）：https://openai.github.io/openai-agents-js/guides/streaming/
- 既有全量研读：`docs/research-agents-sdk-smoothness.md`（Runner 循环、handoff、护栏、RunState、tracing）

**Claude Code / Agent SDK（公开资料）**

- 架构与循环（官方文档整理）：http://codecook.dev/claude/core/architecture
- Harness 拆解（权限模式、压缩、hooks、子代理）：https://shuriken.sh/guides/claude-code-harness
- Agent SDK 快照（query 循环、权限求值序、partial messages）：https://github.com/technicalpickles/a2a-experiments/blob/HEAD/docs/pass-3-claude-agent-sdk.md
- Agent SDK 速览（子代理上下文隔离、hooks）：https://sokurenko.dev/backend/claude-agent-sdk/

**开源 harness**

- OpenHands Software Agent SDK 论文（事件溯源、Condenser、MIT）：https://arxiv.org/html/2511.03690v1
- OpenHands 源码级研究（事件溯源与凝缩投影细节）：https://woaitqs.fun/research/openhands.html
- SWE-agent 架构研究（ACI、HistoryProcessor、维护模式声明）：https://github.com/stephendenisedwards/micro-x-agent-loop-python/blob/HEAD/documentation/docs/research/swe-agent-architecture.md
- SWE-agent 仓库：https://github.com/SWE-agent/SWE-agent （MIT）
- Aider harness 研究（repo-map、architect/editor、编辑格式）：https://github.com/yamyr/sentifish/blob/HEAD/research/aider-harness.md
- Aider 仓库：https://github.com/Aider-AI/aider （Apache-2.0）

**CommercePilot 现状证据（本仓库代码，2026-12-18 核对）**

- `backend/app/agents/llm_client.py:56` 非流式 provider 名单；`chat_stream()` 非流式分支
- `backend/app/agents/model_providers.py:1170` Qoder `-o json` 调用；`_run_subprocess()` 整包 `communicate()`；提示词 JSON 工具协议（`_qoder_prompt`/`_parse_qoder_tool_calls`）
- `backend/app/agent_supervisor.py` `emit_llm_stream()`（reasoning.delta 仅真流式时发、文本 delta 直当 reasoning）、`_stage_summary()` 阶段心跳
- `backend/app/agents/loop_engine.py` 既有模型驱动工具循环（`chat_json` + tool_calls + 步数缰绳）
- `docs/borrow-list.md` 既有借用决策（Qoder 旧结论、Codex/Agents SDK 丝滑度借用、思考链连贯性轮）

## 9. 流程契约对照：意图识别 → 问题拆解 → 工具循环（2026-12-18 用户硬性要求补）

用户原话：「我理解应该是我输入一个问题有进行意图识别，拆解问题，
调用工具等等这个流程啊，你去看看 github 别的 agent 项目不都是这
样的嘛」。下表对照成熟 Agent 项目的同类流程与本项目落地形态。

| 流程步 | Codex | OpenAI Agents SDK | Claude Code / Qoder | OpenHands / SWE-agent | CommercePilot 落地 |
|---|---|---|---|---|---|
| 1 意图识别 | turn 首轮采样即隐含意图判断，commentary 汇报「打算干什么」；无独立意图事件，靠 reasoning item 呈现 | handoff/triage agent 显式做意图分流（triage→specialist），guardrail 前置校验 | 首轮模型采样产出计划模式/工具意图，TodoWrite 首项即意图落点 | 无独立意图步，任务描述直接进循环（SWE-agent 的 thought 首行承担意图说明） | **显式事件** `intent.identified`：模型首轮采样产出意图类别+置信度+理由+走向（fast_path/full_loop），前端意图卡呈现；借鉴 Agents SDK triage 分流思想 + Codex commentary 呈现，事件化为本项目契约 |
| 2 问题拆解 | `update_plan` 工具维护可见待办（pending/in_progress/completed），模型随时改 | 无内建待办，靠 agent 指令与 handoff 拆分 | TodoWrite 工具：首轮拆解为待办清单并逐项推进（Qoder 同构 TaskCreate/TaskUpdate） | OpenHands 无显式拆解（靠事件流+microagents）；SWE-agent 靠模型 thought 自行组织 | 模型经 `update_plan` 工具拆解为子问题清单，`plan.updated` 聚合事件驱动前端计划卡（待办→进行中→完成/降级，改计划有 diff 高亮）；借鉴 Codex update_plan + Claude Code TodoWrite 模式 |
| 3 工具循环 | run_turn while 循环：采样→工具派发→function_call_output 回喂→再采样 | Runner 循环：模型输出 tool call→执行→结果回喂→再采样，max_turns 缰绳 | 同构循环 + 权限门（can_use_tool）+ hooks | ACI 工具集 + observation 回喂循环（SWE-agent）；事件流驱动（OpenHands） | Qoder SDK 会话循环（模型逐歩采样）+ 进程内 MCP 工具桥；observation 经 compress_result 压缩回喂；证据硬门/预算/Critic 为缰绳与终局观察者；写工具 propose→审批→执行 |
| 4 结论 | final_answer phase 文本流 | final_output 结构化产出 | end_turn 文本 + 任务完成通知 | finish 动作/提交补丁 | 流式结论 + Critic 终审 + 证据充分性判定 verified/partial（电商场景特有，不借通用项目的裸文本终局） |

差异说明：通用 coding agent 多把意图识别隐含在首轮采样里；电商
运营场景意图决定闭环路由与证据口径，显式事件化更可审计，故本项
目把意图识别做成独立可见步（Agents SDK triage 的电商化变体）。
拆解步与工具循环与三家同构，均为「借模式不借运行时本体」。
