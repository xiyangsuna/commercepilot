# codex-kernel Specification

## Purpose

以 Codex app-server 原样内核承载 CommercePilot 的 Agent 执行：
宿主薄桥接负责事件落 PG、MCP 按域工具挂靠、审批桥、预算/Critic
等护城河与前端工作台事件流；P1 验收后默认 engine=codex，
model_loop 保留为零语义改动的回退开关。

## Requirements

### Requirement: Codex 内核桥接与事件落 PG
系统 SHALL 以 Codex app-server 0.179.0（pin）为内核，经宿主桥接层
执行 engine=codex 的 run：每用户 CODEX_HOME 按 P0 剥离集渲染，
app-server 通知经事件映射器落 agent_run_events（seq 单调、未知 type
以 unknown_passthrough 透传、断线补齐标注 gap_recovered 或诚实
interrupted 终态），落库后经既有事件总线扇出 SSE。P1 已验收（2026-12-22），默认
引擎 SHALL 为 codex；显式 engine=model_loop、CP_DEFAULT_ENGINE=
model_loop 或 CP_CODEX_ENGINE_ENABLED=0 SHALL 回退旧路径。

#### Scenario: 三例真跑全链路
- **WHEN** 以 engine=codex 发起选品/闲聊/客服三例
- **THEN** 首内容（热进程）≤2s、最大静默（含心跳）≤6s、reasoning_delta
  与 delegate_commentary 双通道均落 PG，终态与 P0 一致（选品/客服
  waiting_approval、闲聊 completed），credits 逐例入账

#### Scenario: 故障注入终态必达
- **WHEN** 运行中杀 app-server 进程或断开 MCP server
- **THEN** run 到达诚实终态（interrupted/failed/waiting_approval），
  无悬空 run，断线补齐标注正确

### Requirement: 宿主心跳与 commentary 桥接
系统 SHALL 在 run running 且距上一事件 ≥3.5s 时合成 host_heartbeat
落 PG+SSE（文案只报真实等待状态），审批等待期降频 15s，终态停；
Qoder sink 流式事件 SHALL 以 delegate_commentary /
delegate_tool_started / delegate_tool_completed /
delegate_turn_boundary / delegate_completed 五个 type 与 Codex
事件共用 seq 序列落 PG。

#### Scenario: delegate 长任务静默受控
- **WHEN** delegate_qoder 执行超过 3.5s 无 Codex 事件
- **THEN** host_heartbeat 与 delegate_* 事件使相邻 PG 事件间隔 ≤6s

### Requirement: 工具结果契约与防循环护栏
桥接层解析 Codex 工具结果 SHALL 收敛于 tool_result_parser 单点，
契约测试以 P0 真实样本覆盖正常/error/空/超长/格式漂移；解析失败
SHALL 诚实收尾且绝不静默重试 delegate，每 turn delegate ≤3 次，
护栏命中落 delegate_guardrail_tripped 事件。

#### Scenario: 格式漂移诚实收尾
- **WHEN** 工具输出包装格式漂移导致解析失败
- **THEN** turn 以 partial 诚实收尾并标注缺口，不重发委托

### Requirement: 工具面剥离与审批骨架
模型可见工具集 SHALL 恰为预期 MCP 清单 + update_plan + 无害内置，
forbidden（shell/exec/apply_patch/web_search/spawn_agent）=∅；
elicitation SHALL 生成既有审批卡（artifact 版本哈希绑定），
command/fileChange/permissions SHALL 默认 decline 留痕，审批超时
SHALL decline，决定 SHALL 以 (run_id, elicitation_id,
artifact_version_hash) 幂等防重放。

#### Scenario: 工具集断言
- **WHEN** 路由层记录 Codex 请求体 tools 并断言
- **THEN** 工具集与预期清单一致且 forbidden 为空

### Requirement: MCP 按域六 server 全量挂靠

