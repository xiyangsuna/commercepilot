# 模型接入全平台化：调研与借用决策（L 线）

核实日期：**2026-12-14**。方法：逐家查官方文档页（来源链接见每家「来源」列），
不凭记忆编造；查不到官方一手页的条目标「未核实」并以最接近的官方引用替代说明。
数字只写实测；探活结论见 `backend/evidence/deep2-models/`。

## 总原则（铁律：借用优先）

模型平面以 **LiteLLM provider 目录全量复用**为基线：LiteLLM（BerriAI/litellm，
核心 MIT、企业目录另行商业许可；100+ provider、周级发布、约 65k★）已覆盖
协议翻译、工具调用归一化、流式、成本表与 fallback。本线预设注册表是
LiteLLM 目录的**商家化封装**（基址/鉴权/代表模型/能力标记/中文探活/场景路由），
不自研协议适配。各厂商官方 SDK 逐项评估后结论一致：**不另行引入**——
LiteLLM 已内置对应 provider，再引官方 SDK 只会增加依赖与双轨维护；
官方 SDK 仅作为探活对照与文档依据。各厂商官方 MCP 服务器评估见
「MCP 评估」节：模型调用面无官方 MCP 值得挂载（MCP 是工具面而非模型面），
不引入。

自研项仅三类，均附「无成熟项目覆盖」核查结论（见文末）：
①商家化预设注册表+场景路由+中文探活分类；②千帆/混元/阶跃/硅基流动的
基址映射薄层；③Claude Code CLI 薄层与 Muse 桥接（既有）。

## 提供商清单（26 家：预设 26、代表模型见注册表）

能力标记口径：工具=工具调用/Function Calling；流式=SSE 流式输出；
结构化=JSON Schema/结构化输出。标记以官方文档为准，个别模型差异在备注注明。

