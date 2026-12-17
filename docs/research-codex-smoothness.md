# Codex「流程丝滑度」机制对标研究报告

> 对象：`openai/codex`（Apache-2.0，Rust 实现 `codex-rs/`）  
> 服务对象：CommercePilot（FastAPI + React，SSE 事件流，电商多 Agent 产品）  
> 研究日期：2026-12-17  
> 研究方法：研读 GitHub 仓库源码结构与文档（`codex-rs/app-server/README.md` 协议文档、`codex-rs/protocol/src/protocol.rs`、`codex-rs/core/src/session/turn.rs` 等关键模块的公开源码解析）、OpenAI 官方工程博客（App Server 与 Agent Loop 两篇）、以及多份基于固定 commit 的源码级第三方研究报告交叉验证。  
> 版本说明：Codex 迭代极快，本文引用的文件路径与行号区间以 2026 年 11–12 月的 `main` 分支快照为准（多份来源锚定 `33ffb6f`、`rust-v0.172.0`–`v0.174.0` 一带）；机制层面结论跨版本稳定，行号仅作定位参考，移植前应以目标版本源码复核。  
> 范围说明：本文只做研究与对标，不改动任何产品代码。CommercePilot 现状一栏基于任务给定的已知事实推断，全部标注「待核」，需在落地前逐项核对真实代码。

---

## 0. 一句话结论

Codex 的丝滑不是来自「模型快」，而是来自一套**事件粒度极细、每种等待都有可见中间态、且中间态与最终态严格分离**的协议设计：

1. **三级原语 Thread → Turn → Item**，每个 Item 都有 `started → delta* → completed` 的完整生命周期，UI 在 `started` 的瞬间就能渲染占位，`delta` 期间持续增量更新，`completed` 才落最终态。
2. **一切长耗时都流式化**：模型文本、推理摘要、命令 stdout/stderr、计划文本、甚至工具参数的 patch diff，都以 delta 事件下发，没有任何一段「整段等待」。
3. **工具与模型流重叠执行**：工具调用在其参数流刚结束的那一毫秒就被派发到后台并发执行，而不是等整轮模型输出结束。
4. **中断与转向（steer）是协议级一等公民**：有明确的安全注入边界、协作式取消的宽限期、以及中断后给模型看的合成标记，保证状态一致性。
5. **错误被分层吸收**：请求重试、流重试、连接无限重试、传输降级四层，每一层都向 UI 发可见的「Reconnecting…」事件，turn 不因瞬时故障而死。
6. **UI 侧有专门的节流与防跳变层**：帧率限流、换行门控、表格扣留、稳定前缀缓存、双档排空策略——协议发得快，渲染跟得稳。

对 CommercePilot 而言，最值得优先移植的不是某个 Rust 模块，而是这套**事件契约**：Item 生命周期 + delta 增量 + 安全边界 steer + 分层重试事件。这四件套直接对应 CommercePilot 历史上最痛的三个问题：任务中途静默卡住、长规划无可见进展、出错即整轮失败。

---

## 1. 总体架构：丝滑的骨架（SQ/EQ + 协议翻译层）

### 1.1 Codex 怎么做

Codex 分四层：协议层（Protocol）、核心引擎层（Core）、App Server 层、客户端层。数据流是经典的 **Op → Submission → Event → Notification** 管道：

- **核心协议 SQ/EQ（Submission Queue / Event Queue）**：定义在 `codex-rs/protocol/src/protocol.rs`。客户端把操作封装为 `Submission { id, op, trace }` 投递到提交队列；核心以 `Event { id, msg: EventMsg }` 回流事件。`Event.id` 与触发它的 `Submission.id` 对应，天然可关联。提交通道是有界通道（容量 64，`SUBMISSION_CHANNEL_CAPACITY`），事件通道是无界通道，客户端通过 `Codex::next_event()` 拉取。
- **Op 枚举**（客户端意图）：`StartTurn`、`SteerInput`、`Interrupt`、`ApprovalResponse`、`RequestUserInputResponse`、`Compact`、`Review`、`RollbackThread`、`Shutdown` 等，全部是显式类型，不是字符串命令。
- **EventMsg 枚举**（核心事实）：60+ 变体，包括 `TurnStarted`、`ItemStarted`、`ItemCompleted`、`TurnComplete`、`TurnAborted`、`AgentMessageDelta`、`AgentReasoningDelta`、`ExecCommandOutputDelta`、`PlanDeltaEvent`、`ExecApprovalRequest`、`Error`、`StreamError`、`TokenCount` 等。
- **App Server 翻译层**：`codex-rs/app-server/` 是长驻进程，内部四件套——stdio reader、Codex message processor、thread manager、core threads。Message processor 把客户端 JSON-RPC 请求翻译为核心 Op，监听核心内部事件流，再把低层事件翻译成**少量、稳定、UI 就绪**的 JSON-RPC 通知（`thread/*`、`turn/*`、`item/*`）。协议是双向 JSON-RPC 2.0（stdio 上 JSONL，WebSocket 实验性），服务端可以主动向客户端发请求（审批、请求用户输入、动态工具调用）。
- **背压**：传输入口、请求处理、出站写之间全部用有界队列；入口饱和时新请求以 JSON-RPC 错误 `-32001`「Server overloaded; retry later.」拒绝，客户端应指数退避重试。这意味着慢客户端不会拖死核心，核心也不会无限堆积事件。
- **通知可裁剪**：`initialize.params.capabilities.optOutNotificationMethods` 允许客户端按连接精确关闭不需要的通知（如高吞吐集成可关掉 `item/agentMessage/delta`），未知方法名被忽略，向后兼容。
- **持久化与重连**：每个 Thread 的事件历史持久化为 rollout JSONL（`~/.codex/sessions/`），`EventPersistenceMode::Standard` 只存重建会话必需的事件，`Extended` 存全部含 delta。Web 端因此可以做到「标签页关了任务继续跑，新会话重连后渲染一致的时间线」——状态在服务端，客户端只是视图。

### 1.2 为什么丝滑

- **翻译层隔离**：核心事件可以高频演进，UI 面对的是稳定的 v2 通知面；任何客户端（TUI、VS Code 扩展、桌面 App、Web）都消费同一套契约，行为一致。
- **有界队列 + 明确过载信号**：过载不是静默丢事件或卡死，而是可重试的显式错误，UI 能给出「稍后重试」的确定反馈。
- **事件即事实源**：UI 状态完全由事件流折叠（fold）得出，重连后重放历史即可恢复，不依赖客户端内存。

### 1.3 CommercePilot 可移植性

| 机制 | 评估 | 说明 |
|---|---|---|
| SQ/EQ 队列对 + Op/EventMsg 类型化枚举 | 按模式重写 | Python 侧可用 `asyncio.Queue` + Pydantic 判别联合（discriminated union）等价实现；Rust 源码不可直接移植（语言不同），但类型划分可照搬。 |
| App Server 翻译层（内部事件 → 稳定 UI 通知） | 按模式重写，强烈推荐 | CommercePilot 后端 `agent_events.py` 若直接把内部事件透传给前端，前端会被内部实现细节绑架；应加一层「UI 事件契约」翻译，内部事件可演进、对外契约版本化。 |
| 有界队列 + `-32001` 过载拒绝 | 按模式重写 | SSE 场景下等价物是：每 run 一个有界事件缓冲，溢出时发 `overloaded` 事件并让前端退避重连/拉取快照，而非无限堆积导致内存膨胀。 |
| `optOutNotificationMethods` | 可直接借鉴设计 | 前端按页面订阅事件子集（如列表页只要 turn 级事件、详情页才要 delta），减少无效渲染。 |
| Rollout JSONL 持久化 + 重放恢复 | 按模式重写 | CommercePilot 已有 PostgreSQL 事件表（待核），等价能力是「断线重连后按 seq 补发 + 快照对齐」，见第 2 节。 |

许可证注意：`openai/codex` 全仓 Apache-2.0，可自由使用、修改、分发，须保留版权与许可声明、标注修改；商标（Codex 名称/Logo）不在授权内。CommercePilot 为 Python/TypeScript 栈，实际借用以「读源码学机制、按模式重写」为主，不涉及 Rust 代码复制；若将来直接移植某段 Rust 逻辑的算法（如帧率限流、退避公式），应在对应文件头注明来源与 Apache-2.0 出处。

---

## 2. Turn 生命周期与 Item 增量事件（重点 1）

### 2.1 Codex 怎么做

**三级原语与状态机**（`codex-rs/app-server-protocol/src/protocol/v2/`、`codex-rs/protocol/src/protocol.rs`）：

