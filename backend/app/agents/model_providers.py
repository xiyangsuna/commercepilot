"""模型提供商预设注册表（deep2-models L 线：模型接入全平台化）。

定位：LiteLLM provider/模型目录的商家化封装——协议适配、工具调用
翻译、成本表全部复用 LiteLLM（MIT，BerriAI/litellm），本层只做
商家需要的薄封装：预设清单（基址/鉴权 env/模型目录/能力标记）、
服务端配置存储（加密+600 权限、永不回显明文）、连接测试探活与
中文错误分类、场景路由解析。厂商官方 SDK/MCP 的借用评估见
docs/model-providers.md（每家一行借用决策）。

密钥安全口径：
- env 优先：预设 env 名已设置时以 env 为准（页面保存不覆盖 env 生效值，
  界面标注来源 env）；
- 页面保存的 key 用 Fernet 加密后存 backend/data/model_providers.json
  （文件权限 600；加密密钥存同目录 .model_providers.key，600，
  或 env MODEL_CONFIG_ENCRYPTION_KEY）；cryptography 不可用时回退
  base64 混淆+600 并在状态里明示降级；
- 对外只给脱敏尾号（••••1234）；探活/调用日志一律脱敏，禁止落 key。
"""
from __future__ import annotations

import base64
import json
import os
import stat
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

from ..config import qoder_local_login_enabled

# ---------------------------------------------------------------- 场景

SCENES = [
    {"id": "default", "label": "默认（未单配场景时）"},
    {"id": "analysis", "label": "深度分析"},
    {"id": "support", "label": "客服处理"},
    {"id": "listing", "label": "上架物料"},
    {"id": "hotspot", "label": "热点解读"},
    {"id": "office", "label": "办公（文档/纪要/问答）"},
]
SCENE_IDS = [s["id"] for s in SCENES]


def _m(mid, label=None, tools=True, streaming=True, structured=True, note=""):
    return {"id": mid, "label": label or mid, "tools": tools,
            "streaming": streaming, "structured": structured, "note": note}


# ---------------------------------------------------------------- 预设
# 字段：id/name/category/base_url/auth_env/needs_key/litellm_prefix/
# protocol(openai|anthropic|gemini|azure|bedrock|vertex|bridge)/
# models/billing/docs_url/probe(models|chat|cloud|bridge|local)/
# borrow（借用决策一行：方案+链接+许可证+结论，详见 docs）
# 模型清单为「代表模型」（2026-12-14 核实官方文档，来源见 docs）。

