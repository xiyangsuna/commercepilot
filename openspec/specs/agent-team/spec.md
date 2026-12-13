# agent-team Specification

## Purpose

7 个 Agent 组成的电商运营团队：Supervisor 总控调度 Scout（数据抓取）、
Trend（热点分析）、Brand（品牌分析）、Selector（选品分析）、Support
（客服）、Reporter（报告），一句话目标产出带证据的结论，高风险动作经
人工审批。运行时为双层融合（LangGraph 外层编排 + OpenAI Agents SDK
内层执行），边界见 agent-runtime 规格；业务 Agent 只依赖
`agents/runtime.py` 的 AgentExecutor 接口。

## Requirements

### Requirement: 团队运行与步骤记录
系统 SHALL 提供 `POST /api/team/run {goal}`：Supervisor 按目标关键词路由
到相关专家 Agent，顺序执行，每步记录 Agent 名、动作、耗时、证据引用与
结论摘要，运行记录落盘可回放（`GET /api/team/runs/{id}`）。

#### Scenario: 选品类目标调度选品链
- **WHEN** 目标包含「选品/值得做/宠物用品」等选品意图
- **THEN** 运行记录包含 Scout、Trend、Selector、Reporter 步骤且每步有证据

#### Scenario: 运行可回放
- **WHEN** 调用 `GET /api/team/runs/{id}` 查询已完成运行
- **THEN** 返回与运行时一致的步骤序列、耗时与结论

### Requirement: 审批门
客服发送与选品下单建议 SHALL 为高风险动作：结论以 `pending_approval`
状态产出，只有显式批准 API 调用后才转为 `approved`，批准记录操作者与
时间；未批准时系统 MUST NOT 声称已发送/已下单。

#### Scenario: 未批准不发送
- **WHEN** Support Agent 产出回复草稿但无人批准
- **THEN** 工单状态保持 `pending_approval`，系统不标记已发送

### Requirement: 双框架边界
跨 Agent 的控制流 SHALL 只由 LangGraph 图边决定；OpenAI Agents SDK 的
handoffs SHALL 只发生在单个节点内部，MUST NOT 把控制权交出图外。
业务 Agent SHALL 只依赖 AgentExecutor 接口，MUST NOT 直接导入任一框架
的编排原语到业务逻辑中。

#### Scenario: 客服 handoff 不出节点
- **WHEN** 客服节点内 Triage 把工单 handoff 给退货专员
- **THEN** 图状态仍停留在 Support 节点，节点结束后由图边决定下一步

#### Scenario: 更换 Executor 不影响 API
- **WHEN** Executor 从 RuleExecutor 切换为 OpenAISDKExecutor
- **THEN** `/api/team/run` 请求/响应结构与既有测试保持通过

### Requirement: 引擎模式明示
系统 SHALL 在健康检查与运行记录中标明引擎模式：无 BYOK 配置时为
`rules`（规则引擎），配置 DeepSeek/Ollama 后为 `llm-assisted`；规则模式
MUST NOT 编造 LLM 风格的自由文本结论，结论必须可追溯到证据与公式。

#### Scenario: 无密钥运行
- **WHEN** 未配置任何模型密钥时运行团队
- **THEN** 运行记录 `engine_mode` 为 `rules` 且结论带证据引用

### Requirement: Critic 质疑 Agent
团队 SHALL 新增 Critic Agent（团队共 9 个 Agent：Supervisor、Scout、
Trend、Brand、Selector、Support、Reporter、Critic、以及 Pipeline
中的 Listing/Launch 专家）。Critic SHALL 专职挑结论毛病：证据不足、
口径不一致、幸存者偏差、价格带误读、样本偏差；输出结构化质疑并
触发补查或进入报告反方证据。Critic MUST NOT 直接改写专家结论。

#### Scenario: Critic 质疑价格带误读
- **WHEN** Selector 以 1688 工厂价当终端价计算毛利
- **THEN** Critic 提出口径不一致质疑并要求利润复核标注口径

### Requirement: 调查计划调度
Supervisor 在深度分析模式 SHALL 先产调查计划再调度 Scout 取证，
并依据 Critic 质疑决定补查或合成；计划与调度决策 SHALL 写入
推理轨迹。

#### Scenario: 计划驱动取证
- **WHEN** 调查计划要求价格带样本 ≥20
- **THEN** Scout 取证任务包含多平台商品搜索且轨迹记录该决策
