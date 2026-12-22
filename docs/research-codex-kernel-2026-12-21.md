# Codex 内核直用方案研究：app-server 原样做内核、前端 1:1 复刻、外部 Agent 全挂靠

> 服务对象：CommercePilot（FastAPI + PostgreSQL + React 电商多 Agent 产品）
> 研究日期：2026-12-21
> 触发决定（用户 2026-12-21 09:18–09:20 定版）：「直接把 codex 的内核直接用他那一套吧，前端思考也用他那一套吧，后端也是，所有的外部 agent 使用挂靠的方式去做」「让整个前端页面完全和 codex 一模一样」「后端也要保持一样呢」
> 结论口径：**1:1 复刻**（布局与交互模式与 Codex 官方界面一致，用开源组件实现，不复制闭源代码与品牌资产；后端 app-server 原样使用、不 fork，只写薄桥接层）。
> 方法：五条并行研究线（app-server 事件/工具面、MCP 与外部 Agent 挂靠、模型 provider 路线、前端与服务化、Codex 官方界面逐元素拆解）+ 本机实测（codex-cli 0.164.0-alpha.9：`generate-json-schema` 全量 schema、`features list`、`debug models` 模型目录、stdio 握手与 thread/start 实测）+ CommercePilot 现有代码对照（`backend/app/agents/`、`agent_events.py`、`agent_run_store.py`）。
> 边界声明：复刻的是布局与交互模式；不复制 Codex 闭源桌面/Web 代码与品牌资产（logo、名称、提取的视觉素材）；CommercePilot 自有品牌名与电商业务区保留，以 Codex 的形态嵌入。

---

## 0. 结论摘要（先说答案）

### 0.1 核心结论（5 条）

1. **后端 1:1 可行且是官方主推路径**：`codex app-server`（Apache-2.0，openai/codex，约 139k stars，2026-12-17 最新 stable rust-v0.179.0）原样做内核，stdio 传输、Thread/Turn/Item 事件模型与 CommercePilot 既有 `agent_run_events` 事件流同构（本地实测：initialize + thread/start 全通，rollout 落盘 `sessions/YYYY/MM/DD/rollout-*.jsonl`）。我们只写薄桥接层：进程池、事件落 PG、审批转发、MCP 挂靠、模型网关。**不 fork、不改源码。**
2. **「绝不让模型跑任意 shell」可落地，但没有一键白名单开关**：工具面由 `[features]`/`[tools]` 开关 + **模型目录（model catalog）**双层决定。本机实测当前内置模型全部 `tool_mode: code_mode_only`（JS `exec` 内嵌 exec_command/apply_patch），config 关不掉，必须叠加自定义 catalog（`shell_type:"disabled"`、`apply_patch_tool_type:null`、`tool_mode:"direct"`）+ `sandbox: read-only` + 审批自动 decline + 容器隔离四层纵深。最大未验证项：强制 direct 后线上后端是否接受，须在锁定版本+选定模型上做真实 turn 冒烟（第 2 节）。
3. **50 个电商工具挂靠 = 按域拆 3–5 个 Streamable HTTP MCP server 挂进现有 FastAPI**（复用 PG/缓存/审计），`required=true`、写工具 `approval_mode="prompt"` 正好对接既有「AI 草稿→人工批准」规则；证据硬门与预算拦截不能只靠 hooks（官方明说 hooks 是 guardrail 不是 enforcement），落法是 MCP server 内校验（主闸）+ hooks 复检（managed 下发）+ 宿主 tokenUsage 监听硬停（副闸）。
4. **模型路线已反转：国产主力模型大多已有原生 Responses 端点，直连优于翻译**。DeepSeek、阿里百炼、火山方舟、Kimi、Z.ai GLM、xAI、Ollama 均有官方 `/responses`；LiteLLM 桥可用但 reasoning 保真度打折（apply_patch freeform 桥 2026-07 才补齐）。**Qoder 没有官方 Responses 端点**——Qoder 做 provider 只能走社区逆向网关（ToS 风险，不进生产地基）；推荐 Qoder 改以**外部 Agent 工具**挂靠（MCP tool 内调 Qoder Agent SDK，PAT 起步），模型层直连 DeepSeek/百炼等 Qoder 同款底层模型的官方 API。
5. **前端 1:1：没有可整站 fork 的成熟开源客户端，走「assistant-ui primitives + 自写 Item→parts 映射薄层」**。开源 Codex WebUI 项目（lezi-fun MIT、seo-rii MIT 等）已用真实 app-server 事件驱动工具卡/审批/diff，可借代码与模式；assistant-ui（MIT，约 13.7k stars）无官方 Codex adapter，但其 ThreadList/Composer/Reasoning/ToolCall/ChainOfThought primitives 与 Codex 界面元素一一对应，审批在 part 模型里有原生 `approval` 位。逐元素对照见第 7 节「1:1 复刻清单」。

### 0.2 推荐架构（一句话）

**FastAPI 宿主内嵌 CodexSupervisor（每用户一个 CODEX_HOME + 懒启动 app-server stdio 进程，pin 精确版本），app-server 原样驱动模型循环；50 工具按域拆 MCP server 挂进 FastAPI 并以 HTTP 挂靠 Codex；模型直连原生 Responses provider（DeepSeek/百炼/GLM/Kimi profile），Qoder 与 Claude Code 以 MCP 工具形态挂靠为外部 Agent；前端用 assistant-ui primitives 1:1 复刻 Codex 界面，Item 事件经 PG 事件流扇出到浏览器。**

### 0.3 最大三个风险

1. **工具面剥离的线上接受度未验证**：自定义 catalog 强制 `tool_mode:"direct"` 后，选定模型（尤其非 OpenAI provider）是否接受、MCP 工具是否正常下发，必须实测；若不接受，回退方案是保留 code-mode 但以 read-only sandbox + 审批全 decline + 容器隔离兜底（shell 工具存在但写不了、出不了网），体验与安全需重新验收。
2. **协议 experimental + 高频漂移**：官方明示 app-server「experimental and unsupported for production workloads」，无数字协议版本，stable 约每 2 天一个；Item 变体已从文档 13 种漂到 schema 18 种。对冲：二进制 pin 精确版本 + schema 入库 + CI 契约测试 + 月度 canary 升级，永不自动更新。
3. **Qoder 订阅 credits 进不了模型层**：用户当前主力是 Qoder CLI（PAT），但 Codex 内核下 Qoder 只能做外部 Agent 挂靠（双层 agent 成本、credits 按委托子任务消耗），主推理须切到 DeepSeek/百炼等 API 计费模型——这是成本结构与使用习惯的变化，需要用户确认；社区逆向网关（qoder2api-hub 等）可作个人可选通道，明确标注非官方、故障自动切原生模型。

### 0.4 与现有自研 model_loop 的取舍

现有 Harness 轮（Qoder SDK 路线，本地 1,804 测试全绿、已推送）解决了「可见思考 + 模型选工具」，但循环、工具桥、模型路由、前端呈现全是自研维护面。换 Codex 内核后：循环/上下文压缩/steer/审批/子 agent 全部由上游维护，我们只维护薄桥接（进程池、事件映射、MCP 工具、审批转发）与前端映射层；代价是协议漂移对冲成本 + 模型层从 Qoder credits 切 API 计费 + 工具面剥离需实测。**保留的护城河层不变**：证据硬门、预算缰绳、路线引擎、Critic、PG 事件流与审批体系——它们从「循环本体」降级为「缰绳与观察者」，挂在 MCP server 与宿主层，恰好是 Codex 留给宿主的三个拦截点（MCP server、hooks、approval ServerRequest）。

---

## 1. app-server 事件模型（证据：官方文档 + 本机 schema 实测）

### 1.1 Item 类型全集

官方文档列 13 种「Common item types」；本机 0.164.0-alpha.9 生成 schema（`codex app-server generate-json-schema`）实测 **20 个变体**，多出 `hookPrompt`、`functionCallOutput`、`dynamicToolCall`、`collabAgentToolCall`、`subAgentActivity`、`imageGeneration`、`sleep`。**结论：Item 全集随版本漂移，客户端必须对未知 type 容错，以锁定版本的生成 schema 为准。**

| type | 关键字段（本机 schema 实测） | CommercePilot 用途 |
|---|---|---|
| `userMessage` | content[] | 用户输入 |
| `agentMessage` | text、phase、memoryCitation | 流式结论（`item/agentMessage/delta`） |
| `reasoning` | summary[]、content[] | 可见思考（summaryTextDelta） |
| `plan` | text（EXPERIMENTAL，completed 为准） | 计划叙事；todo 清单走 `turn/plan/updated` |
| `commandExecution` | command、commandActions、aggregatedOutput、exitCode、status | 剥离后不应出现；出现即告警 |
| `fileChange` | changes[{path,kind,diff}]、status | 电商场景无文件写；仅审批兜底 |
| `mcpToolCall` | server、tool、arguments、result、error、readOnlyHint、durationMs | **50 工具的主呈现** |
| `dynamicToolCall` | tool、arguments、contentItems、success | 实验备选通道 |
| `collabAgentToolCall` / `subAgentActivity` | senderThreadId、receiverThreadIds、agentsStates | 子 agent 呈现 |
| `webSearch` | query、action、results | 联网搜索（provider 托管或自备 MCP 替代） |
| `contextCompaction` | — | 压缩提示 |
| 其余 | imageView、imageGeneration、sleep、entered/exitedReviewMode、hookPrompt、functionCallOutput | 容错透传 |

