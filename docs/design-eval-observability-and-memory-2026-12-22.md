# CommercePilot 核心亮点设计：Agent 测评观测 × Agent 个人记忆

> 日期：2026-12-22 · 状态：**E1+M1、E3+M2、E4+M3 已实施并 CI 确认**（2026-12-24：性能基线重测轮 CI #132 2,044 passed / 18 skipped / 0 failed、coverage-gate #47 81.55%、Eval Gate #13 已绿、Pages #49 已绿（769c855，本提交未触发），提交 b815f54；E4+M3 轮本地真实 PG 2,026/16/0 并列；E3+M2 轮 CI #121 1,996/18/0、81.56%，E1+M1 轮 CI #117 1,970/18/0、81.57%，历史口径）
> 用户定版原话：「agent测评观测这部分要加强，这部分很重要，还有就是需要agent的个人记忆能力需要有自己的亮点，就是说白了，两者都要作为一个核心项目亮点设计呢」
> 审计依据：代码库只读审计（2026-12-22）+ GitHub 成熟项目调研（2026-12-22 查证 star/许可证/活跃度）

---

## 0. 一句话总纲

- **测评观测亮点：「每一次 Agent 运行都可回放、可打分、可归因；每一次代码变更都过质量门禁。」**——证明这个 Agent 不是 demo，而是可验收的工程系统。
- **个人记忆亮点：「决策记忆闭环——记住商家做过的每个决策，跟踪它赚没赚钱，下一次决策时带着验证过的经验回来。」**——不是存聊天记录，而是越用越懂这个商家、且经验带出处和置信度。
- 两者互相咬合：记忆的收益（省 credits、结论更准）由测评观测来量化证明；测评的失败样本回流成记忆的纠错信号。这是与市面上「接个 Mem0 + 接个 Langfuse」拼装方案的本质区别。

---

## 1. 现状审计（存量不弱，断层在 Codex 默认路径）

### 1.1 结构性断层（最重要发现）

测评与记忆都主要接在旧 `model_loop`（Harness）路径上。默认引擎已切 Codex（`codex_kernel/engine_switch.py:default_engine`）后：

- Codex 路径**未接 Langfuse**（`backend/app/codex_kernel/` 内 grep langfuse/observability 零命中）、不产五指标、不写 scores；
- Codex 路径**不召回商家记忆、不注入 thread_history/摘要、不沉淀**（每 run 新建 Codex thread，prompt 仅 `run.goal`，同线程多轮等于失忆重开）；
- golden 评测集**不覆盖 Codex 端到端任务**；24 任务审计是一次性验收证据，未沉淀为回归套件。

**结论：本轮核心工作不是从零建，而是把已建成的观测/评测/记忆接到 Codex 默认路径，并补齐闭环。** 这决定了工作量可控、风险低。

### 1.2 测评/观测存量

| 项 | 状态 | 证据 |
|---|---|---|
| Langfuse 集成 | 半成品（代码完整、未连真实服务端、Codex 未接） | `backend/app/observability.py` 953 行（官方 SDK langfuse==3.15.0）、`docs/langfuse-integration.md`、`docker-compose.langfuse.yml`；2026-12-14 仅本地 stub 核查（84 spans、17 scores、Dataset 5 集 99 items），文档明示真实 UI 验收待 key |
| 本地 trace/五指标 | 已有可用（旧路径） | `trace_events/trace_scores/eval_runs` 三表；`services/metrics.py:compute_run_metrics` 五指标（成功率/幻觉率近似/延迟 P50·P95/单次成本/结构化校验失败率） |
| eval runner | 已有可用 | `backend/app/eval/runner.py` 1,352 行：多路 Judge（rule/trace/LLM/人工 Gold，含 Cohen's κ、Wilson 区间）、`GATE_TOLERANCES` 发布门禁、变更模块→子集精准回归、flaky 隔离、失败→候选用例队列；夜间 `nightly_eval`。**但 CI 不跑 eval 门禁** |
| golden 评测集 | 已有可用（规模小、规则口径） | 五 suite 合计 99 条（hotspot 17/selection 17/support 16/analysis 17/adversarial 32）+ 人工 Gold 14 + 检索集 14/43 + 候选队列 53；基线 hit_rate 1.0、gold_agreement 0.9286（κ=0.8571）；链条黄金集 35 条拦截率 14/14 误杀 0 |
| 24 任务审计 | 已有可用（一次性证据） | `backend/evidence/codex-kernel-p1c/compare-24.md`：Codex **24/24 verified、证据不足拒绝 0** vs Harness 13/11；credits 238.3 vs 51.1；未进 CI/夜间，复跑约 238 credits/轮 |
| 证据体系 | 已有可用（一处口径缺口） | MCP 硬门 `mcp_servers/base.py:gate()` provenance 三字段（source/data_time/content_hash）；**`agent_evidence` 表缺 `data_time` 列**，只写 fetched_at，新鲜度审计需翻 payload |
| 成本账本 | 已有可用 | `codex_kernel/cost_ledger.py` 逐 run 账本+预算缰绳（默认 60 credits/2M tokens）；三套成本口径并存（Codex credits/Harness credits/Langfuse cost_usd）无统一视图 |
| 事件真源 | 已有可用 | `agent_run_events`（(run_id,seq) 唯一、同事务分配），Codex 通知经 `event_mapper.py` 映射落同表，断线对账补齐 |
| coverage 门禁 | 已有可用（清单过时） | CI #113 **1,946 passed/18 skipped/0 failed**，coverage #38 **81.61%**（62,728 statements）；门禁核心模块仍是旧 10 个，Codex 内核/记忆不在内，阈值 70% |
| 失败归因 | 半成品 | 离线五分类（model_error/prompt_issue/retrieval_supply/tool_failure/judge_mistake）+候选回流；**线上 Codex 失败无统一分类落表、无聚合、不回流评测集** |

