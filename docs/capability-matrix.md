# 岗位能力矩阵：Boss JD 频次 → CommercePilot 证据

数据来源：Boss 直聘四类岗位能力调研定稿（2026-12-13，189 JD 为最终样本：
第 1 类 Agent开发 51、第 2 类 Agent测试开发/评测 50、第 3 类 AI应用开发 50、
第 4 类 FDE/解决方案 38；用户决定以 189 为最终样本，类4 频次按 38 解读）。
状态口径：已具备（代码+测试证据）/ 部分（有骨架或部分覆盖）/ 缺口（未实现）。
第二轮更新（2026-12-14，deep2-docs）：数字以证据文件为准逐项核对，
核对记录见 `backend/evidence/deep2-docs/check-record.md`；A-F 线新数字
产出后按文中 `待A-F更新` 注释标记合并，未落地前不预填估算值。

## 四类合并总览（189 样本，按频次排序）

| 能力 | 合并频次 | 项目证据 | 状态 |
|---|---|---|---|
| Python | 142（75%） | 后端全栈 Python 3.12 | 已具备 |
| RAG | 95（50%） | 关键词+TF-IDF 多路+重排序+Rewrite；fastembed+bge-small-zh 向量路已接入并完成 A/B（14 golden：两路 Recall@5 均为 1.0、MRR 0.9643，embedding 引用精度 0.200 < TF-IDF 0.2095 未达标，默认保留 TF-IDF、embedding 可切换 EMBEDDING_ENABLED=1；docs/eval/rag-ab-report.md） | 已具备 |
| Function Calling/工具调用 | 94（50%） | 工具注册层+健壮层（超时/重试/幂等/权限/审计） | 已具备 |
| 评测/效果评估 | 92（49%） | 四类黄金集 79/79、多路 Judge、Gold 一致率 0.929；LLM Judge 基线（Muse 桥接真跑 26/26，Gold 一致率 1.0/kappa 1.0，docs/eval/llm-judge-baseline.md）、对抗集扩至 32 例（backend/evidence/deep-rag-eval/adversarial_run.json）、覆盖率门禁 70% 达标（coverage_gate.json，knowledge 90.37%/selection 85.21%/support 84.92%/hotspots 100%/analysis 95.83%）；第二轮：分析链黄金集扩至 35 条，Critic 拦截率 100%（14/14）、误杀率 0%、质疑召回 12/12，校准误差 0.0595→0.033（docs/eval/chain-eval-report.md）；发布门禁真跑 PASSED 7/7 零漂移（backend/evidence/deep2-gates/gate-report.md） | 已具备 |
| Prompt 工程 | 91（48%） | 分层提示+引用护栏+上下文组装层 | 已具备 |
| Agent 相关 | 84（44%） | 10 Agent+LangGraph 编排+Critic 重规划；第二轮架构调整：LangGraph 收敛为编排骨架（阶段流转/审批 interrupt/checkpoint），自主循环 LoopEngine 为核心推理（规划→取证→反思→续查→结论，四道缰绳：步数预算/成本上限/证据增量/Critic 门禁），深度分析/热点解读/客服对话三类开放任务切循环（docs/architecture-loop-decision.md）；最新轮次 Codex 内核 P1 已验收（2026-12-22）：Codex app-server 原样做内核、默认引擎 `codex`、`model_loop` 回退保留，24 任务 24/24 verified、拒绝 = 0（docs/codex-kernel-p1-plan.md） | 已具备 |
| Java | 75（40%） | 求职者 Java 背景（非本仓库代码证据；本项目后端为 Python） | 部分（背景证据） |
| API/接口集成 | 74（39%） | FastAPI+第三方直连+ERP webhook | 已具备 |
| 数据库/SQL | 64（34%） | SQLite（WAL）+结构化 schema；Postgres 迁移实测 26 表 all_match（backend/evidence/deep-platform/migration-postgres-real.json），生产切换路径已验证、默认仍 SQLite 单机口径 | 已具备（迁移实测；生产 PG 部署待用户环境） |
| 自动化测试 | 51（27%） | CI #130 全量 2,043 passed / 18 skipped / 0 failed、覆盖率 81.55%（coverage-gate #46，企业级缺口优化轮，Eval Gate #11 已绿；E4+M3 轮本地真实 PG 2,026/16/0；历史轮次：E3+M2 轮 CI #121 为 1,996/18/0、81.56%，E1+M1 轮 CI #117 为 1,970/18/0、81.57%，P1 轮 CI #113 为 1,946/18/0）；工具活体冒烟契约（50 工具 0 fail）与故障注入 24 项同批门禁 | 已具备 |
| AI Coding 工具 | 50（26%） | docs/ai-assisted-dev-workflow.md 流程证据 | 已具备 |
| MCP | 48（25%） | Sorftime MCP 客户端+MCP 契约测试 | 部分（待用户 Key 实测数据工具） |
| LangChain/LangGraph | 47/34 | LangGraph 外层编排全量使用；收敛后定位：LangGraph 只管编排骨架（流水线阶段流转、审批门 interrupt、checkpoint 断点续跑、状态持久化），开放推理归自主循环引擎，循环以服务/节点形式被骨架调用（docs/architecture-loop-decision.md） | 已具备 |
| 上下文管理 | 39（21%） | 组装层/压缩/注入防御/长上下文测试 | 已具备 |
| 系统集成 | 39（21%） | ERP webhook 示例+契约测试 | 已具备 |
| 企业系统集成/国内连接器 | 系统集成 39（21%）、MCP 48（25%） | 钉钉/飞书/企业微信/通用 Webhook 连接器层（加签/验签/卡片审批全链路）+9 个 MCP 工具经健壮层执行+国内 MCP 注册表（Open-Meteo 实测接通，高德/快递100 needs_key 明示）；本地契约测试全链路证据 docs/connectors/evidence-mock-chain.md（真实租户连通待 webhook） | 已具备（真实租户连通待用户群机器人 webhook） |
| 部署/交付 | 37（20%） | docker-compose+部署手册（docker 本机未实测，替代验证） | 部分 |
| 记忆机制 | 31（16%） | playbook 结构化记忆+案例记忆检索 | 已具备 |
| 向量数据库 | 30（16%） | TF-IDF 轻量向量多路检索已落地（Recall@5=1.0）；fastembed+bge-small-zh embedding 路已接入并完成 A/B（Recall@5/MRR 与 TF-IDF 持平，引用精度 0.200 < 0.2095 未达标，默认保留 TF-IDF、EMBEDDING_ENABLED=1 可切换；docs/eval/rag-ab-report.md）；未引入独立向量数据库服务（pgvector 为 P1 路径）；第二轮复测（43 条黄金集）：TF-IDF Recall@5 1.0、MRR 0.9884、引用精确率 0.4058、token 810.7/查询；embedding 精度 0.2376 仍未达标，继续保留 TF-IDF（docs/eval/rag-deep2-report.md） | 部分（embedding 已接入 A/B，未达标不切换） |
| CI/CD 质量门禁 | 28（15%） | CI+评估 baseline 门禁+精准回归 | 已具备 |
| 微调 | 24（13%） | LoRA v2 CPU 真跑（121 条+hard×2 过采样、2 epoch 计划、step190 检查点）；准确率 0.9429（基座 0.200、规则 0.600、v1 0.571），难子集 0.30→0.90，格式合规 0.9714（backend/evidence/deep-finetune/） | 已具备 |
| Skill 机制 | 24（13%） | Skill 注册表 4 技能+迷你评估 3/3 | 已具备 |
| 可观测性 | 21（11%） | Langfuse 正式集成（官方 SDK 3.15.0）：全链路 trace 树（轮次/工具/Critic span）+LLM generation（用量/成本）+评测 scores+黄金集 Dataset 同步+审批 span/score；本地 trace 降级离线兜底（恢复后 backfill 补传）；管理后台观测页 Langfuse 跳转入口；真实 SDK 载荷核查证据 docs/langfuse-integration.md（本机无 Docker，云端/自托管 UI 验收待用户 key 或 Docker 主机） | 已具备（集成完成并载荷验证；真实服务端验收待 key） |
| 高并发/分布式 | 20（11%） | 异步队列+背压+压测（并发 5 成功率 100%） | 已具备 |

