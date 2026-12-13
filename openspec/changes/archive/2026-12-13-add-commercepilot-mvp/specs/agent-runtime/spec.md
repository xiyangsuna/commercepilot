# agent-runtime Specification

## Purpose

双层运行时：LangGraph 管外层控制流（StateGraph、条件边、SQLite
checkpointer、interrupt 审批），OpenAI Agents SDK 管节点内执行
（Agent/Runner 工具循环、handoffs、guardrails）。AgentExecutor 接口
统一两个实现，无密钥时确定性降级。

## ADDED Requirements

### Requirement: 外层图编排与 checkpoint 续跑
团队运行 SHALL 由 LangGraph StateGraph 编排，typed state 承载目标、
证据、结论与审批状态；每个节点完成 SHALL 经 SQLite checkpointer 落盘；
进程中断后 SHALL 能以同一 thread_id 恢复未完成运行。

#### Scenario: 中断后恢复
- **WHEN** 运行在审批 interrupt 处暂停后进程重启
- **THEN** 以 thread_id 恢复后可继续执行至完成

### Requirement: interrupt 人工审批
客服批准发送与选品下单建议 SHALL 以 LangGraph `interrupt()` 暂停运行，
运行状态记为 `awaiting_approval`；批准/拒绝经 resume 接口恢复，
拒绝时 SHALL 走 No-Go/驳回分支并记录。

#### Scenario: 批准后继续
- **WHEN** 运行停在审批门且调用 resume 批准
- **THEN** 运行继续完成且审批记录含决策与时间

### Requirement: 节点内 SDK 执行与 handoff 边界
OpenAISDKExecutor 下，专家节点 SHALL 以 `Runner.run(agent, ...)` 执行
工具循环并以 Pydantic output_type 写回图状态；handoffs SHALL 只发生在
节点内部（客服 Triage→专员），MUST NOT 跨节点移交控制权。

#### Scenario: 客服节点内 handoff
- **WHEN** 工单被 Triage 判定为退货
- **THEN** 节点内 handoff 到退货专员且 handoff 路径记入步骤记录

### Requirement: Guardrail 拦截降级
客服草稿输出护栏 SHALL 拦截超政策退款承诺、敏感词与编造订单信息；
选品结论护栏 SHALL 拦截无证据结论。tripwire 触发时节点 SHALL 降级为
规则草稿/规则结论并在步骤中标记 `guardrail_tripped=true`，MUST NOT
把被拦截内容作为结论输出。

#### Scenario: 编造订单信息被拦截
- **WHEN** 草稿包含知识库中不存在的订单号承诺
- **THEN** guardrail tripwire 触发，输出规则草稿且步骤带标记

### Requirement: Executor 双实现切换
系统 SHALL 提供 AgentExecutor 接口与两个实现：RuleExecutor（默认，
无 key 完整跑通）与 OpenAISDKExecutor（有 OPENAI_API_KEY 时启用）。
两者 SHALL 通过同一接口契约测试；引擎模式 SHALL 在 API 中明示。

#### Scenario: 无 key 全量可用
- **WHEN** 环境无任何模型密钥
- **THEN** 全部 API 与测试以 RuleExecutor 通过

### Requirement: Tracing 关联与无 key 禁用
无 OpenAI key 时 SDK tracing SHALL 被禁用或换本地 processor，tracing
失败 MUST NOT 拖垮运行；有 key 时 trace_id SHALL 与 run_id/thread_id
关联落库并可在运行记录中查看。

#### Scenario: 无 key 运行不因 tracing 失败
- **WHEN** 无 key 环境运行团队
- **THEN** 运行正常完成且不产生 tracing 报错

### Requirement: 共享工具注册表
MCP 数据源与本地工具 SHALL 只在 `agents/tools_registry.py` 注册一份；
SDK 节点与 LangGraph 节点 SHALL 消费同一注册表，MUST NOT 出现两套
工具定义。

#### Scenario: 工具只定义一份
- **WHEN** 检查工具注册表与节点代码
- **THEN** 每个工具只有一个定义入口

### Requirement: 确定性逻辑不进 LLM 循环
利润测算、五维评分、热点速度、品牌 SOV SHALL 为纯 Python 计算，
MUST NOT 由 LLM 生成或改写其数值结果。

#### Scenario: 利润数字可复现
- **WHEN** 同一参数在两种 Executor 下测算利润
- **THEN** 数值结果完全一致