### 1.3 记忆存量

| 项 | 状态 | 证据 |
|---|---|---|
| 商家长期记忆 | 半成品（模型完整、只接旧路径、向量空转） | `backend/app/agent_memory.py` 705 行：`merchant_memories` 六类（category/cost/preference/decision/rejected/conclusion）、core 常驻+其余召回、冲突 superseded、敏感字段拦截+审计；API 完整。**向量召回空转**：`merchant_memory_vectors` 建表存在，但 `knowledge.embed_text` 不存在，召回实际是关键词 2-gram，`recall_method` 标注名不副实 |
| 成本/配置画像 | 已有可用（无 owner 隔离） | `merchant_cost_configs`、默认包（明示待确认）、`watchlist_items`；三表均无 owner_id |
| 知识库 | 已有可用（全局共享） | `playbooks` 32 条种子 + `services/knowledge.py` 1,075 行多路检索（TF-IDF + fastembed bge-small-zh-v1.5 512 维 + pgvector HNSW）；无 owner 字段，商家私有经验与全局种子混表 |
| 会话记忆 | 半成品（落库完整、Codex 不消费） | `agent_threads/agent_messages/thread_summaries`（3 轮/60 事件触发摘要）；Codex 每 run 新建 thread 无 resume |
| 决策/结果记录 | 已有可用（链断裂） | `artifacts/agent_approvals/codex_approval_decisions/codex_approval_mode`（三模式+auto 审计）；`cases/case_outcomes/hypotheses/review_predictions` 有结果回填；**但无 run_id/artifact_id 外键**，结果无法回溯到具体 run/证据 |
| 用户级记忆 | 半成品（多套并存） | owner 标识三口径（users.id 整数/username 文本/"operator" 缺省）；偏好散在 prefs_json/merchant_memories/approval_mode/watchlist 四处 |

### 1.4 缺口优先级

1. Codex 默认路径：观测、记忆召回/沉淀、会话连续性、端到端回归——全断（本轮主战场）。
2. 线上失败归因闭环缺失（分类落表→聚合→回流 golden）。
3. 决策→结果链断裂（无 run 级外键，归因与反哺无从做起）。
4. 三处口径缺陷：`agent_evidence.data_time` 列、`embed_text` 缺失、owner 键统一。
5. 记忆质量无评测（召回精度/沉淀正确率/污染检测均无 golden）。

---

## 2. 借用决策（铁律：成熟实现直接集成，自研只写薄适配与差异化）

调研日期 2026-12-22，star 为当日量级快照。

### 2.1 测评观测

| 项目 | 许可证 | Star/活跃 | 决策 |
|---|---|---|---|
| Langfuse | MIT 核心+ee 商业 | ~38.9k，v4.101.0（12-17） | **首选集成（延续）**：在线观测唯一落点；部署分级（试用云端/轻量自托管→正式全自托管关遥测）。自托管栈重（PG+ClickHouse+Redis+S3，建议 4C/16G）是运维问题非选型问题 |
| DeepEval | Apache-2.0 | 20,380，12-21 有推送 | **首选集成（离线门禁）**：pytest 风格、Agent 指标（Task Completion/Tool Correctness/Plan Adherence）正对 Codex+MCP；裁判换 Qoder/国产模型+中文校准 |
| promptfoo | MIT（2026-03 被 OpenAI 收购） | 28,696 | **备选**：仅模型横向选型（Qoder vs 百炼/Kimi/GLM）与客服红队时独立 CLI 引入，不进主链路 |
| Ragas | Apache-2.0 | 16,657 | **只借指标定义**（faithfulness/context precision），以 DeepEval 自定义指标实现，避免双框架 |
| Arize Phoenix | Elastic License 2.0 | ~12.7k | **不借**：与 Langfuse 重叠+ELv2 对外售卖约束 |
| TruLens | MIT | 3,731 | **不借**：社区小、Snowflake 路线、第三套语义 |
| OTel GenAI 语义约定 | 规范（v0.1.0，属性仍 Development） | — | **作命名标准锁版本**：事件字段对齐 `gen_ai.*`，未来换后端不重写 |