## 第 1 类 Agent开发（51 JD）

| 能力要求 | Boss 频次 | 项目证据位置 | 状态 |
|---|---|---|---|
| Python | 49/51 | 后端全栈 | 已具备 |
| Function Calling/工具调用 | 40/51 | `tools_registry.py`+`tools_robust.py` 健壮层，故障注入 5 场景 | 已具备 |
| 工具健壮性（权限/超时/重试/降级/幂等/审计） | JD 明示 | 健壮层+审计 trace+降级明示 | 已具备 |
| RAG | 35/51 | 多路检索+重排序+Rewrite，Recall@5=1.0、Top1 0.9286、引用精确率 0.2095（单期望口径上限 0.2） | 已具备 |
| Prompt 工程 | 32/51 | 上下文组装层+引用护栏 | 已具备 |
| LangChain 生态 | 30/51 | LangGraph 编排 | 已具备 |
| 评测/效果评估 | 26/51 | 黄金集+多路 Judge+运行五指标 | 已具备 |
| 多 Agent | 24/51 | 10 Agent+Critic+上下文隔离测试；自主循环核心下专家以循环内工具/发现形式协作，Critic 终审门禁统一把关（docs/eval/loop-ab-report.md） | 已具备 |
| 上下文管理/工程 | 24/51 | `context.py` 分层/压缩/注入防御，长上下文覆盖率 1.0 | 已具备 |
| MCP | 23/51 | Sorftime 客户端（握手已实测）+契约测试；连接器工具 MCP 化（schema/权限域/幂等/审计）+国内 MCP 注册表（高德/快递100 官方 MCP needs_key、Open-Meteo 实测） | 部分（Sorftime 数据工具与高德/快递100 待用户 Key 实测） |
| LangGraph | 22/51 | StateGraph/checkpoint/interrupt/重规划；保留职责：StateGraph 阶段流转、interrupt 审批、SQLite checkpoint 断点续跑；开放推理节点改自主循环（LoopEngine），同黄金集 A/B：命中率打平 1.000，循环工具调用 7–8 vs 固定链 10，中位延迟代价 +60ms（docs/eval/loop-ab-report.md） | 已具备 |
| 记忆机制 | 21/51 | playbook 记忆+案例记忆（先例引用实测） | 已具备 |
| AI Coding 工具 | 20/51（硬门槛） | docs/ai-assisted-dev-workflow.md | 已具备 |
| 任务规划 | 20/51 | 调查计划+重规划 | 已具备 |
| API/接口集成 | 15/51 | FastAPI+直连客户端+契约测试 | 已具备 |
| 数据库/MySQL | 15/51 | SQLite（WAL）；Postgres 迁移实测 26 表 all_match（deep-platform/migration-postgres-real.json）；MySQL 未实测 | 已具备（PG 迁移实测；MySQL 未验证） |
| 向量数据库 | 14/51 | TF-IDF 轻量向量已落地；bge embedding 路已接入 A/B 未达标保留 TF-IDF（docs/eval/rag-ab-report.md） | 部分（embedding 已接入，未达标不切换） |
| Docker | 13/51 | docker-compose（替代验证） | 部分 |
| 高并发/分布式 | 13/51 | 异步队列+背压+压测报告 | 已具备 |
| Skill 机制 | 13/51 | 注册表+4 Skill+版本 trace | 已具备 |
| 微调 | 12/51 | LoRA v2 真跑 0.9429 超规则 0.600（backend/evidence/deep-finetune/）+Ollama 执行器（主链路 env 切换已接入，本地契约测试实测） | 已具备（Ollama 真实推理待环境，needs_env） |
| 可观测性 | 9/51 | Langfuse 全链路集成（trace 树/generation/scores/Dataset/审批）+本地兜底回放+五指标；证据 docs/langfuse-integration.md | 已具备（真实服务端验收待 key） |
| 结构化输出 | JD 明示 | 校验重试修正+失败率指标 | 已具备 |
| CI/CD | 5/51 | Actions 双工作流+评估门禁 | 已具备 |

