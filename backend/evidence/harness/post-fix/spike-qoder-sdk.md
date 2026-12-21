# Qoder 流式 Spike 实测记录（2026-12-18，协调线）

环境：qoder-agent-sdk（PyPI，/tmp/qspike-venv）+ 本机 qodercli 1.1.111
（QODER_CLI_PATH），PAT 鉴权（trial.env QODER_PERSONAL_ACCESS_TOKEN，
AccessTokenAuthOptions），模型 Ultimate，无头 daemon 会话。

## 五点结论
1. thinking_delta：无。thinking 为加密 redacted_thinking 块；
   思考可见性由模型 commentary 摘要文本承担（实测模型在调工具前
   自然产出「我先查淘宝猫砂的当前价格和统计口径，再结合规格、
   运费与毛利判断是否值得做」）。
2. 流式粒度：CLI -o stream-json 仅消息级（6 行整包，首行 16.9s）；
   SDK include_partial_messages 给 token 级 text_delta（55 个
   StreamEvent）与 input_json_delta（工具参数逐字增量）。采用 SDK。
3. 工具参数增量与审批时序：input_json_delta 实时流出参数 JSON；
   进程内 MCP 工具（create_sdk_mcp_server）实测执行成功；模型侧
   出现一轮工具发现往返（keyword 搜索→mcp_call 包装，工具名
   mcp__cp__cp__get_price 双前缀）；can_use_tool 对 allowed_tools
   不触发（spike 中回调未被调用）→ 写工具不放行、靠回调+桥内
   审批双门。
4. 取消/steer：QoderSDKClient 长会话多轮复用成功（第二轮首字
   2.08s，上下文延续）；冷连接 21.4s 需温会话池。interrupt 语义
   由 SDK 客户端提供，接入层映射既有取消令牌。
5. credits：ResultMessage.total_credits 按轮给出（实测 1.20 /
   1.68），可入既有预算账本；usage token 计数为 0（Qoder 口径），
   预算以 credits 为准。

## PAT 无头验证
AccessTokenAuthOptions(access_token=PAT) + cli_path 本机路径，
daemon 会话无头跑通 query 单发与 QoderSDKClient 多轮+MCP 工具；
permission_mode 须用 default（daemon 会话不支持 dontAsk）；
--thinking enabled 需配 --thinking-budget（CLI 侧）。