自研：Codex 事件→OTel 命名→Langfuse 映射适配层；中文电商金标集+裁判 rubric；确定性硬门禁（证据引用/schema/白名单/审批状态）与 LLM 裁判分离。理由：框架给「怎么打分」，不给「电商任务什么叫对」。

### 2.2 个人记忆

**关键判断：没有任何现成框架能承载「决策记忆闭环」**（决策结构化记录+结果回填+归因+经验有效性管理）。它们只解决对话事实抽取/召回。闭环本体自研，框架只做非结构化事实层。

| 项目 | 许可证 | Star/活跃 | 决策 |
|---|---|---|---|
| Mem0 | Apache-2.0 | 70,761 | **首选集成（库模式）**：嵌入 FastAPI 复用 PG/pgvector，只做偏好/经验事实抽取+语义召回；抽取/embedding 换国产/Qoder，中文抽取质量先验证。事实条模型承载不了决策结构，只作旁路 |
| Graphiti | Apache-2.0 | 33,732，v1.0.1 | **备选**：时序有效性语义最对口，但需 Neo4j/FalkorDB 新增图库运维；其有效期模型先在自研表借鉴 |
| Cognee | Apache-2.0（PG 图存储生产版收费） | ~34.1k | **不借全量**：正踩 PG 路线授权陷阱+并行一套存储 |
| Letta/MemGPT | Apache-2.0 | 25,794 | **不借运行时**（替代 Agent 运行时，与 Codex 内核冲突）；借鉴 MemFS「记忆可检视/可版本化」思想 |
| Zep | Apache-2.0（CE 已弃维护） | ~5,046 | **不借**：只能上云，商家数据出境违背自托管定位 |
| Memobase | Apache-2.0 | 2,981，2026-01 后停更 | **不借代码**（借入即接管维护）；借鉴画像槽位 schema 思想 |

---

## 3. 亮点一：Agent 测评观测

### 3.1 定位

> 每一次运行可回放、可打分、可归因；每一次变更过质量门禁。观测回答「线上发生了什么」，测评回答「改完之后还对不对」，归因回答「错在哪、下一步修什么」。

### 3.2 架构

```mermaid
flowchart LR
    subgraph Run["Codex 内核运行（默认路径）"]
        SUP[supervisor] --> EV[(agent_run_events<br/>事件真源)]
        SUP --> LED[(codex_cost_ledger)]
        SUP --> EVD[(agent_evidence)]
    end
    EV --> ADP[观测适配层<br/>OTel GenAI 命名映射]
    LED --> ADP
    ADP --> LF[Langfuse<br/>trace/score/dataset]
    ADP --> LOC[(本地 trace_scores<br/>五指标)]
    EV --> ATT[失败归因器<br/>五分类+新标签]
    ATT --> CAND[(候选用例队列)]
    CAND --> GOLD[Golden 集<br/>99+14+24任务固化]
    GOLD --> DE[DeepEval 门禁<br/>CI + nightly]
    DE --> GATE{分数门禁<br/>跌破不许合}
    LF --> PANEL[管理后台观测面板<br/>回放/趋势/成本]
    LOC --> PANEL
```

设计原则：**事件订阅离线消费，不侵入 supervisor 主链路**（观测挂了不影响任务执行）；本地 trace 与 Langfuse 双写（无 key 时本地仍完整，诚实标注未连通）。

### 3.3 数据模型增量

- `agent_evidence` 补 `data_time` 列（与硬门三字段对齐，支持新鲜度审计）。
- 新增 `run_failure_attribution`：run_id / 分类（五分类+budget_tripped/approval_rejected/evidence_gap）/ 信号证据 / 自动或人工标注 / 是否已回流候选。
- `trace_scores` 与 Codex run 关联（run_id 外键补齐）；成本统一视图 `v_run_cost`（三口径归一到 credits + 人民币估算，token 占位值明确标注不可信）。
- Golden 集版本化：`eval_suites`（suite/版本/用例数/基线分数/基线提交号），24 任务固化为 `codex24` suite（任务定义+期望质量门槛，支持子集抽跑控 credits）。

### 3.4 关键流程

