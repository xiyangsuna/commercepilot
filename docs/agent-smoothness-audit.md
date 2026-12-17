# Agent 丝滑度审计报告（2026-12-17）

> 审计方式：试用栈（后端 127.0.0.1:8000，Qoder Ultimate 模型）真跑 4 个真实任务，
> 用真 SSE 长连接逐条记录事件到达时刻（单调钟）与服务端 `occurred_at`；
> 再把录得的到达流喂给前端 `live/client.ts` 的 ingest/flushBuffer 逻辑复刻模拟器，
> 量化「用户实际看到事件」的时刻。原始记录与脚本在
> `backend/evidence/agent-smoothness/`（`audit_harness.py`、`simulate_frontend.py`、
> `T1..T4.json`、`summary.json`、`frontend-visible.json`、`audit-run.log`）。
> 本报告只做审计，未改任何产品代码。

## 1. 量化汇总

### 1.1 后端事件流（SSE 到达口径）

| 指标 | T1 选品 | T2 客服 | T3 经营复盘 | T4 长任务 |
|---|---|---|---|---|
| 指令 | 宠物用品选品建议 | 客服回复草稿 | 订单/库存/退款复盘 | 选品+利润+文案 |
| 最终状态 | completed | completed | completed | completed |
| 总时长 | 101.0s | 28.7s | 104.6s | 89.7s |
| 提交→首事件 | 0.28s | 0.16s | 0.23s | 0.16s |
| 提交→首个有内容事件（plan.created） | **54.7s** | **22.2s** | **88.6s** | **42.3s** |
| 首内容占总时长 | 54% | 77% | 85% | 47% |
| 事件总数 | 137 | 77 | 173 | 140 |
| 到达间隔 p50 / p95 | 0.0s / 6.0s | 0.0s / 2.0s | 0.0s / 2.0s | 0.0s / 6.0s |
| 最大静默（到达口径） | 16.1s | 14.1s | 16.1s | 16.1s |
| >10s 静默次数 | 3 | 1 | 6 | 3 |
| 1s 窗口到达峰值 | 35 条 | 39 条 | 35 条 | 35 条 |
| 传输延迟（occurred→到达）p50/p95/max | 1.01/1.94/2.02s | 0.84/1.93/2.03s | 1.05/1.95/2.0s | 1.0/1.94/2.0s |
| message.delta 条数 | **0** | **0** | **0** | **0** |
| message.status（waiting）条数 | 4 | 2 | 6（两轮 LLM） | 3 |
| 工具调用数 / 最长工具观测时长 | 10 / 8.0s | 3 / 2.0s | 8 / 0.0s* | 11 / 6.0s |
| 带 tool.progress 的工具 | 0/10 | 0/3 | 0/8 | 0/11 |
| input.required（全部自动填充） | 2 | 1 | 1 | 2 |
| approval.required | 0 | 0 | 0 | 0 |
| 最大单事件载荷 | 13.1KB（conclusion） | 6.2KB（conclusion） | 7.1KB（plan） | 12.2KB（conclusion） |

\* T3 工具本身均 <300ms，观测时长被 2s SSE 网格吞没（started 与 completed 同批到达）。

### 1.2 前端可见口径（live/client.ts 逻辑复刻模拟）

前端订阅层会丢弃未登记的命名事件并按 seq 保序缓冲（缺口 3s 超时跳过）。
把同一到达流过这层逻辑后，用户真正看到事件的时刻：

| 指标 | T1 | T2 | T3 | T4 |
|---|---|---|---|---|
| 被订阅层丢弃的事件 | 17 条 | 13 条 | 32 条 | 17 条 |
| 触发快照补齐信号 | 12 次 | 10 次 | 16 次 | 13 次 |
| 事件可见延迟 p50 / p95 / max | 6.0 / 9.0 / 9.0s | 13.0 / 23.0 / 26.0s | 21.0 / 29.9 / 32.9s | 4.0 / 7.0 / 7.0s |
| 延迟 >2.9s 的可见事件占比 | 118/120 | 62/64 | 139/141 | 108/123 |
| 首个有内容事件可见时刻 | 60.7s | 28.2s | 91.6s | 48.3s |
| 首个工具结果可见时刻 | 65.7s | **43.2s（任务已在 28.7s 完成）** | 100.6s | 53.3s |
| 前端可见最大静默 | **57.4s** | 25.1s | 47.2s + 44.2s | 43.1s |
| 同一时刻可见爆发峰值 | 29 条 | 11 条 | 23 条 | 24 条 |