- **Thread**：持久会话容器。状态机 `ThreadStatus`：`NotLoaded`（未加载）→ `Idle`（已加载无活跃 turn）→ `Active { active_flags }`（执行中）/ `SystemError`。`active_flags` 含 `WaitingOnApproval`、`WaitingOnUserInput`——**等待也被建模为显式状态并广播**（`thread/status/changed` 通知），而不是让 UI 猜。
- **Turn**：一次用户输入 → Agent 全部工作的原子单元。`Turn { id, items, error, status, started_at, completed_at, duration_ms }`，`status ∈ { inProgress, completed, interrupted, failed }`。Turn 是中断与回滚的单位。
- **Item（ThreadItem）**：Turn 内的原子输入/输出单元，判别联合类型：`userMessage`、`agentMessage`、`reasoning`、`plan`、`commandExecution`、`fileChange`、`mcpToolCall`、`collabToolCall`、`webSearch`、`imageView`、`contextCompaction`、`enteredReviewMode`/`exitedReviewMode`、`hookPrompt` 等。

**Turn 时序**（app-server 协议文档「Lifecycle Overview」与「Turn events」）：

```
client → turn/start { threadId, input, ...overrides }
server → (立即) result { turn: { id, status: "inProgress", items: [] } }
server → turn/started { turn }
server → item/started { item: userMessage }            ← 用户输入也被回显为 item
server → item/started { item: reasoning }
server → item/reasoning/summaryTextDelta ×N
server → item/completed { item: reasoning }
server → item/started { item: commandExecution }
server → item/commandExecution/outputDelta ×N
server → item/completed { item: commandExecution }
server → item/started { item: agentMessage }
server → item/agentMessage/delta ×N
server → item/completed { item: agentMessage }
server → thread/tokenUsage/updated
server → turn/completed { turn: { status: "completed" } }
```

关键细节：

1. **`turn/start` 立即返回**新 Turn 对象（不等模型），`turn/started` 在 turn 真正开始运行时发出。请求-响应与事件流解耦，UI 拿到 turn id 后立刻进入「运行中」态。
2. **Item 三段生命周期是硬契约**：`item/started`（携带完整 item 骨架，UI 立即渲染占位）→ 零到多个 item 专属 delta → `item/completed`（携带终态完整 item，**权威状态**）。协议文档明确要求客户端「以 `item/completed` 为准构建结果模型，delta 只作渐进 UI」。
3. **Delta 事件清单**（全部 append-only、按序拼接）：
   - `item/agentMessage/delta`：模型文本增量，按 `itemId` 顺序拼接还原全文。
   - `item/reasoning/summaryTextDelta`：可读推理摘要增量，`summaryIndex` 在新摘要段开启时递增；`item/reasoning/summaryPartAdded` 标记段边界；`item/reasoning/textDelta` 是原始推理文本（主要给开源模型，`contentIndex` 分组）。
   - `item/plan/delta`：计划模式的计划文本增量。
   - `item/commandExecution/outputDelta`：命令 stdout/stderr 增量，最终 item 带 `aggregatedOutput`、`exitCode`、`durationMs`、`commandActions`。
   - `item/fileChange/outputDelta`：底层 `apply_patch` 工具的响应（新版已弱化，diff 主要走 `fileChange` item 的 `changes[]` 与 `turn/diff/updated` 聚合事件）。
   - 工具参数本身也流式：核心层 `ResponseEvent::ToolCallInputDelta` 把大 patch 的参数增量喂给 diff consumer，**模型还在写后续 hunk 时 UI 已在预览 diff**（`core/src/session/turn.rs` 的 `create_diff_consumer` / `push_delta`）。
4. **聚合事件补齐全局视图**：`turn/diff/updated { threadId, turnId, diff }` 在每个 FileChange item 后发出整轮聚合 unified diff，UI 不必自己拼；`turn/plan/updated { turnId, explanation?, plan: [{ step, status }] }` 在计划变更时发出结构化计划（`pending/inProgress/completed`）；`thread/tokenUsage/updated` 流式上报 token 用量。
5. **核心层对应事件**：`EventMsg::TurnStarted`、`ItemStarted`、`ItemCompleted`、`TurnComplete`、`TurnAborted`、`AgentMessageContentDelta`、`AgentReasoningDelta`、`ExecCommandOutputDelta`、`PlanDeltaEvent`、`TurnDiff`，经 `CodexMessageProcessor` 与 `core/src/event_mapping.rs` 翻译为 v2 通知；`ThreadHistoryBuilder`（`app-server-protocol/src/protocol/thread_history.rs`）把事件流折叠成结构化 Turn 序列供历史回放。
6. **只有终态入历史**：Item 只在 `OutputItemDone` 时写入会话历史与 rollout，delta 不入 rollout（`rollout/src/policy.rs`）。这保证历史永远是「完整 item 的序列」，重放/恢复语义干净，也避免半截文本污染上下文。

### 2.2 为什么丝滑

- **首个可见反馈在毫秒级**：`turn/start` 的立即响应 + `turn/started` + `item/started` 三连发，用户按下回车的瞬间界面就动了，不存在「点了没反应」的真空期。
- **等待被切成可见的小步**：推理、工具、文本各自是独立 item 并行推进其生命周期，任何时刻 UI 都能回答「现在在干什么、干到哪了」。
- **delta 与终态分离消除了对账焦虑**：UI 可以放心地用 delta 做流式渲染，因为 `item/completed` 会给出权威全文覆盖对齐；丢一两个 delta 不会让最终状态错乱（重连后用 completed 快照修正）。
- **用户输入也回显为 item**：客户端不需要本地乐观渲染再与服务端对账，时间线完全由服务端事件定义，多端一致。

### 2.3 CommercePilot 可移植性

| 机制 | 评估 | 落地要点 |
|---|---|---|
| Thread/Turn/Item 三级模型 + Item 三段生命周期 | 按模式重写，P0 | CommercePilot 的 run/step/tool 概念与之同构：建议把现有事件规整为 `run/started`、`item/started`、`item/<type>/delta`、`item/completed`、`run/completed` 的统一契约；每个 item 有稳定 `itemId`、类型判别字段、终态权威载荷。 |
| `turn/start` 立即返回 + 异步事件流 | 可移植模式 | FastAPI 侧 POST 创建 run 应立即返回 `runId` 与初始状态，执行走后台任务 + SSE；避免请求阻塞等规划完成。 |
| delta append-only + completed 权威覆盖 | 按模式重写，P0 | 前端 `runReducer.ts` 应实现「delta 追加、completed 整段替换」的归约规则，并以 completed 为准做最终渲染与落库展示。 |
| 聚合事件（diff/plan/tokenUsage） | 按模式重写 | 电商场景等价物：`run/plan/updated`（结构化步骤状态）、`run/evidence/updated`（证据清单聚合）、`run/cost/updated`（token/费用），避免前端自己拼全局视图。 |
| 只有终态入历史 | 可移植模式 | 事件表可存全量事件供审计，但「会话历史/上下文」只应由 completed item 构成；delta 只进 UI 流不进模型上下文。 |

---

## 3. 流式事件模型与 UI 增量渲染（重点 2）

### 3.1 Codex 怎么做

**顺序保证**：

- 单连接内事件严格按产生顺序下发（JSONL 一行一条）；delta 语义是「按到达顺序拼接」，协议不要求客户端重排。
- 工具结果的**落盘顺序**与**执行顺序**分离：并发执行的工具以 `FuturesOrdered` 按模型发出顺序收集结果写入历史（见第 4 节），保证重放确定性；但 UI 事件（各工具的 started/delta/completed）按真实发生顺序交错下发，UI 以 `itemId` 分发到各自卡片。
- 状态广播用 `watch::channel`（`ThreadWatchManager`）：状态变更只保留最新值，慢订阅者跳过中间态直接拿到当前态——状态类事件不需要逐条可靠，事实类事件（item 生命周期）才逐条可靠。两种语义分开是关键。

**服务端侧的合并/裁剪**：

- `optOutNotificationMethods` 让不需要 delta 的客户端从源头关掉高频通知。
- `turn/started` 与 `turn/completed` 携带的 `items` 数组目前为空（协议文档注明「依赖 `item/*` 通知获取权威 item 列表」）——即大载荷只走一条通道，不在多个事件里重复携带，避免双写不一致。

**TUI 侧的防刷屏与防跳变**（`codex-rs/tui/`，这是 Codex 渲染丝滑的主战场）：

