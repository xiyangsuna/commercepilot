# 官方 Agent UX 调研：Codex / Claude Code / assistant-ui / OpenHands / Cline / Cursor

> 线 2「官方 Agent UX 调研」产出（2026-12-16）。背景：用户 sang 实测新版工作台后判定「整个只是页面做的像，整个页面做的还是很差」，并指出中途断掉（选品任务卡在计划 1/5、composer 提示回答澄清问题但问题卡没渲染、工具卡露出原始参数串、规则引擎像默认路径）。本轮要求：看官方 Agent 怎么设计前端呈现、询问思考流程、提问方式；任务不能中途断掉，要丝滑完成。
>
> 方法：GitHub 连接器只读研读 `openai/codex`、`assistant-ui/assistant-ui` 源码；公开文档研读 Claude Code 官方文档；公开资料研读 OpenHands、Cline、Cursor。未运行任何安装脚本/二进制，未复制第三方源码。借用决策按铁律落本文 §6，并同步登记到 `docs/borrow-list.md` 的建议条目（见 §6.3，前端线落地时写入）。
>
> 现状对照基于本地代码实读：`frontend/src/components/agent/`（`AssistantChat.tsx` 1035 行、`CodexWorkbench.tsx` 988 行、`runReducer.ts` 732 行、`PlanView.tsx`、`ActionApprovalCard.tsx`、`statusMeta.tsx` 等），`@assistant-ui/react@0.15.40`。

---

## 1. 调研对象一览表

| 项目 | 许可证 | 活跃度（2026-12 时点） | 看了什么（证据） |
|---|---|---|---|
| **openai/codex**（Codex CLI/TUI + app-server + TS SDK） | Apache-2.0（仓库 README 明示） | 官方持续发版，TUI 代码规模大（`codex-rs/tui/src/` 数百文件） | 事件模型 `sdk/typescript/src/items.ts`、`sdk/typescript/src/events.ts`；计划工具 `codex-rs/protocol/src/plan_tool.rs`、`codex-rs/core/gpt_5_2_prompt.md` 的 `update_plan` 段；TUI 渲染 `codex-rs/tui/src/history_cell/mod.rs`、`history_cell/plans.rs`、`history_cell/request_user_input.rs`、`history_cell/activity_group.rs`、`chatwidget.rs`、`status_indicator_widget.rs`、`chatwidget/input_queue.rs`（steer 队列） |
| **Claude Code**（Anthropic 官方，闭源 CLI + Agent SDK 文档公开） | 商业/专有（文档公开可读） | 官方文档 2026-12-15 更新 | 官方文档《Handle approvals and user input》`https://code.claude.com/docs/en/agent-sdk/user-input`（`canUseTool`、`AskUserQuestion` 格式、权限流）；Plan Mode 公开资料（Shift+Tab 循环、Ctrl+G 编辑计划、批准时选权限模式） |
| **assistant-ui/assistant-ui**（已集成 `@assistant-ui/react@0.15.40`） | MIT | 约 13.6k 星量级，2026-12 仍频繁发版（既有借用决策记录） | 仓库 README 与 `examples/`（`recipe-tool-approval`、`recipe-tool-ui` 等）；原语文档 Thread/Viewport 自动滚动语义 `https://www.assistant-ui.com/docs/primitives/thread`；Reasoning 元素（可折叠、streaming/active 态）；`packages/core/src/utils/groupMessageParts.ts`（toolGroup/reasoningGroup/chainOfThoughtGroup 分组）；组件总览 `https://www.assistant-ui.com/components`（Approval card、Elicitation form、Chain of thought） |
| **OpenHands**（原 OpenDevin，Agent Canvas） | MIT（`enterprise/` 除外） | 75k+ 星量级，V1 SDK + Agent Canvas 持续演进 | Event Stream 架构（Action→Observation 只追加事件流、AgentController 状态机 RUNNING/AWAITING/ERROR）；Agent Canvas 双栏（左聊天、右六标签工作区 files/browser/vscode/terminal/planner/tasklist）与 `canvas_ui_control` 由 Agent 主动切视图 |
| **Cline**（cline/cline，VS Code 扩展） | Apache-2.0 | 成熟 VS Code agent，社区活跃 | `ask_followup_question` / `attempt_completion` 工具；逐动作审批（Approve/Reject/Always Allow + diff 预览 + 命令预览 + 理由 + 可改后批准）；Plan/Act 双模式 Tab 切换；`ask()` 以 Promise 暂停 agent loop 等用户响应 |
| **Cursor Agent**（闭源 IDE） | 商业/专有 | 主流商业产品 | Agent/Ask/Plan/Debug 四模式；Plan 模式先澄清提问再出可编辑计划；文件编辑内联 diff 逐块 Accept/Reject；工具输出可折叠、终端输出回流 composer；checkpoints 可回退 |
| **aider / Continue**（可选扫读） | Apache-2.0 / Apache-2.0 | 成熟 | aider：终端内 diff + y/n 确认、`/undo` 回退；Continue：IDE 内 diff 接受/拒绝。结论与 Cline/Cursor 同构，未单列模式，下文以 Cline/Cursor 为代表 |

**一句话总览**：官方 Agent 的丝滑感不来自「像 ChatGPT 的气泡」，而来自四件事——① **事件先行、条目（Item）有生命周期**（started→updated→completed，原地更新而非追加日志）；② **等待永远有名字**（状态行持续说明「在做什么、等了多久、按什么键能停」）；③ **提问与审批是暂停点，不是文本**（结构化问题卡 + 选项，执行真正停住等你，答完原地续跑）；④ **细节分层披露**（人话摘要默认可见，原始参数/日志折叠在第二层）。

---

## 2. 官方怎么做：关键机制速写

### 2.1 Codex：Thread / Turn / Item 三层 + HistoryCell 原地更新

- **事件模型**（`sdk/typescript/src/events.ts`）：`thread.started` → `turn.started` → `item.started / item.updated / item.completed` → `turn.completed（带 usage）/ turn.failed`。一个 Turn 包住一次提示处理期间的全部事件。
- **Item 是带生命周期的显示单元**（`sdk/typescript/src/items.ts`）：`agent_message`（含 `phase: commentary | partial_answer | final_answer`）、`reasoning`（推理摘要）、`command_execution`（command + aggregated_output + exit_code + status）、`file_change`、`mcp_tool_call`（arguments/result/error/status）、`web_search`、`todo_list`（`{text, completed}` 列表，计划发出时开始、步骤变化时更新、turn 结束时完成）、`error`（非致命错误也是一条 Item，不中断 turn）。
- **TUI 渲染**（`codex-rs/tui/src/history_cell/mod.rs`）：`HistoryCell` 是对话显示单元，分「已提交条目」与「进行中 active cell」——active cell 在流式期间**原地 mutate**，完成后才固化进历史；`Ctrl+T` 转录浮层渲染已提交条目 + active cell 的实时尾巴。工具调用按 `ActivityGroup` 聚合（`history_cell/activity_group.rs`：调用位置在完成前后固定，细节位置随分组保留），reasoning 可被收进活动组（`append_reasoning`）。
- **计划清单**（`codex-rs/protocol/src/plan_tool.rs`）：`update_plan` 工具参数只有 `{explanation?, plan: [{step, status: pending|in_progress|completed}]}`——刻意极简。系统提示词（`codex-rs/core/gpt_5_2_prompt.md`）要求：用它展示理解与推进方式；**调用后不要在正文复述整个计划**（harness 已渲染），只总结变化与下一步。TUI 以复选框式 todo 渲染（`history_cell/plans.rs` 的 `new_plan_update`，注释即 "styled like a checkbox todo list"）。
- **提问**（`request_user_input`）：问题以结构化条目呈现，完成后固化为 `RequestUserInputResultCell`（`history_cell/request_user_input.rs`）：头部 `Questions X/Y answered`，每题显示问题 + `answer:` / `note:`，未答标 `(unanswered)`，秘密问题掩码 `••••••`，中断时汇总 `interrupted with N unanswered`。提问与 steer 队列有专门处理（`chatwidget/questions.rs`：问题答案类 steer 被拒绝时有独立回收路径）。
- **状态行**（`status_indicator_widget.rs`）：composer 上方**单行**状态：动画标题（默认 "Working"，3.5s 轮换采样标题）+ 已耗时（`fmt_elapsed_compact`：`59s / 1m 00s / 1h 00m 00s`）+ 中断提示（Esc）+ 内联上下文（如后台进程摘要）；细节最多 3 行（`STATUS_DETAILS_DEFAULT_MAX_LINES = 3`，前缀 `└`）。`chatwidget.rs` 明确：有 commentary 流式输出时隐藏状态行避免双重进度指示，输出间隙再显示——**任何时刻恰好一个进度信号**。
- **steer 与中断**（`chatwidget/input_queue.rs`、`bottom_pane/pending_input_preview.rs`）：运行中输入进入 pending steer 队列并在底部预览（可编辑，Shift+← 编辑、Esc 中断）；steer 有「待生效/已生效/被拒绝」回执语义，不是发出去就没下文。
- **审批**：`AskForApproval` 协议 + 底部面板审批视图；审批与提问都是 turn 内的暂停点，处理完原地继续，历史里留下结果条目。