注：快照补齐（loadSnapshot）能部分挽救计划卡与运行状态（快照含 plan/run_status），
但工具卡、反思、路线切换、证据缺口等事件派生呈现不经快照，仍按上表延迟；
且每次快照信号 = snapshot+evidence+artifacts 三个请求 + 全量重渲染（见 S7）。

### 1.3 一句话结论

不顺畅不是单一原因，而是三段叠加：**规划期 22–89s 本就无内容产出（S2）→
产出被 2s SSE 网格压成「静默—洪水」交替（S4）→ 前端订阅层再丢事件、
缓冲 3s×N 把洪水推迟 4–33s 并触发快照风暴（S1）**。用户感知到的
「中间断掉、突然蹦出一堆、结论最后一下子出来」与三段的量化特征一一对应。

---

## 2. 问题清单

### S1（最严重）前端事件注册表漏登记：事件被 EventSource 吞掉，seq 缺口缓冲把后续事件推迟 3s×N

- **现象**：后端正常产出的事件在前端成批迟到数秒到数十秒；任务已完成，
  工具卡还在陆续冒出来（T2 首个工具结果可见时刻 43.2s，任务 28.7s 已完成）。
- **量化证据**：4 任务共 79 条事件被丢弃（T1 17、T2 13、T3 32、T4 17）；
  可见延迟 p50 为 4.0–21.0s、max 7.0–32.9s；98% 以上可见事件延迟 >2.9s；
  每任务触发 10–16 次快照补齐信号。
- **影响**：这是「卡顿感」的最大单一来源——后端 1s 内产出的事件，
  用户要等 6–30s 才看到，且以 11–29 条同簇爆发的形式出现。
- **根因定位**：`frontend/src/live/client.ts:174` `RUN_EVENT_TYPES` 只登记了
  部分命名事件。后端实际产出但未登记的类型包括 `message.status`、
  `conclusion.emitted`、`requery.started`、`decider.decision`、
  `memory.recalled`、`memory.conflict`、`tool.result_compressed`、
  `tool.routed`、`tool.budget_allocated`、`tool.args_repaired`、
  `tool.parallel_started`、`assumption.verified`、`plan.round`、
  `watchdog.*`、`approval.timeout` 等。EventSource 对未注册的命名事件
  不触发任何监听器（`client.ts:327` 只对登记类型 addEventListener，
  通用 `message` 监听器收不到命名帧）。被吞事件仍占用 seq，
  `ingest/flushBuffer`（`client.ts:237/265`）按 seq 保序缓冲，
  缺口要等 `GAP_TIMEOUT_MS=3000`（`client.ts:199`）超时才跳过；
  丢弃事件散布全程时，后续事件反复叠加 3s 惩罚（T3 累积到 33s）。
  reducer 同样没有这些类型的 case（`runReducer.ts` switch 无
  `message.status`/`conclusion.emitted`/`plan.round` 等），
  即使登记了也只更新 `lastEventAtMs`。

### S2 规划期 22–89s 无任何有内容产出，占总时长 47–85%

- **现象**：提交后立刻有 run.queued/run.started（0.2s），随后长时间
  只有「正在理解目标并拆解计划」一行字，计划卡在 22–89s 后才出现。
- **量化证据**：首个有内容事件（plan.created）到达时刻 T1 54.7s、
  T2 22.2s、T3 88.6s、T4 42.3s。T3 是两次串行 LLM 调用
  （44.4s 第一次 completed → 立刻第二次 waiting → 88.6s），
  第一次调用的结果没有产生任何可见事件（仅 budget.updated）。
  规划期静默段：T3 有 6 段 >10s 静默，全部位于规划期。
- **影响**：用户对「丝滑」的第一印象在此定型：一个 29s 能做完的客服任务，
  77% 的时间在等规划；经营复盘 85% 时间无内容。
