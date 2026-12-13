# Tasks

- [x] 1.1 config.py：LLM 配置解析（LLM_*/DeepSeek/OpenAI 三路）、成本/超时/重试参数、llm_status 明示模式
- [x] 1.2 agents/llm_client.py：OpenAI-compatible 客户端（工具循环、重试、成本计量与上限、mock 传输注入）
- [x] 1.3 agents/runtime.py：LLMExecutor 主导推理+工具取证+结构化输出+证据引用校验+降级明示；ExpertOutput 扩展字段
- [x] 1.4 agents/tools_registry.py：function-calling schema、按权限域工具清单、数据源盘点工具
- [x] 1.5 agents/listing.py：产品参数模型、选品上下文契约、LLM 成稿生成、护栏扩展（禁忌词/详情/搜索词）、编辑保存与导出
- [x] 1.6 agents/pipeline_graph.py：Listing 阶段走企业级生成（无 key 明示 needs_llm）
- [x] 1.7 agents/listing_router.py：LLM 状态与物料端点（终报列 main.py 接线）
- [x] 1.8 测试：执行器契约（mock LLM）、护栏拦截、物料全链路 mock、无 key 明示；全量全绿
- [x] 1.9 证据：mock 物料生成样本落 backend/evidence/llm-listing/；真实样本待用户 key
- [x] 1.10 LiteLLM 库嵌入网关：多 provider 路由（DeepSeek/百炼/Ollama/OpenAI）、fallback、限流、成本台账落 trace_events 并可聚合查询（喂经营复盘）
