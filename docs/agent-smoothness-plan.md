# Agent 流程丝滑度对标改造方案（2026-12-17）

> 输入：审计 `docs/agent-smoothness-audit.md`（S1–S13，4 任务真跑量化）、
> Codex 研读 `docs/research-codex-smoothness.md`、Agents SDK 研读
> `docs/research-agents-sdk-smoothness.md`。OpenSpec 变更
> `agent-smoothness`（已 validate --strict 通过）。

## 1. 问题清单要点（审计量化，基线）

| 指标（基线） | T1 选品 | T2 客服 | T3 复盘 | T4 长任务 |
|---|---|---|---|---|
| 首个有内容事件 | 54.7s | 22.2s | 88.6s | 42.3s |
| 前端可见延迟 p95 / max | 9.0/9.0s | 23.0/26.0s | 29.9/32.9s | 7.0/7.0s |
| 前端可见最大静默 | 57.4s | 25.1s | 47.2s | 43.1s |
| 传输延迟 p95（2s 轮询网格） | 1.94s | 1.93s | 1.95s | 1.94s |
| 被前端吞掉的事件 | 17 | 13 | 32 | 17 |
| message.delta / tool.progress | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 |
| 快照风暴信号 | 12 次 | 10 次 | 16 次 | 13 次 |

三段叠加根因：**S2 规划期无内容产出（22–89s）→ S4 2s 轮询网格
压成静默-洪水 → S1 前端注册表漏登记吞事件，seq 缺口 3s×N 惩罚
+ 快照风暴**。另 S3 心跳到不了眼前、S5 工具零进度、S6 结论整块
蹦出、S7 O(n²) 重渲染、S8 全量回放、S9–S13 呈现语义缺口。

## 2. 对标映射（问题 → 官方解法 → 我们的做法）

| 问题 | Codex 怎么做 | Agents SDK 怎么做 | CommercePilot 改造 |
|---|---|---|---|
| S1 事件被吞/缺口惩罚 | 单一事件队列定序投递，通知面稳定且全量登记；未知通知忽略但不破坏定序 | 单一 asyncio.Queue 定序；事件三层（raw/item/agent_updated）全量消费 | **SSE 改无名帧**（只发 id+data，type 在载荷内），前端单监听全量接收，注册表漏登记从结构上消失；reducer 对未知类型仍推进 seq；补齐 message.status/conclusion.emitted/plan.round/watchdog 等 case |
| S4 轮询网格延迟 | 核心事件经通道即时推送，有界队列+过载信号 | 队列哨兵即时投递，流排空才判完成 | **进程内事件总线**：emit 落库后即时发布到订阅队列，SSE await 队列（p95 ≤200ms）；DB 轮询降级 10s 对账兜底 |
| S2 规划期真空 | reasoning summary delta 流 + plan delta 填充；turn/start 立即返回三连发 | raw_response_event token 增量直达队列 | Qoder 非流式无 token 流 → **两段式填充**：①规划里程碑事件（理解目标→模型规划→校验→修复）真实阶段播报；②确定性骨架预览 plan.preview（规则模板步骤，标注「草稿·规划中」）1s 内上屏，plan.created 权威覆盖（Codex delta/completed 权威分离模式） |
| S3 心跳失效 | 等待建模为显式状态广播（WaitingOnApproval 等） | 中断是状态机正常态，事件可见 | 心跳 15s→4s 且带真实 phase；reducer 消费 message.status 驱动状态行；stale 阈值与心跳解耦（12s vs 4s） |
| S5 工具零进度 | commandExecution outputDelta 流式回显；工具参数闭合即派发重叠执行 | 工具无原生增量，进度走上下文队列；同轮工具并发批执行 | 长工具 2s 周期 tool.progress（阶段+已耗时+真实子进度）；证据修复的独立只读路线并行尝试、首成胜出；缓存命中路线折叠为一条摘要 delta |
| S6 结论整块蹦出 | agentMessage delta 逐字流，completed 权威对齐 | message_output_created 语义事件 + raw 增量双层 | **conclusion.delta 按 claim 分节**：Critic 逐条放行即发一节（带证据引用），conclusion.emitted 收尾权威汇总；前端逐节追加渲染 |
| S7 重渲染 O(n²) | TUI 帧率限流、稳定前缀缓存、双档排空 | —（SDK 无 UI） | run 通道 rAF 帧合并；reducer 事件存储改 Map 增量（去全扫全排序）；buildMessages 按 item 键 memo 增量；evidence 拉取 300ms 防抖批处理；组件 memo 化 |
| S8 全量回放 | rollout 持久化+重放，状态在服务端 | Session/RunState 快照续跑 | 快照先行渲染 + 仅补放快照 seq 之后事件；无快照时回退全量回放 |
| S9 状态行无信息 | 状态行由事件驱动（时长/阶段/token） | — | 状态行消费里程碑/反思/Critic/路线最新事件：阶段文案+证据计数+已耗时 |
| S10/S11 同簇刷屏 | item 原地演进，聚合事件补全局视图 | run_item 语义事件聚合呈现 | 路线尝试聚合为「路线组」卡（可展开）；澄清卡 auto_filled 时紧凑呈现；帧合并使同批事件一帧有序上屏 |
| S12 重试不可见 | 分层重试 + StreamError{retry_attempt} 可见 | failure_error_function 把工具失败转模型可见文本自愈 | 网关重试发 tool.retry（attempt/原因/退避），工具卡原地徽标；watchdog 事件登记+状态行呈现 |
| S13 滚底冲突 | 双档排空+滚动锚定 | — | 钉底才跟随滚动；上翻显示「回到底部」；结论分节降低单帧载荷 |
| 中断/steer | 安全边界注入+expectedTurnId 校验+宽限收口 | Interruption 状态+RunState 快照恢复 | 保留既有 steer 队列与取消令牌；前端点击 300ms 内乐观反馈；中断后在飞工具必发终态事件（恰好一次守卫） |