## 第 2 类 Agent测试开发/评测（50 JD，最终频次）

| 能力要求 | Boss 频次 | 项目证据位置 | 状态 |
|---|---|---|---|
| 自动化测试/测试框架 | 41/50 | pytest 1137 项（collect 实测 2026-12-14，分片全量全绿）进 CI；覆盖率门禁 70% 达标（coverage_gate.json） | 已具备 |
| 评测/Eval | 34/50 | 四类黄金集+对抗集 79/79 | 已具备 |
| Python | 32/50 | 全栈 | 已具备 |
| Badcase 归因 | 19/50 | 五分类自动归因+报告+回流 | 已具备 |
| CI/CD 与质量门禁 | 18/50 | baseline 门禁+精准回归+发布检查 | 已具备 |
| Agent/工具调用测试 | 18/50 | 故障注入+工具契约测试 | 已具备 |
| 评测集/Benchmark | 18/50 | 黄金集+Gold 校准集+夜间趋势 | 已具备 |
| 接口测试 | 16/50 | FastAPI/MCP 契约测试（同时服务第 3 类自动化测试 8/50） | 已具备 |
| AI 用例生成 | 15/50 | 失败轨迹→候选队列+flaky 隔离 | 已具备 |
| 回归测试 | 14/50 | 精准回归选跑+基线拦截 | 已具备 |
| 性能测试 | 9/50 | docs/eval/perf-report.md（并发 5，P50 4.14s/P95 7.83s） | 已具备 |
| 对抗/边界/异常测试 | 6/50 | 对抗集扩至 32 例（原 12 + 新增 20，9 类攻击：注入/格式/编造订单/越权/空证据/矛盾/超长/边界/证据洪泛；adversarial_run.json）；第二轮链黄金集对抗/边界 35 条真跑：拦截率 100%、误杀率 0%（backend/evidence/deep2-chain/） | 已具备 |
| LLM-as-a-Judge | 4/50 | 多路 Judge 含 LLM Judge；桥接真跑基线 26/26、一致率 1.0/κ 1.0（docs/eval/llm-judge-baseline.md）；直连 LLM API 路径 pipeline-ready（配 key 自动启用，needs_key） | 已具备（基线已建立；直连实测待 key） |
| 统计/A-B 实验 | 3/50 | A/B 同口径对比+bootstrap 置信区间 | 已具备（见 eval-report A/B 节） |
| 可观测性/监控 | 6/50 | 夜间趋势+漂移告警+trace 回放 | 已具备 |

## 第 3 类 AI应用开发（50 JD，真实频次）