| 提供商 | 基址 | 鉴权 | 代表模型 | 工具/流式/结构化 | 计费要点 | 借用决策（方案｜许可证｜结论） | 来源 |
|---|---|---|---|---|---|---|---|
| OpenAI | https://api.openai.com/v1 | Bearer，OPENAI_API_KEY | gpt-5.6-sol/terra/luna、gpt-4o、gpt-4o-mini | ✓/✓/✓（Structured Outputs 始于 GPT-4o 代） | 按 token（输入/缓存/输出分档）；Responses API 为推荐面，Codex 走 Responses provider | LiteLLM 内置 openai/｜MIT｜采用；官方 SDK openai（Apache-2.0）不另引 | https://developers.openai.com/api/docs/guides/structured-outputs |
| Anthropic Claude（官方 API） | https://api.anthropic.com（/v1/messages） | x-api-key 或 Bearer + anthropic-version，ANTHROPIC_API_KEY | claude-opus-5-5、claude-sonnet-5-5、claude-haiku-5-5、claude-fable-5-1 | ✓/✓/✓（tool_use 块；结构化 JSON 输出按模型） | 按 token（缓存读写分档） | LiteLLM 内置 anthropic/｜MIT｜采用（主路径） | https://platform.claude.com/docs/en/api/overview |
| Claude Code 本地 CLI（可选） | 本地 claude 二进制（无 HTTP 基址） | 本人订阅 OAuth（claude 登录/setup-token） | claude-sonnet-5-5 等（CLI --model） | CLI 内部完成工具循环；无流式透传；结构化靠提示约束 | 订阅额度内无单次费；周/峰值限额适用 | 自研薄层 subprocess 调官方 CLI｜CLI 本体不可修改｜可选 provider，默认关（取舍见下节） | https://code.claude.com/docs/en/legal-and-compliance |
| Qoder CLI（官方无头模式） | 本地 qodercli 二进制（无 HTTP 基址） | PAT（QODER_PERSONAL_ACCESS_TOKEN，pt- 前缀） | Auto/Ultimate/Fast/Efficient + Qwen4-Max/DeepSeek-V4-Pro/GLM-5.4/Kimi-K3.1-Pro 等（--list-models 实测 17 个） | Agent 循环走官方 Python SDK 会话（进程内 MCP 工具桥、token 级流式）；单步 chat 回退走提示词 JSON 协议 | credits 计费（token 不回传，台账记 credits） | 官方 qoder-agent-sdk（驱动本机 qodercli，PAT 鉴权）｜CLI -o json 降为回退｜结论：SDK 首选（2026-12-18 harness 轮 spike 定版，见下节） | https://docs.qoder.com/cli/run-in-scripts |
| Google Gemini（AI Studio） | https://generativelanguage.googleapis.com/v1beta | x-goog-api-key 头，GEMINI_API_KEY | gemini-3.8-flash、gemini-3.5-flash-lite、gemini-4-argon | ✓/✓/✓（functionDeclarations；SSE streamGenerateContent） | 按 token，有免费层；另有 OpenAI 兼容端点 /v1beta/openai | LiteLLM 内置 gemini/｜MIT｜采用；官方 SDK google-genai（Apache-2.0）不另引 | https://aistudio.google.com/api-reference?hl=pt-br |
| Google Vertex AI | https://{location}-aiplatform.googleapis.com/v1 | 服务账号/ADC，VERTEXAI_PROJECT+VERTEXAI_LOCATION | gemini-3.8-flash、claude-sonnet-5-5 | ✓/✓/✓（随模型） | GCP 按量（项目/区域维度） | LiteLLM 内置 vertex_ai/｜MIT｜采用；探活仅凭证存在性检查 | https://docs.litellm.ai/docs/providers |
| Azure OpenAI | https://{资源名}.openai.azure.com/openai/v1 | api-key 头或 Entra ID，AZURE_OPENAI_API_KEY | 部署名（gpt-5.6-sol、gpt-4.1-nano 等） | ✓/✓/✓（随部署模型） | Azure 按量/预留吞吐；v1 API 免 api-version，model 填部署名 | LiteLLM 内置 azure/｜MIT｜采用（Key 路径）；Entra 路径需 azure-identity（MIT）未引 | https://learn.microsoft.com/en-za/azure/ai-foundry/foundry-models/how-to/use-chat-completions |
| AWS Bedrock | https://bedrock-runtime.{region}.amazonaws.com | IAM SigV4 或 Bedrock API Key（Bearer） | global.anthropic.claude-sonnet-5-5、openai.gpt-5.6-terra（Mantle） | ✓/✓/✓（Converse toolConfig；ConverseStream） | AWS 按 token（按需/预留吞吐）；Anthropic 模型需一次性用例表 | LiteLLM 内置 bedrock/（含 converse/）｜MIT｜采用；探活仅凭证存在性检查 | https://docs.aws.amazon.com/bedrock/latest/userguide/conversation-inference.html |
| DeepSeek | https://api.deepseek.com | Bearer，DEEPSEEK_API_KEY | deepseek-v4-pro、deepseek-flash、deepseek-chat（旧，将下线） | ✓/✓/✓（OpenAI 兼容 tools；JSON 输出） | 按 token（缓存命中折价）；另有 Anthropic 兼容入口 /anthropic | LiteLLM 内置 deepseek/｜MIT｜采用（既有默认主力） | https://apidog.com/blog/how-to-use-deepseek-v4-api/ |
| 阿里云百炼（Qwen） | https://dashscope.aliyuncs.com/compatible-mode/v1 | Bearer，DASHSCOPE_API_KEY | qwen4-max、qwen3.7-plus、qwen3.8-flash、qwen-plus | ✓/✓/✓ | 按 token 分档+缓存；Key 与地域绑定（跨区 401），工作空间专属域名优先 | LiteLLM 内置 dashscope/｜MIT｜采用；官方 SDK dashscope（Apache-2.0）不另引 | https://aidtoolstack.com/blog/qwen-api-and-qwen-code-cli |
| Moonshot Kimi | https://api.moonshot.cn/v1（国际 .ai） | Bearer，MOONSHOT_API_KEY | kimi-k3、kimi-k2.7-code、kimi-k2.6 | ✓/✓/✓（JSON mode） | 按 token（前缀缓存自动折价）；双站 Key 不互通；thinking 模式须回传 reasoning_content | LiteLLM 内置 moonshot/｜MIT｜采用 | https://developer.cloud.tencent.com/article/2724746?policyId=1003 |
| 智谱 GLM | https://open.bigmodel.cn/api/paas/v4（国际 api.z.ai） | Bearer，ZHIPUAI_API_KEY | glm-5.4、glm-5.3、glm-5.3-flash | ✓/✓/✓ | 按 token/资源包/Coding Plan 分轨；套餐 Key 走 /api/coding/paas/v4 | LiteLLM 内置 zhipu/｜MIT｜采用；官方 SDK zai-sdk（MIT）不另引 | https://biegao.ai/zhipu-glm-api-call-key-endpoint-first-chat/ |
| 字节火山方舟（豆包） | https://ark.cn-beijing.volces.com/api/v3 | Bearer，ARK_API_KEY | doubao-seed-2-1-pro-260915、doubao-seed-evolving | ✓/✓/✓（Chat+Responses 双面） | 按 token；须先开通模型服务；多轮工具须原样回传 assistant 消息（含加密思维链） | LiteLLM 内置 volcengine/｜MIT｜采用；官方 SDK arkruntime 不另引 | https://biegao.ai/doubao-api-how-to-use-volcengine-ark-key-first-call/ |
| 百度千帆（文心） | https://qianfan.baidubce.com/v2 | Bearer API Key（bce-v3/…），QIANFAN_API_KEY | ernie-5.5-flash-preview、ernie-4.5-turbo-128k | ✓/✓/✓（V2 OpenAI 兼容面） | 按 token（高峰 8-22 点/空闲时段价不同）；旧 V1 AK/SK+OAuth 已不可用 | openai/ 前缀+api_base 薄层｜MIT 基座｜自研薄层（无原生前缀，见文末核查） | https://pypi.org/project/nonebot-plugin-ernie/ |
| 腾讯混元（TokenHub） | https://api.hunyuan.cloud.tencent.com/v1 | Bearer TokenHub Key（sk-…），TOKENHUB_API_KEY | hunyuan-hy4、hunyuan-hy4-flash（以模型广场调用名为准，未核实精确 ID） | ✓/✓/✓（OpenAI 兼容面） | 按 token/Token Plan；勿与 CAM SecretId/Key 混用；旧 hyllm 签名鉴权已迁移 TokenHub | openai/ 前缀+api_base 薄层｜MIT 基座｜自研薄层（无原生前缀） | https://developer.cloud.tencent.com/article/2793990 |
| MiniMax | https://api.minimax.io/v1（国内 .cn） | Bearer，MINIMAX_API_KEY | MiniMax-M4、MiniMax-M3.1-Flash、MiniMax-M3 | ✓/✓/✓ | 按 token（长上下文分档）；OpenAI /v1 与 Anthropic /anthropic 双面 | LiteLLM 内置 minimax/｜MIT｜采用 | https://platform.minimax.io/docs/guides/text-generation |
| 阶跃星辰 StepFun | https://api.stepfun.com/v1 | Bearer，STEPFUN_API_KEY | step-5、step-3.7-flash、step-3.5-flash | ✓/✓/✓（response_format 在兼容清单内） | 按 token/Step Plan（套餐走 /step_plan/v1）；OpenAI 兼容为白名单 | openai/ 前缀+api_base 薄层｜MIT 基座｜自研薄层（无原生前缀） | https://platform.stepfun.com/docs/zh/guides/developer/reasoning |
| 硅基流动 SiliconFlow | https://api.siliconflow.cn/v1（国际 .com） | Bearer，SILICONFLOW_API_KEY | deepseek-ai/DeepSeek-V4-Flash、Qwen/Qwen3-8B、moonshotai/Kimi-K2.7-Code | ✓（部分模型）/✓/✓（随模型） | 按 token（人民币；免费版与 Pro/ 收费版区分）；模型 ID 大小写敏感；未实名限流 10 RPM | openai/ 前缀+api_base 薄层｜MIT 基座｜自研薄层（聚合面无原生前缀） | https://therouter.ai/blog/siliconflow-api-complete-guide/ |
| OpenRouter | https://openrouter.ai/api/v1 | Bearer，OPENROUTER_API_KEY | anthropic/claude-sonnet-5.5、openai/gpt-5.6-sol、deepseek/deepseek-v4-pro | ✓/✓/✓（按 /models 的 supported_parameters 过滤） | 上游价透传（预付 credits）；GET /models 免 key | LiteLLM 内置 openrouter/｜MIT｜采用 | https://browsewiz.com/blog/expand-your-ai-assistant-with-custom-ai-chat-models-your-openai-api-compatible-services-guide |
| Groq | https://api.groq.com/openai/v1 | Bearer，GROQ_API_KEY | openai/gpt-oss-120b、openai/gpt-oss-20b、llama-3.3-70b-versatile | ✓/✓/✓（结构化按模型支持表；Responses 面支持远程 MCP 工具） | 按 token（免费层限额）；LPU 低延迟 | LiteLLM 内置 groq/｜MIT｜采用；官方 SDK groq（Apache-2.0）不另引 | https://console.groq.com/docs/responses-api |
| Together AI | https://api.together.ai/v1 | Bearer，TOGETHER_API_KEY | zai-org/GLM-5.3、deepseek-ai/DeepSeek-V4.1-Flash-1017、openai/gpt-oss-120b | ✓/✓/✓（Responses 面支持函数调用与结构化） | 无服务器按 token，专属端点按 GPU 时长（api-inference.together.ai） | LiteLLM 内置 together_ai/｜MIT｜采用；官方 SDK together（Apache-2.0）不另引 | https://docs.together.ai/docs/inference/responses-api |
| Fireworks AI | https://api.fireworks.ai/inference/v1 | Bearer，FIREWORKS_API_KEY | accounts/fireworks/models/glm-5p3、kimi-k3、gpt-oss-120b | ✓/✓/✓（json_object/json_schema） | 无服务器按 token（输入/缓存/输出），专属部署按 GPU 时长；另有 Anthropic 兼容面 /inference | LiteLLM 内置 fireworks_ai/｜MIT｜采用 | https://docs.fireworks.ai/nexus/apis-and-sdks |
| Ollama（本地） | http://localhost:11434/v1 | 本地免鉴权 | qwen3:8b、llama3.1:8b（以 ollama list 为准） | ✓/✓/JSON mode（tool_choice 不支持） | 本地无 API 费 | LiteLLM 内置 ollama/｜MIT｜采用；Ollama 本体 MIT | https://freakyjolly.com/ollama-api/ |
| LM Studio（本地） | http://localhost:1234/v1 | 默认免鉴权（可开 token） | 以 /v1/models 返回 ID 为准 | 随所载模型/版本（未核实全量） | 本地无 API 费 | LiteLLM 内置 lm_studio/｜MIT｜采用 | https://freakyjolly.com/lm-studio-api-guide/ |
| vLLM（自托管） | http://localhost:8000/v1（可配） | 可选 --api-key | 以 vllm serve 模型名为准 | ✓（需 --enable-auto-tool-choice+--tool-call-parser）/✓/✓（structured_outputs） | 自托管无 API 费（GPU 成本自理） | LiteLLM 内置 hosted_vllm/｜MIT｜采用；vLLM 本体 Apache-2.0 | https://docs.vllm.ai/en/v0.23.0/serving/online_serving/openai_compatible_server/ |
| 自定义 OpenAI 兼容端点 | 任意（页面填） | Bearer，LLM_API_KEY | 任意（页面填） | 随端点（探活+能力由用户自担，页面明示） | 以端点服务商为准 | LiteLLM openai/ 前缀+api_base｜MIT｜一等预设 | https://docs.litellm.ai/docs/providers |
| Muse 桥接（所有者专属） | muse-bridge://local（文件队列） | 所有者守卫（role=owner/MUSE_BRIDGE_OWNER） | muse-spark-1.3-bridge | ✓/✗（异步非流式）/✓ | 成本记 0；1-3 分钟/次 | 自研（既有 muse_bridge）｜—｜保留为无 key 过渡 | 本仓库 backend/app/agents/muse_bridge.py |

