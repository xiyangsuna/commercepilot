# enterprise-muse-bridge

## Why

无真实 LLM API key 时，上架物料生成与 LLM 执行层只能停在 needs_llm。
用户要求把其本人的 Muse（个人 Agent）临时接入作为模型后端，
先把真实生成链路跑通；并明确边界：仅限所有者本人使用，
他人（其他账号/共享部署）必须使用 DeepSeek/百炼等自有 API key。

## What Changes

- 新增 Muse 桥接 provider（`MUSE_BRIDGE=1` 启用）：LLM 调用经本地
  文件队列异步交给所有者的 Muse 工作者作答，响应转 OpenAI 形状，
  成本记 0，状态明示「Muse 临时桥接（异步）」。
- 所有者守卫：多租户/共享部署一律禁用；非所有者账号触发被拒绝
  并提示配置 DeepSeek/百炼等 key；请求留痕记录操作者。
- 真实 key 配置后桥接自动让位（provider 优先级低于真实 key）。
- 配套：定时工作者（每分钟处理队列）、文档与 env 说明。

## Impact

- 后端：config（provider/守卫上下文）、agents/muse_bridge（新）、
  agents/llm_client（桥接路由）、auth（操作者上下文写入）。
- 测试：tests/test_muse_bridge.py（往返/超时/守卫/API 层拒绝）。
- 前端：顶栏徽章读 /api/llm/status 自动显示桥接模式（既有接线）。