### 2.2 Claude Code：两种暂停（权限 / 提问）+ 计划模式先行

- **两种需要用户输入的情形**（官方文档）：① 工具权限（删文件、跑命令等未被权限流预先批准的调用）；② 澄清问题（`AskUserQuestion` 工具）。两者都经 `canUseTool` 回调，**执行暂停直到回调返回**——这与普通对话轮次（说完等下一句）不同，是 loop 中途的真暂停。长等待可用 `PreToolUse` 的 `defer` 让进程退出、之后从持久会话恢复。
- **AskUserQuestion 格式**：1–4 个问题，每题 `{question, header（≤12 字符短标签）, options: 2–4 个 {label, description, preview?}, multiSelect}`；必须提供「Other」自由文本入口（用用户原文作答值）；回传 `answers` 以问题文本为键、所选 label 为值；也支持 `response` 整体自由回复（用户关掉问题卡直接打字）。子代理不可用 AskUserQuestion——提问只能发生在主 loop。
- **审批的六种回应**：批准 / 改后批准（`updatedInput`）/ 批准并记住（回传建议的权限规则，下次同类免问）/ 拒绝（带理由，Claude 会据此调整）/ 建议替代方案 / 整体重定向（streaming input 发新指令）。权限评估顺序：deny 规则 → 权限模式 → allow 规则 → 才轮到回调；`PermissionRequest` hook 可发外部通知（Slack/邮件/推送）提醒「有人在等你批」。
- **Plan Mode**：一种权限模式——只读探索（读文件、跑探索命令）+ 写计划，源码编辑被挡住直到批准；Shift+Tab 循环模式、`/plan` 前缀单轮进入；计划是 markdown 文件，Ctrl+G 在编辑器里改；批准时**顺带选择后续权限模式**（auto / 逐个手动批准 / No, keep planning 继续规划）。状态栏常显 `⏸ plan mode on`。
- **工具呈现**：工具调用以紧凑行呈现（工具名 + 关键参数人话化，如 Bash 的 command+description、Edit 的 file_path），长输出折叠；TodoWrite 计划清单同屏推进（与 Codex update_plan 同构）；完成时给总结（做了什么、改了哪些文件、测试结果）。

### 2.3 assistant-ui：我们已集成但没用满的现成件

- **Thread/Viewport 自动滚动语义**（官方文档）：新内容流式到达时自动滚到底，**但用户手动上滚后停止跟随**；展开消息内的折叠卡（`aria-expanded` 披露控件）会暂停自动滚动让卡片停在原地；滚回底部或点 ScrollToBottom 恢复；新 run/切线程结束暂停。另有 `turnAnchor="top"`（用户消息锚顶、回复在其下流式）、`scrollToBottomOnRunStart/OnInitialize/OnThreadSwitch` 三个事件级开关、`ViewportFooter` 高度登记。
- **Reasoning 元素**：可折叠面板，`streaming`/`active` 态表示「正在思考」（触发器显示进行中标签/微光），内容 `aria-busy` 标记流式中；展开动画期间锁定视口滚动防跳动。
- **分组**（`groupMessageParts.ts`）：连续 tool-call 自动成 `toolGroup`、连续 reasoning 成 `reasoningGroup`，还可合并为 `chainOfThoughtGroup`（思考+工具一体的可折叠「思考过程」区）。官方 ToolGroup 元素带 label（如 "Read 4 files in parallel"）与总耗时。
- **Composer 状态机**：官方 Thread 示例中，运行期间 composer 显示**取消（Stop）而非发送**，且运行中消息的 ActionBar 隐藏；支持排队消息（queued messages tray：Send Now / Edit / Delete）、建议 chips（Suggestions）、分支（BranchPicker）、消息级重试/编辑（ActionBar: reload/edit/copy）。`recipe-tool-approval` 示例演示工具内联审批（approve/deny 在工具卡内完成）；组件库还有 **Approval card** 与 **Elicitation form**（工具中途暂停收集缺失字段的表单）现成件。
- **我们没用上的**：ReasoningGroup/ChainOfThought 分组、per-tool UI 注册（按工具名注册专属渲染器而非单一 Fallback）、ActionBar（重试/复制/分支）、Suggestions（追问建议）、Composer 排队托盘、Elicitation 式提问表单、`turnAnchor` 与三开关的细调、Message timing（耗时/首 token）展示。当前只用了 Thread/Viewport/Messages/Composer/Dictation/ScrollToBottom + 自研 ToolGroup/ReasoningUI。

### 2.4 OpenHands / Cline / Cursor：事件流、逐动作审批、内联 diff

- **OpenHands**：一切皆事件（用户消息、思考、Action、Observation 同一条只追加 EventStream）；AgentController 状态机（RUNNING/AWAITING/ERROR 等）驱动 UI 状态；前端是「控制室」而非聊天框——左聊天、右标签工作区（终端帧、浏览器截图、文件、planner、tasklist），Agent 可经 `canvas_ui_control` 主动把对的视图推到用户面前；事件流可回放、可导出，暂停/恢复/人工插入消息都是流上的自然操作。
- **Cline**：每个重要动作一张审批卡——「Cline wants to: 执行命令 $ …」+ [Approve] [Reject] [Always Allow]，文件改动先给 diff、命令给全文、附理由、可改后批准；`ask_followup_question` 提问时 `ask()` 以 Promise 挂起 loop；`attempt_completion` 以总结收尾；Plan/Act Tab 切换，auto-approve 按工具类别分级开关防审批疲劳。
- **Cursor**：Plan 模式先问澄清问题、再出可编辑计划、批准后执行；Agent 模式工具调用流式呈现（搜索/编辑/运行/测试），文件编辑是编辑器内联 diff 逐块 Accept/Reject，终端输出回流 composer；checkpoints 让任意一步可回退；工具输出默认折叠、需要时展开。

### 2.5 Qoder：Quest 任务委托 + 需求澄清多选题（15:44 补充调研）

