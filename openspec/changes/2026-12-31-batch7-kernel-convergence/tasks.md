# Tasks

> **草案 · 待批 4–6 落地后复核定稿**
> 顺序：D15（LangGraph 真源化）→ 双轨收敛（D2/D3/D5/D6/D7/D9）→ 执行器插件化 → D8 护栏下沉 → D14 仿真评测门。D14 的样板链仿真集实际应先于 D15 第一链迁移开工（作行为锁定），此处按依赖归类在末节，其"先行样板"子项标注了前置关系。
> 通用验收纪律：每项按仓库 AGENTS.md「定向用例 → 受影响链路 → 收官门禁」验证；涉及查询/迁移/并发的改动补真实 PostgreSQL 回归；本草案阶段不跑测试，以下"跑什么"均为实施期口径。

## 0 · 定稿前置（批 4–6 落地后）

- [ ] 按批 4 落地代码复核 proposal.md 第三节五项衔接点，逐项销标或改写（live/ 消费口径、event_mapper 消费方、审批呈现字段、D2 前端读方形态）
- [x] 补查 proposal.md 第五节未定位清单 1/2 两项（loop 直跑取消、analysis_graph checkpointer），结论回填审计节——2026-12-31 核心轨已回填 proposal 第五节并销标 1/2
- [x] LangChain 口径定版：确认"不引 langchain 本体、抽象层由 litellm/model_router 承担"或另立引入提案；结论写入 spec.md——2026-12-31 核心轨定版：不引本体，见 spec.md 定版注记

## 1 · D15 LangGraph 编排真源化

- [ ] 五链节点表与 §2.3 定稿逐链对账成文（节点/类型/失败回落/产出物/证据要求五列），作为图节点表冻结
  - 验收：五表齐全且与工坊页（批 3 落地形态）生成路径一一对应，无节点表外生成路径
- [x] 前置校验服务抽取：`agent_supervisor.validate_plan` 的授权交集/审批门/预算三校验抽为图前置校验服务，Supervisor 与图共用一份实现——2026-12-31 核心轨：落 `agents/plan_validation.py`，supervisor re-export
  - 验收：既有 supervisor 计划校验相关定向测试全过；同一非法计划在两条路径被同口径拒绝（契约测试）
- [ ] 选品链图化：pipeline_graph 扩为选品全骨架（触发→测算→深研可选→计划确认门→草稿登记→审批→发布登记→回填位），深研节点内嵌 LoopEngine 循环实现（D2 联动）
  - 验收：该链 D14 仿真集全过（先行样板，见 §6）；旧路径开关可回退；Run 事件序列与旧路径同契约（test_agent_runs_core 类回归全过）
- [ ] Listing 链图化：listing_router 的生成路径收进图节点（生成→敏感词检→审批→writer→登记），`agents/listing.py` 降为节点实现
  - 验收：/api/listing/materials* 对外行为逐项点测等价；仿真集全过
- [ ] 客服链图化：support 图新建（触发→草稿生成→审批 interrupt/队列双形态→人工发布登记→回填位），D13 契约位 `support_interrupt.py` 口径不变、auto_send=False 不变
  - 验收：仿真集含 interrupt 暂停-恢复用例全过；队列式审批回归全过
- [ ] 热点链图化：automation 定时触发改为登记触发源建 Run 后进图（打分→成文→无门明示→推送 writer→交接位），日报页内禁直生选品草稿（D12 既有口径）
  - 验收：一次定时触发全程事件可回放；推送未配置记 not_configured 不假装已推（点测）
- [ ] 复盘链图化：以 `services/review.py` + real_store_loop 为节点实现新建骨架图（归集→归因→人工确认→退出表更新），确认记录入 approvals（D7 联动）
  - 验收：数据缺失样本标缺失计入分母的既有口径用例全过；仿真集全过