系统 SHALL 将 50 工具（catalog 49 + save_draft 桥内工具）按域挂靠
selection/listing/support/hotspots/review/delegate 六个 MCP server；
registry SHALL 为白名单/审批模式/超时/配额单一事实源，每工具登记
域、读写属性、approval_mode（读=approve+readOnlyHint、写=prompt）、
tool_timeout_sec（爬取/比价类 300–600s）与 per-tool 配额；工具实现
SHALL 复用 tools_robust 网关；证据硬门 SHALL 在 server 内执行
（provenance 三字段，未连接/失败返回结构化 needs_config/错误态）。

#### Scenario: 50 工具逐一冒烟

- **WHEN** 对 50 工具逐一真实直调冒烟
- **THEN** 0 失败或失败均为诚实结构化错误（needs_config/错误态带
  原因），清单逐项留痕

#### Scenario: 工具集断言全量

- **WHEN** 路由层记录 Codex 请求体 tools 并断言
- **THEN** 模型可见工具集恰为 6 server 全量清单 + update_plan +
  无害内置，forbidden=∅

### Requirement: 委托目录与白名单同源

delegate 委托提示词工具目录 SHALL 由 registry 按任务域生成，与
ModelToolBridge 实际 tool_filter 逐字一致；delegate SHALL 按任务域
动态组装白名单（客服任务含 triage_ticket 等客服域工具，写工具经
propose 门只落草稿）；白名单拒绝后行为 SHALL 写进委托提示词（改用
白名单内工具继续、不缩小已核实能力表述）。

#### Scenario: 客服例 triage 直达

- **WHEN** 以 engine=codex 跑客服例
- **THEN** triage_ticket 直达执行，事件流无白名单拒绝记录，终态
  waiting_approval，首内容 ≤2s、最大静默 ≤6s

### Requirement: 审批桥全量

elicitation SHALL 生成既有审批卡并绑定 artifact 版本哈希，批准
SHALL 执行确切版本（版本漂移拒绝执行）；拒绝 SHALL 不执行；超时
（10 分钟）SHALL decline 并诚实收尾；决定 SHALL 以
(run_id, elicitation_id, artifact_version_hash) 幂等防重放；
command/fileChange/permissions SHALL 默认 decline 留痕；
requestUserInput SHALL 映射既有选项卡语义（问题+选项+Other）；
delegate 宿主 accept SHALL 只代表允许委托执行，草稿发布仍需
artifact 审批（两级不混淆）。审批事件 SHALL 保持
approval_requested/approval_decided 命名。

#### Scenario: 写工具审批四路径

- **WHEN** 写工具审批分别走批准/拒绝/超时/重复点击四路径
- **THEN** 批准执行确切 artifact 版本、拒绝不执行、超时 decline
  诚实终态、重复点击不重复执行，四项各有测试通过

#### Scenario: 故障注入终态必达（P1b 新增两类）

- **WHEN** 注入审批超时或 delegate 挂死
- **THEN** run 到达诚实终态（超时 decline 收尾/delegate 超时护栏
  partial 收尾），无悬空 run

#### Scenario: 审批链全部拒绝终态必达（P1d 联调）

- **WHEN** 草稿审批被拒绝后重规划产生 elicitation 卡，该卡也被拒绝
- **THEN** run 到达诚实终态（completed-with-rejection），不卡
  running；interrupt 在无活跃 turn 时亦能把 run 推到终态；
  同用户并发 run 的通知按 threadId 路由不串话

#### Scenario: 审批等待保活

- **WHEN** run 处于审批等待（elicitation 或草稿审批）
- **THEN** host_heartbeat 以 10s 间隔保活且 payload 标注
  phase=approval_waiting，运行期最大静默仍 ≤6s，审批等待静默
  单独实测标注

### Requirement: 逐域开关与安全侧回退

每 MCP server SHALL 有独立开关（DB 配置）；单域关闭时该域工具
SHALL 返回诚实 needs_config 且 delegate 白名单剔除该域工具，其他
域不受影响；审批桥故障时写工具 SHALL 降级为只落草稿不执行，读
路径不受影响。

