# agent-runtime Specification (delta)

## MODIFIED Requirements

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

## ADDED Requirements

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