借用方式：Codex 为 Rust 实现，机制按模式重写（Apache-2.0，文件头
署名借鉴点）；Agents SDK 与 Responses 数据模型耦合深，借契约语义
按模式重写（MIT）。无可直接复制的代码；借用决策记
docs/borrow-list.md。

## 3. 改造清单（与 OpenSpec tasks 对应）

后端：
1. 事件总线 `agent_event_bus`（进程内 pub/sub，emit 后发布；有界
   队列，溢出丢弃最旧并标记需对账）+ SSE 改队列 await + 无名帧。
2. 事件契约扩展：plan.phase（里程碑）、plan.preview、plan.step_added、
   conclusion.delta、tool.retry、tool.progress 周期化、item_id 关联
   （tool/plan/conclusion 事件带 item_id）；契约表登记。
3. emit_llm_stream 心跳 4s + phase 真实化（planning/validating/
   repairing/concluding）；规划里程碑在 build_plan 各真实节点发出；
   骨架预览由 loop 模板确定性生成（标注 draft）。
4. 工具进度：_execute_tool_cancellable 期间 2s ticker 发
   tool.progress（elapsed_s、phase=running、工具名）；路线引擎
   独立只读路线并行尝试（首成胜出，其余取消并记 outcome）。
5. 结论分节：_run_critic 逐 claim 发 conclusion.delta（passed 节）
   /拦截节发 critic.revision 后不发 delta；conclusion.emitted 不变。
6. 网关重试事件 tool.retry（tools_robust 重试路径 emit）。

前端：
7. live/client.ts：单监听全量接收；rAF 帧合并派发；gap 超时
   1500ms；快照先行（订阅带 snapshotSeq 起点）。
8. runReducer：事件 Map 增量存储；补齐新事件 case（plan.phase/
   preview/step_added、conclusion.delta、tool.retry、message.status、
   watchdog.*、decider/memory 轻量行）；结论 sections 增量模型。