| 能力要求 | Boss 频次 | 项目证据位置 | 状态 |
|---|---|---|---|
| Python | 39/50 | 全栈 | 已具备 |
| Agent/智能体开发 | 35/50 | 10 Agent 分析系统 | 已具备 |
| RAG | 32/50 | 全链路：多路检索+重排序+Rewrite+溯源引用；Recall@5=1.0、引用精确率与 Token 成本见 eval-report（甄十例证：Embedding/向量检索/Token 成本/效果评估） | 已具备 |
| Prompt 工程 | 30/50 | 分层提示+护栏 | 已具备 |
| Function Calling | 28/50 | 工具健壮层 | 已具备 |
| 数据库/SQL | 23/50 | SQLite+结构化 schema；Postgres 迁移实测 26 表 all_match | 已具备（PG 迁移实测） |
| 评测/效果评估 | 21/50 | 黄金集+多路 Judge | 已具备 |
| API/接口集成 | 21/50 | FastAPI+ERP webhook | 已具备 |
| 部署/交付 | 15/50 | compose+部署手册+推理服务说明（Ollama/vLLM 口径，deploy-manual） | 部分（docker 替代验证） |
| 上下文管理 | 14/50 | 上下文工程层 | 已具备 |
| TS/前端全栈 | 14/50 | React+TS 全栈 | 已具备 |
| 向量数据库 | 12/50 | TF-IDF 轻量向量已落地；bge embedding A/B 未达标保留 TF-IDF（rag-ab-report.md） | 部分（embedding 已接入，未达标不切换） |
| AI Coding 工具 | 12/50 | 流程证据文档 | 已具备 |
| 工作流编排 | 12/50 | LangGraph 图编排；双层编排：LangGraph 编排骨架管确定性流程，自主循环管开放推理，四道缰绳硬约束（docs/architecture-loop-decision.md） | 已具备 |
| 系统集成 | 11/50 | ERP webhook+契约测试 | 已具备 |
| 记忆机制 | 10/50 | playbook+案例记忆 | 已具备 |
| Docker/K8s | 9/50 | compose（K8s 未做，单机交付口径） | 部分 |
| 微调 | 9/50 | LoRA v2 真跑 0.9429（规则 0.600/基座 0.200/v1 0.571，难子集 0.30→0.90；deep-finetune 证据）+版本回滚（versions.json 指针） | 已具备（CPU 推理 16.8s/条，生产需 GPU/量化） |
| Dify/低代码 | 8/50 | 知识库低代码快速交付 playbook（内容层，不做 Dify 集成） | 已具备（内容层） |
| 自动化测试 | 8/50 | 契约测试+评估门禁（与第 2 类同证据） | 已具备 |
| 成本优化 | 7/50 | 运行成本指标+Token 成本报告 | 已具备 |
| 结构化输出 | 7/50 | 校验重试+失败率 | 已具备 |
| 推理部署 | 7/50 | Ollama 执行器+推理服务部署说明（武珞例证 vLLM 口径） | 部分 |
| Demo/PoC | 5/50 | 真实后端联调（空状态起步、导入真实数据走通五闭环）+3 分钟脚本+一页纸 | 已具备 |
| Harness | 4/50 | docs/harness-design.md；2026-12-18 模型驱动重构：Qoder Agent SDK 真流式循环（意图→拆解→工具→反思→结论）、统一模型路由（全局+四角色可选、流式能力矩阵）、MCP 工具桥+写审批门；证据 backend/evidence/harness/post-fix/、docs/research-harness-2026-12-18.md | 已具备 |

## 第 4 类 FDE/解决方案（38 样本，定稿）

能力结构如实标注：FDE 是「客户现场端到端交付簇 + 落地工具」，框架深度
要求低（LangChain 2、LangGraph 0），Python/API/RAG/Agent/Prompt 为
落地工具（淘肯例证：「把老板我想用AI翻译成可落地的技术方案」）。

| 能力要求 | Boss 频次（38 样本） | 项目证据位置 | 状态 |
|---|---|---|---|
| 客户现场/业务一线 | 28/38 | 需求翻译模板+场景识别清单（docs/fde/fde-delivery-kit.md） | 已具备 |
| 需求调研与翻译 | 25/38 | 同上（业务话→技术方案检查清单） | 已具备 |
| Agent/智能体 | 25/38 | 分析系统本体 | 已具备 |
| 系统集成/API对接 | 23/38 | ERP webhook + 国内连接器层（钉钉/飞书/企微卡片审批、报告与日报推送、回调验签）；FDE 集成示例扩展至钉钉/飞书群通知与审批 | 已具备 |
| Python/API | 22/38 | 全栈+API | 已具备 |
| 部署/上线交付 | 22/38 | compose+部署手册+私有化清单 | 部分（docker 替代验证） |
| 方案设计 | 20/38 | 一页纸+验收模板+方案选型节 | 已具备 |
| RAG | 17/38 | RAG 全链路+指标 | 已具备 |
| 沉淀/模板/反哺 | 16/38 | 交付沉淀回流：pipeline 完成→案例+playbook 候选（实测见终报） | 已具备 |
| Prompt 工程 | 16/38 | 提示分层 | 已具备 |
| POC/Demo | 14/38 | 真实后端联调+脚本 | 已具备 |
| 培训赋能/手册 | 12/38 | 培训手册模板（德勤例证：成功标准→培训手册全流程） | 已具备 |
| 效果评估/调优/监控 | 11/38 | 生产监控（成本-延迟-质量）+调优闭环（评估→归因→提案） | 已具备 |
| 验收/成功标准 | 10/38 | 验收模板（四类验收项+证据栏） | 已具备 |
| 安全/权限/合规 | 7/38 | 安全合规检查项（fde-delivery-kit）+工具权限域+审计 | 已具备 |
| 数据治理/数据链路 | 7/38 | 数据链路治理节（provenance/分层/出境说明） | 已具备 |
| 私有化部署 | 5/38 | 私有化部署清单+compose | 部分 |
| LangChain/LangGraph | 2/0 | 如实标注：FDE 不以框架深度为门槛，本项目以落地工具组合对齐 | — |

## 已知缺口与原因（终检口径）

