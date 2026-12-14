# Change: 第二轮深度优化 L 线 — 模型接入全平台化

## Why

现有 LLM 接入只有 DeepSeek/百炼/OpenAI/Ollama/自定义/Muse 桥接六条 env 路径，用户想换 Kimi/GLM/豆包/Claude/Gemini 等平台时只能改 env 重启，且无连接测试、无场景路由、成本台账不能按提供商归集。本变更把主流模型平台做成预设注册表 + 管理后台配置页：选提供商→填 key→一键连接测试（中文错误分类）→选模型→按场景路由，密钥只存服务端且永不回显明文。

## What Changes

- 调研：逐家核实官方文档（基址/鉴权/代表模型/工具调用/流式/结构化输出/计费口径），结论落 docs/model-providers.md，注明核实日期 2026-12-14 与来源链接；Claude 官方 API 与 Claude Code 本地 CLI 桥接两条路径都评估并写明取舍。
- 预设注册表 backend/app/agents/model_providers.py：每家 base_url、模型目录（能力标记 tools/streaming/structured）、鉴权 env 名、LiteLLM 前缀映射；自定义 OpenAI 兼容端点为一等预设；服务端配置存储（600 权限+加密、脱敏尾号）。
- 后端路由 backend/app/agents/model_providers_router.py：预设列表/保存配置/连接测试/场景路由读写/成本按提供商归集；探活失败给中文原因分类（密钥无效/网络不通/模型不存在/限流等）+恢复动作。
- 场景路由：深度分析/客服/物料/热点可配不同模型；config.llm_config(scenario) 最小扩展解析，LLMClient 按场景取模型；无 key 时保持 RuleExecutor/桥接诚实标注。
- 管理后台组件 frontend/src/components/ModelProvidersAdmin.tsx（导航接入由协调者合并）。
- 验收：mock 传输验证连接测试成功+失败分类；Muse 桥接真实调用留证据；脱敏与日志无 key 的 grep 证据；截图 v13-model-providers.png、v13-model-test.png（8001 临时实例）。

## Impact

- Affected specs: model-providers（新）
- Affected code: backend/app/agents/model_providers.py（新）、model_providers_router.py（新）、config.py（仅场景路由最小扩展）、llm_client.py（仅场景取模型最小改动）、backend/tests/test_model_providers.py（新）、frontend/src/components/ModelProvidersAdmin.tsx（新）、docs/model-providers.md（新）、docs/capability-matrix.md（仅 LLM 行）
- 约束：试用 8000 不重启；真实 key 不入仓库/证据/日志；探活最小量；数字只写实测；不推送。main.py 注册与后台导航由协调者合并。
