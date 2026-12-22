# CommercePilot Codex 内核 P1 实施方案

> 版本：v1（2026-12-21） · 状态：**P1 已验收（2026-12-22）**——分期顺序已拍板并按 P1a→P1d 推进完成，**默认引擎已切 `codex`，旧 `model_loop` 保留为回退开关**；验收口径：24 任务复跑 24/24 verified、证据不足拒绝 = 0，CI #113 全量 1,946 passed / 18 skipped / 0 failed、覆盖率 81.61%（coverage-gate #38）；本地真实 PG 1,944/16/0。下文各期「默认仍 model_loop / 切默认条件 / 待拍板点」为实施期计划原文，保留作历史记录，现行口径以本状态行为准。
> 依据：研究定版 `docs/research-codex-kernel-2026-12-21.md`（第 6 节薄桥接层、第 8 节分期验收、第 9 节风险）+ P0 Spike 收官报告 `~/workspace/cp-codex-spike/P0-REPORT.md`（7/7 关，重点第 6/7 节与风险节）
> 模型路线（sang 2026-12-21 13:38 定版）：推理引擎 = **Qoder CLI 模型经 `delegate_qoder` 挂靠**（默认执行后端）；原生 Responses provider（百炼/Kimi/GLM/火山）预留 profile，direct 接受度未验、等 key、不阻塞。
> 铁律口径：Codex app-server 原样做内核、不 fork 不改源码；官方 MCP Python SDK（FastMCP）做工具层；assistant-ui primitives 做前端基座；自研只写薄桥接层。旧 model_loop（Harness 轮，已推送生产）保留开关可切回。

---

## 0. P0 实测结论 → P1 设计约束（先钉死三条）

P1 所有设计必须消化以下三条 P0 真跑实锤，缺一不可：

| # | 实测结论（P0 证据） | P1 落法（本文位置） |
|---|---|---|
| ① | **Codex 0.179 不转发 MCP progress**：`item/mcpToolCall/progress` 从未到达宿主，delegate 原始静默 = 委托时长 47–168s；宿主 3.5s 心跳合成事件后有效静默三例均 ≤3.60s。心跳是必需件，不是优化项。 | 宿主 3.5s 心跳设计（§1.6），PG 事件流 + SSE 同构；验收门「最大静默 ≤6s」以心跳后口径计（§2） |
| ② | **Qoder commentary 需宿主侧桥接**：Qoder 侧调工具前的意图摘要文本（选品 15 条、客服 11 条）经 MCP progress 发出但 Codex 不转发，P0 只落到 sink 时间线文件；前端思考区拿不到。sink 时间线结构已备。 | commentary 桥接：sink → PG 事件流新 type（§1.7），前端思考区双通道（Codex reasoning + Qoder commentary） |
| ③ | **工具结果解析须契约测试**：冒烟事故中 mock 路由器未解析 Codex 工具输出包装格式（`Wall time/Output:{"result":...}`），delegate 重复触发 4 轮多耗 15.3181 credits。格式已实测锁定，P1 桥接层任何解析 Codex 工具结果的代码必须有契约测试覆盖格式漂移。 | 工具结果契约测试（§1.8），入 CI；防循环护栏（每 turn delegate 次数上限 + 解析失败诚实收尾）平移进生产桥接层 |

另两条 P0 附带结论一并进方案：

- **委托工具目录与白名单对齐**：客服例 Qoder 试 `triage_ticket` / `query_connector_status` 被白名单拒绝后绕行多耗 turns。P1 按域拆 MCP server 补齐客服 triage，且委托提示词里的工具目录必须与白名单逐字对齐（§1.4）。
- **成本基线**：P0 三例 17.9892 credits（单委托 Agent，8 条证据）vs Harness 全循环同题 23.6983（36 条证据含 Critic/反思）。P1 护城河平移后成本预计回升，验收以同等深度复测为准，不拿 P0 低成本冒充（§4 成本对冲）。

---

## 1. 架构定版

### 1.1 组件图（文字版）

```
┌──────────────────────────── 浏览器（运营端 / 管理后台） ────────────────────────────┐
│  assistant-ui 基座 1:1 复刻工作台（P1d）                                            │
│  ThreadList(按域分组) · Thread · Composer · Reasoning折叠 · ToolCard · Plan清单     │
│  审批卡 · 成果抽屉(电商域) · 模型选择器(Qoder挂靠默认/Responses profile预留)         │
└──────────────┬───────────────────────────────────────────────────────────────────────┘
               │ SSE（事件流）+ REST（发问/审批/steer/interrupt）
┌──────────────▼──────────────────── FastAPI 宿主（既有） ─────────────────────────────┐
│  ┌─────────────────┐  ┌──────────────────┐  ┌──────────────────┐  ┌───────────────┐  │
│  │ CodexSupervisor │  │ 事件映射器        │  │ 审批桥            │  │ 宿主心跳       │  │
│  │ 每用户CODEX_HOME │  │ 通知→PG落库+SSE  │  │ elicitation→审批卡│  │ 3.5s合成事件  │  │
│  │ app-server进程池 │  │ 未知type容错/补齐 │  │ cmd/file默认decline│  │ +commentary桥 │  │
│  └────────┬────────┘  └────────┬─────────┘  └────────┬─────────┘  └───────┬───────┘  │
│           │ stdio JSON-RPC     │ agent_run_events    │ agent_approvals   │ sink→PG   │
│  ┌────────▼────────┐  ┌────────▼──────────────────────▼──────────────────▼───────┐  │
│  │ codex app-server │  │ 护城河宿主层：预算缰绳(tokenUsage监听+interrupt)           │  │
│  │ pin 0.179.0      │  │ 路线引擎(失败换源/换工具策略) · Critic终检裁决            │  │
│  │ (每用户一进程)    │  │ 置信度分级 · 证据账本(PG)                                │  │
│  └────────┬────────┘  └───────────────────────────────────────────────────────────┘  │
│           │ MCP Streamable HTTP（required=true）                                      │
│  ┌────────▼────────────────────────────────────────────────────────────────────────┐ │
│  │ MCP 按域 server（FastAPI 内挂载，复用 tools_registry / tools_robust 网关）        │ │
│  │ 选品 selection · 上架 listing · 客服 support · 热点 hotspots · 复盘 review      │ │
│  │ 外部 Agent delegate（delegate_qoder / delegate_claude 预留）                     │ │
│  │ 每 server 内：证据硬门(source+data_time+content_hash) · per-tool配额 · 结果压缩    │ │
│  └────────┬────────────────────────────────────────────────────────────────────────┘ │
│           │ delegate_qoder 内调                                                      │
│  ┌────────▼────────┐        ┌──────────────────────────────────────────────────┐    │
│  │ Qoder Agent SDK  │        │ 旧 model_loop（Harness轮，回退开关保留）              │    │
│  │ PAT登录·自身循环  │        │ 开关保留：双跑对比 / 一键切回（§2 各期回退）         │    │
│  └─────────────────┘        └──────────────────────────────────────────────────┘    │
└───────────────────────────────────────────────────────────────────────────────────────┘
```