- **根因定位**：`backend/app/agents/llm_client.py:442` 非流式 provider
  （Qoder CLI）走 `chat_stream` 的 waiting→final 分支，单次规划调用
  22–55s 零产出；`agent_supervisor.py:602` `emit_llm_stream` 只能
  每 15s 发一条 `message.status` 心跳（见 S3）。T3 的双调用串行
  （规划校验/二次规划路径）使等待翻倍，且第一次调用无中间产出事件
  （如「已理解目标，正在拆步」类 commentary）。

### S3 心跳三层失效：15s 心跳到不了用户眼前，状态行反而误报「正在确认运行状态」

- **现象**：规划期状态行在 15s 后追加「· 正在确认运行状态…」，
  读起来像连接出了问题；心跳本身从不改变任何可见文案。
- **量化证据**：4 任务共 15 条 `message.status(waiting)` 心跳，
  前端可见 0 条。前端可见最大静默 25–57s 期间，状态行 stale 标记
  （>15s 无事件）持续点亮。
- **影响**：后端为「禁止无声长等」设计的心跳机制在呈现层完全失效，
  用户把正常规划误读为卡死/断连——与用户原话「怎么中间还会断掉」吻合。
- **根因定位**：三层叠加——① `message.status` 未登记进
  `RUN_EVENT_TYPES`（S1），EventSource 直接吞掉；
  ② reducer 无 `message.status` case，`payload.elapsed_s/note`
  （后端已带「模型规划中」+ 已用秒数）无人消费；
  ③ `RunStatusLine.tsx:74` stale 阈值 15s 与心跳周期 15s 同值，
  即使心跳到达也会在边界闪烁。另：心跳 `phase` 恒为 `planning`
  （`agent_supervisor.py:638-644`），结论/反思阶段的 LLM 等待
  也标 planning，文案无阶段信息量。

### S4 SSE 2s 轮询网格：每条事件平均迟到 1s，产出被压成「静默—洪水」

- **现象**：事件到达时刻全部落在约 2s 间隔的网格上（如 T1 的
  54.71/56.73/62.74/68.76…）；要么同一瞬间来 35 条，要么 6s 一条没有。
- **量化证据**：传输延迟（occurred_at→到达）p50≈1.0s、p95≈1.95s、
  max≈2.03s，四任务一致，是纯轮询量化签名。到达间隔 p50=0.0s
  （一半事件与上一条同时到达）、p95=2–6s；1s 窗口峰值 35–39 条。
  T3 中 8 个 <300ms 的工具全部同批到达，工具「运行中」状态
  在前端从未被看见过（started 与 completed 同帧）。
- **影响**：流式感被网格吃掉：工具卡要么不出现、要么直接以完成态蹦出；
  与 S1 的缓冲叠加后，爆发峰值达 29 条同帧渲染（布局跳变、滚动跳底）。
- **根因定位**：`backend/app/agent_runs_router.py:626`
  `_stream` 每轮 `list_events` 后 `await asyncio.sleep(2)`，
  无事件通知机制（DB 轮询）；心跳注释每 5 轮（10s）一条。
  `limit=200` 的单轮上限在更大爆发下还会再加一轮延迟。

### S5 工具执行零进度呈现：6s 工具全程静默，同工具串行重跑 7 次

- **现象**：工具卡进入 running 后，除状态行秒表外无任何进展信息；
  选品任务里 `selection.analyze` 同一张卡反复出现 7 次，每次静默 6s。
- **量化证据**：4 任务 32 次工具调用，带 `tool.progress` 的为 0 次。
  T1：`selection.analyze` ×7（6.0–6.1s/次，合计约 42s，占执行期约 90%），
  均为证据修复/路线切换的扩词重跑，串行执行。工具观测时长比
  `duration_ms` 多 0–2s（S4 网格）。
- **影响**：执行期呈现为「6s 静默→一簇卡→6s 静默」，用户无法区分
  「工具在跑」与「卡住了」；重复工具卡刷屏且无「第几次补查/为何重跑」
  的进度语义（路线卡有说明，但与工具卡同簇到达，见 S11）。
