# Harness 设计（《深入理解 AI Agent》第 1 章对齐）

书中核心判断：**生产实现 = Model + Harness**，模型之外的竞争力在
Harness——上下文管理、跨会话上下文、工具接口与约束、验证、纠正五项
功能。本文记录 CommercePilot 的 Harness 设计与代码位置；逐章映射与
验证证据见 `docs/agent-book-mapping.md`。

## 1. 总体结构：双层 Harness

| 层 | 载体 | 职责 |
|---|---|---|
| 外层编排（工作流式） | LangGraph `backend/app/agents/graph.py`、`analysis_graph.py`、`pipeline_graph.py` | 状态机、路由、checkpoint、审批中断、迭代上限 |
| 内层执行（自主式） | `backend/app/agents/runtime.py` 双执行器 | 节点内工具循环与结论组织 |
| 确定性服务层 | `backend/app/services/`（selection/hotspots/brands/support/reports/knowledge） | 全部数值计算：利润、五维评分、热点速度、置信度——LLM 不碰数字 |
| 约束层 | `backend/app/agents/guardrails.py` | 输出护栏：超政策承诺/敏感词/编造订单号 tripwire 降级、断言-证据校验 |

编排模式取书中"工作流与自主 Agent 混合"：外层用规则路由
（`route_goal()` 按目标关键词分派专家链）保证流程可预期，节点内由
执行器自主调工具，保证局部灵活。

## 2. 状态管理

- **运行状态**：`TeamState`（TypedDict：run_id/goal/route/steps/
  conclusions/approvals/status）与 `AnalysisState`（调查计划/证据池/
  质疑/结论）。专家间只经 State 传递结论与证据引用，中间材料不全量
  互传（上下文隔离，见第 10 章交接设计）。
- **持久化**：LangGraph `SqliteSaver` checkpoint（`checkpoints.db`）
  支持中断恢复；业务侧 `runs`/`analysis_runs`/`pipeline_runs` 表存
  完整 payload，`trace_events` 追加式落事件级轨迹（只增不改：
  seq/agent/node/duration/executor/model/tokens/cost）。
- **跨会话上下文**：checkpoint + 轨迹落库使任一运行可按 id 回放；
  商家级长期记忆（案例记忆检索）由 v0.3 书对齐块补齐，见映射文档
  第 3 章条目状态。

## 3. 工具注册

单一注册表 `backend/app/agents/tools_registry.py`：

- `LOCAL_TOOLS`：5 个任务级工具（search_hotspots / get_brand /
  calc_profit / triage_ticket / analyze_selection），一份定义双框架
  共用——规则执行器直接调函数，SDK 执行器经 `build_sdk_tools()`
  包装为 Agents SDK function tools。
- `MCP_TOOL_SOURCES`：MCP 工具源注册（cn-ecommerce-search /
  sorftime / zoodata），默认关、env 启用，健康检查走
  `sources/mcp_adapters.py`。
- 工具设计规范（分类/描述质量/按需加载/健壮性）见
  `docs/tool-design-spec.md`；超时/重试/幂等/权限域/审计的健壮层
  由 v0.3 工具健壮块落地，状态见映射文档第 4 章。

## 4. 双执行器边界

`runtime.py` 定义统一接口 `AgentExecutor.run_expert(agent, task) ->
ExpertOutput`（Pydantic 结构化输出：conclusion/evidence/data/
guardrail_tripped/handoff_path）：

| | RuleExecutor | OpenAISDKExecutor |
|---|---|---|
| 触发 | 无 `OPENAI_API_KEY`（默认） | 有 key 时 `get_executor()` 切换 |
| 行为 | 直接调 `nodes.RULE_HANDLERS` 确定性处理 | 先跑确定性处理得数值与证据，再经 SDK Runner 工具循环组织结论；回写时 `data`/`evidence` 以确定性结果为准 |
| 成本 | 0（trace 明示） | token/成本落 trace_events |
| 护栏 | 规则护栏 `apply_guardrail` | 另加 SDK output guardrail（Support） |

边界铁律：**执行器只影响文本组织，不影响数值**。同一任务在两种
执行器下数值结论一致，这是评估可比性与无 key 可演示的前提。

## 5. 运行生命周期

团队运行（`graph.py: run_team / resume_team`）：

```
POST /api/team/run → route_goal 定专家链 → 逐专家执行（写 steps/conclusions，
Selector go / Support 发送登记 pending 审批）→ approval 节点
  ├─ 无待审批 → completed
  └─ 有待审批 → interrupt 暂停（status=awaiting_approval，checkpoint 落盘）
POST /api/team/runs/{id}/resume {decision} → Command(resume) → 审批落状态 → completed
```

深度分析（`analysis_graph.py: run_analysis`）：plan（调查计划）→
gather（取证入证据池）→ analyze（多专家）→ critic（结构化质疑）→
route_after_critic（质疑可解则 replan 补查，迭代上限防循环失控）→
synthesize（置信度+敏感性结论）。全程 `TraceRecorder.emit` 写轨迹。

开店决策链（`backend/app/agents/pipeline_graph.py`）：分析→选品→Listing→Launch，
两道审批门，产物落 `artifacts` 表并可导出上架包。

失败语义：数据源失败回退演示数据并明示 `is_demo`；工具失败不编造
结果；运行状态机（awaiting_approval/completed/failed）落库可查。

## 6. 审批语义（HITL）

- **什么要批**：一切不可逆或对外动作——客服消息发送、选品下单
  （go 结论）、开店决策链三道门、进化提案合并（v0.3）。
- **怎么批**：LangGraph `interrupt` 暂停整图，审批项（type/ref_id/
  status）随 checkpoint 落盘；`resume` 传 approve/reject 后逐项落
  决策与时间戳。工单侧另有 approve/reject 接口，重复批准返回 409。
- **驳回语义**：驳回后动作不执行，运行以 completed 收尾但审批项
  标记 rejected 并保留记录（可审计），不静默丢弃。
- **护栏先行**：审批前护栏已拦截明显违规（如超政策承诺降级为规则
  草稿），人工面对的是"是否发送合规草稿"而非"替 AI 兜底违规"。

## 7. Harness 五项功能对照

| 书中功能 | 本项目实现 | 状态 |
|---|---|---|
| 上下文管理 | 确定性证据注入 + State 隔离；v0.3 补组装层/状态栏/压缩 | 部分→v0.3 |
| 跨会话上下文 | checkpoint + trace 回放；案例记忆 v0.3 | 部分→v0.3 |
| 工具接口与约束 | 注册表 + 审批门 + 护栏；健壮层 v0.3 | 部分→v0.3 |
| 验证 | pytest 全量 + 黄金评估集门禁（v0.3）+ 断言-证据校验 | 部分→v0.3 |
| 纠正 | 护栏降级、Critic 质疑触发补查、数据源回退链 | 已有 |

状态细节与证据文件见 `docs/agent-book-mapping.md` 逐章回填。