1. **帧率限流**：`tui/src/tui/frame_rate_limiter.rs` 的 `FrameRateLimiter` 把绘制通知钳制到最高 60 FPS（`MIN_FRAME_INTERVAL ≈ 16.67ms`，后演进出 120 FPS 档 ≈8.33ms）；`FrameRequester`（`tui/frame_requester.rs`）让组件「请求」重绘而非直接重绘，多次请求合并为一帧。主循环只在状态变化或动画 tick 时渲染，不空转烧 CPU。
2. **换行门控（newline gating）**：`tui/src/markdown_stream.rs` 的 `MarkdownStreamCollector` 是换行门控累加器——`push_delta` 只追加缓冲，`commit_complete_lines` 只渲染到最后一个 `\n` 为止的新增完整行；没有换行的半截 token 不改变可见尾部。`finalize_and_drain` 在收尾时补合成换行保证解析一致。这避免了「半个词先渲染、下一帧又变样」的闪烁与重排。
3. **双区渲染：稳定前缀 vs 可变尾部**：`tui/src/streaming/controller.rs` 的 `StreamController`/`StreamCore` 把输出拆成两区——不会再变的行经提交队列进入终端 scrollback 成为 `HistoryCell`（锁定，不再重绘）；仍可能变化的尾部只活在 live cell 里，整块可替换。`enqueued_stable_len` 与 `emitted_stable_len` 双游标跟踪「已入队」与「已上屏」的稳定行数。
4. **表格扣留（table holdback）**：Markdown 表格无法增量渲染（新行会改变列宽）。`TableHoldbackScanner` 扫描 delta，一旦发现疑似表头就扣留后续内容在可变尾部，直到确认是表格并等流收尾才整表渲染；同时缓存 `StablePrefixLen`（表头前已渲染行数）避免每帧全量重渲染。`finalize` 时通过 `AppEvent::ConsolidateAgentMessage` 把散落的 `AgentMessageCell` 合并为单个 `AgentMarkdownCell` 按源 Markdown 整体重渲染，消除流式分段切坏表格的问题。
5. **双档排空策略（smooth / catch-up）**：`tui/src/streaming/chunking.rs` 与 `commit_tick.rs` 把「commit tick 编排」从 ChatWidget 抽出。Smooth 档每个 commit tick 只放一行（基线曾为 50ms/tick，后与帧率对齐到 ~16.7ms）；当队列深度 ≥8 行或最老行等待 ≥120ms 时切 CatchUp 档一次排空；退出 CatchUp 需深度 ≤2 且年龄 ≤40ms 并保持 250ms，退出后 250ms 内禁止再进（除非堆到 64 行/300ms）——带迟滞（hysteresis）的自适应策略，兼顾「匀速打字感」与「积压时快速追平不拖沓」。
6. **增量 Markdown 与段缓存**：v0.145 起的渲染管线给每个段（turn、工具输出、用户消息）稳定内容哈希，流式期间只解析新增 delta 并追加到活跃段缓冲，已完成段永不重解析；脏区检测只重绘哈希变化的段；ANSI 状态跨段缓存、转义序列批量输出。长会话下渲染成本与新内容成正比，而非与总长成正比。
7. **有界工具输出渲染**：超大命令输出只渲染头尾，完整内容仍在会话记录与 scrollback 中可查——渲染有界、数据无损。

### 3.2 为什么丝滑

- **事件频率与渲染频率解耦**：模型可以每秒发上百个 delta，UI 以固定帧率合并渲染，用户看到的是匀速流动而非忽快忽慢的刷屏。
- **只渲染「不会再变」的内容进历史区**：已上屏的行永不跳动重排，阅读位置稳定；不确定内容（半行、半表）被扣留在尾部，不产生「先画错再纠正」的跳变。
- **迟滞排空避免了两种极端**：既不会因逐行匀速而让长输出「追不上」显得卡，也不会因突发全量上屏而刷屏。

### 3.3 CommercePilot 可移植性

| 机制 | 评估 | 落地要点 |
|---|---|---|
| 事实事件逐条可靠 + 状态事件只保留最新值（watch 语义） | 按模式重写，P0 | SSE 侧可区分两类：`item/*` 事实事件带单调 `seq` 可靠补发；`run/status`、`run/progress` 类状态事件允许合并丢弃中间值。 |
| 帧率限流 + 请求合并（FrameRateLimiter/FrameRequester） | 可移植代码（算法）/按模式重写 | React 侧等价物：事件先入缓冲，`requestAnimationFrame` 或 16–50ms 定时器批量 flush 到 reducer；`FrameRateLimiter` 本身是几十行纯函数（Apache-2.0，可移植并注明出处），TS 版照此实现即可。 |
| 换行门控 + 稳定前缀/可变尾部双区 | 按模式重写，P0 | 前端流式 Markdown 渲染应只把「完整行/完整块」提交进已渲染区，未闭合的尾部（半句、未闭合代码块/表格）以纯文本或骨架呈现；`item/completed` 时整段重渲染对齐。 |
| 表格扣留 | 按模式重写 | 电商报告里表格/价格对比是高频产物：流式期间检测到表格起始后扣留至块闭合再渲染，避免列宽跳动。 |
| 双档排空 + 迟滞 | 按模式重写 | 适用于「证据逐条到达」的场景：常态逐条入场动画，积压超过阈值（条数或等待时长）时整批入场；阈值与迟滞参数可直接借用 Codex 的量级（8 条/120ms 进入、2 条/40ms 退出）。 |
| 段哈希缓存、只重绘脏段 | 按模式重写 | React 侧用 `React.memo` + item 级组件隔离天然接近此效果；关键是 reducer 更新时只替换变化 item 的引用，未变化 item 保持引用稳定，避免整列重渲染。 |
| 有界输出渲染 | 可移植模式 | 工具原始输出（抓取 HTML、日志）在卡片内只渲染头尾摘要 + 「展开查看全部」，完整证据走详情抽屉。 |

---

## 4. 工具调用循环：长耗时呈现与并行调度（重点 3）

### 4.1 Codex 怎么做

**单工具的生命周期**（核心层 `EventMsg` → v2 item 映射）：

- Shell 命令：`ExecCommandBegin { call_id, command, parsed_cmd, source }` → `ExecCommandOutputDelta { call_id, output }`（stdout/stderr 增量）→ `ExecCommandEnd { call_id, status, exit_code, output }`。v2 侧对应 `commandExecution` item：`item/started`（`status: inProgress`，带 `command`、`cwd`、`commandActions` 解析结果）→ `item/commandExecution/outputDelta` ×N → `item/completed`（`status: completed/failed/declined`，带 `aggregatedOutput`、`exitCode`、`durationMs`）。
- 文件补丁：`PatchApplyBegin { call_id, changes }` → `PatchApplyEnd { call_id, status, changes }`；v2 `fileChange` item 带 `changes[] { path, kind, diff }`，每个 FileChange 后跟 `turn/diff/updated` 聚合 diff。
- MCP 工具：`McpToolCallBegin { call_id, invocation }` → `McpToolCallEnd { call_id, result }`；v2 `mcpToolCall { server, tool, status, arguments, result?, error? }`。
- Web 搜索：`WebSearchBegin { call_id, query }` → `WebSearchEnd { call_id, results, status }`；v2 `webSearch { query, action? }`，`action` 区分 `search/openPage/findInPage`，结果以不透明 JSON 透传以便向前兼容。
- 图像生成等同理：Begin/End 成对，`call_id` 全程关联。
- 动态工具（客户端注入）：`item/started (dynamicToolCall)` → 服务端发 `item/tool/call` 请求 → 客户端响应 → `item/completed`，与审批共用「服务端请求」通道。

**长耗时工具的呈现要点**：工具在**被决定调用的那一刻**就以 `item/started` 上屏（带人可读的 `commandActions` 解析，如「读取文件 X」「运行测试」），随后输出流式回显，用户能看到命令正在产出什么；`durationMs` 在终态给出耗时。没有「转圈 30 秒后突然蹦出全部输出」的黑盒期。

**并行调度：流式重叠（streaming overlap）**——这是 Codex 工具层最关键的丝滑机制（`core/src/session/turn.rs`、`core/src/stream_events_utils.rs`、`core/src/tools/parallel.rs`）：

1. **不等流结束就派发**：模型流中每个工具调用的 `OutputItemDone` 帧一到，立即 `record_completed_response_item` 落盘该调用项，然后通过 `ToolCallRuntime::handle_tool_call` **急切 spawn** 一个 Tokio 任务执行（`AbortOnDropHandle::new(tokio::spawn(...))`），而不是等 `response.completed` 后批量执行。快工具（`rg`、读文件，15–40ms）在模型还在流式生成后续参数时就已完成，流结束后的工具阻塞时间趋近于零（有专门的 `codex.tool_blocking` tracing span 度量）。
2. **先落盘后派发**：调用项先写入历史再执行，保证流中途断裂时历史与已发生的副作用一致，不出现「工具执行了但历史里没这回事」。
3. **读写锁门控并行度**：`tools/parallel.rs` 用一把 `RwLock` 做准入——支持并行的工具（读类、MCP、PTY）取读锁可并发；变更类工具取写锁独占串行。准入等待可被取消令牌打断（`or_cancel_tool`）。
4. **执行无序、落盘有序**：完成 future 收集进 `FuturesOrdered`，流结束后 `drain_in_flight` 按模型发出顺序逐个取结果写入历史。执行完成顺序可以乱序（快工具先释放锁），但历史顺序严格等于发出顺序，保证重放确定性与 KV-cache 前缀稳定。
5. **恰好一次终态**：`call_state.terminal_outcome_reached`（`AtomicBool` AcqRel swap）保证工具完成与用户中断竞态时只发一个终态事件，不双报。
6. **延迟派发的安全网**：当同步 hook 或 mailbox 排空要求延迟派发时，懒 future 在真正执行前检查取消令牌；若已被取消，合成 `aborted_response` 作为该调用的输出——**每个已落盘的调用必有配对输出**，否则 Responses API 恢复时会因悬空调用报错。
7. **流失败自动清理**：`in_flight` 集合随作用域丢弃时 `AbortOnDropHandle` 自动 abort 所有未完成工具任务，零孤儿进程；动态工具设 `finishes_on_cancellation()` 让其先完成协议级取消握手再退出。
8. **参数流式预览**：大 `apply_patch` 在参数还没流完时，`ToolCallInputDelta` 已增量喂给 diff consumer 生成实时 diff 预览（见 2.1）。

