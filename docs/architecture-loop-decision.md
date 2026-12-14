# 架构决策记录：图管骨架，循环管推理（deep2-loop）

日期：2026-12-14。状态：已批准并实现（OpenSpec 变更 deep2-loop）。

## 背景

CommercePilot 原有双层运行时：LangGraph 外层 StateGraph（流水线
阶段流转、interrupt 审批、SQLite checkpointer）+ OpenAI Agents
SDK 名义内层（实际由 LLMExecutor 以 LLMClient.chat_json 自研
工具循环实现）+ 共享 MCP 工具注册表。深度分析走六阶段固定链：
计划阶段一次性定死取证工具清单，取证阶段无论证据是否充分都把
清单跑完；证据不足时没有「再查一轮」的通道，证据已充分时也
不能提前停。开放推理被固定流程束缚。

JD 证据（Boss JD 调研口径，189 份 JD，2026-12-13 定稿）：
LangGraph 在 Agent 开发类 JD 中出现 22/51，任务规划能力出现
26/189。岗位要的是「图编排 + 自主规划循环」的组合：能用图
管住流程与审批，也能让 Agent 自主规划、迭代取证、反思停机。

## 决策

**LangGraph 收敛为编排骨架，自主循环 Agent 为核心推理引擎。**

- 骨架（LangGraph，不改）：流水线阶段流转、人工 interrupt
  审批、checkpointer 恢复、确定性业务流程（选品→上架→开店
  的审批链）。这些是「流程正确性」问题，图的状态机语义最合适。
- 推理（LoopEngine，新增）：深度分析、热点解读、客服对话三类
  开放任务走自主循环——规划→工具取证→反思证据充分性→不足
  继续查→产出结论。循环引擎以服务（run_loop_task）与节点
  （loop_node，LangGraph 节点签名）两种形式被骨架调用；骨架
  节点内同步跑循环，结论与轮次回写图状态。
- 结论质量门不随推理方式改变：深度分析结论仍过链条
  Critic+合成硬门槛（独立来源 ≥2、Critic 跑完、带价样本
  达标、未决 high 证据深度质疑拦截），循环只改变「证据怎么
  收集」，不改变「结论凭什么放行」。

## LoopEngine 二选一取舍

选项 (a)：基于 OpenAI Agents SDK Runner 工具循环扩展。
选项 (b)：自研循环调度现有工具注册表。**选 (b)。**

理由：

1. **缰绳需要逐轮控制权。** 四道硬约束（步数预算、成本上限、
   证据增量停滞、Critic 门禁）要求引擎在每一轮拿到工具结果
   后做证据账本核算与停机裁决。SDK Runner 是黑盒循环，只
   暴露 max_turns 与结果回调，无法在轮次间插入证据指纹去重、
   成本台账逐轮落账与反思停机；硬凑只能在外层再包一层循环，
   等于自研。
2. **现有代码已实际选了 (b) 的雏形。** LLMExecutor
   （OpenAISDKExecutor 仅为兼容别名）走 LLMClient.chat_json
   自研工具循环已久，含工具健壮包装、证据引用校验与降级；
   LoopEngine 是把该已验证模式泛化为带反思与缰绳的正式循环，
   而非引入第二套循环语义。
3. **传输兼容。** LLM 规划需同时支持 LiteLLM 网关、httpx
   直连与 Muse 文件队列桥接（OpenAI 形状响应）；LLMClient
   已统一这三条传输与成本熔断，SDK Runner 需另接模型客户端，
   桥接形状适配成本更高。
4. **可观测粒度。** 逐轮 trace（计划/工具/增量/反思/预算）
   是产品要求（分析现场逐轮展开）；自研循环天然逐轮落事件，
   Runner 的 tracing 是另一套体系且默认关闭
   （OPENAI_AGENTS_DISABLE_TRACING=1）。

代价（诚实记录）：自研循环需自己维护工具调用协议解析与
消息回填（已由 LLMClient._parse 承担大半）；SDK 的 handoff/
guardrail 等高级特性不用——本产品的多 Agent 协作在骨架层
（图节点+专家并行）已覆盖，循环内不需要 agent 间 handoff。

## 四道缰绳（硬约束）

| 缰绳 | 实现 | 触发语义 |
|---|---|---|
| 步数预算 | LoopConfig.max_steps，默认 12，一轮取证=一步 | 达上限停，stop_reason=step_budget |
| 成本上限 | LLM 用量逐轮 record_usage 落 llm_usage 台账，累计达 max_cost_cny（默认取 LLM 配置）停 | stop_reason=cost_cap，明示累计/上限 |
| 证据增量 | 证据指纹（种类+标题+来源+平台+URL+关键数字哈希）去重计数，连续 2 轮零增量停 | stop_reason=no_new_evidence；重复样本不虚增证据 |
| Critic 门禁 | 分析复用 run_critic+synthesize 硬门槛；热点/客服复用 critic.critique+任务硬检查 | 不过门禁结论降「证据不足」，status=blocked_by_critic |

规划器提议、引擎裁决：反思（证据充分性）由引擎按证据账本
确定性计算，LLM 规划器只决定「下一轮查什么」，不能绕过
缰绳宣布完成。无 LLM key 时规则规划器按证据缺口优先级迭代
取证，产出标注 rule 模式；LLM 规划失败降级规则规划并明示
degraded，绝不把规则产出冒充 LLM 推理。

## 与固定链的关系

六阶段链保留（计划确认 UX 与链条回放仍有价值），循环是
并行可选的推理路径：同一问题可走链条（计划先行、工具清单
固定）或循环（边查边反思、证据不足扩查、充分提前停）。
A/B 实测见 docs/eval/loop-ab-report.md：黄金集命中率两臂
相同，循环的代价是逐轮 trace 落库带来的延迟，收益是工具
调用更少（端到端 7–8 vs 10）与「证据不足可扩查」通道。

## 后果与后续

- 骨架节点接入：pipeline 节点可调用 loop_node 同步跑分析
  循环（本次未改流水线，接入点已备）。
- 循环轮次进 trace_events，回放接口逐轮展开；前端
  LoopRoundsView 在分析现场展示轮次/证据增长/预算/缰绳。
- 后续可做：循环内并行取证（同轮多工具并发）、LLM 反思
  参与充分性裁决（当前为确定性账本裁决）、循环策略按任务
  类型调优（步数预算分级）。