## Claude 双路径取舍（诚实结论）

**主路径：Anthropic 官方 API**（`anthropic` 预设，经 LiteLLM）。按 token 计费、
商业条款清晰、可产品化、可代用户调用、工具/流式/结构化完整。CommercePilot
面向商家经营场景，默认与推荐路径即此。

**可选路径：Claude Code 本地 CLI 桥接**（`claude_code` 预设，默认关）。依据
Anthropic《Legal and compliance》与消费者条款（2026-12-14 核实）：

- 允许：终端用户用**本人订阅**登录**未修改的** `claude` 二进制做个人使用，
  含无头 `claude -p` 与子代理编排；订阅额度与速率限制（周限额/峰值时段）适用。
- 禁止：第三方开发者在自家产品里提供 Claude.ai 登录、或用 Free/Pro/Max
  订阅凭证**代用户**路由请求、收集/转交 OAuth token、修改 CLI 本体或绕过其
  鉴权；消费者条款禁止在非 API Key 通道以自动化/非人类方式访问服务
  （官方 CLI 自身的自动化除外）。
- 结论：CLI 桥接只适合**所有者本人单机、自用**的过渡/省钱场景，与 Muse 桥接
  同级定位；一旦面向他人（多用户/产品化/代调用），必须切换 Anthropic API Key
  （或 Bedrock/Vertex/Foundry 的商业通道）。本实现只做 subprocess 薄层调用
  官方二进制，不提取 token、不改本体，页面与探活文案明示限制。