### 1.2 生命周期与 delta 通知（本机 schema 实测方法名）

- Turn 级：`turn/started` → `turn/completed`（completed|interrupted|failed）；`turn/plan/updated {turnId, explanation?, plan[{step,status}]}`；`turn/diff/updated`；`thread/tokenUsage/updated`；`error` / `warning`。
- Item 级恒定三段：`item/started`（全量 item）→ delta → `item/completed`（权威终态）。
- Delta 全集（实测）：`item/agentMessage/delta`、`item/plan/delta`、`item/reasoning/summaryTextDelta`（带 summaryIndex）、`item/reasoning/summaryPartAdded`、`item/reasoning/textDelta`、`item/commandExecution/outputDelta`、`item/fileChange/outputDelta`、`item/fileChange/patchUpdated`、`item/mcpToolCall/progress`。
- **MCP 工具无参数增量**：`item/started` 一次性给完整 `arguments`，运行中只有 progress 状态文案。前端「工具卡整卡出现 + progress 驱动进度」是 MCP 路径的上限；思考流式靠 reasoning delta 满足验收线。

### 1.3 Reasoning summary 配置

`model_reasoning_summary ∈ auto|concise|detailed|none`（config 或 turn/start 的 `summary` 覆盖）；未知模型可 `model_supports_reasoning_summaries=true` 强制。非 OpenAI provider 的 summary 支持度逐家不同，须实测（第 5 节验收清单）。

### 1.4 Steer / Interrupt / Resume / Fork / Compact

- `turn/steer {threadId, input, expectedTurnId}`：追加进运行中 turn，不新建 turn。
- `turn/interrupt {threadId, turnId}`：turn 以 interrupted 结束。
- `thread/resume`（thread_id/history/path 三路）、`thread/fork`、`thread/read`、`thread/list`、`thread/archive` 齐全；`thread/compact/start` + `model_auto_compact_token_limit`。
- 版本漂移实证：旧 `thread/rollback` 已被 `thread/revert` 替代（仅分页持久化 thread，不回滚文件）。

### 1.5 Schema 生成与版本锁定

```bash
codex app-server generate-ts --out ./schemas            # TS 类型
codex app-server generate-json-schema --out ./schemas   # JSON Schema（Python 侧）
# --experimental 含实验面；实验字段需握手 capabilities.experimentalApi=true
```

官方原文：生成物与所跑 Codex 版本精确匹配。落地：**pin 二进制版本 → schema 入库 → CI 重新生成并 diff，漂移即红**。本机实测：0.164.0-alpha.9 生成 37 个顶层 schema + v1/v2 目录，`ThreadStartParams` 含 `approvalPolicy/sandbox/config/baseInstructions/developerInstructions/ephemeral`，`TurnStartParams` 含 `summary/effort/outputSchema/sandboxPolicy` 覆盖。

来源：官方文档 https://learn.chatgpt.com/docs/app-server ；仓库 https://github.com/openai/codex （Apache-2.0，约 139k stars，90 天 4,483 commits，2026-12-20 仍在推送）；本机实测（codex-cli 0.164.0-alpha.9）。

---

## 2. 工具面控制：禁任意 shell 的落地方案

### 2.1 总体结论

**不存在官方「内置工具白名单」开关。** 工具面 = `[features]`/`[tools]` 开关 + 模型目录双层决定。本机 `codex debug models` 实测：当前内置模型（gpt-6 系、gpt-5.6 系等）全部 `tool_mode: code_mode_only`、`shell_type: unified_exec`、`apply_patch_tool_type: freeform`、`multi_agent_version: v2`——即模型只看到一个 JS `exec` 工具，内嵌 exec_command/apply_patch/view_image，config 关不掉这一层。

### 2.2 逐工具禁用方式

| 工具 | 禁用方式 | 证据 |
|---|---|---|
| shell（exec_command） | `[features] shell_tool=false`（Stable，本机实测存在）移除默认 shell；code-mode 内嵌 exec_command 须 catalog `shell_type:"disabled"` + `tool_mode:"direct"` | 官方文档 + 本机 `features list` + 离线实测 |
| apply_patch | `apply_patch_freeform` 只是变体开关非总开关；真正关闭靠 catalog `apply_patch_tool_type: null`（源码 `spec_plan.rs` 以 is_some() 决定注册） | 源码引用、codex-router#78 |
| web_search | 顶层 `web_search = "disabled"` 直接移除；`[tools.web_search] allowed_domains` 限域；托管工具与沙箱网络独立 | 官方文档 |
| update_plan | `[tools.update_plan] enabled`；新版默认关、opt-in；CommercePilot 要可见拆解，**开启** | 社区实测（0.152.0 起默认关） |
| spawn_agent 等 | `features.multi_agent=false` + `multi_agent_v2=false` + `[agents] enabled=false`；catalog v2 协作工具需 `multi_agent_version: null` | 官方文档 + 实测 |
| 其他 | view_image、image_generation、apps、plugins、computer_use、browser_use、sleep_tool、goals、memories 均有 features 开关（本机 `features list` 实测：hooks/shell_tool/unified_exec 均 stable） | 本机实测 |

### 2.3 四层纵深（CommercePilot 落法）

1. **工具面剥离（主防线）**：专用 CODEX_HOME + pin 版本，启动带剥离集（shell_tool/unified_exec/multi_agent/view_image/apps/plugins/image_generation/computer_use/browser_use 全关、`web_search="disabled"`、`update_plan` 开），叠加自定义 catalog（`codex debug models --bundled` 导出后改：`apply_patch_tool_type:null, tool_mode:"direct", shell_type:"disabled", experimental_supported_tools:[], multi_agent_version:null, supports_search_tool:false`）。模型只剩 MCP 电商工具 + update_plan。
2. **沙箱兜底**：`sandbox: read-only`（本机 thread/start 实测返回 `{type:"readOnly", networkAccess:false}`），cwd 指向空 scratch 目录。
3. **审批兜底**：宿主对 `item/commandExecution/requestApproval`、`item/fileChange/requestApproval` 一律自动 decline（带超时——未答复的审批请求会无限阻塞 turn）。
4. **进程隔离**：app-server 跑容器/bwrap，仅 CODEX_HOME 可写，网络出口仅模型 provider + FastAPI MCP 服务；永不向前端转发 `command/exec`、`thread/shellCommand`（后者在沙箱外以完全权限运行）；`[shell_environment_policy]` 不继承环境变量防密钥泄漏。
5. **验收门**：上线前断言模型可见工具集恰好等于预期 MCP 清单（`codex debug prompt-input` 渲染 + 真实 turn 冒烟）；CI 对生成 schema 做 diff。

⚠️ **最大未验证项**：强制 `tool_mode:"direct"` 后线上后端是否接受（离线渲染为零工具，但内置模型多走内部 Responses Lite + code_mode_only）。必须在锁定版本 + 选定 provider（DeepSeek/百炼原生端点）上做真实 turn 冒烟；catalog 是启动时加载、非 per-thread，多租户不同工具集需多进程（与第 6 节进程池设计一致）。回退方案见 0.3 风险 1。

### 2.4 Sandbox × Approval 对 MCP 工具

- Sandbox：`read-only` / `workspace-write` / `danger-full-access`；app-server 侧另有 `externalSandbox`（自带隔离）与命名权限档案。
- Approval：`on-request` / `never` / `granular{sandbox_approval, rules, mcp_elicitations, request_permissions, skill_approval}`（旧 `untrusted` 已退役，本机 schema 实测枚举为 untrusted|on-request|never + granular，以锁定版本 schema 为准）。`never`+`read-only` 是无人值守组合。
- Server→Client 请求全集（本机 schema 实测）：`item/commandExecution/requestApproval`、`item/fileChange/requestApproval`、`item/permissions/requestApproval`、`item/tool/call`（dynamicTools 通道）、`item/tool/requestUserInput`、`mcpServer/elicitation/request`。**不存在 `item/mcpToolCall/requestApproval`**——MCP 工具审批由配置 `approval_mode` 决定放行/拦截，需人确认时经 elicitation 通道。
- MCP 逐工具配置（官方支持）：`enabled_tools` 白名单、`disabled_tools` 黑名单（后生效）、`default_tools_approval_mode ∈ auto|prompt|writes|approve`、`tools.<name>.approval_mode` 覆盖、`output_token_limit`。`approval_policy=never` 时需审批的 MCP 调用直接报错拦截，除非 readOnlyHint 或 `approve`。
- **落法**：只读分析工具标 readOnlyHint/approve 全自动；写工具（上架、改价、客服发送）`prompt`，FastAPI 把 elicitation 转产品内审批卡，超时自动 decline。