证据（公开资料，2026-12-16 检索）：Qoder 官方文档 Quest Overview（https://docs.qoder.com/user-guide/quest/overview ）、第三方教程（https://tokenprice.rolechatai.com/blog/qoder-quest-mode 、https://lib.uml.com.cn/ebook/ai_agent/ai-agent-qoder-quest-mode.asp ）、阿里云社区（https://www.alibabacloud.com/blog/quest-remote-delegate-tasks-to-cloud-as-effortlessly-as-sending-an-email_603400 ）、Qoder 案例（https://blog.qoder.com/zh/qoder-case-5-7team ）。

- **定位**：Quest 是 Qoder IDE 的 agent-first 任务委托窗口（官方文档注：Quest 窗口已退役/分批关闭，但交互模式仍是有效参考）；核心哲学「Define the goal. Review the result.」；三栏布局（左任务管理 / 中对话区 / 右功能区）。
- **任务状态四态显式化**：Running / Action Required / Ready / Error——「需要你动手」是一等状态，不是卡住；执行中遇无法自主解决的问题时暂停并通知用户输入（Action Required）。
- **提问呈现（本轮最关键）**：需求澄清以**多选题形式**提出而非开放式提问；用户可以「让 Quest 自动选择默认答案，也可以手动选择后继续，或者直接跳过进入对话」——选项卡 + 默认答案自动填充 + 跳过通道三者并存。Spec 驱动五步：需求澄清 → Spec 生成 → 审查修改 Spec → 执行监控（对话区实时更新 to-do 列表）→ 审查结果（Accept/Reject 逐个变更）。
- **执行呈现**：对话区实时显示执行步骤、命令输出与状态；to-do 列表随执行原地更新（与 Codex update_plan 同构）。
- **可借性**：Qoder 为闭源商业产品，GitHub 无官方开源 UI 组件可集成（2026-12-16 核查：无 Qoder 官方前端组件仓库）；借模式不借代码。已借：① 澄清一律选项卡（2-4 项 + Other + 推荐徽标）；② 默认答案自动填充且明示可改（自动填充提示条 + 「按推荐继续」快捷）；③ Action Required 等价状态（状态行「等你回答/等你批准」+ 去回答按钮）；④ to-do 实时更新（计划同屏推进）；⑤ 结果审查 Accept/Reject（审批卡）。

---

## 3. 可借模式清单（模式 × 官方做法 × 落点 × 现状差距）

现状差距标注：**已有**（基本达标）/ **半有**（有形无神或关键环节缺失）/ **没有**。工作量：S ≈ 半天内，M ≈ 1–2 天，L ≈ 3 天+（含联调验收）。

### P0-1 提问/选项卡：澄清问题必达 + 可点选项（治「卡住」）

- **官方怎么做**：Claude Code `AskUserQuestion`：1–4 题、每题 2–4 个带描述的选项 + Other 自由文本，执行真暂停、答完续跑（证据：官方文档 §Handle clarifying questions）。Codex `request_user_input`：问题是结构化条目，答完固化为带 `X/Y answered` 的结果条目，未答/中断都明示（证据：`history_cell/request_user_input.rs`）。Cline `ask_followup_question` 以 Promise 挂起 loop。
- **为什么好**：用户永远知道「在等我什么、点哪儿能继续」；选项把自由打字成本降到一次点击；暂停-续跑是同一 turn 内的事，不丢上下文。
- **落点**：`AssistantChat.tsx` 的 `ClarificationDataUI` 重做为 `QuestionCard`（新组件 `QuestionCard.tsx`）；`runReducer.ts` 把 `clarificationQuestion: string|null` 升级为结构化 `pendingQuestion: {questionId, question, header?, options: [{label, description?}], multiSelect?, allowFreeText, askedAt} | null`；`buildMessages` 以 questionId 去重渲染；`CodexWorkbench.tsx` 在 waiting_input 时：问题卡置于流尾、composer placeholder 与卡片联动、卡片自动滚入视野并聚焦首个选项；回答走既有 `input.received` 通道（选项 label 或自由文本）。后端 `input.required` 事件需带 `options`（后端线配合；无 options 时前端降级为「自由文本 + 常用快捷答复 chips」由问题文本派生不得编造——无选项就只给输入框聚焦）。
- **现状差距**：**半有且正是故障点**。现有 `ClarificationDataUI` 只有问题文本 + 一句「在下方输入框回复」，无选项、无聚焦、无滚动保证；`runReducer.applySnapshot` 只写 `blockingReason` 不写问题本身——若快照先到、`input.required` 事件被 seq 去重或回放窗口错过，问题卡永不渲染，而 `CodexWorkbench` 的 placeholder 已切成「回复上面的澄清问题…」指向一张不存在的卡（与用户实测完全吻合）。`EmptyUI` 在有事件且 `modelWaitSince==null` 时返回 null，waiting_input 期间流内无任何等待指示。
- **借代码还是借模式**：借模式（Claude/Codex 的结构化提问契约）；assistant-ui 的 Elicitation form 元素可作表单骨架参考（MIT，借结构不整包引入）。
- **工作量**：M（前端卡片+reducer 结构化+快照兜底渲染；后端补 options 为 S）。

### P0-2 单行状态呼吸行：等待永远有名字（治「无声卡住」）

- **官方怎么做**：Codex `StatusIndicatorWidget`：composer 上方单行——动画标题（"Working" 3.5s 轮换）+ 已耗时 + Esc 中断提示 + 内联上下文，细节 ≤3 行；有流式 commentary 时隐藏状态行、间隙再显示，任一时刻恰好一个进度信号（证据：`status_indicator_widget.rs`、`chatwidget.rs` 头注释）。Claude Code 状态栏常显模式（`⏸ plan mode on`）与当前工具活动。
- **为什么好**：用户扫一眼就知道「活着、在干嘛、等了多久、怎么停」；不会出现「页面静止=死了吗」的猜疑；与用户「有动态就跟我说」的诉求同构。
- **落点**：新组件 `RunStatusLine.tsx`，固定在 `AssistantChat` 的 Viewport 与 Composer 之间（或 CodexWorkbench 头部下方）：`● 正在查价格证据 · 已等待 12s · 计划 2/5 · Esc 停止`；文案由 reducer 派生（当前 step 标题/当前工具人话名/等待原因），禁止编造——无事件时显示「任务已受理，等待首个执行事件 · 已等待 Xs」，SSE 断开显示「连接中断，正在重连（已断 Xs）」，waiting_input 显示「等你回答上面的问题」，waiting_approval 显示「等你批准：{标题}」。`EmptyUI` 的计时逻辑迁入状态行，流内不再放转圈行。`statusMeta.tsx` 的 `live-breath` 呼吸点复用。
- **现状差距**：**没有**（等价物碎片化）。状态散在四处：头部四徽标、连接标签（被 `.split('（')[0]` 截断）、`EmptyUI` 转圈行、ToolGroup 标题；无「最后事件距今」新鲜度、无断线显式态、无等待原因人话。计划卡在 1/5 时用户看到的正是这种静默。
- **借代码还是借模式**：借模式（Codex 单行状态契约）。
- **工作量**：M（派生逻辑需覆盖全部 run_status × 连接态组合，含验收矩阵）。

### P0-3 工具调用卡：人话摘要为默认层，原始参数折叠（治「参数串直出」）