### 4.2 为什么丝滑

- **感知延迟被重叠吃掉**：串行模型是「流时长 + Σ工具时长」，Codex 是「max（流时长， 最后一个工具的完成时刻）」；工具越快、模型流越长，收益越大。
- **每个工具从出生到死亡全程可见**：started 给预期，delta 给过程，completed 给结论与耗时；并行工具各自一张卡片独立推进，慢工具不挡快工具的呈现。
- **一致性不靠运气**：先落盘、恰好一次终态、悬空调用必有合成输出，这三条让并发与中断交织时状态依然可推理。

### 4.3 CommercePilot 可移植性

| 机制 | 评估 | 落地要点 |
|---|---|---|
| 工具 Begin/Delta/End 三段 + `call_id` 关联 | 按模式重写，P0 | 电商工具（抓取、比价、检索、生成物料）统一为 item：started 带人话动作（现有 `toolHuman.ts` 人话化可直接复用在此层）、进度 delta（如「已抓取 12/40 条」）、completed 带结构化结果与耗时。 |
| 输出流式回显 | 按模式重写 | 长抓取/长生成类工具应以进度事件分批回显已获得的证据条目，而不是攒齐后一次性返回；这直接缓解「工具卡转圈无信息」。 |
| 流式重叠派发（不等整轮输出结束） | 按模式重写，P1 | Python 等价物：模型流解析中一旦某个 tool call 的参数闭合，立即 `asyncio.create_task` 派发；`FuturesOrdered` 等价物是「按发出顺序 await 已创建的 task 列表」。注意 asyncio task 创建即调度，天然满足「急切 spawn」语义，比 Rust 还简单。 |
| RwLock 读写门控 | 按模式重写 | 读类工具（检索、抓取、查询）并发，写类工具（上架、改价、发送）串行且走审批；用 `asyncio` 信号量/锁实现，工具注册表声明 `supports_parallel`。 |
| 先落盘后派发 + 悬空调用合成输出 | 按模式重写，P0（一致性） | 工具调用先写事件表再执行；取消/超时后必须为每个已发出调用补一条终态事件（`aborted`/`timeout`），前端与历史都以此收口。 |
| 恰好一次终态（原子标志） | 可移植模式 | 每 tool item 用状态机守卫：`inProgress → completed/failed/declined/aborted` 只允许一次终态跃迁，重复到达的终态事件在 reducer 与后端都幂等忽略。 |
| 参数流式预览（diff consumer） | 按模式重写，P2 | 电商等价物：长文案/报告生成时参数增量预览；优先级低于上述各项。 |

---

## 5. 中断与 Steer（重点 4）

### 5.1 Codex 怎么做

**Steer（转向注入）**：`turn/steer { threadId, input, expectedTurnId }`——把新用户输入注入**正在运行的 turn** 而不新开 turn（`app-server/src/request_processors/turn_processor.rs`、`core/src/session/turn_input.rs`）：

- **校验**：仅用户输入可 steer；无活跃 turn、`expectedTurnId` 与活跃 turn 不匹配、review/compact 类 turn 不可 steer（`ActiveTurnNotSteerable`），均显式报错。`expectedTurnId` 是乐观并发控制：防止消息注入到用户没在看的那一轮。
- **注入时机（安全边界）**：steer 先进入当前 turn 的 `pending_input` 队列，在 `run_turn` 循环顶部、`drain_in_flight` 把所有在飞工具输出落盘**之后**、下一次模型请求构建**之前**被排空。历史顺序恒为：assistant 项与调用 → 调用输出 → steer 用户消息 → 下一次采样。`needs_follow_up = model_needs_follow_up || has_pending_input` 保证有 steer 时 turn 必再采样一轮。**没有任何 harness 把文本注入正在流式输出的模型流内部**，Codex 也不例外。
- **抢占优化（instant_interrupt）**：该特性（默认开）让 steer 到达时取消**当前采样请求**以缩短等待——HTTP/SSE 路径直接丢弃流、丢弃半截 item，用已完成项 + steer 重新采样；WebSocket 路径排空当前响应，Responses-Lite 模型发 `response.interrupt`（`discard_partial_items`）。已在运行的工具继续运行不受影响。
- **呈现**：steer 以普通 `user` 消息落盘（无特殊包装框架），TUI 中 Enter 在运行中即 steer；Esc 在有未确认 steer 时变为「中断并立即重发」：中断当前 turn，把所有 pending steer 合并为一个新 turn，并显示「Model interrupted to submit steer instructions.」。
- **队列是另一条通道**：Tab 把消息放入 TUI 本地队列等 turn 结束（每 idle 发一条）；服务端实验性 `thread/queue/*` 是 SQLite 持久队列，thread 空闲时启动新 turn，中断后队列暂停不自动派发。`turn/start` 在已有活跃 turn 时实际走 `start_or_steer_turn`——语义上等价于 steer，客户端不必先判断状态。

**Interrupt（中断）**：`turn/interrupt { threadId, turnId }` 立即返回 `{}`，服务端请求取消在跑子进程，随后发 `turn/completed { status: "interrupted" }`——客户端以 `turn/completed` 为准判断清理完成（`core/src/tasks/mod.rs`、`core/src/session/handlers.rs` 的 `Op::Interrupt`）：

- **协作式取消 + 宽限期**：先取消取消令牌（CancellationToken），等 100ms 宽限让任务自行收尾，再 hard-abort join handle，并清理 pending 审批。
- **部分输出不落盘**：半截文本与推理不进历史（item 只在 `OutputItemDone` 入历史，delta 不入 rollout），UI 上已流出的半截内容随 turn 终态被标记为中断而非伪装成完整回复。
- **在飞工具合成输出**：宽限期内落定的工具得到合成输出文本——exec 类 `"Wall time: {secs} seconds\naborted by user"`，其他工具 `"aborted by user after {secs}s"`，未派发的 `"aborted before dispatch"`；仍缺输出的调用在构建下一次提示时由 `ensure_call_outputs_present` 补 `"aborted"`（不落盘）。每个调用必有输出的不变量在中断后依然成立。
- **给模型看的中断标记**：向历史写入一条 user 角色的 `<turn_aborted>` 消息，说明「用户有意中断了上一轮；后台统一 exec 进程可能仍在运行；被中止的工具可能已部分执行」——下一轮模型因此能正确理解世界状态（可由 `agents.interrupt_message=false` 关闭；`Replaced` 原因的中断不写标记）。
- **Turn 替换语义**：新 `StartTurn` 在旧 turn 运行时以原因 `Replaced` 中止旧 turn、等其收尾后再启动；`TurnAborted` 携带原因（`Interrupted`/`Replaced`）。同一 thread 恒为单活跃 turn（one task per turn），所有 Op 进同一通道串行分发。
- **后台终端存活**：统一 exec 的后台终端不随中断死亡，另有 `thread/backgroundTerminals/clean` 显式清理。
- **崩溃恢复**：`thread/resume` 重放 rollout 时，残留的 `InProgress` turn 被置为 `Interrupted`、不重跑、悬空调用补 `"aborted"`（托管守护进程的优雅重启例外：`recover_turn_if_idle` 以同一 turn id 重跑）。

### 5.2 为什么丝滑

- **用户永远能插话且不丢上下文**：steer 不需要等 turn 结束、不需要重开会话，修正方向的成本是「下一轮采样生效」，且有 `expectedTurnId` 防注入错位。
- **中断是即时响应 + 确定收尾**：请求立即返回、100ms 宽限后强制收尾、`turn/completed(interrupted)` 给出确定终态；UI 不会停在「正在取消…」的无限等待。
- **中断后的世界状态对模型透明**：合成输出 + `<turn_aborted>` 标记让下一轮不会基于「以为工具成功了」的错误前提继续。

### 5.3 CommercePilot 可移植性

