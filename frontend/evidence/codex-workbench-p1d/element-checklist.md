# P1d 逐元素对照表（研究 §7.1 清单 P0+P1）

> 复刻口径：布局与交互模式 1:1，像素为近似 token（官方未公开字号/圆角/色板规格，
> 研究 §7.7 已如实标注）；品牌保留 CommercePilot，不复制 Codex 闭源资产。
> 实现位置均在 `frontend/src/codex-workbench/`。

## P0（工作台骨架）

| 元素（研究 7.1） | 实现位置 | 状态 |
|---|---|---|
| 三栏骨架（侧栏/对话/右多功能区）+ 46px 顶栏 | CodexWorkbench.tsx + styles.css（.cw-topbar 46px） | ✅ |
| 左侧栏 New chat / Search(⌘G) | components/ThreadList.tsx | ✅ |
| ThreadList 分组（Pinned + 按域分组，域标签 PG 映射注入） | ThreadList.tsx（Pinned/选品/客服/热点/上架/复盘/Chats） | ✅ |
| Thread 项：标题、运行 spinner、待审批徽标、置顶 | ThreadList.tsx（cw-spinner / cw-status-badge / 置顶按钮） | ✅ |
| 底部账号区（头像/名称/模式） | ThreadList.tsx cw-account | ✅ |
| 主对话滚动区 + 自动滚动 | assistant-ui ThreadPrimitive（CodexWorkbench.tsx） | ✅ |
| 用户消息气泡 / Assistant 全宽 Markdown | MessagePrimitive + components/Markdown.tsx（GFM 子集+证据 chip） | ✅ |
| 思考折叠区（流式展开→完成收起「思考了 Xs」） | components/ReasoningBlock.tsx（耗时由 item 生命周期计算） | ✅ |
| 思考双通道（Codex reasoning + Qoder commentary，来源标注） | ReasoningBlock（内核/执行引擎标签）+ DelegateCard commentary 子流 | ✅ |
| 工具调用卡（折叠/状态/参数/结果） | components/ToolCard.tsx | ✅ |
| mcpToolCall 具名 renderer（delegate_qoder） | components/DelegateCard.tsx（by_name 注册） | ✅ |
| delegate 嵌套卡（commentary+工具时间线+credits） | DelegateCard.tsx | ✅ |
| webSearch 卡 | item-to-parts.ts webSearch→ToolCard(web_search) | ✅ |
| fileChange 卡 | item-to-parts.ts fileChange→ToolCard(file_change) | ✅ |
| commandExecution（剥离集下不应出现） | item-to-parts.ts：出现即告警 notice（不执行） | ✅（防御呈现） |
| 计划清单（composer 上方常驻 + 任务侧栏完整版） | components/PlanPanel.tsx + ArtifactDrawer 任务 tab | ✅ |
| 审批卡骨架 | components/ApprovalCard.tsx | ✅ |
| 模型选择器（模型+effort 同菜单） | components/ModelSelector.tsx（Qoder 挂靠默认/Responses 待接入/effort 四档） | ✅ |
| Composer 胶囊（Enter 发送/Shift+Enter 换行/发送停止） | CodexWorkbench.tsx composer（输入层自有实现，见下注） | ✅ |
| 空状态（居中提问 + 建议 chips） | CodexWorkbench.tsx cw-empty（录制问题 chips） | ✅ |
| 上下文用量环 | components/ContextRing.tsx（token_usage 驱动） | ✅ |
| 心跳状态（宿主 3.5s 真实等待） | components/HeartbeatStatus.tsx | ✅ |
| 错误呈现（友好中文+恢复动作，细节进 console） | item-to-parts engine_error + api-client FriendlyError | ✅ |
| Turn 汇总（耗时/首内容/最大静默/事件数） | CodexWorkbench.tsx TurnSummary | ✅ |
| 上下文压缩提示 | item-to-parts contextCompaction→notice | ✅ |
| 成果抽屉（电商域：草稿+证据 source/时间/hash+Sources） | components/ArtifactDrawer.tsx | ✅ |

## P1（标志性细节）

| 元素 | 实现位置 | 状态 |
|---|---|---|
| 审批三档作用域（Allow once / Allow for session / 拒绝）+ Enter/Esc | ApprovalCard.tsx（防重放：提交中/已决定禁用） | ✅ |
| 文件审批 diff 关联 / Review 视图 | turn_diff→ArtifactDrawer「本轮变更（Review）」；电商场景 turn_diff 一般为空 | ✅（空时不渲染，诚实） |
| steer 队列卡（Send now/编辑/取消，turn 边界注入） | components/SteerQueue.tsx + CodexWorkbench sendNow/onBoundary | ✅（真实化，无「示意」标注） |
| interrupt 按钮 | CodexWorkbench.tsx（运行中 ■ 按钮） | ✅ |
| `/` 命令菜单 | CodexWorkbench.tsx slash menu（/new /model /drawer /replay /theme） | ✅ |
| `$` 技能 / `@` 提及菜单 | CodexWorkbench.tsx trigger menu（技能/业务域插入） | ✅ |
| 快捷键（⌘K 面板/⌘G 搜索/⌘B 侧栏/⌘J 抽屉/⌘N 新建/Ctrl+Shift+M 模型） | CodexWorkbench.tsx keydown + 命令面板 | ✅ |
| 任务侧栏（plan/sources/摘要/指标） | ArtifactDrawer 任务 tab（双层计划+运行指标） | ✅ |
| 深浅主题 | styles.css [data-theme] 双套 token + 顶栏切换（localStorage 持久） | ✅ |
| 断线重连 seq 补齐 | event-stream.ts SseEventStream（after_seq+退避+去重）+ 顶栏重连按钮 | ✅ |
| gap_recovered 呈现 | item-to-parts gap_recovered→notice | ✅ |
| 未知 type 容错 | item-to-parts default 忽略（unknown_passthrough 不渲染不崩溃） | ✅ |

## P2 / 明确不做（研究 7.6）

| 元素 | 口径 |
|---|---|
| 设置页全分区 / 主题自定义 / Files·Terminal·Browser 面板 | P2，未做（命令面板+主题切换先行）；电商场景以成果抽屉替代右栏 |
| 附件上传 | 入口保留，点击给诚实提示「待接入」 |
| 复制官方闭源前端/品牌资产 | 明确不做 |

## 实现注记

- Composer 输入层为自有实现（视觉/交互与 Codex 胶囊一致）：assistant-ui 外部存储在
  running 时拦截 onNew，steer 队列语义（运行中发送进队列）需输入层自控；
  Thread/Message/Parts 仍用 assistant-ui primitives。
- 「Thought for Xs」文案官方未证实（研究 7.7），采用中文「思考了 Xs」。
- 计划清单双处并存（composer 上方执行层计划 + 侧栏内核/执行层双计划），
  与研究 7.1.3「两处可并存」口径一致。
