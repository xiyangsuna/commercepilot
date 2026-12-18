# Change: 思考链连贯性改造（Codex 对标）

## Why

用户 2026-12-17 18:47 追加要求：「整个思考链条等等，从任务执行到
结束要可以丝滑的结束啊」。审计修复后思考链断裂从 7 类高频降至 2
类低频（21/24 任务零断裂），残留断裂为「反思/补查未说清为什么」
（R4/R5）。C 线对标 Codex（docs/tool-health-plan.md §5）定位三处
呈现差距：推理摘要不流式（rationale 整轮一次性给出，33–112s 规划
期只有里程碑）、计划修订无聚合事件（plan.revised 未登记契约、前端
靠多类事件拼计划全貌、修订原因需自行渲染 diff）、中途推理无结构
化证据引用（用户看得到结论引用了什么，看不到中途每一步为什么这
么走）。本包按 Codex 的 reasoning item / turn/plan/updated / 工具
结果回喂呈现三机制补齐，并统一反思与终局充分性口径（审计 §6.4），
使思考链从任务开始到完成回执一条线连贯可见，丝滑度指标不回退。

## What Changes

- thinking-chain（新能力）：流式推理摘要——模型层支持流式时下发
  reasoning.delta（item_id 关联轮次，completed 落权威全文）；非
  流式模型下 plan.phase 里程碑细化为带内容的阶段摘要（由确定性
  状态生成，如「已读 3 条证据，正在比对价格带」，不编造推理）；
  前端推理区双区渲染（稳定前缀锁定、尾部可变）防跳变。
- plan.updated 聚合事件：每次计划/步骤状态变更下发完整步骤状态表
  （step_id/title/status），前端计划卡只消费这一条通道原地更新
  （Codex turn/plan/updated 同构）；plan.revised 登记进
  EVENT_CONTRACT_ALL 并补字段保证集（plan_version/added_steps/
  rerun_steps/reason/human_summary）。
- 计划修订原因人话化：human_summary 说清「因为缺什么所以改什
  么」（如「成本假设被新证据推翻，研究步重跑」），修订事件与计划
  卡同步呈现。
- 中途推理结构化引用：plan.round/reflection.round 增
  based_on_evidence_ids + tool_result_refs（tool_call_id→
  evidence_ids 映射）；前端推理行内渲染证据角标（点开即证据卡）；
  下一轮 rationale 强制引用上轮工具产出（规则路径确定性拼接，
  LLM 路径 prompt 要求引用 evidence id 并校验）。
- 统一充分性口径：步末反思与终局判定共用同一充分性函数（证据种
  类+来源数+闭环专属项如带价样本）；反思 sufficient=False 时
  note 必含「缺 X，因为 Y，所以查 Z」三段；补查文案与实际走向
  一致（修复成功后不被异口径复检推翻）。
- 工具失败呈现联动：工具卡按 error_kind 渲染「已自动换路线/改参
  重试」状态，与 route.* 事件联动，思考链不断档。
- 丝滑度不回退：新事件全部登记事件契约与前端注册表；验收复测首
  内容中位 ≤0.3s、最大静默中位 ≤4.5s、>10s 静默 0、终态必达
  24/24、故障注入 24 项全过；v24 截图含完整思考链一条线样本。

## Impact

- Affected specs: thinking-chain（新）；event-streaming /
  item-lifecycle（新事件登记与契约扩展，向后兼容）；agent-run-
  protocol（plan.updated/reasoning.delta 契约）。
- Affected code: backend/app/agent_events.py（契约登记）、
  agent_supervisor.py（plan.updated 发射/反思口径/引用字段）、
  agent_thinking.py（统一充分性/三段文案）、模型层流式摘要下发、
  前端计划卡/推理区/工具卡。
- 借用决策：Codex（Apache-2.0）reasoning item 与 plan/updated 模
  式重写、文件头署名，不移植代码本体；决策落 docs/borrow-list.md。