数据流一句话：用户发问 → 宿主经 CodexSupervisor 向该用户的 app-server 发 `turn/start` → Codex 内核做 turn 编排（`update_plan` 拆解 → 调 MCP 工具 / `delegate_qoder`）→ Qoder 挂靠执行推理与工具取证（写动作走 propose+审批门，只落草稿）→ 全部 Item/Turn 通知经事件映射器落 `agent_run_events` 并 SSE 扇出 → 前端按 Item 渲染思考/工具卡/计划/审批卡。证据硬门在 MCP server 内执行，预算缰绳在宿主层监听 `thread/tokenUsage/updated` 硬停。

### 1.2 CodexSupervisor（进程池）

职责：app-server 进程的全部治理，浏览器与前端永远不直连 app-server，只连宿主网关。

- **每用户 CODEX_HOME 生成**：`{data_root}/codex-homes/{user_id}/`，启动前由宿主渲染：
  - `config.toml` 剥离集（P0 已验证，逐字沿用）：关 `shell_tool/unified_exec/multi_agent/multi_agent_v2/view_image/image_generation/apps/plugins/computer_use/browser_use/sleep_tool/goals/memories`，`web_search="disabled"`，`[agents] enabled=false`，`update_plan` 开，`sandbox_mode="read-only"`，`[shell_environment_policy] inherit="none"`（防密钥泄漏）；MCP 段按域指向 FastAPI 内挂载的 HTTP server（`required=true`）。
  - `catalog.json` 自定义模型目录：克隆 bundled 模板改 `shell_type:"disabled"`、`tool_mode:"direct"`、`apply_patch_tool_type:null`、`multi_agent_version:null`、`supports_search_tool:false`、`experimental_supported_tools:[]`（P0 关卡 2 断言 PASS 的同一份剥离口径）。
  - MCP server 段按该用户权限生成 `enabled_tools` 白名单与逐工具 `approval_mode`（读工具 `approve`/readOnlyHint，写工具 `prompt`）。
- **懒启动进程池**：首个 turn 请求才拉起该用户的 app-server（stdio 传输）；并发上限（全局进程数上限 + 每用户单进程）；空闲回收（建议空闲 10 分钟回收，可调）；健康探针（stdio JSON-RPC 心跳探活，探针失败 → 杀进程 → 下个请求冷启动，turn 标 interrupted 诚实终态，不静默挂死）。
- **版本 pin**：二进制精确 pin `0.179.0`（npm `@openai/codex@0.179.0` 精确安装或等价固定分发），禁自动更新；schema 入库（`schemas-0.179.0/`，P0 已生成 333 文件）；升级走月度 canary（§4）。
- **冷启动预热**：`initialize` 对 `state_5.sqlite` 跑 quick_check，并发冷启实测 5–27s 延迟风暴风险。落法：启动串行化（全局信号量限并发冷启数）+ 服务启动时预热 owner 用户进程 + 冷启超时重试；冷启期间前端显示「引擎启动中」状态卡（首内容 ≤2s 验收以热进程口径计，冷启单独标注，不冒充）。
- **隔离纵深**：cwd 指向空 scratch 目录；app-server 进程仅 CODEX_HOME 可写；网络出口仅模型 provider + FastAPI MCP 服务；永不向前端转发 `command/exec`、`thread/shellCommand`。容器/bwrap 隔离在 P1a 以「独立 CODEX_HOME + 环境不继承」起步（P0 已证工具面无 shell，容器是纵深），P1b 前评估是否上 bwrap（见 §5 缺口外的待评估项，不阻塞）。
- **映射持久化**：PG 存 user ↔ CODEX_HOME ↔ threadId ↔ run_id 映射；`sessions/` rollout 是 Codex 侧事实源，备份 sessions/ 而非 sqlite，不把 `state_*.sqlite` 当业务库读。

### 1.3 事件映射器（app-server 通知 → PG + SSE）

职责：把 app-server 的 Item/Turn 通知流翻译成既有事件体系，前端只认 PG 事件流，不感知 Codex 协议。

