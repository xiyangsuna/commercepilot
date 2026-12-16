# 自我更新流水线 · 本轮真跑摘要

生成时间：2026-12-16T08:00:44.724108+00:00
侦察轮次：scout_12753fe4933a（completed）

## 候选清单（真实 GitHub 数据）

| 仓库 | 类别 | ★ | 许可证 | 最近提交 | 总分 | 风险 |
|---|---|---|---|---|---|---|
| langchain-ai/langchain | agent_framework | 150850 | MIT | 2026-12-15 | 100.0 | low |
| adbar/trafilatura | data_sources | 7346 | Apache-2.0 | 2026-12-15 | 98.5 | low |
| kokonut-labs/kokonutui | ui_components | 2491 | MIT | 2026-12-15 | 97.0 | low |
| modelcontextprotocol/python-sdk | tools | 25171 | MIT | 2026-12-15 | 97.0 | low |
| datalayer/jupyter-mcp-server | tools | 1342 | BSD-3-Clause | 2026-12-16 | 97.0 | low |
| tkem/cachetools | tools | 2799 | MIT | 2026-12-01 | 97.0 | low |
| mem0ai/mem0 | memory | 70562 | Apache-2.0 | 2026-12-16 | 95.0 | low |
| promptfoo/promptfoo | eval | 28489 | MIT | 2026-12-16 | 95.0 | low |
| zhayujie/CowAgent | memory | 48358 | MIT | 2026-12-16 | 94.0 | low |
| mukul975/Anthropic-Cybersecurity-Skills | agent_framework | 37631 | Apache-2.0 | 2026-12-10 | 94.0 | low |
| confident-ai/deepeval | eval | 20272 | Apache-2.0 | 2026-12-15 | 92.0 | medium |
| letta-ai/letta | memory | 25745 | Apache-2.0 | 2026-10-18 | 89.0 | low |
| jd/tenacity | tools | 8849 | Apache-2.0 | 2026-12-01 | 86.5 | low |
| hindsightai/hindsight | memory | 73822 | MIT | 2026-12-15 | 82.0 | low |
| bytedance/deer-flow | memory | 86520 | MIT | 2026-12-16 | 82.0 | low |
| evidentlyai/evidently | eval | 8151 | Apache-2.0 | 2026-09-29 | 81.5 | low |
| FoundationAgents/MetaGPT | agent_framework | 71769 | MIT | 2026-01-21 | 81.0 | low |
| langchain-ai/langgraph | agent_framework | 46383 | MIT | 2026-12-15 | 80.0 | low |
| assistant-ui/assistant-ui | ui_components | 13653 | MIT | 2026-12-16 | 80.0 | low |
| raga-ai-hub/RagaAI-Catalyst | eval | 16195 | Apache-2.0 | 2026-02-11 | 79.5 | low |
| tadata-org/fastapi_mcp | tools | 12037 | MIT | 2025-11-24 | 73.5 | low |
| GongRzhe/Office-PowerPoint-MCP-Server | tools | 1862 | MIT | 2025-12-31 | 72.0 | high |
| AstrBotDevs/AstrBot | agent_framework | 48473 | AGPL-3.0 | 2026-12-16 | 69.0 | high |
| unclecode/crawl4ai | data_sources | 89053 | Apache-2.0 | 2026-12-14 | 69.0 | medium |
| volcengine/OpenViking | memory | 43724 | AGPL-3.0 | 2026-12-16 | 69.0 | high |
| lm-sys/RouteLLM | eval | 5780 | Apache-2.0 | 2024-08-10 | 61.5 | medium |
| openai/evals | eval | 19926 | NOASSERTION | 2026-04-14 | 53.5 | medium |

## 提案卡要点

### walidboulanouar/freefall（integrated）
- 解决什么问题：本产品在「工具与协议」的缺口：工具注册表与 MCP 工具面需要标准协议与通用工具库（缓存/重试/限流）支撑，避免每类工具重复造轮子。候选 walidboulanouar/freefall（★10954，MIT，最近提交 2026-12-16）：The #1 open-source alternative to OpenAI Skydive. Talk, it clicks. Voice + screen agent for macOS that works with any model.
- 怎么集成：pattern ，落点 backend/app/self_update/github_client.py 等工具层直接使用
- 沙箱证据：backfill_evidence passed=True 本轮 Freefall 线已集成其模式与 MCP 连接器治理（只读研读、未运行安装脚本），回填闭环记录
- 成本与风险：{'license': 'MIT', 'requires_manual_license_confirm': False, 'maintenance': '最近提交 2026-12-16，open issues 762', 'integration_cost': '中（模式移植+自研适配层）'}
- 替代哪块：进程内手写缓存/重试胶水
- 回滚：集成记录置 rolled_back，停用开关/移除依赖登记; requirements/package.json 移除该包锁定行; 借用清单移除对应条目（保留回滚记录）; 重跑回归子集确认恢复

