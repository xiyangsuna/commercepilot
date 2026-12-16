# Codex 式工作台 × Freefall 深度集成说明（2026-12-16 深度轮）

借用决策总表见 docs/borrow-list.md「Freefall 集成借用决策」。
研读对象 walidboulanouar/freefall（MIT，GitHub 连接器只读研读；
未运行其安装脚本/二进制，未整仓 vendoring，未复制源码）。
本文是深度集成的落点与契约：Freefall 机制 → CommercePilot
落点 → 实现状态，以及四项重点落地的接口口径。

## Freefall 集成映射表

| Freefall 机制 | CommercePilot 落点 | 状态 |
|---|---|---|
| Provider 抽象（`vendor:model`、薄 HTTP 适配、流式 delta、StreamTiming 分 transport/inference） | `agents/llm_client.py` + `config.llm_config()` provider 链（LiteLLM 网关）；`agent_supervisor.emit_llm_stream` 流式落 `message.delta` 并记 `first_token_latency_ms` | 已落地（既有体系承接） |
| Planner 流式逐行命令 + dispatch 队列并发 assess（边写边执行） | LLM 结构化计划（Plan JSON）流式取文本→服务端授权校验→按拓扑执行；工具经 `tools_robust` 网关串行执行 | 部分：流式事件已落地；逐行即时执行未落地——商家运营须计划先过授权/预算校验，不能边写边写业务数据 |
| Decider 类型化有界问题（predicate 概率 / choice 选项 / score 分级，`decide/base.py` Question/Answer） | `agent_supervisor._decider_question/decide/_validate_decider_answers`：三类问题同构，答集完整性/类型/越界校验 | 已落地 |
| 五个标准问题（addressed_to_agent/target/step_done/risk/needs_replan） | 映射为 `tool_route`（choice，≈target）、`risk`（score）、`step_done`（predicate）、`approval_safe`（predicate）；addressed_to_agent 无语音场景不映射；needs_replan 启发式已备（默认低概率）但未自动触发重规划（重规划由 steer/补充信息驱动） | 部分（4/5 落地，needs_replan 未接自动触发） |
| Decider 后端注册表（OpenAI Decisions / structured / Jev / Nemotron / local / fake） | structured JSON 路径（decider 角色模型，任意 provider）+ 本地启发式 + 测试 fake client（`DECIDER_CLIENT_OVERRIDE`） | 部分：Decisions API/Jev/Nemotron 未落地（无对应服务/key；structured 路径已覆盖任意 OpenAI 兼容 provider，接入新后端只需换 decider 模型配置） |
| 本地启发式 decider（多语言风险词表、词重叠 choice、保守取向、零网络） | `_heuristic_answers`：中英风险词表、中文二元组+英文词重叠、必需证据工具加权、平局保序 | 已落地（词表按商家场景收敛为中英，未照搬其十余语言全表） |
| MalformedDecision 失败关闭（回复不可用→问人，不回退启发式冒充） | `_DeciderMalformed`：风险分级按高处理、审批分诊转人工、工具路由回退确定性顺序，事件标 `malformed` | 已落地 |
| 安全门顺序（硬拒绝规则→必确认规则→decider risk（超时回退启发式）→目标名地板 floor→fast path） | `tools_robust` 网关（schema/权限域/预算/审批/幂等）+ `decider_risk_grade` 地板（目标/参数风险词、站外发送）+ `decider_approval_triage`（fast_deny/fast_track/fast_allow/needs_human） | 已落地（形态映射）；fast path 差异见下 |
| Fast path（普通文本字段免 decider 直接放行） | `fast_track`（低风险标注+预览，人工一键确认）默认；`fast_allow`（免人工执行）仅站内可逆草稿且商家 opt-in（`CP_DECIDER_FAST_ALLOW=1` 或 run 级 `decider_fast_allow`） | 部分：Freefall 默认放行；本项目写动作审批红线更严，免人工须商家显式开启 |
| 风险阈值 0.6 / decider 超时 2.5s（Config） | `DECIDER_RISK_HIGH_THRESHOLD=0.6`、`DECIDER_RISK_MED_THRESHOLD=0.3`、`DECIDER_TIMEOUT_S=2.5`（迟到答案丢弃走启发式） | 已落地 |
| dry-run 默认安全门（dry_run=True，--live 才真执行，confirm 在 dry-run 报 would-ask） | run 级 `dry_run` + 全局 `CP_DRY_RUN`；所有 commit 写动作先产 `dry_run_preview`（将执行什么+预期效果+影响范围+回滚方式），批准后执行；dry-run 零副作用有测试覆盖浏览器与非浏览器 commit | 已落地（深化） |
| 帧环（Frame seq、变化门、heartbeat、wait_change_after 确认效果） | 浏览器帧环：每会话单调 `frame_seq` + sha256 哈希链（`prev_sha256`），动作前后帧 + loop 再观察帧；帧引用随 `tool.progress`/`tool.completed` 事件流出 | 部分：按需截图帧已落地；连续屏幕流/变化门未落地（Playwright 商家后台按需取帧足够，4fps 屏幕流无场景） |
| Brain loop（取最新帧→流式规划→逐行过门执行→等屏幕反应→下一轮；step_done/early_done/needs_replan） | `browser.loop`（观察 snapshot→签名校验决策→动作→再观察确认）；LoopEngine 步末 `step_done` decider 判定（咨询性，证据门仍以确定性反思为准） | 已落地（浏览器与循环两处）；early_done 提前结束未落地（反思门已覆盖充分性判定） |
| KillSwitch（Esc 两次全停、触碰鼠标键盘暂停） | `browser_tools` interrupt 注册表 + run 取消令牌回调联动（取消即中断浏览器会话）+ 写动作前复检 + 迟到结果丢弃（commit 记 unknown） | 已落地（Web 无 Esc 硬件事件，映射为停止/cancel 控制面） |
| MCP server（FastMCP；observe/run_task/act/decide/stop/set_mode，同一安全门） | `connectors/mcp_server.py` stdio JSON-RPC（initialize/tools/list/tools/call/ping）；read/draft 直执行，commit 落待审批后经审批引擎执行；observe≈browser.snapshot/loop 帧，act≈tools/call，stop≈run cancel 控制面 | 部分：`decide` 未单独暴露为 MCP 工具（内部判断不对外开放，避免外部调用滥用模型额度）；set_mode 无对应概念（dry-run 由 run 标志控制） |
| 六时钟遥测（observation/transport/inference/dispatch/app_response/feedback 落 JSONL） | decider `latency_ms`、工具 `duration_ms`、LLM `first_token_latency_ms`、帧 `captured_at` | 部分：无独立六时钟表；app_response/feedback 以帧时间戳近似，未做逐动作时钟分解 |
| 即时命令（无模型毫秒级语法命令） | 规则计划 + 启发式 decider（无 key 全程可用并诚实标注 rule/heuristic） | 部分：无自然语言即时命令语法（商家台以计划与工具面为主） |
| 元素表（AX indexed elements、targets 地板、对话框风险文本） | DOM indexed refs（`e{index}`）+ 元素签名失效校验 + 密码掩码/href 脱敏 + 风险地板读目标/参数文本 | 已落地（DOM 表替代 AX 表） |
| 配置信任边界（CWD 配置不可改 provider/安全项、key 只存 env 名） | 配置全 env 单源、密钥不落盘明文、浏览器域名白名单 + 登录态文件由用户提供 | 已落地（形态不同：无 TOML 分层） |
| 离线 fake provider/decider 测试（脚本化答案、模拟延迟、调用记录） | `tests/test_freefall_deep.py` FakeDeciderClient（脚本化答案/延迟/畸形回复）+ FakeDriver + FakeStore | 已落地 |
| 语音/STT/部分转写、SwiftUI 桌面端、Guide/Drive/Background 模式、Pointer/Dexter 坐标车道、Live 模式 | 无对应场景（Web 商家运营台） | 未落地（借用决策已记录不借理由：引入即扩大攻击面且无场景） |

