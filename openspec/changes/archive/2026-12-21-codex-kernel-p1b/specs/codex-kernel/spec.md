# codex-kernel Specification Delta (P1b)

## ADDED Requirements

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
