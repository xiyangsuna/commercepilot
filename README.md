# CommercePilot — 多智能体电商运营分析产品（单商家真实闭环）

[![CI](https://github.com/xiyangsuna/commercepilot/actions/workflows/ci.yml/badge.svg)](https://github.com/xiyangsuna/commercepilot/actions/workflows/ci.yml)
[![Deploy Pages](https://github.com/xiyangsuna/commercepilot/actions/workflows/pages.yml/badge.svg)](https://github.com/xiyangsuna/commercepilot/actions/workflows/pages.yml)
[![Coverage](https://img.shields.io/badge/coverage-gate%20passed-brightgreen)](docs/eval/eval-report.md)
[![Tests](https://img.shields.io/badge/tests-2%2C048%20passed-blue)](backend/tests)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](backend)
[![React](https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=black)](frontend)

**在线展示**：[运营端](https://xiyangsuna.github.io/commercepilot/) ·
[管理后台](https://xiyangsuna.github.io/commercepilot/admin.html)（GitHub
Pages 展示版，连接真实后端运行）　|　**仓库**：https://github.com/xiyangsuna/commercepilot

CommercePilot 是给**单商家自用开店运营**的多智能体分析产品：一个由
10 个 Agent 组成的团队，围绕商家每天真实会用的五件闭环工作——
选品决策、上架物料、客服处理、热点日报、经营复盘。分析结论必须带
证据链与置信度，数据不足时系统**拒绝出结论并列明缺失项**，不以
模拟数据凑数。

> **受益人**：自己开店的中小商家（决策要证据不要拍脑袋，结论事后可验证）；
> 以及评估多 Agent 编排、证据工程、审批审计与企业级工程能力的面试官。
>
> **数据诚实声明**：真实数据带 provenance（来源/平台/链接/抓取时间）；
> 数据不足时拒绝结论并列明缺失，不美化、不回退演示。详见
> [docs/data-sources.md](docs/data-sources.md) 与
> [docs/enterprise-deploy.md](docs/enterprise-deploy.md)。
> 无真实 key 时的 Muse 桥接源头（OpenAI 兼容本地源头）见
> [docs/muse-bridge-source.md](docs/muse-bridge-source.md)。

## 核心亮点

- **Codex 内核 P1 已验收（2026-12-22）**：Codex app-server 原样做内核
  （不 fork、不改源码，pin 0.179.0），自研只写薄桥接层（进程池/事件
  映射/审批桥/宿主心跳）+ 官方 MCP 工具层按域挂靠，Qoder CLI 模型经
  `delegate_qoder` 挂靠执行；**默认引擎 `codex`，旧 `model_loop`
  （Harness 轮）保留为回退开关**。验收口径：24 任务复跑 24/24 verified、
  证据不足拒绝 = 0；CI #134 全量 2,048 passed / 18 skipped /
  0 failed、覆盖率门禁通过（coverage-gate #48；E4+M3 轮本地真实 PG 2,026/16/0；E3+M2 轮 CI #121 为 1,996/18/0、81.56%，E1+M1 轮 CI #117 为 1,970/18/0、81.57%，P1 轮 CI #113 为 1,946/18/0、81.61%，历史口径）。方案与验收门见
  [docs/codex-kernel-p1-plan.md](docs/codex-kernel-p1-plan.md)，研究定版见
  [docs/research-codex-kernel-2026-12-21.md](docs/research-codex-kernel-2026-12-21.md)，
  截图 `docs/screenshots/v26-codex-workbench/`。P1e（2026-12-22）旧业务
  模块全部集成进新工作台（侧栏模块导航+会话双区，20 模块逐项点通，
  角标同源），**旧工作台页面已下线**，回退只走引擎开关；方案见
  [docs/codex-workbench-p1e-integration-plan.md](docs/codex-workbench-p1e-integration-plan.md)，
  截图 `docs/screenshots/v27-p1e-integration/`。

- **性能丝滑批（2026-12-24）**：简单寒暄快路径（纯寒暄/致谢/告别
  整句全匹配 ≤20 字路由直答，零 credits；寒暄+任务不命中仍走完整
  委托取证，不绕审批与证据门）+ plan 阶段委托预热（冷连接与审批
  等待重叠，`CP_DELEGATE_PREWARM=0` 可关）+ 审批回执先行
  （`approval_decided`「已批准 · 正在继续执行」目标 1s 内可见）+
  running 心跳 2s（审批等待保活 5s）+ 量测
  `approval_to_first_progress_s`/budgets/budget_pass（首内容 ≤2s、
  最大静默 ≤6s）。性能基线：核心读 P95 10–121ms、首内容 ≤2s、
  最大静默 4.0–5.5s，见
  [docs/perf-baseline-2026-12-24.md](docs/perf-baseline-2026-12-24.md)
  §七/§八。真实店铺闭环系统侧已就绪（草稿登记→逐项审批→人工发布
  登记→D+7/D+14 回填，dashboard 给 `next_actions` 下一步清单），
  **真实样本仍为零、观察窗未起算**，不冒充已验证收益。

- **Agent 测评观测接 Codex 默认路径（E1，2026-12-22 已实施）**：
  每一次 Codex 运行都可回放、可打分、可归因——终态 run 事件消费为本地
  trace span 树 + scores + 五指标（成功率/幻觉率近似/延迟 P50·P95/
  结构化校验失败率/单次成本）双写，`agent_evidence.data_time` 新鲜度
  列与 `v_run_cost` 成本统一视图补齐，观测失败隔离不阻塞主链路；
  Langfuse 有 key 终态上报、无 key 本地落盘并诚实标注未连通。
  试用栈已有 run 离线回放（零 credits）实测：观测覆盖率 **90/90 =
  100%**、证据 `data_time` 6535/6535 = 100%、credits/verified 3.9059；
  管理后台观测面板（`GET /api/observability/panel`，admin-only）可见。
  证据 `backend/evidence/e1-codex-observability/`，设计与实施记录见
  [docs/design-eval-observability-and-memory-2026-12-22.md](docs/design-eval-observability-and-memory-2026-12-22.md)。
- **Agent 个人记忆接 Codex 默认路径（M1，2026-12-22 已实施）**：
  决策记忆闭环第一期——商家记忆召回注入（core 常驻+场景相关、每条带
  出处、明示为上下文非证据）、thread 连续性（resume 优先+摘要与近
  2 轮注入）、终结沉淀（verified 结论/驳回/编辑信号落库带
  `source_run_id` 与置信度，auto 审批不沉淀偏好）；向量召回真启用
  （fastembed bge-small-zh-v1.5 + pgvector 余弦融合关键词，语义查询
  实测首位命中否决记忆 score 0.6809）。真实三例（选品/客服/复盘）
  每例注入 13 条、沉淀落库，选品结论显式使用记忆进价并标注待确认；
  credits 全程 33.237（含缺陷复验，如实记录）。证据
  `backend/evidence/codex-memory-m1/`。E1+M1 轮全量测试 CI 实测（历史口径）：CI #117（提交 d9cc901）1,970 passed / 18 skipped / 0 failed、覆盖率 81.57%（coverage-gate #40，63,669 行，核心模块 70% 门禁全 PASS）、Pages #45 已绿；本地真实 PG 并列口径 1,972 passed / 16 skipped / 0 failed。
- **Codex 式工作台 + Freefall 集成（2026-12-16）**：工作台重做为
  Codex 式两栏（线程边栏+对话流，成果抽屉），基于 assistant-ui 原语；
  Thread/Turn 多轮续跑、运行中 steer 插话（实测生效 206ms）、协作式
  取消、真流式输出、会话级授权；回答全程真实可见（计划理由→工具
  证据→反思→补查→Critic→结论引用，证据引用覆盖率 100%、无证据
  拦截率 100%）。集成 Freefall（MIT）两级模型分工、dry-run 全写
  动作预览、浏览器帧证据循环与 MCP 对外暴露（写调用落审批）；
  Crawl4AI 公开页抽取源带真实性硬门。映射表与决策见
  `docs/codex-workbench-freefall.md`、`docs/borrow-list.md`。
- **Agent-first 统一运行平台（2026-12-15）**：运营端默认首页即 Agent
  工作台——一句话交代经营目标，系统异步受理后在三栏运行现场（计划/
  实时执行/证据与结果）透明推进。统一 Task/Run 协议（四类状态分离、
  持久化事件按 seq 重放、Outbox 派发、租约 fencing）、Supervisor
  计划校验（DAG/授权交集/受权资源）、暂停/取消/恢复与 checkpoint、
  审批绑定产物版本与资源版本、工具幂等原子占位与 unknown 语义、
  专家真实委派（child run + 实际协作图）。双闭环：经营异常巡检→
  人工确认→站内工单回执；选品研究→证据补查→物料草稿→审批交付。
  管理端同步治理：配置生效版本与运行引用、工具治理、发布门禁指标
  （成功率/事件完整性/credits）、审计按 run_id 追溯。方案与实施
  记录见 [docs/agent-first-platform-technical-proposal.md](docs/agent-first-platform-technical-proposal.md)，
  验收证据见 `backend/evidence/agent-first/`，截图见
  `docs/screenshots/v17-agent-first/`。
- **自主循环 Agent 引擎**：LangGraph 收敛为编排骨架（流水线阶段、审批
  interrupt、checkpoint 续跑、状态持久化），核心推理是自主循环 Agent——
  规划 → 工具取证 → 反思 → 补查 → 结论，四道缰绳（步数预算、成本
  上限、证据增量检查、Critic 终审门禁）；无 key 时 RuleExecutor 诚实
  标注，不伪装 LLM 推理。架构决策见
  [docs/architecture-loop-decision.md](docs/architecture-loop-decision.md)，
  黄金集 A/B 见 [docs/eval/loop-ab-report.md](docs/eval/loop-ab-report.md)。
- **证据先行的深度分析**：任务理解 → 调查计划 → 取证 → 多专家分析 →
  **Critic 质疑** → 结论合成（置信度+证据链+敏感度）；每条断言必须
  引用证据 ID，证据门槛未过时只给 `insufficient_evidence` 并列明
  缺失；置信度由证据量、来源多样性、真实占比、样本达标率、未决质疑
  数加权算出，禁止 LLM 自报。
- **Codex 式工作台（运营端主界面）**：边栏+对话两栏布局，把事情
  交给 Agent 一步步真实执行——计划→工具取证→反思→补查→Critic→
  带引用结论全程可见，支持运行中 steer 插话、成果抽屉、会话级
  授权；五大闭环以能力卡+chip 聚合进主界面，九域业务数据
  （今日运营/商品/交易/库存/客户/营销/市场/数据）降为二级页，
  每个业务域保留驻场 Agent 卡。
- **五大日常闭环**：选品（真实价格→五维评分→利润测算→做/不做）、
  上架物料（LLM 成稿+护栏+人工编辑导出）、客服（AI 草稿→人工批准→
  发送确认→真实 SLA）、热点日报（商家关注过滤+推送重试）、经营复盘
  （选品结论事后验证+命中率）。
- **双端分离与治理后台**：运营端供日常运营，管理后台仅管理员可进
  （后端角色矩阵强制，运营账号调管理接口返回 403）；治理后台覆盖
  用户/组织/安全/模型/数字员工/AI 资产/网页发布/终端/用量/统计/
  审计/开放平台/集成管理，另有统一版本化中心（草稿→发布审批、
  字段级 diff、一键回滚、发布前评测门禁）。
- **完整度矩阵 64 / 6 / 6 / 5**：对照 Medusa/Saleor/Shopify、千牛
  抖店惯例与 Agent 平台参照系逐项核对——77 项已具备、6 项部分、
  6 类 needs_key（接入点一键可通）、5 项明确不做（写明理由），见
  [docs/completeness-matrix.md](docs/completeness-matrix.md)。
- **借用成熟项目，不重复造轮子**：模型网关 LiteLLM、通知
  slack_sdk/wechatpy/pywa/discord-webhook、调度 APScheduler/Arq、
  办公 python-docx/reportlab/python-pptx/openpyxl、前端
  shadcn/ui + framer-motion + dnd-kit 等，逐项许可证与集成方式见
  [docs/borrow-list.md](docs/borrow-list.md)。
- **开发难点全记录**：从真实数据脏数据、Agent 链路、性能攻坚到
  PG 迁移与 CI 根治的全部问题（现象 → 根因 → 解法 → 验证证据 →
  沉淀规则），见
  [docs/dev-challenges-and-solutions.md](docs/dev-challenges-and-solutions.md)。
- **全平台接入**：模型预设覆盖 27 家（OpenAI 含 Codex、
  Anthropic 含 Claude Code、Gemini、Azure、Bedrock、DeepSeek、
  百炼、Kimi、GLM、火山方舟、千帆、混元、MiniMax、阶跃、硅基
  流动、OpenRouter、Groq、Ollama、自定义 OpenAI 兼容端点，
  以及 Qoder CLI 官方无头模式——PAT 鉴权、credits 计费，
  见 [docs/model-providers.md](docs/model-providers.md)）；
  协作/PM 平台统一 Connector 框架（钉钉/飞书/企业微信/Slack/
  Discord/Telegram/Teams/Teambition/Notion/Jira/Trello 等）。

## 界面一览

<table>
  <tr>
    <td width="50%"><img src="docs/screenshots/v20-agent-ux/01-running-desktop.png" alt="Agent 工作台运行中"><br><b>Agent 工作台（v20 体验重做）</b>：Codex 式状态行+计划原地推进+工具卡人话摘要，等待永远有可见状态文案</td>
    <td width="50%"><img src="docs/screenshots/v20-agent-ux/02-question-desktop.png" alt="澄清问题卡"><br><b>澄清问题卡</b>：选项+推荐标记+Other 自由输入；不答按推荐值自动填充继续并明示假设，事后可改</td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/screenshots/v20-agent-ux/03-completion-desktop.png" alt="完成回执"><br><b>完成回执</b>：结论+置信度+证据引用+执行账本+「本次你只需点 N 次」负担明示</td>
    <td width="50%"><img src="docs/screenshots/v20-agent-ux/08-gap-action-desktop.png" alt="证据缺口行动卡"><br><b>证据缺口行动卡</b>：证据不足先查因自动修复（扩查/换源/成本填充明示），真缺给有界结论+行动卡，不死胡同拒绝</td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/screenshots/v19-declutter-workbench/admin-threads.png" alt="管理端线程治理"><br><b>管理端治理</b>：线程审计、steer 记录、会话授权查看/撤销（admin-only）</td>
    <td width="50%"><img src="docs/screenshots/v19-declutter-workbench/admin-gate-metrics.png" alt="门禁指标"><br><b>评测门禁</b>：证据引用覆盖率、无证据拦截率、steer 延迟等真实性指标</td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/screenshots/v13-ops-selection.png" alt="选品决策"><br><b>选品决策</b>：真实信号五维评分与利润测算，带价样本不足时拒绝结论</td>
    <td width="50%"><img src="docs/screenshots/v19-declutter-workbench/08-mobile-chat.png" alt="移动端"><br><b>移动端</b>：抽屉式边栏与对话流，审批与成果同等可用</td>
  </tr>
</table>

更多截图：`docs/screenshots/v20-agent-ux/`（问题卡 Other/自动填充横幅/证据修复中/记忆面板/移动端）、`docs/screenshots/v19-declutter-workbench/`（含管理端两级模型、Crawl4AI 治理、MCP 暴露、浏览器工具治理）、`docs/screenshots/v17-agent-first/`（Agent-first 运行现场）、`docs/screenshots/v13/`（九域运营全套）。

## 系统架构

```mermaid
flowchart TB
    subgraph FE["前端双入口（Vite + React 19 + TypeScript + shadcn/ui + assistant-ui）"]
        OPS["运营端 · Codex 式工作台<br/>边栏+对话 · 五大闭环能力卡 · 成果抽屉<br/>九域业务数据（二级页）"]
        ADM["管理后台 · 治理控制台<br/>线程审计 · 授权治理 · 两级模型 · 门禁指标"]
    end
    subgraph BE["FastAPI 后端（Python 3.12）"]
        API["API 层<br/>角色矩阵鉴权 · 限流 · 审计"]
        subgraph RT["Agent 运行时（Thread / Turn）"]
            TT["Thread/Turn 主线<br/>多轮续跑 · Steer 插话 · 协作式取消<br/>真流式事件（保序可补发）"]
            DEC["两级模型（Freefall 模式）<br/>规划模型出计划 · 快速模型做路由/风险分级/审批分诊"]
            LOOP["Codex 内核引擎（默认 engine=codex）<br/>app-server 原样内核 · MCP 按域工具 · delegate 挂靠<br/>证据硬门/Critic/预算缰绳在宿主层<br/>旧 model_loop 保留为回退开关<br/>寒暄快路径 · 委托预热 · 审批回执 · 2s 心跳"]
            RULE["RuleExecutor<br/>无 key 诚实兜底（明示规则执行）"]
            DRY["dry-run 预览<br/>写动作先预览 · 批准才执行"]
        end
        MCP["MCP 工具注册表<br/>本地工具 + MCP 服务器 + 对外暴露"]
        GW["LiteLLM 模型网关<br/>27 家预设 · 成本台账"]
    end
    subgraph EXT["数据源与连接器"]
        ALI["三家官方联盟 API<br/>淘宝 / 京东 / 多多进宝"]
        PUB["公开源<br/>苏宁 SSR · B站 · 热点 ×6"]
        CRW["Crawl4AI 抽取层<br/>白名单 · robots · 限流 · 证据标注"]
        BRW["浏览器工具（Playwright）<br/>公开页/授权后台 · 截图证据 · 写必审批"]
        CONN["协作/PM 连接器<br/>钉钉 · 飞书 · Slack · Jira …"]
    end
    subgraph DATA["企业级数据面"]
        DB[("PostgreSQL 16 + pgvector<br/>业务数据 · 线程/事件流 · 审计<br/>快拉缓存 · 知识向量")]
        CKPT[("checkpoint 文件<br/>LangGraph 续跑状态")]
    end
    OPS --> API
    ADM --> API
    API --> TT
    TT --> DEC
    DEC --> LOOP
    LOOP --> RULE
    LOOP --> DRY
    LOOP --> MCP
    LOOP --> GW
    MCP --> ALI
    MCP --> PUB
    MCP --> CRW
    MCP --> BRW
    MCP --> CONN
    API -->|"DATABASE_URL 连接池"| DB
    TT --> DB
    LOOP --> DB
```

关键设计（面试可讲）：

- **企业级数据面**：PostgreSQL 16 + pgvector 为主存储，后端经
  `DATABASE_URL` + psycopg_pool 连接池访问，`db.conn()` 接口不变、
  方言在适配层翻译；知识向量落 pgvector 列+索引（无扩展诚实降级），
  数据源快拉结果带时间戳落 PG 缓存表（核心读 P95 ≤200ms 本机口径、
  选品首屏 ≤1s）。SQLite 仅作本地快速开发兜底（`DATABASE_URL`
  未设时）与 LangGraph checkpoint 文件；生产/CI 一律 PG。备份
  pg_dump、SQLite→PG 迁移、连接池与扩容口径见
  [docs/enterprise-deploy.md](docs/enterprise-deploy.md) 第 7 节。
- **默认引擎**：`codex`（Codex 内核 P1 已验收，见核心亮点首条）；
  `model_loop`（Harness 轮模型驱动主循环）保留为回退开关，可切回。
- **两道不同的门**：guardrails 是内容安全门（无证据断言、超政策承诺 →
  拦截降级），LangGraph `interrupt()` 是人工决策门（选品 Go、Listing
  定稿、开店计划由人拍板）。
- **确定性逻辑不碰 LLM**：利润测算、五维评分、置信度、敏感度永远是
  纯 Python，LLM 只做叙事与判断辅助。
- **上下文隔离**：专家间只传结构化结论与证据 ID，不传全量上下文
  （有测试证明）。
- **轨迹可审计**：plan/tool_call/judgment/critic_challenge/replan/
  decision 事件落库，含执行器/模型/耗时/成本字段，可逐步回放。
- **统一启动**：后端就绪探针（数据库/迁移与默认配置/调度/队列/关键
  配置五分项）全过才出前端页，未就绪只显示「系统启动中」占位页。

## 五大日常闭环

1. **选品决策**：三家官方联盟 API（淘宝联盟/京东联盟/多多进宝）真实
   价格与销量 → 真实信号五维评分 → 含拿货价/运费/扣点/退货率的
   利润测算 → 做/不做结论。**带价样本不足或未录拿货价时拒绝出结论
   并列明缺失项**，不以模拟数据凑数；敏感度分析给出翻转点（如
   退货率>26% 时 go→watch、售价下限 ¥162.26）。
2. **上架物料**：录入产品参数 → LLM 生成标题/卖点/详情成稿（卖点带
   证据引用）→ 护栏拦截绝对化/功效/竞品词（广告法词库）→ 平台标题
   规则、3 角度版本与质量评分 → 人工编辑导出、预填商品表单。无 LLM
   key 时明示「需配置 LLM」，不模板冒充。
3. **客服处理**：真实工单批量导入 → AI 草稿（政策版本化引用、相似
   工单复用）→ 人工批准（可改稿、批量审批）→ 复制发送确认 → 真实
   SLA 统计（首响/解决时长由时间戳派生，超时升级）。
4. **热点日报**：商家关注类目/关键词过滤的多源热点日报，命中解释 +
   内容选题建议，推送重试与状态持久化，一键送入选品或深度分析。
5. **经营复盘**：销售数据导入 → 选品结论事后验证（go 命中率、品类
   毛利排行、利润偏差四因素归因）→ 客服周报与 LLM 成本台账，结论
   沉淀回知识库。

### Agent 团队（10 个）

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

真实运行示例（2026-12-13 实测）：「宠物智能喂食器现在入场晚不晚」→ 39 条
证据（苏宁真实商品 30、B站需求 5、playbook 3、热点 1）、Critic 提出 2 条
高严重度质疑（带价样本 0/20）、置信度 0.719（中）、盈亏平衡价 ¥99.41。
六阶段链条验收真跑（车载收纳）：39 条证据（真实源 38）、8 条专家发现、
4 对质疑-回应、置信度 0.689，带价样本 0 被门槛拦截为
insufficient_evidence 并列明缺失项
（backend/evidence/deep-analysis-chain/summary.md）。

分析驱动的开店决策链：选品分析 → 货源确认 → 利润复核 → Listing 策略 →
开店可行性 → 30 天运营日历，三道审批门把关，产物可导出 Markdown
开店包。系统只产出分析与清单，真实平台注册由用户本人完成（UI 明示）。

## 快速开始

### 两种访问形态

| 形态 | 地址 | 说明 |
|---|---|---|
| **展示版**（GitHub Pages） | [运营端](https://xiyangsuna.github.io/commercepilot/) · [管理后台](https://xiyangsuna.github.io/commercepilot/admin.html) | 静态托管前端，运行时在「连接设置」填写真实后端地址后连接运行；未连接时为真实空状态+连接指引，无模拟数据、无演示账号 |
| **全栈版**（本地/私有化部署） | 本地启动后访问 | 真实后端+数据库+Agent 运行时，全部闭环真实运行 |

展示版无演示账号：连接真实后端后在运营端自助注册真实账号登录。
真实部署无预置密码，首次启动用环境变量创建管理员/所有者账号（见下）。
后端生产 profile（`CP_PROFILE=production`）演示种子默认关，显式
`CP_SEED_DEMO=1/0` 可覆盖。

### 本地运行（Mac 一键，推荐自用）

在自己 Mac 上跑全栈：单端口 8790 托管前端+API，本地无隧道延迟，
二次启动 10 秒内可打开页面。

```bash
git clone https://github.com/xiyangsuna/commercepilot.git
cd commercepilot
scripts/run-local.sh          # 首次自动装依赖/构建/生成本地配置
# 打开 http://127.0.0.1:8790/ （管理后台 /admin.html）
scripts/run-local.sh stop     # 停止
```

首次运行会引导设置所有者密码并写入 `backend/.env`（不进仓库）；
模型三选一（桥接源头 / DeepSeek·百炼 key / 无 key 规则兜底）、
性能实测数字、Docker 备选路径与常见问题见
[docs/local-run.md](docs/local-run.md)。

数据面默认 SQLite 快速路径（零前置）；切企业级 PostgreSQL 模式
（与生产/CI 同口径，8790 端口不变）：备好 PG（Docker 容器
`pgvector/pgvector:pg16` 或 `brew install postgresql@16` 二选一）、
在 `backend/.env` 写 `DATABASE_URL` 后 `CP_USE_PG=1
scripts/run-local.sh` 启动，脚本会先校验连通性。两种备法与
SQLite 数据迁移见 [docs/local-run.md](docs/local-run.md)
「PostgreSQL 模式」。

### 全栈启动（一条命令，服务器/试用形态）

Docker Compose 全栈（含 PostgreSQL + pgvector，健康检查门禁
postgres → backend → frontend）：

```bash
cp .env.example .env   # 填 ADMIN_PASSWORD / JWT_SECRET / OWNER_PASSWORD / POSTGRES_PASSWORD
docker compose up -d --build
# 前端 http://localhost:4173 ，后端健康 http://localhost:8000/api/health
```

服务器常驻形态（Caddy + 就绪门禁）：

```bash
deploy/start.sh start    # 后端 → 等就绪探针全过 → 探活守护 → Caddy
deploy/start.sh status   # 就绪分项与站点状态
deploy/start.sh stop
```

系统未完全就绪时站点只显示「系统启动中」占位页（友好文案、自动
探活），就绪后自动进入应用。就绪口径与部署形态（本地 / systemd
依赖链）见 [docs/enterprise-deploy.md](docs/enterprise-deploy.md)
第 9 节。

### 本地开发（分开启动）

后端 Python 3.12 / 前端 Node 20+：

```bash
cd backend
python -m venv ../.venv && ../.venv/bin/pip install -r requirements.txt
# 企业级 PG 口径：先起 PG（docker compose up -d postgres 或本地 postgresql@16），
# 导出 DATABASE_URL 走 PostgreSQL；不导出则回退 SQLite 快速开发兜底
DATABASE_URL=postgresql://commercepilot:<强密码>@127.0.0.1:5432/commercepilot \
ADMIN_USERNAME=admin ADMIN_PASSWORD=请改强密码 JWT_SECRET=至少32字符随机串 \
  OWNER_USERNAME=owner OWNER_PASSWORD=所有者强密码 \
  ../.venv/bin/uvicorn app.main:app --port 8000

cd frontend
npm install
npm run dev   # 运营端 http://localhost:5173/ ，管理后台 /admin.html
```

账号：`OWNER_USERNAME/OWNER_PASSWORD` 首次启动幂等创建所有者账号
（role=owner，含用户管理/角色变更权限，不可停用/降权）；开放注册
默认开启（新账号默认 operator，可在管理后台关闭）。生产部署
（Caddy 自动 HTTPS、PostgreSQL 主存储、pg_dump 备份、权限矩阵、
SQLite→PG 迁移与扩容）见
[docs/enterprise-deploy.md](docs/enterprise-deploy.md)。

关键环境变量（完整清单见 `.env.example`）：

- 数据面：`DATABASE_URL`（PostgreSQL 连接串，生产/CI 必设；未设
  回退 SQLite 本地兜底）、`CP_PROFILE`（production/development/test）、
  `POSTGRES_*`（compose PG 服务参数）、`CP_DB_POOL_MIN/MAX`（连接池）
- 账号：`ADMIN_USERNAME` / `ADMIN_PASSWORD` / `JWT_SECRET`（初始管理员）
- 真实价格/销量：`TAOBAO_APP_KEY/SECRET/ADZONE_ID`、`JD_APP_KEY/SECRET`、
  `PDD_CLIENT_ID/SECRET/PID`（三家联盟，个人实名免费注册）
- LLM：`DEEPSEEK_API_KEY`（推荐）或百炼/OpenAI/Ollama，填一组即通；
  无 key 时所有者本人可临时启用 Muse 桥接（`MUSE_BRIDGE=1`，
  仅限本人触发，他人账号被守卫拒绝，见部署文档第 8 节）
- 连接器：钉钉/飞书/企业微信群机器人 webhook（`DINGTALK_WEBHOOK` 等）；Freefall 桌面电脑操作（MCP 协议接入，管理端「Freefall 连接器」配置，见 [docs/connectors/freefall.md](docs/connectors/freefall.md)）
- 可选：`REDIS_URL`（Arq 持久化队列）、`SORFTIME_KEY`（跨境）、
  `SHOPME_API_KEY`（补充源）

默认配置包：启动时幂等播种商家成本/关注词/客服政策/自动化默认值，
全部标注「默认·待确认」，默认成本结论明示并下调置信度——能预配的
都预配好，只在注册/密钥/花钱时需要人介入。

## 数据源（实测状态）

| 数据 | 状态 | 说明 |
|---|---|---|
| 苏宁易购搜索 SSR | 真实标题/品牌/链接 | 价格异步加载未取到，price=null 明示，价格带样本不足时 Critic 质疑 |
| B站搜索需求证据 | 真实 | 视频量/播放量（内容热度非销量），限流退避 |
| 公开热点源 ×6 | 真实 | B站热门、HN、微博热搜、V2EX、少数派、掘金，TTL 分层刷新 |
| 知识库 playbook | 27 条种子 | 实抓 24（掘金/V2EX/GitHub 配方/B站/HN/Coursera）+ 策展 3，带引用 |
| Crawl4AI 公开页抽取 | 真实（公开页） | unclecode/crawl4ai（Apache-2.0）薄适配：公开商品/竞品/榜单页结构化抽取，证据带来源 URL/抓取时间/内容哈希并标「网页抽取·待核验」，尊重 robots 与限流，不绕登录墙 |
| Shopme 商品搜索 | 待 Key | 服务端已关闭免 Key（401）；邮件 navi@shopmeagent.com 申请，配 `SHOPME_API_KEY` 后启用 |
| Sorftime MCP | 待 Key | 握手可达、工具目录被鉴权闸门隐藏；免费 Account-SK 配 `SORFTIME_KEY` 后启用跨境数据 |
| 京东/淘宝/拼多多价格销量 | 待 Key（官方联盟 API） | 三家官方联盟 API 薄客户端+签名测试已落地，个人实名注册配 env 后启用；免登录爬取路线不存在，不绕过 |
| 1688 批发价 | 待执照 | 官方 API 核心接口需企业认证；执照前用商家成本手动录入/CSV 导入 |

接入原则：官方 API > GitHub 成熟开源项目方法 > 自研薄客户端；只用
公开免登录数据，不绕登录墙、不破验证码、不伪造账号。搜索词会发往
Shopme 服务（启用后），数据出境与口径说明见
[docs/data-sources.md](docs/data-sources.md)。Shopme 审查记录见
[docs/shopme-review.md](docs/shopme-review.md)。

## 能力与证据（实测数字）

所有数字来自真实运行与 CI，逐项证据见
[docs/capability-matrix.md](docs/capability-matrix.md) 与
backend/evidence/。

| 指标 | 实测结果 | 证据 |
|---|---|---|
| 后端测试 | CI #134 全量 2,048 passed / 18 skipped / 0 failed、覆盖率门禁通过（coverage-gate #48，性能丝滑批，提交 56934ce；E4+M3 轮本地真实 PG 2,026/16/0）；E3+M2 轮 CI #121 为 1,996/18/0、81.56%，E1+M1 轮 CI #117 为 1,970/18/0、81.57%，P1 轮 CI #113 为 1,946/18/0、81.61%，Harness 轮 CI #101 为 1,803/17/0（历史轮次口径） | backend/evidence/e1-codex-observability/；backend/evidence/codex-memory-m1/ |
| 代码覆盖率 | 覆盖率门禁通过（coverage-gate #48，核心模块全过 ≥70% 门禁） | coverage-gate #48 |
| Agent 运行平台 | 任务受理 p95 0.50s、工具事件可见 p95 0.14s、未批准写动作执行 0、多专家协作 99/99（288 次委派=288 个真实子运行） | backend/evidence/agent-first/acceptance-metrics.json |
| 真实回答链路 | 证据引用覆盖率 100%（23/23）、无证据结论拦截率 100%（4/4）、运行中 steer 实测 206ms 生效、首个工具事件中位 11.5ms、平均工具调用 3.08/任务 | backend/evidence/agent-first/codex-round-metrics-summary.json |
| Agent 体验丝滑度（v20） | 10 个多样化问题真跑 10/10 完成、0 卡死、0 无声等待；全情况矩阵 21/21 通过（澄清/审批/证据修复五场景/steer/取消/看门狗/重连/记忆/并发/超长）；人工触点共 5 次且 100% 一键（除审批外零阻塞触点）；记忆召回评测 10/10 | backend/evidence/agent-ux/（ten-questions.json / scenario-matrix.json / burden-metrics.json / memory-eval.json） |
| 执行韧性（v22） | 单路阻断自动绕路（数据源/工具/查询/策略/模型五维路线切换，切换全程留痕）；障碍任务集 20/20 通过（绕路完成 7 + 有界收尾 13，0 卡死、0 无声放弃），平均尝试路线 5.05 条，路线切换事件覆盖率 85%；工具选择命中率 0.30→1.00、参数一次成功率 0.70→1.00、平均调用数 2.0→1.0；规划成功率 0.20→1.00、反思纠错率 0→1.00 | [docs/agent-resilience.md](docs/agent-resilience.md)；[障碍矩阵](backend/evidence/agent-resilience/obstacle-matrix.json)；管理端「运行治理 → 执行韧性」 |
| 流程丝滑度（v23） | 对标 Codex / OpenAI Agents SDK 事件管线重构（进程内事件总线即时推送+无名帧、规划里程碑/骨架预览/步骤增量、工具 2s 周期进度、结论逐节、断点 B1–B12 加固）；同任务集前后对比：首个有内容事件 22–89s→0.22–0.30s、最大静默 14–16s→4.06–4.19s、事件传输 p95 1.95s→0.03–0.04s、被吞事件与快照风暴归零、长工具进度 7/7；故障注入组断言终态必达且最大静默 ≤20s（实测 ≤4.2s） | [docs/agent-smoothness-plan.md](docs/agent-smoothness-plan.md)；[对比证据](backend/evidence/agent-smoothness/comparison.md)；截图 docs/screenshots/v23-smoothness/ |
| 证据不足清零（v24） | 24 任务审计定位「证据不足」主因是链路 bug 误杀（键名不一致/Critic 一票否决/计数漏算/引用链断裂等 10 项），修复后终态语义改为降级结论+置信度三级（取消证据不足终态、Critic 风险标注、步骤降级执行+假设区间测算、预算预留、回执四段）；思考链对标 Codex（reasoning.delta、plan.updated、修订人话化、结构化引用）；GDELT 新源接入（37 源）、工具冒烟 50 工具 0 fail。24 任务复跑：证据不足拒绝 0、完整 14/降级 1/部分+行动卡 9、首内容中位 0.21s、最大静默中位 4.2s、终态必达 24/24、思考链断裂 0 | [docs/evidence-gap-audit.md](docs/evidence-gap-audit.md)；[复跑证据](backend/evidence/evidence-gap/post-fix/)；截图 docs/screenshots/v24-evidence-gap/ |
| Codex 内核 P1（v26） | Codex app-server 原样做内核 + 薄桥接层（进程池/事件映射/审批桥/3.5s 宿主心跳）+ MCP 按域工具挂靠 + Qoder delegate 挂靠执行；护城河（证据硬门/预算缰绳/Critic/置信度分级）平移宿主层；前端 1:1 复刻工作台。已验收：默认引擎切 `codex`，`model_loop` 回退保留；24 任务复跑 24/24 verified、证据不足拒绝 = 0；CI #113 全量 1,946 passed / 18 skipped / 0 failed、覆盖率 81.61%（coverage-gate #38，P1 轮历史口径）；本地真实 PG 1,944/16/0 | [docs/codex-kernel-p1-plan.md](docs/codex-kernel-p1-plan.md)；截图 docs/screenshots/v26-codex-workbench/ |
| Harness 对标重构（v25，历史轮次） | 模型驱动主循环（Qoder Agent SDK 真流式：token 级 text_delta + 工具参数增量 + 进程内 MCP 工具桥；意图识别→问题拆解→逐歩选工具取证→反思补查→流式结论三段流程契约）；统一模型路由层（全局+四角色可选、流式能力矩阵 stream_full/stream_text/staged 分流、needs_config 诚实状态）；旧同步入口 /api/team/run 下线；闲聊快速通道。3 类问题真跑（定版复跑）：首内容 0.41–0.84s、最大静默 ≤4.4s、reasoning.delta 55–462、decider 全 model、意图事件首发；选品 partial（36 条证据、缺口明示）、客服产出草稿+审批提案（waiting_approval）、闲聊快速通道 verified 正面回答 | [docs/harness-audit.md](docs/harness-audit.md)；[研究](docs/research-harness-2026-12-18.md)；[验收证据](backend/evidence/harness/post-fix/)；截图 docs/screenshots/v25-harness/ |
| 两级模型与安全门 | Freefall 模式：规划模型+快速 Decider（路由/风险分级/审批分诊）；全部写动作 dry-run 预览，实测 0 次未批准写执行；浏览器工具带截图证据 | docs/codex-workbench-freefall.md |
| 企业级数据面 | PostgreSQL 16+pgvector；试用数据迁移 122 表 / 3,219 行逐表全一致；核心读 P95 ≤78ms、选品首屏缓存 145ms | backend/evidence/enterprise-pg/acceptance-summary.md |
| 黄金集 | 四类黄金集+对抗集 79/79 命中，Spearman 1.0、违规率 0、引用覆盖率 1.0 | [docs/eval/eval-report.md](docs/eval/eval-report.md) |
| Judge 一致率 | 规则 Judge vs 人工 Gold 0.929（κ 0.857）；LLM Judge 桥接真跑 26/26、一致率 1.0（κ 1.0） | [docs/eval/llm-judge-baseline.md](docs/eval/llm-judge-baseline.md) |
| 分析链评测 | Critic 拦截率 100%（14/14）、误杀率 0%、质疑召回 12/12，校准误差 0.0595→0.033 | docs/eval/chain-eval-report.md |
| RAG 质量 | Recall@5 0.9286→1.000；bge embedding A/B 持平但引用精度未达标，保留 TF-IDF | [docs/eval/rag-ab-report.md](docs/eval/rag-ab-report.md) |
| 微调闭环 | LoRA Qwen2.5-0.5B CPU 真跑：v2 准确率 0.9429（规则基线 0.600、基座 0.200、v1 0.571），难子集 0.30→0.90 | [docs/eval/finetune-report.md](docs/eval/finetune-report.md) |
| 工具健壮性 | 超时/退避重试/幂等键/权限域/审计，故障注入五场景全绿；压测并发 5 成功率 100%（P50 4.14s/P95 7.83s） | [docs/eval/perf-report.md](docs/eval/perf-report.md) |
| 完整度 | 64 已具备 / 6 部分 / 6 类 needs_key / 5 不做 | [docs/completeness-matrix.md](docs/completeness-matrix.md) |
| 规格 | OpenSpec validate --all --strict 81/81（企业级、Agent-first、Codex 工作台、Agent 体验重做四变更已归档） | openspec/specs/ |
| 性能 | 首屏 bootstrap 0 请求；二次打开 KPI 可见约 1.8s；运营端零异常外抛 | backend/evidence/deep2-pages/ |

评测体系细节：对抗集 32 例、Badcase 五分类归因、baseline 门禁+
精准回归+A/B 同口径对比（bootstrap 置信区间）、发布门禁真跑
PASSED 7/7 零漂移。观测：Langfuse env 门控上报+本地 trace 回放，
每次运行五指标（成功率/幻觉率近似/延迟/成本/校验失败率）前端
可见。Skill 注册表 4 个电商 Skill 版本化加载，迷你评估 3/3。

企业级底座（借用成熟开源）：认证 fastapi-users（argon2+JWT，登出
撤销、登录限流）、调度 APScheduler、队列 Arq+Redis（任务落库、
重启恢复、interrupted 明示）、SQLite 在线备份+恢复演练（每日
自动、保留 7 份）、审计表+JSON 结构化日志（request_id 贯穿）、
PostgreSQL 16+pgvector 为生产口径（试用数据迁移 122 表 / 3,219 行
逐表 all_match，SQLite 保留本地快速开发兜底）、限流三档与健康五探针。

## 诚实标注：零模拟数据、needs_key 与已知限制

- **零模拟数据**：产品路径不含模拟数据层与演示账号；GitHub Pages
  展示版在「连接设置」填写真实后端地址后连接运行，未连接时只呈现
  真实空状态与连接指引。后端生产 profile 演示种子默认关
  （`CP_PROFILE=production`，`CP_SEED_DEMO` 显式覆盖），数据不足时
  拒绝结论并列明缺失，不以模拟数据凑数。
- **needs_key（配置即跑，接入点已落地）**：三家联盟 API（真实价格/
  销量）、DeepSeek 等 LLM key（真实生成与直连 Judge）、个体户执照
  （1688 批发价）、钉钉/飞书等 webhook（日报真推+卡片审批）、
  Sorftime Account-SK（跨境）、Shopme key（补充源）、各模型/PM
  平台 token。逐项清单见
  [docs/capability-matrix.md](docs/capability-matrix.md)。
- **已知限制**：客服自动发送待平台开放接口政策允许（现为复制发送
  工作流，渠道适配器接口已留）；微调 CPU 推理 16.8s/条，生产需
  GPU/量化（adapter 文件不入仓，训练脚本与指标在仓库内）；向量路
  embedding 未达标保留 TF-IDF（pgvector 为 P1 路径）；版本化资产
  接口约 2.4s、循环 UI 整批刷新等待优化。

## API 一览（节选）

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/auth/login` / `/api/auth/register` | 登录（返回角色与可进前端）/ 开放注册 |
| GET | `/api/health/ready` | 就绪探针（五分项全过才就绪） |
| POST | `/api/analysis/start` | 启动深度分析（计划→取证→质疑→报告） |
| GET | `/api/analysis/{id}` / `/trace` / `/events` | 分析结果 / 推理轨迹 / SSE 事件流 |
| POST | `/api/loop/runs` | 自主循环引擎运行 |
| POST | `/api/selection/analyze` | 选品分析（`use_real` 真实数据优先） |
| POST | `/api/listing/materials[/from-selection]` | 上架物料生成（LLM+护栏） |
| POST | `/api/support/import` / `/triage` | 客服工单导入 / 分诊草稿 |
| GET | `/api/support/sla` | 真实 SLA 统计 |
| POST | `/api/sales/import` | 销售数据导入（淘宝/拼多多列名映射） |
| GET | `/api/review/report` / `/hit-rate` | 经营复盘 / 选品命中率 |
| GET/POST/DELETE | `/api/merchant/costs[/{id}]` | 商家成本配置（admin） |
| GET | `/api/llm/status` / `/api/llm/costs` | LLM 模式明示 / 成本台账 |
| GET | `/api/eval/report` / `/trends` / `/ab` | 评估报告 / 趋势 / A/B 对比 |
| POST | `/api/pipeline/start` / `/{id}/approve` | 决策链启动 / 审批门决策 |
| GET | `/api/knowledge/search` / `/playbooks` | playbook 检索 |
| GET | `/api/audit/*` / `/api/admin/*` | 审计查询 / 备份与调度（admin） |

完整端点见后端 OpenAPI（启动后访问 `/docs`）。

## 测试

```bash
python -m pytest backend/tests -q   # CI #134 全量 2,048 passed / 18 skipped / 0 failed（性能丝滑批；E4+M3 轮本地真实 PG 2,026/16/0）
cd frontend && npm run build        # 类型检查 + 双入口构建（dist 无 localhost:8000）
```

协作开发前请阅读 [仓库协作规则](AGENTS.md) 与 [贡献指南](CONTRIBUTING.md)，按改动选择验证并记录证据。

## 文档索引（docs/）

| 文档 | 用途 |
|---|---|
| [capability-plan.md](docs/capability-plan.md) | 能力补齐方案：P0/P1/P2 优先级与验收证据 |
| [capability-matrix.md](docs/capability-matrix.md) | 能力证据矩阵：能力项 → 项目证据 → 状态（定稿） |
| [completeness-matrix.md](docs/completeness-matrix.md) | 完整度矩阵：64 已具备 / 6 部分 / 6 类 needs_key / 5 不做 |
| [borrow-list.md](docs/borrow-list.md) | 借用清单：成熟项目集成与许可证汇总 |
| [architecture-loop-decision.md](docs/architecture-loop-decision.md) | Agent 运行时架构决策：LangGraph 骨架+自主循环核心 |
| [integration-architecture.md](docs/integration-architecture.md) | 集成架构：一个底座、四个平面、借用优先、薄适配层 |
| [agent-book-mapping.md](docs/agent-book-mapping.md) | ai-agent-book 十章 → 实现位置 → 验证证据 |
| [interview.md](docs/interview.md) | 面试讲述稿（四件套主线+投递策略） |
| [data-sources.md](docs/data-sources.md) | 数据源覆盖矩阵与验证证据 |
| [model-providers.md](docs/model-providers.md) | 模型提供商全平台接入调研与预设 |
| [office-capabilities.md](docs/office-capabilities.md) | 办公能力包（文档/表格/PPT/纪要/问答） |
| [gap-vs-big-projects.md](docs/gap-vs-big-projects.md) | 与大开源项目差距清单 |
| [enterprise-deploy.md](docs/enterprise-deploy.md) | 企业级部署：权限矩阵/备份/反代/PG 迁移路径 |
| [connectors/README.md](docs/connectors/README.md) | 国内连接器（钉钉/飞书/企业微信/Webhook） |
| [shopme-review.md](docs/shopme-review.md) | Shopme 包审查与 401 结论 |
| [codex-kernel-p1-plan.md](docs/codex-kernel-p1-plan.md) | Codex 内核 P1 实施方案与验收门（已验收，默认引擎 codex） |
| [research-codex-kernel-2026-12-21.md](docs/research-codex-kernel-2026-12-21.md) | Codex 内核研究定版（借用决策/分期验收/风险） |
| [harness-design.md](docs/harness-design.md) | Harness 设计（状态/工具注册/执行器边界，model_loop 回退引擎） |
| [tool-design-spec.md](docs/tool-design-spec.md) | 工具设计规范（分类/描述质量/健壮性） |
| [observability.md](docs/observability.md) | Langfuse 观测与本地 trace 回放 |
| [ai-assisted-dev-workflow.md](docs/ai-assisted-dev-workflow.md) | AI 辅助开发流程证据（OpenSpec+门禁） |
| [eval/eval-report.md](docs/eval/eval-report.md) | 评估报告：黄金集/多路 Judge/归因/A/B/检索指标 |
| [eval/llm-judge-baseline.md](docs/eval/llm-judge-baseline.md) | LLM Judge 一致率基线（桥接真跑 26/26，κ 1.0） |
| [eval/rag-ab-report.md](docs/eval/rag-ab-report.md) | RAG 向量路 A/B：TF-IDF vs bge embedding |
| [eval/loop-ab-report.md](docs/eval/loop-ab-report.md) | 自主循环 vs 图编排 A/B 报告 |
| [eval/perf-report.md](docs/eval/perf-report.md) | 压测报告（并发/P50/P95/成本） |
| [eval/finetune-report.md](docs/eval/finetune-report.md) | 微调报告：SFT 数据管线/LoRA 真跑/前后对比 |
| [fde/deploy-manual.md](docs/fde/deploy-manual.md) | 私有化部署手册（含推理服务口径） |
| [fde/fde-delivery-kit.md](docs/fde/fde-delivery-kit.md) | 需求翻译/场景识别/培训/合规工具包 |
| [fde/acceptance-template.md](docs/fde/acceptance-template.md) | 验收口径模板 |
| [fde/one-pager.md](docs/fde/one-pager.md) | 方案一页纸 |
| [fde/demo-script.md](docs/fde/demo-script.md) | 3 分钟演示脚本 |
| [README.md](docs/README.md) | docs 目录索引：全部文档与证据入口 |

OpenSpec 规格：`openspec/specs/`（规格先行；变更归档后合并）。

## 路线图

- 用户侧注册（解锁真实数据）：淘宝联盟/京东联盟/多多进宝开发者账号
  （真实价格/销量）、DeepSeek API key（真实 LLM 生成与直连 Judge）、
  个体户执照（解锁 1688 官方 API 批发价）、钉钉/飞书群机器人 webhook
  （日报推送与卡片审批）、Sorftime Account-SK（跨境）、Langfuse 云端 key（可选；本地 trace 离线兜底可补传）。
- 已完成：Codex 内核 P1（已验收，默认引擎 `codex`、`model_loop`
  回退保留；24 任务 24/24 verified、拒绝 = 0；CI 全量
  2,048/18/0、覆盖率门禁通过，CI #134/coverage-gate #48 已确认，E4+M3 轮本地真实 PG 2,026/16/0 并列；E1+M1 测评观测与个人记忆双亮点已接 Codex 默认路径，E3 评测门禁、M2 决策记忆、E4 失败归因与 M3 决策反哺注入已落地）、PostgreSQL 16+pgvector 生产切换（试用数据迁移 122 表 /
  3,219 行逐表 all_match）、Agent-first 统一运行平台、Codex 式工作台
  + Freefall 集成、fastembed+bge 向量路 A/B（未达标保留 TF-IDF）、
  限流三档与输入约束、覆盖率门禁。待续：Langfuse 自托管真上报、
  Playwright 冒烟进 CI、扩充检索黄金集后复测 embedding。
- 客服渠道适配器：平台开放接口政策允许时接自动发送，现为复制发送
  工作流（渠道适配器接口已留）。

## English

### CommercePilot — Multi-Agent E-Commerce Operations Analysis (Single-Merchant Closed Loop)

[![CI](https://github.com/xiyangsuna/commercepilot/actions/workflows/ci.yml/badge.svg)](https://github.com/xiyangsuna/commercepilot/actions/workflows/ci.yml)
[![Coverage](https://img.shields.io/badge/coverage-gate%20passed-brightgreen)](docs/eval/eval-report.md)
[![Tests](https://img.shields.io/badge/tests-2%2C048%20passed-blue)](backend/tests)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

**Live showcase**: [Operations app](https://xiyangsuna.github.io/commercepilot/) ·
[Admin console](https://xiyangsuna.github.io/commercepilot/admin.html)
(GitHub Pages showcase that connects to a real backend) · **Repository**:
https://github.com/xiyangsuna/commercepilot

CommercePilot is a multi-agent analysis product for a single merchant
running their own store: a team of 10 agents working five daily loops —
product selection, listing materials, customer support, hotspot daily,
and business review. Every conclusion ships with an evidence chain and
a computed confidence score; when data is insufficient the system
**refuses to conclude and lists what is missing** instead of falling
back to demo data.

#### Highlights

- **Codex kernel P1 accepted (2026-12-22)**: the Codex app-server runs
  as-is as the agent kernel (pinned 0.179.0, no fork), with a thin host
  bridge (process pool, event mapping, approval bridge, host heartbeat),
  per-domain MCP tool servers, and the Qoder CLI model mounted via
  `delegate_qoder`. **Default engine is `codex`; the previous
  `model_loop` (Harness round) remains as a fallback switch.**
  Acceptance: 24-task rerun 24/24 verified with 0 evidence refusals;
  CI #134 suite 2,048 passed / 18 skipped / 0 failed with coverage gate passed (coverage-gate #48; E4+M3-round local real-PostgreSQL 2,026/16/0; E3+M2 round CI #121 was 1,996/18/0 at 81.56%, E1+M1 round CI #117 was 1,970/18/0 at 81.57%, historical).
  P1e (2026-12-22) folds all legacy business modules into the new
  workbench (module nav + thread list in one sidebar, 20 modules
  verified reachable); the old workbench UI is retired and fallback is
  the engine switch only.

- **Codex-style workbench + Freefall integration (2026-12-16)**: the
  workbench is a Codex-style two-pane UI (thread sidebar + chat stream,
  results drawer) built on assistant-ui primitives; Thread/Turn
  multi-turn runs, mid-run steer (measured 206ms to apply), cooperative
  cancellation, real token streaming, per-thread session grants. Every
  answer shows its real chain — plan rationale → tool evidence →
  reflection → re-query → Critic → cited conclusion (100% citation
  coverage, 100% no-evidence interception). Integrates Freefall (MIT)
  patterns: two-tier planner/decider models, dry-run previews for all
  writes, browser frame-evidence loop, MCP exposure with writes gated
  by approval; Crawl4AI public-page extraction behind a truthfulness
  gate. See `docs/codex-workbench-freefall.md`.
- **Autonomous loop agent engine (fallback)**: LangGraph is the orchestration
  skeleton (pipeline stages, approval interrupts, checkpoint resume);
  the core reasoning is an autonomous loop agent — plan → gather tool
  evidence → reflect → re-query → conclude — under four reins (step
  budget, cost cap, evidence-increment check, Critic final gate). A
  RuleExecutor provides an honestly-labeled no-key fallback.
- **Evidence-first deep analysis**: task understanding → investigation
  plan → evidence gathering → multi-expert analysis → Critic challenge
  → conclusion synthesis. Every claim must cite evidence IDs; below
  the evidence bar the output is `insufficient_evidence` with the gaps
  listed. Confidence is computed from evidence volume, source
  diversity, real-data ratio, sample sufficiency, and open challenges
  — never self-reported by the LLM.
- **Nine-domain operations structure**: today's ops, products, orders,
  inventory & fulfillment, customers, marketing, market insight,
  analytics, and an Agent Team Center, with sales channels
  (Taobao/Pinduoduo/Douyin/JD) as a cross-cutting scope. Every domain
  carries a resident-agent card.
- **Five daily loops**: selection from official alliance APIs
  (Taobao/JD/Pinduoduo) with real-signal scoring and profit math on
  the merchant's own cost config; LLM listing materials with
  evidence-cited selling points, guardrails, and human editing;
  support tickets with AI drafts, human approval, and real SLA
  timestamps; a merchant-filtered hotspot daily; post-hoc review that
  validates past selection conclusions against imported sales data.
- **Dual frontends + governance console**: operations app and an
  admin-only console (backend role matrix returns 403 for operators),
  covering users/org/security/models/digital employees/AI assets/
  usage/audit/open platform/integrations, plus a unified versioning
  center (draft → approval → field-level diff → rollback → eval gate).
- **Completeness matrix 64 / 6 / 6 / 5**: benchmarked against
  Medusa/Saleor/Shopify and agent-platform references — 64 shipped,
  6 partial, 6 needs_key categories, 5 explicitly out of scope
  ([docs/completeness-matrix.md](docs/completeness-matrix.md)).
- **Borrow, don't reinvent**: LiteLLM gateway, slack_sdk / wechatpy /
  pywa / discord-webhook, APScheduler/Arq, python-docx/reportlab/
  python-pptx/openpyxl, shadcn/ui — see
  [docs/borrow-list.md](docs/borrow-list.md).
- **All-platform model access**: 26 LiteLLM presets (OpenAI incl.
  Codex, Anthropic incl. Claude Code, Gemini, Azure, Bedrock,
  DeepSeek, Bailian, Kimi, GLM, Volcengine Ark, Qianfan, Hunyuan,
  MiniMax, StepFun, SiliconFlow, OpenRouter, Groq, Ollama, custom
  OpenAI-compatible endpoints) and a unified connector framework for
  collaboration/PM platforms (DingTalk, Feishu, WeCom, Slack,
  Discord, Telegram, Teams, Teambition, Notion, Jira, Trello, …).

#### Architecture

The default engine is `codex` (Codex kernel P1, accepted; see
Highlights), with `model_loop` kept as a fallback switch. LangGraph owns outer control flow (typed state, checkpoint file,
`interrupt()` human approval, conditional edges and replan loops); the
autonomous loop agent owns inner reasoning over a shared MCP tool
registry. Deterministic logic (profit math, scoring, confidence,
sensitivity) is always pure Python — the LLM never touches numbers.
Every reasoning step is persisted as an auditable trace. The
enterprise data plane is PostgreSQL 16 + pgvector as the primary
store (psycopg3 connection pool via `DATABASE_URL`, knowledge vectors
in a pgvector column, timestamped fetch cache in PostgreSQL with a
P95 ≤200ms local budget for core reads); SQLite remains only as a
local quick-development fallback when `DATABASE_URL` is unset. The
stack starts as one unit: the frontend is served only after backend
readiness probes (database, migrations/defaults, scheduler, queue,
key config) all pass.

#### Quick start

```bash
docker compose up -d --build   # PostgreSQL+pgvector → backend → frontend (health-gated)
# or the resident server form:
deploy/start.sh start    # backend → readiness probes → watchdog → Caddy
deploy/start.sh status
deploy/start.sh stop
```

For local development: `pip install -r backend/requirements.txt`, set
`DATABASE_URL` to a PostgreSQL 16 instance (enterprise data plane;
unset falls back to local SQLite), set `ADMIN_USERNAME` /
`ADMIN_PASSWORD` / `JWT_SECRET` (and optionally `OWNER_USERNAME` /
`OWNER_PASSWORD`), run `uvicorn app.main:app --port 8000`; then
`npm install && npm run dev` in `frontend/`. On a Mac,
`scripts/run-local.sh` runs the whole stack on port 8790, with
`CP_USE_PG=1` switching to PostgreSQL mode (see
[docs/local-run.md](docs/local-run.md)). The Pages showcase uses public demo accounts
`admin`/`admin123` and `operator`/`operator123` (showcase only); a
real deployment has no preset passwords. Full instructions:
[docs/enterprise-deploy.md](docs/enterprise-deploy.md).

#### Measured evidence

2,048 backend tests passed / 18 skipped / 0 failed on CI #134 (coverage gate passed, coverage-gate #48; E4+M3-round local real
PostgreSQL 2,026/16/0, real-store-loop system-side round; E3+M2 round was 1,996/18/0 on CI #121, E1+M1 round was 1,970/18/0 on CI #117, P1 round was 1,946/18/0 on CI #113 and Harness round 1,803/17/0 on
CI #101); 24-task rerun 24/24 verified with 0 evidence refusals; agent run platform: task-acceptance
p95 0.50s, tool-event visibility p95 0.14s, zero unapproved write
executions, multi-expert collaboration 99/99 (288 delegations = 288
real child runs); real answer chain: 100% citation coverage, 100%
no-evidence interception, mid-run steer applied in 206ms; golden-set hit
rate 79/79; rule-Judge vs human Gold agreement 0.929 (κ 0.857) and
LLM-Judge baseline 26/26, agreement 1.0 (κ 1.0); Critic interception
100% (14/14) with 0% false kills; RAG Recall@5 1.0 (bge embedding
A/B did not pass the gate, TF-IDF retained); LoRA fine-tune v2
accuracy 0.9429 vs rule baseline 0.600 (base model 0.200, v1 0.571);
fault-injection five scenarios green; load test at concurrency 5 with
100% success (P50 4.14s / P95 7.83s); OpenSpec strict validation
81/81; PostgreSQL 16 + pgvector production data plane (trial data
migration: 122 tables / 3,219 rows, all-match per table; core-read
P95 ≤ 78ms). Details:
[docs/capability-matrix.md](docs/capability-matrix.md).

#### Honest labeling

The Pages showcase contains no mock data: configure a real backend
URL in Connection Settings to run it; without a backend it shows real
empty states with connection guidance, and the production profile
disables demo seeding by default (`CP_PROFILE=production`). Capabilities
that need user keys or a business license (alliance APIs, DeepSeek,
1688, Sorftime/Shopme, notification/PM credentials, LLM-Judge live
runs) are marked `needs_key` with one-click hookup points. Known
limits: support auto-send awaits platform open-API policy (copy-send
workflow today); fine-tune CPU inference is 16.8s/item (GPU or
quantization for production; adapter files are not in the repo,
training scripts and metrics are); pgvector switch is a P1 path.

## License

MIT