PRESETS = [
    {"id": "openai", "name": "OpenAI", "category": "国际",
     "base_url": "https://api.openai.com/v1", "auth_env": "OPENAI_API_KEY",
     "needs_key": True, "litellm_prefix": "openai", "protocol": "openai",
     "probe": "models",
     "models": [_m("gpt-5.6-sol", note="旗舰推理"), _m("gpt-5.6-terra"),
                _m("gpt-5.6-luna", note="轻量低价"), _m("gpt-4o"),
                _m("gpt-4o-mini", note="低成本通用")],
     "billing": "按 token 计费（输入/缓存输入/输出分档）；Responses API 为新集成推荐面（Codex 走 Responses provider），Chat Completions 继续可用",
     "docs_url": "https://developers.openai.com/api/docs/guides/structured-outputs",
     "borrow": "LiteLLM 内置 openai/（MIT）｜官方 SDK openai（Apache-2.0）仅作探活对照，不另引｜结论：LiteLLM 内置"},
    {"id": "anthropic", "name": "Anthropic Claude（官方 API）", "category": "国际",
     "base_url": "https://api.anthropic.com", "auth_env": "ANTHROPIC_API_KEY",
     "needs_key": True, "litellm_prefix": "anthropic", "protocol": "anthropic",
     "probe": "models",
     "models": [_m("claude-opus-5-5", note="旗舰"), _m("claude-sonnet-5-5", note="均衡主力"),
                _m("claude-haiku-5-5", note="高吞吐低价"), _m("claude-fable-5-1", note="长程 Agent")],
     "billing": "按 token 计费（输入/输出、缓存读写分档）；Messages API，x-api-key 或 Bearer + anthropic-version 头",
     "docs_url": "https://platform.claude.com/docs/en/api/overview",
     "borrow": "LiteLLM 内置 anthropic/（MIT）｜Claude Code CLI 桥接不采用（订阅条款限制，见 docs 取舍）｜结论：官方 API 经 LiteLLM"},
    {"id": "gemini", "name": "Google Gemini（AI Studio）", "category": "国际",
     "base_url": "https://generativelanguage.googleapis.com/v1beta",
     "auth_env": "GEMINI_API_KEY", "needs_key": True,
     "litellm_prefix": "gemini", "protocol": "gemini", "probe": "models",
     "models": [_m("gemini-3.8-flash"), _m("gemini-3.5-flash-lite", note="低价"),
                _m("gemini-4-argon", note="旗舰推理")],
     "billing": "按 token 计费，有免费层（部分模型）；x-goog-api-key 头；亦有 OpenAI 兼容端点 /v1beta/openai",
     "docs_url": "https://aistudio.google.com/api-reference?hl=pt-br",
     "borrow": "LiteLLM 内置 gemini/（MIT）｜官方 SDK google-genai（Apache-2.0）不另引｜结论：LiteLLM 内置"},
    {"id": "vertex_ai", "name": "Google Vertex AI", "category": "国际云",
     "base_url": "https://{location}-aiplatform.googleapis.com/v1",
     "auth_env": "VERTEXAI_PROJECT", "needs_key": False,
     "litellm_prefix": "vertex_ai", "protocol": "vertex", "probe": "cloud",
     "extra_fields": ["VERTEXAI_PROJECT", "VERTEXAI_LOCATION"],
     "models": [_m("gemini-3.8-flash"), _m("claude-sonnet-5-5", note="Vertex 托管 Claude")],
     "billing": "GCP 按量计费（项目/区域维度）；鉴权走 Google 服务账号/ADC，非单 key；LiteLLM 读 VERTEXAI_PROJECT/VERTEXAI_LOCATION",
     "docs_url": "https://docs.litellm.ai/docs/providers",
     "borrow": "LiteLLM 内置 vertex_ai/（MIT）｜探活需云凭证，页面仅做凭证存在性检查｜结论：LiteLLM 内置"},
    {"id": "azure_openai", "name": "Azure OpenAI（Microsoft Foundry）", "category": "国际云",
     "base_url": "https://YOUR-RESOURCE-NAME.openai.azure.com/openai/v1",
     "auth_env": "AZURE_OPENAI_API_KEY", "needs_key": True,
     "litellm_prefix": "azure", "protocol": "azure", "probe": "models",
     "extra_fields": ["AZURE_OPENAI_ENDPOINT"],
     "models": [_m("gpt-5.6-sol", note="填部署名"), _m("gpt-4.1-nano", note="填部署名"),
                _m("gpt-4o-mini", note="填部署名")],
     "billing": "Azure 按量/预留吞吐计费；v1 API 用部署名作 model；鉴权 api-key 头或 Entra ID；基址含资源名须按自己的资源改",
     "docs_url": "https://learn.microsoft.com/en-za/azure/ai-foundry/foundry-models/how-to/use-chat-completions",
     "borrow": "LiteLLM 内置 azure/（MIT）｜官方 azure-identity（MIT）供 Entra 路径，未引｜结论：LiteLLM 内置（key 路径）"},
    {"id": "bedrock", "name": "AWS Bedrock", "category": "国际云",
     "base_url": "https://bedrock-runtime.{region}.amazonaws.com",
     "auth_env": "AWS_BEARER_TOKEN_BEDROCK", "needs_key": False,
     "litellm_prefix": "bedrock", "protocol": "bedrock", "probe": "cloud",
     "extra_fields": ["AWS_REGION_NAME", "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"],
     "models": [_m("global.anthropic.claude-sonnet-5-5", note="跨区推理配置"),
                _m("us.anthropic.claude-haiku-5-5"), _m("openai.gpt-5.6-terra", note="Mantle 端点")],
     "billing": "AWS 按 token 计费（按需/预留吞吐）；Converse API 统一面；鉴权 IAM SigV4 或 Bedrock API key（Bearer）",
     "docs_url": "https://docs.aws.amazon.com/bedrock/latest/userguide/conversation-inference.html",
     "borrow": "LiteLLM 内置 bedrock/（MIT，含 converse/ 子路由）｜探活需 AWS 凭证签名，页面仅做凭证存在性检查｜结论：LiteLLM 内置"},
    {"id": "deepseek", "name": "DeepSeek", "category": "国内",
     "base_url": "https://api.deepseek.com", "auth_env": "DEEPSEEK_API_KEY",
     "needs_key": True, "litellm_prefix": "deepseek", "protocol": "openai",
     "probe": "models",
     "models": [_m("deepseek-v4-pro", note="旗舰"), _m("deepseek-flash", note="快速低价"),
                _m("deepseek-chat", note="旧 ID，将下线")],
     "billing": "按 token 计费（缓存命中折价）；OpenAI 兼容 + Anthropic 兼容双入口；旧 ID deepseek-chat/reasoner 计划下线",
     "docs_url": "https://apidog.com/blog/how-to-use-deepseek-v4-api/",
     "borrow": "LiteLLM 内置 deepseek/（MIT）｜结论：LiteLLM 内置（既有默认主力）"},
    {"id": "dashscope", "name": "阿里云百炼（Qwen）", "category": "国内",
     "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
     "auth_env": "DASHSCOPE_API_KEY", "needs_key": True,
     "litellm_prefix": "dashscope", "protocol": "openai", "probe": "models",
     "models": [_m("qwen4-max", note="旗舰"), _m("qwen3.7-plus", note="均衡"),
                _m("qwen3.8-flash", note="快速低价"), _m("qwen-plus")],
     "billing": "按 token 计费（分档+缓存）；Key 与地域绑定（北京/新加坡等基址不同，跨区 401）；OpenAI 兼容模式",
     "docs_url": "https://aidtoolstack.com/blog/qwen-api-and-qwen-code-cli",
     "borrow": "LiteLLM 内置 dashscope/（MIT）｜官方 SDK dashscope（Apache-2.0）不另引｜结论：LiteLLM 内置"},
    {"id": "moonshot", "name": "Moonshot Kimi", "category": "国内",
     "base_url": "https://api.moonshot.cn/v1", "auth_env": "MOONSHOT_API_KEY",
     "needs_key": True, "litellm_prefix": "moonshot", "protocol": "openai",
     "probe": "models",
     "models": [_m("kimi-k3", note="旗舰 1M 上下文"), _m("kimi-k2.7-code", note="编码"),
                _m("kimi-k2.6", note="通用")],
     "billing": "按 token 计费（前缀缓存自动折价）；国内 api.moonshot.cn / 国际 api.moonshot.ai 双站，Key 不互通",
     "docs_url": "https://developer.cloud.tencent.com/article/2724746?policyId=1003",
     "borrow": "LiteLLM 内置 moonshot/（MIT）｜结论：LiteLLM 内置"},
    {"id": "zhipu", "name": "智谱 GLM", "category": "国内",
     "base_url": "https://open.bigmodel.cn/api/paas/v4",
     "auth_env": "ZHIPUAI_API_KEY", "needs_key": True,
     "litellm_prefix": "zhipu", "protocol": "openai", "probe": "chat",
     "models": [_m("glm-5.4", note="旗舰"), _m("glm-5.3"), _m("glm-5.3-flash", note="多模态快速")],
     "billing": "按 token 计费/资源包/Coding Plan 套餐分轨；标准 Key 走 /api/paas/v4，套餐 Key 走 /api/coding/paas/v4；国际站 api.z.ai",
     "docs_url": "https://biegao.ai/zhipu-glm-api-call-key-endpoint-first-chat/",
     "borrow": "LiteLLM 内置 zhipu/（MIT）｜官方 SDK zai-sdk（MIT）不另引｜结论：LiteLLM 内置"},
    {"id": "volcengine_ark", "name": "字节火山方舟（豆包）", "category": "国内",
     "base_url": "https://ark.cn-beijing.volces.com/api/v3",
     "auth_env": "ARK_API_KEY", "needs_key": True,
     "litellm_prefix": "volcengine", "protocol": "openai", "probe": "chat",
     "models": [_m("doubao-seed-2-1-pro-260915"), _m("doubao-seed-evolving", note="滚动更新")],
     "billing": "按 token 计费；须先在控制台开通对应模型服务；Chat 与 Responses 双面；多轮工具调用须原样回传 assistant 消息（含加密思维链字段）",
     "docs_url": "https://biegao.ai/doubao-api-how-to-use-volcengine-ark-key-first-call/",
     "borrow": "LiteLLM 内置 volcengine/（MIT）｜官方 SDK arkruntime 不另引｜结论：LiteLLM 内置"},
    {"id": "qianfan", "name": "百度千帆（文心 ERNIE）", "category": "国内",
     "base_url": "https://qianfan.baidubce.com/v2", "auth_env": "QIANFAN_API_KEY",
     "needs_key": True, "litellm_prefix": "openai", "protocol": "openai",
     "probe": "chat",
     "models": [_m("ernie-5.5-flash-preview"), _m("ernie-4.5-turbo-128k")],
     "billing": "按 token 计费（高峰/空闲时段价不同）；V2 OpenAI 兼容面，Bearer API Key（bce-v3/… 形）；旧 V1 AK/SK+OAuth 已不可用",
     "docs_url": "https://pypi.org/project/nonebot-plugin-ernie/",
     "borrow": "LiteLLM 无千帆原生前缀→openai/ 前缀+自定义 api_base 薄层（MIT 基座）｜结论：自研薄层（仅基址映射）"},
    {"id": "hunyuan", "name": "腾讯混元（TokenHub）", "category": "国内",
     "base_url": "https://api.hunyuan.cloud.tencent.com/v1",
     "auth_env": "TOKENHUB_API_KEY", "needs_key": True,
     "litellm_prefix": "openai", "protocol": "openai", "probe": "models",
     "models": [_m("hunyuan-hy4", note="以 TokenHub 模型广场调用名为准"),
                _m("hunyuan-hy4-flash", note="快速低价")],
     "billing": "按 token 计费/Token Plan 套餐；OpenAI 兼容面用 TokenHub API Key（sk-…），勿与腾讯云 CAM SecretId/Key 混用；旧 hyllm 签名鉴权已迁移",
     "docs_url": "https://developer.cloud.tencent.com/article/2793990",
     "borrow": "LiteLLM 无混元原生前缀→openai/ 前缀+自定义 api_base 薄层｜结论：自研薄层（仅基址映射）"},
    {"id": "minimax", "name": "MiniMax", "category": "国内",
     "base_url": "https://api.minimax.io/v1", "auth_env": "MINIMAX_API_KEY",
     "needs_key": True, "litellm_prefix": "minimax", "protocol": "openai",
     "probe": "chat",
     "models": [_m("MiniMax-M4", note="旗舰 1M 上下文"), _m("MiniMax-M3.1-Flash"),
                _m("MiniMax-M3")],
     "billing": "按 token 计费（长上下文分档）；OpenAI 兼容 /v1 与 Anthropic 兼容 /anthropic 双面；国内站 api.minimax.cn",
     "docs_url": "https://platform.minimax.io/docs/guides/text-generation",
     "borrow": "LiteLLM 内置 minimax/（MIT）｜结论：LiteLLM 内置"},
    {"id": "stepfun", "name": "阶跃星辰 StepFun", "category": "国内",
     "base_url": "https://api.stepfun.com/v1", "auth_env": "STEPFUN_API_KEY",
     "needs_key": True, "litellm_prefix": "openai", "protocol": "openai",
     "probe": "models",
     "models": [_m("step-5", note="旗舰 1M 上下文"), _m("step-3.7-flash", note="高速多模态"),
                _m("step-3.5-flash")],
     "billing": "按 token 计费/Step Plan 套餐（套餐走 /step_plan/v1 专属路径）；OpenAI 兼容清单为白名单（Chat/Models/Files 等）",
     "docs_url": "https://platform.stepfun.com/docs/zh/guides/developer/reasoning",
     "borrow": "LiteLLM 无阶跃原生前缀→openai/ 前缀+自定义 api_base 薄层｜结论：自研薄层（仅基址映射）"},
    {"id": "siliconflow", "name": "硅基流动 SiliconFlow", "category": "聚合",
     "base_url": "https://api.siliconflow.cn/v1", "auth_env": "SILICONFLOW_API_KEY",
     "needs_key": True, "litellm_prefix": "openai", "protocol": "openai",
     "probe": "models",
     "models": [_m("deepseek-ai/DeepSeek-V4-Flash"), _m("Qwen/Qwen3-8B", note="免费档"),
                _m("moonshotai/Kimi-K2.7-Code"), _m("zai-org/GLM-5.3")],
     "billing": "按 token 计费（人民币，部分模型免费/Pro 收费版区分）；模型 ID 为 厂商/模型 全名且大小写敏感；国内 .cn 与国际 .com 双站 Key 不互通；未实名账户限流",
     "docs_url": "https://therouter.ai/blog/siliconflow-api-complete-guide/",
     "borrow": "LiteLLM 以 openai/ 前缀+api_base 接入（MIT 基座）｜结论：自研薄层（仅基址映射）"},
    {"id": "openrouter", "name": "OpenRouter", "category": "聚合",
     "base_url": "https://openrouter.ai/api/v1", "auth_env": "OPENROUTER_API_KEY",
     "needs_key": True, "litellm_prefix": "openrouter", "protocol": "openai",
     "probe": "models",
     "models": [_m("anthropic/claude-sonnet-5.5"), _m("openai/gpt-5.6-sol"),
                _m("google/gemini-3.8-flash"), _m("deepseek/deepseek-v4-pro")],
     "billing": "平台按上游模型价透传计费（预付 credits）；模型 ID 为 author/model；GET /models 免 key 可查目录与 supported_parameters",
     "docs_url": "https://browsewiz.com/blog/expand-your-ai-assistant-with-custom-ai-chat-models-your-openai-api-compatible-services-guide",
     "borrow": "LiteLLM 内置 openrouter/（MIT）｜结论：LiteLLM 内置"},
    {"id": "groq", "name": "Groq", "category": "聚合",
     "base_url": "https://api.groq.com/openai/v1", "auth_env": "GROQ_API_KEY",
     "needs_key": True, "litellm_prefix": "groq", "protocol": "openai",
     "probe": "models",
     "models": [_m("openai/gpt-oss-120b"), _m("openai/gpt-oss-20b", note="低延迟"),
                _m("llama-3.3-70b-versatile"), _m("llama-3.1-8b-instant")],
     "billing": "按 token 计费（有免费层限额）；LPU 低延迟；Chat Completions + Responses 双面；工具/结构化按模型支持表",
     "docs_url": "https://console.groq.com/docs/responses-api",
     "borrow": "LiteLLM 内置 groq/（MIT）｜官方 SDK groq（Apache-2.0）不另引｜结论：LiteLLM 内置"},
    {"id": "together", "name": "Together AI", "category": "聚合",
     "base_url": "https://api.together.ai/v1", "auth_env": "TOGETHER_API_KEY",
     "needs_key": True, "litellm_prefix": "together_ai", "protocol": "openai",
     "probe": "models",
     "models": [_m("zai-org/GLM-5.3"), _m("deepseek-ai/DeepSeek-V4.1-Flash-1017"),
                _m("openai/gpt-oss-120b"), _m("moonshotai/Kimi-K3.1-Pro")],
     "billing": "无服务器按 token 计费，专属端点按 GPU 时长；模型 ID 为 org/model；专属端点走 api-inference.together.ai/v1",
     "docs_url": "https://docs.together.ai/docs/inference/responses-api",
     "borrow": "LiteLLM 内置 together_ai/（MIT）｜官方 SDK together（Apache-2.0）不另引｜结论：LiteLLM 内置"},
    {"id": "fireworks", "name": "Fireworks AI", "category": "聚合",
     "base_url": "https://api.fireworks.ai/inference/v1",
     "auth_env": "FIREWORKS_API_KEY", "needs_key": True,
     "litellm_prefix": "fireworks_ai", "protocol": "openai", "probe": "models",
     "models": [_m("accounts/fireworks/models/glm-5p3"),
                _m("accounts/fireworks/models/kimi-k3"),
                _m("accounts/fireworks/models/deepseek-v4-pro-0813"),
                _m("accounts/fireworks/models/gpt-oss-120b")],
     "billing": "无服务器按 token 计费（输入/缓存/输出），专属部署按 GPU 时长；模型 ID 为 accounts/fireworks/models/<slug>；OpenAI 与 Anthropic 双兼容面",
     "docs_url": "https://docs.fireworks.ai/nexus/apis-and-sdks",
     "borrow": "LiteLLM 内置 fireworks_ai/（MIT）｜结论：LiteLLM 内置"},
    {"id": "ollama", "name": "Ollama（本地）", "category": "本地",
     "base_url": "http://localhost:11434/v1", "auth_env": "OLLAMA_BASE_URL",
     "needs_key": False, "litellm_prefix": "ollama", "protocol": "openai",
     "probe": "models",
     "models": [_m("qwen3:8b", note="以 ollama list 为准"), _m("llama3.1:8b"),
                _m("deepseek-r1:7b")],
     "billing": "本地运行无 API 费用（硬件成本自理）；OpenAI 兼容 /v1（tool_choice 不支持）；原生 /api 面功能更全",
     "docs_url": "https://freakyjolly.com/ollama-api/",
     "borrow": "LiteLLM 内置 ollama/（MIT）｜Ollama 本体 MIT｜结论：LiteLLM 内置"},
    {"id": "lmstudio", "name": "LM Studio（本地）", "category": "本地",
     "base_url": "http://localhost:1234/v1", "auth_env": "LMSTUDIO_API_KEY",
     "needs_key": False, "litellm_prefix": "lm_studio", "protocol": "openai",
     "probe": "models",
     "models": [_m("local-model", note="以 /v1/models 返回 ID 为准")],
     "billing": "本地运行无 API 费用；默认免鉴权（可开 Require Authentication 后用 Bearer token）；工具/结构化支持取决于所载模型与版本",
     "docs_url": "https://freakyjolly.com/lm-studio-api-guide/",
     "borrow": "LiteLLM 内置 lm_studio/（MIT）｜结论：LiteLLM 内置"},
    {"id": "vllm", "name": "vLLM（自托管）", "category": "本地",
     "base_url": "http://localhost:8000/v1", "auth_env": "VLLM_API_KEY",
     "needs_key": False, "litellm_prefix": "hosted_vllm", "protocol": "openai",
     "probe": "models",
     "models": [_m("Qwen/Qwen3-8B", note="以 vllm serve 的模型名为准")],
     "billing": "自托管无 API 费用（GPU 成本自理）；工具调用需启动时加 --enable-auto-tool-choice 与 --tool-call-parser；结构化输出走 response_format/structured_outputs",
     "docs_url": "https://docs.vllm.ai/en/v0.23.0/serving/online_serving/openai_compatible_server/",
     "borrow": "LiteLLM 内置 hosted_vllm/（MIT）｜vLLM 本体 Apache-2.0｜结论：LiteLLM 内置"},
    {"id": "custom", "name": "自定义 OpenAI 兼容端点", "category": "自定义",
     "base_url": "", "auth_env": "LLM_API_KEY", "needs_key": True,
     "litellm_prefix": "openai", "protocol": "openai", "probe": "models",
     "models": [],
     "billing": "以端点服务商计费为准；任意 base_url+key+模型名（env LLM_BASE_URL/LLM_API_KEY/LLM_MODEL 亦可）",
     "docs_url": "https://docs.litellm.ai/docs/providers",
     "borrow": "LiteLLM openai/ 前缀+api_base 通用接入（MIT）｜结论：自研薄层（一等预设）"},
    {"id": "claude_code", "name": "Claude Code 本地 CLI（可选桥接）", "category": "本地",
     "base_url": "claude-cli://local", "auth_env": "CLAUDE_CODE_OAUTH_TOKEN",
     "needs_key": False, "litellm_prefix": "claude_code", "protocol": "cli",
     "probe": "cli",
     "models": [_m("claude-sonnet-5-5", tools=False, streaming=False,
                   structured=True, note="经 claude -p 无头调用，工具循环由 CLI 内部完成")],
     "billing": "订阅额度内无单次 API 费；仅限本人未修改的 claude 二进制+本人订阅登录（见 docs 取舍），产品化/代他人调用须改走 Anthropic API Key",
     "docs_url": "https://code.claude.com/docs/en/legal-and-compliance",
     "borrow": "自研薄层（subprocess 调官方 claude CLI）｜官方 CLI 本体不可修改｜结论：可选 provider，默认关，限制明示"},
    {"id": "qoder", "name": "Qoder CLI（官方无头模式）", "category": "本地",
     "base_url": "qoder-cli://local", "auth_env": "QODER_PERSONAL_ACCESS_TOKEN",
     "needs_key": True, "litellm_prefix": "qoder", "protocol": "cli",
     "probe": "qoder",
     "models": [_m("Ultimate", tools=False, streaming=False, note="旗舰档（默认）"),
                _m("Auto", tools=False, streaming=False, note="自动路由"),
                _m("Fast", tools=False, streaming=False, note="快速档"),
                _m("Efficient", tools=False, streaming=False, note="经济档"),
                _m("Qwen4-Max", tools=False, streaming=False),
                _m("Qwen3.8-Max", tools=False, streaming=False),
                _m("DeepSeek-V4-Pro", tools=False, streaming=False),
                _m("GLM-5.4", tools=False, streaming=False),
                _m("Kimi-K3.1-Pro", tools=False, streaming=False)],
     "billing": "按 credits 计费（CLI 返回 total_credits；token 用量不回传，台账记 credits、USD 记 0 并标注口径）；PAT 在 qoder.com/account/integrations 创建（pt- 前缀），经环境变量 QODER_PERSONAL_ACCESS_TOKEN 注入；工具调用经提示词 JSON 协议映射（可靠性低于原生 tool_calls，失败时按纯文本降级并明示）",
     "docs_url": "https://docs.qoder.com/cli/run-in-scripts",
     "borrow": "官方 qodercli 无头模式 -p -o json（docs.qoder.com）｜官方 Python SDK qoder-agent-sdk 亦驱动同一 CLI 且面向 Agent 会话（自有工具集），CP 需单步 chat 契约故用 CLI 薄适配（与 claude_code 同构）｜结论：官方 CLI 薄层"},
    {"id": "muse_bridge", "name": "Muse 桥接（所有者专属）", "category": "所有者",
     "base_url": "http://127.0.0.1:8791/v1", "auth_env": "MUSE_BRIDGE_SOURCE_TOKEN",
     "needs_key": False, "litellm_prefix": "muse_bridge", "protocol": "openai",
     "probe": "bridge",
     "models": [_m("muse-spark-1.3-bridge", tools=True, streaming=False,
                   structured=True, note="经本地源头服务（OpenAI 兼容），文件队列兜底")],
     "billing": "成本记 0（所有者本人 Muse 经本地源头服务作答）；仅 role=owner/MUSE_BRIDGE_OWNER 账号可用，他人须配自己的 key",
     "docs_url": "",
     "borrow": "自研（源头服务 scripts/muse_bridge_source.py 包装既有 muse_bridge 文件队列）｜结论：无 key 过渡模式，源头不可用自动回退文件队列"},
]