来源：官方配置文档 https://developers.openai.com/codex/local-config ；本机 schema/features/models 实测；工具剥离深度调研 https://git.outfoxxed.me/kosslan/bubble/research/04-openai-threads.md （0.164.0 源码+离线实测）。

---

## 3. MCP 挂靠与 hooks

### 3.1 Codex 作为 MCP client

`[mcp_servers.<name>]` 两种传输：STDIO（command/args/env/env_vars/cwd）与 Streamable HTTP（url/bearer_token_env_var/http_headers，支持 OAuth）。通用键：`startup_timeout_sec`（默认 10）、`tool_timeout_sec`（默认 60）、`enabled`、`required`（true 时初始化失败则启动失败）、`enabled_tools/disabled_tools`、`default_tools_approval_mode`、`tools.<tool>.approval_mode`。server 的 `instructions` 前 512 字符应自包含（写证据规则与限流）。CLI 等价：`codex mcp add`。

### 3.2 50 工具挂靠落法

- **拆 3–5 个 server**（选品/上架/客服/热点/复盘），不做单体 50 工具 server：工具过滤与审批是 server 粒度，拆分才有细粒度控制并控制上下文占用（50 工具 schema 全进模型上下文，需短描述+紧凑 Schema）。
- **Streamable HTTP 挂进现有 FastAPI**（复用 PG 连接池/缓存/鉴权/审计），stdio 仅本地开发兜底。
- `required=true` + 调大 `startup_timeout_sec`（Python 冷启动+连接池）；`tool_timeout_sec` 按工具调大（爬取/比价类 300–600s），工具主动发 progress 通知驱动前端进度。
- 同一 MCP server 可同时被 Qoder SDK 消费（Qoder SDK 支持配置 MCP servers），是拆 server 的额外收益。
- 备选 dynamicTools（experimental，`item/tool/call` 回调宿主进程）：省独立进程、宿主内拦截天然，但协议漂移、无协议级超时——只作 spike，不作生产主干。

### 3.3 Hooks：能拦截，但只是第二道

事件面（本机 schema 实测 `HookEventName`）：`preModelRequest/postModelRequest/preToolUse/permissionRequest/postToolUse/preCompact/postCompact/sessionStart/sessionEnd/userPromptSubmit/subagentStart/subagentStop/stop/interrupt`。PreToolUse 可 deny（`permissionDecision:"deny"` 或 exit 2）、改写输入（`updatedInput`）、注入上下文；PermissionRequest 可 allow/deny；PostToolUse 可 block 结果（不能撤销副作用）；Stop 可打回续跑（结论终检）。Handler 类型：command / mcp_tool（prompt/agent 只解析不执行）。

三条硬伤：① 官方明说 hooks 是 guardrail 不是 enforcement boundary，特殊工具路径可绕过，hosted 工具不走 hook；② non-managed hook 需人工 trust（按 hash），无头部署必须用 managed hooks（`requirements.toml` + `allow_managed_hooks_only=true`）或 `--dangerously-bypass-hook-trust`，否则「配了但没信任 = 静默不设防」（社区 0.154.0 实测）；③ PreToolUse 看不到本次调用的 token 消耗，预算闸做不了。

**硬门三层落法**：MCP server 内证据校验（source+data_time+content_hash）与 per-tool 配额熔断（主闸，不可绕过）→ PostToolUse 证据复检 + Stop 结论终检（managed 下发 + 负向实测）→ 宿主监听 `thread/tokenUsage/updated` + `turn/interrupt`（预算硬停）。现有 `mcp_tool_bridge.py` 的证据硬门与写工具 propose 逻辑可整体平移到 MCP server 内部复用。

来源：官方 MCP 文档 https://doc.jarvisuni.com/openai/codex/mcp ；官方 hooks 文档 https://doc.jarvisuni.com/openai/codex/hooks ；本机 schema 实测（HookEventName 枚举）。

---

## 4. 外部 Agent 挂靠

### 4.1 Codex subagents（原生多 agent）

Experimental，需显式开启（社区在 0.179.0 实测已默认开，口径漂移，以锁定版本实测为准）。`spawn_agent` 是模型驱动工具非宿主 API；角色 `[agents.<name>]` 仅 `description` + `config_file` 两字段，角色文件可覆盖 model/reasoning/sandbox/developer_instructions；**无 per-agent 工具白名单、不能单独配 MCP server**（继承父会话）。并发 `max_threads`（默认 6）、深度 `max_depth`（默认 1）。子 agent 审批 non-interactive，需新审批的动作直接失败抛回父流程。落法：子 agent 只做只读调研类试点（explorer），工具面隔离靠宿主拆 thread + 不同 enabled_tools 配置。

### 4.2 Claude Code 挂靠

- 官方 `claude mcp serve`：把 Claude Code 工具面借给别的客户端，非「整 agent 当子任务执行器」。
- 社区 `steipete/claude-code-mcp`（MIT，约 1.3k stars，**2026-05 已归档**）：单工具 one-shot 包装，默认跳过权限——借结构不借依赖。
- 推荐自建极薄 MCP 工具 `delegate_claude`：内部 spawn `claude -p --output-format json` 或 Claude Agent SDK，固定 permissionMode、cwd 沙箱、超时与结果截断（约百行量级）。

### 4.3 Codex 反向挂靠（核实：mcp-server 已下线）

`codex mcp-server` 2026-08-24 弃用、2026-09-05（v0.154.0）移除（openai/codex PR #42993，commit 531f383）。官方替代：app-server（自有协议，非 MCP drop-in）；Claude Code 场景官方替代是 `openai/codex-plugin-cc`（Apache-2.0，约 36k stars，插件挂靠非 MCP）。社区 MCP 桥（Aetheris-Platform/codex-mcp-app-server-bridge 等）均为小体量——CommercePilot 宿主直连 app-server，不需要这层桥。

### 4.4 Qoder 挂靠（关键：做外部 Agent，不做 provider）

- Qoder 无官方对外模型 API：官方只有入站 BYOK（Qoder 消费别人的 Responses/Chat 端点）与 Agent 级 Cloud Agents API（agents/sessions 资源，非 `/v1/responses`）；Service Account 的 `chat.completions` scope 说明内部有推理面，但官方文档未给出第三方直连的 base URL/schema，不可作生产依赖。
- 推荐形态：MCP 工具 `delegate_qoder` 内调 Qoder Agent SDK（Python `qoder-agent-sdk`，PAT 鉴权，生产迁 Service Account）；SDK 内有 token 级流式（text/thinking/input_json_delta）但只在 Qoder 循环内消费，Codex 侧看到 progress + 最终结果。代价：credits 计费（Pro $20/2000 credits，桌面 Agent 约 50 credits/请求量级）、双层 agent 延迟与费用双计——适合第二意见/专项子任务，不适合每轮主推理。同一工具 MCP server 同时配给 Qoder SDK，两个 agent 共享工具层、各自编排。
- 社区逆向网关（shuishuipingan/qoder2api-hub MIT 约 743 stars、caigee-cmd/cli2api）：逆向 COSY 签名把 Qoder 账号转 `/v1/responses`，自述风控与禁止商用转售——仅个人可选通道，故障自动切原生模型，不进核心链路可用性承诺。

来源：官方 multi-agent 文档；openai/codex commit 531f383；openai/codex-plugin-cc；Qoder 官方文档 docs.qoder.com（custom-models、cloud-agents、cli/sdk）。

---

## 5. 模型 provider 路线

### 5.1 原生 Responses 端点现状（2026 下半年已反转）

| 平台 | 原生端点 | 关键限制 |
|---|---|---|
| DeepSeek | `api.deepseek.com`（Chat+Responses 同址） | 仅 deepseek-flash/v4-pro；无状态；web_search 仅 v4-pro；custom 工具仅 apply_patch；官方提供 Codex 一键配置脚本 |
| 阿里百炼 | `{WorkspaceId}.cn-beijing.maas.aliyuncs.com/compatible-mode/v1/responses` | Qwen 系为主；Responses 最大输入约窗口 80% 超出自动截断不报错；百炼上的 DeepSeek 亦支持 |
| 火山方舟 | `ark.cn-beijing.volces.com/api/v3/responses` | model 填推理接入点 ID；内置 web_search/mcp 等 |
| Moonshot Kimi | `api.moonshot.ai/v1/responses` | 原生仅 K3/K3.1 Pro 系；服务端 web_search $0.005/次；官方 Codex 指南含目录 JSON |
| Z.ai GLM | `api.z.ai/api/v1`（国内 open.bigmodel.cn） | 三条路由勿混（Chat/Coding Plan/Responses）；曾订阅 Coding Plan 的账号可用性须按账号实测 |
| xAI Grok | `api.x.ai/v1/responses` | 有状态存 30 天；加密 reasoning |
| Ollama | 本地 `localhost:11434/v1/responses`（v0.13.3+） | 仅无状态；云端不支持 custom 工具回放 |
| Anthropic | **无原生 Responses** | 只能经翻译层，thinking 签名保真度打折 |
| Qoder | **无官方公开 Responses** | 见 4.4 |

