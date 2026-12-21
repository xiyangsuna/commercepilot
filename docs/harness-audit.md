# CommercePilot Agent Harness 对标审计（2026-12-18）

> 审计线产出：只诊断，不改产品代码。复现全部打 systemd 试用后端 `127.0.0.1:8000`（PG 15433），
> Qoder 为试用站生效模型（provider=qoder，model=Ultimate）。证据目录：
> `backend/evidence/harness/`（`timing.json`、每案事件流 JSON 与时间线、响应 JSON、日志摘录、复现脚本 `audit_run.py`）。
> 本审计覆盖两条受理路径：新路径（工作台真实入口 `POST /api/agent/tasks` + SSE 事件流）与
> 旧路径（`POST /api/team/run`，前端 `api.ts` 的 `runTeam` 仍在用，TeamCenter 一键重跑调用）。

## 0. 结论速览

用户反馈「问个问题他没有思考就给我结果了」在两条路径上成因不同，但都成立：

- **旧路径 `/api/team/run` 是全同步阻塞**：HTTP 请求线程内同步执行完整 LangGraph（4–5 个专家各 1–2 次
Qoder CLI 子进程调用，串行），run 行在全部执行完后才落库。实测受理耗时 179–213 秒，
期间前端无任何事件通道、run 在列表中不可见；前端 `runTeam` 超时设为 120 秒，
必然先于服务端完成而中断，服务端随后孤儿完成并落库。这是主代理 12:47 复现
「180 秒超时无响应且 runs 表未创建新 run」的确切根因（见 §2）。
- **新路径受理与事件流本身是通的**：受理 0.22–0.25 秒返回 202 + run_id，首事件 0.3 秒、
首内容（计划草稿）0.37–0.49 秒，最大静默 4.1–4.3 秒（心跳周期），SSE 推送延迟约 0。
丝滑度基线（首内容 ≤2s、最大静默 ≤6s）在事件层未回退。
- **但「思考」在新路径上结构性不存在**：`reasoning.delta` / `reasoning.completed` /
`message.delta` / `plan.round` 在全历史事件库中计数均为 **0**。Qoder 被归类为非流式
provider，客户端只产出 `waiting → final`，规划期 29–67 秒内用户只能看到每 4 秒一条的
确定性阶段心跳（「已读 0 条证据，已完成 0 步，正在生成执行计划（已等待 Ns）」）；
模型返回后计划步在 0.07–0.2 秒内整包涌出。前端渲染链完整，问题在后端从未产生思考增量。
- **模型参与度是「只规划、不执行、不写结论」**：新路径中模型只做一次结构化规划
（且提示词预置了闭环模板步骤，计划 rationale 被固定套话覆盖）；工具选择由语义排序 +
本地启发式 decider（模型 decider 未启用）决定，工具参数由确定性代码从计划 scope 填充，
工具结果不回喂模型做下一步决策；反思是确定性计数模板；结论断言由代码拼装
（通用路径断言文本就是「产物 research_report」）。三案中两案（闲聊、客服）没有得到
对问题的直接回答：闲聊 38 秒后结论是「产物 research_report」，客服 74 秒后没有产生
任何回复草稿正文。旧路径的模型参与反而更深（每专家有工具循环、结果回喂），
但被同步阻塞与证据引用失效抵消。

## 1. 复现数据

### 1.1 新路径（POST /api/agent/tasks + SSE）

| 案例 | run_id | 受理耗时 | 首事件 | 首内容 | 规划耗时 | 最大静默 | 总时长 | 事件数 | 终态 |
|---|---|---|---|---|---|---|---|---|---|
| 选品「猫砂现在值不值得做」 | run_7ae4eaa8d23f41f4 | 0.244s | 0.317s | 0.494s | 47.4s | 4.115s | 65.6s | 151 | completed / partial |
| 闲聊「你好，你能做什么」 | run_b25cd9516cba4a56 | 0.254s | 0.300s | 0.429s | 29.4s | 4.153s | 38.1s | 88 | completed / partial |
| 客服「客户说快递三天没到怎么回」 | run_8f3f796b0bc14d09 | 0.223s | 0.272s | 0.366s | 67.0s（含修复轮） | 4.303s | 74.3s | 115 | completed / verified |