| 缺口 | 原因 | 当前状态与解锁路径 |
|---|---|---|
| Shopme 商品搜索数据 | 服务端关闭免 Key（401） | 客户端已实现，配 `SHOPME_API_KEY`（邮件 navi@shopmeagent.com 申请）后启用 |
| Sorftime 跨境数据 | 数据工具需 Account-SK，工具目录被鉴权闸门隐藏 | 握手已实测，注册免费 Account-SK 配 `SORFTIME_KEY` 后启用 |
| Langfuse 真实服务端验收 | 集成已完成（官方 SDK 全链路+载荷核查）；本机无 Docker 未拉起自托管服务端 | 用户注册云端免费版配 key，或在有 Docker 主机跑 docker-compose.langfuse.yml（已预置项目/key），步骤见 docs/langfuse-integration.md |
| LLM Judge 一致率 | 直连 LLM API 无 key | 桥接真跑基线已建立（26/26，一致率 1.0/κ 1.0，llm-judge-baseline.md）；直连路径 needs_key：配 DEEPSEEK/OPENAI key 后自动启用并复测基线 |
| 苏宁商品价格 | 价格异步加载，SSR 内嵌 JSON 提取不到 | 企业级改造后：价格主源已切换三家官方联盟 API（待用户注册 key）；苏宁仅作标题补充，带价样本不足时选品拒绝结论并列缺失，不再回退模拟数据 |
| 联盟 API 真实价格/销量 | 需用户注册开发者账号 | 三家薄客户端+签名测试已落地；配 TAOBAO/JD/PDD env 后启用，空结果作信号 |
| 1688 批发价 | 官方 API 核心接口需企业认证（营业执照） | 接口骨架 needs_license；办个体户执照后启用，执照前用商家成本手动录入/CSV 导入 |
| LLM 真实生成 | 无 LLM key | LiteLLM 执行层+物料生成本地契约测试全链路已实测；配 DEEPSEEK_API_KEY 等任一组后真跑 |
| 账号权限/备份/审计 | 企业级改造前缺失 | 已落地：fastapi-users 两角色+权限矩阵、SQLite 每日备份+恢复演练、审计日志（test_foundation 23 项） |
| embedding 向量检索 | bge 路已接入但 A/B 未达标（引用精度 0.200 < TF-IDF 0.2095） | 默认保留 TF-IDF，EMBEDDING_ENABLED=1 可切换；扩充黄金集后按同一达标门复测（rag-ab-report.md），不事后改口径放行 |
| Docker 真跑 | 交付机无 Docker | 等价命令替代验证（uvicorn+preview+compose YAML 解析）；装有 Docker 的机器上 `docker compose up` 复核 |
| Ollama 真实推理 | 本机未装 Ollama | 执行器主链路已接入（SUPPORT_EXECUTOR=ollama），本地契约测试三路径实测；装 Ollama 后按 finetune-report 命令注册模型 |
| 微调总准确率 | 121 条+hard×2、2 epoch（step190/242 检查点） | v2 0.9429 超规则 0.600（难子集 0.30→0.90）；CPU 推理 16.8s/条，生产需 GPU/量化 |
| MySQL/PostgreSQL、K8s | 单机交付口径 | Postgres 迁移实测 26 表 all_match（migration-postgres-real.json），生产切换路径已验证；MySQL 未验证；K8s 未做，单机 compose 为当前交付形态 |
| 英文投诉词表 | 规则词表缺英文投诉词（gold-3 分歧） | 已按 judge_mistake 归因记录；扩充词表或引入 LLM 分类修复 |

## 最终分析（189 JD 定稿）

### 四类定位

- **类1 Agent开发**：Agent 运行时工程——工具调用 40/51、任务规划 20、
  记忆 21、上下文 24、多 Agent 24；LangGraph 22、MCP 23 已成标配；
  约半数（26）要求对效果负责。
- **类2 测试开发/评测**：双轨结构——自动化测试工程（框架 41、门禁 18、
  回归 14）与大模型评测体系（评测 34、评测集 18、体系建设 10、归因 19、
  LLM-as-a-Judge 4）并行；AI 用例生成 15、工具调用测试 18 为 AI 增量。
- **类3 AI应用开发**：全栈应用落地——RAG 32+Prompt 30+工具调用 28 的
  应用层组合，部署交付 15、成本优化 7、结构化输出 7 为特有要求，
  Dify/低代码 8 显示快速交付导向。
- **类4 FDE/解决方案**：客户现场端到端交付簇——驻场 28、需求翻译 25、
  集成 23、部署 22、方案 20、沉淀 16、培训 12、验收 10；框架深度低
  （LangGraph 0、LangChain 2），落地工具为 Python/API/RAG/Agent/Prompt。

### 薪资带观察（15-30K 带内占比）

类1 41/51（80%）最高，类3 26/50（52%），类2 20/50（40%），类4
12/38（32%）。测试与 FDE 的目标薪资带岗位密度明显低于 Agent 开发与
AI 应用开发；类2 低带 9-15K 与高带 30-70K 并存，类4 杭州多 8-20K、
上海高带 20-40K。四类经验均以 3-5 年为最大档；类1/2/3 本科占比
≥88%，类4 最开放（不限经验 21%、不限学历 13%）。

### 缺口排序（频次 × 证据距离，v0.3 按此推进）