- **落库**：每条通知映射为 `agent_run_events` 一行（`run_id/seq/type/payload_json`），`seq` 由宿主单调分配（同一 run 内严格递增），`payload_json` 保留原始通知全量（便于回放与契约测试）+ 映射后的结构化字段（item_type、item_id、turn_id 等索引字段入 payload 或独立列，以现有表结构为准，不改表语义则优先 payload 内嵌）。
- **类型映射表**（以 0.179.0 生成 schema 为准，入库版）：

  | app-server 通知 | PG 事件 type（建议） | 前端用途 |
  |---|---|---|
  | `turn/started` | `turn_started` | 运行态 |
  | `turn/plan/updated` | `plan_updated` | 计划清单（step+status 三态） |
  | `item/started` / `item/completed` | `item_started` / `item_completed`（payload 带 item.type） | 工具卡/消息卡出现与终态 |
  | `item/agentMessage/delta` | `message_delta` | 流式结论 |
  | `item/reasoning/summaryTextDelta` / `summaryPartAdded` / `textDelta` | `reasoning_delta` | 思考折叠区 |
  | `item/plan/delta` | `plan_delta` | 计划文本流（兜底通道） |
  | `item/mcpToolCall/progress` | `tool_progress` | 若未来版本转发则自动受益；0.179 不转发（见 §1.6） |
  | `thread/tokenUsage/updated` | `token_usage` | 上下文环 + 预算缰绳监听点 |
  | `turn/diff/updated` | `turn_diff` | 电商场景一般为空；透传留痕 |
  | `turn/completed`（completed/interrupted/failed） | `turn_completed` | 终态 |
  | `error` / `warning` | `engine_error` / `engine_warning` | 友好中文文案 + 恢复动作（详情只进 console/日志） |
  | 宿主合成（§1.6/1.7） | `host_heartbeat` / `delegate_commentary` / `delegate_progress` | 心跳与 Qoder 思考桥接 |

- **未知 type 容错**：Item 变体随版本漂移（文档 13 种 → schema 20 种的先例）。映射器对未知通知 type 一律以 `unknown_passthrough` 落库透传（payload 全量保留），前端忽略未知 type 不崩溃；CI 契约测试对 schema diff 报警（§4），不靠运行时猜。
- **SSE 扇出**：落库后经既有事件总线（`agent_event_bus.py`）扇出到 SSE；前端以 `seq` 为游标增量拉取，断线重连带最后 `seq` 补齐。
- **断线补齐**：app-server 进程崩溃/重启后，宿主用 `thread/read` + items 列表与 PG 已落事件对账，缺口以 `gap_recovered` 事件标注补齐（来源=thread/read 快照）；对账失败则该 run 标 `interrupted` 诚实终态并给重试入口——终态必达，不允许 run 悬空（验收门「故障注入终态必达」）。
- **双写校验期**：P1a–P1c 期间新内核事件与旧 model_loop 事件双写同一 run（不同 engine 标记），对比一致后才切默认（§2 回退开关）。

### 1.4 审批桥（elicitation / ServerRequest → 既有审批卡）

职责：Codex 的一切「需要人点头」的通道，全部翻译成 CommercePilot 既有「AI 草稿 → 人工批准」审批体系；写动作绝不绕过审批直执行。

- **MCP 写工具审批（主通道）**：写工具（上架、改价、客服发送等）`approval_mode="prompt"` → Codex 发 `mcpServer/elicitation/request` → 审批桥生成既有审批卡（`agent_approvals`，artifact 版本哈希绑定保留：审批对象是草稿 artifact 的确切版本，批准后才执行该版本）→ 用户批准回 `{action:"accept"}`，拒绝回 `{action:"decline"}`，取消回 `{action:"cancel"}`。
- **delegate 审批**：`delegate_qoder` 本身 `approval_mode="prompt"`（P0 已验证 accept/decline 双路径）；委托内部写动作继续走既有 `propose_write` → 待批 artifact（`draft_awaiting_approval`），宿主 accept 只代表「允许委托执行」，不等于「批准草稿发布」——两级审批不混淆。
- **command/fileChange/permissions 默认 decline**：`item/commandExecution/requestApproval`、`item/fileChange/requestApproval`、`item/permissions/requestApproval` 一律自动 decline 并留痕（电商场景无合法文件写/命令执行；剥离集下本不应出现，出现即告警 + decline）。文件变更审批请求本身不带 diff 的协议陷阱因此不影响我们（永不批准，无需关联 diff）。
- **requestUserInput**：`item/tool/requestUserInput`（`message_user.request_user_input`）映射为既有选项卡语义（问题 + 选项 + Other 自由输入），与现验收线一致。
- **超时 decline**：所有 ServerRequest 必须应答（未应答会无限阻塞 turn）。审批卡超时（建议 10 分钟，可调）自动 decline，turn 以诚实文案收尾（「审批超时，未执行」），run 终态必达。
- **防重放**：审批决定以 (run_id, elicitation_id, artifact_version_hash) 幂等落库，重复点击/重连不重复执行。

### 1.5 MCP 按域拆 server

职责：50 个电商工具从「单体桥」拆为按域 server，细粒度审批与上下文控制；工具实现复用既有 `tools_registry` / `tools_robust` 网关，不重写业务逻辑。

| Server | 域 | 工具来源 | 审批口径 |
|---|---|---|---|
| `selection` | 选品决策 | `analyze_selection`、`calc_profit`、`search_hotspots`、`get_brand`、`list_data_sources` 等选品域工具 | 全读，readOnlyHint/approve |
| `listing` | 上架物料 | 文案/图片/上架类工具 | 读工具 approve；写工具（上架/改价）prompt |
| `support` | 客服处理 | **补 `triage_ticket` 进白名单**（P0 缺口）、`query_connector_status`、客服草稿类工具 | triage/查询 approve；发送类 prompt（草稿→批准→发送） |
| `hotspots` | 热点日报 | 热点抓取/比价/简报类工具 | 读 approve；发布类 prompt |
| `review` | 经营复盘 | 复盘/报表/归因类工具 | 读 approve |
| `delegate` | 外部 Agent | `delegate_qoder`（默认）；`delegate_claude` 预留位（P1 不实现，留接口） | prompt（两级审批，见 §1.4） |

