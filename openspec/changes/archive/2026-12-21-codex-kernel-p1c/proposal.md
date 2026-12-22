# Change: Codex 内核 P1c — 护城河平移 + 24 任务复跑

## Why

P1a/P1b/P1d 均已过门（2026-12-21）：内核桥接+事件落 PG、6 域 MCP
全量（50 工具）+审批桥全量、前端 1:1 真实联调完成；试用栈运行新
代码，默认引擎仍 model_loop。P1c 是切默认前的最后一关：把护城河
（证据硬门/证据账本/预算缰绳/路线引擎/Critic 终检/置信度分级/
缺证自愈/成本账本）按方案 §1.9 逐件落点平移到 Codex 内核宿主层与
MCP 层，并以 Harness 轮同口径 24 任务集复跑验证终态
verified/partial、证据不足拒绝=0、不回退。P1c 全门绿后停下交协调
线报 sang 验收，切默认不在本期执行范围。sang 2026-12-21 14:21 已
批准 P1a→P1d 全线。

## What Changes

- 预算缰绳（codex_kernel/moat.py）：双监听——宿主监听
  thread/tokenUsage/updated 的 token 口径（事件即时判定）+ delegate
  credits 入账的真实成本口径（delegate 工具门 + 宿主轮询
  credits_so_far），任一超限 turn/interrupt 硬停 + 诚实收尾
  （partial + 预算说明，stop_reason=budget_exceeded）；预算上限可
  配置（env > PG 配置 > 默认），逐 run 生效并入成本账本。
- Critic 终检裁决（moat.py）：turn 完成前宿主核查结论引用的
  evidence_ref（结论文本 [ev_id] 引用 + delegate evidence_refs +
  claims 引用）必须存在于证据账本；引用不存在即打回（critic_rejected
  事件留痕），打回后以纠正指令重做一轮（上限 1 次），重做仍不过
  或无法重做则降级（剔除无效引用、相关断言标推测、quality=partial）。
  复用 guardrails.validate_claims/check_draft；managed hooks Stop
  打回作辅助口径，宿主裁决为准（本期宿主裁决实现，hooks 通道未
  启用时不依赖）。
- 置信度分级（moat.py）：verified=证据齐（被引用证据 ≥3 且独立
  来源 ≥2、Critic 通过、无预算打断、结论非空），partial=缺口明示
  （逐项 gaps：缺什么/已尝试路线/补齐入口）；证据不足拒绝=0，
  永不以「证据不足」死胡同收尾（与 Harness 轮两档终态同口径）。
- 路线引擎策略（codex_kernel/route_policy.py）：同工具连续失败
  N 次（默认 2）→ 结构化换源/换工具提示注入工具结果（route_hint +
  fallback_tools），模型自行换路；route.attempted/route.switched
  事件留痕（与 Harness 路线事件同口径）；不硬编码编排。
- 成本账本（codex_kernel/cost_ledger.py）：逐 run 入 PG
  （delegate_completed.total_credits + tokenUsage 分项 + 证据条数 +
  预算配置与超限记录）；支持与 Harness 轮同题对照查询（按 run_id
  取 credits/证据条数，证据深度对齐口径比较）。
- 缺证自愈链在 MCP 层落地（mcp_servers/base.py 扩充）：工具层先
  自愈——瞬时失败重试、宽查询（agent_evidence_repair 查询扩展）、
  换源（gateway fallback_tools）、Crawl4AI 抽取兜底（目录内可用
  时）、缓存刷新重试、标注默认填充「默认·待确认」；实在缺的用户
  侧项（key/执照/登录态）才出行动卡（结构化 needs_config +
  action_card 行动指引，复用 agent_evidence_repair.build_action_required
  口径）。证据硬门保持 MCP 主闸（P1b 已落地，复验不回退）；自愈
  尝试逐项留痕（heal_attempts），自愈结果仍过硬门，needs_config
  永不冒充 ok 证据。
- fault-mcp 终态文案优化（P1b 遗留）：delegate 域关闭/委托不可用
  时终态从 failed+engine_error 优化为 partial 降级文案（诚实说明
  委托不可用 + 已尝试路线 + 行动卡），不编造结论。
- 路由层意图补齐（responses_router.classify_intent）：客服委托任务
  改为嵌入用户原问题（不再写死快递话术）；新增热点日报、经营复盘
  意图（委托任务含取证/草稿指令），使 24 任务五域均走取证委托而
  非能力问答兜底。确定性薄层口径不变，不冒充模型推理。
- listing 拆分评估：实测 listing 单 server 20 工具的 schema 总量、
  工具下发成功率（工具集断言 + 24 任务真跑），结论二选一：保持
  （给出实测依据）或拆 listing 子域（拆则同步 registry 与工具集
  断言）；评估结论入证据。
- 护城河各件独立开关（env：CP_CODEX_MOAT_BUDGET / _CRITIC /
  _ROUTE / _HEAL，默认开）：单件关闭时回退 P1b 同件行为
  （model_loop 同件实现不受影响）；旧 model_loop 零语义改动。
- 测试：backend/tests/codex_kernel/test_moat.py（预算硬停注入、
  Critic 打回构造用例、置信度分级、路线策略注入、成本账本入账、
  缺证自愈链、fault-mcp partial 分类）。

## Impact

- 后端：新增 codex_kernel/moat.py、route_policy.py、cost_ledger.py；
  supervisor.py 接入预算监听/Critic 裁决/分级收尾；event_mapper
  透传 token 分项；mcp_servers/base.py 自愈链、delegate_server
  预算工具门与 needs_config 结论字段；responses_router 意图补齐与
  delegate 不可用降级文案；codex_kernel_router 增成本/预算查询
  端点。旧 model_loop 零语义改动；默认引擎仍 model_loop；不推送。
- 验收：24 任务复跑（engine=codex）与 Harness 轮逐项对照；预算
  缰绳注入实测；Critic 打回实测；三例复跑；成本同等深度对照；
  六类故障注入复验；真实 PG 全量绿（15434）。证据落
  backend/evidence/codex-kernel-p1c/。
- 诚实缺口：原生 Responses provider direct 接受度未验（无百炼/
  Kimi/GLM/火山 key，不阻塞 P1c；解锁条件=任一 key 到位后同构
  配置跑三例+研究 5.4 清单）；不拿 P0 低成本冒充同等深度成本，
  成本对照以证据条数对齐口径逐项归因。