## Qoder（官方 Agent SDK 首选，CLI 回退）

2026-12-18 harness 重构起，Qoder 经官方 Python SDK `qoder-agent-sdk`
接入（温会话池 + `include_partial_messages` token 级流式 + 进程内
MCP 工具桥 + `can_use_tool` 写审批门），驱动本机 qodercli，
PAT（`QODER_PERSONAL_ACCESS_TOKEN`）无头鉴权。spike 实测：
text_delta/input_json_delta 可得，thinking 为加密
redacted_thinking（思考可见性由模型 commentary 摘要承担），
会话复用首字约 2.1s。CLI `-o stream-json` 仅消息级事件不作
流式通道；`-o json` 单步调用保留为 SDK 不可用时的回退。
模型选择与流式能力矩阵见管理端「模型选择」面板与
docs/research-harness-2026-12-18.md。

## Qoder CLI（官方无头模式，回退路径）

`qoder` 预设：经官方 `qodercli` 无头模式调用 Qoder 的模型能力
（Auto/Ultimate/Fast/Efficient 路由档 + Qwen/DeepSeek/GLM/Kimi/MiniMax/Step
等具体模型，2026-12-14 `--list-models` 实测 17 个）。

- **接入方式（官方）**：`qodercli -p <prompt> -o json` 无头模式
  （docs.qoder.com/cli/run-in-scripts）；鉴权用个人访问令牌 PAT
  （`pt-` 前缀，在 qoder.com/account/integrations 创建，关闭页面后不可再看），
  经环境变量 `QODER_PERSONAL_ACCESS_TOKEN` 注入，或在供应商页保存
  （Fernet 加密存储，env 优先）。官方 Python SDK `qoder-agent-sdk` 亦驱动
  同一 CLI，但面向 Agent 会话（自有工具集 Read/Write/Bash 等）；本项目需要
  单步 chat 契约，故用 CLI `-p -o json` 薄适配（与 `claude_code` 同构）。