- **传输**：Streamable HTTP 挂进现有 FastAPI（复用 PG 连接池/缓存/鉴权/审计），`required=true`，`startup_timeout_sec` 调大（Python 冷启动+连接池），`tool_timeout_sec` 按工具调（爬取/比价类 300–600s）。
- **证据硬门在 server 内执行（主闸，不可绕过）**：每条工具结果附 `provenance{source, data_time, content_hash}`；未连接/失败返回结构化 `needs_config`/错误态，不编造。现有 `mcp_tool_bridge.py` 的证据硬门与 propose 逻辑整体平移进各 server 共享层复用。
- **结果压缩与 schema 紧凑化**：50 工具 schema 全进模型上下文，工具描述短、Schema 紧凑；结果经既有压缩层截断/摘要后回模型，全量落 PG 证据账本。
- **委托工具目录与白名单对齐（P0 教训）**：`delegate_qoder` 的委托提示词中列出的工具目录必须与 delegate 实际白名单（`ModelToolBridge` 的 tool_filter）逐字一致，由同一份注册表生成，禁止手写两份。白名单拒绝后的行为写进委托提示词：「被拒后改用白名单内工具继续，不缩小已核实能力表述」（P0 闲聊例已验证此补丁有效）。
- **delegate 白名单按域扩充**：P0 只有选品 5 工具；P1 按任务域动态组装白名单（客服任务含 triage 等客服域只读工具 + 草稿类 propose 工具），白名单组装逻辑在 delegate server 内，目录生成与白名单同源。
- **单 server 工具上限**：官方未公布（§5 缺口），按域拆后单 server 工具数 ≤~12，风险已结构性规避；P1b 仍做一次全量下发实测留痕。

### 1.6 宿主 3.5s 心跳设计（必需件）

P0 实锤：Codex 0.179 不转发 MCP progress，delegate 长任务原始静默 = 委托时长（47–168s）。心跳是「最大静默 ≤6s」验收线的唯一保障。

- **触发条件**：run 处于 running 且距上一条 PG 事件 ≥3.5s（宿主侧定时器，每 run 独立计时；任何真实事件到达即重置计时）。
- **合成事件**：`host_heartbeat`，payload 含：当前阶段文案（如「委托执行中 · 已等待 42s」）、当前活跃工具名（若有）、已等待秒数、run_id/turn_id。心跳事件正常落 `agent_run_events` 并 SSE 扇出（与真实事件同构，前端无需特判通道）。
- **文案纪律**：心跳只报真实状态（等待时长、当前工具），不编造进度百分比；委托内部有 sink 时间线时，心跳文案可引用最近一条 commentary 摘要（与 §1.7 配合）。
- **停止条件**：turn 终态（completed/interrupted/failed/waiting_approval）到达即停；审批等待期改发 `waiting_approval` 状态事件（前端显示审批卡，不再需要心跳刷屏，但保留低频保活防 SSE 断连，间隔可放宽至 15s）。
- **验收口径**：最大静默 = 相邻两条 PG 事件时间差的最大值（含心跳），三例复跑 ≤6s（P0 心跳后实测 ≤3.60s，留 2.4s 余量）。

### 1.7 Qoder commentary 桥接（sink → PG 事件流）

P0 现状：Qoder 侧流式时间线经 MCP sink 落 `evidence/qoder-stream-<run_id>.jsonl`（结构已备：turn 序号、工具调用、commentary 文本、credits）。Codex 不转发 MCP progress，前端思考区拿不到这条流。P1 把 sink 升级为生产桥接：

- **通道**：delegate server 内的 Qoder runner 每产生一条流式事件（commentary 文本 / 工具调用开始 / 工具结果摘要 / turn 边界），即经宿主内部事件总线写入 PG（不经 Codex 协议通道——协议通道已被实锤不通）。
- **事件 type 设计**：

  | PG type | payload 关键字段 | 前端呈现 |
  |---|---|---|
  | `delegate_commentary` | text（意图摘要）、qoder_turn、ts | 思考折叠区（与 Codex reasoning 同区、来源标注「执行引擎」） |
  | `delegate_tool_started` | tool_name、args_summary、qoder_turn | 工具卡（委托内工具，嵌套呈现于 delegate 卡内） |
  | `delegate_tool_completed` | tool_name、evidence_refs[]、duration_ms | 工具卡终态 + 证据引用 |
  | `delegate_turn_boundary` | qoder_turn、credits_so_far | 进度分隔（低调） |
  | `delegate_completed` | total_credits、artifacts[]、evidence_refs[] | delegate 卡终态 |

- **时序**：commentary 事件与 Codex 事件共用同一 `seq` 序列（宿主统一分配），前端按 seq 渲染即得正确交错时序（路由 reasoning → delegate commentary → 工具卡 → 结论）。
- **降级**：commentary 捕获失败（P0 闲聊例曾有捕获缺口，后已修复）时至少落 `delegate_turn_boundary` 与工具事件，思考区以工具时间线兜底，不静默空白。
- **credits 入账**：`delegate_completed.total_credits` 逐 run 入 PG（成本账本），与 tokenUsage 分开记（Qoder credits 是真实成本，Codex 侧 tokenUsage 在 Qoder 路线下为路由层数值，不计真实成本，标注清楚）。

### 1.8 工具结果契约测试

P0 事故：工具输出包装格式 `Wall time/Output:{"result":...}` 未被解析 → delegate 重复触发 4 轮、多耗 15.3181 credits。P1 规则：

- **解析单点化**：桥接层所有「解析 Codex 工具结果」逻辑收敛到一个模块（建议 `codex_kernel/tool_result_parser.py`），禁止各处散写解析。
- **契约测试入 CI**：用 P0 证据中真实录制的工具输出样本（`evidence/qoder-*.jsonl` 的真实包装格式）建 fixture 集，覆盖：正常 result、error、空结果、超长结果、格式漂移样本（模拟未来版本改包装）。解析失败必须返回结构化错误并触发「诚实收尾」路径，**绝不静默重试 delegate**。
- **防循环护栏平移**：每 turn delegate 调用次数上限（建议 ≤3，可调）；解析失败 → turn 以 partial 结论收尾并标注缺口，不重发委托。护栏命中必须落事件留痕（`delegate_guardrail_tripped`）。
- **schema 契约测试**：CI 重新生成 0.179.0 schema 与入库版 diff，漂移即红（协议漂移第一道闸，§4）。

### 1.9 护城河迁移（逐件落点）

护城河层从「循环本体」降级为「缰绳与观察者」，挂在 Codex 留给宿主的三个拦截点（MCP server、hooks、approval ServerRequest）+ 宿主层。hooks 官方明说只是 guardrail 不是 enforcement，不作主闸。