- **根因定位**：`agent_supervisor.py:2184` `tool.progress` 仅在
  浏览器工具截帧后发出（`frames_captured`），且在工具完成之后；
  普通工具在 `_execute_tool_cancellable` 同步阻塞期间无任何
  进度事件（无阶段/心跳）。修复路线（`agent_routes.py` /
  `agent_evidence_repair.py`）串行逐条尝试，扩词重跑不并行、
  不复用上轮结果做增量呈现。

### S6 结论一次性蹦出：无 delta 流 + conclusion.emitted 被前端丢弃

- **现象**：全程没有任何逐字流式文本；结论在任务末尾以整块 Markdown
  一次出现（T1 13.1KB、T4 12.2KB 单事件）。
- **量化证据**：4 任务 `message.delta` 总数 = 0；`first_token_latency_ms`
  全部缺失（非流式 provider 不产出）。`conclusion.emitted` 4/4 被
  前端订阅层丢弃，结论只能经 `run.completed` 载荷/快照在终态呈现。
- **影响**：与 Codex/Claude Code 的「思考流→结论流」体验差距最大的一项：
  用户等到最后 1s 才看到全部结论，且大块 Markdown 单帧解析渲染
  （见 S13），视觉上是「卡住→突然全出来」。
- **根因定位**：① provider 层：Qoder CLI 非流式（`llm_client.py:442-456`
  waiting→final，无 delta）；结论由规则组装后整段 emit
  （`agent_supervisor.py:3023` 一带），不经 LLM 流。② 前端层：
  `conclusion.emitted` 未登记（S1），reducer 只认
  `conclusion.created/ready/run.conclusion`（`runReducer.ts:1308`），
  与后端契约（`agent_events.py:37`）脱节。前端的 streamingMessages
  管线（`runReducer.ts:1383`）在当前 provider 下是死代码。

### S7 事件洪水 × 全量重渲染：每任务上百次无谓渲染与上百个 API 请求

- **现象**：长任务运行中页面持续高频重渲染；网络面板里 evidence/
  snapshot 请求成串出现。
- **量化证据**：`evidence.added` 每任务 22–62 条，**每条**都触发
  一次 `loadEvidence`（`CodexWorkbench.tsx:405`）；`budget.updated`
  占事件 10–16%（14–27 条），对对话区零可见变化但同样走
  dispatch→reducer→buildMessages 全量重建。快照信号 10–16 次 ×
  （snapshot+evidence+artifacts）3 请求。T3 合计约 116 个事件驱动的
  API 请求/任务。
- **影响**：主线程被渲染与请求占满时，真正的关键事件（工具结果、
  结论）的呈现被排队推迟；低端设备上表现为掉帧与输入迟滞，
  进一步放大「不丝滑」。
- **根因定位**：① reducer 每事件做 `events.some()` 全扫 ×2 +
  `[...events].sort()` 全排序（`runReducer.ts:848-854`），
  单运行总成本 O(n²)；② `buildMessages`（`AssistantChat.tsx:1062`）
  每次状态变化从头遍历全部事件重建 parts（`useMemo` 于 1574 行
  依赖整个 state）；③ 全仓 agent 组件无 `React.memo`，
  `SafeMarkdown` 每次渲染全量重解析文本；④ run 通道无合并节流
  （全局 LiveClient 有 100ms 合并，`live/client.ts` run 通道没有），
  爆发帧内 29 次 dispatch 逐个触发上述全量工作。

### S8 打开运行即全量回放：历史事件逐条过 reducer，成本 O(n²)

- **现象**：切换到一个已跑完的长运行，页面要逐条「重演」全部事件
  才稳定；事件越多越慢。
- **量化证据**：订阅恒从 `afterSeq: 0` 开始（`CodexWorkbench.tsx:402`），
  173 条事件逐条 dispatch，每条触发 S7 的全量重建；回放期间
  `replayCaughtUp` 判定依赖事件末条 seq，快照游标与回放交错。
- **影响**：回看/刷新长任务时首屏迟迟不稳定，与「打开即见结果」
  的预期相悖；多轮线程（turns）叠加时更明显。