三案共同特征：

- 规划占总时长 73%–90%。规划期内事件只有 `plan.preview`（规则模板草稿，步骤恒为
gather/conclude）+ 每 4 秒一条 `message.status` 心跳，`stage_summary` 为确定性计数文案，
计数全程为 0（「已读 0 条证据，已完成 0 步」）。
- `plan.step_added` 在模型返回后 0.07–0.20 秒内整包涌出（5 步跨度 0.171s），
`conclusion.delta` 3 节在 0.07–0.10 秒内整包涌出——是「整包呈现」而非流式生成，
与用户体感「没思考直接给结果」一致：长等待后一切同时出现。
- 模型生成的澄清问题（选品 3 问、客服 2 问，质量不错）在 `input.required` 后
43–61ms 即被 `input.auto_filled` 自动填充跳过，问题卡一闪而过（证据轮规则允许，
但闲聊案中模型唯一的友好答复就埋在 clarifications 里被自动填充吞掉）。
- 选品案：计划步 s1–s5 与闭环 B 内部步 research/profit/decision 重复执行，
`selection.analyze` 被调用 3 次（猫砂→补查猫砂盆→s1 再次猫砂），
`selection.calc_profit` 因参数修复只填 cost_cny=18.5、缺 price_cny 而失败，
步骤仍记 verified；预算（steps 6/6、credits 2.66/3.0）耗尽后结论断言变成
预算耗尽模板，未回答「值不值得做」的方向问题，结论事件 execution_mode 翻为 rule。
- 闲聊案：无快速通道，29 秒规划出 s1/hotspot_scan/review 计划，真的去查了热点，
结论断言为「产物 research_report」。
- 客服案：首次计划未过授权校验，修复轮再花 29 秒（规划总 67 秒）；计划步
「生成客服回复草稿」side_effect=read 且无工具，执行器对无工具步只做
`end_step(expected_output)`，从未调用模型写草稿；唯一真实工具调用是与客服无关的
`search_hotspots`；结论断言「产物 research_report」，终态 verified。

事件时间线全文：`backend/evidence/harness/timeline_new_*.txt`；原始事件流：
`new_*_events.json`（含 `_arrival_s` 到达时间）；快照：`new_*_snapshot.json`。

### 1.2 旧路径（POST /api/team/run）

| 案例 | run_id | 受理耗时（=全程） | run 在列表可见时刻 | 专家步 | 终态 |
|---|---|---|---|---|---|
| 选品（本审计） | run-622c19cad0 | 179.5s | 180.7s（响应后） | Scout 31.4s / Trend 32.9s / Selector 73.7s / Reporter 39.9s | completed |
| 选品（主代理 12:44） | run-657707c37d | 184.8s（journal duration_ms） | 响应后 | 4 步各 42–46s，tool_calls 全 0、evidence 全 0 | completed |
| 选品（主代理 12:45） | run-f56607427c | 213.1s（journal duration_ms） | 响应后 | Scout 100.6s（2 调用 3 工具）/ Trend 46.0s / Selector 31.7s / Reporter 33.2s | completed |
| 闲聊（本审计） | run-dbc7b6c8b2 | 198.1s | 198.7s（响应后） | 5 专家各 30–63s，合计 10.3 credits | completed |
| 客服（本审计） | run-c975bfa6d6 | 159.8s | 160.9s（响应后） | 5 专家各 31–33s，tool_calls 全 0、evidence 全 0 | completed |

旧路径执行期对 `/api/health/ready` 的采样延迟 0.09–0.41 秒（单 run 未打满线程池；
但每 run 占 1 个线程池线程 3 分钟量级，uvicorn 单 worker、默认线程池 40，
并发重跑会线性吃掉受理容量）。旧路径结论直接出现「证据不足」措辞
（如「目前证据不足，暂不能判断猫砂现在是否值得做」），不在证据轮
verified/partial 终态语义覆盖范围内。