PRESET_BY_ID = {p["id"]: p for p in PRESETS}


def preset_count() -> dict:
    return {"providers": len(PRESETS),
            "models": sum(len(p["models"]) for p in PRESETS)}


# ---------------------------------------------------------------- 脱敏

def mask_key(key: str) -> str:
    """脱敏尾号：••••1234（不足 4 位全遮）。永不回显明文。"""
    k = (key or "").strip()
    if not k:
        return ""
    if len(k) <= 4:
        return "••••"
    return "••••" + k[-4:]


def scrub(text: str, *secrets: str) -> str:
    """日志/错误文案脱敏：把出现的密钥原文替换为 ••••。"""
    out = str(text or "")
    for s in secrets:
        if s and len(s) >= 6:
            out = out.replace(s, "••••")
    return out


# ---------------------------------------------------------------- 存储

def _data_dir() -> Path:
    env = os.environ.get("MODEL_PROVIDERS_DIR")
    if env:
        return Path(env)
    return Path(__file__).resolve().parents[2] / "data"


def _config_path() -> Path:
    return _data_dir() / "model_providers.json"


def _key_path() -> Path:
    return _data_dir() / ".model_providers.key"


def _chmod600(path: Path) -> None:
    try:
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
    except OSError:
        pass


def _fernet():
    """返回 Fernet 实例；cryptography 不可用返回 None（降级混淆）。"""
    try:
        from cryptography.fernet import Fernet
    except Exception:
        return None
    env_key = os.environ.get("MODEL_CONFIG_ENCRYPTION_KEY", "").strip()
    if env_key:
        try:
            return Fernet(env_key.encode())
        except Exception:
            return None
    kp = _key_path()
    try:
        if kp.exists():
            return Fernet(kp.read_bytes().strip())
        kp.parent.mkdir(parents=True, exist_ok=True)
        key = Fernet.generate_key()
        kp.write_bytes(key)
        _chmod600(kp)
        return Fernet(key)
    except Exception:
        return None