## 两级模型分工（planner / decider）

- planner：`PLANNER_MODEL`（缺省 llm_config 默认模型）出计划与结论。
- decider：`DECIDER_MODEL` 做小步有界判断，三类用途：
  1. 工具路由 `tool_route`（choice）：多候选工具选下一个
     （supervisor `_decider_pick`、LoopEngine 多提议重排）；
  2. 风险分级 `risk`（score 0..4 → 归一 0..1）：规格基线 +
     风险词地板 + decider 分取 max，映射 low/med/high 与审批
     强度 standard / standard_with_preview / enhanced（高风险
     禁用会话授权自动放行）；
  3. 审批分诊：fast_deny（违反 run 约束，自动拒绝）/
     fast_allow（低风险站内草稿 + 商家 opt-in，建审批留审计后
     执行）/ fast_track（低风险标注，人工一键确认）/
     needs_human（中高风险人工审批）。
- 开关与回退：`DECIDER_ENABLED`（显式 0 关模型 decider）、
  `DECIDER_TIMEOUT_S`、`DECIDER_RISK_MED/HIGH_THRESHOLD`、
  `CP_DECIDER_FAST_ALLOW`。未配模型/超时/不可达 → 本地启发式，
  事件标 `heuristic`；回复不可用 → 失败关闭（`malformed`）。
  `config.two_tier_status()` 明示 mode/decider_backend。