旧路径两案的答题质量与新路径形成对照：闲聊案 5 个专家各自写了一段
自我介绍（汇总即 4 段近重复问候拼接），客服案 5 个专家各自写了一版
近重复的回复草稿——模型确实在答题，但没有 Support 专家参与、
没有建工单、没有审批（conclusions.support 为空、approvals 为空），
客服闭环在旧路径上同样断裂，只是断在「答了但没落业务」。

## 2. 受理阻塞定位（旧路径）

### 2.1 阻塞链（精确到函数/行号）

1. `backend/app/main.py:621-624`：`POST /api/team/run` 是同步 `def team_run`，
直接 `return run_team(req.goal, req.market or "all")`。FastAPI 同步端点跑在
线程池中，该线程被整个运行占满直至返回。
2. `backend/app/agents/graph.py:190-198`：`run_team` 先 `_pin_versions`（写 trace），
再 `result = graph.invoke(init, config)`——LangGraph 同步全量执行，
路由由关键词规则 `route_goal`（graph.py:48-59）决定专家序列，
节点间条件边串行推进（graph.py:137-141）。
3. `backend/app/agents/graph.py:63-101`：每个节点同步调用
`executor.run_expert(agent_name, task)`。
4. `backend/app/agents/runtime.py:199-265`：`LLMExecutor.run_expert` 内
`client.chat_json(...)` 工具循环（最多 `max_tool_rounds=4` 轮），
Qoder 路径落到 `backend/app/agents/model_providers.py:1152` `call_qoder_cli`，
同步等待 `qodercli` 子进程结束（默认 `--reasoning-effort high`、
`-m Ultimate`、单调用超时 300s）。实测单专家 31–101 秒。
5. `backend/app/agents/graph.py:218`：`db.save_run(...)` 在 `graph.invoke` 返回后
才执行；`_trace_steps`（graph.py:164-172，调用点 206）同样在 invoke 后批量写
step trace。

### 2.2 run 为何未落库

`runs` 表的主键行只由 `db.save_run` 写入（graph.py:218），而它排在同步
`graph.invoke` 之后。执行期间只有 `trace_events` 有零星行
（versions_pinned、tool_audit、llm_usage，由执行器内部即时写入），
`GET /api/team/runs` 与 `GET /api/team/runs/{run_id}` 读的都是 `runs` 表，
因此运行全程不可见、不可订阅、无进度。主代理 12:47 的 180 秒客户端超时
发生在服务端完成（184.8s / 213.1s）之前：请求被客户端放弃后服务端线程继续跑完
并落库，形成「客户端已报错、服务端随后多出一个 completed run」的孤儿完成。
本审计轮询实测：run 在列表中的可见时刻（180.7s）晚于响应返回（179.5s）。

前端放大了这一问题：`frontend/src/api.ts:662-665` 的 `runTeam` 超时为 120000ms，
而选品类旧路径典型耗时 179–213 秒——TeamCenter 一键重跑（TeamCenter.tsx:1316）
在当前模型延迟下**必然超时报错**，且无 run_id 可供事后找回（只能等落库后刷列表猜）。

### 2.3 新路径受理为何不阻塞（对照）

`backend/app/agent_runs_router.py:229-244`：`create_task` 同事务写
tc_tasks + runs + outbox + run.queued 事件（`agent_run_store.create_task_run`，
agent_run_store.py:584 起），随后 `agent_coordinator.dispatch_pending()`
（agent_coordinator.py:102-110）只做派发：无 Arq（试用 env 无 REDIS_URL）时
`threading.Thread(...).start()` 后立即返回（agent_coordinator.py:80-82），
执行在 `_run_inline_bounded`（信号量上限 2）中进行。实测受理 0.22–0.25 秒。
注意其代价：执行与受理同进程，规划 Qoder 子进程与 Web 线程共享 GIL/主机资源，
且信号量为 2 时第 3 个并发 run 会在 queued/planning 静默排队（事件层有
run.queued 兜底，但无排队位置提示）。

## 3. 思考可见性审计

### 3.1 事件产生侧：思考事件结构性为零

全历史事件普查（agent_run_events 全表）：