| 机制 | 评估 | 落地要点 |
|---|---|---|
| `pending_input` 安全边界注入 | 按模式重写，P0 | CommercePilot 的 steer 应在「当前专家/工具批次落盘后、下一次规划/采样前」排空；注入点必须显式建模，禁止在工具执行中途改上下文。 |
| `expectedTurnId` 乐观并发校验 | 可移植模式 | 前端发送 steer 时带当前 `runId`/轮次号，后端不匹配则拒绝并提示刷新，避免消息串轮。 |
| instant_interrupt 抢占采样 | 按模式重写，P1 | 长规划期间收到 steer 时可取消当前模型流、丢弃半截规划、用已完成证据 + steer 重新规划；需先有「半截产物不落盘」的纪律。 |
| 取消令牌 + 100ms 宽限 + hard abort | 按模式重写，P0 | Python 等价物：`asyncio.Task.cancel()` + `asyncio.wait_for(..., timeout=宽限)` + 超时后强制结束并合成终态；宽限时长按工具类型分档（纯计算短、外部 HTTP 给其取消传播时间）。 |
| 工具合成输出 + 中断标记进上下文 | 按模式重写，P0 | 中断后为每个在飞工具补终态事件，并在下一轮上下文注入结构化中断说明（如「用户在选品第 3 步中断，抓取已部分完成 12/40 条」），让后续规划基于真实状态。 |
| 单活跃 turn + Op 单通道串行分发 | 可移植模式 | 每 run 一个串行命令队列（steer/interrupt/approve 都进同一队列按序处理），消除并发竞态类 bug。 |
| Esc+pending steer = 中断重发 | 按模式重写，P2 | 前端交互细节：用户连发修正时提供「立即按新方向重跑」一键动作。 |

---

## 6. 审批流（重点 5）

### 6.1 Codex 怎么做

审批是**服务端发起的 JSON-RPC 请求**（带 `id`，客户端必须回响应），与通知流共用同一连接（app-server 协议文档「Approvals」、`codex-rs/protocol/src/approvals.rs`）：

**命令审批时序**：

1. `item/started`：先下发待执行的 `commandExecution` item（`command`、`cwd`、`commandActions`），UI 先渲染「拟执行什么」。
2. `item/commandExecution/requestApproval`（服务端请求）：带 `itemId`、`threadId`、`turnId`、可选 `approvalId`（子命令回调）、`reason`、命令与友好展示字段；实验性字段含 `additionalPermissions`（请求的沙箱扩权）、`proposedExecpolicyAmendment`/`proposedNetworkPolicyAmendments`（持久化授权建议）、`availableDecisions`（服务端建议客户端渲染的精确选项集）；网络类审批以 `networkApprovalContext` 代替命令字段。
3. 客户端响应：`{ decision: "accept" | "acceptForSession" | "decline" | "cancel" | { acceptWithExecpolicyAmendment: {...} } | { applyNetworkPolicyAmendment: {...} } }`。
4. `serverRequest/resolved { threadId, requestId }`：确认该待决请求已解决或被生命周期清理（turn 开始/完成/中断时都会清理并发出此通知）。
5. `item/completed`：终态 item，`status ∈ completed/failed/declined`，带执行输出。

**文件变更审批时序**同构：`item/started`（`fileChange` 带 `changes` diff 摘要）→ `item/fileChange/requestApproval { itemId, threadId, turnId, reason? }` → 响应（`accept`/`decline` 等）→ `serverRequest/resolved` → `item/completed`。注意审批请求本身不带 diff，diff 在先行的 `item/started` 里以 `itemId` 关联——载荷只走一条通道。

**审批期间的 turn 状态**：

- Turn **暂停**等待响应（核心层以 `Op::ApprovalResponse` 回投，`ExecApprovalRequest`/`ApplyPatchApprovalRequest` 事件挂起执行）；Thread 状态广播 `Active { active_flags: [WaitingOnApproval] }`，所有订阅客户端都看得到「在等审批」而非「卡住了」。
- **未应答的审批无限期阻塞 turn**——这是明确的设计取舍：无人值守集成必须显式设置 `approvalPolicy`（如 `never`）或实现自动应答，不能靠超时蒙混。客户端断线时待决请求按 thread 保留（回调以 thread 为键而非连接），`thread/resume` 时向新连接**重发所有仍待决的请求**；turn 终态跃迁（start/complete/abort）会以原因 `turnTransition` 使全部待决请求失败并发出 `serverRequest/resolved`，不留僵尸审批。
- 决策谱系分级：单次批准 `accept`、会话级 `acceptForSession`、带策略修正的批准（把「以后这类命令免审」作为结构化策略修正回传，而非客户端本地记忆）、`decline`（拒绝此项、turn 继续）、`cancel`（拒绝并中止 turn）。「拒绝」与「取消」是两个不同语义，模型能据此决定换路还是停下。
- 同通道的其他服务端请求：`item/tool/requestUserInput`（1–3 个短问题，选项卡式提问）、`item/permissions/requestApproval`（沙箱扩权，响应回传授予的子集）、`item/tool/call`（动态工具）、MCP elicitation 等，全部遵循「请求 → 响应 → `serverRequest/resolved`」模式。

### 6.2 为什么丝滑

- **先看清再决定**：`item/started` 先把拟执行动作完整渲染出来，审批请求随后到达，用户面对的是具体命令/diff 而非抽象弹窗。
- **等待状态全局可见**：`WaitingOnApproval` 标志让任何端（包括列表页）都能显示「等你批准」，把「系统卡住」的误判变成「球在用户这边」的明确信号。
- **审批不丢、不僵**：断线重连重发待决请求、turn 终态自动清理，审批卡不会出现「点了没反应」或「幽灵卡片」。
- **授权粒度结构化**：`acceptForSession` 与策略修正把「别再问我」变成服务端可审计的策略，而非前端本地开关。

### 6.3 CommercePilot 可移植性

| 机制 | 评估 | 落地要点 |
|---|---|---|
| 「item 先行渲染 → 审批请求 → resolved → item 终态」四段式 | 按模式重写，P0 | CommercePilot 的写动作审批（上架、改价、发客服消息）应复用同一模式：先以 item 呈现拟执行动作与证据，再发审批请求；审批结果以同一 item 的终态收口，前端不维护第二套状态。 |
| `WaitingOnApproval` 状态广播 | 可移植模式 | run 状态枚举增加 `waiting_approval`/`waiting_input` 并经 SSE 广播；列表页与详情页共用。 |
| 待决请求以 run 为键、重连重发 | 按模式重写，P0 | SSE 断线重连时先补发未决审批请求再续事件流；run 终态时批量以 `turnTransition` 类原因关闭待决请求并通知前端清卡。 |
| 决策谱系（accept/acceptForSession/decline/cancel） | 按模式重写 | 电商等价物：批准本次 / 本会话同类免审（如同店铺同类改价）/ 拒绝此项继续 / 终止任务；`decline` 必须回传给 Agent 触发换路（与现有 Critic/重规划衔接）。 |
| 无人值守须显式策略 | 可移植模式 | 定时/自动化运行必须显式声明审批策略（自动批准范围或只生成待批队列），禁止「等不到人就无限挂起」；可给审批设业务级超时与升级策略，但语义须显式而非默认蒙混。 |
| `availableDecisions` 服务端下发选项集 | 可移植模式 | 审批卡选项由后端按上下文下发（可选项、推荐项、风险说明），前端只渲染不决策——与 CommercePilot「选项卡 + Other」的既有 UX 标准天然契合。 |

---

## 7. 上下文压缩（重点 6）

### 7.1 Codex 怎么做

**触发条件**（`codex-rs/protocol/src/openai_models.rs`、`core/src/session/context_window.rs`、`core/src/session/turn.rs`）：

- 有效自动压缩阈值 `auto_compact_token_limit() = min(模型配置的 auto_compact_token_limit, 上下文窗口 × 90%)`；另有硬上限 `effective_context_window_percent`（默认 95%）。以 272,000 token 窗口为例：90% = 244,800 触发自动压缩，95% = 258,400 为硬顶。用户配置 `model_auto_compact_token_limit` 只能提前、不能推迟（90% 钳制不可关）；想推迟只能调大 `model_context_window`（不超过模型最大值）。
- 检查点有三：**turn 前**（用户输入落盘前）、**turn 中**（一次需要后续采样的采样步之后、工具循环内，`token_limit_reached` 时）、**turn 后**（仅当 `model_post_turn_compact_threshold_percent > 0` 时在轮间压缩，避免打断任务中段）。模型切换到更小窗口或 `comp_hash` 变化时，用旧模型先压缩再采样。
- 溢出错误本身会使 turn 失败，但**下一轮自动压缩**后继续——溢出不是死局，是压缩的另一种触发路径。

**压缩执行**（`core/src/tasks/compact.rs`、`core/src/compact.rs`、`core/src/compact_remote.rs`）：

- **远程路径**（OpenAI 自有模型默认）：向 Responses API 追加 `compaction_trigger` item 并发送相同工具与指令（复用提示缓存），期望恰好返回一个 `compaction` item（不透明加密 blob），历史被替换为该 blob + 保留的用户消息。
- **本地路径**（其他提供方）：把历史 + 一段简短的交接摘要提示作为 user 消息发出（不带工具），模型生成的文本摘要替换全部 assistant 回复与工具输出，**用户消息逐字保留**。摘要是结构化交接简报（任务状态、关键决定、未决事项、重要引用）。
- 实验性 token-budget 模式在窗口 65% 处异步预压缩（开发中，默认关），思路是把压缩成本移出关键路径。

**呈现**（协议层与 TUI 层）：