### 5.2 LiteLLM 桥成熟度

核心 MIT（enterprise/ 目录商业许可），约 65k stars、周级发版（v1.114.2，2026-12-19），但 open issues 约 6.4k、2026 年内有 PyPI 供应链事件记录——锁 `-stable` + 契约回归。保真度：function calling 基本可靠；apply_patch freeform 桥 2026-07（PR #32258）才补齐，namespace/shell 等 Responses-only 工具类型被丢弃/告警；reasoning 是重灾区（DeepSeek V4 `reasoning_content` 必须回传否则 400、加密 reasoning id 改写致连续性丢失、流式 reasoning 缺失/重复均有实证 issue）；百炼经 LiteLLM 走 Responses 在 2026 年中仍未完成（issue #29780）。**结论：原生直连优先；统一网关需要时优先评估专为 Codex 做的 opencodex（lidge-jun/opencodex，MIT，约 19k stars，内置加密块边界恢复与 hosted 工具剥离），LiteLLM 作企业网关备选，二选一勿叠两层翻译。**

### 5.3 非 OpenAI 模型的五大硬限制

1. **加密 reasoning 跨 provider 不可移植**：`encrypted_content` 是 provider 作用域回放状态，中途换模型/provider 原样回放报 `invalid_encrypted_content`（可能藏在 HTTP 200 的 SSE `response.failed` 里）。落法：换模型 = 新会话，或路由边界剥离外来 opaque 状态（opencodex 已实现）。
2. **apply_patch 双重门控**：目录门控（未知模型 fallback metadata 不下发 apply_patch，须目录 JSON 声明 `apply_patch_tool_type:"freeform"`）+ 上游门控（不支持 custom 工具的上游 400，须置 null 抑制）+ 模型能力门控（补丁语法产出质量）。CommercePilot 已剥离 apply_patch，此限制主要影响「保留 code-mode」回退路线。
3. **/model picker 只列内置模型**：自定义 provider 模型须走顶层 `model=`、命名 profile、本地 `model_catalog_json`，或 0.159+ 的 `model_catalog_url` + `api_key_model_discovery`（LiteLLM v1.110+ 已实现）。自研前端走 `model/list` + 自有目录。
4. **remote compaction 只对 OpenAI 开放**：其余 provider 走本地摘要压缩（多一次模型调用、质量弱于 remote）；`model_auto_compact_token_limit` 须按真实窗口设（未知模型默认 272k 估算会误触发）。长链任务（经营复盘、热点日报）须实测本地压缩后结论质量。
5. **web_search 是 provider 托管工具**：多数自定义 provider 对声明它的请求直接 400，须 `web_search="disabled"`；带原生搜索的例外（DeepSeek v4-pro、Kimi、xAI、方舟、百炼部分模型）参数子集各异。热点日报落法：选带原生搜索的 provider 逐家验收，或以自有搜索 MCP 工具替代（推荐后者，与证据硬门一致）。

### 5.4 每 provider 验收清单（必过）

① function 工具多轮往返（含 DeepSeek reasoning_content 回传）；② 流式事件完整性（reasoning/text/参数增量）；③ 长会话本地 compaction 后结论可用；④ web_search 开/关两态；⑤ 结构化输出 json_schema 支持度（Qwen 部分档位仅 json_object）；⑥ 模型切换加密块剥离行为；⑦ 目录 context_window 真实值（防 272k 误判）；⑧ MCP 工具在该 provider 下的下发与调用成功率（50 工具回归集）。

来源：DeepSeek/百炼/方舟/Kimi/Z.ai 官方文档；BerriAI/litellm 仓库与 issue；opencodex 仓库；Codex 上下文压缩源码逆向（osolmaz Gist）。

---

## 6. 多用户服务化与后端薄桥接层

### 6.1 服务化共识

- 单进程多客户端 ≠ 多用户：app-server 的 unix socket/ws 多客户端共享同一 CODEX_HOME、同一账号、同一批会话，协议层无租户概念。ws 鉴权只有传输层（capability-token / signed-bearer-token），解决「谁能连」不解决「能看谁的 thread」。
- **社区共识：每用户一个 CODEX_HOME + 每用户一个 app-server 进程 + 懒启动 + 并发上限 + 空闲回收**。范本：seo-rii/codex-webui（MIT，多 profile 懒激活 + Rust gateway 做鉴权/WS 扇出/请求去重）；openmanager 决策文档（每 session 一进程、软上限 8、空闲 2 分钟回收，拒绝官方 daemon）。官方 daemon（本机实测 `codex app-server daemon` 存在，含 proxy/remote-control）面向个人多客户端共享，不作多租户基座。
- 存储：`$CODEX_HOME/sessions/YYYY/MM/DD/rollout-*.jsonl` 是唯一事实源（本机实测 thread/start 返回该路径）；`state_5.sqlite` 等是可重建索引缓存，schema 版本随版本变——**PG 存用户↔CODEX_HOME↔threadId 映射与业务数据，备份 sessions/ 而非 sqlite，不把 state_*.sqlite 当业务库读**，会话列表走 `thread/list` 或自建 rollout 索引。
- 资源量级（实测证据）：单进程空闲约 19–100 MB，首个 thread 约 +200 MB RSS，后续 thread +0–22 MB；每活跃用户进程预算 250–400 MB（含 MCP 子进程余量），16 GB 机器约 30–50 并发活跃用户进程。冷启动坑：initialize 对 state_5.sqlite 跑 quick_check，大库冷缓存单启约 2 s、并发 5–27 s——需启动串行化/预热/超时重试。

### 6.2 薄桥接层最小面（后端「保持一样」的边界）

| 桥接件 | Codex 原生（直接用） | 薄适配（我们写） |
|---|---|---|
| 进程池 | app-server stdio 进程本体、thread/resume/fork、rollout 落盘 | CodexSupervisor：每用户 CODEX_HOME 生成（config.toml 剥离集+catalog+MCP 段）、懒启动/上限/空闲回收/健康探针/版本 pin 与 canary 升级 |
| 事件落 PG | Item/Turn 通知流、tokenUsage、turn/diff/updated | 事件映射器：app-server 通知 → 既有 `agent_run_events`（run_id/seq/type/payload_json）落库 + SSE 扇出；未知 type 容错透传；断线重连以 thread/read + items/list 补齐 |
| 审批转发 | commandExecution/fileChange/permissions 的 ServerRequest、MCP approval_mode、elicitation | 审批桥：ServerRequest → 既有 agent_approvals 审批卡（artifact 版本哈希绑定保留）；command/fileChange 类默认 decline；MCP 写工具 prompt → 人工审批；超时 decline |
| MCP 工具挂靠 | MCP client（HTTP/stdio、enabled_tools、approval_mode） | 3–5 个 MCP server（FastAPI 内挂载）：工具实现复用现有 tools_robust 网关、证据硬门、结果压缩；progress 主动上报 |
| 模型网关 | model_providers 配置、model/list | provider profile 生成（DeepSeek/百炼/GLM/Kimi 目录 JSON）、可选 opencodex/LiteLLM 侧车、Qoder 委托通道隔离 |
| 护城河层（保留） | —（Codex 无此层） | 证据账本与硬门、预算缰绳（tokenUsage 监听+interrupt）、路线引擎（失败换源/换工具的宿主策略）、Critic 终检（Stop hook 打回 + 宿主裁决）、结论置信度分级——全部挂在 MCP server 与宿主层，不侵入 app-server |

进程治理纪律：pin 精确版本二进制（Docker 内固定，禁自动更新）；schema 入库 + CI 契约测试（录制 Item 事件流回放测映射层）；月度跟随 stable、单用户 canary 先行、保留上一版本可秒级回滚；传输只用 stdio，浏览器只连自建网关 WS（鉴权、租户路由、请求去重、背压）。

来源：官方 app-server 文档（ws 鉴权、daemon）；seo-rii/codex-webui（MIT）；openmanager 决策文档；本机实测（daemon 子命令、rollout 路径）。

---

## 7. 1:1 复刻清单

> 复刻对象：OpenAI Codex 桌面 app（主）/ IDE 扩展侧栏 / Web（cloud task 页）三端共用同一 app-server 协议与近似布局；CommercePilot（React+Vite+TS）以桌面 app 为准。
> 证据等级：【官方】= OpenAI 官方文档；【实测协议】= 开源项目对 app-server 的实测记录；【社区】= 公开评测/复刻项目描述；【未查到】= 无公开证据，不编造像素级细节。官方文档对视觉细节（字号、圆角、间距）几乎不公布，本节只写可验证的结构与交互，像素需以截图实测为准。
> 边界：复刻布局与交互模式、用开源组件实现，不复制闭源代码与品牌资产；CommercePilot 自有品牌名与电商业务区保留，以 Codex 的形态嵌入。

### 7.1 逐元素拆解

#### 7.1.1 整体布局