def encryption_mode() -> str:
    return "fernet" if _fernet() is not None else "obfuscated-600（降级：cryptography 不可用）"


def _encrypt(plain: str) -> str:
    f = _fernet()
    if f is not None:
        return "fernet:" + f.encrypt(plain.encode()).decode()
    return "b64:" + base64.b64encode(plain.encode()).decode()


def _decrypt(token: str) -> str:
    if not token:
        return ""
    try:
        if token.startswith("fernet:"):
            f = _fernet()
            return f.decrypt(token[7:].encode()).decode() if f else ""
        if token.startswith("b64:"):
            return base64.b64decode(token[4:].encode()).decode()
    except Exception:
        return ""
    return ""


def load_store() -> dict:
    p = _config_path()
    if not p.exists():
        return {"providers": {}, "routes": {}, "updated_at": None}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {"providers": {}, "routes": {}, "updated_at": None}
    data.setdefault("providers", {})
    data.setdefault("routes", {})
    return data


def save_store(store: dict) -> None:
    p = _config_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    store["updated_at"] = datetime.now(timezone.utc).isoformat()
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(store, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, p)
    _chmod600(p)


def save_provider_config(provider_id: str, api_key: str = None,
                         base_url: str = None, model: str = None,
                         extra: dict = None) -> dict:
    """保存页面配置；api_key 非空才更新（空串=不改），clear 语义由删除接口承担。"""
    if provider_id not in PRESET_BY_ID:
        raise ValueError(f"未知提供商：{provider_id}")
    store = load_store()
    entry = dict(store["providers"].get(provider_id) or {})
    if api_key:
        entry["api_key_enc"] = _encrypt(api_key.strip())
    if base_url is not None:
        entry["base_url"] = base_url.strip().rstrip("/")
    if model is not None:
        entry["model"] = model.strip()
    if extra:
        merged = dict(entry.get("extra") or {})
        for k, v in extra.items():
            if v:
                merged[k] = str(v).strip()
        entry["extra"] = merged
    entry["updated_at"] = datetime.now(timezone.utc).isoformat()
    store["providers"][provider_id] = entry
    save_store(store)
    bump_config_version()
    return provider_status(provider_id, store)


def clear_provider_config(provider_id: str) -> dict:
    store = load_store()
    store["providers"].pop(provider_id, None)
    save_store(store)
    bump_config_version()
    return provider_status(provider_id, store)


def save_routes(routes: dict) -> dict:
    clean = {}
    for scene, route in (routes or {}).items():
        if scene not in SCENE_IDS:
            continue
        pid = (route or {}).get("provider") or ""
        if pid and pid not in PRESET_BY_ID:
            raise ValueError(f"未知提供商：{pid}")
        clean[scene] = {"provider": pid,
                        "model": ((route or {}).get("model") or "").strip()}
    store = load_store()
    store["routes"] = clean
    save_store(store)
    return clean


def get_routes() -> dict:
    return load_store().get("routes") or {}


# ---------------------------------------------------------------- 角色路由
# 模型驱动主循环的角色选择（2026-12-18 追加需求）：全局默认 + 按角色覆盖。
# 角色与既有两级分工对齐：planner（计划/结论大模型）、executor_decider
# （主循环采样与小步决策，对齐 DECIDER 层）、reflection（反思/Critic）、
# conclusion（结论成文）。存储沿用本文件 store（model_providers.json），
# 键 role_routes：{"default": {...}, "<role>": {...}}，provider 为空=清除。

ROLE_IDS = ["planner", "executor_decider", "reflection", "conclusion"]
ROLE_LABELS = {"planner": "规划（planner）",
               "executor_decider": "执行决策（executor-decider）",
               "reflection": "反思（reflection）",
               "conclusion": "结论（conclusion）"}


def get_role_routes() -> dict:
    return load_store().get("role_routes") or {}


def save_role_route(role: str, provider: str, model: str = "") -> dict:
    """保存一条角色路由（role='default' 为全局默认）；provider 空=清除。"""
    if role != "default" and role not in ROLE_IDS:
        raise ValueError(f"未知角色：{role}")
    pid = (provider or "").strip()
    if pid and pid not in PRESET_BY_ID:
        raise ValueError(f"未知提供商：{pid}")
    store = load_store()
    routes = dict(store.get("role_routes") or {})
    if pid:
        routes[role] = {"provider": pid, "model": (model or "").strip()}
    else:
        routes.pop(role, None)
    store["role_routes"] = routes
    save_store(store)
    try:
        bump_config_version()
    except Exception:
        pass
    return routes


def resolve_role_route(role: str = None, store: dict = None):
    """角色路由解析：角色覆盖 → 全局默认 → 场景 default 路由 → None(env)。

    返回与 resolve_scene 同形的生效配置 dict（含 configured/needs 标注由
    调用方补），或 None 表示走既有 env 链（config.llm_config）。
    """
    store = store if store is not None else load_store()
    routes = store.get("role_routes") or {}
    route = None
    source = ""
    if role and (routes.get(role) or {}).get("provider"):
        route, source = routes[role], f"role:{role}"
    elif (routes.get("default") or {}).get("provider"):
        route, source = routes["default"], "role:default"
    if route:
        pid = route["provider"]
        if pid not in PRESET_BY_ID:
            return None
        r = resolve_provider(pid, store)
        if route.get("model"):
            r["model"] = route["model"]
        r["litellm_model"] = litellm_model_for(pid, r["model"])
        r["selection_source"] = source
        return r
    scene = resolve_scene("default", store)
    if scene is not None:
        scene["selection_source"] = "scene:default"
    return scene


# ---------------------------------------------------------------- 生效解析