### assistant-ui/assistant-ui（integrated）
- 解决什么问题：本产品在「UI 组件」的缺口：Agent 工作台需要官方级对话/工具调用/审批卡 UI 模式，成熟组件库可直接提升交互质感与流式体验。候选 assistant-ui/assistant-ui（★13653，MIT，最近提交 2026-12-16）：Typescript/React Library for AI Chat 💬🚀
- 怎么集成：package @assistant-ui/react，落点 frontend/src/components/agent/ 工作台组件原语
- 沙箱证据：backfill_evidence passed=True 本轮工作台线已集成 assistant-ui Tool UI 原语（前端），回填闭环记录；沙箱证据以 npm 元数据核查为准
- 成本与风险：{'license': 'MIT', 'requires_manual_license_confirm': False, 'maintenance': '最近提交 2026-12-16，open issues 23', 'integration_cost': '低（包依赖+薄适配）'}
- 替代哪块：手写对话/工具卡渲染逻辑
- 回滚：集成记录置 rolled_back，停用开关/移除依赖登记; requirements/package.json 移除该包锁定行; 借用清单移除对应条目（保留回滚记录）; 重跑回归子集确认恢复

### tkem/cachetools（integrated）
- 解决什么问题：本产品在「工具与协议」的缺口：工具注册表与 MCP 工具面需要标准协议与通用工具库（缓存/重试/限流）支撑，避免每类工具重复造轮子。候选 tkem/cachetools（★2799，MIT，最近提交 2026-12-01）：Extensible memoizing collections and decorators
- 怎么集成：package cachetools，落点 backend/app/self_update/github_client.py 等工具层直接使用
- 沙箱证据：package_probe passed=True cachetools==8.0.5 隔离安装+功能探针通过：TTLCache set/get/len OK
- 成本与风险：{'license': 'MIT', 'requires_manual_license_confirm': False, 'maintenance': '最近提交 2026-12-01，open issues 1', 'integration_cost': '低（包依赖+薄适配）'}
- 替代哪块：进程内手写缓存/重试胶水
- 回滚：集成记录置 rolled_back，停用开关/移除依赖登记; requirements/package.json 移除该包锁定行; 借用清单移除对应条目（保留回滚记录）; 重跑回归子集确认恢复

### kokonut-labs/kokonutui（pending_approval）
- 解决什么问题：本产品在「UI 组件」的缺口：Agent 工作台需要官方级对话/工具调用/审批卡 UI 模式，成熟组件库可直接提升交互质感与流式体验。候选 kokonut-labs/kokonutui（★2491，MIT，最近提交 2026-12-15）：100+ open-source React components for AI chat and agents. Tailwind CSS, Motion, shadcn/ui. Install with the shadcn CLI or MCP.
- 怎么集成：pattern ，落点 frontend/src/components/agent/ 工作台组件原语
- 沙箱证据：static_probe passed=True 静态核查：许可证文件=有、测试目录=无、安装脚本=无；未执行仓库代码
- 成本与风险：{'license': 'MIT', 'requires_manual_license_confirm': False, 'maintenance': '最近提交 2026-12-15，open issues 2', 'integration_cost': '中（模式移植+自研适配层）'}
- 替代哪块：手写对话/工具卡渲染逻辑
- 回滚：集成记录置 rolled_back，停用开关/移除依赖登记; requirements/package.json 移除该包锁定行; 借用清单移除对应条目（保留回滚记录）; 重跑回归子集确认恢复

### promptfoo/promptfoo（pending_approval）
- 解决什么问题：本产品在「评测体系」的缺口：黄金评测集与回归门禁需要更丰富的断言与红队能力，防止 Agent 能力改动悄悄退化。候选 promptfoo/promptfoo（★28489，MIT，最近提交 2026-12-16）：Test your prompts, agents, and RAGs. Red teaming/pentesting/vulnerability scanning for AI. Compare performance of GPT, Claude, Gemini, DeepSeek, and more. Simple declarative configs with command line and CI/CD integration.  Used by OpenAI and Anthropic.
- 怎么集成：package promptfoo，落点 backend/eval/ 黄金评测体系新增断言/红队套件
- 沙箱证据：npm_probe passed=True npm 包 promptfoo@0.128.0 元数据核查通过（无安装脚本）；未执行包代码，前端集成须走构建回归
- 成本与风险：{'license': 'MIT', 'requires_manual_license_confirm': False, 'maintenance': '最近提交 2026-12-16，open issues 1126', 'integration_cost': '低（包依赖+薄适配）'}
- 替代哪块：部分手写断言逻辑
- 回滚：集成记录置 rolled_back，停用开关/移除依赖登记; requirements/package.json 移除该包锁定行; 借用清单移除对应条目（保留回滚记录）; 重跑回归子集确认恢复