- 审计事件 `decider.decision`：`questions`（name/kind/options）、
  `input_summary`（截断摘要）、`answers`、`backend`、
  `heuristic`、`malformed`、`latency_ms`、`model_role=decider`。
  记账沿用既有 usage/预算口径并带 `model_role`。

## Dry-run 预览（全写动作）

`agent_supervisor.build_write_preview`：`action_description`
（将执行什么，参数脱敏摘要；browser.fill 只记长度）、
`expected_effect`、`impact_scope`、`rollback`、`risk_grade`、
`plan`。落点：dry-run run 的 commit 调用、待批动作审批前
（`dry_run_preview` artifact 先于审批卡产出，审批 action 内嵌
preview+grade+triage）、MCP commit 调用返回。零副作用测试：
浏览器（FakeDriver 零动作）与非浏览器 commit（工单计数/
tool_executions 零变化）各有覆盖。

## 浏览器帧环与中断

- 帧引用：`{frame_seq, sha256, prev_sha256, phase, path, tool}`；
  证据 payload 同步带帧字段并落 evidence（content_hash=sha256）。
- `browser.loop`：逐步 观察→校验→动作→再观察，步间中断复检；
  中断后停后续步（`stopped_reason=interrupted*`），迟到步不写。
- 中断端到端：run 取消令牌 `on_cancel` → 中断本运行浏览器会话；
  工具取消收场（`_discard_late_tool`）同步中断会话；click/fill/
  open 在 before 帧后、驱动动作前复检中断。
- 工具面：open_page/snapshot/preview/plan（read）、
  click/fill/loop（commit+审批），白名单与 needs_config 口径不变。

## MCP 暴露

- 入口：`python -m app.connectors.mcp_server [run_id]`（stdio）。
- `tools/list`：注册表全量工具 + annotations（readOnlyHint/
  destructiveHint/idempotentHint + side_effect/risk_level/
  approval_required/safety_gate/permission_scope）；
  `MCP_EXPOSE_COMMIT_TOOLS=0` 时不暴露 commit。
- `tools/call`：read/draft 经网关直执行；commit 先预览+分级，
  绑定 run 落 `agent_approvals` 待审批并返回
  `pending_approval`（无 run 绑定按 `MCP_REQUIRE_RUN_FOR_COMMIT`
  拒绝）；批准后 `execute_mcp_approved` 经审批引擎 executor
  注入点原子执行（版本/迟到/权限守卫不变）。测试证明 MCP 写
  调用被审批拦截、批准后才真实执行。
- 浏览器工具 MCP 描述符（`BROWSER_MCP_DESCRIPTORS`）与连接器
  描述符（`MCP_TOOL_DESCRIPTORS`，含 annotations）同格式。

## 已知限制

- decider 模型路径为同步调用：超时以「迟到答案丢弃+启发式」
  实现决策层语义，无法抢占在途 HTTP 请求本身（Freefall 的
  asyncio wait_for 可取消任务；本项目同步网关下以丢弃等价）。
- 风险词地板为关键词级（中英商家词表），不做语义级目标理解；
  模型 decider 可补语义分，但地板只升不降。
- 浏览器帧为按需截图（PNG 落证据目录），非连续视频流；帧链
  保证顺序与完整性校验，不保证帧间无遗漏画面。
- MCP stdio server 为单会话绑定 run 模型；多 run 并行外部
  Agent 需逐调用传 run_id（tools/call params 支持）。