1. **Trace 回放**：run 终结后适配层把事件流组装为 Langfuse trace（意图/拆解/工具/证据/审批/Critic/结论 span 树），管理后台点任意 run 跳 Langfuse 深链或本地回放页（无 Langfuse 时本地事件时间线回放，复用现有事件真源）。
2. **回归门禁**：CI 新增 eval job——确定性检查全跑（零 credits）；DeepEval 金标子集（规则执行器+录制回放）跑分；真实模型抽跑只进 nightly（控 credits，24 任务全量约 238 credits/轮，nightly 抽 8 题约 80 credits）。分数跌破基线容差（沿用 `GATE_TOLERANCES`）CI 红。
3. **失败归因闭环**：run 终态为 partial/打回/预算停时自动归因落表→周聚合面板→高频失败一键生成候选用例→人工审核入 golden。线上失败第一次有去处。
4. **在线面板**：成功率/partial 率/证据条数/credits 每 verified/首内容与最大静默延迟，按天趋势+任务类型下钻；异常（partial 率突增）行动卡提醒。

### 3.5 接点

事件真源订阅（不侵入内核）；MCP 硬门 provenance 直供证据完整性评分；审批决策作 human_approval score（已有口径）；成本账本供成本门禁（credits/verified，P1c 基线约 9.9）；eval runner 多路 Judge 复用，DeepEval 只补 Agent 轨迹指标。

### 3.6 指标与验收门

| 指标 | 基线（现状） | 目标门 |
|---|---|---|
| Codex run 观测覆盖率 | 0%（未接 Langfuse） | 100% run 有 trace+scores（本地双写） |
| Golden 回归 | 99+14 规则口径，CI 不跑 | +codex24 suite，CI 确定性门禁+nightly 抽跑，跌破基线 CI 红 |
| 失败归因覆盖 | 离线五分类 | 线上 partial/打回 100% 自动归因落表，周聚合 |
| 证据新鲜度审计 | 需翻 payload | data_time 列可查，过期证据占比入面板 |
| 成本视图 | 三口径并存 | 统一 credits/verified 视图，周趋势 |

### 3.7 分期

| 期 | 内容 | 关卡 | 工作量 |
|---|---|---|---|
| E1 | Codex 事件→本地 trace/scores+五指标，data_time 列，成本统一视图 | 试用栈真实 run 观测覆盖 100%，面板可见 | 2–3 天 |
| E2 | Langfuse 真实连通（云端 key 或自托管）+深链回放 | 真实 UI 验收截图，Dataset 同步实测 | 1–2 天（依赖 key/主机） |
| E3 | DeepEval 进 CI+codex24 固化+nightly 抽跑 | 一次故意劣化变更被门禁拦下（演示证据） | 2–3 天 |
| E4 | 失败归因落表+聚合+回流候选 | 一周真实失败样本归因分布+至少 5 条回流 golden | 2 天 |

### 3.8 风险与回退

Langfuse 自托管重栈拖垮试用机→部署分级，本地双写保底，观测永远不阻塞主链路（异步上报、失败丢弃计数）；LLM 裁判中文不可信→先人工 Gold 校准 κ≥0.8 才放大，确定性项硬门禁不依赖裁判；nightly credits 失控→抽跑+预算缰绳复用。

---

## 4. 亮点二：Agent 个人记忆

### 4.1 定位

> 决策记忆闭环：记住决策、跟踪结果、反哺下一次。记忆不是聊天记录仓库，而是商家经营经验的资产负债表——每条经验有出处、有置信度、有有效期、经结果验证才配被引用。

### 4.2 三层记忆架构

```mermaid
flowchart TB
    subgraph L1["工作记忆（会话内）"]
        TH[thread 摘要+近轮历史<br/>Codex resume/注入]
    end
    subgraph L2["商家画像记忆（跨会话）"]
        PROF[偏好/成本/类目/话术风格<br/>merchant_memories 六类]
        MEM0[Mem0 旁路<br/>非结构化事实抽取+语义召回]
    end
    subgraph L3["决策经验记忆（差异化本体）"]
        DEC[(decision_records<br/>决策/假设/预期/审批)]
        OUT[结果回填<br/>经营数据定时对账]
        EXP[验证过的经验<br/>置信度+有效期]
        DEC --> OUT --> EXP
    end
    TH --> RUN[Codex 任务运行]
    PROF --> RUN
    MEM0 --> RUN
    EXP -->|带出处注入| RUN
    RUN -->|终结沉淀| PROF
    RUN -->|登记决策| DEC
    RUN -->|审批信号| PROF
```

### 4.3 数据模型

自研本体 `decision_records`（canonical truth，PG）：
`decision_id / owner_id / run_id / artifact_id / 场景（选品/上架/客服/定价/营销）/ 上下文快照（证据引用 ids）/ 假设 / 动作 / 审批记录（批准/驳回/编辑/auto）/ 预期指标 / 观察窗口 / 实际结果（定时从经营数据回填）/ 归因置信度 / 经验教训 / 有效期 valid_from-valid_until / superseded_by / status（待观察/已验证/已证伪/已过期）`