- **官方怎么做**：Codex `command_execution` 条目以命令人话呈现、输出聚合后按行数上限截断展示（`TOOL_CALL_MAX_LINES`），详情进转录层；Claude Code 工具行只露关键参数（Bash 的 description、Edit 的 file_path），全文折叠；Cursor/Cline 工具输出默认折叠、点击展开；assistant-ui ToolGroup 以一句话 label 概括一组调用（"Read 4 files in parallel"）+ 总耗时，单卡展开才见参数/结果。
- **为什么好**：商家用户看的是「查了什么、得到什么」，不是 JSON；分层披露同时保住审计（展开即见参数全文、证据、耗时）。
- **落点**：`AssistantChat.tsx` 的 `ToolCallUI`：① 标题行改为人话动词短语（工具名→中文动作映射表，如 `price.search`→「查价格证据」，无映射时用工具名+summary 首句，禁止拼参数）；② 删除当前「折叠态也渲染参数行」的常驻块（现实现 `params` 区块在 `open` 之外无条件渲染，是用户看到参数串的直接原因）；③ 展开层保留参数全文（等宽、截断+复制）、证据摘要、证据 chips、耗时、失败原因与重试入口；④ 运行中显示已运行时长（秒级跳动）与当前阶段（如后端 `tool.progress` 文案）；⑤ `runReducer.paramsSummaryOf` 的 JSON 兜底只进展开层，标题/summary 永不回退到原始 JSON。per-tool 注册：高频工具（价格/订单/库存）后续可注册专属卡（assistant-ui toolkit `render`），本轮先统一卡。
- **现状差距**：**半有**。已有分组、耗时、证据 chips、失败/未知态；但参数串常驻可见、标题是原始工具名（如 `domestic_price.search`）、运行中无时长跳动、无人话动词。
- **借代码还是借模式**：借模式 + 用满 assistant-ui 既有 ToolGroup 语义（已集成，改用法不加依赖）。
- **工作量**：S–M（映射表需与后端工具注册表对齐，后端线提供 `display_name` 更佳）。

### P0-4 计划清单同屏推进：原地更新 + 变化只说增量

- **官方怎么做**：Codex `update_plan` 是可反复调用的工具：同一 todo_list 条目原地更新状态（pending→in_progress→completed），提示词明令「调用后不要复述整个计划，只总结变化与下一步」（证据：`plan_tool.rs`、`gpt_5_2_prompt.md`）。Claude Code TodoWrite 同理，清单常驻同屏勾选推进。Cursor Plan 模式计划可编辑、批准后执行。
- **为什么好**：计划是「活的进度条」，用户盯着勾选走；增量播报避免每次重规划都刷一屏重复文本。
- **落点**：`PlanView.tsx` checklist 变体已是同屏清单，本轮补三件事：① 当前步高亮 + 步内实时子状态（正在跑的工具名/已耗时，来自 `steps[stepId].toolCallIds`）；② 重规划时在清单内标注变化（新增/删除/改序的步骤闪烁或徽标「已调整」+ 一行增量说明，替代现在 `replanNotes` 的独立文本）；③ 清单在流中**锚定**：长流滚动时以紧凑条（`计划 2/5 · 当前：查竞品价`）粘性显示在状态行内（与 P0-2 合并），完整清单仍在原位。计划确认区保留，但 waiting_input 时不得与问题卡争夺主 CTA（见 P0-1：提问优先，计划确认降为次级）。
- **现状差距**：**半有**。清单、勾选、版本、规划理由、编辑确认都在；缺步内实时子状态、重规划增量标注、粘性进度；且计划卡在 1/5 时无任何「这一步在等什么」的解释（与 P0-2 联动修复）。
- **借代码还是借模式**：借模式。
- **工作量**：M。

### P0-5 思考流呈现：推理摘要流式 + 完成后折叠成一行

- **官方怎么做**：Codex `reasoning` 条目只露**推理摘要**（非原始思维链），且可被收进 ActivityGroup 与工具调用同组呈现（证据：`items.ts` 的 `ReasoningItem`、`history_cell/mod.rs` 的 `append_reasoning`）；commentary 阶段文本先行播报意图（`phase: commentary`），final_answer 才下结论。assistant-ui Reasoning 元素：流式时触发器呈 active 态、内容实时长，完成后默认折叠。Claude Code 以「正在思考…」+ 工具活动交替呈现，不倾倒思维链。
- **为什么好**：用户需要的是「它在想什么方向、想完了没有」，不是逐字思维链；折叠后回看仍可展开审计。
- **落点**：`AssistantChat.tsx`：① `ReasoningUI` 改为真正的推理摘要卡（标题「思考 · {一句话摘要}」，流式时展开并实时追加、完成 1.5s 后自动折叠为一行）；② 数据源扩展：除 `critic.completed` 外，接入后端 `message.delta` 中 `role=reasoning/commentary` 的流（后端线需给 delta 打 phase 标记；无标记时以反思/Critic 事件兜底，诚实标注来源）；③ 用 assistant-ui 的 ReasoningGroup/ChainOfThought 语义把「思考+紧随的工具组」收成一个可折叠段，段标题人话（如「查了 3 个价格源后决定补查」——由事件 summary 派生，无 summary 时用「执行了 N 个工具调用」计数，禁止编造语义）。现有 `ReflectionDataUI`/`CriticDataUI` 并入该段作为子卡，不再各自独立刷屏。
- **现状差距**：**半有**。`ReasoningUI` 实际只渲染 Critic 质疑（标题写死「审查质疑」），真正的思考过程（规划理由、反思、补查决定）散在 PlanView/Reflection/Critic 三种卡里，无流式思考呈现，用户感知为「中间断掉」。
- **借代码还是借模式**：借模式 + assistant-ui 分组原语（已集成）。
- **工作量**：M（后端 phase 标记 S，前端段落重构 M）。

### P0-6 发送/停止/插话状态机：一个按钮、三种状态、回执闭环

- **官方怎么做**：assistant-ui 官方 Thread：运行中 composer 显示 Stop 而非 Send；排队消息有托盘（Send Now/Edit/Delete）。Codex：运行中输入进 pending steer 队列并底部预览，可编辑、可撤回，生效/被拒绝都有回执（`input_queue.rs`、`pending_input_preview.rs`）；Esc 中断当前 turn。Claude Code streaming input 支持中途改向。Cline 的 Reject 可附反馈文本，模型据此调整（拒绝不是死胡同）。
- **为什么好**：用户在任何时刻都知道「我现在打字会发生什么」；插话有回执才敢用；停止是一键且有确认语义。
- **落点**：`AssistantChat.tsx` 的 `AssistantComposer` + `CodexWorkbench.tsx`：① 主按钮三态：空闲=发送（↑）、运行中且输入为空=停止（■，点击走现有 stopConfirm）、运行中且有输入=发送插话（↑ 带「插话」角标）；② 插话发出后在流内以用户气泡呈现并带状态徽标（发送中→已接收→已生效→被拒绝+原因），现有 `SteerBadgeDataUI` 已有三态，补「被拒绝」态与「将在下一步前吸收」的预计生效点文案（由后端 steer 回执给 `applies_at_step`，无则诚实写「将在当前步结束后吸收」）；③ waiting_input 时主按钮语义切换为「回答问题」（与问题卡选项点击等价通道）；④ 停止后流内落一条系统行「已停止 · 已完成 2/5 步 · 成果保留，可继续追问恢复」。
- **现状差距**：**半有**。steer 通道、Esc 停止、停止确认都在；但运行中发送与停止是两个并列按钮（认知负担）、插话无预计生效点、waiting_input 时按钮语义不切换、停止后无收尾行。
- **借代码还是借模式**：借模式（assistant-ui 官方状态机 + Codex steer 回执语义）。
- **工作量**：S–M。

### P1-1 审批卡：批准范围分段 + 改后批准 + 拒绝带反馈

