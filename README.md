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
[docs/data-sources.md](docs/data-sources.md) 与数据源页。Shopme 审查记录见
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

v0.1 端点（dashboard/hotspots/brands/support/team/reports）保持兼容。

## 测试

```bash
python -m pytest backend/tests -q   # 102 项：v0.1 38 + v0.2 64
cd frontend && npm run build        # 类型检查 + 构建
```

## 文档

- [数据源覆盖矩阵与验证证据](docs/data-sources.md)
- [Shopme 审查记录](docs/shopme-review.md) · [公开源探针](docs/v02-sources-probe.md) · [国内价格探针](docs/v02-domestic-price-probe.md) · [知识来源探针](docs/v02-knowledge-probe.md)
- [ai-agent-book 十章对照](docs/agent-book-mapping.md)
- [面试讲述稿](docs/interview.md) · [演示脚本](docs/demo-script.md)
- OpenSpec 规格：`openspec/specs/`（规格先行，v0.2 变更 add-v02-real-data-pipeline）

## 路线图（v0.3）

对照《深入理解 AI Agent》十章补齐：Langfuse 全链路观测、四类黄金评估集
与 CI 回归门禁、模型微调闭环（轨迹沉淀 SFT → LoRA 小模型 → 前后评估 →
可选执行器）、自动化（定时热点扫描、评估回归、失败案例自动入集、进化
提案人工批准合并）。用户侧待办：申请 Shopme Key、注册 Sorftime 免费
Account-SK 以解锁真实价格带与跨境数据。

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