配套改造：
- `cases/hypotheses/review_predictions` 补 `run_id/artifact_id` 外键，与 decision_records 打通（存量按商品名尽力回填，标注置信度）。
- owner 键统一为 users.id（文本 owner 做映射迁移），`merchant_cost_configs/playbooks/cases` 补 owner_id（存量归默认商家）。
- `knowledge.embed_text` 补齐（复用 fastembed bge-small-zh-v1.5），`merchant_memory_vectors` 真正启用，`recall_method` 标注修正为实测口径。
- Mem0 事实与决策表双写、单向以决策表为准；Mem0 只存非结构化偏好/经验事实，metadata 带 owner/场景/来源 run。

### 4.4 关键流程

1. **召回注入**（任务开始）：core 画像常驻 + 场景相关经验（仅 status=已验证 且未过期）+ Mem0 语义召回，组装为「商家记忆」上下文段注入 prompt，每条带出处（「依据：你 12-10 否决过同类低毛利品」「依据：上次同类选品 14 天实际毛利 X」）；注入事件落 `memory.recalled`（复用旧路径事件名，前端契约不变）。记忆标注为上下文非证据，不进证据硬门（quality_scope 区分）。
2. **会话连续性**：Codex thread resume 优先，不可用时注入 thread 摘要+近 2 轮（复用 `thread_summaries`），多轮追问不再失忆重开。
3. **沉淀**（任务终结）：verified 结论/审批信号（驳回理由→rejected、编辑内容→preference、auto 批准不沉淀偏好）/用户纠正，经 `should_write_memory` 门槛写入；敏感字段拦截沿用；每条带 source_run_id+confidence。
4. **结果回填与经验验证**（定时任务）：观察窗口到期后从经营数据（订单/退款/毛利）回填实际结果，与预期对账→经验 status 流转（验证/证伪），置信度按样本量与偏差更新；过期经验自动失效不删除（借 Graphiti 时序模型）。
5. **可查可删可纠正**：管理后台记忆页（画像/经验/决策三视图，借 Letta MemFS 可检视思想）——商家能看到 Agent 记住了什么、为什么、依据哪次决策，一键纠正/删除/禁用，全部审计留痕。

### 4.5 接点

审批桥决策落库点挂记忆信号；MCP 只读工具 `memory.search` 经硬门入账（标注非证据）；成本账本 compare_runs 量化记忆收益（同题有/无记忆对照）；评测侧新增记忆 suite（仿 golden_retrieval：召回精度/沉淀正确率/污染检测）。

### 4.6 指标与验收门

| 指标 | 基线 | 目标门 |
|---|---|---|
| 默认引擎记忆召回/沉淀覆盖 | 0%（未接） | 100% run 注入+终结沉淀判定 |
| 会话连续性 | 失忆重开 | 多轮追问引用上轮结论，重复取证 credits 下降可测 |
| 决策登记率 | 无 run 外键 | 审批通过的写决策 100% 登记 decision_records |
| 结果回填率 | 人工按商品名 | 窗口到期自动回填≥90%（数据可得口径） |
| 经验引用质量 | 无 | 注入经验 100% 带出处+置信度；证伪经验零注入（测试断言） |
| 记忆评测 | 9 个单测 | 记忆 suite 进 nightly，召回精度/污染率有基线分数 |
| 记忆收益 | 未量化 | 同题对照：credits 与结论质量有/无记忆差值入证据 |

### 4.7 分期

| 期 | 内容 | 关卡 | 工作量 |
|---|---|---|---|
| M1 | Codex 接记忆：召回注入+thread 连续性+终结沉淀+embed_text 补齐 | 真实三例（选品/客服/复盘）记忆注入可见、沉淀落库、向量召回实测 | 3–4 天 |
| M2 | decision_records+run 外键+审批信号沉淀+owner 统一 | 审批决策全登记，存量回填报告 | 2–3 天 |
| M3 | 结果回填定时任务+经验验证/失效+管理后台记忆页 | 一条真实决策走完登记→回填→验证→再注入全闭环截图 | 3 天 |
| M4 | Mem0 旁路接入+中文抽取质量验证+记忆评测 suite | 中文样本抽取准确率报告，suite 基线分数 | 2–3 天 |

### 4.8 风险与回退

记忆污染（错误沉淀反哺）→写入门槛+置信度+仅验证经验注入+可纠正删除+污染评测，五重防线；Mem0 中文抽取差→M4 先验证后放大，不达标则只用自研正则+结构化沉淀，Mem0 可整层摘除不影响本体；结果数据不可得（无真实店铺数据时）→回填标注「数据未连接」诚实空状态，闭环先在试用数据验证；owner 迁移串户→迁移脚本+双读校验+回滚快照。

---

## 5. 总分期与顺序