#### Scenario: 单域关闭隔离

- **WHEN** 关闭 support 域开关后调用客服工具与选品工具
- **THEN** 客服工具返回 needs_config 结构化错误，选品工具正常
  执行

### Requirement: 防循环护栏生产化

每 turn delegate 调用 SHALL ≤3 次；工具结果解析失败 SHALL 诚实
收尾且不静默重试；护栏命中 SHALL 落 delegate_guardrail_tripped
事件；delegate 挂死 SHALL 由超时护栏触发诚实终态。

#### Scenario: delegate 挂死护栏

- **WHEN** delegate 执行挂死超过墙钟上限
- **THEN** turn 以 partial 诚实收尾并标注缺口，护栏事件留痕

### Requirement: 预算缰绳双监听硬停

宿主 SHALL 双监听预算：Codex thread/tokenUsage/updated 的 token
口径（事件到达即时判定）与 delegate credits 入账的真实成本口径
（delegate 工具门按 credits_so_far 判定 + 宿主轮询兜底）；任一
超限 SHALL turn/interrupt 硬停并诚实收尾（终态 partial + 预算
说明，stop_reason=budget_exceeded），run 不悬空。预算上限 SHALL
可配置（env > PG 配置 > 默认），超限记录 SHALL 入成本账本。

#### Scenario: 低预算注入硬停

- **WHEN** 以低于单轮消耗的预算上限发起 codex run
- **THEN** 超限被检出后 turn 被 interrupt，run 到达 partial 终态
  并明示预算耗尽与已收集证据，不编造结论

### Requirement: Critic 终检裁决

turn 完成前宿主 SHALL 核查结论引用的 evidence_ref（结论文本引用、
delegate evidence_refs、claims 引用）存在于证据账本；引用不存在
SHALL 打回（critic_rejected 事件留痕），打回后以纠正指令重做
（上限 1 次），重做仍不过或无法重做 SHALL 降级（剔除无效引用、
无有效引用断言标推测、quality=partial）。宿主裁决为准，hooks
Stop 打回仅作辅助通道。

#### Scenario: 伪造引用被打回

- **WHEN** 结论引用了账本中不存在的 evidence_ref
- **THEN** Critic 打回并留痕，重做结论只引用账本内证据或降级为
  partial，无效引用不进入最终结论

### Requirement: 置信度分级两档终态

codex run 终态质量 SHALL 分级为 verified（被引用证据 ≥3 且独立
来源 ≥2、Critic 通过、无预算打断、结论非空）或 partial（缺口
逐项明示：缺什么、已尝试路线、补齐入口）；证据不足拒绝 SHALL
为 0，永不以「证据不足」死胡同收尾。

#### Scenario: 24 任务终态分布

- **WHEN** 以 engine=codex 复跑 Harness 轮同口径 24 任务集
- **THEN** 每任务终态为 verified 或 partial（或带同等质量分级的
  waiting_approval），证据不足拒绝=0，与 Harness 轮逐项对照
  不回退（回退项逐项说明原因与处置）

### Requirement: 路线引擎策略

同工具连续失败 SHALL 达阈值（默认 2 次）后注入结构化换源/换
工具提示（route_hint + fallback_tools）供模型自行换路，并以
route.attempted/route.switched 事件留痕；宿主 SHALL NOT 硬编码
工具编排顺序。

#### Scenario: 连续失败换源

- **WHEN** 同一工具连续失败 2 次
- **THEN** 工具结果含换源提示与备选工具，route.switched 事件落
  PG，模型可改用备选工具继续取证

### Requirement: 成本账本逐 run 入账

每 codex run SHALL 入 PG 成本账本：delegate total_credits、
tokenUsage 分项、证据条数、预算配置与超限记录；SHALL 支持与
Harness 轮同题对照查询（证据条数对齐口径下比较 credits，差异
逐项归因，不要求更低、要求可解释）。

#### Scenario: 24 任务成本对照

