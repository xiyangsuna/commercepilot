# Change: Codex 内核 P1b — MCP 按域全量 + 审批桥全量

## Why

P1a 六门全过（2026-12-21）：内核桥接、事件落 PG、心跳、commentary
桥接、契约测试、选品+delegate 两个 MCP server、engine 开关双写，
试用栈已部署（默认引擎仍 model_loop）。sang 2026-12-21 14:21 已批准
P1a→P1d 全线。P1b 把工具面从 P1a 的 5+1 扩到全量：50 工具
（catalog 49 + save_draft 桥内工具）按域挂靠六个 MCP server，
客服 triage 入白名单消除 P0 白名单拒绝绕行；审批桥从骨架扩全
（写工具批准执行确切 artifact 版本、拒绝不执行、超时 decline、
防重放、requestUserInput 选项卡、两级审批不混淆）。

## What Changes

- MCP 六 server 全量（backend/app/mcp_servers/）：selection（选品域
  全量）、listing（上架域，含 browser/freefall 执行通道）、support
  （客服域，含 triage_ticket、query_connector_status、客服草稿与
  发送类）、hotspots（热点域）、review（复盘域）、delegate
  （delegate_qoder 按域动态白名单）。registry.py 为单一事实源：
  域归属手写定版，读写属性/描述/超时自 catalog 规格派生，每工具
  登记 approval_mode（读=approve+readOnlyHint、写=prompt）、
  tool_timeout_sec（爬取/比价类 300–600s）、per-tool 配额。工具
  实现复用 tools_robust 网关，不重写业务逻辑。证据硬门在 base.py
  主闸执行（provenance{source,data_time,content_hash}，未连接/
  失败返回结构化 needs_config/错误态）。沿用 P1a JSON 响应+无状态
  模式，不回退 SSE。
- 委托目录与白名单同源：delegate 委托提示词工具目录由 registry 按
  任务域生成，与 ModelToolBridge tool_filter 逐字一致；白名单拒绝
  后行为写进委托提示词（改用白名单内工具继续、不缩小已核实能力
  表述）。delegate 按域动态组装白名单（客服任务含 triage 等客服域
  工具，写工具经 propose 门只落草稿）。
- 审批桥全量（codex_kernel/approval_bridge.py）：elicitation→既有
  审批卡+artifact 版本哈希绑定（批准执行确切版本，版本漂移拒绝
  执行）；command/fileChange/permissions 默认 decline 留痕；
  requestUserInput→既有选项卡语义（问题+选项+Other，推荐值自动
  填充续跑）；超时 decline（10 分钟）诚实收尾；防重放幂等
  （run_id+elicitation_id+artifact_version_hash）；delegate 两级
  审批不混淆（宿主 accept=允许委托执行，草稿发布仍需 artifact
  审批）。审批事件保持 approval_requested/approval_decided 命名。
  write_proposal 草稿批准后经网关执行确切工具与参数。
- 防循环护栏生产化确认：每 turn delegate ≤3、解析失败诚实收尾、
  guardrail 事件留痕（P1a 已有，复验）。
- 逐域开关：每 MCP server 独立开关（DB 配置），单域关闭时该域
  工具返回诚实 needs_config 且 delegate 白名单剔除该域工具，
  不影响其他域；审批桥故障时写工具降级为只落草稿不执行（安全
  侧回退），读路径不受影响。
- 工具集断言更新为 6 server 全量清单（forbidden=∅；forbidden
  口径排除已登记的域工具名）。
- 测试：backend/tests/mcp_servers/（50 工具冒烟、证据硬门负向、
  审批四路径：批准执行确切版本/拒绝不执行/超时 decline/重复
  点击不重复执行、白名单目录同源、逐域开关、桥故障降级）。

## Impact

- 后端：backend/app/mcp_servers/ 新增 listing/support/hotspots/
  review 四 server 并扩 selection/delegate；codex_kernel/
  approval_bridge.py、config_render.py、responses_router.py、
  engine_switch.py 扩展；codex_kernel_router.py 增逐域开关与
  桥故障注入端点。旧 model_loop 零语义改动；默认引擎仍
  model_loop；不推送。
- 诚实缺口：原生 Responses provider direct 接受度未验（等 key），
  本期不冒充；listing 单 server 20 工具超方案 ≤~12 建议值，以
  6 server 全量下发工具集断言实测留痕，若发现上限再细拆。