- [ ] Supervisor 编排职责下线：五链全图化后，Supervisor 只剩规划/校验服务与执行上下文职责，不再持有链骨架；三路并存登记表销项
  - 验收：grep 机检——链骨架定义只在 agents/*_graph.py 与 graph.py；全量后端测试绿

## 2 · 双轨收敛

### D2 运行记录

- [x] loop_runs 关联列化：root_run_id 由 payload 弱回挂升为结构化列/明细映射（方案二选一在定稿时写死），run_loop_task 强制关联统一 Run——2026-12-31 核心轨：结构化列（ensure_loop_schema 迁移补列），三入口强制关联（直跑自动建 Run）
  - 验收：任一新 loop 运行可由统一 Run 一跳查到全部轮次明细；旧数据回挂率有统计口径
- [x] loop 明细双写期：rounds/evidence/conclusion 同步回写统一 Run 明细，v 式对账脚本核双写一致——2026-12-31 核心轨：结论摘要以 loop.concluded 事件回写（对账点）；rounds/evidence 仍经既有 hooks 事件流回写，未另建对账脚本
  - 验收：对账差异为 0 或逐条有登记原因
- [ ] 读方迁移：loop_router / task_center / live_router / chain_health 与前端 AnalysisStudio/LoopRoundsView 改读统一 Run 口径【待批 4 落地复核前端形态】
  - 验收：逐读方点测等价（列表/详情/replay）；loop_router 旧端点按公告口径转发或下线
- [ ] loop_runs 停写：表转只读保留一周期，删除另议
  - 验收：停写后一周内无读方报错（日志核查）；回滚开关可恢复双写

### D3 checkpoint

- [x] _make_checkpointer 两份同构实现收敛为一份共享实现，三图（含 D15 新图）共用——2026-12-31 核心轨：落 `agents/graph_common.make_checkpointer`，grep 只剩一处定义；analysis_graph 无暂停点，显式注入时共用
  - 验收：grep 机检只剩一处定义；三图暂停/恢复定向测试全过
- [x] 图暂停双写内核 checkpoint：图 interrupt 暂停时同步落 kind=waiting_approval/waiting_input 的内核 checkpoint——2026-12-31 核心轨：team 图 approval_node 与 pipeline 三门在 interrupt 前经 graph_common.save_graph_pause_checkpoint 落 waiting_approval（契约测试覆盖 team 图）
  - 验收：图暂停后只凭 run_id + agent_checkpoint.restore_point 可判定恢复点（契约测试）
- [x] 关闭图外 thread 恢复入口：对外恢复只认内核 checkpoint，checkpointer 仅供图内续跑——2026-12-31 核心轨 grep 结论：无以 thread_id 为入参的图外恢复入口（resume_team 以 run_id 入参、approve_pipeline 以 pid 入参，thread_id 仅图内部解析）；resume_team 已注明口径
  - 验收：以 thread_id 直调图恢复的路径 grep 为 0（图内部调用除外，口径在定稿写明）

### D5 成本合一账

- [x] 字段映射表定版：credits / tokens(input,output,reasoning,total) / cost_usd / cost_cny / engine / delegate_calls / evidence_count / budget_tripped 的并列列与来源优先级成文，Qoder token 不可得标注口径保留——2026-12-31 护栏轨：落 cost-mapping.md（含 v_run_cost 对照差异 D5-V2~V6 登记）
  - 验收：映射表经维护者确认；agent_budget_panel 展示口径与映射表逐项对账
- [ ] 合一账写入收敛：record_run_cost 与 loop/llm 旁路记账改写合一账同一写入点，store reserve/settle 保持唯一缰绳——2026-12-31 护栏轨仅完成记账点盘点登记（cost-mapping.md S1–S4），改写收敛依赖 store 扩展，未实施
  - 验收：同一 run 成本只在一个写入点落账（grep + 对账）；codex 与 model_loop 两引擎各真跑一条 Run 对账
- [ ] v_run_cost 改为合一账投影：视图 SQL 更新并补 PG 方言回归（json_extract 口径）——2026-12-31 护栏轨仅登记视图与映射表差异（D5-V2~V6），视图 SQL 未改、PG 回归未跑
  - 验收：PG 真实库回归全过；视图同 run 行与合一账逐字段一致
- [ ] 双账对账期满后 codex_cost_ledger 转只读保留，停写公告
  - 验收：对账期差异清零清单存档；停写后账本查询走合一账

### D6 取消收敛

- [x] 统一取消查询函数：令牌优先、标志镜像兜底，agent_supervisor 与 loop_engine._control_stop 等轮询点逐个切换——2026-12-31 核心轨：落 `agent_cancel.control_state/is_cancel_requested/is_pause_requested`，supervisor._check_control、loop _control_stop、agent_controls.check_control 已切换
  - 验收：逐点契约测试——发取消后各执行侧在最近轮询/轮次边界收场，迟到结果被丢弃、在途写记 unknown
- [x] 标志位降为镜像：cancel_requested 只许由令牌状态变更单向写入，直写点 grep 收敛到 agent_controls/agent_cancel 一处——2026-12-31 核心轨：写入口收敛为 agent_cancel.request_cancel（agent_controls 命令路径经此）；grep 清单：直接 UPDATE cancel_requested 仅剩 agent_run_store.set_cancel_requested（store 镜像 API 本体）与 new_attempt 的清零复位
  - 验收：grep 机检直写点清单与定稿一致
- [x] loop 直跑取消入口：未建统一 Run 的 loop 不许启动；已建的经统一 commands 端点取消（与 D2 联动）——2026-12-31 核心轨最小可用版：直跑启动自动建/挂统一 Run 并自持租约，取消经 agent_controls.cancel_run 生效（启动→取消→终态 cancelled 契约测试）；建 Run 失败时 root_run_error 留痕降级（未做硬拒绝，见 tasks 验证实测注记）
  - 验收：/api/loop 直跑路径取消点测（启动→取消→终态 cancelled 且 loop_runs/明细状态一致）

### D7 审批记录统一

- [x] plan 确认入 approvals：confirm_plan 决策以 action 类型落 agent_approvals，原响应形态不变——2026-12-31 核心轨：agent_approvals.record_run_decision + agent_runs_router.plan_confirm 双写
  - 验收：审批中心与 plan 确认点测；决策记录字段（决策人/时间/版本）与草稿审批同口径核查
- [x] waiting_input 答复入 approvals：send_message 的决策语义落 approvals，agent_messages 降为对话流水——2026-12-31 核心轨：_post_message 的 waiting_input 分支经 record_input_reply 双写，messages 原流水保留
  - 验收：看门狗超时推进、恢复逻辑改读 approvals 后回归全过
- [x] approval_mode 登记降级：per-run 模式只作 approvals 策略来源标注——2026-12-31 核心轨：approval_mode 增加 POLICY_SOURCE/policy_source() 标注口径，自动批准行为未改
  - 验收：自动批准路径（auto_approval_mode）行为等价点测，decided_by 留痕不变

### D9 追问上限

- [x] waiting_input 往返计数落 Run/approvals（随 D7 落点），上限 3 次配置化——2026-12-31 核心轨：input_reply 记录计数，CP_WAITING_INPUT_MAX_ROUNDS 配置，上限后 _raise_clarification 降级收尾 + input.gave_up 事件
  - 验收：构造 3 次未补齐用例——第 3 次后按缺失项降级收尾、落事件、不再挂起（定向测试）
- [x] 看门狗口径对齐：计数未达上限时不按超时擅自推进（定稿写明计数与超时的优先级）——2026-12-31 核心轨：优先级计数 > 超时写入 spec 定版注记与 supervisor.handle_clarification_timeout 守卫，watchdog 经该守卫生效
  - 验收：看门狗相关既有测试全过 + 新增优先级用例

## 3 · 执行器插件化

- [ ] 插件契约与注册表立项：契约条款落 spec.md §插件契约；codex_kernel / Qoder SDK agent / LoopEngine 三执行器先登记（任务类型白名单=非核心）后改造
  - 验收：注册表可查；未登记执行器建 Run 被拒（契约测试）
- [ ] codex_kernel 收口：其 supervisor 的记账改合一账（D5 联动）、预算中断改经 store 缰绳口径、事件只经 agent_events 的契约逐项对账
  - 验收：codex 引擎真跑一条非核心任务，事件/预算/成本在统一 Run 内全程可查，无第二套记录
- [ ] Qoder SDK 两条直调路径收口：supervisor 直调与 mcp delegate 改经同一插件入口或登记为契约内实现，预算/事件回写口径统一
  - 验收：两路径各真跑一条，Run 内事件与结算口径一致；call_qoder_cli 定版传输不动（grep 机检其签名与默认模型 Auto 未变）
- [ ] 核心链防委托门禁：五链图节点整包委托插件的调用在代码评审 + 契约测试双层拦截（节点表对账）
  - 验收：节点表逐节点标注执行归属，无核心节点标为插件整包

## 4 · D8 护栏下沉

- [x] 审批声明单字段定版：ToolSpec 字段二选一写死（approval_required / needs_approval），MCP registry approval_mode 与 supervisor 校验改派生，别名下线期成文——2026-12-31 护栏轨：定版 approval_required（不改名理由写入 spec.md D8 定版节），registry approval_mode 已改派生；supervisor 侧校验点未收敛（仍直读 PlanStep 声明），已登记待收敛
  - 验收：grep 机检——审批声明定义点只剩 ToolSpec 一处，其余为派生读取
- [x] fencing 下沉 execute_tool：执行前校验 run 的 fencing_token，迟到/失租执行被拒——2026-12-31 护栏轨：已落 tools_robust.execute_tool（经 store 校验、拿不到 store 降级记录），与 provenance/caps 统一走 CP_TOOL_GUARD_MODE 开关；默认 audit（只记录不拦截），enforce 复验 3 条存量用例未过（存量工具 provenance 附着率未达标），按纪律未转拦截、未改断言
  - 验收：构造失租后迟到工具调用被拒且落审计（定向测试）；先"记录不拦截"一轮命中统计存档后转拦截
- [x] provenance 强制：工具结果无 provenance 不许进 evidence/结论，执行器内校验——2026-12-31 护栏轨：执行器内判定与 ToolResult 标注已落（audit 默认），enforce 值内拦截注解与存量结果精确相等断言冲突，未转 enforce（见上条）
  - 验收：无 provenance 的结果被拦截用例全过；既有工具 provenance 附着率统计达标后再转拦截
- [x] caps 执行器内自查：execute_tool 按 run 预算自查步数/工具数/credits，不再依赖调用方 budget_check 回调（回调保留兼容一周期）——2026-12-31 护栏轨：已落（run_budget 参数优先、其次 store get_budget 自查，回调保留兼容），默认 audit 模式
  - 验收：超 caps 调用被拒口径与 store 缰绳一致（契约测试）
- [ ] 三路径同效收编：LoopTool 集与 MCP/delegate 路径调工具改经 execute_tool 或等价适配层——2026-12-31 护栏轨：MCP 路径已核对（base.py 全部出口经 gate 附 provenance，测试断言覆盖）；LoopTool 路径未收编，已登记待核心轨联动
  - 验收：三路径各跑同一 commit 工具用例，审批/fencing/provenance/caps 行为逐项一致

## 5 · D14 流程级仿真评测门

- [x] 【先行样板，实际排在 D15 第一链之前】客服链仿真集：真状态机 + mock 外部（模拟审批人批/改/拒脚本、mock writer 只记账），覆盖正常全程/审批三分支/失败回落三档/取消/checkpoint 恢复五组场景——2026-12-31 护栏轨：落 eval/flow_sim.py + flow_cases/support_chain.json（8 用例），tests/test_flow_sim_support.py 9 passed，writer 库外调用计数断言为 0，D13 auto_send=False 只读校验未动
  - 验收：仿真集在独立测试库可重复跑、全绿；writer mock 零真实副作用（库外调用计数为 0）
- [ ] 其余四链仿真集按样板复制（选品/Listing/热点/复盘）
  - 验收：每链至少五组场景齐全，清单与节点表分支逐项对应
- [ ] 上线门接通：链改版上线前必过该链仿真集 + gate.py 回归门，判红口径并入 release_check 一类入口；先 advisory 一轮后转硬门
  - 验收：故意改坏一节点（演示）时门禁判红拦截；仿真失败产出进 candidates 候选队列但不自动入黄金集
- [ ] 仿真用例维护口径成文：节点表变更必须同步仿真用例（评审检查项）
  - 验收：检查项写入本变更的交付清单模板

## 验证实测（收官时填写）

（待填）