def resolve_provider(provider_id: str, store: dict = None) -> dict:
    """解析某提供商的生效配置（env 优先于页面保存）。

    返回 {provider, base_url, api_key, model, key_source(env|stored|none),
    key_masked, configured}。api_key 仅服务端内部使用，禁止进响应/日志。
    """
    preset = PRESET_BY_ID[provider_id]
    store = store if store is not None else load_store()
    saved = (store.get("providers") or {}).get(provider_id) or {}

    env_key = ""
    if provider_id == "custom":
        env_key = os.environ.get("LLM_API_KEY", "")
    elif preset["needs_key"]:
        env_key = os.environ.get(preset["auth_env"], "")
    stored_key = _decrypt(saved.get("api_key_enc") or "")
    api_key = env_key or stored_key
    key_source = "env" if env_key else ("stored" if stored_key else "none")

    base_url = (saved.get("base_url") or "").strip()
    if provider_id == "custom":
        base_url = base_url or os.environ.get("LLM_BASE_URL", "")
    if provider_id == "azure_openai":
        base_url = base_url or os.environ.get("AZURE_OPENAI_ENDPOINT", "")
    if provider_id == "ollama":
        base_url = base_url or os.environ.get("OLLAMA_BASE_URL", "")
    base_url = (base_url or preset["base_url"]).rstrip("/")

    model = (saved.get("model") or "").strip()
    if not model:
        if provider_id == "custom":
            model = os.environ.get("LLM_MODEL", "")
        elif provider_id == "qoder":
            model = (os.environ.get("QODER_MODEL", "").strip()
                     or os.environ.get("LLM_MODEL", "").strip()
                     or preset["models"][0]["id"])
        elif preset["models"]:
            model = preset["models"][0]["id"]
    if provider_id == "muse_bridge":
        enabled = os.environ.get("MUSE_BRIDGE", "").lower() in ("1", "true", "yes")
        token = os.environ.get("MUSE_BRIDGE_SOURCE_TOKEN", "").strip()
        from ..config import bridge_base_url
        base_url = (saved.get("base_url") or "").strip().rstrip("/") or (
            bridge_base_url() or preset["base_url"])
        return {"provider": provider_id, "base_url": base_url,
                "api_key": token,
                "model": model,
                "key_source": "env" if token else ("bridge" if enabled else "none"),
                "key_masked": mask_key(token), "configured": enabled,
                "extra": saved.get("extra") or {}}
    if provider_id == "claude_code":
        import shutil
        return {"provider": provider_id, "base_url": base_url, "api_key": "",
                "model": model, "key_source": "cli" if shutil.which("claude") else "none",
                "key_masked": "", "configured": bool(shutil.which("claude")),
                "extra": saved.get("extra") or {}}
    if provider_id == "qoder":
        exe = find_qoder_cli()
        local_login = qoder_local_login_enabled()
        return {"provider": provider_id, "base_url": base_url,
                "api_key": api_key, "model": model,
                "key_source": key_source if api_key else ("cli" if local_login else "none"),
                "key_masked": mask_key(api_key),
                "configured": bool(exe and (api_key or local_login)),
                "extra": saved.get("extra") or {}}
    configured = bool(base_url and model and (api_key or not preset["needs_key"]))
    if preset["probe"] == "cloud_credentials":
        # 云凭证类（Bedrock/Vertex）：无云凭证环境变量时不算已配置，
        # 避免页面误报「已配置」；连接测试会给出云凭证指引。
        cred_envs = ("AWS_ACCESS_KEY_ID", "AWS_PROFILE",
                     "GOOGLE_APPLICATION_CREDENTIALS", "VERTEXAI_PROJECT",
                     "GOOGLE_CLOUD_PROJECT")
        configured = bool(configured and any(os.environ.get(e) for e in cred_envs))
    return {"provider": provider_id, "base_url": base_url, "api_key": api_key,
            "model": model, "key_source": key_source,
            "key_masked": mask_key(api_key), "configured": configured,
            "extra": saved.get("extra") or {}}


def provider_status(provider_id: str, store: dict = None) -> dict:
    """对外状态（无明文 key）：配置来源/脱敏尾号/生效基址与模型。"""
    preset = PRESET_BY_ID[provider_id]
    r = resolve_provider(provider_id, store)
    status = {"provider": provider_id, "configured": r["configured"],
              "key_source": r["key_source"], "key_masked": r["key_masked"],
              "base_url": r["base_url"], "model": r["model"],
              "needs_key": preset["needs_key"], "auth_env": preset["auth_env"]}
    if provider_id == "qoder":
        exe = find_qoder_cli()
        status["qoder_cli"] = {
            "found": bool(exe),
            "path": exe or "",
            "token_configured": bool(r["api_key"]),
            "local_login_enabled": qoder_local_login_enabled(),
            "hint": ("已配置 PAT：经官方 qodercli 无头模式调用" if exe and r["api_key"]
                     else "已启用本机 CLI 登录：请测试连接确认登录有效"
                     if exe and qoder_local_login_enabled()
                     else "需安装 qodercli 并配置 PAT，或设置 QODER_USE_LOCAL_LOGIN=1 复用本机登录"),
        }
    if provider_id == "muse_bridge":
        # 源头健康与最近延迟（供应商页展示；探活失败明示，不伪造）
        try:
            from .muse_bridge import source_status
            status["bridge_source"] = source_status()
        except Exception:
            status["bridge_source"] = {"configured": bool(r["api_key"]),
                                       "healthy": False,
                                       "base_url": r["base_url"],
                                       "error": "源头状态探活失败"}
    return status


def litellm_model_for(provider_id: str, model: str) -> str:
    preset = PRESET_BY_ID[provider_id]
    prefix = preset["litellm_prefix"]
    m = (model or "").strip()
    if not m:
        return ""
    return m if m.startswith(prefix + "/") else f"{prefix}/{m}"


def resolve_scene(scene: str = None, store: dict = None):
    """场景路由解析：返回生效 provider 配置 dict 或 None（走既有 env 链）。

    顺序：场景专属路由 → default 路由 → None（config 既有 env 解析）。
    路由指向未配置的提供商时返回带 configured=False 的 dict，
    由调用方决定回退并明示，不静默换模型。
    """
    store = store if store is not None else load_store()
    routes = store.get("routes") or {}
    route = routes.get(scene or "default") or routes.get("default")
    if not route or not route.get("provider"):
        return None
    pid = route["provider"]
    if pid not in PRESET_BY_ID:
        return None
    r = resolve_provider(pid, store)
    if route.get("model"):
        r["model"] = route["model"]
    r["scene"] = scene or "default"
    r["litellm_model"] = litellm_model_for(pid, r["model"])
    return r


# ---------------------------------------------------------------- 探活

CATEGORIES = {
    "ok": ("连接成功", "可直接保存并选用该模型"),
    "auth_invalid": ("密钥无效", "检查 API Key 是否复制完整、是否属于该平台/地域，重新粘贴后重试"),
    "network": ("网络不通", "检查基址是否可达（本地服务是否启动、代理/防火墙），稍后重试"),
    "model_not_found": ("模型不存在", "核对模型 ID 与控制台模型列表一致（大小写/前缀），或先开通该模型服务"),
    "rate_limited": ("限流", "请求过频或免费层限额已满，稍等片刻再测，或升级套餐额度"),
    "quota": ("额度不足", "账户余额/套餐额度不足，充值或更换有额度的 Key 后重试"),
    "server": ("服务端错误", "平台侧暂时异常，稍后重试；持续失败请查看平台状态页"),
    "cloud_credentials": ("需云凭证", "该平台不用单 Key：请按说明配置云凭证（环境变量）后重试"),
    "not_configured": ("未配置", "先填写基址/Key/模型再测试"),
    "unknown": ("未知错误", "查看下方详情（已脱敏），对照平台文档排查"),
}


def classify_probe_error(status_code: int = None, body_text: str = "",
                         exc: Exception = None) -> str:
    """探活失败分类（纯函数，mock 可测）。"""
    if exc is not None:
        name = type(exc).__name__.lower()
        msg = str(exc).lower()
        if any(k in name for k in ("connect", "timeout", "network", "invalidurl",
                                   "proxy", "ssl", "certificate")) or \
           any(k in msg for k in ("connect", "timed out", "timeout", "name or service",
                                  "nodename", "unreachable", "refused", "invalid port",
                                  "proxy", "ssl", "certificate")):
            return "network"
        return "unknown"
    body = (body_text or "").lower()
    if status_code in (401, 403):
        if any(k in body for k in ("quota", "insufficient", "balance", "额度", "余额")):
            return "quota"
        return "auth_invalid"
    if status_code == 404:
        return "model_not_found"
    if status_code == 429:
        if any(k in body for k in ("quota", "insufficient", "billing", "额度")):
            return "quota"
        return "rate_limited"
    if status_code == 402:
        return "quota"
    if status_code == 400:
        if any(k in body for k in ("model", "模型")):
            return "model_not_found"
        if any(k in body for k in ("api key", "apikey", "auth", "密钥", "鉴权")):
            return "auth_invalid"
        return "unknown"
    if status_code and status_code >= 500:
        return "server"
    return "unknown"


