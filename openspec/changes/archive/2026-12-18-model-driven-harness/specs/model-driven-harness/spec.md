# model-driven-harness Specification

## Purpose
模型驱动的 Agent 执行循环：模型逐歩采样决定工具与参数、观察结果
回喂、反思由模型产出，思考与工具过程以流式事件全程可见；确定性
证据门、预算与审批作为缰绳，终局由 Critic 与证据充分性判定
verified/partial。

## ADDED Requirements

### Requirement: 模型驱动主循环
系统 SHALL 以模型逐歩采样为默认执行循环：每一步模型决定工具与
参数，工具结果作为 observation 回喂模型，模型据此决定下一步或
给出结论；计划 SHALL 由模型经 update_plan 工具维护为可见待办，
不再作为执行前契约。

#### Scenario: 选品任务模型选工具
- **WHEN** 用户提交选品任务且 Qoder SDK 可用
- **THEN** 工具调用的 decider 来源为 model，事件流含模型工具选择留痕

### Requirement: 思考流式可见
系统 SHALL 将模型流式增量映射为既有事件契约：文本增量为
message.delta，工具调用前的意图说明为 reasoning.delta 摘要通道，
工具参数增量为 tool.progress；原始思维链 SHALL NOT 直通前端。

#### Scenario: 思考事件非零
- **WHEN** 任务经模型驱动循环执行
- **THEN** reasoning.delta 与 message.delta 计数均大于 0 且前端可见

### Requirement: 写审批门不回退
写类工具 SHALL 经 propose→人工审批→执行桥，模型不得直接执行写
动作；can_use_tool SHALL 作为第二道门拒绝未审批写调用。

#### Scenario: 客服草稿生成与发送分离
- **WHEN** 客服任务需要回复客户
- **THEN** 模型产出草稿正文，发送动作生成审批卡且未批准前不执行

### Requirement: 意图快速通道
闲聊与能力问答类意图 SHALL 走模型直答快速通道并流式呈现，
SHALL NOT 套闭环全流程。

#### Scenario: 闲聊正面回答
- **WHEN** 用户问「你好，你能做什么」
- **THEN** 结论正面回答能力问题且总时长显著低于全流程基线

### Requirement: 旧同步路径下线
POST /api/team/run SHALL 被移除；TeamCenter 重跑 SHALL 走
POST /api/agent/tasks 异步受理。

#### Scenario: 重跑秒回
- **WHEN** 用户在 TeamCenter 点重跑
- **THEN** 受理在 2 秒内返回 run_id 且事件流可见

### Requirement: 诚实回退
SDK 或模型不可用时系统 SHALL 回退既有规划路径并在事件与回执中
标注 execution_mode，SHALL NOT 伪造流式增量。

#### Scenario: SDK 不可用
- **WHEN** qoder-agent-sdk 导入失败
- **THEN** 任务仍完成且回执标注回退模式

### Requirement: 模型可选择与统一路由
主循环 SHALL 经统一模型路由层采样，不得写死单一 provider；系统
SHALL 提供全局默认模型与按角色（规划/执行/反思/结论）选择并
持久化，新任务按选择生效；无 key 的 provider SHALL 显示
needs_config，填 key 后可通。Qoder CLI 为默认生效模型。

#### Scenario: 切换模型跑同一问题
- **WHEN** 管理端切换到另一个已配置模型并提交同一问题
- **THEN** 事件流结构与默认模型一致，run 标注实际模型与流式模式

### Requirement: 流式能力矩阵分流
系统 SHALL 按 provider 能力档位（stream_full/stream_text/staged）
分流事件产出；staged 档位 SHALL 以分阶段思考摘要降级并在 UI
明示，SHALL NOT 伪造 token 流。

#### Scenario: 非流式模型降级明示
- **WHEN** 所选模型为 staged 档位
- **THEN** 思考区标注分阶段呈现且无伪造增量事件

### Requirement: 意图识别为第一步
每个任务的第一步 SHALL 由模型做意图识别并产出 intent.identified
事件（intent/confidence/rationale/route），位于任何工具事件之前；
route 决定快速通道或完整循环；模型不可用时规则回退并标注来源。

#### Scenario: 意图事件先行
- **WHEN** 任一任务被受理
- **THEN** 事件流中 intent.identified 出现在首个 tool.started 之前

### Requirement: 问题拆解为第二步
完整循环路径 SHALL 由模型将问题拆解为子问题清单并经 update_plan
产出 plan.updated 初始事件，执行中状态随步更新；快速通道 SHALL
跳过拆解但保留意图事件。

#### Scenario: 拆解清单留痕
- **WHEN** 选品任务进入完整循环
- **THEN** 事件流含 plan.updated 初始拆解且步骤状态随执行推进
