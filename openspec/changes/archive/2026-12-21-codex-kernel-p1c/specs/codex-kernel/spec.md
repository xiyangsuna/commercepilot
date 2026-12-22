# codex-kernel Specification Delta (P1c)

## ADDED Requirements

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
同件实现；旧 model_loop SHALL 零语义改动，默认引擎 SHALL 仍
为 model_loop（切默认须 P1c 全门绿 + sang 实测 verdict）。

#### Scenario: 单件关闭不影响其余

- **WHEN** 关闭 Critic 开关后发起 codex run
- **THEN** 该 run 跳过 Critic 裁决按 P1b 分级收尾，预算缰绳与
  成本账本仍生效，model_loop run 行为不变