def _probe_result(ok, category, latency_ms=None, model="", detail="", key=""):
    label, action = CATEGORIES.get(category, CATEGORIES["unknown"])
    return {"ok": ok, "category": category, "category_label": label,
            "message": f"{label}：{action}" if not ok else "连接成功，该模型可调用",
            "recovery": action, "latency_ms": latency_ms,
            "model_checked": model,
            "detail": scrub(detail, key)[:300]}


def _probe_headers(preset: dict, api_key: str) -> dict:
    proto = preset["protocol"]
    if proto == "anthropic":
        return {"x-api-key": api_key, "anthropic-version": "2023-06-01",
                "Content-Type": "application/json"}
    if proto == "gemini":
        return {"x-goog-api-key": api_key, "Content-Type": "application/json"}
    if proto == "azure":
        return {"api-key": api_key, "Content-Type": "application/json"}
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    return headers


def test_connection(provider_id: str, api_key: str = None, base_url: str = None,
                    model: str = None, transport=None, timeout_s: float = 15.0) -> dict:
    """一键连接测试：最小探活请求（models 列表或 1-token chat）。

    transport 可注入 httpx.MockTransport 供 mock 测试；真实探活每家
    至多 1 次请求，不做批量探测。日志不落 key（detail 经 scrub）。
    """
    if provider_id not in PRESET_BY_ID:
        return _probe_result(False, "not_configured", detail=f"未知提供商：{provider_id}")
    preset = PRESET_BY_ID[provider_id]
    resolved = resolve_provider(provider_id)
    key = (api_key or "").strip() or resolved["api_key"]
    base = (base_url or "").strip().rstrip("/") or resolved["base_url"]
    mdl = (model or "").strip() or resolved["model"]

    if preset["probe"] == "qoder":
        exe = find_qoder_cli()
        if not exe:
            return _probe_result(False, "not_configured", model=mdl,
                                 detail="未检测到 qodercli：npm install -g @qoder-ai/qodercli（或 curl -fsSL https://qoder.com/install | bash）后重试；也可用 QODER_CLI_PATH 指定路径")
        if not key and not qoder_local_login_enabled():
            return _probe_result(False, "not_configured", model=mdl,
                                 detail="请配置 QODER_PERSONAL_ACCESS_TOKEN，或设置 QODER_USE_LOCAL_LOGIN=1 并在本机运行 qodercli login")
        # 真实探活：--list-models 走一次官方 API（验令牌+模型目录），不生成内容
        t0 = time.time()
        try:
            models = qoder_list_models(token=key, timeout_s=max(timeout_s, 60.0))
        except Exception as e:
            return _probe_result(False, classify_probe_error(exc=e), model=mdl,
                                 detail=f"qodercli 探活失败：{e}", key=key)
        latency = int((time.time() - t0) * 1000)
        if mdl and models and mdl not in models:
            return _probe_result(False, "model_not_found", latency, mdl,
                                 detail=f"模型目录共 {len(models)} 个，未包含「{mdl}」（核对大小写）", key=key)
        return _probe_result(True, "ok", latency, mdl,
                             detail=f"qodercli 探活成功：鉴权有效，模型目录 {len(models)} 个（{exe}）")
    if preset["probe"] == "cli":
        import shutil
        if shutil.which("claude"):
            return _probe_result(True, "ok", model=mdl,
                                 detail="检测到 claude CLI；须已用本人订阅登录（claude setup-token 或交互登录），订阅额度与速率限制适用")
        return _probe_result(False, "not_configured", model=mdl,
                             detail="未检测到 claude 命令：安装 Claude Code 并用本人账号登录后重试；产品化场景请改用 Anthropic 官方 API")
    if preset["probe"] == "bridge":
        if not resolved["configured"]:
            return _probe_result(False, "not_configured", model=mdl,
                                 detail="MUSE_BRIDGE 未启用；桥接仅所有者可用，设 MUSE_BRIDGE=1 后重启后端")
        # 源头探活：只打 /health，不真实提交对话（不占用工作者）
        from .muse_bridge import source_status
        st = source_status(force=True, transport=transport)
        if st["healthy"]:
            last = st.get("last_call_latency_ms")
            return _probe_result(
                True, "ok", latency_ms=st.get("latency_ms"), model=mdl,
                detail=f"源头服务健康（{st['base_url']}，待处理 "
                       f"{st.get('pending_requests')}，最近调用延迟 "
                       f"{last if last is not None else '—'}ms）")
        return _probe_result(
            True, "ok", model=mdl,
            detail=f"桥接已启用；源头暂不可达（{st.get('error') or '无响应'}），"
                   "调用将自动回退文件队列")
    if preset["probe"] == "cloud":
        missing = [f for f in preset.get("extra_fields", [])
                   if not os.environ.get(f) and not (resolved.get("extra") or {}).get(f)]
        if provider_id == "bedrock" and (key or os.environ.get("AWS_ACCESS_KEY_ID")):
            missing = []
        if missing:
            return _probe_result(False, "cloud_credentials", model=mdl,
                                 detail="缺少云凭证环境变量：" + "、".join(missing))
        return _probe_result(True, "ok", model=mdl,
                             detail="云凭证已配置（探活仅做凭证存在性检查，真实调用走 LiteLLM 签名请求）")
    if not base:
        return _probe_result(False, "not_configured", model=mdl, detail="基址为空")
    if preset["needs_key"] and not key:
        return _probe_result(False, "not_configured", model=mdl,
                             detail=f"未填写 API Key（也可用环境变量 {preset['auth_env']}）")

    headers = _probe_headers(preset, key)
    t0 = time.time()
    try:
        try:
            client = httpx.Client(timeout=timeout_s, transport=transport)
        except httpx.InvalidURL:
            # 环境 NO_PROXY 含 [::1] 等条目时 httpx 构造即抛 InvalidURL。
            # 回退：显式取环境代理（本地基址直连），trust_env=False 避开
            # NO_PROXY 解析，避免误报基址错误。
            proxy = (os.environ.get("https_proxy") or os.environ.get("HTTPS_PROXY")
                     or os.environ.get("http_proxy") or os.environ.get("HTTP_PROXY"))
            if any(h in base for h in ("localhost", "127.0.0.1", "[::1]")):
                proxy = None
            client = httpx.Client(timeout=timeout_s, transport=transport,
                                  trust_env=False, proxy=proxy,
                                  verify=os.environ.get("SSL_CERT_FILE") or True)
        try:
            if preset["probe"] == "chat":
                if not mdl:
                    return _probe_result(False, "not_configured", detail="未选择模型")
                url = f"{base}/chat/completions"
                resp = client.post(url, headers=headers, json={
                    "model": mdl, "messages": [{"role": "user", "content": "ping"}],
                    "max_tokens": 1})
            else:
                url = f"{base}/models"
                resp = client.get(url, headers=headers)
        finally:
            client.close()
    except Exception as e:  # 网络层异常统一分类，不外抛
        cat = classify_probe_error(exc=e)
        return _probe_result(False, cat, model=mdl,
                             detail=f"{type(e).__name__}: {e}", key=key)
    latency = int((time.time() - t0) * 1000)
    if resp.status_code < 300:
        # models 探活顺带核对模型是否存在于目录（目录非空且查不到 → 模型不存在）
        if preset["probe"] == "models" and mdl:
            try:
                ids = [d.get("id") for d in (resp.json().get("data") or [])]
                bare = mdl.split("/")[-1]
                if ids and mdl not in ids and bare not in ids and \
                        not any(i and i.endswith("/" + bare) for i in ids):
                    return _probe_result(False, "model_not_found", latency, mdl,
                                         detail="models 目录中未找到该模型 ID", key=key)
            except Exception:
                pass
        return _probe_result(True, "ok", latency, mdl)
    cat = classify_probe_error(resp.status_code, resp.text)
    return _probe_result(False, cat, latency, mdl,
                         detail=f"HTTP {resp.status_code}：{resp.text[:200]}", key=key)


# ---------------------------------------------------------------- 成本归集

_MODEL_PREFIX_TO_PROVIDER = {}
for _p in PRESETS:
    _MODEL_PREFIX_TO_PROVIDER.setdefault(_p["litellm_prefix"], _p["id"])
_MODEL_PREFIX_TO_PROVIDER.update({"openai": "openai", "rule": "rule"})


def infer_provider(model: str, usage_provider: str = "") -> str:
    """台账行归集到提供商：优先 usage.provider，其次模型前缀/已知模型 ID。"""
    if usage_provider and usage_provider in PRESET_BY_ID:
        return usage_provider
    if usage_provider:
        return usage_provider
    m = (model or "").strip()
    for p in PRESETS:
        if any(mm["id"] == m for mm in p["models"]):
            return p["id"]
    return "unknown"