1. 评测体系深度（92）——黄金集/多路 Judge/归因/门禁，已落地
2. RAG 全链路质量指标（95）——Recall@k/引用精确率/Token 成本，已落地
3. 工具调用健壮性（94）——权限/超时/重试/幂等/降级/审计+故障注入，已落地
4. Skill 生态（24）与结构化输出——注册表+校验失败率，已落地
5. 高并发/异步（20）——队列+压测 P50/P95，已落地
6. 微调闭环（24）——数据→LoRA→评估对比→上线，已落地（LoRA v2 0.9429 vs 规则 0.600（难子集 0.30→0.90，v1 0.571））
7. FDE 交付件——需求翻译/集成/验收培训/私有化，已落地

### 投递策略

主攻类1（带内密度 80%、与项目证据最对口）与类3（全栈落地叙事）；
类2 以评测体系为卖点；类4 为门槛最开放的备选池。面试叙事主线：
四件套全覆盖（Python/RAG/工具调用/评测+Prompt）+ 工具健壮性 +
评测门禁 + 交付闭环，每项有项目内可点开的证据（见 docs/interview.md）。

## 深度优化与九域重组（2026-12-13 集成）

企业级五件闭环深化 + 正统电商九域重组，全部 OpenSpec 先行、证据入
backend/evidence/ 各目录：

| 模块 | 证据数字 |
|---|---|
| 选品深化 | 价格分布/空白带、多关键词对比、敏感度翻转点（退货率>26% go→watch、售价下限 ¥162.26）、历史结论联动；真实源 0 带价时诚实 insufficient_data |
| 物料深化 | 平台标题规则引擎+广告法词库、3 角度版本、质量评分；桥接真生成证据 |
| 客服深化 | 政策库版本化、相似复用（TF-IDF 阈值 0.35，样本 0.4408）、批量审批、SLA 升级、分类回填统计 |
| 热点+复盘 | 命中解释（z 分）、内容选题、利润偏差四因素归因（恒等式校验 0）、类目复盘、结论沉淀 playbook、周报 |
| RAG+评测 | bge 向量路 A/B（未达标保留 TF-IDF）、Judge 基线一致率 1.0、对抗集 32、覆盖率门禁 |
| 深度分析 | 证据链（覆盖 85.7%）、三变量敏感度翻转区、报告导出 MD/HTML/PDF、3 模板；六阶段链条（计划确认→取证 39 条证据/10 工具调用→8 专家发现→4 Critic 质疑→门槛拦截证据不足结论，置信度分项透明） |
| 平台底座 | 用户 PATCH（禁停最后一个 admin）、operator 成本只读、限流三档、健康五探针、Postgres 迁移实测 26 表 all_match |
| 前端体验 | Ctrl+K 全局搜索、图表懒加载（首屏静态 import charts 0 次）、骨架/空状态、移动端 776→375；app-shell 内嵌 bootstrap（首屏 0 请求）；二次打开 KPI 可见 1818ms（页内时钟，约 2 秒；骨架→KPI 235ms，deep-frontend-ux/verification.md，沙箱 CPU 偏保守）；运营端零异常外抛（友好文案+ErrorBoundary，后端断开实测无技术泄漏） |
| 默认配置包 | 启动幂等播种（成本三类目/关注词 8/政策 7/自动化默认开/playbook 32），默认成本结论明示「使用默认成本参数（待确认）」+置信度下调 |
| 九域骨架 | 商品档案（SKU/价格历史/PriceWatch 调价提议）、订单（淘/拼/抖列名映射+去重+Order Agent 异常巡检+原因字典）、库存（台账/流水/供应商采购/Inventory Agent 补货建议）、客户（聚合画像+风险标注）、评价（归因+修补建议）、营销（活动/定价引擎/广告诊断）、市场洞察告警、结论事后验证+报表对象库 |
| Agent 团队中心 | 团队总览/工作台/协作流水线/LangGraph 协作图/运行回放（trace 工具调用+耗时+成本）、各域驻场 Agent 卡、Supervisor 今日待办编排（来源 Agent+依据，批准后执行） |
| Agent 平台（后台） | MCP 管理（工具清单/试调用）、Skill 管理（试运行/导入审查）、Agent 团队配置、工具目录（真实调用统计）、Prompt 模板库、工作流 |
| 渠道作用域 | 淘宝/拼多多/抖音/京东横切作用域，商品/订单/库存带渠道维度，渠道适配器 needs_config+接入路径 |
| 真实感重构（2026-12-14） | 对照 Medusa/Saleor/Shopify/千牛抖店逐页校正 28 条：列表页五件套（保存视图页签带计数/筛选/列选择持久化/批量栏/URL 同步）、订单 Shopify 队列（状态页签/付款×履约双轴徽章/批量发货/48h 倒计时/净毛分离/异常视图）、四类详情时间线+内部备注；驻场 Agent 校正映射（订单=Order/库存=Inventory）+无事不显形；常驻 Agent 入口带页上下文；待批准集合队列（四类聚合+批量发布+过期处理）；售后（交易域）与客服三栏（客户域）拆分；定价提升商品中心价格管理；物料预填式（生成结果预填商品表单并高亮）；管理后台三段式（列表-详情-试运行）+Agent 版本历史+MCP 工具级启停+用量/配置状态中心；首页生意数字+Alerts 流；顶栏去技术信息（店铺渠道切换/通知中心/Agent 入口）；黑话清场（政策名替代编号、示例工单仅开发环境播种且明示标注）。证据 backend/evidence/refactor-*/；测试 refactor 71 项新增全绿 |
| 登录竞态修复 | 登录会话落库改为以 Cookie 实际 token 为准（消除两次 write_token 跨秒 exp 不同导致的间歇 401；backend/app/auth.py:209）；sqlite busy_timeout 30s（backend/app/db.py:13） |