- 压缩被建模为标准 item：`contextCompaction { id }`，走 `item/started` → `item/completed` 生命周期（旧版 `compacted { threadId, turnId }` 通知已弃用）。手动触发 `thread/compact/start` 立即返回 `{}`，进度经同一条 turn/item 通知流下发；压缩期间 thread 处于 turn 态，客户端按通知呈现进度 UI。
- TUI 显示两行明确文案：`Compacting context` → `Context compacted`，并有常驻的上下文余量指示（`/status` 与状态行 `context-remaining` 显示百分比，基于 95% 可用窗口减 12,000 基线 token 计算）。用户在压缩发生前就能从余量指示预判，压缩中知道在干什么，压缩后知道完成了——全程无黑盒。
- 压缩 turn 不可 steer（见第 5 节），TUI 把期间的 steer 排队到压缩后发送。

### 7.2 为什么丝滑

- **压缩是可见的一等公民而非后台黑魔法**：有 item、有状态文案、有余量预告；长任务跑数小时不断档，用户不焦虑「是不是把上下文弄丢了」。
- **触发点选在采样边界**：turn 前/工具步后检查，永不在一次采样中途硬切；post-turn 模式更把压缩完全移到任务间隙。
- **用户原话永不摘要化**：只压缩模型与工具的产出，需求原文逐字保留，压缩不漂移任务定义。

### 7.3 CommercePilot 可移植性

| 机制 | 评估 | 落地要点 |
|---|---|---|
| 90% 触发 / 95% 硬顶双阈值 | 按模式重写 | CommercePilot 单 run 上下文通常短于编码会话，但多专家协作 + 大量证据回填会累积；建议以「证据 token 预算」建模：达到预算 90% 时把早期证据折叠为结构化摘要（保留引用 id 与哈希），95% 时强制折叠并在结论中标注。阈值按模型窗口配置化。 |
| `contextCompaction` item + 状态文案 | 可移植模式 | 折叠发生时发 `item/started/completed (contextCompaction)`，前端呈现「正在整理上下文…/上下文已整理」；与证据硬门（source+time+hash）兼容：摘要必须保留证据引用链，不可只留自然语言。 |
| 用户输入逐字保留、只压模型/工具产出 | 按模式重写，P0（正确性） | 折叠对象限定为工具原始输出与中间推理；用户目标、约束、已确认参数永不摘要化。 |
| post-turn 轮间压缩 | 可移植模式 | 长任务在「一轮专家协作结束、下一轮开始前」做折叠，避免在证据收集半途折叠导致重复抓取。 |
| 上下文余量指示 | 按模式重写，P2 | 运营端可显示「上下文余量」小指示，帮助用户理解为何 Agent 开始引用摘要而非原文；非必需，但对长任务信任感有帮助。 |
| 远程不透明压缩（Responses API） | 不适用 | 依赖 OpenAI 服务端能力；CommercePilot 走 Qoder/自有模型路由时不可用，本地摘要路径是唯一选择。 |

---

## 8. 错误恢复（重点 7）

### 8.1 Codex 怎么做

Codex 把错误分成四层吸收，每层都有独立计数、退避与 UI 事件（`core/src/responses_retry.rs`、`core/src/client.rs`、`codex-client/src/retry.rs`、`core/src/util.rs` / `async-utils/src/backoff.rs`、`model-provider-info/src/lib.rs`）：

1. **请求层重试**（`request_max_retries`，默认 4，上限 100）：首个 token 到达前的 HTTP 失败（5xx、传输错误）。HTTP 层分类开关 `RetryOn { retry_429, retry_5xx, retry_transport }` 决定哪些状态可重试。
2. **流层重试**（`stream_max_retries`，默认 5，上限 100）：流已开始后断开。`stream_idle_timeout_ms`（默认 300,000ms）判定「流假死」：超时无事件即按断流处理触发重试。
3. **退避策略**：基础退避 `200ms × 2^(n-1)` ±10% 抖动；服务端给出的 `Retry-After` / 错误体中的「try again in Ns」解析出的延迟（`try_parse_retry_after`、`err.retry_delay()`）优先于本地退避。限流类错误在流层会尊重服务端延迟（早期版本曾因只认 OpenAI 措辞而误退避，issue #4161 后修复为多格式解析）。
4. **连接失败无限重试**（`unbounded_connection_retries`，默认开）：纯连接类失败（DNS、代理、TLS、离线）不计入上述上限，以 5s→60s 退避无限重试，UI 显示 `Reconnecting... waiting for network`；用户可随时 Ctrl-C/Esc 中断。
5. **传输降级**：内置 OpenAI 提供方先走 WebSocket，5 次流重试耗尽后降级 HTTPS 并重置计数再来一轮（日志 `Falling back from WebSockets to HTTPS transport.`）；消息超限或服务端 426 时直接降级不消耗重试。
6. **中途断流的语义：重启请求而非续写**：提示由 `clone_history()` 重建——已完成 item 与已排空工具输出保留，半截 item 丢弃，重新采样。核心永不发「请继续」式续写提示，避免重复执行已发生的工具调用（工具副作用不可重放）。流重试期间已 spawn 的工具任务随 `in_flight` 丢弃被 abort（见 4.1），不留孤儿。
7. **错误事件不打断 turn 的部分**：可恢复错误以 `StreamError { message, retry_attempt }` 事件上报（UI 显示 `Reconnecting... n/5`，发布版在 WebSocket 模式下隐藏 `1/5` 避免噪音）；`Warning` 事件承载非致命问题；只有不可恢复错误才发 `Error { message, info: CodexErrorInfo }` 并以 `turn/completed { status: failed }` 收尾。`CodexErrorInfo` 是类型化错误分类：`ContextWindowExceeded`、`UsageLimitExceeded`、`HttpConnectionFailed`、`ResponseStreamConnectionFailed`、`ResponseStreamDisconnected`、`ResponseTooManyFailedAttempts`、`BadRequest`、`Unauthorized`、`SandboxError`、`InternalServerError`、`Other`，带 `httpStatusCode` 时透传——前端可按类型映射文案与动作（如 `Unauthorized` → 引导重新登录，`ContextWindowExceeded` → 下一轮自动压缩）。
8. **崩溃恢复**：进程崩溃后 `thread/resume` 把残留 InProgress turn 置为 Interrupted 并停下（不自动重跑），悬空调用补 `"aborted"`；用户显式发新输入继续。这与「连接失败无限重试」形成对照：网络抖动自动扛，进程级故障诚实停下等用户。

### 8.2 为什么丝滑

- **瞬时故障对用户近乎无感**：断流、5xx、限流在 turn 内部被吸收，用户只看到一行 `Reconnecting... 2/5`，任务不丢、不用重发指令。
- **重试有界且可预期**：计数、退避、服务端延迟优先——不会疯狂重试打爆限流，也不会无声挂死（idle timeout 兜底假死流）。
- **失败时给的是可行动的分类**而非原始异常堆栈：类型化 `CodexErrorInfo` 让 UI 能给「下一步做什么」。

### 8.3 CommercePilot 可移植性

| 机制 | 评估 | 落地要点 |
|---|---|---|
| 请求/流双计数重试 + idle timeout | 按模式重写，P0 | 模型调用层区分「首 token 前失败」与「流中途断开」两类计数；流空闲超时（如 60–120s 无事件，按模型特性调）判定假死并触发重试/换路——直接对应 CommercePilot 现有看门狗的职责，应下沉到模型客户端层而非只靠外部 sweep。 |
| 退避 200ms×2^n ±10% 抖动、服务端延迟优先 | 可移植代码（公式） | 十行级纯函数，可直接移植实现（注明 Apache-2.0 出处）；解析 `Retry-After` 头与错误体延迟。 |
| 连接失败无限重试 + 可见状态 | 按模式重写，P1 | 抓取类工具与模型连接的纯连接失败可长退避重试并在工具卡显示「等待网络恢复…」；须有总时长上限与用户可中断，避免无限挂起与现有看门狗冲突。 |
| 重启请求而非续写（丢半截、保已完成） | 按模式重写，P0 | 流断开后以「已完成 item + 已落盘工具输出」重建上下文重新采样；严禁对已执行写工具重放。半截文本在 UI 上标记为已丢弃而非拼接到新回复。 |
| `StreamError { retry_attempt }` 可见重试事件 | 可移植模式 | 重试必须发事件：`item/retrying { attempt, maxAttempts, reason, nextRetryInMs }`，前端在原卡片内显示「正在重试 2/5」，不新开卡片、不打断时间线。 |
| 类型化错误分类 `CodexErrorInfo` | 按模式重写，P0 | 建立 CommercePilot 自己的错误分类枚举（如 `ModelStreamDisconnected`、`ModelRateLimited`、`ToolTimeout`、`SourceUnavailable`、`EvidenceInsufficient`、`AuthExpired`、`QuotaExceeded`），每类映射前端文案与恢复动作（重试/换源/等用户补配置），与现有「证据不足先诊断再换路」规则衔接。 |
| 传输降级（WS→HTTPS） | 不适用/弱相关 | CommercePilot 模型接入以 HTTP/SSE 为主，无等价双传输；等价物是「主模型路由失败 → 备用模型/规则引擎降级」且必须发可见降级事件，禁止静默降级冒充正常（与现有诚实标注规则一致）。 |

