# CommercePilot — 多 Agent 深度分析系统（电商决策）

[![CI](https://github.com/xiyangsuna/commercepilot/actions/workflows/ci.yml/badge.svg)](https://github.com/xiyangsuna/commercepilot/actions/workflows/ci.yml)
[![Deploy Pages](https://github.com/xiyangsuna/commercepilot/actions/workflows/pages.yml/badge.svg)](https://github.com/xiyangsuna/commercepilot/actions/workflows/pages.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

**在线演示**：https://xiyangsuna.github.io/commercepilot/ （静态演示模式，内置完整分析轨迹样本并标注演示；本地连后端可跑真实数据）

这不是一个电商 SaaS 平台，而是一个**多 Agent 分析系统**：你提一个分析问题
（如「宠物智能喂食器现在入场晚不晚」），Agent 团队先产出调查计划、按计划
取证、多专家分析、**Critic 专门质疑**、证据不足自动补查，最后给出带
**置信度、证据链、反方证据与敏感度分析**的结论。推理轨迹全程落库，
前端「分析现场」实时呈现 Agent 如何思考。分析结论继续驱动选品、Listing
与开店可行性的决策链——每一步的产物都是分析结论，人只在审批门拍板。

> **受益人**：中小电商与跨境卖家（入场时机、选品、定价等决策要证据不要拍脑袋）；
> 以及评估多 Agent 编排、上下文与证据工程、审批审计的面试官。
>
> **数据诚实声明**：真实数据带 provenance（来源/平台/链接/抓取时间），演示数据
> 全程 `is_demo=true` + UI 水印，回退演示橙色标注。价格真实样本不足时 Critic
> 会提出数据质量质疑、置信度如实下调——系统不美化结论。详见
> [docs/data-sources.md](docs/data-sources.md)。

![深度分析现场：调查计划与推理轨迹](docs/screenshots/v02-analysis-studio.png)

![推理轨迹与 Critic 质疑](docs/screenshots/v02-analysis-evidence.png)

## 深度分析如何工作

```mermaid
flowchart TB
    Q[分析问题] --> P[Supervisor 调查计划<br/>子问题 / 证据标准 / 停止条件]
    P --> G[Scout 按计划取证<br/>苏宁真实商品 · B站需求 · 热点源 · 知识库]
    G --> T[Trend 趋势分析]
    G --> B[Brand 竞品拆解]
    G --> S[Selector 选品与利润]
    T --> C[Critic 质疑<br/>证据不足 / 口径 / 偏差]
    B --> C
    S --> C
    C -->|证据不足 ≤2轮| RP[重规划补查]
    RP --> G
    C --> R[Reporter 合成<br/>结论 + 置信度 + 证据链 + 反方 + 敏感度]
```

关键设计（面试可讲）：

- **证据先行**：每条断言必须引用证据 ID，护栏校验引用存在性，无证据断言
  降级为「推测」标注且不计入置信度。
- **Critic 是独立质疑者**：五类结构化质疑（证据不足/数据质量/口径不一致/
  幸存者偏差/价格带误读），触发重规划补查，未决质疑进入报告反方证据。
- **置信度是算出来的**：证据量、来源多样性、真实占比、样本达标率、未决
  质疑数加权，禁止 LLM 自报；报告给出构成明细。
- **敏感度分析**：利润对售价/广告费率/退货率区间扫描，盈亏平衡点明示。
- **上下文隔离**：专家间只传结构化结论与证据 ID，不传全量上下文（有测试证明）。
- **轨迹可审计**：plan/tool_call/judgment/critic_challenge/replan/decision
  事件落库，含执行器/模型/耗时/成本字段。

真实运行示例（2026-12-13 实测）：「宠物智能喂食器现在入场晚不晚」→ 39 条
证据（苏宁真实商品 30、B站需求 5、playbook 3、热点 1）、Critic 提出 2 条
高严重度质疑（带价样本 0/20）、置信度 0.719（中）、盈亏平衡价 ¥99.41。

## Agent 团队（10 个）

| Agent | 职责 |
|---|---|
| Supervisor | 调查计划、调度、重规划、汇总、审批门 |
| Scout | 按计划取证：商品/需求/热点/知识库，产出标准化证据 |
| Trend | 趋势速度与佐证、生命周期阶段推断（带依据） |
| Brand | 竞品拆解：价格带分布、集中度、卖点词频、VOC（可得时） |
| Selector | 五维评分逐项解释、利润与敏感度、Go/No-Go |
| Critic | 结构化质疑、补查触发、反方证据 |
| Support | 五类工单分流、政策引用、草稿审批、SLA |
| Listing | 双语标题/卖点/详情策略，夸大与侵权护栏 |
| Launch | 开店可行性：平台对比推荐、SKU/定价/检查表/30 天日历 |
| Reporter | 分析报告与每日简报，结论带证据引用 |

## 架构：LangGraph 外层 + OpenAI Agents SDK 内层

LangGraph 管外层控制流（typed state、SQLite checkpoint、`interrupt()`
人工审批、条件边与重规划回路）；OpenAI Agents SDK 管单个 Agent 的内层
工具循环（Runner、节点内 handoff、guardrails）。两道不同的门：guardrails
是内容安全门（无证据断言、超政策承诺 → 拦截降级），interrupt 是人工
决策门（选品 Go、Listing 定稿、开店计划由人拍板）。确定性逻辑（利润、
评分、置信度、敏感度）永远是纯 Python，LLM 不碰数字。

`AgentExecutor` 双实现：`RuleExecutor`（默认，无 key 完整跑通）与
`OpenAISDKExecutor`（BYOK 启用）。无 key 时分析叙事为模板拼接，但数字、
证据与质疑全部来自规则与真实数据，不伪装 LLM 推理。

## 真实数据（v0.2 实测状态）

| 数据 | 状态 | 说明 |
|---|---|---|
| 苏宁易购搜索 SSR | 真实标题/品牌/链接 | 价格异步加载未取到，price=null 明示，价格带样本不足时 Critic 质疑 |
| B站搜索需求证据 | 真实 | 视频量/播放量（内容热度非销量），限流退避 |
| 公开热点源 ×6 | 真实 | B站热门、HN、微博热搜、V2EX、少数派、掘金，TTL 分层刷新 |
| 知识库 playbook | 27 条种子 | 实抓 24（掘金/V2EX/GitHub 配方/B站/HN/Coursera）+ 策展 3，带引用 |
| Shopme 商品搜索 | 待 Key | 服务端已关闭免 Key（401）；邮件 navi@shopmeagent.com 申请，配 `SHOPME_API_KEY` 后启用 |
| Sorftime MCP | 待 Key | 握手可达、工具目录被鉴权闸门隐藏；免费 Account-SK 配 `SORFTIME_KEY` 后启用跨境数据 |
| 京东/淘宝/1688/拼多多 | 不可用 | 风控/需登录/缺签名，免登录路线不存在，不绕过；1688 供应价走授权导入 |

搜索词会发往 Shopme 服务（启用后），数据出境与口径说明见
[docs/data-sources.md](docs/data-sources.md) 与总览页数据源状态区。Shopme 审查记录见
[docs/shopme-review.md](docs/shopme-review.md)。

![数据源覆盖矩阵](docs/screenshots/v02-sources.png)

## 分析驱动的开店决策链

选品分析 → 货源确认 → 利润复核 → Listing 策略 → 开店可行性 → 30 天运营
日历，三道审批门把关，产物可导出 Markdown 开店包。系统只产出分析与清单，
真实平台注册由用户本人完成（UI 明示）。

![决策链工作台](docs/screenshots/v02-pipeline.png)

![知识库：Agent 的经验记忆](docs/screenshots/v02-knowledge.png)

## 快速启动

后端（Python 3.12）：

```bash
cd backend
pip install -r requirements.txt
uvicorn app.main:app --port 8000
```

前端（Node 20+）：

```bash
cd frontend
npm install
npm run dev   # http://localhost:5173
```

前端探测后端：连上用真实 API，未连上进入演示模式。主包经代码分割从
908.66 kB 降至 273.46 kB（gzip 89.04 kB）。

可选环境变量：`OPENAI_API_KEY` / `DEEPSEEK_API_KEY`（SDK 执行器）、
`SHOPME_API_KEY`、`SORFTIME_KEY`（真实数据源解锁）。

## API 一览（v0.2 新增）

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/analysis/start` | 启动深度分析（计划→取证→质疑→报告） |
| GET | `/api/analysis/{id}` / `/trace` | 分析结果 / 推理轨迹 |
| POST | `/api/analysis/{id}/followup` | 基于证据池追问 |
| POST | `/api/pipeline/start` | 启动决策链 |
| POST | `/api/pipeline/{id}/advance` / `/approve` | 推进 / 审批门决策 |
| GET | `/api/pipeline/{id}/export` | 导出 Markdown 开店包 |
| GET | `/api/knowledge/search` / `/playbooks` | playbook 检索 |
| POST | `/api/knowledge/import` | URL/文本导入抽取 |
| POST | `/api/selection/analyze` | 选品分析（`use_real` 真实数据优先） |
| POST | `/api/sources/refresh` | 公开源按 TTL 真请求刷新 |
| GET | `/api/eval/report` / `/trends` / `/ab` | 评估报告（含门禁与检索指标）/ 趋势 / A/B 对比 |
| POST | `/api/eval/run` / `/release-check` | 运行评估 / 发布门禁检查 |
| GET | `/api/skills` | Skill 注册表（版本化能力包） |
| GET | `/api/analysis/{id}/events` | SSE 轨迹事件流（断线续传） |
| POST | `/api/analysis/async` | 异步分析队列（429 背压） |
| GET | `/api/automation/logs` / `/proposals` | 自动化日志 / 进化提案 |
| POST | `/api/integrations/erp/order-event` | ERP 订单事件 webhook |

v0.1 端点（dashboard/hotspots/brands/support/team/reports）保持兼容。

## 测试

```bash
python -m pytest backend/tests -q   # 204 项：v0.1 38 + v0.2 64 + v0.3 102（含评估门禁）
cd frontend && npm run build        # 类型检查 + 构建
```

## 文档索引（docs/）

| 文档 | 用途 |
|---|---|
| [capability-plan.md](docs/capability-plan.md) | 能力补齐方案：189 JD 频次驱动的 P0/P1/P2 优先级与验收证据 |
| [capability-matrix.md](docs/capability-matrix.md) | 岗位能力矩阵：JD 频次 → 项目证据 → 状态（定稿） |
| [agent-book-mapping.md](docs/agent-book-mapping.md) | ai-agent-book 十章 → 实现位置 → 验证证据 |
| [interview.md](docs/interview.md) | 面试讲述稿（四件套主线+投递策略） |
| [data-sources.md](docs/data-sources.md) | 数据源覆盖矩阵与验证证据 |
| [shopme-review.md](docs/shopme-review.md) | Shopme 包审查与 401 结论 |
| [v02-sources-probe.md](docs/v02-sources-probe.md) | Sorftime+公开源探针 |
| [v02-domestic-price-probe.md](docs/v02-domestic-price-probe.md) | 国内商品价格路线探针 |
| [v02-knowledge-probe.md](docs/v02-knowledge-probe.md) | 知识来源探针与种子说明 |
| [harness-design.md](docs/harness-design.md) | Harness 设计（状态/工具注册/执行器边界） |
| [tool-design-spec.md](docs/tool-design-spec.md) | 工具设计规范（分类/描述质量/健壮性） |
| [observability.md](docs/observability.md) | Langfuse 观测与本地 trace 回放 |
| [ai-assisted-dev-workflow.md](docs/ai-assisted-dev-workflow.md) | AI 辅助开发流程证据（OpenSpec+门禁） |
| [eval/eval-report.md](docs/eval/eval-report.md) | 评估报告：黄金集/多路 Judge/归因/A/B/检索指标 |
| [eval/perf-report.md](docs/eval/perf-report.md) | 压测报告（并发/P50/P95/成本） |
| [eval/finetune-report.md](docs/eval/finetune-report.md) | 微调报告：SFT 数据管线/LoRA 真跑/前后对比/Ollama 执行器 |
| [fde/deploy-manual.md](docs/fde/deploy-manual.md) | 私有化部署手册（含推理服务口径） |
| [fde/fde-delivery-kit.md](docs/fde/fde-delivery-kit.md) | 需求翻译/场景识别/培训/合规工具包 |
| [fde/acceptance-template.md](docs/fde/acceptance-template.md) | 验收口径模板 |
| [fde/one-pager.md](docs/fde/one-pager.md) | 方案一页纸 |
| [fde/demo-script.md](docs/fde/demo-script.md) | 3 分钟演示脚本 |

OpenSpec 规格：`openspec/specs/`（规格先行；v0.2/v0.3 变更已归档）。

## v0.3：评测、健壮性、观测、微调与自动化（实测数字）

按 189 个 Boss JD 频次补齐（[能力补齐方案](docs/capability-plan.md)、
[能力矩阵](docs/capability-matrix.md)）：

- **评测体系**：四类黄金集+对抗集 79/79 命中，Spearman 1.0、违规率 0、
  引用覆盖率 1.0、校准误差 0.108；规则 Judge 与人工 Gold 一致率 0.929
  （κ 0.857），LLM Judge 无 key 缺席明示；Badcase 五分类归因；baseline
  门禁+精准回归+A/B 同口径对比（bootstrap 置信区间）。见
  [docs/eval/eval-report.md](docs/eval/eval-report.md)。
- **RAG 质量**：关键词+TF-IDF 向量多路检索+重排序+Query Rewrite，
  Recall@5 0.9286→1.000（改进前后同口径），平均 Token 成本 487.2/查询。
- **工具健壮性**：超时/退避重试/幂等键/权限域/审计，故障注入五场景全绿；
  结构化输出校验重试；异步队列+背压，压测并发 5 成功率 100%
  （P50 4.14s/P95 7.83s，[docs/eval/perf-report.md](docs/eval/perf-report.md)）。
- **观测**：Langfuse env 门控上报+本地 trace 回放；每次运行五指标
  （成功率/幻觉率近似/延迟/成本/校验失败率）前端可见。
- **Skill 注册表**：4 个电商 Skill 版本化加载，迷你评估 3/3，trace 记录版本。
- **自动化**：热点日报、夜间评估趋势、源健康巡检、失败入集、进化提案
  双门禁，均有真实运行日志。
- **FDE 交付**：docker-compose 私有化、ERP webhook 集成、需求翻译工具包、
  验收/培训模板（[docs/fde/](docs/fde/fde-delivery-kit.md)）。
- **国内连接器**：钉钉/飞书/企业微信/通用 Webhook（加签、卡片审批、回调
  验签全链路）+9 个 MCP 工具；Open-Meteo 天气实测接通，高德/快递100
  needs_key 明示（[docs/connectors/](docs/connectors/README.md)）。
- **微调闭环**：SFT 数据管线（166 候选→156 过质量门）→ LoRA
  Qwen2.5-0.5B CPU 真跑（64 条/30 步，loss 2.71→0.021，adapter 17MB）→
  前后对比：准确率 0.571（基座 0.200、规则基线 0.600）、格式合规
  0→0.80、难子集 0.40 胜规则 0.30 → Ollama 可选执行器+版本回滚
  （本机无 Ollama，mock 实测）。见
  [docs/eval/finetune-report.md](docs/eval/finetune-report.md)。

![总览：顶部导航与卡片网格](docs/screenshots/v03-overview.png)

![评估中心](docs/screenshots/v03-eval.png)

![自动化：任务开关与运行日志](docs/screenshots/v03-automation.png)

## 路线图

- 用户侧待办：申请 Shopme Key、注册 Sorftime 免费 Account-SK 解锁真实
  价格带与跨境数据；Langfuse 真上报待 key；创建钉钉/飞书群机器人填
  webhook 解锁连接器真实连通。
- 向量检索升级：TF-IDF 轻量向量 → embedding 模型向量（接口已留）。
- 客服接真实渠道（连接器层与审批状态机已就绪，待真实租户 webhook）。

## English Summary

CommercePilot is a multi-agent deep-analysis system for e-commerce
decisions — not a SaaS platform. Given an analysis question, a Supervisor
drafts an investigation plan, Scout gathers evidence (real Suning product
listings, Bilibili demand signals, six public hotspot sources, a cited
playbook knowledge base), Trend/Brand/Selector analyze, a Critic agent
challenges weak claims and triggers re-planned evidence rounds, and the
Reporter synthesizes a conclusion with rule-computed confidence, a full
evidence chain, counter-evidence, and profit sensitivity analysis. Every
reasoning step is persisted as an auditable trace. LangGraph owns outer
control flow (checkpoints, human-approval interrupts); the OpenAI Agents
SDK runs inner tool loops with guardrails that reject unsupported claims.
Analysis conclusions drive a store-launch decision chain (selection →
sourcing → profit review → listing strategy → launch feasibility) behind
three human approval gates. Real vs demo data is labeled end-to-end;
Shopme and Sorftime data sources are implemented and key-gated.

## License

MIT