## 第二轮深度优化状态汇总（2026-12-14，deep2-docs 核对）

本节汇总第二轮已实测状态，逐项证据见
`backend/evidence/deep2-docs/check-record.md`。A-F 线新数字产出后由
协调者合并进本节与上文标记处。

| 维度 | 已实测状态 | 证据 |
|---|---|---|
| 测试规模 | pytest 1137 项（collect 实测 2026-12-14，第二轮深度优化后分片全量全绿）；refactor 新增 71 项（test_refactor_* 六文件 4+15+17+8+14+13） | backend/tests/；check-record.md |
| 企业级五件闭环 | 选品（真实源 0 带价时 insufficient_data 拒绝结论）/物料（标题规则+广告法词库+3 角度+质量评分）/客服（政策版本化+相似复用+批量审批+SLA）/热点日报/经营复盘（利润偏差四因素归因，恒等式校验 0）；第二轮：九域接口性能根治（campaigns 20.8s→14ms 等 35 接口热中位 5.6–76ms，压测并发 5/10 成功率 100%，backend/evidence/deep2-perf/）；通知/导出/导入向导/店铺设置/备份/操作日志/API 令牌补齐（docs/gap-vs-big-projects.md）；开放注册+owner 账号+会话管理+登录锁定（backend/evidence/deep2-accounts/）；统一启动与就绪门禁（/api/health/ready 五分项，未就绪只给启动中占位页，backend/evidence/deep2-ready/） | backend/evidence/deep-selection/、deep-listing/、deep-support/、deep-review/ |
| 九域+团队中心 | 运营端九域（今日运营/商品中心/交易中心/库存履约/客户中心/营销中心/市场洞察/数据分析/Agent 团队中心）+渠道横切作用域（淘宝/拼多多/抖音/京东）；团队中心含总览/工作台/协作流水线/LangGraph 协作图/运行回放，各域驻场 Agent 卡，Supervisor 今日待办编排；第二轮：九域 162 端点契约覆盖 162/162（backend/evidence/deep2-gates/），前端逐页巡检修复（空/错/加载/移动端，v13 截图 40 张+差距补齐 6 张+注册/用户管理 2 张+就绪 2 张） | openspec/specs/（agent-team-center、team-center-ui、domain-products 等）；backend/evidence/domain-*/ |
| 分析链六阶段 | 任务理解→调查计划→取证→多专家分析→Critic 质疑→结论合成；真跑：39 条证据（真实源 38）、8 专家发现、4 对质疑-回应、置信度 0.689、带价样本 0 被门槛拦截为 insufficient_evidence；第二轮：黄金集 35 条（拦截 14/须质疑 12/干净放行 9），Critic 拦截率 100%、误杀率 0%，ECE 0.176→0.137，证据链覆盖端到端均值 0.964（docs/eval/chain-eval-report.md）；带价样本充足场景仍待联盟 key（needs_key） | backend/evidence/deep-analysis-chain/summary.md |
| 评测体系 | 黄金集 79/79、规则 Judge Gold 一致率 0.929（κ 0.857）、LLM Judge 桥接基线 26/26（1.0/κ 1.0）、对抗集 32 例、覆盖率门禁 70% 达标；第二轮：链黄金集 35 条、Critic 拦截率 100%/误杀率 0%、校准误差 0.033；精准回归映射 10 域、发布门禁真跑 PASSED 7/7；自动化漂移告警误报 0%/触发 100%、失败入集去重 P/R 1.0、进化提案门禁拦截 100%（backend/evidence/deep2-automation/） | docs/eval/eval-report.md、llm-judge-baseline.md；deep-rag-eval/ |
| RAG | Recall@5 1.0、MRR 0.9643；bge A/B 未达标保留 TF-IDF（精度 0.2095 vs 0.200）；第二轮（43 条）：Recall@1 0.907/Recall@3 1.0/Recall@5 1.0、MRR 0.9884、TF-IDF 引用精确率 0.4058（token 810.7/查询，相对截断修剪弱尾 −26%），embedding 0.2376 未达标保留 TF-IDF；证据卡英文字段名全中文化（docs/eval/rag-deep2-report.md） | docs/eval/rag-ab-report.md |
| 微调 | v2 0.9429（规则 0.600/基座 0.200/v1 0.571），难子集 0.30→0.90，格式合规 0.9714，CPU 16.8s/条 | backend/evidence/deep-finetune/ |
| 真实感重构 | 对照 Medusa/Saleor/Shopify/千牛抖店 28 条校正：列表五件套、订单双轴徽章+48h 倒计时、详情时间线、待批准队列、售后/客服拆分、物料预填、后台三段式、黑话清场 | backend/evidence/refactor-*/；test_refactor_* 71 项 |
| 性能 | 首屏 0 请求（内嵌 bootstrap）；二次打开 KPI 可见 1818ms≈2 秒（骨架→KPI 235ms）；压测并发 5 成功率 100%（P50 4.14s/P95 7.83s，本地离线口径）；第二轮（合成半年量级、独立端口实测）：35 接口热中位 5.6–76ms（campaigns 20.8s→14ms、orders 882→59ms、bootstrap 472→45ms），压测并发 5 成功率 100% p95 811–932ms、并发 10 成功率 100% p95 1725–2605ms（backend/evidence/deep2-perf/report.md）；隧道首开仍受 2.3–3.3s 首字节下限 | deep-frontend-ux/verification.md；docs/eval/perf-report.md |
| Muse 桥接 | 所有者守卫（_guard_owner_only，非所有者账号拒绝）；admin 真生成物料端到端（needs_review+护栏标记）；真 key 优先于桥接 | backend/evidence/muse-bridge/e2e-result.json；test_muse_bridge.py |
| 模型接入全平台化（L 线） | 26 家提供商预设注册表（72 代表模型，tools/streaming/structured 能力标记；借用 LiteLLM provider 目录 MIT 全量复用，千帆/混元/阶跃/硅基流动走 openai/ 前缀+api_base 薄层，自研仅预设封装/探活/加密存储薄层）；Codex 走 OpenAI Responses provider；Claude 双路径（官方 API 为主，本地 CLI 桥接可选默认关并明示订阅条款限制）；管理后台模型配置页：选提供商→密码框填 key（Fernet 加密+600 权限+脱敏尾号，永不回显明文）→一键连接测试（真实探活，中文错误分类 9 类：密钥无效/网络不通/模型不存在/限流/额度不足等，实测 DeepSeek/OpenAI 401→密钥无效、Ollama 拒绝→网络不通）→场景路由（默认/深度分析/客服/物料/热点/办公，LLMClient 按场景取模型，未配置回退 env 链不静默换模型）→成本台账按提供商归集；无 key 明示生效模式（规则/桥接）；调研核实 2026-12-14（docs/model-providers.md，逐家借用决策+许可证） | backend/evidence/deep2-models/（桥接真调用/真实探活/密钥安全）；test_model_providers.py 25 项；docs/screenshots/v13-model-providers.png、v13-model-test.png |
| 平台底座 | Postgres 迁移 26 表 all_match、限流三档、健康五探针、用户 PATCH 禁停最后一个 admin | backend/evidence/deep-platform/ |
| 登录竞态 | 以 Cookie 实际 token 落会话根治间歇 401；busy_timeout 30s | backend/app/auth.py:209；db.py:13 |
| Agent 运行时架构 | LangGraph 编排骨架（阶段流转/审批 interrupt/checkpoint 断点续跑/状态持久化）+ 自主循环 LoopEngine 核心推理（规划→取证→反思→续查→结论；四道缰绳：步数预算默认 12、成本上限联动台账、证据增量检查、Critic 终审门禁；无 key 规则版循环明示）；LoopEngine 选自研调度工具注册表（SDK Runner 黑盒装不下逐轮证据账本）；同黄金集 35 例 A/B：命中率/Critic 拦截率打平 1.000、误杀率 0，循环平均 3.71 步、预算内完成率 0.857、端到端工具调用 7–8 vs 固定链 10，中位延迟 63.72ms vs 2.17ms（逐轮落库代价）；桥接 LLM 真跑 2 轮 8 工具判 go；每轮进 trace 可逐轮回放，前端分析现场展示循环轮次与证据增长 | docs/architecture-loop-decision.md、docs/eval/loop-ab-report.md；backend/evidence/deep2-loop/ |