---

## 9. 首 Token 延迟优化：规划与首个可见事件之间如何填充（重点 8）

### 9.1 Codex 怎么做

Codex 没有「等规划完再说话」的阶段——从用户回车到首个可见事件之间被一连串即时事件填满：

1. **即时三连发**：`turn/start` 立即返回 Turn 对象 → `turn/started` → `item/started (userMessage)` 回显用户输入。UI 在网络往返内进入运行态并展示用户消息，零真空。
2. **推理摘要先行**：模型推理期间，`item/started (reasoning)` 后紧跟 `item/reasoning/summaryTextDelta` 流——推理摘要是模型边想边产出的可读文本，`summaryPartAdded` 分段。用户看到的是「正在想什么」的实时摘要，而不是转圈。摘要粒度由 `summary` 参数控制（`concise` 等），`effort` 控制推理深度（低 effort 更快出首 token）。
3. **Commentary 阶段文本**：`agentMessage` 带 `phase` 判别：`commentary`（中途进展叙述，如「我先看一下失败的测试」）、`partial_answer`（稳定但未终局的答案段）、`final_answer`（终局答案）。模型被鼓励先输出 commentary 再调工具，UI 据 phase 决定呈现样式（进展叙述弱化、终局答案突出）；phase 缺失时按「未知」兼容处理。Responses API 的 `phase` 参数同时帮助模型区分历史中的进展叙述与最终答案，提升多轮质量。
4. **计划即时上屏**：`turn/plan/updated` 在 Agent 形成/变更计划的瞬间下发结构化步骤（含每步状态），计划模式下还有 `item/plan/delta` 流式呈现计划文本。用户先看到「打算怎么做」，再看到执行。
5. **工具意图即时上屏**：工具参数还在流式生成时，`OutputItemAdded` 已触发 `item/started` 占位，大 patch 还有参数增量 diff 预览（见 4.1）；工具一决定就可见，不等参数齐备。
6. **状态行常驻填充**：TUI 状态区持续显示 Working 指示、已用时长、token 活动（`thread/tokenUsage/updated` 流式更新）、上下文余量、限流状态。即使模型在深度推理无文本产出，时长与 token 计数仍在跳动——「活着」的信号不依赖文本 delta。
7. **提示缓存保首 token**：请求构造保持历史前缀稳定（工具结果按发出顺序落盘、压缩复用相同工具与指令），最大化服务端 KV/提示缓存命中，压低真实首 token 延迟；无状态全量历史发送模式兼容 Zero Data Retention。
8. **采样与工具重叠**（见 4.1）：首 token 之后工具立即跟上，整体感知延迟由「最慢的一段」而非「各段之和」决定。

### 9.2 为什么丝滑

- **真空期被结构性消灭**：每一毫秒的等待都有对应的可见事件类型——没有「系统在干什么完全不可见」的区间。
- **填充物是真信息而非假进度**：推理摘要、计划步骤、工具意图都是模型真实产出，用户获得的是可判断方向是否正确的信息，还能在跑偏时及时 steer。
- **phase 区分避免了「进展叙述被当结论」**：用户能分辨「它在汇报进展」与「它给出了答案」，信任感不被流式文本稀释。

### 9.3 CommercePilot 可移植性

| 机制 | 评估 | 落地要点 |
|---|---|---|
| 即时三连发（创建即返回 + started + 输入回显） | 可移植模式，P0 | run 创建接口立即返回并经 SSE 发 `run/started` 与用户目标回显 item；这是消灭「点了没反应」最便宜的一步。 |
| 推理摘要流 | 按模式重写，P0 | Qoder 规划单次约 56–61s（已知事实）是 CommercePilot 最大的真空期：若模型支持流式推理摘要，应直接转发为 `item/reasoning/summaryTextDelta` 类事件；若不支持流式，则把规划拆为「先产出结构化计划骨架（快）→ 逐项细化（流式）」两段，或以已确定的确定性步骤（如已识别的意图、已选定的数据源清单）作为首批可见事件填充，禁止用假进度条冒充。 |
| commentary/partial/final 三阶段 | 按模式重写，P1 | 专家 Agent 的中途汇报（「已拿到 3 个渠道的价格，正在核对规格」）标 `commentary`，阶段性结论标 `partial`，Critic 通过后的结论标 `final`；前端据此分层呈现，且只有 `final` 可进入「结论」区。 |
| 计划结构化上屏（plan/updated） | 可移植模式，P0 | 规划一产出即发 `run/plan/updated`（步骤 + 状态），后续每步状态变化增量更新；用户在执行前就能看到全貌并可 steer 改计划。 |
| 状态行：时长 + token + 阶段 | 可移植模式 | run 头部常驻显示已用时长、当前阶段、已收集证据数、重试状态；这些由后端事件驱动而非前端本地计时猜测。 |
| 前缀稳定保缓存 | 按模式重写，P2 | 多轮采样保持消息前缀不变、新内容只追加；工具结果顺序确定化。收益取决于模型服务商的缓存策略，属优化项。 |

---

## 10. 横切机制：断线、重连与多端一致

Codex 的 Web 形态值得单独一提：浏览器经 HTTP/SSE 与后端通信，worker 在容器内跑 App Server；任务状态与进度全在服务端，标签页关闭任务继续，**流式协议 + 持久化 thread 使新会话能重连、追赶、渲染一致时间线而不在客户端重建状态**。配合第 6 节的待决审批重发、第 5 节的崩溃 turn 置 Interrupted，构成完整的「断线不丢事」闭环。

对 CommercePilot（SSE 形态与此同构）的可移植要点：

- 每条 SSE 事件带单调递增 `seq`；前端重连时带 `lastSeq`，后端补发缺失事件，超出保留窗口则发全量快照事件对齐。
- 补发顺序：先补未决审批/待输入请求（用户要行动的），再补事实事件，最后对齐状态类事件的最新值。
- 服务端为事实源：前端刷新页面后仅凭事件重放即可重建 run 视图，不依赖 localStorage 残留状态。

---

## 11. 「Codex 机制 → CommercePilot 现状差距」对照表

> 现状列基于任务给定事实推断：后端 `agent_events.py` 有事件流 + SSE、15s 心跳、Qoder 规划单次约 56–61s 靠心跳保可见、前端 `runReducer.ts` 消费事件、工具卡 `toolHuman.ts` 人话化、看门狗 `agent_watchdog.py` 10s sweep。全部标注待核，落地前须逐项核对代码。

