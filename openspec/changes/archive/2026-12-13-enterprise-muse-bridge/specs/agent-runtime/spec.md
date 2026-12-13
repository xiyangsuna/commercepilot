# agent-runtime Specification (delta)

## ADDED Requirements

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