### mem0ai/mem0（pending_approval）
- 解决什么问题：本产品在「记忆系统」的缺口：商家长期记忆（类目/成本/偏好/否决）需要成熟的提取-更新-召回模式，支撑跨会话连续运营。候选 mem0ai/mem0（★70562，Apache-2.0，最近提交 2026-12-16）：The Memory Layer for AI Agents - Drop-in memory infrastructure for AI agents and apps. Context that persists. Built for production.
- 怎么集成：package mem0ai，落点 backend/app/agent_memory.py 借提取-更新-召回模式（薄适配）
- 沙箱证据：package_probe passed=True mem0ai==2.2.1 隔离安装+功能探针通过：mem0 import OK
- 成本与风险：{'license': 'Apache-2.0', 'requires_manual_license_confirm': False, 'maintenance': '最近提交 2026-12-16，open issues 1194', 'integration_cost': '低（包依赖+薄适配）'}
- 替代哪块：记忆写入决策的启发式规则（模式层）
- 回滚：集成记录置 rolled_back，停用开关/移除依赖登记; requirements/package.json 移除该包锁定行; 借用清单移除对应条目（保留回滚记录）; 重跑回归子集确认恢复

### adbar/trafilatura（pending_approval）
- 解决什么问题：本产品在「数据源」的缺口：选品与比价依赖真实公开数据，结构化抽取与公开接口聚合的质量直接决定结论可信度。候选 adbar/trafilatura（★7346，Apache-2.0，最近提交 2026-12-15）：Python & Command-line tool to gather text and metadata on the Web: Crawling, scraping, extraction, output as CSV, JSON, HTML, MD, TXT, XML
- 怎么集成：pattern ，落点 backend/app/sources/ 数据源注册表新增抽取源（惰性导入）
- 沙箱证据：static_probe passed=True 静态核查：许可证文件=有、测试目录=有、安装脚本=无；未执行仓库代码
- 成本与风险：{'license': 'Apache-2.0', 'requires_manual_license_confirm': False, 'maintenance': '最近提交 2026-12-15，open issues 48', 'integration_cost': '中（模式移植+自研适配层）'}
- 替代哪块：手写网页解析逻辑
- 回滚：集成记录置 rolled_back，停用开关/移除依赖登记; requirements/package.json 移除该包锁定行; 借用清单移除对应条目（保留回滚记录）; 重跑回归子集确认恢复

### modelcontextprotocol/python-sdk（pending_approval）
- 解决什么问题：本产品在「工具与协议」的缺口：工具注册表与 MCP 工具面需要标准协议与通用工具库（缓存/重试/限流）支撑，避免每类工具重复造轮子。候选 modelcontextprotocol/python-sdk（★25171，MIT，最近提交 2026-12-15）：The official Python SDK for Model Context Protocol servers and clients
- 怎么集成：package mcp，落点 backend/app/self_update/github_client.py 等工具层直接使用
- 沙箱证据：package_probe passed=True mcp==2.3.0 隔离安装+功能探针通过：mcp import OK
- 成本与风险：{'license': 'MIT', 'requires_manual_license_confirm': False, 'maintenance': '最近提交 2026-12-15，open issues 186', 'integration_cost': '低（包依赖+薄适配）'}
- 替代哪块：进程内手写缓存/重试胶水
- 回滚：集成记录置 rolled_back，停用开关/移除依赖登记; requirements/package.json 移除该包锁定行; 借用清单移除对应条目（保留回滚记录）; 重跑回归子集确认恢复

### langchain-ai/langchain（pending_approval）
- 解决什么问题：本产品在「Agent 框架」的缺口：自主循环调度与多专家协作仍在演进，成熟编排框架的检查点/人机中断/子图模式可降低自研调度成本。候选 langchain-ai/langchain（★150850，MIT，最近提交 2026-12-15）：The agent engineering platform.
- 怎么集成：pattern ，落点 backend/app/agents/ 编排层薄适配，不替换既有 LoopEngine 缰绳
- 沙箱证据：static_probe passed=True 静态核查：许可证文件=有、测试目录=无、安装脚本=无；未执行仓库代码
- 成本与风险：{'license': 'MIT', 'requires_manual_license_confirm': False, 'maintenance': '最近提交 2026-12-15，open issues 846', 'integration_cost': '中（模式移植+自研适配层）'}
- 替代哪块：部分自研调度胶水（检查点/中断模式借鉴）
- 回滚：集成记录置 rolled_back，停用开关/移除依赖登记; requirements/package.json 移除该包锁定行; 借用清单移除对应条目（保留回滚记录）; 重跑回归子集确认恢复

## 集成记录（闭环）

- walidboulanouar/freefall · integrated · pattern  · 回归 passed=True · backfill
- assistant-ui/assistant-ui · integrated · package  · 回归 passed=True · backfill
- tkem/cachetools · integrated · package 8.0.5 · 回归 passed=True · pipeline