- **安装**：`npm install -g @qoder-ai/qodercli`，或
  `curl -fsSL https://qoder.com/install | bash`，或
  `brew install qoderai/qoder/qodercli --cask`（Mac）。后端按
  `QODER_CLI_PATH` → PATH 中的 `qodercli`/`qoder` 顺序定位。
- **能力边界（诚实标注）**：无原生 OpenAI tool_calls——工具调用走提示词
  JSON 协议（模型输出 `{"tool_calls":[...]}` 由宿主执行并回传工具结果），
  可靠性低于原生 tool_calls；解析失败时按纯文本答复降级，台账以
  `tool_protocol` 标注。无流式透传。调用以 `--tools ""` 禁用 CLI 自有工具、
  独立临时工作目录运行，不触碰用户文件。单次调用延迟含 CLI 冷启动
  （实测纯文本约 19s、物料生成 LLM 段约 45s，API 段 2-4s）。
- **计费口径**：按 credits 计费（CLI 返回 `total_credits`）；token 用量
  CLI 不回传（usage 为 0），成本台账记 `qoder_credits`、USD/CNY 记 0
  并标注口径，不编造换算。
- **连接测试**：真实执行 `qodercli --list-models` 验令牌与模型目录
  （冷启动较慢，超时上限 60s）。