| 顺序 | 期 | 理由 |
|---|---|---|
| 1 | E1 观测接 Codex | 先让默认路径可见，后面所有收益才可量化 |
| 2 | M1 记忆接 Codex | 补会话连续性与召回，立刻改善实测体感 |
| 3 | E3 评测门禁 | 变更有门禁，后续改造不回退质量 |
| 4 | M2+M3 决策闭环 | 差异化本体，依赖 M1 沉淀与 E1 观测 |
| 5 | E4 归因闭环 + M4 Mem0 | 闭环收口与旁路增强 |
| 6 | E2 Langfuse 真实连通 | 依赖 key/主机，可并行等待 |

总工作量估计 15–20 个工作日（单线），E/M 两线可并行压缩。全部关卡沿用既有纪律：OpenSpec 先行、真实 PG 全量、截图验收、CI 三绿、主页数字同步。

## 6. README / 面试叙事要点

- 头部双亮点：**「可证明的可靠性」**（24/24 verified、golden 门禁、失败归因闭环、credits/verified 成本账本）+ **「决策记忆闭环」**（记住决策→跟踪结果→验证经验→反哺，带出处与置信度）。
- 架构图新增观测与记忆两层；数字只放实测（评测分数、归因分布、记忆命中/收益对照），不放愿景数字。
- 面试讲述线：为什么不用现成记忆框架承载闭环（事实条 vs 决策结构）、为什么确定性门禁与 LLM 裁判分离、中文裁判校准 κ、观测不侵入主链路的事件订阅设计、记忆污染五重防线。
- 诚实标注：Langfuse 真实连通状态、Mem0 中文抽取验证结果、结果回填的数据可得口径。

## 7. 待 sang 拍板

1. 分期顺序与是否两线并行（建议 E1+M1 先行）。
2. Langfuse 路线：云端 key（快）vs 自托管（数据不出商家，栈重）vs 先本地观测面板、Langfuse 后置。
3. Mem0 是否接受旁路定位（M4 再定也可，先跑自研闭环）。
4. nightly 真实抽跑 credits 预算上限（建议 8 题/晚约 80 credits）。

---

## 8. E1+M1 实施记录（2026-12-22）

### 8.1 E1 观测接 Codex（已实施）

- 新增 `backend/app/codex_kernel/observability_adapter.py`：终态 codex run
  事件消费为本地 trace span 树 + scores + 五指标双写（幂等替换）、
  `agent_evidence.data_time` 加列回填、`v_run_cost` 成本统一视图、
  后台轮询追赶（失败隔离不阻塞主链路）；Langfuse 有 key 终态上报一次，
  无 key 本地落盘并诚实标注未连通（`not_configured`）。
- 管理后台观测面板：`GET /api/observability/panel`（admin-only）+
  前端面板卡（零裸 JSON）。
- 试用栈已有 run 离线回放（零 credits）：观测覆盖率 **90/90 = 100%**、
  `data_time` 6535/6535 = 100%、credits/verified 3.9059（verified 12 个）、
  五指标聚合（成功率 0.8333 / 幻觉率近似 0.1444 / 延迟 P50 80ms·P95
  30821ms 事件间隔口径 / 结构化校验失败率 0.1833 / 单次成本 4.2788
  credits）；证据过期（>24h）95.01% 如实呈现。证据：
  `backend/evidence/e1-codex-observability/`。
- OpenSpec：`openspec/changes/archive/2026-12-22-e1-codex-observability/`
  （归档时 tasks 全勾，认代码+测试证据）。

### 8.2 M1 记忆接 Codex（已实施）

- 新增 `backend/app/codex_kernel/memory_adapter.py`：召回注入 prompt 组装
  （core 常驻+场景相关、每条带出处、上下文非证据段首、`memory.recalled`
  事件）、thread resume 优先/回退标注+摘要与近 2 轮注入、终结沉淀
  （verified 结论/驳回→rejected/编辑→preference/auto 不沉淀偏好、
  `source_run_id`+confidence、`memory.sedimented` 事件）。
- `knowledge.embed_text` 补齐（fastembed bge-small-zh-v1.5 单例），
  `merchant_memory_vectors` 真启用：pgvector 余弦融合关键词排序、存量
  惰性回填、`recall_method` 实测标注；语义查询实测首位命中否决记忆
  （score 0.6809，vector+keyword）。
- 真实三例（选品/客服/复盘）+ 多轮追问：每例注入 13 条、沉淀落库、
  选品结论显式使用记忆进价并标注待确认、客服草稿未发送待审批；
  credits 全程 33.237（含 Critic 打回链缺陷两次复验 4.743，超 30 目标
  原因如实记录）。证据：`backend/evidence/codex-memory-m1/`。
- OpenSpec：`openspec/changes/archive/2026-12-22-codex-memory-m1/`。

### 8.3 未做/遗留（诚实标注）

- E2 Langfuse 真实连通（待 key/主机）、E3 评测门禁进 CI、E4 归因闭环、
  M2/M3 决策闭环、M4 Mem0 旁路均未实施，仍按 §5 分期。