| 元素 | 官方形态 | 证据 | 数据驱动 |
|---|---|---|---|
| 三栏骨架 | 左：项目/thread 侧栏；中：对话区；右：可开关的多功能区（Files 文件树 / Review diff / Terminal 底部面板 / Browser / 任务侧栏 Summary）。顶部有约 46px 的标题栏（社区复刻按此还原，官方未公布像素） | 【官方】Features 页：diff pane、内置 terminal（Cmd+J）、in-app browser、task sidebar（plan/sources/artifacts/summary）；【社区】lezi-fun 称 "Codex Desktop-style 46px header" | 宿主 UI 状态；右栏内容分别由 `turn/diff/updated`、文件系统、PTY 驱动 |
| 底部面板 | 每 thread 一个 scoped terminal，右上图标或 Cmd+J 开关；Codex 可读 terminal 输出 | 【官方】 | 宿主 PTY（app-server 有 `command/exec` 类通知，但交互终端是宿主能力） |
| 任务侧栏（右） | 跟随运行中的 thread：plan、sources、生成物、任务摘要；可 steer、看文件 | 【官方】 | `turn/plan/updated` + item 流聚合 |

来源：https://doc.jarvisuni.com/openai/codex/app/features （官方文档镜像）、https://github.com/lezi-fun/codex-webui

#### 7.1.2 左侧边栏

| 元素 | 官方形态 | 证据 | 数据驱动 |
|---|---|---|---|
| 顶部入口 | New chat（新建会话）、Search（⌘G，社区指南记载）、Plugins、Automations、Skills | 【社区】Ultimate Guide 布局走查；【官方】"clicking Skills in the sidebar" | 宿主导航 |
| 分组方式 | **按项目（Project）分组 + Pinned（置顶）+ Chats（无项目会话）**，不是按时间分组。项目 = 一个代码目录；hover 项目出现新建 chat 按钮；Chats 是无项目 thread，落在 `~/.codex/threads` | 【官方】项目/Chats 定义；【社区】"Pinned items, Projects, and Chats" | `thread/list`（含 cwd/project 归属）+ 宿主 pin 状态 |
| Thread 项 | 标题（首问/自动命名）、运行中 spinner 指示、需关注（待审批/已完成未读）徽标；右键/菜单：重命名、置顶、归档、标记未读、side chat | 【社区】lezi-fun："spinner marks sessions that are actively working"；快捷键表含 Archive/Rename/Pin/Mark unread | `thread/status/changed`、`thread/started`、`thread/list`；标题由 app-server 生成 |
| 底部区 | Settings 入口在底部；账号身份（头像、显示名、套餐）+ 用量（5 小时/周额度余量，ChatGPT 账号） | 【社区】"Settings lives at the bottom"；lezi-fun 侧栏账号与额度条 | `account/read`、`account/rateLimits/updated`（【实测协议】每 turn 到达） |
| 搜索 | 侧栏 Search 入口（⌘G）；另有 Cmd+K 命令面板、Cmd+F 会话内查找、Cmd+P 搜项目文件 | 【社区】快捷键表 | `thread/list` + 宿主索引 |

**未查到**：thread 项时间戳的精确呈现（相对时间 vs 日期）无官方描述；社区复刻多用相对时间，复刻时需截图实测。

#### 7.1.3 主对话区

| 元素 | 官方形态 | 证据 | 数据驱动 |
|---|---|---|---|
| 用户消息 | 右侧/独立气泡形态（ChatGPT 式），含附件缩略图；可编辑重发、分支（fork） | 【社区】通用观察；协议侧 `userMessage` item | `item/started`（userMessage） |
| Assistant 消息 | 无气泡、全宽 Markdown 排版；GFM、代码块（语法高亮+复制）、KaTeX、链接；流式增量渲染 | 【社区】复刻项目均实现 Safe Markdown+GFM+KaTeX；【实测协议】`item/agentMessage/delta` 逐 token | `item/agentMessage/delta` → `item/completed`（权威终态） |
| 思考折叠区 | 默认折叠、弱化（dimmed）呈现；流式时展开/呼吸态，完成后收起为一行摘要；Codex 的 reasoning summary 以短标题/bullet 形式流式到达。**"Thought for Xs" 精确文案未在官方文档查到**——该文案见于社区复刻（Paperclip/Ditto 等明确写 "Thought for 12s" 并称模仿 Codex 风格），官方原文需截图实测 | 【实测协议】`item/reasoning/summaryTextDelta`（summaryIndex）、`summaryPartAdded`；【社区】"collapsed by default, streamed, visually de-emphasized"、"render it faint and collapsed" | `item/reasoning/summaryTextDelta` + `item/started/completed`（reasoning item 的 summary/content）；耗时由宿主计时（协议不给时长） |
| 工具调用卡（通用） | 内联在 turn 流中、逐卡折叠、带状态（running/done/failed）；展开看参数与输出；连续多卡可聚合 | 【社区】UX 研究："collapsed-by-default entries with per-call status" | `item/started`→delta→`item/completed`，item.type 区分 |
| commandExecution 卡 | 标题行 = 命令（等宽字体截断）；展开 = 实时 stdout/stderr 输出区；状态图标区分运行中/成功/失败（exit code） | 【实测协议】`item/commandExecution/outputDelta`（chunk 追加）；【社区】复刻均按此实现 | 同上；cwd、exitCode 在 completed item |
| mcpToolCall 卡 | 标题 = server/tool 名；展开 = 参数 JSON + 结果；含图片/文本结果渲染 | 【实测协议】item 类型含 mcpToolCall；seo-rii 支持 dynamic tool-call 响应与 image/text 输出 | `item/started/completed`（mcpToolCall）；MCP elicitation 走 ServerRequest |
| webSearch 卡 | 独立卡呈现查询与来源列表；本地任务默认开启（缓存结果），full access 时 live | 【官方】web search 说明；【社区】seo-rii 有 standalone web search 富卡 | webSearch item；sources 需宿主从 item 提取 |
| fileChange 卡 | 文件路径 + 增删行数汇总条；点击进 Review/diff 视图 | 【实测协议】fileChange completed 带 `changes:[{path,kind,diff}]`，kind=add/update/delete | fileChange item + `turn/diff/updated` |
| 计划清单（update_plan） | **不在消息流内逐条刷，而是以清单形态常驻**：官方桌面端在任务侧栏 surface plan（【官方】"surface the agent's plan"）；IDE/CLI 形态中清单悬浮于 composer 上方随执行打勾（社区普遍实现为 composer 上方悬浮清单）。桌面端确切位置（侧栏 vs composer 上方）公开证据指向**任务侧栏为主**，复刻时两处可并存（侧栏完整版 + composer 上方迷你版） | 【官方】task sidebar；【实测协议】`turn/plan/updated` {turnId, explanation?, plan:[{step,status:pending\|inProgress\|completed}]}；另有 `item/plan/delta`（plan mode 的方案文本流） | `turn/plan/updated` 直接驱动，无需宿主补数据 |
| 审批卡 | 内联卡片打断流程：命令审批显示命令+cwd+原因；文件变更审批显示 diff 预览+原因；按钮文案（社区实测）：**Allow once / Allow similar commands（或 Accept）/ 拒绝（Deny）**，官方文档原文为 "approve once" / "approve for this session" 两种作用域；Enter 批准、Esc 拒绝。权限审批（permissions）显示所请求的目录/网络范围 | 【官方】"approve once"/"approve for this session"；【社区】lezi-fun：Allow once / Allow similar commands / session-level；Solenta：Accept/Deny/Accept all | ServerRequest：`item/commandExecution/requestApproval`、`item/fileChange/requestApproval`、`item/permissions/requestApproval`。**注意陷阱**：文件变更审批请求本身不带 diff，diff 在先行到达的 fileChange `item/started` 里，须按 itemId 关联（【实测协议】） |
| Diff / Review 视图 | 右侧 Review pane：turn 级聚合 diff → 文件列表 → hunk 呈现；支持 inline 评论（给 Codex 处理）、stage/revert 整个文件或 chunk、commit/push/建 PR；Unified/Split 双视图（社区复刻实现） | 【官方】diff pane 说明；【社区】lezi-fun Unified/Split+Undo/Reapply | `turn/diff/updated`（整 turn unified diff 字符串）→ 宿主解析为文件/hunk；stage/revert 需宿主 git 操作 |
| 上下文压缩 | 有 `contextCompaction` item 类型，UI 以分隔/提示行呈现（精确文案未查到官方原文） | 【实测协议】item 类型含 contextCompaction | contextCompaction item；上下文用量环由 `thread/tokenUsage/updated`（含 modelContextWindow）驱动 |
| 错误呈现 | turn 失败以错误行/卡呈现 + 可重试；协议有 `warning` 通知与 error 通知（精确样式未查到官方规范） | 【实测协议】通知表含 warning | `turn/completed`（status=failed/interrupted）+ error 通知 |
| Turn 汇总 | turn 结束有完成态（耗时、文件变更汇总条：N files changed +增删行） | 【社区】复刻普遍实现 | `turn/completed` + `turn/diff/updated` 末帧聚合（宿主算行数） |