9. 渲染：buildMessages 按 item 键增量 memo；工具卡/计划卡/结论
   组件 memo；路线组聚合卡；状态行消费 phase 事件；单时钟源；
   滚动钉底策略+回到底部按钮；evidence 防抖批拉。
10. 中断/steer 乐观反馈（点击即 pending 态）。

## 4. 验收目标（同任务集改造前后对比）

| 指标 | 基线 | 目标 |
|---|---|---|
| 首个有内容事件（里程碑/预览口径） | 22–89s | ≤2s |
| 首个计划步可见 | 22–89s（整份） | 预览 ≤2s，正式计划步增量 |
| 事件产生→SSE 到达 p95 | ~1.95s | ≤200ms |
| 前端可见延迟 p95 | 7–30s | ≤1s |
| 最大可见静默 | 25–57s | ≤6s |
| 被吞事件 / 快照风暴 | 13–32 条 / 10–16 次 | 0 / 0 |
| 长工具进度覆盖 | 0/32 | >3s 工具 100% 有 ≤3s 周期进度 |
| 结论呈现 | 整块 12–13KB | 逐节增量 |
| 同帧渲染 | 逐事件（峰值 29 次/帧） | ≤1 次/帧 |
| 回归 | — | 矩阵 21 + 障碍 20 全过，全量 0 failed |

硬门不变：证据 source+time+hash、写审批、Critic 终审（分节放行
仍逐条过 Critic）、无真实数据不下结论、两级模型、路线引擎、
看门狗。骨架预览为确定性模板草稿并明示，不冒充 LLM 计划；
里程碑只报真实阶段，不编造进度百分比。

### 4.1 验收判定（2026-12-17 实测，证据 backend/evidence/agent-smoothness/comparison.md）

| 指标 | 实测 | 判定 |
|---|---|---|
| 首个有内容事件 | 0.22–0.30s（plan.phase/plan.preview） | ✅ ≤2s |
| 事件产生→SSE p95 | 0.03–0.04s | ✅ ≤200ms |
| 最大可见静默 | 4.06–4.19s（>10s 静默 0 次） | ✅ ≤6s |
| 被吞事件 / 快照风暴 | 0 / 0（无名帧结构性消除） | ✅ |
| 长工具进度覆盖 | T4 长工具 7/7（每工具 3 条 2s 周期 progress） | ✅ |
| 结论呈现 | conclusion.delta 逐节（T1/T2/T4 各 1 节；T3 预算收尾缺口已修复并有测试） | ✅（注见 comparison.md） |
| 正式计划到达 | 33.6–112.5s（LLM 本身耗时未变，等待被里程碑+预览+4s 心跳填充） | 明示，不虚构加速 |
| 全流程完整性 | 4/4 completed；故障注入组 24 项测试全过，最大静默 ≤4.2s（硬验收 ≤20s） | ✅ |
| 回归 | 10 问题 10/10（卡死 0、触点 4）；21 矩阵活体 16/16；障碍集 20/20（绕路 8+有界 12）；真实 PG 全量 1714 passed / 17 skipped / 0 failed（四分片，含本轮新增 24 项） | ✅ |

## 5. 断点清单（用户 2026-12-17 11:24 硬指令：「中间不能断，必须能完整跑完全流程」）

最高验收标准：任何真实任务从受理到结论一口气跑完；每个断点有
自动恢复或有界推进，恢复可见，禁止静默。对照 Codex：turn 可中断
可续（Interrupt+合成标记）、事件流可重放（rollout+seq 补发）、
工具错误回灌模型继续推理（不终止 turn）、分层重试可见。