- 存量记忆长尾噪声治理归 M2/M3 记忆页；客服草稿待 sang 审批决定后
  补沉淀真实信号。
- 全量测试数字已同步 CI 实测口径（性能基线重测轮 CI #132 2,044/18/0、coverage-gate #47 81.55%），E4+M3 轮本地真实 PG 2,026/16/0 并列标注；E3+M2 轮 CI #121 1,996/18/0、81.56%，E1+M1 轮 CI #117 1,970/18/0、81.57% 为历史口径。


## 9. M2 决策记忆记录实施记录（2026-12-23）

- 范围（sang 确认，略扩于 §4.7 M2）：decision_records 本体（§4.3
  全字段）+ 审批落账（桥 elicitation accept 与草稿
  approve_and_execute 两点，含 auto 标注，approval_id 幂等，失败
  隔离计数）+ 结果回填接口（单条/到期 sweep，数据未连接诚实空
  状态，过期失效不删除）+ 管理后台决策/记忆页（可查出处/置信度/
  有效期、可删可纠正、审计留痕，零裸 JSON）；M3 反哺注入不在本批，
  `injectable_experiences` 接点已备（仅已验证且未过期，证伪零注入
  测试断言）。
- 存量回填：cases/hypotheses/review_predictions 补
  run_id/artifact_id/link_confidence/link_basis，尽力回填标注置信度
  （1.0/0.95/×0.9 继承/0.6 商品唯一匹配，歧义不猜），回填报告
  接口+管理页按钮；试用栈真实存量由集成线部署后触发（幂等）。
- 测试：本线 13 条 SQLite+PG 15434 独立库均绿，相关回归
  （memory/cases/p1_domains/review/审批子集）绿；前端构建 grep
  localhost:8000 为空；截图 docs/screenshots/v29-e3-m2/（本地验收
  种子数据标注）；证据 backend/evidence/decision-memory-m2/。
  真跑 credits 0。
- 遗留：M3 注入本体、owner 键统一、（sweep 定时挂载已由集成线关闭，见 §11）
  预期指标结构化提取覆盖（草稿未给预期时明示无法判定）。
- OpenSpec：`openspec/changes/archive/2026-12-23-decision-memory-m2/`
  （validate --strict 通过，集成线已归档，见 §11）。

## 10. E3 评测门禁实施记录（2026-12-23）

- DeepEval 4.3.7（Apache-2.0）薄适配 `backend/app/eval/deepeval_adapter.py`：
  原生 ToolCorrectness + 自定义 BaseMetric（计划遵循/工具白名单），
  确定性裁判桩 `judge_calls=0` 零 credits；未安装时同口径本地计算
  并诚实标注。独立依赖 `backend/eval/requirements-deepeval.txt`，
  不进产品 requirements；CI 可安装性实测（venv 约 107s/202MB）。
  中文 rubric LLM 裁判 env 可换端点，Gold14 κ≥0.8 才可作门禁，
  真实裁判 κ 待 key（已知缺口）。
- codex24 固化：`backend/eval/codex24.jsonl`（24 任务+期望门槛+
  P1c 基线）+ `codex24_replay.jsonl` 录制回放 + `eval_suites.json`
  注册表（基线提交 d9cc901；verified 24/24、credits 238.326）。
- 回归门禁 `backend/app/eval/gate.py` 三段零 credits（确定性全跑+
  codex24 回放+DeepEval 金标子集）；故意劣化演示被拦（退出码 1、
  release blocked），证据 `docs/eval/e3-eval-gate-evidence-2026-12-23.md`
  与 `e3-gate-green.json` / `e3-gate-degrade-blocked.json`。
- nightly 抽跑 `backend/app/eval/nightly.py`（轮转 8 题、80 credits
  缰绳，默认·待确认）未真跑；workflow `eval-gate.yml` /
  `eval-nightly.yml` 本地文件待网页补传（不走快照推送）。
- 新增测试 `test_eval_gate_e3.py` 11 项。OpenSpec 归档见 §11。

## 11. E3+M2 集成收口记录（2026-12-23）

- sweep 定时挂载：复用现有 automation 调度器新增 `decision_sweep`
  任务（默认 6h、`DECISION_SWEEP_INTERVAL_S` 可调，默认·待确认；
  开关 `AUTOMATION_DECISION_SWEEP`），run_once 失败落 failed 日志
  隔离、sweep 内单条回填失败逐条计数不中断整轮；health 与管理端
  工作流标签同步。§9 遗留「sweep 定时挂载」至此关闭。
- OpenSpec 归档：`openspec/changes/archive/2026-12-23-e3-eval-gate-deepeval-codex24/`
  与 `openspec/changes/archive/2026-12-23-decision-memory-m2/`
  （tasks 全勾，认代码+测试证据）。