- **根因定位**：无「快照先行渲染 + 事件增量补齐」的两段式加载；
  reducer 的 O(n²) 事件存储（S7）使回放成本随事件数平方增长。

### S9 状态行信息量不足：规划期「计划 0/N」静止一分钟，反思/Critic 阶段无文案

- **现象**：状态行在规划期恒为「正在理解目标并拆解计划 · 已等待 Xs」，
  进度条 0/N 不动；工具间隙回落「正在思考与执行」；反思、补查、
  Critic 阶段没有专属文案。
- **量化证据**：T1 规划期 54.7s 内状态行文本零变化（除秒表）；
  T3 两次 LLM 调用之间（44.4s）状态行无任何区分。工具完成后
  reducer 立刻置 `modelWaitSince=Date.now()`（`runReducer.ts:1172`
  工具完成分支），状态行切回泛化文案。
- **影响**：状态行本是 Codex 式「等待永远有名字」的设计
  （`RunStatusLine.tsx` 文件头），但名字粒度停留在 run_status
  五态，用户看不到「在想什么、想了几轮、证据攒了多少」。
- **根因定位**：`RunStatusLine.tsx` 文案仅由 run_status + runningTool +
  currentStep 派生，不消费 `message.status` 的 phase/elapsed（S3）、
  不消费 reflection/critic/route 的最新事件；进度条分母是计划步数，
  规划完成前恒为 0。

### S10 澄清/自动填充与计划同簇弹出：多卡同帧出现，布局跳变

- **现象**：计划卡、问题卡、自动填充提示条在同一瞬间一起出现，
  页面高度突变；问题卡出现时任务其实已在自动推进。
- **量化证据**：4 任务 input.required 共 6 次，全部与 plan.created
  同批到达（同一 2s 网格帧）且全部 auto_filled；approval 0 次。
  打断本身不阻塞（设计达成），但呈现时点与计划卡重叠。
- **影响**：用户还没读完计划，问题卡已压上来；「需不需要我回答」
  的判断成本被放大。自动填充的非阻塞语义被同簇弹出稀释。
- **根因定位**：后端在同一事务批次内连续 emit
  plan.created→input.required→input.auto_filled→plan.revised→
  plan.confirmed（T1 seq 11–15 同帧）；前端 buildMessages 按
  事件序逐个 push parts，无错峰/聚合呈现。S4 网格进一步把
  本可错开的事件压到同帧。

### S11 路线切换卡同簇刷屏：8 条路线尝试同一瞬间到达

- **现象**：证据修复阶段，路线规划/切换/尝试/修复卡在同一瞬间
  刷出十几张（T1 82.83s 一帧含 seq 60–94 共 35 条事件，
  其中路线相关约 20 条）。
- **量化证据**：T1/T4 route 事件各 18 条，8 条路线中 5 条的
  工具耗时仅 2–33ms（缓存命中），但呈现上与 6s 的真实重跑
  混在同一爆发帧，逐条卡片不可读。
- **影响**：韧性机制的「绕路可见」本是卖点，同簇刷屏后变成噪声；
  用户分不清哪条路线真正补到了证据。
- **根因定位**：路线引擎串行快速尝试（`agent_routes.py`）+
  S4 网格压缩 + 前端逐事件成卡（`AssistantChat.tsx` route-switch
  part 按 switchId 逐个 push），无「路线组」聚合/折叠呈现；
  `toolHuman.humanToolGroupLabel` 的工具组聚合未用于路线组。

### S12 看门狗与重试不可见：恢复动作若发生，用户也看不到

- **现象**：本轮 4 任务 watchdog 事件 0 次（心跳计入进展，
  60s 停滞阈值未触发，属正常）；但即便触发，前端也收不到。
- **量化证据**：`watchdog.triggered/recovered`、`run.heartbeat`、
  `tool.args_repaired`（T3 出现 4 次）、`decider.decision`
  （T2/T3 共 4 次）均不在前端登记表内；网关内重试
  （tools_robust max_retries=1）无任何事件类型。
- **影响**：真正的卡死恢复、参数修复、重试成功等「系统在自救」
  的信号对用户不可见，恢复期与卡死期长得一模一样。