| 护城河件 | 落点 | 说明 |
|---|---|---|
| 证据硬门（source+data_time+content_hash） | **MCP server 内（主闸）** | 每条工具结果强制 provenance 校验，缺字段的结果不回模型、标 `needs_config`/错误态；现有 `mcp_tool_bridge.py` 逻辑平移复用 |
| 证据账本 | 宿主层 PG（既有） | evidence_refs 与 content_hash 入账，结论引用必须可溯 |
| 预算缰绳 | **宿主层（主闸）** + MCP server 内 per-tool 配额 | 宿主监听 `thread/tokenUsage/updated`（token 预算）+ delegate credits 入账（Qoder 预算），超限 `turn/interrupt` 硬停并诚实收尾；server 内 per-tool 调用配额熔断 |
| 路线引擎（失败换源/换工具） | 宿主层策略 + 委托提示词 | 工具失败返回结构化错误（含可换源提示）给模型自行换路；宿主层对「同工具连续失败 N 次」做策略注入（steer 提示换源），不硬编码编排 |
| Critic 终检 | 宿主层裁决 + Stop hook 辅助 | turn 完成前宿主对结论做证据引用核查（引用不存在的 evidence_ref 即打回）；managed hooks 的 Stop 打回作辅助通道，宿主裁决为准 |
| 置信度分级（verified/partial） | 宿主层 | 终态分级逻辑平移：证据齐=verified，缺口明示=partial；**证据不足拒绝=0**（永不以「证据不足」死胡同收尾，缺口点名+补齐入口） |
| 缺证自愈（扩查/换源/缓存刷新/默认填充标注） | MCP server 内 + 路线引擎 | 工具层先自愈（宽查询、换源、Crawl4AI 抽取、缓存刷新），实在缺的用户侧项（key/执照/登录态）才出行动卡 |

### 1.10 模型选择器（Qoder 挂靠默认 + Responses profile 预留）

- **前端形态**：composer 模型选择器（assistant-ui `model-selector`，含 effort 控件）。选项分两类，语义必须标注清楚：
  - **执行后端（默认）**：「Qoder CLI（挂靠）」——任务级执行后端，路由到 `delegate_qoder` 通道；Qoder 自身模型循环完整保留。不是 Codex model provider（无官方 Responses 端点，事实不变）。
  - **Responses provider（预留）**：百炼/Kimi/GLM/火山 profile 位，key 未到位前显示「待接入」诚实空态，不可选中执行；key 到位后过 §5 解锁验收才启用。
- **切换语义**：换 provider = 新 thread（加密 reasoning 跨 provider 不可移植，禁止中途换模型回放）；同 provider 内换 effort 可 per-turn 覆盖。
- **路由层现状说明**：Qoder 路线下 Codex 的 Responses provider 位由宿主路由逻辑占位（意图路由 + `update_plan` 拆解 + delegate 调度），P0 已验证此形态真跑成立。P1 生产化时路由逻辑保持确定性薄层（不冒充模型推理，reasoning 文案明示委托关系）；Responses provider 接入后该位由真实模型接管，路由层退役。

---

## 2. 分期与验收门

总原则（沿研究第 8 节）：每期保留旧 model_loop 开关可切回；事件流双写校验一致后才切默认；验收全部量化，不以「看起来行」过关。

### 通用验收线（各期复用，逐期标注适用范围）

- **首内容 ≤2s**：发问到第一条可见内容事件（reasoning/plan/心跳任一）的时延（热进程口径；冷启单独标注）。
- **最大静默 ≤6s**：相邻 PG 事件最大间隔（含心跳），P0 实测基线 ≤3.60s。
- **24 任务复跑**：终态 verified/partial、证据不足拒绝=0（沿 Harness 轮同口径任务集）。
- **故障注入终态必达**：杀 app-server 进程、断 MCP server、审批超时、delegate 挂死（超时护栏）四类注入，run 必须到达诚实终态（completed/interrupted/failed/waiting_approval），无悬空 run。
- **真实 PG 全量绿**：全量测试在真实 PostgreSQL 上通过（沿既有口径，测试库独立端口，不占试用栈）。
- **工具集断言复跑 PASS**：模型可见工具集恰等于预期 MCP 清单，forbidden（shell/exec/apply_patch/web_search/spawn_agent）= ∅。

### P1a 内核桥接 + 事件落 PG

- **交付物**：CodexSupervisor（进程池/CODEX_HOME 生成/pin 0.179.0/健康探针/空闲回收）、事件映射器（通知→`agent_run_events`+SSE、未知 type 容错、断线补齐）、宿主 3.5s 心跳、commentary 桥接（sink→PG）、工具结果契约测试入 CI；选品域单 server（沿用 P0 的 5 工具 + delegate）先行打通全链路；新旧双跑开关（engine=codex|model_loop，per-run 可选）。
- **验收门**：① 三例真跑（选品/闲聊/客服）复跑：首内容 ≤2s、最大静默 ≤6s、思考双通道可见（reasoning + commentary）、终态与 P0 一致（waiting_approval/completed）；② 工具集断言复跑 PASS；③ 故障注入（杀进程/断 MCP）终态必达；④ 双写校验：同题双引擎事件流可对照、PG 事件 seq 单调无缺口；⑤ 真实 PG 全量绿；⑥ 契约测试（含 P0 事故 fixture）入 CI 且绿。
- **回退开关**：默认仍 model_loop；codex 引擎仅显式开关开启。任一验收门红 → 停在 model_loop，codex 线回炉，不影响生产。
- **工作量量级**：中（桥接层约 1.5–2.5k 行新代码量级 + 测试；P0 的 host.py 约 300 行骨架可作起点但生产化需重写治理部分）。

### P1b MCP 按域全量 + 审批桥