#### 7.1.4 Composer 输入区

| 元素 | 官方形态 | 证据 | 数据驱动 |
|---|---|---|---|
| 输入框 | 底部多行大圆角输入框（ChatGPT 式胶囊），Enter 发送、Shift/Ctrl+J 换行；设置可改"Cmd+Enter 才发送" | 【官方】Settings：require Cmd+Enter for multiline；【社区】"Multiline composer, Enter-to-send with explicit-newline escape" | 宿主 |
| 附件入口 | + 按钮 Attach files；拖拽图片进 composer（按住 Shift 拖入为上下文）；粘贴图片 | 【官方】"drag and drop images into the prompt composer… Hold Shift"；【社区】25MiB 上限（复刻自定，官方未公布） | `turn/start` input 列表（text/image/localImage 等 typed parts） |
| 模型选择器 | composer 右下（社区截图描述 "5.5 High at bottom right"）；菜单含模型列表 + reasoning effort（low→xhigh，按模型 `supportedReasoningEfforts`）；`/model` 命令打开同一选择器；Ctrl+Shift+M 快捷键 | 【社区】Artificial Ideas 指南；【实测协议】`model/list` 返回 supportedReasoningEfforts；effort 是 per-turn 参数 | `model/list` + `turn/start` 的 model/effort 覆盖 |
| 权限选择器 | composer 下方 permissions selector：Default permissions / Auto-review / Full access / Custom (config.toml)；新 thread 时还有模式选择 Local/Worktree/Cloud（仅新 thread composer 出现） | 【社区】Agent Wikis 引官方；【官方】Local/Worktree/Cloud | `turn/start` 的 sandboxPolicy/approvalPolicy 覆盖；`config/*` |
| 发送/停止 | 发送为圆形上箭头按钮；运行中变停止（interrupt）；语音输入：按住 Ctrl+M 说话转写 | 【官方】Ctrl+M voice | `turn/interrupt` |
| Steer / 队列 | 运行中再发消息：按 Settings 的 Follow-up behavior 二选一——steer 当前 run 或排队等下一 run；队列消息以卡片列在 composer 上方，可 Send now（steer）/编辑/取消。CLI 中 Tab 排队下一 turn | 【官方】Settings General 的 Follow-up behavior；【社区】队列卡 + Send now 实测（Orca issue） | `turn/steer`（带 expectedTurnId；注意 steer 不带 model/effort，改过设置的队列消息无法 steer 进当前 turn）；队列本身是宿主状态，协议无队列概念 |
| `/` 命令菜单 | 输入 `/` 弹出命令菜单（可过滤）：/new /fork /side /rename /archive /pin /chat /project /plan /goal /review /init /model /pet + 已启用 skills | 【社区】cheat sheet + Artificial Ideas（26.602 构建实测约十余个） | 宿主命令表；skills 列表来自 app-server |
| `$` 与 `@` | `$` 显式调用 skill（如 `$imagegen`）；`@` 提及 plugin/skill/目标（@Computer、@Browser、@AppName）；IDE 同步时 composer 出现 "IDE context" 开关（Auto context 跟踪编辑器文件） | 【官方】IDE context、$imagegen；【社区】三触发符表 | skills/plugins 列表（app-server）；IDE context 需宿主（VS Code 扩展）补数据 |

#### 7.1.5 设置页

官方 Settings（Cmd+,）分区（【官方】Settings 页 + 社区整理）：

| 分区 | 内容 |
|---|---|
| General | Enter 发送行为、Prevent sleep while running、Follow-up behavior（steer/queue）、文件打开方式、命令输出显示量 |
| Profile | 活动洞察、token 统计、头像/显示名 |
| Keyboard Shortcuts | 查看/改绑/重置，可按命令名或按键搜索 |
| Notifications | turn 完成通知时机、通知权限 |
| Appearance | 基础主题、accent/background/foreground 颜色、UI 与代码字体、可分享自定义主题、Pets |
| Agent configuration（审批/沙箱） | permissions 模式（Default/Auto-review/Full access/Custom）、config.toml 高级项 |
| MCP | 启用推荐 server / 新增 server、OAuth 流程；与 CLI/IDE 共享 config.toml |
| Browser | Browser 插件、Chrome 扩展、站点 allow/block list、Agent permissions |
| Computer Use | 桌面 app 访问审查（macOS 权限在系统设置撤销） |
| Personalization | personality（Friendly/Pragmatic/None，注：新版本可能退役）、个人 AGENTS.md、Memories 开关、上下文建议 |
| Git | 分支命名、force push、commit/PR 文案生成 prompt |
| Environments | 本地环境 setup 脚本、actions（顶部快捷按钮） |
| Archived threads | 已归档会话列表（日期+项目） |

来源：https://doc.jarvisuni.com/openai/codex/app/settings

#### 7.1.6 快捷键（官方公布+社区核对）

桌面 app（macOS，Windows 以 Ctrl 替换 Cmd）：