- **官方怎么做**：Claude Code 六种回应（批准/改后批准/批准并记住/拒绝带理由/建议替代/重定向），`suggestions` 给出「记住」规则预览；Cline：Approve/Reject/Always Allow + diff 预览 + 可编辑后批准；Cursor：逐块 Accept/Reject + Accept All。signoff-ui（既有借用决策已借模式）：批准范围分段（仅本次/本线程同类）、键盘 Y/E/N、风险徽标+影响范围行。
- **落点**：`ActionApprovalCard.tsx`：补「改后批准」（可编辑关键参数后批准，走 `updatedInput` 语义——后端需支持参数覆写校验，无支持时先只做「拒绝并留言」）；拒绝必须可填一句话反馈并回传 Agent（现有拒绝路径若无反馈通道则补）；批准范围分段已有会话授权（GrantsPanel）承接，卡内明示本次批准覆盖范围与剩余次数。键盘：Y 批准 / N 拒绝 / E 编辑（卡片聚焦时），与全局快捷键不冲突。
- **现状差距**：**半有**。审批卡、dry-run 预览、风险分级、会话授权都已落地（Freefall 轮）；缺改后批准、拒绝反馈回传、键盘流。
- **借代码还是借模式**：借模式（既有 signoff-ui 决策延续）。
- **工作量**：M（含后端覆写校验时 L）。

### P1-2 流式文本：commentary 先行 + 结论后置 + 打字机光标纪律

- **官方怎么做**：Codex `agent_message.phase` 分 commentary/partial_answer/final_answer：先播意图、再给部分答案、最后定稿，UI 对三者用不同视觉权重。assistant-ui 流式文本带 running 光标，完成后光标消失、ActionBar 出现。
- **落点**：`runReducer` 的 `streamingMessages` 增加 `phase` 字段（后端 `message.delta` 带 phase）；`TextUI` 按 phase 渲染：commentary 用次级色小字、final 用正文；流式光标已有（`animate-pulse` 方块），补「流式中禁用复制/重试、完成后出现 ActionBar（复制/重试本轮/引用追问）」。
- **现状差距**：**半有**。delta 累积与光标已有；无 phase 分层，结论卡与流式文本可能重复出现（conclusion 事件与 streamingMessages 并存时需去重：final_answer 到达后结论卡收编流式文本而非并列）。
- **借代码还是借模式**：借模式。
- **工作量**：S–M。

### P1-3 完成总结卡：回执式收尾（做了什么/证据/下一步）

- **官方怎么做**：Claude Code 完成时总结改动与验证结果；Cline `attempt_completion` 必须带结果说明；Codex `turn.completed` 带 usage，TUI 落完成条目；OpenHands 任务完成给轨迹回放入口。
- **落点**：现有 `ConclusionDataUI` + `TerminalDataUI` 合并为一张回执卡：结论（带置信度与证据 chips）→ 执行账本（工具 N 次/证据 M 条/耗时/反思轮次）→ 成果清单（产物卡入口）→ 下一步建议（2–3 个可点追问 chips，由结论/产物派生模板生成，禁止编造业务结论）→ 失败时给「失败在哪一步、已保留什么、重试/改计划/人工接管」三选。重试走新 turn 并引用失败步上下文。
- **现状差距**：**半有**。结论卡与终态卡分开渲染、信息重复；无下一步 chips；失败收尾只有一句「可在上方查看失败原因」。
- **借代码还是借模式**：借模式。
- **工作量**：S–M。

### P1-4 错误恢复与重试：错误是条目，不是终点

- **官方怎么做**：Codex `error` Item 是非致命条目（可带 severity: warning），turn 继续；`turn.failed` 才终局，且保留已完成条目。Claude Code 工具失败把错误喂回模型调整策略；拒绝带理由同理。assistant-ui 有消息级 reload/重试。
- **落点**：工具失败卡内嵌「重试此步 / 跳过此步 / 改计划」三动作（后端需步级重试命令；无则先做「以此步上下文发起新一轮」）；SSE 断线在状态行明示并自动重连补发（已有 seq 重放，补 UI 态）；快照/事件不一致时以快照为准并在流内落一行「已同步到最新状态」而非静默跳变。`run.failed` 终态卡给出失败步定位（滚动定位到失败工具卡）。
- **现状差距**：**半有**。失败态渲染、未知态（outcome_unknown 不自动重发）已有且诚实；缺步级恢复动作与断线 UI 态。
- **借代码还是借模式**：借模式。
- **工作量**：M。

### P1-5 自动滚动策略：跟随但不绑架

- **官方怎么做**：assistant-ui Viewport：流式跟随、用户上滚即停、展开折叠卡暂停跟随、滚回底部恢复、新 run/切线程重置；`turnAnchor="top"` 让新问题锚顶、回复在其下长（适合长任务回看问题）。Codex TUI 转录浮层（Ctrl+T）与主视图分离，查历史不打扰进行中输出。
- **落点**：`AssistantChat` 的 `ThreadPrimitive.Viewport`：显式设 `scrollToBottomOnRunStart/OnThreadSwitch=true`，评估 `turnAnchor="top"`（长任务场景更稳，需 A/B 截图验收）；问题卡/审批卡出现时**强制滚入视野**（暂停点优先级高于用户上滚暂停——这是对官方默认的一处有意偏离：暂停点不达等于任务断掉）；ScrollToBottom 按钮在有新内容时带「有新动态」角标。
- **现状差距**：**半有**。`autoScroll={Boolean(runId)}` + ScrollToBottom 已有；暂停点无强制入镜（问题卡可能在视野外生成）、无新动态角标。
- **借代码还是借模式**：借代码（原语已集成，调参数与加暂停点入镜逻辑）。
- **工作量**：S。

### P1-6 键盘流：全流程可键盘完成

- **官方怎么做**：Codex：Esc 中断、Ctrl+T 转录、Shift+← 编辑待发 steer、斜杠命令；Claude Code：Shift+Tab 切模式、Ctrl+G 编辑计划、Esc 退出审批；Cursor/Cline：Cmd+K/Tab 接受等。共同点：**每个暂停点都有键盘直达**，且快捷键在界面上明示（hint 文案随状态变化）。
- **落点**：全局：Enter 发送 / Shift+Enter 换行 / Esc 停止（已有）/ ⌘K 新建（已有文案，需核实绑定）/ ⌘. 暂停恢复；问题卡：↑↓ 选选项、Enter 确认、数字键 1–4 直选；审批卡：Y/N/E；计划卡：⌘Enter 确认计划。底部 hint 行随状态切换文案（steer 态/提问态/审批态各一句）。
- **现状差距**：**半有**。Enter/Esc/⌘K 文案已有；问题卡与审批卡无键盘直达，hint 不随状态变。
- **借代码还是借模式**：借模式。
- **工作量**：S。

### P2-1 浏览器/终端帧呈现（OpenHands 式工作区）

- **官方怎么做**：OpenHands 右侧标签区实时呈现浏览器截图、终端输出、文件变化，Agent 主动切到相关视图；Codex 命令输出聚合呈现。
- **落点**：本项目已有浏览器帧环（frame_seq+sha256 链）与证据抽屉；P2 做「工具卡内嵌帧缩略图 + 点击进证据抽屉定位帧」，不做常驻工作区（商家台场景不需要 IDE 式六标签）。`tool.progress` 帧引用已流出，前端只缺呈现。
- **现状差距**：**半有**（后端帧已有，前端未呈现）。
- **工作量**：M。

### P2-2 追问建议与分支

- **官方怎么做**：assistant-ui Suggestions（空线程建议 + 完成后的 follow-up 生成）、BranchPicker（重生成走分支不覆盖）。
- **落点**：完成回执卡的下一步 chips（P1-3）先行；分支语义需后端 turn 分叉支持，后置。
- **现状差距**：**没有**（能力 chips 只在新任务态）。
- **工作量**：S（chips）/ L（真分支）。