- **交付物**：6 个 MCP server 全量（选品/上架/客服/热点/复盘/delegate，50 工具全挂靠，客服 triage 入白名单、委托目录与白名单同源生成）；审批桥全量（elicitation→既有审批卡+artifact 版本哈希绑定、command/fileChange/permissions 默认 decline、requestUserInput→选项卡、超时 decline、防重放）；delegate 按域动态白名单；防循环护栏生产化。
- **验收门**：① 50 工具逐一冒烟（真实调用，0 失败或失败均为诚实结构化错误）；② 写工具审批全路径：批准执行确切 artifact 版本、拒绝不执行、超时 decline、重复点击不重复执行（四项各有测试）；③ 客服例复跑不再触发白名单拒绝绕行（triage 直达）；④ 工具集断言复跑 PASS（6 server 全量清单）；⑤ 故障注入新增审批超时与 delegate 挂死两类，终态必达；⑥ 真实 PG 全量绿。
- **回退开关**：MCP server 可逐个开关（单域回退到 model_loop 的同域工具路径）；审批桥故障 → 写工具全部降级为「只落草稿不执行」（安全侧回退），读路径不受影响。
- **工作量量级**：中大（工具迁移以复用为主，工作量在审批桥与逐工具冒烟/配额配置；50 工具冒烟是主要耗时项）。

### P1c 护城河平移 + 24 任务复跑

- **交付物**：证据硬门/证据账本/预算缰绳（tokenUsage+credits 双监听）/路线引擎/Critic 终检/置信度分级全部平移至 §1.9 落点；缺证自愈链（扩查/换源/缓存刷新/标注默认填充）在 MCP 层落地；成本账本（credits 逐 run 入账 + 预算上限配置）。
- **验收门**：① **24 任务复跑**：终态 verified/partial、证据不足拒绝=0、与 Harness 轮同口径对比不回退（证据条数/结论可用性逐项对照）；② 预算缰绳实测：超限 interrupt 硬停 + 诚实收尾（注入低预算跑通）；③ Critic 打回实测：构造引用不存在 evidence_ref 的结论被打回；④ 三例真跑复跑（首内容/静默/思考可见）不回退；⑤ 成本复测：同等证据深度下 credits 与 Harness 轮对照入账（不要求更低，要求可解释）；⑥ 真实 PG 全量绿。
- **回退开关**：护城河各件独立开关（预算/Critic/路线策略可单件切回 model_loop 同件实现）；24 任务任一硬门红 → 默认引擎不切换，继续双跑。
- **切默认条件**：P1c 全部门绿 + sang 实测 verdict 通过 → codex 引擎切为默认，model_loop 保留为可切回开关（至少保留一个大版本周期）。
- **工作量量级**：中（护城河逻辑以平移复用为主，工作量在 24 任务复跑与对照分析）。

### P1d 前端 1:1 集成

- **交付物**：assistant-ui 基座工作台（研究第 7 节复刻清单 P0+P1 元素）：三栏布局、ThreadList 按域分组（选品/客服/热点等业务标签由 PG 映射注入）、Thread+Composer、Reasoning 折叠（双通道：Codex reasoning + Qoder commentary）、工具卡（mcpToolCall 具名 renderer + delegate 嵌套卡）、计划清单（composer 上方 + 任务侧栏）、审批卡（三档作用域适配到既有审批语义）、模型选择器（Qoder 挂靠默认/Responses 预留）、成果抽屉（电商域，以任务侧栏形态嵌入）、steer 队列卡、上下文环、快捷键与主题（P2 元素按需）。
- **推进方式（硬规矩）**：**前端原型先行**——先出可交互原型（静态/半动态，用 P0 录制事件回放驱动），截图给 sang，**他的 verdict 通过后才集成进生产前端**（沿既有「新前端页面先给用户看、verdict 后集成/推送」规矩）。原型 verdict 前 P1d 不写生产集成代码。
- **验收门**：① 逐元素对照表全勾（研究 7.1 清单）；② 全流程跑通：发问→思考流→工具卡→审批→结论→成果抽屉，steer/interrupt/断线补齐（seq 游标重连）各有实测；③ 首内容/静默在前端体感复核（事件到达即渲染，无前端侧额外静默）；④ 截图验收 sang 通过；⑤ 前端构建产物无 localhost API 基址（沿试用栈硬规矩，dist grep 为空）。
- **回退开关**：新工作台以独立路由/开关上线，旧工作台保留；开关切回不丢 run 数据（PG 事件流同源）。
- **工作量量级**：大（四期中最大；assistant-ui primitives 省行为层，Item→parts 映射层与逐元素薄层是主要工作量）。

### 分期依赖关系

```
P1a ──► P1b ──► P1c ──► 切默认
  │                              ▲
  └──► P1d 原型（可并行，见 §6 待拍板）──► verdict ──► P1d 集成 ──┘（集成依赖 P1a 事件流稳定）
```

P1a 是地基（事件流形状定版后 P1d 映射层才能定型）；P1d 原型可用 P0 录制事件回放先行，不依赖 P1a 完成。

---

## 3. 文件边界与并行分工

四线划分，边界以「新目录隔离、旧文件只增不改语义」为原则：新内核代码全部进新目录，旧 model_loop 代码路径在切默认前零改动（只加开关分发点）。

### 3.1 后端桥接线（P1a 主线）

```
backend/app/codex_kernel/            # 新目录
  __init__.py
  supervisor.py                      # CodexSupervisor：CODEX_HOME生成/进程池/探针/回收/预热
  config_render.py                   # config.toml剥离集 + catalog.json 渲染（模板入库）
  rpc_client.py                      # stdio JSON-RPC 客户端（initialize/thread/turn/steer/interrupt）
  event_mapper.py                    # 通知→agent_run_events 映射 + 未知type容错 + 断线补齐对账
  heartbeat.py                       # 3.5s心跳合成 + 等待态保活
  commentary_bridge.py               # Qoder sink→PG事件（delegate_* type）
  tool_result_parser.py              # Codex工具结果解析单点（契约测试对象）
  approval_bridge.py                 # ServerRequest/elicitation→agent_approvals（P1b全量，P1a先骨架）
  engine_switch.py                   # engine=codex|model_loop 分发与双写标记
  schemas/                           # 0.179.0 生成schema入库（CI diff对象）
backend/app/codex_kernel_router.py   # 新路由：发问/steer/interrupt/审批决定（挂既有鉴权）
backend/tests/codex_kernel/          # 契约测试（工具结果fixture/schema diff/事件回放映射测试）
```