| 类别 | 快捷键 |
|---|---|
| 命令面板 | Cmd+K（或 Cmd+Shift+P） |
| 设置 | Cmd+, |
| 快捷键面板 | Cmd+/ |
| 新建 chat / 独立 chat | Cmd+N / Cmd+Option+O |
| 侧栏开关 / 底部面板 / 终端 | Cmd+B / Cmd+J / Ctrl+` |
| 打开项目文件夹 | Cmd+O |
| 搜索（侧栏）/ 会话内查找 / 搜文件 / 文件树 | ⌘G（社区记载）/ Cmd+F / Cmd+P / Cmd+Shift+E |
| Diff Review | Ctrl+Shift+G |
| 模型选择器 | Ctrl+Shift+M |
| 归档 / 重命名 / 置顶 / 标记未读 | Cmd+Shift+A / Cmd+Option+R / Cmd+Option+P / Cmd+Shift+U |
| Side chat / 跳到需关注的 chat | Cmd+Option+S / Cmd+Option+A |
| 前后导航 / 切换 chat | Cmd+[ ] / Ctrl+Tab |
| 审批：批准/拒绝 | Enter / Esc |
| 语音输入 | 按住 Ctrl+M |
| 清未读指示 | Shift+Esc |
| 字号增减/重置 | Cmd+Plus / Cmd+Minus / Cmd+0 |

来源：https://medium.com/@guoze8888/the-ultimate-codex-cheat-sheet-app-cli-commands-shortcuts-and-workflows-e46e98b53c3b 、https://zedginidze.com/codex-cheat-sheet/（两源交叉一致；官方 Settings→Keyboard Shortcuts 可改绑，以上为默认）

#### 7.1.7 流式、空状态、主题

| 元素 | 形态 | 证据 |
|---|---|---|
| 流式节奏 | 增量 delta 直接追加渲染（agentMessage 逐 token、reasoning summary 逐段、命令输出逐 chunk）；协议建议客户端批量/防抖 UI 刷新 | 【实测协议】"optimized for real-time UI updates… batch updates, debounce" |
| 自动滚动 | 跟随底部滚动；用户上滚后停止跟随并出现回到底部按钮（通用实现，官方未单独公布规范） | 【社区】assistant-ui Thread 同行为；Codex 侧未查到官方明文 |
| 空状态 | 新 thread 首页 = 居中 composer（"What should we work on" 类提问）+ 内置权限/模型/项目选择器；是否有建议卡片：官方文档未提及建议卡，社区指南只描述 composer 三件套。**建议卡片：未查到官方证据** | 【社区】"land on the home screen: a composer asking what you should work on, with a permission picker, model picker, and project selector" |
| 主题 | 深/浅双主题 + 可自定义 accent/背景/前景色与 UI/代码字体，可分享主题；基调为中性灰黑白（ChatGPT 系），代码等宽字体。精确色板官方未公布，社区复刻用 "Codex-style color tokens" 近似 | 【官方】Appearance 设置；【社区】lezi-fun 共享 token 深浅双表面 |

### 7.2 GitHub 复刻项目评估

数据为 2026-12-21 GitHub API 实查（stars/pushed/license）。

| 项目 | Stars/Forks | 许可证 | 最近提交 | 技术栈 | 还原度评估 |
|---|---|---|---|---|---|
| **0xcaff/codex-web** | 365 / 89 | **无许可证（API 返回 None）**⚠️ | 2026-12-18 | TypeScript，Electron shim 薄包装 | **还原度最高但不可借用**：它不是重写 UI，而是把官方 Codex Desktop 的前端塞进浏览器（thin wrapper + Electron shim），视觉即官方本体。无 LICENSE = 默认保留所有权利，且本质是分发官方闭源前端，**不适合集成**；可作视觉对照参考（截图比对），不可抄代码/资产 |
| **lezi-fun/codex-webui** | 61 / 14 | MIT ✅ | 2026-12-20 | Bun + 原生 JS（public/app.js） | **结构还原最用心的重写版**：真实 app-server 桥接；审批（Allow once/similar/session）、Unified/Split diff+Undo/Reapply、46px header、Bottom Panel/Summary/Task Side Panel 三件套、深浅 token、侧栏账号+额度、移动端。缺失：原生 Browser/Side task 明确标注不可用（诚实空态）；非 React，代码不可直接搬进 CommercePilot，但**布局规格与审批/diff 交互可作蓝本** |
| **seo-rii/codex-webui** | 14 / 3 | MIT ✅ | 2026-12-19 | SvelteKit + Rust gateway | **功能覆盖最全、视觉自称不 1:1**：README 明说 "does not copy them one-to-one"、"Claude-like multi-panel UI"；强项在断线重连、队列+steer、多账号 profile、Monaco diff、live plan、subagent 视图、长历史分页。适合借**队列/steer/长历史加载**的工程做法，不适合当视觉蓝本 |
| **xqcherry/Codex-WebUI** | 7 / 2 | MIT ✅ | 2026-12-19（2026-12-15 新建） | TypeScript，Linux 桌面式 | 新项目：desktop-style 界面、审批、diff、文件预览、只读 Git、CLI 会话续接。样本太新，成熟度未验证；可作次级参考 |
| friuns2/codexui（补充） | — | MIT（旧记载） | 仓库 2026-12-09 返回 404 | npm codexapp | **已消失**，排除 |
| openai/codex（官方，补充） | — | Apache-2.0 | 活跃 | Rust | 官方开源的是 CLI/TUI 与 app-server（codex-rs/app-server），**桌面 app 前端闭源**；TUI 的渲染逻辑（reasoning 折叠、审批文案）是官方口径的一手参考，可合法借鉴交互语义 |

**结论**：没有"MIT + React + 像素级 1:1"的现成项目可直接集成。正确借用方式：lezi-fun 作**布局与交互规格蓝本**（MIT，规格可学、代码栈不合），seo-rii 作**队列/steer/重连工程参考**，0xcaff 仅作**视觉对照**（不可借代码），UI 组件层用 assistant-ui（见 7.3）自建薄适配。

来源：https://github.com/lezi-fun/codex-webui 、https://github.com/seo-rii/codex-webui 、https://termdeck.io/blog/codex-web-alternatives-on-your-own-machine

### 7.3 assistant-ui 对应关系（前端逐元素实现来源）

assistant-ui（MIT，13,703 stars，2026-12-21 仍在提交）分两层：**primitives**（无样式行为层：Thread/Composer/Message/ThreadList/ChainOfThought/Error 等）+ **registry elements**（shadcn 式拷贝进项目的样式组件，120+ 个）。CommercePilot 是 React+Vite+TS，与其栈完全契合。

| Codex 元素 | assistant-ui 对应 | 达成度 | 说明 |
|---|---|---|---|
| 左侧栏 thread 列表 | `thread-list` element（New Thread 按钮、搜索、日期分组、归档/删除菜单）+ ThreadListPrimitive | **近 1:1，需改分组** | 默认按日期分组；Codex 按项目+Pinned+Chats 分组 → 需自研分组薄层（数据来自 thread/list 的 cwd） |
| 主对话滚动区 | `Thread` element（消息列表、自动滚动、回到底部、空状态） | **1:1 可达** | 自带 auto-scroll 与 scroll-to-bottom |
| 用户/assistant 消息 | MessagePrimitive + `markdown-text`（+ shiki 高亮） | **1:1 可达** | Markdown/代码块/复制按钮齐全 |
| 思考折叠区 | `Reasoning` element（连续 reasoning parts 折叠组，流式时默认展开、用户改后保持）+ ChainOfThoughtPrimitive（AccordionTrigger） | **1:1 可达** | 与 Codex"流式展开→完成收起"行为一致；"Thought for Xs"文案需宿主计时注入标题（薄层） |
| 工具调用卡 | `ToolFallback`（折叠卡：状态/参数/结果/**审批控件**）+ ToolGroup（连续工具聚合）+ 按工具名注册的 Tool UI | **1:1 可达** | commandExecution/mcpToolCall/webSearch 各注册一个具名 renderer；未知工具走 Fallback |
| 计划清单 | `elements-agent-plan`（清单+进度） | **组件现成，位置自研** | 组件是 props 驱动的独立元素；"悬浮 composer 上方/任务侧栏常驻"的挂载位置与 turn/plan/updated 的状态绑定需薄层 |
| 审批卡 | `elements-approval-card` + ToolFallback 内置审批（respondToApproval） | **骨架现成，细粒度自研** | Codex 的三档作用域（once/similar/session）、命令+cwd 展示、文件审批的 diff 预览+itemId 关联，需自研薄层扩展 |
| Diff 视图 | `elements-code-diff`（unified diff 着色）、`elements-reviewable-diff`（逐 hunk keep/discard） | **卡内 diff 1:1 可达；Review pane 自研** | 消息流内文件变更卡可用现成；右侧 Review pane 的文件树+stage/revert+评论是宿主功能，assistant-ui 不覆盖 |
| Composer | ComposerPrimitive（Input/Send/Cancel/Attachments/AddAttachment/Dropzone）+ Thread 内置 composer | **1:1 可达** | 附件、粘贴、拖拽、发送/停止齐全 |
| 模型选择器 | `model-selector`（可搜索、按 provider 分组、**含 reasoning effort 控件**） | **1:1 可达** | 与 Codex"模型+effort 同菜单"形态一致；数据源换成 model/list |
| Steer 队列 | QueueItemPrimitive（附件与队列 scope） | **部分** | 有队列原语；Codex 的队列卡（Send now/Edit/Cancel、steer 失败回退）需薄层 |
| 空状态/建议 | Thread 的 Welcome + SuggestionPrimitive | **可达** | Codex 官方空状态以居中 composer 为主，建议卡可按 CommercePilot 业务自加 |
| 错误呈现 | ErrorPrimitive + `elements-*-error` 类 | **可达** | |
| 上下文用量环 | `context-display` element | **可达** | 数据源 thread/tokenUsage/updated |
| 设置页 / MCP 配置 | `McpConfig` element（部分）；设置页整体无现成 | **自研** | 设置页分区结构按 7.1.5 自建，表单用 shadcn 即可 |
| `/` `$` `@` 菜单 | 无现成（composer 原语可扩展） | **自研薄层** | 需自研触发检测+菜单，命令表宿主维护 |
| 右侧多功能区（Files/Terminal/Browser） | 无 | **自研** | 与对话 UI 无关，CommercePilot 保留自有业务区即可 |
| 成果抽屉（电商特有） | 宿主 PG（artifacts/evidence） | **自研嵌入** | 以 Codex 右侧面板（任务侧栏/Review pane）形态嵌入，不破坏主区 1:1；thread 列表的业务标签（选品/客服/热点等域）由宿主 PG 映射注入侧栏分组 |

来源：https://www.assistant-ui.com/elements/thread 、https://www.assistant-ui.com/docs/concepts/context-api 、https://raw.githubusercontent.com/assistant-ui/skills/b0609e66baff7e19f21053d5492464dcc22ec9c3/assistant-ui/skills/elements/references/catalog.md

### 7.4 数据驱动总表（app-server 直接驱动 vs 宿主补数据）

**app-server 事件直接驱动**（协议实测，来源：https://github.com/forcewake/forge/blob/HEAD/docs/research/2026-09-21-codex-app-server.md 、https://github.com/robdel12/orbitdock/blob/HEAD/OrbitDockNative/docs/codex-app-server.md 、https://yadneshsalvi.com/blog/codex-concepts）：

| UI 元素 | 事件/方法 |
|---|---|
| 消息/工具/思考/文件卡的出现与终态 | `item/started`、`item/completed`（权威终态，delta 只做渐进 UI） |
| Assistant 流式文本 | `item/agentMessage/delta` |
| 思考流式摘要 | `item/reasoning/summaryTextDelta`（+summaryIndex）、`summaryPartAdded`、`textDelta` |
| 命令实时输出 | `item/commandExecution/outputDelta` |
| 计划清单 | `turn/plan/updated`（step+status 三态）；plan mode 文本 `item/plan/delta` |
| Turn diff 汇总/Review | `turn/diff/updated`（整 turn unified diff） |
| 审批卡 | ServerRequest：`item/commandExecution/requestApproval`、`item/fileChange/requestApproval`、`item/permissions/requestApproval`（另有 requestUserInput、MCP elicitation 等，未应答会永久阻塞 turn，必须全部应答） |
| 侧栏列表与状态 | `thread/list`、`thread/started`、`thread/status/changed` |
| 模型/effort 菜单 | `model/list`（supportedReasoningEfforts）；`turn/start` 可覆盖 model/effort/cwd/sandbox |
| 发送/停止/steer | `turn/start`、`turn/interrupt`、`turn/steer`（expectedTurnId） |
| 上下文环/额度 | `thread/tokenUsage/updated`（含 modelContextWindow）、`account/rateLimits/updated`、`account/read` |
| 上下文压缩提示 | contextCompaction item |

**需宿主后端补数据/自研状态**：

| UI 元素 | 宿主职责 |
|---|---|
| 侧栏按项目分组、Pinned、未读徽标持久化 | thread/list 只有平铺数据，分组与 pin 状态宿主维护（电商域标签同此注入） |
| "Thought for Xs" 耗时 | 协议不给时长，宿主按 item 生命周期计时 |
| 队列（steer 前的等待卡） | 协议无队列概念，宿主维护队列与 Send now 逻辑；steer 不带 model/effort 的约束要在宿主侧拦截提示 |
| 文件审批的 diff 关联 | 审批请求不带 diff，宿主按 itemId 关联先行 fileChange item |
| Diff 解析为文件/hunk、增删行数、stage/revert | turn/diff/updated 只给 diff 字符串，解析与 git 操作宿主做（可借 lezi-fun 的 unified-diff 解析思路，MIT） |
| 右侧 Files/Terminal/Browser、设置页、快捷键、主题 | 纯宿主 |
| 电商业务区（选品/客服/热点等） | CommercePilot 自有后端，与 Codex 协议无关——保留自有品牌与业务区，只复刻 Agent 工作台的布局与交互模式 |

### 7.5 后端逐能力对照

见 6.2 表（Codex 原生 / 薄适配 / 护城河层）。

### 7.6 复刻优先级

**P0（工作台骨架，assistant-ui 现成）**：三栏布局 → ThreadList（改项目分组）→ Thread+Composer → Reasoning 折叠 → ToolFallback+三类具名工具卡（command/mcp/webSearch）→ model-selector → 审批卡骨架 → agent-plan 挂 composer 上方。

**P1（Codex 标志性细节，薄层自研）**：审批三档作用域+diff 关联、turn diff 汇总条+Review pane（code-diff/reviewable-diff 打底）、steer 队列卡、"/ $ @" 三触发菜单、快捷键全表、任务侧栏（plan/sources/摘要）、上下文环。

**P2（宿主功能）**：设置页全分区、主题自定义、Files/Terminal、通知、归档管理。

**明确不做**：复制官方闭源前端代码与品牌资产（0xcaff 的 shim 路线不可用）；Codex 品牌名/logo 不用，保留 CommercePilot 自有品牌。

### 7.7 查不到 / 需截图实测的细节（如实标注）

1. "Thought for Xs" 是否为官方桌面端原文案——官方文档无此文案，仅社区复刻采用；需官方截图实测。
2. 像素级规格（侧栏宽度、气泡圆角、字号、色板 hex）——官方未公布，社区仅有 46px header 一项自述。
3. Thread 项时间戳呈现格式、空状态是否有建议卡片、上下文压缩提示的精确文案、错误卡的精确样式——无官方公开证据。
4. 计划清单在桌面端的确切位置——官方只确认任务侧栏 surface plan；composer 上方悬浮是 CLI/社区形态，桌面端需实测确认是否并存。
5. Web 端（Codex Cloud）界面与桌面端的差异细节——公开资料以桌面端为主，Web 端仅确认是 cloud task 形态，未逐项拆解。

**主要来源汇总**：官方 Features/Settings 页（https://doc.jarvisuni.com/openai/codex/app/features 、https://doc.jarvisuni.com/openai/codex/app/settings ）；app-server 协议实测（https://github.com/forcewake/forge/blob/HEAD/docs/research/2026-09-21-codex-app-server.md 、https://yadneshsalvi.com/blog/codex-concepts 、https://github.com/wojtekwoz/supasito/blob/HEAD/CODEX.md ）；桌面技术拆解（https://www.kitze.io/posts/codex-electron-app-technical-breakdown ）；复刻项目（https://github.com/lezi-fun/codex-webui 、https://github.com/seo-rii/codex-webui ）；assistant-ui（https://www.assistant-ui.com/elements/thread ）；快捷键/命令（https://medium.com/@guoze8888/the-ultimate-codex-cheat-sheet-app-cli-commands-shortcuts-and-workflows-e46e98b53c3b 、https://artificial-ideas.com/resources/codex-app-knowledge-work/ ）。

---

## 8. 迁移分期与验收口径

| 期 | 内容 | 验收口径 |
|---|---|---|
| P0 Spike（先行） | pin 版本 app-server + 剥离集 + 自定义 catalog + DeepSeek 原生端点 + 1 个 MCP server（选品域 5 工具）真实 turn | 模型可见工具集断言通过（无 shell/apply_patch）；三例真跑（选品/闲聊/客服）首内容 ≤2s、最大静默 ≤6s、reasoning delta >0、工具由模型选择留痕、写工具走审批；direct tool_mode 线上接受度结论落字 |
| P1 内核切换 | CodexSupervisor 进程池、事件落 PG 映射、审批桥、3–5 个 MCP server 全量挂靠、证据硬门/预算/Critic 平移到宿主层 | 24 任务复跑：终态 verified/partial、证据不足拒绝=0、故障注入终态必达；与 Harness 轮同口径对比不回退；真实 PG 全量测试绿 |
| P2 前端 1:1 | assistant-ui 基座 + Item→parts 映射 + 逐元素复刻（边栏/思考折叠/工具卡/计划/审批/diff/composer/设置/主题） | 逐元素对照表全勾；截图验收（用户实测体感）；流式/steer/审批/断线补齐全流程跑通 |
| P3 外部 Agent 挂靠 | delegate_qoder / delegate_claude MCP 工具、subagent 只读试点、模型多 profile（百炼/GLM/Kimi） | 委托子任务真跑留痕（credits 消耗入账）；每 provider 过 5.4 验收清单；模型切换新会话行为正确 |
| P4 服务化硬化 | 多用户进程治理、冷启动预热、备份（sessions/）、月度 canary 升级流程、契约测试入 CI | 并发压测（活跃进程上限/空闲回收/冷启 p90）；升级演练（canary→全量→回滚）跑通 |

回退：P0 不通过（direct 不被接受且回退方案安全验收不过）则停在 Harness 轮（已推送的 Qoder SDK 路线），Codex 内核降为并行试验线；P1 起每期保留旧 model_loop 开关可切回，事件流双写校验一致后才切默认。

## 9. 风险登记

| 风险 | 等级 | 对冲 |
|---|---|---|
| 工具面剥离线上接受度未验证 | 高 | P0 spike 先行；回退方案（read-only+全 decline+容器）预备 |
| 协议 experimental + 高频漂移 | 高 | pin 版本 + schema 入库 + CI 契约测试 + 月度 canary |
| Qoder credits 退出模型层（成本结构变化） | 中 | Qoder 委托通道保留 credits 用途；原生模型成本测算入 P0 报告待用户确认 |
| 非 OpenAI 本地 compaction 质量 | 中 | 长链任务实测；必要时宿主侧结论沉淀兜底 |
| 冷启动 quick_check 延迟风暴 | 中 | 启动串行化/预热/超时重试；进程预算 250–400MB/活跃用户 |
| ChatGPT 登录认证用于托管服务的条款限制 | 中 | 程序化场景走 API key 认证（官方推荐）；单商户自用不触发托管条款，对外托管前重评 |
| 社区复刻项目许可证/资产风险 | 低 | 只借 MIT 代码逻辑不借视觉资产；0xcaff 路线否决 |

## 10. 查不到 / 未核实项（明说）

- Codex 对单 MCP server 工具数量与 schema 总量的官方上限（文档无记载，需实测）。
- `item/mcpToolCall/progress` 在目标版本的确切触发条件（schema 有、官方文档清单未列）。
- 百炼 Responses 对 namespace 工具与 custom apply_patch 的支持细节（官方未明确，须实测）。
- Z.ai Coding Plan 账号的 Responses 可用性（随账号历史变化，以 sang 账号实测为准）。
- 0xcaff/codex-web、sjtrny/codex-web 根目录许可证（未见 LICENSE，商用借用前需向作者确认）。
- Codex 桌面端逐像素视觉细节（字号/间距/色值）：官方未公开设计规范，1:1 以布局结构与交互模式为准，像素级对齐靠截图对照迭代，不声称官方数值。

## 附：主要来源

- 官方：https://learn.chatgpt.com/docs/app-server ；https://developers.openai.com/codex/local-config ；https://github.com/openai/codex （Apache-2.0）；https://github.com/openai/codex-plugin-cc （Apache-2.0）；Qoder 官方文档 https://docs.qoder.com ；DeepSeek https://api-docs.deepseek.com/api/create-response/ ；百炼 https://help.aliyun.com/zh/model-studio/compatibility-with-openai-responses-api ；Kimi https://platform.kimi.ai/docs/api/responses
- 本机实测：codex-cli 0.164.0-alpha.9（generate-json-schema / features list / debug models / stdio 握手与 thread/start）
- 开源项目：assistant-ui/assistant-ui（MIT）、lezi-fun/codex-webui（MIT）、seo-rii/codex-webui（MIT）、lidge-jun/opencodex（MIT）、BerriAI/litellm（核心 MIT）、agentclientprotocol/codex-acp、shuishuipingan/qoder2api-hub（MIT，非官方路线）
- 本地代码对照：`backend/app/agents/mcp_tool_bridge.py`、`model_router.py`、`tools_registry.py`、`backend/app/agent_events.py`、`agent_run_store.py`