| 事件 | 全历史计数 | 说明 |
|---|---|---|
| reasoning.delta | 0 | 从未产生 |
| reasoning.completed | 0 | 从未产生 |
| message.delta | 0 | 从未产生 |
| plan.round | 0 | 契约与前端 reducer 都有，后端无任何 emit 点 |
| message.status | 3879 | 规划期唯一「活性」事件，4 秒心跳 |
| plan.phase | 917 | 阶段里程碑 |
| plan.preview | 163 | 规则模板草稿 |
| plan.step_added | 774 | 模型返回后整包涌出 |
| reflection.round | 887 | 确定性步末反思 |
| conclusion.delta | 384 | 结论时整包涌出 |
| decider.decision | 128 | 全部 heuristic（见 §4） |

根因链：

1. `backend/app/agents/llm_client.py:56` 将 qoder 列入 `NON_STREAMING_PROVIDERS`；
`chat_stream`（llm_client.py:424-456）对非流式 provider 只 yield
`status(waiting) → final`，永不 yield delta。Qoder CLI 以 `-o json` 无头模式
一次性返回全文（model_providers.py:1171-1178），本就不提供 token 流。
2. `backend/app/agent_supervisor.py:791-796`：`reasoning.delta` 只在收到
`kind == "delta"` 的流式增量时 emit；`reasoning.completed` 只在
`_reasoning_parts` 非空时 emit（802-808）。Qoder 路径两者恒空。
3. 规划提示词（agent_supervisor.py:1515-1535）要求模型「只输出一个 JSON 对象」，
schema 中没有 rationale/思考字段；模型返回的计划 JSON 被解析后，
rationale 被固定套话覆盖（agent_supervisor.py:1893-1896
「LLM 结构化规划并通过服务端授权校验；…」），三案 plan.created 的 rationale
逐字相同。模型在 success_criteria/clarifications 中其实写了有价值的思考
（如客服案「先表达理解和歉意，再说明核查物流的下一步」），但这些字段
不以思考事件形式上屏。
4. `plan.preview`（agent_supervisor.py:1419-1434）是 LLM 调用发出前用
`_rule_plan` 生成的确定性骨架，三案均为 gather/conclude 两步，
与最终计划（3–5 步）不一致——首内容达标靠的是规则草稿，不是模型思考。
5. `plan.step_added`（agent_supervisor.py:1485-1500）是 plan.created 前的同步
循环逐条 emit，实测 5 步跨度 0.171 秒；`conclusion.delta`
（agent_supervisor.py:3473-3502）同理，3 节跨度 0.07–0.10 秒。
两者都是「整包涌出」，不构成流式生成体感。
6. 规划期心跳的 `stage_summary` 由 `_stage_summary`
（agent_supervisor.py:658-680）按真实计数拼装，但规划期计数恒为 0，
文案 47 秒内只有「已等待 Ns」在变。

### 3.2 前端渲染侧：完整，未漏登记

- SSE 为无名帧（id+data，type 在 JSON 内），`frontend/src/live/client.ts`
单 `message` 监听全量接收，逐类型注册表漏登记问题已结构性消除。
- `frontend/src/types.ts:894-940` 的 `RUN_EVENT_LABELS` 登记了全部思考相关类型
（reasoning.delta/completed、plan.phase/preview/step_added/round、
conclusion.delta、message.delta/status）。
- `frontend/src/components/agent/runReducer.ts` 对上述类型均有 case
（message.status:1319、plan.phase:1334、plan.round:1358、
reasoning.delta/completed:1378、plan.preview:1406、plan.step_added:1423、
conclusion.delta:1946、message.delta:2119），
`AssistantChat.tsx` 实际渲染 reasoningItems（:1761）、planPreview（:564）、
phaseMilestones（:796）、conclusionSections（:1043）。

结论：**是「后端没产生」，不是「前端没渲染」**；且已产生的 plan/conclusion
增量属于「产生了但太晚、整包涌出」。前端为思考流预留的双区渲染
（stable/tail）至今从未被真实数据喂过。

### 3.3 旧路径思考可见性

旧路径无任何事件通道：HTTP 响应即全部。trace_events 中的 step 事件在
invoke 后批量写入（实测 4 条 step trace 集中在同一秒，见 run-f56607427c
trace seq 9-12 于 04:48:52.01–.09），且前端 TeamCenter 只在运行完成后
拉 replay 回放。运行期思考可见性为零。