只读复用（不改）：`agent_run_store.py`、`agent_events.py`、`agent_event_bus.py`、`agent_approvals.py`（审批桥调用其既有接口）、`agent_supervisor.py`（既有监督逻辑参考，不混用）。

### 3.2 MCP 域 server 线（P1b 主线，可与 3.1 后半并行）

```
backend/app/mcp_servers/             # 新目录
  __init__.py
  base.py                            # FastMCP共享层：证据硬门/provenance/配额/结果压缩/错误结构
  selection_server.py                # 选品域（P1a先行此域）
  listing_server.py                  # 上架域
  support_server.py                  # 客服域（含triage_ticket）
  hotspots_server.py                 # 热点域
  review_server.py                   # 复盘域
  delegate_server.py                 # delegate_qoder（按域动态白名单+目录同源生成）
  registry.py                        # 工具注册表：白名单/审批模式/超时/配额 单一事实源
backend/tests/mcp_servers/           # 50工具冒烟 + 证据硬门负向测试
```

只读复用：`agents/tools_registry.py`、`tools_robust.py`、`agents/mcp_tool_bridge.py`（证据硬门逻辑平移进 base.py 后旧桥保留至切默认）、`agents/qoder_sdk_runner.py`（delegate 内调）。

### 3.3 护城河线（P1c 主线，可与 3.2 并行准备）

```
backend/app/codex_kernel/moat.py     # 预算缰绳(tokenUsage+credits监听/interrupt)、Critic终检裁决、置信度分级
backend/app/codex_kernel/route_policy.py  # 路线引擎策略（连续失败换源注入）
backend/app/codex_kernel/cost_ledger.py   # credits/token成本账本（PG入账+预算配置）
backend/tests/codex_kernel/test_moat.py   # 预算硬停/Critic打回/分级 负向测试
```

只读复用：`agents/critic.py`、`agents/guardrails.py`、既有证据账本表与 `agent_evidence_repair.py`（缺证自愈逻辑参考平移）。

### 3.4 前端线（P1d，原型先行）

```
frontend/src/codex-workbench/        # 新目录（原型期独立路由，不碰现工作台）
  item-to-parts.ts                   # PG事件→assistant-ui parts 映射（核心薄层）
  event-stream.ts                    # SSE消费 + seq游标重连补齐
  components/                        # ThreadList(域分组)/ToolCard/DelegateCard/PlanPanel/
                                     # ApprovalCard/ModelSelector/ArtifactDrawer/HeartbeatStatus
  replay-fixtures/                   # P0录制事件回放样本（原型驱动数据）
```

只读复用：`api.ts` 鉴权与请求层、既有审批卡业务逻辑（artifact 版本展示）、成果抽屉既有数据接口。原型 verdict 后再决定与现 `App.tsx` 工作台的合并方式。

### 3.5 并行与串行

| 项 | 关系 | 说明 |
|---|---|---|
| P1a 桥接线 | 串行地基 | 事件流形状（type 表 + seq 语义）定版是 P1d 映射层与 P1b 审批事件的前提 |
| P1b 五域 server | 可并行（域间） | base.py + registry.py 定版后，五域可分人并行；delegate_server 依赖 registry 的白名单口径 |
| P1b 审批桥 | 依赖 P1a 事件流 | 审批卡事件入 PG 后前端才能渲染；桥本体可与域 server 并行开发 |
| P1c 护城河 | 可并行准备 | 预算/Critic 逻辑平移可先行，接入点（tokenUsage 事件、turn 终态钩子）依赖 P1a |
| P1d 原型 | 可与 P1a 并行 | 用 P0 录制事件回放驱动，不等后端；但**集成**依赖 P1a 事件流稳定 + sang verdict |
| 切默认 | 串行收官 | P1c 全门绿 + sang 实测 verdict 后 |

---

## 4. 风险与对冲

| 风险 | 等级 | 对冲（落地动作） |
|---|---|---|
| **协议漂移**：app-server experimental、无数字协议版本、stable 约 2 天一版，Item 变体已实证漂移（13→20） | 高 | pin 0.179.0 精确版本、禁自动更新；schema 入库 + CI 重新生成 diff（漂移即红）；事件映射器未知 type 容错透传；工具结果契约测试（§1.8）；**月度 canary**：新 stable 先单用户 canary 跑三例+断言，绿后全量，保留上一版本二进制秒级回滚 |
| **进程治理**：每活跃用户 250–400MB（空闲 19–100MB + 首 thread 约 +200MB）；冷启动 quick_check 并发 5–27s 延迟风暴 | 中 | 懒启动 + 全局并发上限 + 空闲回收（10min）；冷启串行化信号量 + owner 预热 + 超时重试；进程 RSS 监控入既有健康面板；16GB 机器约 30–50 并发活跃进程的容量口径写入运维说明，单商户自用场景远低于上限 |
| **长任务静默**：Codex 不转发 MCP progress，原始静默=委托时长（47–168s 实锤） | 高（已对冲） | 宿主 3.5s 心跳为必需件（§1.6），验收门最大静默 ≤6s 逐期复跑；心跳文案只报真实等待状态；未来版本若转发 progress，心跳自动降频（真实事件重置计时，天然兼容） |
| **工具结果格式漂移**：包装格式变更可致重复委托烧 credits（P0 事故 15.32 credits） | 中 | 解析单点化 + 契约测试入 CI（真实样本 fixture）；解析失败诚实收尾绝不静默重试；每 turn delegate 次数上限护栏；canary 升级时契约测试先行 |
| **成本**：Qoder credits 按委托消耗，护城河平移后成本回升；双层 agent（路由层+委托层）费用双计 | 中 | credits 逐 run 入账（`delegate_completed` + 成本账本）；预算缰绳双监听点：Codex `thread/tokenUsage/updated`（token 口径）+ Qoder credits（真实成本口径），任一超限 interrupt 硬停；per-tool 配额熔断；P1c 同等深度成本复测入账后再切默认 |
| **direct 接受度**（Responses provider 侧）：Qoder 路线不依赖此项；provider 接入时若拒绝 direct | 中（不阻塞） | 解锁验收时实测（§5）；若拒绝，回退 code-mode + 四层纵深（read-only sandbox + 审批全 decline + 容器隔离）并重跑工具集断言，体验与安全重新验收后才启用该 provider |
| **审批阻塞**：未应答的 ServerRequest 无限阻塞 turn | 中 | 审批桥对一切 ServerRequest 必应答（默认 decline 兜底）；超时 decline；故障注入覆盖审批超时场景 |
| **前端像素级复刻落差**：官方未公开视觉规格，1:1 只能到布局/交互模式级 | 低 | 原型先行 + 截图迭代（§5）；逐元素对照表以结构与交互为准，不声称官方像素数值；sang verdict 为集成门 |