- 本地真实 PG 全量分片（15434 独立库、-n 2、--timeout=180，
  152 个测试文件分 7 片）：**1,998 passed / 16 skipped / 0 failed**
  （首轮整跑因运行时重启中断于 60%，改分片断点续跑；chunk1 暴露
  pgvector 扩展落入业务 schema 致备份恢复失败，修复为
  `CREATE EXTENSION vector WITH SCHEMA public` 后单测复绿）。
- 试用栈部署：backend 重启生效，health `decision_sweep=true`，
  前端构建 grep `localhost:8000` 为空，管理页含「决策与记忆」。
  存量回填真实执行（幂等）：cases 95 行 linked_run 66（69.47%）、
  linked_artifact 48、unlinked 29（歧义 18 不猜）；
  hypotheses/review_predictions 存量 0；decision_records 存量 0
  （试用栈尚无新审批落账，诚实口径）。报告：
  `backend/evidence/decision-memory-m2/trial-backfill-report-2026-12-23.json`。
  sweep 经 automation run_once 真跑 success 落日志。

## 12. E4+M3 集成收口记录（2026-12-23，第三批）

- 前端默认白色背景（sang 2026-12-23 约束，长期有效）：工作台
  `frontend/src/codex-workbench/CodexWorkbench.tsx:211` 主题默认
  `light`（localStorage 无值回退 light），深色仅可选主题；管理后台
  全局 `--background: 210 40% 98%` 近白、card 纯白，新组件
  `bg-white`。后续所有前端页面默认白底，深色不得作为默认态。
- E4 失败归因：规则引擎 `observability_attribution.py` + admin
  router + AttributionPanel，observability_adapter 终态挂钩；
  试用栈部署后 backfill 真实落表 80 行（扫描终态 codex 运行 95，
  结论 51/工具 16/证据 10/拆解 3/意图 0/未知 0），二次触发
  幂等一致（80/95 不变）；回流 golden 候选 8 条
  `backend/eval/attribution_candidates.jsonl`（pending_review，
  人工审核才入正式集）。模型归因默认关（零 credits 明示）。
  证据 `backend/evidence/e4-attribution/`，新测试 19 条。
- M3 决策反哺注入：仅已验证未过期未删除未 superseded 经验注入
  （证伪/过期零注入），auto 降权 0.35、人工纠正降权 0.2 并标注，
  注入段明示「历史决策参考（非证据）」带出处/置信度/有效期；
  Codex 与旧路径双接线，注入落 `decision_injections` + 审计。
  owner 键统一 `owner_keys.py`（canonical=users.id 文本）：试用栈
  dry-run 无未映射后执行迁移 2,154 行（batch
  `ownermig_b0be8b0fe8c0`，双读校验 pass，逐行快照可按 batch
  回滚；merchant_cost_configs/playbooks/cases 补 owner_id 存量归
  默认商家）。后台「决策与记忆」三页签（决策/注入记录/owner
  迁移）。证据 `backend/evidence/decision-memory-m3/`，新测试 9 条。
- 试用栈真实决策闭环补证（owner 真实任务，预算封顶 12 credits/
  run，系统 settled 计量 0、Qoder 实际消耗不可得诚实标注）：
  run_030d3ae4a7174415 客服草稿经 elicitation+草稿/写提案人工
  审批登记决策 dec_4ec0801a01d14621（owner canonical=2）→
  预期指标纠正补登 + 人工实际录入回填判定已验证（置信度 0.85）
  → 新任务 run_ae4d41dbe7d34e06 注入 1 条历史决策参考
  （dinj_33be558dbce64845，纠正降权标注，score 0.77），管理页
  注入记录接口可见。诚实口径：实际结果为人工验收录入（真实
  店铺数据未连接）；判定口径仅销售类指标，客服满意度无判定项；
  draft_publish 审批动作不支持（publish_draft 422 保留待处理）
  为已知缺口，写提案审批路径可完成闭环。
- 冲突核查：两线共享增量（main.py router、observability_adapter
  挂钩、AdminPages、api.ts、eval/runner MODULE_MAP、
  agent_supervisor plan.scope decision_citations）合并无冲突；
  OpenSpec 双 change validate --strict 通过后归档
  `openspec/changes/archive/2026-12-23-e4-failure-attribution/` 与
  `2026-12-23-decision-memory-m3-feedback-injection/`。
- 前端构建绿，grep dist/assets `localhost:8000` 为空；截图
  `docs/screenshots/v30-e4-m3/` 共 5 张（e4-01/02、m3-01/02/03，
  白底默认态，二进制网页补传）。
- 本地真实 PG 全量分片（15434 独立库 UTF8、-n 2、154 文件 7 片）：
  FULLRESULT
- 遗留：Langfuse 待 key、M4 Mem0/语义召回、E4 模型归因待 key、
  意图环节无真实样本、runs owner_id 仍 username 口径（记忆/决策
  域已桥接 canonical）、注入收益量化待评测线记忆 suite。
