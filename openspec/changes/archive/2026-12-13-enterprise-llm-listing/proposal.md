# Proposal: enterprise-llm-listing

## Why

企业级 P0 审计结论：当前 LLM 执行层名不副实——OpenAISDKExecutor 先跑
规则处理拿到数值与证据，再让 LLM 润色结论（`out.data/evidence` 强制
等于规则结果），LLM 没有主导推理与取证；DeepSeek 只在 eval Judge 接了
OpenAI-compatible 直连，执行器选择只看 `OPENAI_API_KEY`。上架物料
`listing.py` 是模板拼字（固定占位文案），没有产品参数模型，商家录入
材质/规格/卖点后无法生成可直接上架的成稿。单商家真实闭环要求：
LLM 主导推理与工具取证、数值仍由确定性服务计算、物料生成吃真实
产品参数与竞品词频/价格带，且无 key 时诚实明示而非模板冒充。

## What Changes

- **LLM 配置层（config.py）**：统一 OpenAI-compatible 配置解析——显式
  `LLM_BASE_URL/LLM_API_KEY/LLM_MODEL` 优先，其次 `DEEPSEEK_API_KEY`
  （DeepSeek 直连），再次 `OPENAI_API_KEY`；含超时、重试、单次成本
  上限、token 单价配置；`llm_status()` 明示当前模式（LLM 模式 /
  规则模式）且不暴露密钥。
- **LLM 客户端（agents/llm_client.py）**：OpenAI-compatible chat 客户端，
  支持 function calling 工具循环、结构化 JSON 输出、退避重试、用量与
  成本计量、成本上限熔断；传输层可注入以便 mock 测试。
- **执行器重构（agents/runtime.py）**：新增 `LLMExecutor`——LLM 主导
  推理，经健壮层工具取证（权限/超时/审计），数值结论只来自工具返回
  的确定性服务结果（`data` 由工具结果组装，LLM 不写数值），断言经
  证据引用校验（无有效引用降级为推测）；结构化输出经 schema 校验与
  修正；超时/成本超限/输出不合规时降级 RuleExecutor 并明示
  `degraded` 与原因。`OpenAISDKExecutor` 保留为兼容别名。
- **工具 schema（agents/tools_registry.py）**：为注册表工具补 OpenAI
  function-calling 参数 schema 与按 Agent 权限域过滤的工具清单；新增
  数据源盘点工具供 Scout 取证。
- **上架物料（agents/listing.py）**：产品参数模型（材质/规格/适用
  场景/核心卖点/禁忌词/目标平台）；选品上下文接口契约（竞品高频词、
  价格带、证据、竞品品牌）；LLM 生成平台字数约束内标题、卖点、详情
  成稿与搜索词；过现有护栏（绝对化/功效/品牌 + 用户禁忌词）；人工
  编辑保存（落 artifacts）与 Markdown/纯文本导出；无 LLM key 时明确
  返回 `needs_llm`，不产出模板文案冒充。
- **流水线接线（agents/pipeline_graph.py）**：Listing 阶段以候选与
  竞品 breakdown 组装产品参数走企业级生成；无 key 时工件明示
  `needs_llm`，审批门照常。
- **路由（agents/listing_router.py，协调者合并 main.py）**：
  `GET /api/llm/status`、物料生成/编辑/导出端点。

## Impact

- 受影响规格：agent-runtime（Executor 双实现切换改为 LLM/规则双模式）、
  listing-generation（文案生成改为参数+LLM 成稿）。
- 确定性数值逻辑（利润/评分/速度/SOV）不变，仍纯 Python；RuleExecutor
  保留为无 key 与降级路径，契约测试双路覆盖。
- 真实 LLM 接通只差用户提供 key（DeepSeek 或任意 OpenAI-compatible
  服务）；本变更以 mock 传输完成全链路验证。
