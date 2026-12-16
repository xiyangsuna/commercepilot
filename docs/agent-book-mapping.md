# CommercePilot × 《深入理解 AI Agent》十章技术映射（草稿）

> **实读信息**
> - 实读日期：2026-12-13
> - 目标仓库：[bojieli/ai-agent-book](https://github.com/bojieli/ai-agent-book)（李博杰《深入理解 AI Agent：设计原理与工程实践》）
> - 实读时 main 最新 commit：`2531d2b58129fb6d625ddcb6f924e068b8fcd076`（2026-12-10，feat(providers): add Lunomi provider #1324）
> - 书稿版本：3.0 版（README 明示由 1.4 → 2.0 → 3.0，十章框架；中文正文源码为书仓库内路径 `book/chapter1.md` ~ `book/chapter10.md`（非本仓库文件））
> - 读取方式：GitHub 连接器 `get_file_contents` 逐章实读正文小节标题与关键段落，技术点均以实读为准，非凭记忆。
> - 本文件状态：**v0.4 刷新版（2026-12-15，Agent-first 平台改造后）**。每章「实现位置 / 验证证据」列已按 v0.3 实际文件与测试回填；仍在并行建设中的条目标注「进行中」，协调者收尾（全量测试绿后）应复核一次。
>

> **v0.4 刷新说明（2026-12-15）**：经四组核验（`backend/evidence/agent-mapping-2026-12-15/verification.md`）
> 与 Agent-first 平台改造落地，以下原 🟡 项已闭环：上下文工程接线（组装文本真实进入
> loop_engine/runtime 模型请求、工具结果入口注入净化、统一状态栏、compress_evidence
> 替代硬截断且覆盖率接门禁）、案例记忆接深度链与 LoopEngine（先例证据真实命中）、
> 单运行 SSE 前端接线（持久化事件按 seq 重放、done/重置处理）、工具发现计数口径
> （tool_counts 五口径）与连接器工具模型可见、MCP 健康口径统一、双执行器同集对比
> （Qoder 臂，`backend/evidence/agent-first/baseline-compare.md`）、主门禁显著性标注
> （n+95% CI）、finetune 元数据修正（v2 口径）、持续进化提案批准生效动作与调度
> 饿死修复。执行权限约束、异步事件、SFT 流水线、工具调用内化核验为已闭环。
> 仍待用户密钥：Sorftime 真调用、Langfuse 云端真上报、蒸馏教师模型、多模态感知；
> Ollama 真推理待本机 Ollama 环境（默认模型已对齐 v2）。企业级后口径：LangGraph
> checkpoint 为 PostgresSaver（PG 模式），测试数字以 CI 与本地实跑为准。

> **状态图例**：✅ 已有实现（标注文件）｜🟡 部分实现｜❌ 缺口（标注 v0.3 补齐计划）
>
> **项目现状快照（v0.3 回填时核查，2026-12-13）**：LangGraph 外层编排（StateGraph + SqliteSaver checkpoint + interrupt 审批门）+ OpenAI Agents SDK 内层执行（RuleExecutor 无 key 兜底 / OpenAISDKExecutor 工具循环 / Ollama 微调执行器）；10 Agent（Supervisor + Scout/Trend/Brand/Selector/Support/Reporter/Critic/Listing/Launch）；深度分析图与开店决策链已落地（v0.2）；v0.3 新增：Langfuse env 门控观测（`backend/app/observability.py`）、四类黄金评估集+对抗子集+基线门禁（`backend/eval/`）、运行指标五项（`backend/app/services/metrics.py`）、工具健壮层（`backend/app/tools_robust.py`）、结构化输出校验重试（`backend/app/structured.py`）、异步队列背压（`backend/app/task_queue.py`）、Skill 注册表 4 个 Skill（`backend/app/skills_registry.py`）、SFT 数据管线与 LoRA 真跑（`backend/finetune/`，adapter 已产出并实测，见 docs/eval/finetune-report.md）、自动化调度（`backend/app/automation.py`）、上下文工程与案例记忆（`backend/app/context.py`/`backend/app/cases.py`，已落地）、SSE 事件流（`backend/app/sse.py`）、ERP webhook 集成（`backend/app/integrations/erp_webhook.py`）与 docker-compose 私有化交付。公开热点源 6 个真接入（B站/HN/微博/V2EX/少数派/掘金）+ 36氪/知乎诚实标注 failed；Shopme/Sorftime 仍 needs_key（待用户密钥）。

---

## 第一章 AI Agent 入门

**章标题（实读原文）**：`# AI Agent 入门`（`book/chapter1.md`）
**小节结构**：现代 Agent = LLM + 上下文 + 工具（观测/动作空间、ReAct 循环）→ Harness 工程：模型之外的竞争力（编排模式、护栏与安全性、Harness 五项功能）→ 贯穿全书的设计模式

**技术点清单**

1. 核心公式 **Agent = LLM + 上下文 + 工具**；功能组成（LLM+上下文+工具）与生产实现（Model + Harness）的区分。
2. 观测空间与动作空间：模型与世界的接口定义。
3. ReAct 循环：推理—行动—观测迭代。
4. Harness 工程五项功能：上下文管理、跨会话上下文、工具接口与约束、验证、纠正——"模型之外的竞争力"。
5. 编排模式：工作流（预定义编排）与自主 Agent（动态决策）的选择与混合；从提示工程到 Graph 工程的关注范围扩展。
6. 护栏与安全性：护栏类型 + 人工干预（HITL）。
7. 模型选择方法。
8. 贯穿全书的设计模式：提议者—审核者、渐进式披露、只增不改（Append-only）、边界集+保留集、最小 diff+可回滚。

**项目映射**

| 技术点 | 实现位置 / 验证证据（v0.3） | 状态 |
|---|---|---|
| Agent = LLM+上下文+工具 | LangGraph 外层 `backend/app/agents/graph.py`+`backend/app/agents/analysis_graph.py`+`backend/app/agents/pipeline_graph.py`；Agents SDK 内层 `backend/app/agents/runtime.py` 双执行器；工具注册表 `backend/app/agents/tools_registry.py`；设计文档 `docs/harness-design.md` | ✅ |
| 观测/动作空间 | 观测=`backend/app/sources/registry.py` 15 源分层 A/B/C/MCP；动作=工具集+审批门后动作，边界见 `docs/harness-design.md` §1/§6 与 `docs/tool-design-spec.md` §1 | ✅ |
| ReAct 循环 | SDK 执行器 Runner 工具循环（`backend/app/agents/runtime.py: OpenAISDKExecutor`）；深度分析 critic→replan 补查迭代（`backend/app/agents/analysis_graph.py: route_after_critic`，迭代上限防失控） | ✅ |
| Harness 五项功能 | 对照表见 `docs/harness-design.md` §7：上下文管理 `backend/app/context.py`、跨会话 checkpoint+trace 回放、工具约束 `backend/app/tools_robust.py`、验证 eval 门禁、纠正护栏降级+Critic 补查 | 🟡（上下文/案例记忆组收尾中） |
| 工作流 vs 自主编排 | `route_goal()` 规则路由 + 节点内 SDK 自主工具循环；深度分析计划驱动半自主图 | ✅ |
| 护栏与人工干预 | `backend/app/agents/guardrails.py`（tripwire 降级+`validate_claims` 断言校验）+ LangGraph `interrupt` 审批门（`backend/app/agents/graph.py: approval_node`）；ERP 入站工单同走 pending_approval（`backend/app/integrations/erp_webhook.py`） | ✅ |
| 模型选择 | 双执行器+Ollama 微调执行器（`backend/app/agents/ollama_executor.py`）；选型证据=eval 基线 `backend/eval/baseline.json` 与微调对比 `backend/finetune/eval_compare.json` | 🟡（微调模型对比待 adapter 产出） |
| 设计模式 | 提议者—审核者=Critic（`backend/app/agents/critic.py`）；只增不改=trace_events 追加落库；边界集+保留集=黄金集+对抗子集双测（`backend/eval/`）；最小 diff+可回滚=进化提案双门禁（`backend/app/automation.py`） | ✅ |

**一句话面试讲法**：CommercePilot 按"Model + Harness"落地——LangGraph 管编排与审批、Agents SDK 管工具循环、确定性 Python 管数值，模型只组织语言不编造数字，护栏与人工审批门兜底不可逆动作。

---

## 第二章 上下文工程

**章标题（实读原文）**：`# 上下文工程`（`book/chapter2.md`）
**小节结构**：上下文构成与 API 结构 → KV Cache 友好的上下文设计 → 提示工程 → 动态提示词与 Agent Skills → Agent 状态栏 → 上下文压缩策略

**技术点清单**

1. 上下文构成：系统指令、工具定义、用户请求、历史消息、任务状态；API 四种消息角色与多轮工具调用循环。
2. KV Cache 友好设计：Chat Template、KV Cache 与 Prompt Cache 两层缓存、缓存作为架构约束（稳定前缀、只增不改）。
3. 提示工程：语气风格、结构化提示（层次与内容边界）、流程组织规则、业务规则细化、Few-shot 示例、工具定义设计。
4. 提示注入：上下文安全的核心威胁与防御。
5. Agent Skills：领域能力的可组合单元、Skill 编写方法、在上下文中的位置（元数据常驻、正文按需加载=渐进式披露）。
6. Agent 状态栏：从原始记录到显式状态（计数、进度、待办）注入上下文。
7. 上下文压缩：三目的、分层压缩机制、压缩与 KV Cache 取舍、子 Agent 上下文隔离、压缩设计原则（按任务价值分配篇幅/语义完整/围绕后续问题/验证可执行）。

**项目映射**

| 技术点 | 实现位置 / 验证证据（v0.3） | 状态 |
|---|---|---|
| 上下文构成与 API 循环 | `backend/app/context.py: assemble_context` 分段组装（静态前缀/证据/状态栏）；SDK 执行器多轮工具循环 `backend/app/agents/runtime.py` | 🟡（context.py 收尾中，协调者复核） |
| KV Cache 友好 | `backend/app/context.py` 静态前缀字节稳定注释与实现；trace 填充 tokens/cost（`backend/app/observability.py` + `db.add_trace` 字段） | 🟡 |
| 提示工程 | 专家 instructions + Skill 提示包（`backend/app/skills_registry.py: skill_prompt`，4 个 Skill manifest 于 `backend/skills/`） | ✅ |
| 提示注入防御 | `backend/app/context.py: scan_injection/sanitize_evidence_text` 入上下文前扫描；对抗子集含注入用例（`backend/eval/adversarial.jsonl`，基线 hit_rate 1.0） | 🟡（随 context.py 收尾复核） |
| Agent Skills | Skill 注册表 `backend/app/skills_registry.py`（list/load/迷你评估）；首批 4 个：selection-scoring/competitor-teardown/support-returns/hotspot-interpretation | ✅ |
| 状态栏 | `backend/app/context.py: build_state_bar` 生成显式状态文本注入专家输入 | 🟡 |
| 上下文压缩与子 Agent 隔离 | `backend/app/context.py: compress_evidence`（重要性排序+预算截断）+ `citation_coverage` 验证压缩后引用覆盖；专家间 State 隔离（`backend/app/agents/graph.py: TeamState`） | 🟡（长上下文用例随评估组收尾） |

**一句话面试讲法**：上下文工程上我们先把"数值与证据"做成确定性上下文注入模型，v0.3 再补状态栏、Skills 按需加载与注入防御，让每轮决策的视野可审计。

---

## 第三章 用户记忆和知识库

**章标题（实读原文）**：`# 用户记忆和知识库`（`book/chapter3.md`）
**小节结构**：用户记忆系统（评估三层次、层次结构、四种存储格式、压缩整理、隐私脱敏）→ RAG 基础（分块、稠密/稀疏、混合检索）→ 知识的组织与检索（结构化索引、文件系统范式、更新、智能体化 RAG）

**技术点清单**

1. 用户记忆 vs 知识库的区分：前者围绕特定用户，后者权限内共享。
2. 记忆能力评估三层次框架；记忆层次结构与四种存储格式；可执行代码形态的知识表示。
3. 记忆压缩与整理机制；隐私保护：日志脱敏。
4. RAG 管道：文档分块（Chunking）、稠密嵌入、稀疏表示（TF-IDF→BM25）、混合检索合并重排。
5. 结构化索引（层次与关联）、文件系统范式组织知识。
6. 知识更新：增量更新与定期整理；事实冲突与过期处理。
7. 智能体化 RAG（Agent 控制检索过程）、上下文感知检索、从数据集中提取结构化知识。

**项目映射**

| 技术点 | 实现位置 / 验证证据（v0.3） | 状态 |
|---|---|---|
| 知识库（共享领域知识） | `playbooks` 表 27 条种子（health 实测 playbook_count=27）；摄入与引用 `backend/app/services/knowledge.py`；`backend/tests/test_knowledge.py` | ✅ |
| 用户记忆 | 案例记忆 `backend/app/cases.py`（save_case_from_analysis/find_similar_cases，先例引用） | 🟡（接线与实测命中随书对齐组收尾） |
| RAG 检索管道 | 多路检索+重排序+Query Rewrite 于 `backend/app/services/knowledge.py`；指标函数 `recall_at_k/citation_precision`；黄金检索集 `backend/eval/golden_retrieval.jsonl` | ✅（指标数字以评估报告为准） |
| 分块与结构化索引 | playbook steps_json 结构化分块 + scene/market/keyword 多路索引 | ✅ |
| 知识更新 | 导入路径 origin 分明（curated/imported/fetched）；源健康巡检 `backend/app/automation.py: _source_health` | ✅ |
| 隐私与脱敏 | 数据出境明示（`backend/app/sources/registry.py` data_egress、`docs/fde/deploy-manual.md` §2）；私有化无 key 零出境 | ✅ |
| 智能体化 RAG | 深度分析计划驱动取证 + Critic 质疑触发补查（`backend/app/agents/analysis_graph.py: gather_node/replan_node`） | ✅ |

**一句话面试讲法**：知识库是 Agent 的经验记忆——playbook 带引用沉淀国内外运营手法，分析时按场景检索并作为证据被结论引用，来源真伪与新鲜度全程标注。

---

## 第四章 工具

**章标题（实读原文）**：`# 工具`（`book/chapter4.md`）
**小节结构**：工具的分类（五类）→ 工具设计的通用原则 → 工具生态：MCP 与 Skill Hub → 工具太多怎么办：层次化组织与主动工具发现 → 感知/执行/协作工具

**技术点清单**

1. 五类工具：感知、执行、协作、用户沟通、事件触发（调用方向与用途区分）。
2. ACI（Agent-Computer Interface）：工具围绕 Agent 要完成的任务设计，而非逐个包装 API 端点。
3. 能力表达形式：专用工具 vs 通用执行器+Skill；工具描述（用途/参数/反馈）与参数传递保真性。
4. 工具生态：MCP 协议与 Skill Hub。
5. 工具过多治理：层次化组织、按需加载、模型原生主动工具发现、分页截断。
6. 感知工具设计：多模态感知三路线（原生多模态/提取为文本/工具化分析）。
7. 执行与协作工具设计：权限、约束、委派接口。

**项目映射**

| 技术点 | 实现位置 / 验证证据（v0.3） | 状态 |
|---|---|---|
| 五类工具分类 | 分类表与映射见 `docs/tool-design-spec.md` §1；事件触发类=ERP webhook（`backend/app/integrations/erp_webhook.py`）+自动化调度（`backend/app/automation.py`） | ✅ |
| ACI 任务导向设计 | 5 个任务级工具一份注册表双框架共用（`backend/app/agents/tools_registry.py: LOCAL_TOOLS/build_sdk_tools`） | ✅ |
| 工具描述与参数保真 | 描述质量标准 `docs/tool-design-spec.md` §3；数值保真=执行器回写 data/evidence + `guardrails.validate_claims`；结构化输出校验重试 `backend/app/structured.py: validate_and_repair`（失败率指标 `failure_rate`） | ✅ |
| MCP 生态 | Sorftime MCP 客户端（握手/needs_key，`backend/app/sources/sorftime.py`，`backend/tests/test_sorftime.py`）；MCP 源注册默认关（`backend/app/agents/tools_registry.py: MCP_TOOL_SOURCES`） | 🟡（待用户 Account-SK 启用真调用） |
| 主动工具发现 | 角色工具子集+Skill 按需加载（`backend/app/skills_registry.py`，trace 记录 Skill 版本）；模型原生 tool search 待工具规模>20 再引入（`docs/tool-design-spec.md` §4） | 🟡 |
| 多模态感知 | 取舍记录见 `docs/tool-design-spec.md` §6（工具化多模态分析路线，有 key 时启用） | ❌（明确后置） |
| 执行权限约束 | 工具健壮层 `backend/app/tools_robust.py`（ToolSpec 超时/重试/幂等键/权限域 PermissionDenied/审计 _audit）；故障注入测试随工具组收尾进 CI | 🟡（测试收尾中） |

**一句话面试讲法**：工具层按 ACI 原则做任务级封装、一份注册表双框架共用，MCP 侧把 Sorftime 的握手与鉴权闸门摸透并诚实标注 needs_key，不冒充已接入。

---

## 第五章 Coding Agent 与通用 Agent

**章标题（实读原文）**：`# Coding Agent 与通用 Agent`（`book/chapter5.md`）
**小节结构**：Coding Agent（基础能力、整体流程、Harness 实践、故障恢复、搜索/编辑工具、安全）→ 代码：通用 Agent 的元能力（思考/业务规则/多媒体/系统适配/生成式 UI/自举）

**技术点清单**

1. 核心判断：以 Coding Agent 为执行核心、以文件系统为工作空间；代码生成是"能创造新工具的工具"（元能力）。
2. Coding Agent 整体流程与 Harness 实践：搜索工具、文件编辑工具的设计。
3. 故障与错误恢复：测试反馈驱动的修复循环。
4. 代码作为思考工具、业务规则约束（可执行规则校验）、多媒体生成、系统适配器、生成式 UI。
5. Agent 自举（代码创造代码）与在用户电脑上运行生成代码的安全边界。

**项目映射**

| 技术点 | 实现位置 / 验证证据（v0.3） | 状态 |
|---|---|---|
| 代码作业务规则约束 | 利润/五维评分/热点 velocity/置信度全纯 Python（`backend/app/services/selection.py`、`backend/app/services/hotspots.py`）；`backend/tests/test_profit.py`/`backend/tests/test_selection.py`/`backend/tests/test_hotspots.py` | ✅ |
| 文件系统工作空间 | SQLite 落库（runs/trace/artifacts）+ 上架包导出（`backend/tests/test_pipeline.py`）；私有化数据卷见 `docker-compose.yml` | ✅ |
| Coding Agent 本体 | 本项目非 Coding Agent；以"代码化规则+测试驱动"承接，并以自身开发流程为 AI Coding 证据（`docs/ai-assisted-dev-workflow.md`） | —（明确不做） |
| 故障恢复 | 数据源退避/熔断（`backend/app/sources/shopme.py`）；工具健壮层重试→降级明示（`backend/app/tools_robust.py`）；Ollama 执行器不可达降级规则执行器（`test_finetune.py: test_ollama_executor_degrades_to_rule_when_unreachable`） | ✅ |
| 生成式 UI / 系统适配 | React 结构化渲染（AgentGraph/RadarView 等）+ SSE 实时轨迹（`backend/app/sse.py`）；数据源适配器抽象（`backend/app/sources/domestic_price.py`） | ✅ |
| Agent 自举 | 无自举；进化走第 9 章外部产物更新（提案双门禁） | —（明确不做） |

**一句话面试讲法**：我们把第五章"代码是元能力"落成"代码是规则的载体"——所有数值结论由可测试的 Python 计算产生，Agent 负责取证与叙事，数字永远可复现。

---

## 第六章 交互：观测与动作空间的扩展

**章标题（实读原文）**：`# 交互：观测与动作空间的扩展`（`book/chapter6.md`；注：README 内容速览表写作"观察"，正文标题为"观测"，以正文为准）
**小节结构**：模态与触发时机的扩展 → 异步与事件驱动 → 语音 → Computer Use → 机器人操作

**技术点清单**

1. 模态与触发时机两维度扩展观测/动作空间；底层模型固定时重组接口是高杠杆工程手段。
2. 异步与事件驱动：事件触发工具、用户沟通工具、接入层（多来源一种事件）、事件处理机制、可靠处理异步任务。
3. 虚拟身份与隔离执行环境。
4. 语音交互：级联/端到端全模态/全双工三范式；快慢思考协同。
5. Computer Use：GUI 动作空间、视觉定位（Grounding）、世界模型、移动端接口。
6. 机器人操作：VLA 控制、长程规划、仿真到真实。

**项目映射**

| 技术点 | 实现位置 / 验证证据（v0.3） | 状态 |
|---|---|---|
| 异步与事件驱动 | 异步任务队列+背压 `backend/app/task_queue.py`（AnalysisTaskQueue/QueueFullError，并发上限 env 可配）；自动化调度 `backend/app/automation.py`（热点扫描/夜间评估/源巡检） | 🟡（接线收尾中） |
| 用户沟通工具 | SSE 事件流 `backend/app/sse.py`（format_sse_event/collect_events/Last-Event-ID 断线重连）；前端轨迹时间线；轮询兼容保留 | 🟡（前端接线收尾中） |
| 隔离执行环境 | 工具超时统一治理 `backend/app/tools_robust.py: _run_with_timeout`；数据源串行锁与超时 | ✅ |
| 语音 / Computer Use / 机器人 | 不在本项目场景范围 | —（明确不做） |
| 可靠异步处理 | checkpoint 中断恢复（`backend/app/agents/graph.py: resume_team`）；任务队列状态可查；ERP 入站 event_id 幂等（`test_integrations.py: test_duplicate_event_id_is_idempotent`） | ✅ |

**一句话面试讲法**：第六章我们只取"时序扩展"这一半——把同步分析升级为事件驱动的定时扫描与巡检，语音与 GUI 操作按场景明确不做。

---

## 第七章 Agent 的评估

**章标题（实读原文）**：`# Agent 的评估`（`book/chapter7.md`）
**小节结构**：τ²-bench 任务理解 → 评估指标（Pass@k/Pass^k）→ 评估环境 → 数据集设计 → 自动化评估（LLM-as-Judge、失败归因）→ 评估驱动选型 → 统计显著性 → 可观测性 → 生产级评估基础设施 → 仿真环境

**技术点清单**

1. 评估对象是"模型+Harness 组成的完整 Agent"；对比实验与消融实验融入日常开发。
2. 指标：Pass@k（多次尝试的能力上限）vs Pass^k（业务可靠性）；成功定义须可判定。
3. 评估环境五要素；人机交互型与工具调用型环境。
4. 数据集设计：难度划分、验证器、数据泄漏防范、质量控制、三个来源。
5. 自动化评估：LLM-as-Judge 逐项评分；失败归因（沿轨迹定位首个错误）；端到端回归与轨迹前缀回归；配对比较与排名。
6. 评估驱动选型：质量与成本联合决策；统计显著性。
7. 可观测性与生产级基础设施：消融开关、A/B 测试、双层特性开关、提示词敏感性评估。

**项目映射**

| 技术点 | 实现位置 / 验证证据（v0.3） | 状态 |
|---|---|---|
| 单元/回归测试 | 后端测试集扩至 109+ 项（collect 实测 109 collected，1 个文件随并行组收尾中）；CI 双 job（`.github/workflows/ci.yml`） | 🟡（全量绿待协调者收尾复核） |
| Golden eval 集 | 四类黄金集各 ≥12（hotspot 17/selection 17/support 16/analysis 15）+ 对抗子集 12（`backend/eval/*.jsonl`）；运行器 `backend/app/eval/runner.py`；基线 `backend/eval/baseline.json`（实测生成，hit_rate 0.987/spearman 1.0/violation 0） | ✅ |
| Pass@k / Pass^k | 判定器逐类定义（runner 内）；指标含 hit_rate/spearman/citation_coverage/calibration_error/hallucination_rate_approx（`backend/app/services/metrics.py`） | ✅ |
| LLM-as-Judge | 多路 Judge：规则/Trace/LLM（无 key 明示缺席）+人工 Gold 14 条；基线 gold_agreement：规则 Judge 一致率 0.8571、kappa 0.7143（`backend/eval/baseline.json`） | ✅ |
| 失败归因 | 自动归因分类（model_error/judge_mistake 等分布见 baseline attribution_distribution）；失败回流 `backend/app/automation.py: _failure_intake` | ✅ |
| 可观测性 | Langfuse env 门控上报+本地同 schema 回退 `backend/app/observability.py`（langfuse_enabled/record_event/record_score）；运行指标五项 `services/metrics.py: compute_run_metrics` | ✅（Langfuse 真上报待有 key 环境验证） |
| 对比/消融与选型 | 精准回归（变更模块→子集映射 `backend/app/eval/runner.py` 头部）；双执行器同集对比以 baseline（rule）为锚，SDK 侧待有 key 跑 | 🟡 |
| 统计显著性 | 基线含样本量与 kappa；门禁容差明示（GATE_TOLERANCES）；小样本结论在报告中标注 n | 🟡 |

**一句话面试讲法**：评估上我们从 38 项函数测试升级到 Agent 级 golden 集——判定器、Pass^k、失败归因与 Langfuse 轨迹齐备，改动先过回归门禁再谈效果。

---

## 第八章 模型后训练

**章标题（实读原文）**：`# 模型后训练`（`book/chapter8.md`）
**小节结构**：四阶段全景（预训练/Mid-training/SFT/RL）→ SFT 与数据合成 → 何时选 SFT/RL → RL 算法与环境 → 多轮信用分配 → 奖励设计 → 蒸馏 → 问题案例到后训练

**技术点清单**

1. 四阶段：预训练、Mid-training、SFT、RL 各自解决的问题；先诊断再选训练方式。
2. SFT：从示范学习回答与行动；SFT 数据合成（从示范到可训练轨迹）。
3. SFT vs RL 的泛化差异（有限示范易记模式，RL 在变化条件下泛化更好）；"数据和环境比算法更重要"。
4. RL 算法：on-policy 优先、rollout 到参数更新；RL 环境/仿真、任务分布与评估隔离。
5. 多轮任务信用分配；工具调用在交互中内化。
6. 奖励设计：来源（规则/人类偏好/模型评判）、时机（结果/过程）、信息量（标量/向量/生成式诊断）。
7. 蒸馏提升样本效率（在轨蒸馏/自蒸馏）。

**项目映射**

| 技术点 | 实现位置 / 验证证据（v0.3） | 状态 |
|---|---|---|
| 训练数据来源 | SFT 数据管线 `backend/finetune/build_sft.py`：候选 166→质量门收 156/拒 10（拒因分布见 `backend/finetune/data/data_report.json`）；来源标注 constructed_from_seed（种子构造，非真实用户数据，明示） | ✅ |
| SFT 流水线 | LoRA 训练脚本 `backend/finetune/train_lora.py` + 合并/Modelfile 工具链就绪；adapter 尚未产出（`eval_compare.json: adapter_present=false`） | 🟡（真跑进行中，未跑通不宣称） |
| RL | 不做 RL 训练；以规则奖励（护栏/政策一致性）做数据质量门筛选 | —（明确后置） |
| 评估隔离 | SFT 评估集 sft_eval.jsonl（35 条，含无关键词难子集 20）与训练集分离；黄金集永不入训练 | ✅ |
| 工具调用内化 | SFT 目标为结构化 JSON 输出（category/policy_ids/draft_points）；规则基线实测：准确率 0.6（难子集 0.3/易子集 1.0）、格式合规 1.0（`eval_compare.json: rule_baseline`） | 🟡（微调后内化效果待 adapter 对比） |
| 蒸馏 | 未做；列为后续可行性实验 | ❌ |
| 模型服务与回滚 | Ollama 可选执行器 `backend/app/agents/ollama_executor.py`（版本注册/回滚 register_version/rollback_version）；降级与版本测试 `backend/tests/test_finetune.py` 7 项 | ✅（执行器侧；模型待 adapter） |

**一句话面试讲法**：后训练我们走务实路线——用真实轨迹与审批信号造 SFT 数据，LoRA 微调小模型学"带证据引用地输出结论"，前后 eval 数字说话，不跑通不宣称。

---

## 第九章 Agent 的持续进化

**章标题（实读原文）**：`# Agent 的持续进化`（`book/chapter9.md`）
**小节结构**：从运行轨迹中获得学习信号 → 四种方法（知识/指令/程序/参数）→ 构建可长期运行的持续进化闭环（证据与评价、安全边界、睡眠学习）

**技术点清单**

1. 从经验中学习：记录结果→归因→形成改进→新任务验证；日常反馈无逐步标注，需自判可信度，未经核验的反馈写成规则会传播错误。
2. 四种更新方式：经验沉淀为知识、写成指令（Prompt/Skill）、写成程序（Harness）、写入参数（训练）；各自适用边界（事实入知识库、硬约束入程序、语境原则用 Skill、隐式策略靠训练）。
3. 三层材料沉淀：原始轨迹→单次运行分析→正式经验文档（写清场景/策略/禁止/例外/来源/验证时间）。
4. 经验提炼五步：保存轨迹→单次分析→按任务族聚合正反例→写初稿→未参与提炼的新任务上测试。
5. 闭环安全边界：更新验证、最小 diff、可回滚；睡眠学习（整合、遗忘与能力保鲜）。

**项目映射**

| 技术点 | 实现位置 / 验证证据（v0.3） | 状态 |
|---|---|---|
| 原始轨迹层 | trace_events 事件级落库 + runs 全量 payload（`backend/app/db.py`）；observability 同 schema 上报 | ✅ |
| 单次分析层 | 失败模式挖掘 `backend/app/automation.py: _mine_failure_patterns` + 失败入集 `_failure_intake`（去重打标） | 🟡（接线收尾中） |
| 正式经验层 | playbooks 表（origin 分明）；轨迹提炼经验经进化提案入库路径（`backend/app/automation.py: _evolution_proposals`） | 🟡 |
| 四种更新路由 | 知识（playbook）/指令（Skill 包）/程序（护栏与工具规范）/参数（SFT 管线）四载体齐备；提案统一过 eval+人工双门禁 | 🟡 |
| 验证与安全边界 | 审批门机制复用（interrupt）；评估基线门禁拦截回归（`backend/app/eval/runner.py` + baseline）；版本回滚（`ollama_executor.rollback_version`） | ✅ |
| 睡眠学习/定期整理 | 夜间评估趋势 `_nightly_eval` + 源健康巡检 `_source_health` + 定时热点扫描 `_hotspot_scan`（`backend/app/automation.py`，日志落库、失败可见） | 🟡（真实运行日志待协调者收尾核验） |

**一句话面试讲法**：持续进化我们做成受控闭环——轨迹自动归因、经验按四类路由成提案、过 eval 与人工双门禁才生效，每次进化可回滚。

---

## 第十章 多 Agent 协作

**章标题（实读原文）**：`# 多 Agent 协作`（`book/chapter10.md`）
**小节结构**：上下文经济学 → 从任务依赖到角色与组织 → 交接时传什么 → 多 Agent 协作模式 → 验收、取消与恢复 → 从共同任务到各自目标（A2A、Agent 社会）

**技术点清单**

1. 上下文经济学：多 Agent 何时优于单 Agent（连续性价值 vs 分派/同步/汇总成本）。
2. 从任务依赖划分角色、决策权与层级；招募形态与上下文成本。
3. 交接设计：共享上下文 vs 独立上下文协作；Agent 眼中的文件系统；通信与控制。
4. 协作模式：对等协作（提议者—审核者/辩论/头脑风暴/专家小组）、管理者模式（集中分派、多层级委托）、去中心化模式。
5. 验收、取消与恢复：Loop 工程、并行分支收尾、给验证与修订留预算。
6. 失败模式：并发冲突、错误级联放大、同质趋同、职责争议、循环失控、理解债与认知投降。
7. 跨组织协作 A2A 协议与 Agent 社会。

**项目映射**

| 技术点 | 实现位置 / 验证证据（v0.3） | 状态 |
|---|---|---|
| 管理者模式 | Supervisor 路由 `backend/app/agents/graph.py: route_goal` + Reporter 汇总；深度分析 Supervisor 管计划与补查（`backend/app/agents/analysis_graph.py`） | ✅ |
| 专家小组模式 | 10 Agent：Scout/Trend/Brand/Selector/Support/Reporter/Critic/Listing/Launch+Supervisor（`backend/app/agents/nodes.py`、`backend/app/agents/listing.py`、`backend/app/agents/launch.py`、`backend/app/agents/critic.py`） | ✅ |
| 提议者—审核者 | Critic 结构化质疑 `backend/app/agents/critic.py: critique`（证据不足/口径不一致/幸存者偏差），质疑触发 replan 补查 | ✅ |
| 交接与上下文共享/隔离 | TeamState 只传结论+证据引用；交接契约见 `docs/harness-design.md` §2；Skill 加载在 trace 记录版本 | ✅ |
| 验收与恢复 | interrupt 审批门 + checkpoint 恢复（`resume_team`）；补查迭代上限；任务队列背压 `backend/app/task_queue.py` | ✅ |
| 失败模式治理 | 数值以确定性结果为准切断错误级联；对抗子集覆盖空证据/矛盾证据（`backend/eval/adversarial.jsonl`）；Badcase 归因分布入基线 | ✅ |
| A2A / Agent 社会 | 单系统内多 Agent，不做跨组织协议 | —（明确不做） |

**一句话面试讲法**：多 Agent 我们用管理者模式打底、专家小组分工、Critic 做独立审核者，交接只传结论与证据引用，审批门与迭代上限守住验收与防失控。

---

## v0.3 补齐优先级汇总（回填后状态）

| 优先级 | 事项 | 对应章 | v0.3 状态 |
|---|---|---|---|
| P0 | 四组 golden eval 集 + CI 回归门禁（边界集+保留集） | 7、1 | ✅ 基线已实测生成（`backend/eval/baseline.json`） |
| P0 | Langfuse env-gated 上报 + tokens/cost 填充 | 7、2 | ✅ 本地同 schema 已落地；真上报待有 key 环境验证 |
| P0 | 深度分析图 + Critic 落地验证 | 10、1 | ✅ |
| P1 | SFT 数据导出 → LoRA 真跑通 → 前后 eval → Ollama 可选执行器 | 8、9 | 🟡 数据管线与执行器完成；adapter 真跑进行中 |
| P1 | 持续进化闭环：自动归因、经验提炼、提案双门禁 | 9 | 🟡 代码落地，接线与真实运行日志待收尾核验 |
| P1 | 自动化：定时热点扫描、源健康巡检、夜间整理 | 6、9 | 🟡 同上 |
| P2 | 上下文工程：状态栏、Skills 包、注入防御、混合检索 | 2、3、4 | ✅/🟡 Skill 与混合检索完成；context.py 收尾中 |
| P2 | 双执行器对比选型报告（质量/成本/时延） | 7 | 🟡 rule 基线完成；SDK 侧待有 key 环境 |
| — | FDE 交付：docker-compose 私有化、ERP webhook、验收材料 | 1、4、6 | ✅（Docker 未实测，替代验证见 `docs/fde/deploy-manual.md` §3） |

---

## Codex 工作台 + Freefall 轮口径刷新（2026-12-16）

| 书中主题 | 本轮落地 | 状态 |
|---|---|---|
| 上下文工程（第 2 章） | Thread/Turn 多轮上下文继承（thread_history+成果引用注入计划 scope）；steer 在规划/重规划/步骤边界注入上下文 | ✅ |
| 工具与 MCP（第 4 章） | 工具注册表对外 MCP server（stdio，safety annotations，写调用落审批）；浏览器工具帧证据与 ref 签名校验 | ✅ |
| 多 Agent 协作（第 10 章） | 两级模型分工：规划模型出计划，快速决策模型做工具路由/风险分级/审批分诊（Freefall 模式），决策落事件可审计 | ✅ |
| 评测与门禁（第 7 章） | 真实链路指标入评测门禁：证据引用覆盖率 100%、无证据拦截率 100%、steer 生效延迟、dry-run 零副作用 | ✅ |
| 可靠性与安全 | 协作式取消令牌树、dry-run 全写动作预览、会话级授权（高风险禁用）、证据真实性硬门（抽取源分级、单源不 go） | ✅ |
| 数据获取 | Crawl4AI 公开页抽取层（robots/限流/登录墙拒绝、溯源哈希）；browser-use 模式强化（禁用 stealth/过墙） | 🟡 本机未装包，needs_config |