def costs_by_provider(limit: int = 1000) -> dict:
    """llm_usage 台账按提供商归集（与 cost_ledger 同源 trace_events）。"""
    import json as _json
    from .. import db
    c = db.conn()
    try:
        rows = c.execute(
            "SELECT run_id, agent, model, tokens_in, tokens_out, cost_usd,"
            " payload_json, created_at FROM trace_events"
            " WHERE event_type='llm_usage' ORDER BY id DESC LIMIT ?",
            (limit,)).fetchall()
    finally:
        c.close()
    by_provider, by_model = {}, {}
    total = {"prompt_tokens": 0, "completion_tokens": 0,
             "cost_usd": 0.0, "cost_cny": 0.0, "calls": 0}
    for r in rows:
        try:
            payload = _json.loads(r[6] or "{}")
        except Exception:
            payload = {}
        usage = payload.get("usage") or {}
        provider = infer_provider(r[2] or "", usage.get("provider") or "")
        cost_cny = float(payload.get("cost_cny") or 0.0)
        for bucket, key in ((by_provider, provider), (by_model, r[2] or "unknown")):
            b = bucket.setdefault(key, {"prompt_tokens": 0, "completion_tokens": 0,
                                        "cost_usd": 0.0, "cost_cny": 0.0, "calls": 0})
            b["prompt_tokens"] += r[3] or 0
            b["completion_tokens"] += r[4] or 0
            b["cost_usd"] = round(b["cost_usd"] + (r[5] or 0.0), 6)
            b["cost_cny"] = round(b["cost_cny"] + cost_cny, 6)
            b["calls"] += 1
        total["prompt_tokens"] += r[3] or 0
        total["completion_tokens"] += r[4] or 0
        total["cost_usd"] = round(total["cost_usd"] + (r[5] or 0.0), 6)
        total["cost_cny"] = round(total["cost_cny"] + cost_cny, 6)
        total["calls"] += 1
    names = {p["id"]: p["name"] for p in PRESETS}
    return {"total": total,
            "by_provider": [{"provider": k, "name": names.get(k, k), **v}
                            for k, v in sorted(by_provider.items())],
            "by_model": [{"model": k, **v} for k, v in sorted(by_model.items())],
            "basis": "trace_events.llm_usage（provider 取 payload.usage.provider，缺失时按模型 ID 推断）"}


# ---------------------------------------------------------------- Claude Code CLI 薄层

def call_claude_cli(messages: list, model: str = "", timeout_s: float = 300.0) -> dict:
    """经官方 claude CLI 无头模式调用（可选 provider，限制见 docs 取舍）。

    只做薄适配：拼 prompt → `claude -p --output-format json` → 转 OpenAI 形状。
    不提取/转交 OAuth token，不修改 CLI 本体；失败抛 RuntimeError 由
    LLMClient 统一降级分类。
    """
    import shutil
    import subprocess
    exe = shutil.which("claude")
    if not exe:
        raise RuntimeError("未检测到 claude CLI，请安装 Claude Code 并用本人账号登录，或改用 Anthropic 官方 API")
    prompt_parts = []
    for m in messages or []:
        role = m.get("role", "user")
        content = m.get("content") or ""
        if isinstance(content, list):
            content = " ".join(c.get("text", "") for c in content if isinstance(c, dict))
        prompt_parts.append(f"[{role}] {content}")
    cmd = [exe, "-p", "\n\n".join(prompt_parts), "--output-format", "json"]
    if model:
        cmd += ["--model", model]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_s)
    if proc.returncode != 0:
        raise RuntimeError(f"claude CLI 调用失败（exit {proc.returncode}）：{(proc.stderr or proc.stdout)[:200]}")
    try:
        data = json.loads(proc.stdout)
        text = data.get("result") or ""
        usage = data.get("usage") or {}
    except Exception:
        text, usage = proc.stdout.strip(), {}
    return {"choices": [{"message": {"content": text, "tool_calls": []},
                         "finish_reason": "stop"}],
            "usage": {"prompt_tokens": int(usage.get("input_tokens") or 0),
                      "completion_tokens": int(usage.get("output_tokens") or 0)}}


# ---------------------------------------------------------------- Qoder CLI 薄层

def find_qoder_cli() -> str:
    """定位 qodercli 可执行文件：QODER_CLI_PATH → PATH(qodercli/qoder)。"""
    import shutil
    explicit = (os.environ.get("QODER_CLI_PATH") or "").strip()
    if explicit and os.path.isfile(explicit) and os.access(explicit, os.X_OK):
        return explicit
    return shutil.which("qodercli") or shutil.which("qoder") or ""


def _qoder_env(token: str) -> dict:
    env = dict(os.environ)
    if token:
        env["QODER_PERSONAL_ACCESS_TOKEN"] = token
    return env


def qoder_list_models(token: str = "", timeout_s: float = 30.0, runner=None) -> list:
    """`qodercli --list-models` 真实探活：返回模型名列表。"""
    exe = find_qoder_cli()
    if not exe:
        raise RuntimeError("未检测到 qodercli 可执行文件")
    tok = token or os.environ.get("QODER_PERSONAL_ACCESS_TOKEN", "")
    run = runner or _run_subprocess
    try:
        proc = run([exe, "--list-models"], timeout_s=timeout_s, env=_qoder_env(tok))
    except Exception as e:
        if type(e).__name__ == "TimeoutExpired":
            raise RuntimeError(f"qodercli --list-models 超时（>{timeout_s:.0f}s，"
                               "CLI 冷启动较慢，可重试）") from e
        raise
    if proc["returncode"] != 0:
        raise RuntimeError(f"qodercli --list-models 失败（exit {proc['returncode']}）："
                           f"{(proc['stderr'] or proc['stdout'])[:200]}")
    names = []
    for line in (proc["stdout"] or "").splitlines():
        name = line.strip()
        if name and name.upper() != "MODEL":
            names.append(name)
    return names


# Qoder 子进程取消注册表（方案 §7.4）：run_id → 在途 Popen 集合。
# subprocess.run 无法运行级取消；改 Popen 后 cancel_qoder 可 terminate。
_QODER_PROCS: dict = {}
_QODER_CANCELLED: set = set()


class QoderCancelledError(RuntimeError):
    """Qoder 调用被运行级取消终止（调用方须分类为 cancelled，不伪装成功）。"""


def _register_qoder_proc(run_id, proc):
    if run_id:
        _QODER_PROCS.setdefault(run_id, set()).add(proc)


def _unregister_qoder_proc(run_id, proc):
    if run_id and run_id in _QODER_PROCS:
        _QODER_PROCS[run_id].discard(proc)
        if not _QODER_PROCS[run_id]:
            _QODER_PROCS.pop(run_id, None)


def cancel_qoder(run_id: str) -> bool:
    """终止某运行在途的 Qoder 子进程：terminate → 3s 未退则 kill。

    返回是否找到并终止了在途进程。取消后该运行的后续 Qoder 调用
    直接抛 QoderCancelledError（迟到调用不新起进程）。
    """
    if not run_id:
        return False
    _QODER_CANCELLED.add(run_id)
    procs = list(_QODER_PROCS.get(run_id) or [])
    killed = False
    for proc in procs:
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except Exception:
                    proc.kill()
                killed = True
        except Exception:
            pass
    return killed


def clear_qoder_cancel(run_id: str) -> None:
    """新 attempt 开始时清除取消标记（重试运行可用）。"""
    _QODER_CANCELLED.discard(run_id)