### needs_key / needs_license 明示清单（未实测，不冒充已具备）

| 项 | 状态 | 解锁路径 |
|---|---|---|
| 三家联盟 API 真实价格/销量（淘宝/京东/拼多多） | needs_key：薄客户端+签名测试已落地，空结果作信号 | 用户注册开发者账号配 TAOBAO/JD/PDD env |
| 1688 批发价官方 API | needs_license：接口骨架已留 | 个体户执照后启用；执照前商家成本手动/CSV |
| LLM 真实生成（直连） | needs_key：LiteLLM 层+桥接真跑已实测；26 家预设+场景路由+探活已落地（L 线，backend/evidence/deep2-models/） | 在管理后台「模型配置」填任一家 key（或配 DEEPSEEK_API_KEY 等 env）后一键连接测试 |
| LLM Judge 直连一致率 | needs_key：桥接基线 1.0 已建立 | 配 key 后自动启用复测 |
| Langfuse 真实服务端验收 | 集成完成：全链路 trace/generation/scores/Dataset/审批+离线补传，官方 SDK 载荷核查通过（docs/langfuse-integration.md） | 云端免费版配 key 或 Docker 主机跑 docker-compose.langfuse.yml 后做 UI 验收 |
| Sorftime 跨境数据 / Shopme 搜索 | needs_key：握手/客户端已实测 | 注册 Account-SK / 邮件申请配 env |
| 高德/快递100 官方 MCP | needs_key：注册表已明示 | 配对应 key 后启用；Open-Meteo 已实测接通 |
| 钉钉/飞书/企微真实租户推送 | needs_webhook：本地契约测试全链路已实测 | 配群机器人 webhook |
| Ollama 真实推理 | needs_env：执行器本地契约测试三路径已实测 | 装 Ollama 后按 finetune 报告注册模型 |
| Docker 真跑 | 未验证：交付机无 Docker，等价命令替代验证 | 装有 Docker 的机器 `docker compose up` 复核 |
