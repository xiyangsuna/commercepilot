# agent-runtime Specification

## Purpose

双层运行时：LangGraph 管外层控制流（StateGraph、条件边、SQLite
checkpointer、interrupt 审批），OpenAI Agents SDK 管节点内执行
（Agent/Runner 工具循环、handoffs、guardrails）。AgentExecutor 接口
统一两个实现，无密钥时确定性降级。

## Requirements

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
无 LLM 配置时完整跑通）与 LLMExecutor（配置任一 OpenAI-compatible
LLM 时启用：显式 LLM_BASE_URL/LLM_API_KEY/LLM_MODEL、DEEPSEEK_API_KEY
或 OPENAI_API_KEY）。两者 SHALL 通过同一接口契约测试；当前模式 SHALL
在 API 中明示为「LLM 模式」或「规则模式（未配置 LLM）」，且 MUST NOT
暴露密钥。

#### Scenario: 无 key 全量可用
- **WHEN** 环境无任何模型密钥
- **THEN** 全部 API 与测试以 RuleExecutor 通过，状态接口明示规则模式

#### Scenario: DeepSeek 直连启用
- **WHEN** 环境仅配置 DEEPSEEK_API_KEY
- **THEN** 执行器为 LLMExecutor 且 provider 明示为 deepseek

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

### Requirement: LLM 主导推理与工具取证
LLMExecutor 下，专家节点 SHALL 由 LLM 主导推理：LLM 经 function
calling 调用权限域内工具取证（工具执行经健壮层：权限校验、超时、
重试、审计），再输出结构化结论。数值结论 SHALL 只来自工具返回的
确定性服务结果——输出 `data` SHALL 由工具结果组装，LLM MUST NOT
写入或改写数值；每条断言 SHALL 引用证据池中的证据 id，无有效引用
的断言 SHALL 降级标注为推测且不计入证据量。

#### Scenario: LLM 取证后下结论
- **WHEN** Trend 专家在 LLM 模式运行
- **THEN** LLM 调用热点工具取证，结论断言引用工具证据 id，data 中
  热点数值与工具返回一致

#### Scenario: 编造引用被降级
- **WHEN** LLM 断言引用不存在的证据 id
- **THEN** 该断言被标注为推测（无证据）且引用被剔除

### Requirement: LLM 成本与可靠性边界
LLM 调用 SHALL 有超时与退避重试上限；单次专家运行 SHALL 有成本
上限（按 token 用量与配置单价计量），超限 SHALL 熔断并降级；
LLM 不可用、超时、成本超限或结构化输出经修正仍不合规时，节点
SHALL 降级为 RuleExecutor 结果并在输出中明示 `degraded=true` 与
降级原因，MUST NOT 静默冒充 LLM 已执行。用量（token/成本/耗时/
重试/工具调用次数）SHALL 记入输出供指标读取。

#### Scenario: 成本超限降级
- **WHEN** 单次运行累计成本达到配置上限
- **THEN** 停止继续调用 LLM，输出规则结果且 degraded 明示成本超限

#### Scenario: LLM 服务不可达降级
- **WHEN** LLM 接口超时或 5xx 且重试耗尽
- **THEN** 输出规则结果且 degraded 明示不可达原因

### Requirement: LiteLLM 网关与成本台账
LLM 调用 SHALL 经 LiteLLM 库嵌入式网关统一路由（DeepSeek、百炼
DashScope、Ollama、OpenAI 与任意 OpenAI-compatible 服务），不另起
代理服务。网关 SHALL 支持多 provider fallback（主 provider 失败后
按配置顺序切换并明示）与调用限流。每次专家运行与物料生成的用量
（token、费用、耗时、重试、工具调用、所用 provider/model）SHALL
落成本台账（trace_events llm_usage 事件），并可按运行聚合查询，
供经营复盘消费。LiteLLM 不可用时 SHALL 回退 httpx 直连并明示。

#### Scenario: 主 provider 失败自动 fallback
- **WHEN** DeepSeek 调用重试耗尽且配置了 OpenAI 备用 key
- **THEN** 网关切换 OpenAI 完成调用，用量记录明示 fallback provider

#### Scenario: 成本台账可复盘
- **WHEN** 一次团队运行完成
- **THEN** 按 run_id 查询台账可得各专家 token 与费用汇总

### Requirement: Muse 临时桥接与所有者守卫
系统 SHALL 提供 Muse 桥接 provider 作为无真实 API key 时的临时
过渡：`MUSE_BRIDGE=1` 启用后，LLM 调用 SHALL 经本地文件队列异步
交给所有者的 Muse 工作者作答并转 OpenAI 形状返回，成本 SHALL
记 0，状态接口 SHALL 明示「Muse 临时桥接（异步）」。桥接 SHALL
仅限所有者本人使用：共享/多租户部署（COMMERCEPILOT_MULTI_TENANT=1）
SHALL 一律禁用；非所有者账号触发 SHALL 被拒绝并提示配置
DeepSeek/百炼等 API key，请求 MUST NOT 入队；每次请求 SHALL
记录操作者留痕。配置真实 API key 后桥接 SHALL 自动让位
（provider 优先级低于真实 key）。桥接等待超时 SHALL 直接判
不可用，MUST NOT 重复提交同一请求。

#### Scenario: 所有者本人生成物料
- **WHEN** 所有者账号在桥接模式下请求上架物料生成
- **THEN** 请求入队，工作者作答后返回真实生成内容，成本台账记 0

#### Scenario: 他人账号被拒绝
- **WHEN** 非所有者账号（operator）触发 LLM 生成
- **THEN** 桥接守卫拒绝且请求不入队，界面明示需配置 DeepSeek/百炼等 key

#### Scenario: 真实 key 让位
- **WHEN** 环境同时配置 DEEPSEEK_API_KEY 与 MUSE_BRIDGE=1
- **THEN** 主 provider 为 deepseek，桥接仅作 fallback