def _run_subprocess(cmd: list, timeout_s: float, env: dict = None, cwd: str = None,
                    run_id: str = None) -> dict:
    """Popen 执行并登记取消句柄；超时 kill 并抛 TimeoutExpired（语义不变）。

    run_id 给定时：取消标记已置 → 不起进程直接抛 QoderCancelledError；
    执行中被 cancel_qoder 终止 → 抛 QoderCancelledError。
    """
    import subprocess
    if run_id and run_id in _QODER_CANCELLED:
        raise QoderCancelledError(f"Qoder 调用已取消（run_id={run_id}）")
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, encoding="utf-8", env=env, cwd=cwd)
    _register_qoder_proc(run_id, proc)
    try:
        stdout, stderr = proc.communicate(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        proc.kill()
        try:
            proc.communicate(timeout=5)
        except Exception:
            pass
        raise
    finally:
        _unregister_qoder_proc(run_id, proc)
    if run_id and run_id in _QODER_CANCELLED:
        raise QoderCancelledError(f"Qoder 调用已取消（run_id={run_id}）")
    return {"returncode": proc.returncode, "stdout": stdout or "",
            "stderr": stderr or ""}


def _qoder_prompt(messages: list, tools: list = None):
    """messages → (system_prompt, prompt)：system 走 --system-prompt，
    其余按角色拼装；tools 非空时追加 JSON 工具协议指令。"""
    system_parts, parts = [], []
    for m in messages or []:
        role = m.get("role", "user")
        content = m.get("content") or ""
        if isinstance(content, list):
            content = " ".join(c.get("text", "") for c in content if isinstance(c, dict))
        if role == "system":
            system_parts.append(content)
        elif role == "tool":
            name = m.get("name") or m.get("tool_call_id") or "tool"
            parts.append(f"[工具结果 {name}] {content}")
        elif role == "assistant" and m.get("tool_calls"):
            calls = []
            for tc in m["tool_calls"]:
                fn = tc.get("function") or {}
                calls.append({"name": fn.get("name") or tc.get("name") or "",
                              "arguments": fn.get("arguments") or tc.get("arguments") or {}})
            parts.append("[assistant 工具调用] " + json.dumps(
                {"tool_calls": calls}, ensure_ascii=False))
            if content:
                parts.append(f"[assistant] {content}")
        else:
            parts.append(f"[{role}] {content}")
    if tools:
        specs = []
        for t in tools:
            fn = t.get("function") or t
            specs.append({"name": fn.get("name", ""),
                          "description": fn.get("description", ""),
                          "parameters": fn.get("parameters") or {}})
        parts.append(
            "【工具协议·严格遵守】你处于无工具运行环境：禁止尝试调用任何内置工具、"
            "MCP 服务或外部系统，也不要声称工具不可用。需要外部数据时，唯一允许的"
            "方式是输出工具调用 JSON，由宿主程序执行后把结果以「[工具结果]」回传给你。"
            "可用工具清单："
            + json.dumps(specs, ensure_ascii=False)
            + "。如需调用工具，你的全部输出只能是一个 JSON 对象（不要加任何其他文字、"
              "不要用代码围栏）："
              '{"tool_calls":[{"name":"工具名","arguments":{...}}]}；'
              "对话中已有「[工具结果]」时，直接基于结果输出最终答复文本，"
              "不要重复调用同一工具；已有足够信息时直接输出最终答复文本"
              "（纯文本，不要 JSON）。")
    return "\n\n".join(system_parts), "\n\n".join(parts)


def _parse_qoder_tool_calls(text: str):
    """从模型输出解析工具协议 JSON；失败返回 None（按纯文本降级）。"""
    t = (text or "").strip()
    if t.startswith("```"):
        t = t.strip("`")
        if t.startswith("json"):
            t = t[4:]
        t = t.strip()
    try:
        start, end = t.index("{"), t.rindex("}") + 1
        data = json.loads(t[start:end])
    except Exception:
        return None
    calls = data.get("tool_calls") if isinstance(data, dict) else None
    if not isinstance(calls, list) or not calls:
        return None
    out = []
    for i, c in enumerate(calls):
        if not isinstance(c, dict) or not c.get("name"):
            return None
        args = c.get("arguments") or {}
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except Exception:
                args = {}
        out.append({"id": f"qoder-call-{i}", "type": "function",
                    "function": {"name": c["name"],
                                 "arguments": json.dumps(args, ensure_ascii=False)}})
    return out


def call_qoder_cli(messages: list, tools: list = None, model: str = "",
                   timeout_s: float = 300.0, max_tokens: int = None,
                   run_id: str = None,
                   token: str = "", runner=None) -> dict:
    """官方 CLI 无头调用，禁用自有工具与 MCP，使用 PAT 或显式本机登录。"""
    exe = find_qoder_cli()
    if not exe:
        raise RuntimeError("未检测到 qodercli：请先安装（npm install -g @qoder-ai/qodercli）"
                           "或用 QODER_CLI_PATH 指定路径")
    tok = token or os.environ.get("QODER_PERSONAL_ACCESS_TOKEN", "")
    if not tok and not qoder_local_login_enabled():
        raise RuntimeError("请配置 QODER_PERSONAL_ACCESS_TOKEN，或设置 "
                           "QODER_USE_LOCAL_LOGIN=1 并在本机运行 qodercli login")
    model = (model or os.environ.get("QODER_MODEL", "").strip()
             or os.environ.get("LLM_MODEL", "").strip() or "Ultimate")
    context_window = os.environ.get("QODER_CONTEXT_WINDOW", "").strip() or "1000000"
    reasoning_effort = os.environ.get("QODER_REASONING_EFFORT", "").strip() or "high"
    system_prompt, prompt = _qoder_prompt(messages, tools)
    cmd = [exe, "-p", prompt, "-o", "json", "-m", model,
           "--context-window", context_window, "--reasoning-effort", reasoning_effort,
           "--permission-mode", "dont_ask", "--tools", "",
           "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',
           "--no-session-persistence"]
    if max_tokens is not None:
        cmd += ["--max-output-tokens", str(max_tokens)]
    if system_prompt:
        cmd += ["--system-prompt", system_prompt]
    run = runner or _run_subprocess
    import tempfile
    with tempfile.TemporaryDirectory(prefix="cp-qoder-") as workdir:
        try:
            import inspect as _inspect
            if "run_id" in _inspect.signature(run).parameters:
                proc = run(cmd, timeout_s=timeout_s, env=_qoder_env(tok),
                           cwd=workdir, run_id=run_id)
            else:
                proc = run(cmd, timeout_s=timeout_s, env=_qoder_env(tok), cwd=workdir)
        except QoderCancelledError:
            raise
        except TimeoutError as e:
            raise RuntimeError(f"qodercli 调用超时（>{timeout_s:.0f}s）") from e
        except Exception as e:
            if type(e).__name__ == "TimeoutExpired":
                raise RuntimeError(f"qodercli 调用超时（>{timeout_s:.0f}s）") from e
            raise
    if proc["returncode"] != 0:
        raise RuntimeError(f"qodercli 调用失败（exit {proc['returncode']}）："
                           f"{(proc['stderr'] or proc['stdout'])[:300]}")
    try:
        data = json.loads(proc["stdout"])
    except Exception:
        data = {}
    if data.get("is_error"):
        raise RuntimeError(f"qodercli 返回错误：{str(data.get('result') or data)[:300]}")
    text = data.get("result") or ""
    usage_raw = data.get("usage") or {}
    credits = float(data.get("total_credits") or 0)
    tool_calls, tool_protocol = [], "none"
    if tools:
        parsed = _parse_qoder_tool_calls(text)
        if parsed:
            tool_calls, tool_protocol = parsed, "prompt-json"
        else:
            # 无工具调用 JSON = 模型选择直接答复（工具协议下的正常完成）
            tool_protocol = "prompt-json-text"
    return {"choices": [{"message": {"content": "" if tool_calls else text,
                                     "tool_calls": tool_calls},
                         "finish_reason": "tool_calls" if tool_calls else "stop"}],
            "usage": {"prompt_tokens": int(usage_raw.get("input_tokens") or 0),
                      "completion_tokens": int(usage_raw.get("output_tokens") or 0),
                      "qoder_credits": credits,
                      "tool_protocol": tool_protocol,
                      "qoder_model": model,
                      "qoder_duration_api_ms": int(data.get("duration_api_ms") or 0)}}


# ---- 配置版本计数（管理端改配置递增；运行快照固定版本，方案 §5.3） ----
def _config_version_table(c):
    # DDL 先行 commit：PG 下 CREATE TABLE IF NOT EXISTS 持有目录锁，
    # 若同事务后续再开第二连接重复建表，第二连接等 transactionid 锁
    # 而第一连接等其返回 → 自死锁（15434 实证）。先提交 DDL 释放锁，
    # 并吞掉并发建表的目录竞态（表已存在即可继续）。
    try:
        c.execute("CREATE TABLE IF NOT EXISTS model_config_version("
                  "id INTEGER PRIMARY KEY CHECK(id=1), version INTEGER DEFAULT 1, "
                  "updated_at TEXT)")
        c.commit()
    except Exception:
        try:
            c.rollback()
        except Exception:
            pass


def _config_version_on(c) -> int:
    """在给定连接上读版本（缺行则补行）。调用方负责连接生命周期。"""
    _config_version_table(c)
    row = c.execute("SELECT version FROM model_config_version WHERE id=1").fetchone()
    if not row:
        c.execute("INSERT INTO model_config_version(id, version) VALUES(1, 1)")
        c.commit()
        return 1
    return int(row[0])


def config_version() -> int:
    from .. import db as _db
    return _config_version_on(_db.conn())


def bump_config_version() -> int:
    # 单连接复用：读-改-写全程同一连接，禁止嵌套 config_version()
    # 再开连接（PG 自死锁根因，见 _config_version_table 注）。
    from .. import db as _db
    c = _db.conn()
    v = _config_version_on(c) + 1
    c.execute("UPDATE model_config_version SET version=? WHERE id=1", (v,))
    c.commit()
    return v