### P2-3 执行模式透明化（治「规则引擎像默认」）

- **官方怎么做**：Claude Code 状态栏常显权限模式；Codex 状态行含模型与用量。模式永远可见，用户不会猜「现在谁在跑」。
- **落点**：状态行（P0-2）右侧常显执行器徽标：`LLM 规划 · {model}` / `规则执行（无模型时兜底）` / `混合`，并在计划卡与结论卡保留既有「规则执行」徽标；无模型可用时在任务受理行明示原因与影响（结论口径不变、深度受限），而非让用户从文案风格反推。`statusMeta.executionModeLabel` 已有，缺的是常驻呈现位。
- **现状差距**：**半有**。
- **工作量**：S。

---

## 4. 反模式清单（官方明确避免 × 我们现状对照）

| # | 反模式 | 官方为什么避免 | 我们现状 |
|---|---|---|---|
| A1 | **事件转储**：把原始事件/日志逐条刷进对话流 | Codex 用 Item 生命周期原地更新 + ActivityGroup 聚合；转录层（Ctrl+T）与主视图分离 | **半犯**：`ActivityDataUI` 把 RunTimeline 收进折叠区（好），但 Reflection/Critic/Evidence 各自成卡刷屏，活动摘要与工具组重复计数 |
| A2 | **无声等待**：静止画面 + 转圈，无文案无计时 | Codex 状态行恒有标题+耗时+中断提示；任一时刻恰好一个进度信号 | **正犯**：waiting_input/长工具执行时流内可完全静止（EmptyUI 返回 null），头部徽标不解释等待原因 |
| A3 | **假进度**：编造百分比/阶段 | Codex 只显示真实 todo 状态与真实耗时；本项目既有纪律「无假百分比」 | **未犯**：`stepProgress` 只报 done/total 真实计数（保持） |
| A4 | **原始参数串直出**：JSON/args 常驻可见 | 官方一律人话摘要默认、参数折叠 | **正犯**：ToolCallUI 折叠态仍渲染参数行，paramsSummaryOf 回退 JSON.stringify |
| A5 | **提问埋没**：问题只是一段文本，靠用户自己发现 | Claude/Codex/Cline 提问都是暂停点卡片 + 选项 + 聚焦 | **正犯**：问题卡可能不渲染（快照路径缺失）、无选项、无入镜保证 |
| A6 | **双重进度信号**：状态行与流式文本同时报进度 | Codex 明确：commentary 流式时隐藏状态行 | **半犯**：头部徽标 + EmptyUI + ToolGroup + 计划卡四处同时报状态且口径不一 |
| A7 | **拒绝即死胡同**：点拒绝后任务无下文 | Claude 拒绝带理由回喂模型；Cline 拒绝可附反馈 | **半犯**：审批拒绝后无反馈通道（待核实后端是否回喂，P1-1 补） |
| A8 | **思维链倾倒**：逐字展示原始推理 | Codex 只露推理摘要；assistant-ui 折叠呈现 | **未犯**（但走向另一极端：思考几乎不可见，见 P0-5） |
| A9 | **模式不可见**：用户不知道当前执行器/权限模式 | Claude 状态栏常显模式；Codex 状态行含模型 | **半犯**：规则引擎徽标只在计划/结论卡出现，运行中不可见 |
| A10 | **滚动绑架/失联**：要么强制滚底打断回看，要么新内容无提示 | assistant-ui 跟随-暂停-恢复三态 + ScrollToBottom | **半犯**：暂停点不入镜、新内容无角标 |
| A11 | **停止无回执**：点了停止不知道停没停、成果还在不在 | Codex 中断后落条目；Cline 暂停可恢复 | **半犯**：停止确认有，停止后无收尾行说明保留了什么 |
| A12 | **计划复述刷屏**：每次重规划重发全文 | Codex 提示词明令只说增量 | **半犯**：replanNotes 追加文本行，与清单内状态重复表达 |

---

## 5. 给前端线的落地优先级

### P0（必须，本轮验收门槛）

| 编号 | 模式 | 落点文件 | 工作量 | 验收要点 |
|---|---|---|---|---|
| P0-1 | 提问/选项卡必达 | `QuestionCard.tsx`（新）、`runReducer.ts`、`AssistantChat.tsx`、`CodexWorkbench.tsx` | M | waiting_input 必有卡（事件/快照双通道）；选项可点、键盘可达、自动入镜聚焦；答后卡固化为「已回答」条目 |
| P0-2 | 单行状态呼吸行 | `RunStatusLine.tsx`（新）、`AssistantChat.tsx`、`statusMeta.tsx` | M | 任一 run_status×连接态组合都有人话文案+耗时；无静止无文案时刻 |
| P0-3 | 工具卡人话化 | `AssistantChat.tsx`（ToolCallUI） | S–M | 折叠态零参数串；标题人话；展开见参数/证据/耗时；运行中时长跳动 |
| P0-4 | 计划同屏推进 | `PlanView.tsx`、`RunStatusLine.tsx` | M | 当前步子状态可见；重规划增量标注；粘性进度条 |
| P0-5 | 思考流呈现 | `AssistantChat.tsx`（Reasoning/段落重构） | M | 思考摘要流式可见、完成折叠；思考+工具成段 |
| P0-6 | 发送/停止/插话状态机 | `AssistantChat.tsx`（Composer）、`CodexWorkbench.tsx` | S–M | 主按钮三态；插话回执含预计生效点；停止后收尾行 |

**P0 验收场景（丝滑三任务）**：① 选品任务全程：受理→思考→计划→工具组→反思补查→结论回执，无静止空窗 >3s 无文案；② 中途澄清：问题卡必达、点选项续跑、计划不回退；③ 中途插话+审批：插话回执闭环、审批卡键盘可达、批准后原地续跑。每场景录屏/截图 + 状态行文案清单留档。

### P1（应该）

P1-1 审批改后批准+拒绝反馈（M）、P1-2 流式 phase 分层（S–M）、P1-3 完成回执卡合并+下一步 chips（S–M）、P1-4 步级错误恢复（M）、P1-5 滚动策略细调（S）、P1-6 键盘流补齐（S）。

### P2（可选）

P2-1 浏览器帧内嵌呈现（M）、P2-2 追问建议/分支（S/L）、P2-3 执行模式常驻徽标（S，可随 P0-2 顺带）。

### 后端配合清单（前端线需后端线提供）

1. `input.required` 事件结构化：`{question_id, question, header?, options?: [{label, description?}], multi_select?, allow_free_text}`；快照 `blocking` 区同步携带同一结构（前端双通道渲染的根源修复）。
2. `message.delta` 增加 `phase: commentary|reasoning|final`（或 `kind`），供 P0-5/P1-2 分层。
3. 工具注册表提供 `display_name`（人话动词短语）与 `progress_label` 模板，供 P0-3/P0-2 派生文案；`tool.progress` 事件带人话阶段文案。
4. steer 回执带 `applies_at: {step_id|step_title}`；审批拒绝接受 `feedback` 并回喂规划；步级重试命令（P1-4）。
5. SSE 心跳事件（或前端以最后事件时间派生新鲜度，后端只需保证心跳 ≤10s）。

---

## 6. 借用决策（铁律落文档）

### 6.1 借什么 / 为什么 / 许可证 / 落到哪