## 4. 模型参与度审计

### 4.1 新路径：模型只做一次规划

| 环节 | 决策者 | 证据 |
|---|---|---|
| 计划生成 | Qoder（1 次结构化 JSON 调用，失败修复 1 轮） | message.status 带 provider=qoder/model=Ultimate；三案 execution_mode=llm；历史 24/24 有计划 run 为 llm，零回退 |
| 计划内容 | 模型转写提示词模板 | 提示词预置 loop B 五步与工具（agent_supervisor.py:1525-1528）；选品案步题为 research/profit/decision/listing_draft/deliver 原样；_finalize_llm_plan（1755-1791）对闭环步再归一 |
| 工具清单（步内） | 计划 allowed_tools（模型写入，经授权校验交集过滤） | 客服案 s1–s3 allowed_tools 为空 → 全程无工具调用 |
| 工具排序/首选 | 语义路由 rank_tools + decider_pick | agent_supervisor.py:3070-3096；decider 模型未启用（trial.env 无 DECIDER_MODEL，config.py:614-626），历史 decider.decision 128 条全部 backend=heuristic / note=decider_model_not_enabled |
| 工具参数 | 确定性代码 `_generic_tool_args`（agent_supervisor.py:2989-3008）从 scope 取值 | 选品案 calc_profit 只得到 cost_cny=18.5（记忆填参），缺 price_cny 直接失败，模型无机会用候选价格补参 |
| 工具结果回喂模型 | **无** | _execute_generic（3010-3197）步内工具并行预调用、结果只入证据池；模型不在环内，无法基于结果决定下一步工具（对照 Codex 的 model→tool→model 循环） |
| 反思补查 | 确定性思考层 agent_thinking（自述「确定性规则」，agent_thinking.py:16）+ 证据修复路线引擎 | reflection.round 文案为计数模板（「证据充分：步末证据 N 条，独立来源 M 个，置信度 0.7」），置信度多案钉在 0.5/0.7 |
| 结论正文 | 确定性拼装 | _run_critic 断言文本 `f"产物 {art.kind}"`（agent_supervisor.py:3571）；闲聊/客服结论断言均为「产物 research_report」；选品结论由确定性利润区间逻辑（agent_loops.py:564-586、1004-1033）+ 预算模板决定 |
| 草稿类步（客服回复/能力介绍） | **无人执行** | side_effect=read 的无工具步只 end_step(expected_output)（agent_supervisor.py:3188）；draft 产物分支（3173-3182）只对 side_effect=draft 步触发且内容为模板 note |

Qoder 真实调用留痕充分：三案 message.status 均带 provider/model，
budget settle 记录 credits（选品 2.66、客服 1.14、闲聊 1.42），
进程层可见 qodercli 子进程。LLM 规划成功率：历史样本 24/24 llm 模式、
零回退；本审计 3 案 3 次规划成功（客服案经历 1 次授权校验修复轮后成功）。
角色别名问题未复发：提示词明示「选品角色是 Selector 不是 Selection」
（agent_supervisor.py:1521），且 `_normalize_plan_roles`
（agent_supervisor.py:1657-1695）有确定性别名归一兜底；三案计划角色均合法。

### 4.2 旧路径：模型在环，但引用与路由失效

旧路径每专家是真模型循环（runtime.py:238-265）：模型选工具、宿主执行、
结果以 tool 消息回喂、最多 4 轮。实测选品三 run 共 12 个专家步中，
仅 2 步发生工具调用（run-f56607427c 的 Scout 3 工具、run-622c19cad0 的
Selector 1 工具）；本审计闲聊/客服两案 10 个专家步中仅 Scout 1 步
调用工具（闲聊案），其余步模型直接输出结论 JSON
（tool_protocol=prompt-json-text）。模型在旧路径确实产出答题正文
（客服案 5 版回复草稿、闲聊案 5 段自我介绍），与新路径「只规划」
形成对照——但正文以 5 专家近重复拼接呈现，无去重、无业务落地。
失效点：