- **Mac 本地使用**：`brew install qoderai/qoder/qodercli --cask` 后，
  在 `backend/.env` 写入 `QODER_PERSONAL_ACCESS_TOKEN=pt-...`
  （或供应商页粘贴保存），重启后端即生效；供应商页可切换模型与场景路由。
- **安全边界**：PAT 代表 Qoder 用户身份，只经 env/加密存储注入，
  不进仓库、不进日志；自动化调用受 Qoder 套餐用量限制约束，
  面向他人提供服务前应评估 Qoder 条款与套餐额度。

## MCP 评估（各厂商官方 MCP 服务器）

逐家核查结论：**模型调用面无官方 MCP 值得挂载，不引入。**MCP 解决的是
「模型调用外部工具」，不是「应用调用模型」；厂商侧的 MCP 形态是模型**消费**
MCP 工具（Claude/Gemini/Groq Responses 等均支持），已由 LiteLLM+本项目
工具注册层覆盖。把模型本身包装成 MCP server 的多为社区项目
（如 openai-mcp-server、deepseek-mcp-server，许可证与活跃度参差），
引入只会多一层进程与故障面，与「LiteLLM 直连」相比无收益。官方侧值得
记录的两点：Groq Responses API 支持远程 MCP 工具（模型侧能力，非接入面）；
LiteLLM 自带 MCP 网关能力（本项目 MCP 管理面已覆盖，不在本线重复建设）。

## 自研项「无成熟项目覆盖」核查

| 自研项 | 查过的候选 | 为何不适用 | 结论 |
|---|---|---|---|
| 商家化预设注册表+场景路由+中文探活分类 | LiteLLM Proxy 管理 UI/虚拟 Key；OpenRouter 控制台；各厂商控制台 | LiteLLM Proxy 是独立服务进程，与本项目「库嵌入+单商家闭环+中文错误分类+场景路由」口径不合；厂商控制台各管各家，无统一场景路由与成本归集 | 自研薄层（数据封装+探活），协议层全借 LiteLLM |
| 千帆/混元/阶跃/硅基流动基址映射 | LiteLLM provider 目录（2026-12-14 核实 https://docs.litellm.ai/docs/providers ） | 四家均无 LiteLLM 原生前缀，但均为 OpenAI 兼容面 | 用 LiteLLM openai/ 前缀+api_base，仅映射基址/env，零协议代码 |
| Claude Code CLI 薄层 | LiteLLM（无 CLI provider）；社区 claude-code 包装项目 | 社区包装多涉及 token 转交/模拟 harness，触碰条款红线 | 自研 subprocess 薄层调未修改官方二进制，限制明示 |
| Qoder CLI 薄层 | 官方 Python SDK qoder-agent-sdk（PyPI）；LiteLLM（无 Qoder provider）；Qoder Cloud Agents API（qca-sdk） | SDK 与 Cloud Agents 均为 Agent 会话面（自有工具集/会话编排），与本项目单步 chat+宿主工具循环契约不合；CLI -p -o json 为官方文档化的脚本面 | 自研 subprocess 薄层调官方 qodercli 无头模式，工具协议与计费口径明示 |
| Muse 桥接 | 无同类成熟项目（个人 Agent 文件队列为本项目特有过渡方案） | — | 既有实现保留，本线不改 |

## 场景路由与成本归集口径

场景：默认/深度分析/客服处理/上架物料/热点解读/办公。路由存服务端
`backend/data/model_providers.json`（600 权限）；`llm_config(scene)` 先查
场景路由（命中且已配置才生效），未命中回退既有 env 链，路由指向未配置
提供商时不静默换模型（页面明示 route-unconfigured）。成本台账统一走
`trace_events.llm_usage`，模型配置页按 provider 归集（provider 取
payload.usage.provider，缺失时按模型 ID 推断）。

## 密钥安全口径

env 优先（页面标注来源）；页面保存的 key 经 Fernet 加密存服务端文件
（600 权限，加密密钥同目录 600 文件或 `MODEL_CONFIG_ENCRYPTION_KEY`）；
响应与日志永不回显明文，仅脱敏尾号 `••••1234`；探活 detail 经 scrub 脱敏。
无 key 且桥接未启用时为规则模式，页面顶部明示。