| 来源 | 借什么 | 为什么 | 许可证 | 落到哪 | 借代码/模式 |
|---|---|---|---|---|---|
| openai/codex@1d81b7db（2026-12-16 HEAD，GitHub 连接器实读） | Item 生命周期（started/updated/completed 原地更新）、update_plan 极简清单+增量播报、单行状态行契约、request_user_input 结果条目、steer 队列回执语义、fmt_elapsed_compact 耗时格式 | 官方 TUI 是「丝滑」的直接蓝本；事件模型与本项目 seq 事件流同构 | Apache-2.0 | `runReducer.ts`（条目化派生）、`PlanView.tsx`、`RunStatusLine.tsx`、`QuestionCard.tsx` | **移植呈现结构**（2026-12-16 线3 落地：状态行结构+耗时格式移植自 `status_indicator_widget.rs`、计划原地更新移植自 `history_cell/plans.rs`、提问结果条目移植自 `history_cell/request_user_input.rs`；署名注释在各文件头含提交号，Rust 代码未逐字复制，结构与格式同源） |
| Claude Code（Agent SDK 官方文档，2026-12-15 更新） | AskUserQuestion 结构化提问格式（问题/header/选项 2-4/Other/多选）、canUseTool 暂停语义、审批六回应、Plan Mode 批准选模式 | 提问与审批的行业事实标准；本项目已有审批引擎，缺的是提问契约与拒绝反馈 | 文档公开（模式借鉴，无代码复制） | `QuestionCard.tsx`、`ActionApprovalCard.tsx`、后端 `input.required` 契约 | 借模式（数据形态按其契约实现：options[{label,description}]+Other 文本即答复） |
| assistant-ui/assistant-ui@0.15.40（npm latest 核查 2026-12-16，与锁定版一致） | ReasoningGroup/ChainOfThought 分组、ToolGroup label 语义、Composer Stop/Send 状态机、Viewport 滚动三开关、Elicitation 表单结构、ActionBar/Suggestions | 已集成 0.15.40（即当前最新版，React 19 兼容），用满现成原语零新增依赖，符合铁律 | MIT | `AssistantChat.tsx` 全面 | **直接集成**（2026-12-16 线3 落地：`makeAssistantToolUI` 注册工具渲染器、`MessagePrimitive.GroupedParts` 官方分组、`makeAssistantDataUI` 数据渲染器、indicator 等待槽、Viewport 三开关；薄适配层只做事件→parts 映射） |
| Qoder Quest（闭源，官方文档+公开资料） | 需求澄清多选题卡、默认答案自动采用+手动选择/跳过三通道、任务状态四态（Action Required）、to-do 实时更新、结果 Accept/Reject 审查 | 与用户「选项卡+Other+自动填充」标准同构；补 Codex/Claude 无超时自动填充的空白 | 专有（仅模式，GitHub 无官方开源 UI 可集成） | `QuestionCard.tsx`（推荐徽标/按推荐继续）、`AssumedBanner.tsx`、`RunStatusLine.tsx` | 借模式（15:44 落地：自动填充提示条+改一下 steer、超时说明） |
| OpenHands | 事件流回放、状态机驱动 UI、Agent 主动推视图（暂停点入镜的思想来源） | 长任务可观测性参考 | MIT | P0-1 入镜逻辑、P2-1 帧呈现 | 借模式 |
| Cline / Cursor | 逐动作审批卡（预览+理由+改后批准）、Plan 先问后做、内联 diff 逐块接受、checkpoints | 审批疲劳与可逆性的成熟解法 | Apache-2.0（Cline）/ 专有（Cursor，仅模式） | `ActionApprovalCard.tsx`、P1-1/P1-4 | 借模式 |

### 6.2 明确不借

- Codex/Claude 的终端键盘全集与 TUI 渲染层（Web 场景不适用，只借语义）。
- OpenHands 的六标签 IDE 工作区（商家运营台无此场景，P2-1 只借帧呈现）。
- Cursor 的编辑器内联 diff 形态（本项目产物是业务草稿，沿用既有版本 diff 审批）。
- 任何项目的原始思维链展示（官方共识只露摘要）。

### 6.3 borrow-list.md 同步建议

前端线落地 P0 时，在 `docs/borrow-list.md` 追加「Agent 体验重做 UX 借用决策（2026-12-16）」一节，内容即上表 6.1，标注证据路径（`sdk/typescript/src/items.ts` 等）与「未复制源码」声明。

> 落地状态（2026-12-16 线3）：已同步至 `docs/borrow-list.md`「Agent 体验重做 UX 借用决策」一节；P0-1~P0-6 与 P1-3/P1-5/P1-6（提问键盘）已落地，P1-1 审批改后批准/拒绝反馈为既有能力（Freefall 轮已交付，本轮补暂停点入镜），P1-2 phase 分层已做防御式消费（后端补 phase 后自动生效），P1-4 步级恢复以「让 Agent 重试这一步」+ 失败定位落地（后端步级重试命令未就绪时的诚实形态）。15:44/15:45 补充落地：选项卡+Other+推荐徽标+自动填充明示条（非阻塞 auto_filled 卡可改、deadline 收起）、Qoder 节（§2.5）与三方对照表（§8）。16:05 补充落地：证据不足三态状态卡 + 终局四要素卡、负担原则触点计数（§8 新增两行）。

---

## 7. 证据索引

- Codex 事件/条目：`openai/codex` 仓库 `sdk/typescript/src/events.ts`、`sdk/typescript/src/items.ts`（ThreadItem 联合、TodoListItem、MessagePhase）。
- Codex 计划：`codex-rs/protocol/src/plan_tool.rs`（StepStatus/UpdatePlanArgs）；`codex-rs/core/gpt_5_2_prompt.md`（update_plan 提示词段）。
- Codex TUI：`codex-rs/tui/src/history_cell/mod.rs`（HistoryCell/active cell）、`history_cell/plans.rs`、`history_cell/request_user_input.rs`、`history_cell/activity_group.rs`、`chatwidget.rs`、`status_indicator_widget.rs`、`chatwidget/input_queue.rs`、`bottom_pane/pending_input_preview.rs`。
- Claude Code：`https://code.claude.com/docs/en/agent-sdk/user-input`（canUseTool、AskUserQuestion 格式、六回应、defer）；Plan Mode 公开资料（Shift+Tab/Ctrl+G/批准选模式）。
- assistant-ui：仓库 `assistant-ui/assistant-ui` README、`examples/recipe-tool-approval`、`packages/core/src/utils/groupMessageParts.ts`；文档 `https://www.assistant-ui.com/docs/primitives/thread`、`https://www.assistant-ui.com/components`。
- OpenHands：EventStream/AgentController 架构与 Agent Canvas 双栏（公开架构资料）；Cline：`ask_followup_question`/`attempt_completion`/逐动作审批（公开架构资料）；Cursor：四模式与内联 diff（公开资料）。
- 本地现状：`frontend/src/components/agent/AssistantChat.tsx`、`CodexWorkbench.tsx`、`runReducer.ts`、`PlanView.tsx`、`ActionApprovalCard.tsx`、`statusMeta.tsx`（2026-12-16 实读）。
- Codex 最新核对（15:45 补充，2026-12-16 经 GitHub 连接器实读）：HEAD 提交 `1d81b7db0f9f5e63556f922043a321676a1ae1a7`（2026-12-16）；`sdk/typescript/src/items.ts`（ThreadItem 联合：agent_message/reasoning/command_execution/file_change/mcp_tool_call/web_search/todo_list/error）、`codex-rs/protocol/src/plan_tool.rs`（StepStatus/UpdatePlanArgs）、`codex-rs/tui/src/history_cell/request_user_input.rs`（Questions answered/total 历史格）、`codex-rs/tui/src/status_indicator_widget.rs`（fmt_elapsed_compact：0s/1m 00s/1h 00m 00s；Working (Xs • esc to interrupt) 单行结构）。
- Claude Agent SDK：`https://code.claude.com/docs/en/agent-sdk/user-input`（页面更新 2026-12-15）：AskUserQuestion 契约（questions[]：question/header≤12 字/options 2-4 项 label+description/multiSelect；Other 自由文本即答复值；answers 以 question 文本为键、label 为值）；canUseTool 暂停语义与审批六回应（批准/改后批准/批准并记住/拒绝/建议替代/完全转向）。
- Qoder：见 §2.5 证据链接。
- assistant-ui 版本核查（2026-12-16）：npm latest = 0.15.40，与项目锁定版本一致（React 19 兼容），无需升级。