- **根因定位**：S1 注册表缺口 + 后端重试路径无事件契约
  （`agent_events.py` 契约表未含 retry 类事件）。

### S13 大载荷单帧渲染与自动滚底：结论/计划整块一帧上屏

- **现象**：13KB 结论、7KB 计划以单个事件到达，前端一帧内完成
  Markdown 全量解析 + 布局 + 自动滚到底；用户正在上翻阅读时
  视口被新爆发帧拽走。
- **量化证据**：最大单事件载荷 T1 13.1KB / T4 12.2KB
  （conclusion.emitted，含 claims/evidence_ids 全量）；
  可见爆发帧单帧 11–29 条新 part。`ThreadPrimitive.Viewport`
  `autoScroll` 开启（`AssistantChat.tsx:1625`）。
- **影响**：单帧渲染峰值造成可感知掉帧；滚底与阅读冲突时
  用户失去位置。
- **根因定位**：结论/计划无分片呈现（S6）；SafeMarkdown 无 memo、
  无增量解析（S7）；autoScroll 未做「用户上翻时暂停跟随」
  的细粒度策略（assistant-ui 默认行为之外无本仓定制）。

---

## 3. 修复优先级建议（供改造排期，非本审计范围）

| 优先级 | 对应问题 | 预期收益（量化） |
|---|---|---|
| P0 | S1 注册表补齐 + reducer 补 case（或改通配监听） | 消除 4–33s 人为延迟与 10–16 次/任务快照风暴；首内容可见提前 3–6s |
| P0 | S3 心跳消费：message.status 进状态行文案（阶段+已用秒数），stale 阈值 > 心跳周期 | 规划期「断掉」误报消失 |
| P1 | S4 SSE 改事件通知（或轮询降至 200–500ms + 合并窗口） | 传输延迟 p50 1.0s→<0.3s；工具 running 态可见 |
| P1 | S2/S6 规划与结论的 commentary/delta：非流式 provider 下先发阶段播报（已理解/已拆步/正在写结论），结论分片 emit | 首内容 22–89s→数秒内有播报；结论不再整块蹦出 |
| P1 | S5 工具进度心跳（长工具每 2s progress）+ 修复重跑并行/增量 | 6s 静默段消失；T1 执行期 42s 重跑可并行压缩 |
| P2 | S7/S8 渲染治理：事件存储改 Map 增量、buildMessages 增量、memo 化、evidence 批量拉取、回放快照先行 | 消除 O(n²) 与每任务上百请求 |
| P2 | S9–S13 状态行阶段文案、路线组聚合、澄清卡错峰、看门狗/重试事件契约、滚底策略 | 呈现语义补齐 |

## 4. 证据索引

- `backend/evidence/agent-smoothness/audit_harness.py`：真 SSE 审计脚本（4 任务定义、指标口径）。
- `backend/evidence/agent-smoothness/T1-selection.json` 等 4 份：原始事件记录（arrival_s、seq、type、occurred_at、payload 摘要与全量 payload）+ 每任务 metrics。
- `backend/evidence/agent-smoothness/summary.json`：4 任务量化汇总。
- `backend/evidence/agent-smoothness/simulate_frontend.py` + `frontend-visible.json`：前端可见延迟模拟（复刻 live/client.ts ingest/flushBuffer/GAP_TIMEOUT 逻辑）。
- `backend/evidence/agent-smoothness/audit-run.log`：真跑日志。
- 复现：`cd backend/evidence/agent-smoothness && python3 audit_harness.py && python3 simulate_frontend.py`（需试用栈运行中；脚本自读 trial.env 登录，不打印密码）。

## 5. 审计边界

- 结论基于 Qoder 非流式 provider 的当前试用配置；换流式 provider 后 S2/S6 的数值会变，但 S1/S3/S4/S7 与 provider 无关。
- 前端可见口径为逻辑复刻模拟，未做真实浏览器帧率测量；S7/S13 的掉帧影响为代码结构推断 + 事件量证据，未测 FPS。
- 4 任务均 completed、无卡死（>300s 无事件未发生）、无 approval 阻塞；卡死/审批路径的呈现未在本轮覆盖。