---

## 5. 诚实缺口清单

以下缺口如实标注，不冒充已验证；每项给解锁条件。

1. **原生 Responses provider 的 direct 接受度未验**。Codex 侧 direct 下发已证（P0 关卡 2，mock 全程接受）；provider 侧（百炼/Kimi/GLM/火山）是否接受 `tool_mode:"direct"` + 剥离集、reasoning summary 行为各家如何，未实测。**解锁条件**：任一 provider key 到位 → 同构配置跑三例真跑 + 研究 5.4 验收清单（工具多轮往返、流式完整性、compaction、web_search 两态、结构化输出、加密块剥离、context_window 真实值、MCP 工具下发成功率）全过后，该 provider 才进模型选择器可选项。Qoder 挂靠路线不依赖此项，P1 全程不阻塞。
2. **前端像素级规格未公开**。官方文档不公布字号/圆角/间距/色板；「Thought for Xs」文案、计划清单桌面端确切位置、thread 项时间戳格式等均无官方证据（研究 7.7）。落法：以布局结构与交互模式 1:1 为准，像素靠原型截图与 sang 对照迭代；不编造官方数值。
3. **MCP 单 server 工具上限未查到**。官方文档无单 server 工具数量/schema 总量上限记载。按域拆分后单 server ≤~12 工具已结构性规避；P1b 仍安排一次 6 server 全量下发实测留痕（工具集断言即覆盖），若发现上限问题再细拆。
4. **闲聊例 commentary 捕获缺口（已修复，留痕说明）**。P0 闲聊例运行时 sink 尚无 commentary 文本捕获，该例 Qoder 侧留痕只有 turn/工具时间线；捕获修复后选品（15 条）/客服（11 条）两例文本齐全。属证据捕获缺口非链路缺口；P1 的 commentary 桥接（§1.7）以修复后的 sink 为起点，降级兜底（工具时间线）保留。
5. **附带未验项**（不阻塞 P1 主线，逐项在对应期实测）：`turn/plan/updated` 在真实 provider 下的触发率（Qoder 路线下每例 1 次已实测，前端以 reasoning+plan 双通道兜底）；非 OpenAI provider 的本地 compaction 长链质量（Responses 接入时随 5.4 清单验）；容器/bwrap 隔离是否上（P1b 前评估，当前纵深已含剥离集+read-only+全 decline+环境不继承）。

---

## 6. 待 sang 拍板点（已拍板，历史记录）

1. **分期顺序确认**：P1a（桥接+事件落 PG）→ P1b（MCP 全量+审批桥）→ P1c（护城河+24 任务）→ P1d（前端集成），P1c 全门绿 + 你实测 verdict 后切默认引擎。是否按此顺序推进？（建议：是。事件流是地基，先定版再扩面。）
2. **前端原型 verdict**：P1d 先出原型（P0 事件回放驱动）给你截图验收，verdict 通过才集成。原型范围建议先做研究 7.6 的 P0 元素（骨架/思考折叠/工具卡/计划/审批骨架/模型选择器），P1 细节（审批三档/diff Review/steer 队列）第二轮。原型做到哪一档给你看，由你定。
3. **P1d 原型是否与 P1a 并行**：并行可省一期时间（原型不等后端，用回放数据）；代价是 P1a 事件流若微调，原型映射层要跟改一轮（改动面小，type 表已按 0.179 schema 定版）。建议并行。

其余已定版事项不再请示：Qoder 挂靠为默认执行后端（13:38 定版）、Responses profile 预留等 key、旧 model_loop 开关保留、pin 0.179.0。

---

## 附：验收门总表（逐期勾选）

| 验收项 | P1a | P1b | P1c | P1d |
|---|---|---|---|---|
| 首内容 ≤2s（热进程） | ✅ 三例 | ✅ 复跑 | ✅ 复跑 | ✅ 前端体感复核 |
| 最大静默 ≤6s（含心跳） | ✅ 三例 | ✅ | ✅ | ✅ |
| 工具集断言 PASS | ✅ 选品域 | ✅ 6 server 全量 | ✅ | — |
| 故障注入终态必达 | ✅ 杀进程/断 MCP | ✅ +审批超时/delegate 挂死 | ✅ +预算超限 | ✅ 断线重连补齐 |
| 审批全路径（批/拒/超时/防重放） | 骨架 | ✅ 全量 | ✅ | ✅ 卡片实测 |
| 24 任务 verified/partial、证据不足拒绝=0 | — | — | ✅ | — |
| 成本入账可解释 | credits 入账起步 | ✅ | ✅ 同等深度复测 | — |
| 真实 PG 全量绿 | ✅ | ✅ | ✅ | ✅（前端构建 grep 另计） |
| sang verdict | — | — | ✅ 切默认前实测 | ✅ 原型 verdict 后集成 |