- Reporter 拿不到上下文：`conclusions_summary` 取 `conclusions.get("summary")`
（graph.py:78），但图内无人写 summary（只在 run_team 收尾 _summary 计算），
实测 Reporter 提示词中 conclusions_summary 为空串；证据只传前 3 条
（graph.py:86-88）；Reporter 的工具清单只有通知类工具
（tools_registry.py:52-78 的 permission_scope 不含 Reporter，
进程 cmdline 实证仅 send_dingtalk_card 等 4 个通知工具）。
- 路由是关键词规则（graph.py:48-59）：「客户说快递三天没到怎么回」不含
「客服/工单/退货/查单/投诉」任一关键词，落入默认 5 专家路由，
Support 专家不运行、不建工单；且 run_team 从不设置 support_text
（graph.py:196-197 的 init 无此字段），即便路由命中 Support，
工单文本也是默认句而非用户原话（runtime.py:331）。
- 结论证据引用薄弱：run-657707c37d 四步 evidence 全 0；
run-f56607427c 仅引用 ev-sources-1（数据源计数），analyze_selection
的工具结果未被结论引用。结论普遍以「证据不足，暂缓」收尾，
绕过了证据轮的终态语义（旧路径不在其覆盖面，但对用户可见）。

## 5. 差距清单（对照 Codex 类 harness 标准）

标准六项：受理秒回 run_id、思考流式可见、模型选工具、结果回喂模型、
反思补查、流式结论。逐项差距（现象 → 根因 → 证据 → 影响）：

### G1旧受理路径同步阻塞且 run 不可见
- 现象：POST /api/team/run 179–213 秒无响应，run 列表无新行；前端 120 秒超时先行报错。
- 根因：同步 def + graph.invoke 全量执行 + save_run 后置（main.py:622、
graph.py:198、graph.py:218）。
- 影响：TeamCenter 一键重跑必然失败；用户感知为「卡死」；客户端放弃后服务端
孤儿完成并产生无主 run；并发时吃线程池。

### G2思考流在生效模型下结构性为零
- 现象：reasoning.delta/message.delta/plan.round 全历史计数 0；规划期
29–67 秒只有 4 秒心跳计数文案。
- 根因：Qoder 非流式分类（llm_client.py:56）+ reasoning 只在 delta 时 emit
（agent_supervisor.py:791）+ 规划提示词只要 JSON、无思考字段
（agent_supervisor.py:1515）。
- 影响：用户核心诉求「看到模型在想」完全落空；前端思考渲染代码成为死代码；
长规划期只能靠心跳证明未死。

### G3模型只规划不执行，开放式生成步无人执行
- 现象：客服案「生成客服回复草稿」步无任何草稿产出；闲聊案结论「产物
research_report」；结论断言为模板文本。
- 根因：执行器是确定性步机（_execute_generic），无工具步只 end_step；
结论断言 `f"产物 {kind}"`（agent_supervisor.py:3571）；模型从不被要求
基于证据写答复。
- 影响：凡是「写一段话」类需求（客服回复、能力介绍、文案）都得不到正文；
verified 终态与答非所问并存，伤害信任。

### G4 工具结果不回喂模型，模型选工具名存实亡
- 现象：步内工具并行预调用、参数代码填充；calc_profit 缺参失败后无人补参，
步仍 verified；decider 恒为启发式。
- 根因：_execute_generic 预计算 _calls（agent_supervisor.py:3108）；
_generic_tool_args（2989）；decider 模型未启用（config.py:614）。
- 影响：无法做「看结果再决定下一步」的真 agent 循环；参数错误只能靠修复
路线兜底，工具失败与结论质量脱钩。

### G5 计划与结论的「流式」是整包涌出
- 现象：plan.step_added 跨度 0.07–0.20s、conclusion.delta 跨度 0.07–0.10s。
- 根因：同步循环逐条 emit（agent_supervisor.py:1485、3473），生成本身
不是增量的。
- 影响：体感上仍是「等很久 → 全出来」；丝滑度指标（最大静默）达标但
思考可见性不达标，指标与体感背离。

### G6 无意图分流：闲聊与简单问答被迫走全量证据流水线
- 现象：「你好，你能做什么」耗时 38 秒、查热点、结论答非所问。
- 根因：受理后无意图分类/快速答复通道，所有指令统一进规划→取证→Critic。
- 影响：简单问题成本（1.42 credits、38 秒）与收益严重倒挂；
是用户「问个问题他没有思考就给我结果」的另一半体感来源——
结果与问题无关。

