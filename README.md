# CommercePilot — 企业级多 Agent 电商运营系统（单商家真实闭环）

[![CI](https://github.com/xiyangsuna/commercepilot/actions/workflows/ci.yml/badge.svg)](https://github.com/xiyangsuna/commercepilot/actions/workflows/ci.yml)
[![Deploy Pages](https://github.com/xiyangsuna/commercepilot/actions/workflows/pages.yml/badge.svg)](https://github.com/xiyangsuna/commercepilot/actions/workflows/pages.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

**在线预览**：https://xiyangsuna.github.io/commercepilot/ （运营端）·
https://xiyangsuna.github.io/commercepilot/admin.html （管理后台）——
静态预览无后端时显示真实连接失败状态，不展示假数据；完整功能需本地或
私有化部署后端（见快速启动）。

CommercePilot 是给**单商家自用开店运营**的企业级工具，核心是多 Agent
分析能力，落地为商家每天真实会用的五件闭环：

1. **选品决策**：三家官方联盟 API（淘宝联盟/京东联盟/多多进宝）真实价格与
   销量 → 真实信号五维评分 → 含拿货价/运费/扣点/退货率的利润测算 →
   做/不做结论。**带价样本不足或未录拿货价时拒绝出结论并列明缺失项**，
   不以演示数据凑数。
2. **上架物料**：录入产品参数 → LLM 生成标题/卖点/详情成稿（卖点带证据
   引用）→ 护栏拦截绝对化/功效/竞品词 → 人工编辑导出。无 LLM key 时
   明示「需配置 LLM」，不模板冒充。
3. **客服处理**：真实工单批量导入 → AI 草稿 → 人工批准（可改稿）→
   复制发送确认 → 真实 SLA 统计（首响/解决时长由时间戳派生）。
4. **热点日报**：商家关注类目/关键词过滤的多源热点日报，推送重试与
   状态持久化，一键送入选品或深度分析。
5. **经营复盘**：销售数据导入 → 选品结论事后验证（go 命中率、品类毛利
   排行）→ 客服周报与 LLM 成本台账。

分析内核保持不变：任务理解 → 调查计划 → 取证 → 多专家分析 →
**Critic 质疑** → 结论合成（置信度+证据链+敏感度，证据门槛未过时
只给 insufficient_evidence 并列明缺失），推理轨迹全程落库可回放。

**双端分离**：运营端按正统电商九域组织（今日运营/商品中心/交易中心/
库存履约/客户中心/营销中心/市场洞察/数据分析/Agent 团队中心，渠道
淘宝/拼多多/抖音/京东为横切作用域），供日常运营；管理后台（数据源
与连接器、商家成本、用户角色、审计日志、自动化、评估门禁、健康
备份、LLM 配置、Agent 平台治理）仅管理员可进，后端接口按角色矩阵
强制（运营账号调管理接口返回 403）。

> **受益人**：自己开店的中小商家（决策要证据不要拍脑袋，结论事后可验证）；
> 以及评估多 Agent 编排、证据工程、审批审计与企业级工程能力的面试官。
>
> **数据诚实声明**：真实数据带 provenance（来源/平台/链接/抓取时间）；
> 数据不足时系统拒绝结论并列明缺失，不美化、不回退演示。详见
> [docs/data-sources.md](docs/data-sources.md) 与
> [docs/enterprise-deploy.md](docs/enterprise-deploy.md)。

![运营端：今日行动](docs/screenshots/v13-ops-today.png)

![选品决策：真实信号与拒绝逻辑](docs/screenshots/v13-ops-selection.png)

![客服处理：审批与发送闭环](docs/screenshots/v13-ops-support.png)

![管理后台](docs/screenshots/v13-admin-overview.png)

![深度分析现场](docs/screenshots/v13-ops-chain-running.png)

## 深度分析如何工作（六阶段链条）

```mermaid
flowchart TB
    Q[分析问题] --> U[任务理解<br/>决策类型 / 子问题]
    U --> P[调查计划<br/>证据标准 / 停止条件]
    P --> G[取证<br/>工具调用 → 标准化证据]
    G --> T[多专家分析<br/>Trend / Brand / Selector]
    T --> C[Critic 质疑<br/>证据不足 / 口径 / 偏差]
    C -->|证据不足 ≤2轮| RP[重规划补查]
    RP --> G
    C --> R[结论合成<br/>置信度 + 证据链 + 反方 + 敏感度<br/>门槛未过 → insufficient_evidence]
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
六阶段链条验收真跑（车载收纳）：39 条证据（非演示 38）、8 条专家发现、
4 对质疑-回应、置信度 0.689，带价样本 0 被门槛拦截为
insufficient_evidence 并列明缺失项
（backend/evidence/deep-analysis-chain/summary.md）。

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
| 京东/淘宝/拼多多价格销量 | 待 Key（官方联盟 API） | 三家官方联盟 API 薄客户端+签名测试已落地，个人实名注册配 env 后启用；免登录爬取路线不存在，不绕过 |
| 1688 批发价 | 待执照 | 官方 API 核心接口需企业认证；执照前用商家成本手动录入/CSV 导入 |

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

一条命令统一启动全栈（后端完全就绪前不给前端页面）：

```bash
deploy/start.sh start    # 后端 → 等就绪探针全过 → 探活守护 → Caddy
deploy/start.sh status   # 就绪分项与站点状态
deploy/start.sh stop
```

系统未完全就绪时站点只显示「系统启动中」占位页（友好文案、自动探活），
就绪后自动进入应用。就绪口径（数据库/迁移与默认配置/调度/队列/关键配置
五分项）与部署形态（本地 / systemd 依赖链）见
[docs/enterprise-deploy.md](docs/enterprise-deploy.md) 第 9 节。

本地开发分开启动（后端 Python 3.12 / 前端 Node 20+）：

```bash
cd backend
pip install -r requirements.txt
ADMIN_USERNAME=admin ADMIN_PASSWORD=请改强密码 JWT_SECRET=至少32字符随机串 \
  OWNER_USERNAME=owner OWNER_PASSWORD=所有者强密码 \
  uvicorn app.main:app --port 8000

cd frontend
npm install
npm run dev   # 运营端 http://localhost:5173/ ，管理后台 /admin.html
```

账号：`OWNER_USERNAME/OWNER_PASSWORD` 首次启动幂等创建所有者账号
（role=owner，含用户管理/角色变更权限，不可停用）；开放注册默认开启
（新账号默认 operator，可在管理后台关闭）。生产部署（Caddy 自动 HTTPS、
备份、权限矩阵、PG 迁移路径）见
[docs/enterprise-deploy.md](docs/enterprise-deploy.md)。

关键环境变量（完整清单见 `.env.example`）：

- 账号：`ADMIN_USERNAME` / `ADMIN_PASSWORD` / `JWT_SECRET`（初始管理员）
- 真实价格/销量：`TAOBAO_APP_KEY/SECRET/ADZONE_ID`、`JD_APP_KEY/SECRET`、
  `PDD_CLIENT_ID/SECRET/PID`（三家联盟，个人实名免费注册）
- LLM：`DEEPSEEK_API_KEY`（推荐）或百炼/OpenAI/Ollama，填一组即通；
  无 key 时所有者本人可临时启用 Muse 桥接（`MUSE_BRIDGE=1`，
  仅限本人触发，他人账号被守卫拒绝，见部署文档第 8 节）
- 连接器：钉钉/飞书/企业微信群机器人 webhook（`DINGTALK_WEBHOOK` 等）
- 可选：`REDIS_URL`（Arq 持久化队列）、`SORFTIME_KEY`（跨境）、
  `SHOPME_API_KEY`（补充源）

## 企业级底座（借用成熟开源，不重复造轮子）

| 能力 | 借用 | 说明 |
|---|---|---|
| 真实价格/销量 | 淘宝联盟/京东联盟/多多进宝官方 API | 自研签名薄客户端，空结果作信号 |
| 热点 | RSSHub / TrendRadar（独立服务） | 商家 watchlist 过滤后日报推送 |
| 认证 | fastapi-users（argon2+JWT） | admin/operator 两角色，登出撤销，登录限流 |
| 调度/队列 | APScheduler / Arq+Redis | 任务落库，重启恢复，interrupted 明示 |
| LLM 网关 | LiteLLM 库模式 | 多 provider 路由/fallback/成本台账 |
| 前端设计系统 | shadcn/ui + shadcn-admin 规范 | 双入口构建，表格/表单/状态页标准化 |
| 备份 | SQLite 在线备份 + 恢复脚本 | 每日自动，保留 7 份，恢复演练通过 |
| 审计/日志 | 自研审计表 + JSON 结构化日志 | 登录/审批/导入/越权全记录，request_id 贯穿 |

## API 一览（企业级新增）

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/auth/login` / `/api/auth/me` | 登录（返回角色与可进前端）/ 当前用户 |
| GET/POST/DELETE | `/api/merchant/costs[/{id}]` | 商家成本配置（admin） |
| POST | `/api/merchant/costs/import` | 供应商报价 CSV 导入（admin） |
| POST | `/api/listing/materials[/from-selection]` | 上架物料生成（LLM+护栏） |
| GET/PUT | `/api/listing/materials/{id}` | 物料编辑保存（复检护栏） |
| GET | `/api/listing/materials/{id}/export` | 导出 Markdown/纯文本 |
| GET | `/api/llm/status` / `/api/llm/costs` | LLM 模式明示 / 成本台账 |
| POST | `/api/support/import` | 客服工单批量导入 |
| POST | `/api/support/tickets/{id}/confirm-sent` | 确认发送（真实 SLA 起点） |
| GET | `/api/support/sla` | 真实 SLA 统计 |
| POST | `/api/sales/import` | 销售数据导入（淘宝/拼多多列名映射） |
| GET | `/api/review/report` / `/hit-rate` | 经营复盘 / 选品命中率 |
| GET/POST/DELETE | `/api/watchlist[/{id}]` | 商家关注类目/关键词 |
| GET | `/api/audit/*` / `/api/admin/*` | 审计查询 / 备份与调度（admin） |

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
python -m pytest backend/tests -q   # 1137 项（collect 实测 2026-12-14；含评估门禁、覆盖率门禁、权限矩阵、备份恢复演练）
cd frontend && npm run build        # 类型检查 + 双入口构建
```

## 文档索引（docs/）

| 文档 | 用途 |
|---|---|
| [capability-plan.md](docs/capability-plan.md) | 能力补齐方案：189 JD 频次驱动的 P0/P1/P2 优先级与验收证据 |
| [capability-matrix.md](docs/capability-matrix.md) | 岗位能力矩阵：JD 频次 → 项目证据 → 状态（定稿） |
| [agent-book-mapping.md](docs/agent-book-mapping.md) | ai-agent-book 十章 → 实现位置 → 验证证据 |
| [interview.md](docs/interview.md) | 面试讲述稿（四件套主线+投递策略） |
| [data-sources.md](docs/data-sources.md) | 数据源覆盖矩阵与验证证据 |
| [enterprise-deploy.md](docs/enterprise-deploy.md) | 企业级部署：权限矩阵/备份/反代/PG 迁移路径 |
| [connectors/README.md](docs/connectors/README.md) | 国内连接器（钉钉/飞书/企业微信/Webhook） |
| [shopme-review.md](docs/shopme-review.md) | Shopme 包审查与 401 结论 |
| [v02-sources-probe.md](docs/v02-sources-probe.md) | Sorftime+公开源探针 |
| [v02-domestic-price-probe.md](docs/v02-domestic-price-probe.md) | 国内商品价格路线探针 |
| [v02-knowledge-probe.md](docs/v02-knowledge-probe.md) | 知识来源探针与种子说明 |
| [harness-design.md](docs/harness-design.md) | Harness 设计（状态/工具注册/执行器边界） |
| [tool-design-spec.md](docs/tool-design-spec.md) | 工具设计规范（分类/描述质量/健壮性） |
| [observability.md](docs/observability.md) | Langfuse 观测与本地 trace 回放 |
| [ai-assisted-dev-workflow.md](docs/ai-assisted-dev-workflow.md) | AI 辅助开发流程证据（OpenSpec+门禁） |
| [eval/eval-report.md](docs/eval/eval-report.md) | 评估报告：黄金集/多路 Judge/归因/A/B/检索指标 |
| [eval/llm-judge-baseline.md](docs/eval/llm-judge-baseline.md) | LLM Judge 一致率基线（桥接真跑 26/26，κ 1.0） |
| [eval/rag-ab-report.md](docs/eval/rag-ab-report.md) | RAG 向量路 A/B：TF-IDF vs bge embedding（未达标保留 TF-IDF） |
| [eval/perf-report.md](docs/eval/perf-report.md) | 压测报告（并发/P50/P95/成本） |
| [eval/finetune-report.md](docs/eval/finetune-report.md) | 微调报告：SFT 数据管线/LoRA 真跑/前后对比/Ollama 执行器 |
| [architecture-loop-decision.md](docs/architecture-loop-decision.md) | Agent 运行时架构决策：LangGraph 编排骨架+自主循环核心 |
| [eval/loop-ab-report.md](docs/eval/loop-ab-report.md) | 自主循环 vs 图编排 A/B 报告 |
| [README.md](docs/README.md) | docs 目录索引：全部文档与证据入口 |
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
  （κ 0.857），LLM Judge 桥接真跑基线 26/26、一致率 1.0（κ 1.0，
  [llm-judge-baseline.md](docs/eval/llm-judge-baseline.md)），直连 LLM
  路径配 key 自动启用；对抗集扩至 32 例；Badcase 五分类归因；baseline
  门禁+精准回归+覆盖率门禁 70%（五核心模块 84.92%–100% 达标）+A/B
  同口径对比（bootstrap 置信区间）。见
  [docs/eval/eval-report.md](docs/eval/eval-report.md)。
- **RAG 质量**：关键词+TF-IDF 向量多路检索+重排序+Query Rewrite，
  Recall@5 0.9286→1.000（改进前后同口径），平均 Token 成本 487.2/查询；
  fastembed+bge-small-zh embedding 路 A/B：Recall@5/MRR 与 TF-IDF 持平
  （1.0/0.9643），引用精度 0.200 < 0.2095 未达标，默认保留 TF-IDF
  （[rag-ab-report.md](docs/eval/rag-ab-report.md)）。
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
  Qwen2.5-0.5B CPU 真跑 → 前后对比：v1 准确率 0.571（基座 0.200、
  规则基线 0.600，未超规则，如实记录）；v2（121 条+hard×2 过采样、
  step190 检查点）准确率 **0.9429**、难子集 0.30→0.90、格式合规
  0.9714，显著超规则基线；CPU 推理 16.8s/条，生产需 GPU/量化；
  Ollama 可选执行器+版本回滚（本机无 Ollama，mock 实测）。见
  [docs/eval/finetune-report.md](docs/eval/finetune-report.md) 与
  backend/evidence/deep-finetune/。

![评估门禁（管理端）](docs/screenshots/v10-eval.png)

![数据源与连接器（管理端）](docs/screenshots/v10-admin-sources.png)

## 第二轮深度优化：九域、团队中心与真实感重构（2026-12-13/14）

- **九域重组**：运营端按商家业务生命周期重组为九域（今日运营/商品
  中心/交易中心/库存履约/客户中心/营销中心/市场洞察/数据分析/Agent
  团队中心），渠道（淘宝/拼多多/抖音/京东）横切作用域；骨架域
  （商品档案/订单/库存台账/客户档案/活动）为真实导入/手动录入模块，
  诚实空状态，平台适配器 needs_config。
- **Agent 团队中心**：团队总览/单 Agent 工作台/协作流水线/LangGraph
  协作图/运行回放；各业务域驻场 Agent 卡；Supervisor 今日待办编排
  （来源 Agent+依据，批准后执行）。后台 Agent 平台：MCP 管理（工具
  级启停/试调用）、Skill 注册表、工具目录（真实调用统计）、Prompt
  模板库、工作流、Agent 版本历史。
- **五件闭环深化**：选品敏感度翻转点（退货率>26% go→watch、售价
  下限 ¥162.26）；物料平台标题规则+广告法词库+3 角度+质量评分+预填
  商品表单；客服政策版本化+相似复用+批量审批+SLA 升级；热点命中
  解释+内容选题；复盘利润偏差四因素归因（恒等式校验 0）+结论沉淀。
- **真实感重构**：对照 Medusa/Saleor/Shopify/千牛抖店逐页校正 28 条
  （列表五件套、订单双轴徽章+48h 倒计时、详情时间线、待批准集合
  队列、售后/客服拆分、黑话清场），新增 refactor 测试 71 项。
- **性能**：app-shell 内嵌 bootstrap 首屏 0 请求；二次打开 KPI 可见
  1818ms（约 2 秒，页内时钟，骨架→KPI 235ms）；charts 懒加载；
  运营端零异常外抛（友好文案+ErrorBoundary）。
- **平台与可靠性**：Postgres 迁移实测 26 表 all_match；限流三档、
  健康五探针；登录竞态根治（以 Cookie 实际 token 落会话，消除两次
  write_token 跨秒 exp 不同的间歇 401）；Muse 桥接所有者守卫
  （非所有者账号拒绝，真 key 优先）。
- **默认配置包**：启动幂等播种成本/关注词/政策/自动化默认值，全部
  标注「默认·待确认」，默认成本结论明示并下调置信度。

- **自主循环推理引擎**：LangGraph 收敛为编排骨架（流水线阶段、审批
  interrupt、checkpoint 续跑），自主循环 Agent 为核心推理（规划→工具
  取证→反思→补查→结论；步数预算、成本上限、证据增量检查、Critic
  终审四道缰绳），黄金集 A/B 见 docs/eval/loop-ab-report.md。
- **账号体系**：开放注册（默认 operator、后台可关）+ owner 特殊账号
  （不可停用/降权、全用户管理，且为 Muse 桥接唯一授权账号）；改
  密码、会话管理、登录锁定。
- **全平台接入**：模型经 LiteLLM 预设覆盖 OpenAI（含 Codex）、
  Anthropic（含 Claude Code）、Gemini、Azure、Bedrock、DeepSeek、
  百炼、Kimi、GLM、火山方舟、千帆、混元、MiniMax、阶跃、硅基
  流动、OpenRouter、Groq、Ollama、自定义 OpenAI 兼容端点；协作/
  PM 平台统一 Connector 框架（钉钉/飞书/企业微信/Slack/Discord/
  Telegram/Teams/Teambition/Notion/Jira/Trello 等）；办公能力包
  （文档/表格/PPT/会议纪要/办公问答）。
- **治理后台与任务中心**：用户/组织/安全/模型/数字员工/AI 资产/
  网页发布/终端/用量/统计/审计/开放平台/集成管理；千问式新任务/
  专家套件/技能/连接器/定时任务/IM 频道；统一版本化中心（草稿→
  发布审批、字段级 diff、一键回滚、发布前评测门禁）。
- **前端动态化与统一启动**：SSE 实时推送与交互动态（克制动画+
  prefers-reduced-motion）；后端就绪探针全过才出前端页。
- **发布验证（2026-12-14）**：CI #46 全绿（后端 1132 passed、
  2 skipped，前端构建通过）；覆盖率门禁全仓 84.32%（核心模块
  80–98%，门槛 70%）；完整度矩阵 64 已具备 / 6 部分 / 6 类
  needs_key / 5 不做（docs/completeness-matrix.md）；借用清单见
  docs/borrow-list.md。访问形态：GitHub Pages 为展示版（Mock 数据
  明示标注），全栈版本地部署运行（docs/enterprise-deploy.md）。

逐项证据与 needs_key 清单见
[docs/capability-matrix.md](docs/capability-matrix.md) 第二轮汇总节；
数字核对记录见 backend/evidence/deep2-docs/check-record.md。

## 路线图

- 用户侧注册（解锁真实数据）：淘宝联盟/京东联盟/多多进宝开发者账号
  （真实价格/销量）、DeepSeek API key（真实 LLM 生成与直连 Judge）、
  个体户执照（解锁 1688 官方 API 批发价）、钉钉/飞书群机器人 webhook
  （日报推送与卡片审批）、Sorftime Account-SK（跨境）、Langfuse
  密钥（真上报；本地回放已实测）。
- 已完成（原 P1）：Postgres 迁移实测（26 表 all_match）、
  fastembed+bge 向量路 A/B（未达标保留 TF-IDF）、限流三档与输入
  约束、覆盖率门禁。待续：pgvector 生产切换、Langfuse 自托管真
  上报、Playwright 冒烟进 CI、扩充检索黄金集后复测 embedding。
- 客服渠道适配器：平台开放接口政策允许时接自动发送，现为复制发送
  工作流（渠道适配器接口已留）。

## English Summary

CommercePilot is an enterprise-grade multi-agent operations system for a
single merchant running their own store. The operations app is organized
into nine merchant-lifecycle domains (today's ops, products, orders,
inventory & fulfillment, customers, marketing, market insight, analytics,
and an Agent Team Center), with sales channels (Taobao/Pinduoduo/Douyin/
JD) as a cross-cutting scope. Its six-stage analysis chain (task
understanding → investigation plan → evidence gathering → multi-expert
analysis → Critic challenge → conclusion synthesis) drives five daily
loops: product selection from official alliance APIs (Taobao/JD/
Pinduoduo) with real-signal scoring and profit math on the merchant's own
cost config — refusing conclusions when priced samples or sourcing costs
are missing instead of falling back to demo data; LLM listing-material
generation with evidence-cited selling points, guardrails, and prefill
into the product form; support tickets with AI drafts, human approval,
and real SLA timestamps; a merchant-filtered hotspot daily; and post-hoc
review that validates past selection conclusions against imported sales
data. Measured evidence: 1137 backend tests, golden-set hit rate 79/79,
LLM-Judge baseline agreement 1.0 (26/26, bridge-run), a 32-case
adversarial set, RAG Recall@5 1.0 (bge embedding A/B did not pass the
gate, TF-IDF retained), LoRA fine-tune v2 accuracy 0.9429 vs rule
baseline 0.600, first-screen KPI visible in ~1.8s with zero bootstrap
requests, and a 26-table Postgres migration verified all-match. Two
frontends (operations app + admin console) share one design system, with
backend role enforcement (fastapi-users), APScheduler/Arq persistence,
SQLite backup/restore, audit logging, and a LiteLLM gateway with a cost
ledger. LangGraph owns outer control flow; every reasoning step is
persisted as an auditable trace. Capabilities needing user keys or a
business license are explicitly marked needs_key/needs_license in
[docs/capability-matrix.md](docs/capability-matrix.md).

## License

MIT
