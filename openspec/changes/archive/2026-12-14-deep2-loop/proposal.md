# deep2-loop：LangGraph 收敛为编排骨架 + 自主循环 Agent 为核心推理引擎

## Why

现有深度分析是六阶段固定链（understand→plan→gather→experts→
critic→synthesize）：取证工具清单在 plan 阶段一次性定死，gather
无论证据是否已充分都把清单跑完，证据不足时也没有「再查一轮」
的通道——开放推理被固定流程束缚。Boss JD 调研口径（189 份
JD）显示 LangGraph 出现 22/51（Agent 开发类）、任务规划
26/189，岗位要的是「图编排 + 自主规划循环」的组合能力，而不是
把每一步推理都写死成图节点。本变更把 LangGraph 收敛为编排
骨架（流水线阶段流转、interrupt 审批、checkpointer 不动），
开放推理改由自主循环引擎承担：规划→工具取证→反思证据充分性
→不足继续查→产出结论，并用四道硬缰绳（步数预算、成本上限、
证据增量检查、Critic 终审门禁）约束循环不失控。

## What Changes

- 新增 LoopEngine（backend/app/agents/loop_engine.py）：自研
  循环调度现有工具注册表与链条取证工具（取舍见
  docs/architecture-loop-decision.md：不基于 OpenAI Agents
  SDK Runner 扩展——Runner 为黑盒循环，只暴露 max_turns，
  无法做逐轮证据增量反思/成本缰绳/trace 粒度控制；且现有
  LLMExecutor 已实际绕开 SDK Runner 走 LLMClient.chat_json
  自研工具循环，本引擎将其泛化为带反思与缰绳的正式循环）。
- 三类开放任务切自主循环，各给可运行入口
  （backend/app/agents/loop_router.py）：
  - 深度分析：循环增量取证（选品/分布/竞品/热点/品牌/知识/
    风险/成本工具按反思缺口逐轮调度，证据不足可扩查），结论
    复用链条专家+Critic+合成硬门槛（只读调用 analysis_chain）。
  - 热点解读：循环取证（热点检索/品牌/数据源盘点/趋势推断），
    产出带证据引用的解读结论，过 Critic 门禁才放行。
  - 客服对话：循环分流→政策取证→草稿生成，产出待人工审批
    草稿（永不自动发送），护栏+Critic 门禁拦截不合格草稿。
- 四道缰绳（真实现+测试）：步数预算（可配置，默认 12 步）；
  成本上限（与成本台账联动：逐轮 record_usage 落 llm_usage
  事件，累计达上限即停并明示原因）；证据增量检查（证据指纹
  去重，连续两轮无新证据即停）；Critic 终审门禁（结论不过
  Critic 不放行，降为「证据不足」并列原因）。
- 无 LLM key 时规则版循环（固定策略迭代取证：按证据缺口
  优先级逐轮补查），产出诚实标注 rule 模式，不假装 LLM 推理；
  LLM 规划失败时降级规则规划并明示 degraded。
- 可观测：每轮（计划/工具调用/证据增量/反思结论/预算状态）
  写 trace_events（复用 observability），回放接口逐轮展开。
- 前端：新增 LoopRoundsView（轮次列表/证据增量/预算成本
  进度/缰绳状态），接入深度分析页 AnalysisStudio。
- 评估：A 线链黄金集（backend/app/eval/chain_golden.py，
  只读引用）上做循环 vs 固定链 A/B：命中率/置信校准（ECE）/
  延迟/成本 + 循环指标（平均步数、证据增量曲线、预算内完成
  率、Critic 拦截率），报告 docs/eval/loop-ab-report.md，
  数字如实（含循环更慢更贵的代价）。
- 架构决策记录 docs/architecture-loop-decision.md（图管骨架、
  循环管推理；JD 证据口径；LoopEngine 二选一取舍）。

## Impact

- 改动文件：backend/app/agents/loop_engine.py（新）、
  backend/app/agents/loop_router.py（新）、
  backend/tests/test_loop_engine.py / test_loop_router.py /
  test_loop_ab.py（新）、frontend/src/components/
  LoopRoundsView.tsx（新）+ AnalysisStudio.tsx 最小接入、
  docs/architecture-loop-decision.md（新）、
  docs/eval/loop-ab-report.md（新）、
  backend/evidence/deep2-loop/*、本变更目录。
- 不改：analysis_chain.py（A 线，只读调用 run_experts/
  run_critic/synthesize 等）、main.py（loop_router 注册由
  协调者合并，汇报给片段）、tools_registry.py（只读复用）、
  LangGraph 流水线（骨架不动，循环引擎以 loop_node 服务
  形式可被骨架调用）、README/能力矩阵（G 线同步）。
- LLM 口径：有 key/桥接走 LLM 规划；无 key 走规则版循环并
  标注；评测数字按实际运行口径报告，不编造。