### G7 规划期首内容靠规则草稿且与正式计划不一致
- 现象：plan.preview 恒为 gather/conclude，与最终 3–5 步计划无关。
- 根因：_emit_plan_preview 用 _rule_plan 模板（agent_supervisor.py:1419），
loop 判定在预览期未生效。
- 影响：用户先看到错误骨架再被替换，削弱「计划可信」感知；
首内容 ≤2s 指标靠草稿达成，掩盖规划真实延迟（29–67s）。

### G8 选品闭环重复执行与预算耗尽吞结论
- 现象：research/profit/decision 与 s1–s3 重复跑，analyze 调 3 次；
预算耗尽后结论变预算模板、方向问题未答，execution_mode 翻 rule。
- 根因：LLM 步 id（s1–s5）与闭环规范步并存执行；步预算按保留数耗尽
（steps_reserved 6/6）而 tool_calls_used 恒 0 的记账口径；
预算收尾结论（agent_supervisor.py:4642 起）不携带 decision 步的
go/no_go 产物断言。
- 影响：真实证据已齐（24 条、候选价格齐备）却给不出方向结论，
证据轮「终态必有可用结论」的承诺在预算路径上打折。

### G9 旧路径证据引用与终态语义失效
- 现象：旧路径结论通篇「证据不足」；Reporter 上下文为空；客服类问题
误路由且 support_text 恒空。
- 根因：graph.py:78、86-88、48-59、196-197；runtime.py:331。
- 影响：旧路径与证据轮标准双轨并存，用户从 TeamCenter 入口得到
低于承诺质量的结果。

### G10 规划延迟本身过高且无分级
- 现象：单次规划调用 29–47 秒（修复轮再 +29 秒），占总时长 73%–90%；
Qoder 默认 Ultimate + reasoning-effort high + 1M context。
- 根因：model_providers.py:1166-1170 的默认参数；每次调用冷启 node
子进程 + 临时目录；规划与执行共用同一重型模型，无快慢分级
（decider 本是快模型位但未启用）。
- 影响：即便思考可见化完成，首个真实计划内容仍要等半分钟量级；
credits 成本 1.1–2.7/案，规划占大头。

### G11 执行并发与进程模型
- 现象：新路径执行在 Web 进程内线程（信号量 2），无 Arq 时第 3 个 run
静默排队；旧路径每 run 占线程池线程 3 分钟。
- 根因：agent_coordinator.py:80-98；trial.env 无 REDIS_URL；
uvicorn 单 worker（systemd unit 无 --workers）。
- 影响：多用户/多任务并发下受理延迟与规划延迟互相污染；
排队无位置反馈时会被感知为卡死。

### G12 反思事件是计数模板而非模型反思
- 现象：reflection.round 文案为「证据充分：步末证据 N 条，独立来源 M 个，
置信度 0.5/0.7」，多步逐字同构。
- 根因：agent_thinking 确定性规则（agent_thinking.py:16）；
置信度由计数公式给出并多次钉在 0.5/0.7。
- 影响：反思环节不可信为「模型在反思」；证据缺口的补查决策
（expand_query 等）是路线引擎规则，模型未参与判断补什么。

## 6. 实现建议草案（供重构轮决策，本审计不实施）

按「先止血、再补思考、后补模型环」排序；每项标注与证据轮/丝滑度基线的关系。