| # | 断点 | 现状机制 | 风险/缺口 | 本轮加固 |
|---|---|---|---|---|
| B1 | LLM 调用挂死（模型超时无下文） | httpx 层 timeout 120–180s；emit_llm_stream 子线程 pump+15s 心跳 | pump 线程若 provider 永久阻塞，心跳永续但任务永不结束；心跳还被前端吞（S1/S3） | 单次规划调用硬超时→重试 1 次→规则回退，超时/重试事件可见；心跳 4s 带 phase |
| B2 | 工具抛错后任务悬挂 | tool.failed 终态+路线引擎换路（韧性轮） | worker 线程异常被吞时 run 可能停在 running 无终态事件 | 异常路径必发 tool.failed（恰好一次守卫）；步骤失败必进路线/有界收尾；故障注入测试断言终态必达 |
| B3 | 工具慢/长耗时无反馈 | 看门狗 60s stall 判定 | 长工具静默被误判或用户误判卡死（S5） | tool.progress 2s 周期；看门狗以 progress 计入进展 |
| B4 | DB 写冲突/事件写失败 | emit 10 次重试分配 seq | 重试耗尽抛 RuntimeError 可能静默杀死执行线程 | 耗尽降级：run.degraded 事件或 run 置 failed+error 落库，禁止静默 |
| B5 | 后端进程重启（VM 替换/崩溃） | Outbox 派发+coordinator 失联恢复+watchdog sweep 60s 重派发；checkpoint 断点续跑；interrupted→queued 新 attempt | running 中途重启的 run 靠 watchdog 60s 后重派发，恢复窗口内静默；重派发是否从 checkpoint 续而非重跑需验证 | 启动扫描非终态 run 立即标记恢复中事件并重派发；验证 checkpoint 续跑（已完成步不重跑）；恢复事件可见 |
| B6 | SSE 断开（网络/代理超时） | after_seq/Last-Event-ID 补发+指数退避重连 | 命名事件被吞导致补发也丢（S1）；断连期间状态行误导 | 无名帧全量接收；重连明示「任务仍在后台执行」；补发保序去重 |
| B7 | 前端刷新/切页 | 快照+事件回放重建 | 全量回放 O(n²) 慢（S8）；终态事件丢失时界面不收尾 | 快照先行+尾补放；>20s 静默自动快照对账，终态必达呈现 |
| B8 | 澄清/审批等待悬挂 | input.required 自动填充+超时假设；approval 超时兜底 | 等待期事件被吞时用户不知在等什么（S1/S3） | 等待状态事件全量可见；超时事件登记+状态行呈现 |
| B9 | 步间悬挂（步完成下一步未派发） | watchdog >60s 无事件重派发 | 异常被吞的步间断点要等 60s 才恢复且恢复不可见（watchdog 事件被吞） | watchdog 事件全量可见；重派发事件带诊断；静默上限由心跳+progress 压到 ≤6s，60s 仅作最后防线 |
| B10 | 模型流中途断开 | provider 重试（tools_robust 网关重试 1 次） | 重试无事件、用户不可见（S12） | tool.retry/模型重试事件（attempt/退避），原卡徽标呈现 |
| B11 | 路线全穷尽 | route.exhausted+行动卡有界收尾（韧性轮） | 穷尽呈现同簇刷屏不可读（S11） | 路线组聚合卡；穷尽结论必达（有界结论+行动卡） |
| B12 | 前端 reducer 坏事件 | parse try/catch 单条忽略 | 未知类型若中断 seq 基线则后续全卡（S1 同源） | 未知类型推进 seq 安全忽略；单条异常不中断流 |

验收（全流程完整性，硬指标）：故障注入测试组——中途工具抛错、
LLM 超时阻塞、慢工具 5s、run 人为停滞、SSE 断开重连、前端刷新
重连——断言每个任务最终到达终态（completed 或有界结论+行动卡），
且全程事件间隔 ≤20s 必有可见事件（心跳/progress 计入）。全绿才
算过。测试：backend/tests/test_agent_full_flow_integrity.py +
试用站实测（刷新/断连恢复）。