| # | Codex 机制 | CommercePilot 现状（推断，待核） | 差距等级 | 建议动作 |
|---|---|---|---|---|
| 1 | Item 三段生命周期（started/delta/completed，completed 为权威） | 有事件流与 `runReducer.ts` 消费，但事件是否按 item 生命周期规整、是否有「终态权威覆盖」规则待核 | 高 | 定义统一事件契约：每 item 稳定 id + 三段生命周期 + 终态整段替换语义；reducer 实现 delta 追加/completed 覆盖。 |
| 2 | `turn/start` 立即返回 + `turn/started` + 输入回显三连发 | run 创建是否立即返回、首个可见事件延迟待核 | 高 | 创建接口立即返回 runId；SSE 首发 `run/started` 与目标回显 item。 |
| 3 | 推理摘要流填充规划期 | Qoder 规划 56–61s 靠 15s 心跳保可见——心跳只证明「活着」，不传递信息 | **最高** | 转发模型流式推理摘要；不支持流式则拆两段规划（骨架先行）或以确定性中间产物填充。心跳保留作连接保活，但不再承担「进展可见」职责。 |
| 4 | 工具 Begin/Delta/End + 输出流式回显 | 有工具卡与 `toolHuman.ts` 人话化；工具是否有进度 delta、长抓取是否分批回显待核 | 高 | 工具统一三段事件；长工具发进度 delta（已完成计数/已获证据条目）。 |
| 5 | 流式重叠派发 + RwLock 读写门控 | 工具是否等整轮模型输出结束才派发、并行策略待核 | 中 | 参数闭合即 `create_task` 派发；工具注册表声明并行安全性，读并发、写串行。 |
| 6 | 先落盘后派发 + 悬空调用合成输出 + 恰好一次终态 | 取消/超时后工具是否都有终态事件待核 | 高 | 工具调用先写事件表；所有终态路径（成功/失败/取消/超时）必发终态事件；状态机守卫防双终态。 |
| 7 | Steer 安全边界注入 + `expectedTurnId` 校验 | 是否有 steer 通道、注入时机是否显式建模待核（已知有 steer 206ms 的历史验证记录，机制完备度待核） | 中 | steer 进 `pending_input` 队列，在工具批次落盘后、下次采样前排空；带轮次号校验。 |
| 8 | 中断：取消令牌 + 100ms 宽限 + 合成输出 + `<turn_aborted>` 上下文标记 | 中断后在飞工具与上下文如何收口待核 | 高 | 取消 + 分档宽限 + 工具合成终态 + 结构化中断说明注入下一轮上下文。 |
| 9 | 审批四段式 + `WaitingOnApproval` 广播 + 重连重发待决请求 | 有审批卡（历史记录）；审批是否走「item 先行 + resolved 收口」、断线后审批卡是否恢复待核 | 高 | 审批绑定 item 生命周期；run 状态含 `waiting_approval`；重连先补发待决审批。 |
| 10 | 决策谱系 accept/acceptForSession/decline/cancel + `availableDecisions` | 审批选项是否服务端下发、decline 是否触发换路待核 | 中 | 选项与推荐由后端下发；decline 回传 Agent 触发重规划/换路。 |
| 11 | 分层重试（请求 4 / 流 5 / 连接无限）+ 退避 + 服务端延迟优先 | 模型流断开是否有分层重试、退避参数待核；现有看门狗 10s sweep 属外部兜底 | 高 | 重试下沉模型客户端层：双计数 + idle timeout + 退避公式；看门狗退为最后防线。 |
| 12 | `StreamError { retry_attempt }` 可见重试 + 类型化 `CodexErrorInfo` | 重试是否对用户可见、错误是否分类映射待核 | 高 | 重试发事件并在原卡片显示进度；建立错误分类枚举与文案/动作映射表。 |
| 13 | 帧率限流 + 事件合并渲染 | `runReducer.ts` 是否逐事件触发渲染、高频 delta 下是否卡顿待核 | 中 | 事件入缓冲，rAF/16–50ms 批量 flush；item 组件 memo 隔离。 |
| 14 | 换行门控 + 稳定前缀/可变尾部 + 表格扣留 | 流式 Markdown 是否整段重渲染、表格是否跳变待核 | 中 | 只提交完整块进已渲染区；表格扣留至闭合；completed 时整段对齐。 |
| 15 | 双档排空（smooth/catch-up + 迟滞） | 证据逐条入场是否有积压策略待核 | 低 | 借用阈值量级实现积压整批入场。 |
| 16 | 上下文压缩 item + 90%/95% 双阈值 + 用户输入逐字保留 | 长 run 证据累积是否折叠、折叠是否保留引用链待核 | 中 | 证据预算双阈值折叠为结构化摘要（保留 id/哈希引用）；用户目标与已确认参数永不折叠。 |
| 17 | commentary/partial/final 三阶段 phase | 专家中途汇报与最终结论是否分层呈现待核 | 中 | 事件带 phase；只有 final 进结论区，commentary 弱化呈现。 |
| 18 | 有界队列 + `-32001` 过载信号 + 通知可裁剪 | SSE 缓冲是否有界、慢客户端处理待核 | 中 | 每 run 有界事件缓冲；溢出发过载事件引导前端拉快照；按页面订阅事件子集。 |
| 19 | Rollout 持久化 + seq 补发 + 快照对齐 | SSE 断线重连是否补发、刷新页面能否重建视图待核 | 高 | 事件带 seq；重连补发 + 超窗快照；前端视图纯由事件重放构建。 |
| 20 | `turn/plan/updated` 结构化计划 + 状态行（时长/token/余量） | 计划是否结构化上屏、run 头部状态是否事件驱动待核 | 中 | 计划产出即发结构化事件并增量更新步骤状态；头部状态由事件驱动。 |

---

## 12. 移植优先级建议（供排期参考，非本任务范围）

**P0（直接消灭「静默卡住」类投诉）**

1. 事件契约规整：Item 三段生命周期 + 终态权威覆盖 + seq 补发（差距 #1、#19）。
2. 规划期真空填充：推理摘要流或两段规划（差距 #3）——这是当前 56–61s 心跳保可见的直接替代。
3. 工具三段事件 + 进度 delta + 终态必达（差距 #4、#6）。
4. 分层重试 + 可见重试事件 + 错误分类（差距 #11、#12）。
5. 审批四段式 + waiting 状态广播 + 重连重发（差距 #9）。

**P1（把「能用」变「丝滑」）**

6. 流式重叠派发 + 读写门控（差距 #5）。
7. 中断收口完备化：宽限、合成输出、上下文标记（差距 #8）；steer 安全边界 + 抢占采样（差距 #7）。
8. 渲染合并 + 换行门控 + 表格扣留（差距 #13、#14）。
9. phase 三阶段分层呈现（差距 #17）。

**P2（长任务与规模化）**

10. 上下文折叠双阈值（差距 #16）、双档排空（#15）、过载与订阅裁剪（#18）、前缀缓存优化。

---

## 13. 许可证与借用方式说明

- `openai/codex` 仓库整体以 **Apache License 2.0** 发布：允许使用、复制、修改、分发（含商业用途），条件是保留版权声明与许可文本、标注修改、并在分发时附带 NOTICE（如有）；Apache-2.0 不授予商标权，不得以 OpenAI/Codex 名义背书。
- CommercePilot 为 Python（FastAPI）+ TypeScript（React）栈，Codex 为 Rust 实现，**不存在可直接复制粘贴的代码**；本报告所有「可移植代码」条目指算法级小片段（如退避公式、帧率限流纯函数）在目标语言中的等价重写，落地时应在文件头注明「算法借鉴自 openai/codex（Apache-2.0）」及对应源文件路径。
- 协议设计本身（事件命名、生命周期模式、状态机划分）属于思想与接口层面的借鉴，照此设计自有契约不构成对 Rust 源码的复制；但若将来生成与 Codex app-server 兼容的客户端绑定或直接引用其 JSON Schema，应保留其许可声明。
- 第三方研究报告（DeepWiki、源码解析博客等）仅作研读交叉验证，未复制其文本；本报告结论以官方协议文档与源码结构为准绳。

---

## 14. 主要来源

**官方一手来源**

- `openai/codex` 仓库（Apache-2.0）：`codex-rs/app-server/README.md`（协议、生命周期、事件、审批的权威文档）；`codex-rs/protocol/src/protocol.rs`（Op/EventMsg 定义）；`codex-rs/app-server-protocol/src/protocol/v2/item.rs`（ThreadItem 定义）；`codex-rs/core/src/session/turn.rs`、`turn_input.rs`、`input_queue.rs`（turn 循环与 steer）；`core/src/tools/parallel.rs`、`core/src/stream_events_utils.rs`（并行工具与流式重叠）；`core/src/tasks/mod.rs`、`tasks/compact.rs`（中断与压缩任务）；`core/src/responses_retry.rs`、`core/src/client.rs`（重试）；`core/src/event_mapping.rs`、`app-server-protocol/src/protocol/thread_history.rs`（事件翻译与历史折叠）；`tui/src/tui/frame_rate_limiter.rs`、`tui/src/markdown_stream.rs`、`tui/src/streaming/controller.rs`、`chunking.rs`、`commit_tick.rs`（TUI 渲染节流）。
- OpenAI 工程博客：《Unlocking the Codex harness: how we built the App Server》（三级原语、双向 JSON-RPC、翻译层、Web 重连模型）；《Unrolling the Codex agent loop》（agent loop 基础）。

**源码级第三方研究报告（交叉验证用，均锚定具体 commit）**

- DeepWiki「Protocol and Message Types」「Threads, Turns, and the Event Stream Model」（SQ/EQ、EventMsg 分类、ThreadState/ThreadWatchManager、事件翻译表）。
- bubble 研究报告 14「Turn control in agent harnesses」与 13「Context compaction」（基于 `openai/codex@33ffb6f` 的 steer/interrupt/compaction 源码级考证，含文件行号）。
- 「Streaming Tool Overlap」源码解析（`turn.rs`/`parallel.rs` 的 FuturesOrdered 重叠派发细节）。
- Codex TUI 架构拆解（ChatWidget/StreamController/TableHoldbackScanner）；GitHub PR #8499、#10461（帧率限流与双档排空的演进记录）。
- Codex 知识库系列（app-server 协议、限流重试管线、上下文压缩阈值、v0.145 渲染管线），结论与上述一手来源一致处方予采信。

---

## 15. 待核清单（落地前须核对的 CommercePilot 现状）

1. `agent_events.py` 的事件类型全集与命名、是否已有 item 级生命周期与终态权威规则、事件是否带单调 seq、SSE 缓冲是否有界。
2. Qoder 规划调用是否支持流式输出（推理摘要/分段计划）；不支持时两段规划的可行切分点。
3. `runReducer.ts` 对 delta 与终态的处理规则、渲染触发频率、item 组件隔离情况。
4. 工具执行的派发时机（是否等整轮输出）、并行策略、取消/超时后的终态事件完备性。
5. steer 通道的现有实现与注入时机；中断时在飞工具与上下文的收口方式。
6. 审批请求的载体（事件内嵌 vs 独立请求）、断线重连后待决审批的恢复路径、decline 的后续处理。
7. 模型客户端的重试现状（计数、退避、idle timeout）与看门狗 `agent_watchdog.py` 的职责边界。
8. 长 run 的上下文/证据累积与折叠现状。

以上八项核对完成后，第 11 节对照表的「推断」即可转为确切差距，P0 清单可直接进入排期。