1. **旧路径受理异步化或下线**：`/api/team/run` 改为建 run 落库后 202 返回
run_id，执行移入与新路径相同的派发通道，step 事件即时写 trace 并可订阅；
或直接让 TeamCenter 重跑改走新路径线程接口并删除 runTeam 调用。
同步把前端 120 秒超时与服务端耗时脱钩。验收：受理 ≤1s、运行期列表可见、
客户端断开后 run 状态可查。（对应 G1、G9）
2. **思考可见性分层落地**：
- 短期（不换模型）：规划提示词增加 `rationale` 与逐条 `thinking` 字段
（模型先写一段自然语言思路再给 JSON，或 JSON 内嵌 rationale 数组），
解析后以 reasoning.completed + plan.round 事件上屏，rationale 不再被
套话覆盖；规划期把模型已返回的 success_criteria/clarifications
作为「已理解」内容即时呈现。注意诚实标注：这是模型返回后的一次性
思路呈现，不是 token 流。
- 中期（真流式）：为规划/结论环节引入支持原生流的 provider
（或 Qoder 的流式输出模式若有），让 chat_stream 真正产出 delta，
reasoning.delta 随之自动工作（前端已就绪）。在真流式落地前，
UI 应明示「模型思考中（非流式，完成后呈现思路）」而非暗示正在打字。
（对应 G2、G5、G7）
3. **模型进入执行环（worker 角色）**：为「生成类步」增加模型执行器：
步内以「模型决策 → 工具 → 结果回喂 → 模型再决策」循环执行
（可复用旧路径 LLMExecutor 的工具循环骨架 runtime.py:238-265，
但跑在新路径的事件/预算/审批框架内）；工具参数由模型基于证据生成，
参数校验失败时把错误回喂模型修正一次，而非直接失败降级。
结论环节增加模型撰写：基于证据与 Critic 门禁结果生成结论正文
（流式 conclusion.delta 真增量），确定性拼装只作兜底与引用校验。
（对应 G3、G4、G12）
4. **意图分流快速通道**：受理后先做轻量意图分类（闲聊/能力问答/简单
操作类直接模型答复并流式呈现，不进证据流水线；经营分析类才进
规划→取证→Critic）。快速通道仍落 run 与事件，但终态语义需单独定义
（不冒充 verified 证据结论）。（对应 G6）
5. **规划降延迟与分级**：规划调用改用更低 reasoning-effort 或更小模型
做首轮计划、重型模型只做修复/结论；decider 位启用真实快模型承担
工具首选与参数草拟；Qoder 子进程改为常驻/预热以摊冷启成本。
同时给规划期设置「已等待」之外的真实进展信号（如已组装上下文规模、
已召回记忆条数——plan.phase 已带 memory_recalled_count 可上屏）。
（对应 G10、G4）
6. **闭环步去重与预算记账修正**：LLM 步与闭环规范步二选一执行
（归一后丢弃重复步而非并存）；tool_calls_used 真实记账；
预算耗尽收尾时把已完成 decision 步的 go/no_go 产物断言带入结论，
预算模板只作缺口节，不替代方向结论。（对应 G8）
7. **执行隔离**：试用栈启用 Arq/Redis 或至少把 inline 执行移出 Web
线程池并暴露排队位置事件；uvicorn workers 与 PG 连接池容量联动评估。
（对应 G11）
8. **回归门**：重构验收沿用证据轮 24 任务集 + 新增 harness 指标：
受理 p95 ≤1s、首个模型思考内容 ≤5s（真流式下首 token）、
reasoning 事件非空率、工具参数模型生成率、结论正文模型撰写率、
闲聊类问题 ≤10s 给出直接答复；丝滑度基线（首内容 ≤2s、
最大静默 ≤6s）与 verified/partial 终态语义不得回退。

## 7. 证据索引

- `backend/evidence/harness/timing.json`：三案双路径耗时汇总。
- `backend/evidence/harness/new_*_events.json`：新路径全量事件流（含到达时间）。
- `backend/evidence/harness/timeline_new_*.txt`：新路径事件时间线（人读版）。
- `backend/evidence/harness/new_*_snapshot.json`：新路径终态快照（计划/预算/结论）。
- `backend/evidence/harness/legacy_*_response.json`：旧路径整包响应。
- `backend/evidence/harness/journal_excerpt.txt`：journald 请求日志摘录
（含主代理两次 team/run 的 184846ms / 213080ms 记录）。
- `backend/evidence/harness/audit_run.py`：复现脚本（可重跑）。
- 数据库留痕：新路径 run_7ae4eaa8d23f41f4 / run_b25cd9516cba4a56 /
run_8f3f796b0bc14d09（agent_run_events）；旧路径 run-622c19cad0 及
主代理 run-657707c37d / run-f56607427c（trace_events + runs.payload_json）。