---

## 8. 与 Codex / Claude Code / Qoder 对照表（差距销项，2026-12-16 线3 更新）

档位：**对齐**（官方做法已落地）/ **部分**（核心已落地、细节或后端配合待补）/ **未对齐**（未做，附原因）。证据为代码文件 / 事件字段 / 截图。

| 维度 | Codex（1d81b7db） | Claude Code（SDK 文档 2026-12-15） | Qoder Quest | 我们现状（档位 + 证据） |
|---|---|---|---|---|
| 思考流 | ReasoningItem 摘要流式、段落分组 | thinking 摘要折叠 | 执行步骤实时显示 | **对齐**：reasoning part 流式展开+光标、完成 1.2s 折叠一行；GroupedParts 段壳（思考+工具+Critic/反思/证据同段，段头由真实条目派生）；只呈现后端摘要不编造。证据：`AssistantChat.tsx` ReasoningBlock/ThoughtGroup；截图 01 |
| 工具卡 | command_execution/mcp_tool_call 条目原地更新、状态三态 | 工具调用卡+结果折叠 | 命令输出实时显示 | **对齐**：assistant-ui `makeAssistantToolUI` 官方注册机制（35 工具 + 同款兜底）；人话标题（后端 `human_summary` 优先、前端映射兜底）；折叠态零参数串、展开层才有参数全文；运行秒级跳动、完成耗时+证据入口。证据：`AssistantChat.tsx` ToolCard、`toolHuman.ts`；截图 01 |
| 提问卡（选项+Other） | request_user_input 暂停+选项作答+answered 历史格 | AskUserQuestion：2-4 选项+Other+多选，文本即答复 | 多选题卡+默认答案自动采用/手动选择/跳过 | **对齐**：选项卡 2-4 项+推荐徽标+必带 Other 展开输入；needsInput 选项展开补充框；「按推荐继续」快捷；倒计时+超时自动按推荐值说明；事件/快照双通道必达；已答固化（含超时自动填充标记）。证据：`QuestionCard.tsx`、`runReducer.ts`（parsePendingQuestion/markRecommended）；后端 `input.required.options[{label,value,action}]`；截图 02/02c |
| 审批 | 命令/补丁审批（exec approval） | canUseTool 六回应：批准/改后批准/记住/拒绝/建议替代/转向 | Accept/Reject 逐个变更 | **部分**：审批卡内联+风险分级+批准/拒绝/改后批准/拒绝反馈（Freefall 轮已交付，本轮补暂停点入镜）；「批准并记住」以会话授权（GrantsPanel）覆盖；无「建议替代」独立按钮（拒绝反馈文本等价）。证据：`ActionApprovalCard.tsx`、截图见 v19 |
| 计划推进 | update_plan 全量清单原地更新（pending/in_progress/completed） | Plan Mode 先问后批、计划可编辑 | to-do 列表实时更新 | **对齐**：计划卡原地更新、当前步高亮+呼吸点+步内子状态（正在调哪个工具）、完成打勾、本轮未执行诚实标 skipped、重规划增量徽标（v2 新增/已修改/重跑）+增量说明、粘性进度。证据：`PlanView.tsx`、`runReducer.ts` planChanges；截图 01 |
| 状态行 | StatusIndicatorWidget 单行：标题+耗时+esc 提示（fmt_elapsed_compact） | 活动指示+中断提示 | 任务状态四态（Running/Action Required/Ready/Error） | **对齐**：RunStatusLine 结构移植 Codex（耗时格式同源）；覆盖全部 run_status×连接态；Action Required 等价（等你回答/等你批准+去回答按钮）；无新鲜度明示「正在确认运行状态」。证据：`RunStatusLine.tsx`；截图 01/02 |
| 完成总结 | 最终 agent_message 收尾 | 任务总结+后续建议 | Review the result（审查结果） | **对齐**：完成回执卡（结论+置信度+证据引用+执行账本+缺失项+成果入口+下一步 chips）；cancelled 收尾卡（已完成步数+继续追问/重新执行）；failed 卡（失败步定位+改计划重跑）。证据：`AssistantChat.tsx` CompletionDataUI；截图 03 |
| 错误恢复 | error 条目+可继续对话 | 拒绝带反馈、工具失败可调整重试 | Error 状态显式 | **部分**：工具失败卡「让 Agent 重试这一步」（steer/追问引用失败上下文）+失败定位+重新执行/改计划重跑；后端无真步级重跑命令，前端形态为诚实降级（见已知限制）。证据：`AssistantChat.tsx` ToolCard 失败态、`CodexWorkbench.tsx` handleRetryStep |
| 自动填充（超时/默认） | —（无此机制，提问无限等待） | canUseTool 可 defer 持久化恢复 | 默认答案自动采用+可手动改 | **对齐（Qoder 口径）**：计划期默认假设（scope.assumptions）与澄清超时（clarification.timeout/scope.assumed）均明示提示条「已按推荐值 X 继续，可改」；「改一下」以 steer 影响后续步骤。证据：`AssumedBanner.tsx`、`runReducer.ts` assumedNotices；截图 06 |
| 记忆 | thread 历史持久化、上下文压缩 | 会话持久化+resume | — | **部分**：本线覆盖 thread 内呈现（已答固化、计划增量、回放去重）；商家长期记忆与记忆面板由记忆线交付（同轮并行），本线只消费其状态呈现。证据：`runReducer.ts` answeredQuestions/upsertAnswered；记忆线截图 memory-panel-* |
| 证据不足处置（16:05 A） | error 条目后可继续 | 拒绝带反馈、工具失败可调整 | Error 状态显式 | **对齐**：状态卡三态——补查中（缺因+正在修复动作+已用秒数+已尝试）→已补到（标注来源）→待你一步（后端行动卡选项：有界结论推荐置顶/去配置一键跳管理端/快捷填写字段，secret 字段走配置入口不卡内收集）；终局证据不足卡附缺什么/为什么/已尝试清单/下一步入口。证据：`EvidenceGapCard.tsx`、`runReducer.ts` EvidenceGap（消费 `evidence.gap_diagnosed/repair_attempted/repaired/action_required`）；截图 07/08 |
| 负担原则（16:05 B） | 提问/审批均为显式暂停点 | canUseTool 暂停点计数 | 默认答案自动采用减少触点 | **对齐**：完成回执明示「本次你只需点 N 次（审批 X · 选项 Y）」（后端 touchpoint.required 标注优先、真实计数兜底，自动填充不计触点）；所有需用户动作卡一律选项卡（推荐置顶+一键完成）；自动填充/自动修复走轻量明示条可改、不弹窗。证据：`runReducer.ts` touchpointCount、`AssistantChat.tsx` CompletionDataUI、`AssumedBanner.tsx`；截图 03/06/08 |

未对齐项与原因：无整项未对齐；两处「部分」均因后端能力边界（步级重跑命令未就绪、长期记忆由并行线交付），前端已做诚实降级并在完成回执/失败卡中明示，不伪装已具备。