- **WHEN** 24 任务复跑完成
- **THEN** 每任务 credits/token/证据条数可查，与 Harness 轮同题
  对照表逐项归因（深度/轮次/护城河开销）

### Requirement: 缺证自愈链（MCP 层）

MCP 工具层 SHALL 在返回失败前先自愈：瞬时失败重试、宽查询
（查询扩展变体）、换源（fallback 工具）、Crawl4AI 抽取兜底
（目录可用时）、缓存刷新重试、标注默认填充「默认·待确认」；
用户侧缺口（key/执照/登录态）SHALL 返回结构化 needs_config +
行动卡（action_card 行动指引）。自愈尝试 SHALL 逐项留痕；证据
硬门 SHALL 保持主闸，自愈结果仍附 provenance，needs_config
永不冒充 ok 证据。

#### Scenario: 宽查询自愈成功

- **WHEN** 搜索类工具以原查询无结果/失败
- **THEN** 工具层以扩展查询或备选工具重试并返回带 provenance
  的结果，heal_attempts 记录尝试链

#### Scenario: 用户侧缺口出行动卡

- **WHEN** 工具因未配置 key/登录态不可用
- **THEN** 返回 needs_config + 行动卡（补什么、去哪补），不编造
  数据、不冒充证据

### Requirement: 委托不可用 partial 降级

delegate 域关闭或委托不可用时，run 终态 SHALL 为 partial 降级
（completed + result_quality=partial，文案诚实说明委托不可用、
已尝试路线与行动卡），SHALL NOT 以 failed+engine_error 收尾，
SHALL NOT 编造结论。

#### Scenario: fault-mcp 降级终态

- **WHEN** 停用 delegate server 后发起 codex run
- **THEN** run 到达 partial 终态并给出恢复委托通道的行动指引

### Requirement: 护城河独立开关

预算/Critic/路线策略/缺证自愈 SHALL 各有独立开关（env，默认
开）；单件关闭时该件回退 P1b 行为，不影响其他件与 model_loop
同件实现；旧 model_loop SHALL 零语义改动并保留为回退开关，
默认引擎 SHALL 为 codex（P1c 全门绿 + sang 验收已于 2026-12-22
完成）。

#### Scenario: 单件关闭不影响其余

- **WHEN** 关闭 Critic 开关后发起 codex run
- **THEN** 该 run 跳过 Critic 裁决按 P1b 分级收尾，预算缰绳与
  成本账本仍生效，model_loop run 行为不变

### Requirement: Codex thread 连续性（resume 优先 + 摘要注入）

同 CP 线程（task_id）的新一轮 Codex run SHALL 优先以
`thread/resume` 复用上一轮 codex_thread_id；resume 不可用
（无上一轮映射/进程重启后线程不存在/RPC 失败）SHALL 回退
`thread/start` 新建并诚实标注。因委托模型（Qoder）经
responses_router 只可见末条用户消息、Codex thread 历史不达委托
侧，turn_index>1 时 prompt SHALL 注入线程上下文段（thread 摘要
结论/关键数字/纠正 + 近 2 轮目标与结论摘录，截断控长，标注为
上下文非证据），使多轮追问可引用上轮结论。连续性方式
（resume/start、注入轮数）SHALL 落 memory.recalled 事件的
continuity 字段可查。意图分类 SHALL 只依据【本轮任务】段，
记忆/线程上下文段不得污染路由判定；委托任务 SHALL 含完整
prompt（记忆与上轮上下文对委托模型可见）。

#### Scenario: 多轮追问引用上轮

- **WHEN** 同线程第二轮追问「那按上轮结论，毛利大概多少」
- **THEN** 本轮 prompt 含上轮结论摘录（及 resume 尝试记录），
  回答引用上轮数字而非失忆重开或编造

#### Scenario: resume 失败回退

- **WHEN** 上一轮 codex_thread_id 已失效（进程/rollout 不存在）
- **THEN** 回退新建 thread，continuity 标注 resume_failed 并带
  原因，线程上下文注入仍保证追问连续性，任务不中断
