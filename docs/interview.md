# CommercePilot 面试讲述稿

> 口径纪律：每个数字都标注证据位置，可当场点开核对。已真实运行的写
> 「跑过」及结果；只有管线/骨架的注明 pipeline-ready；需密钥/执照的
> 明示 needs_key/needs_license；无证据的标未验证。数字核对记录：
> `backend/evidence/deep2-docs/check-record.md`（2026-12-14）；
> 当前口径（2026-12-23）：Codex 内核 P1 已验收、E1+M1 双亮点已实施，默认引擎 `codex`、
> `model_loop` 回退保留；CI #130 全量 2,043 passed / 18 skipped /
> 0 failed、覆盖率 81.55%（coverage-gate #46，提交 769c855；E4+M3 轮本地真实 PG 2,026/16/0；E3+M2 轮 CI #121 为 1,996/18/0、81.56%，E1+M1 轮 CI #117 为 1,970/18/0、81.57%，历史口径）；
> 24 任务 24/24 verified、证据不足拒绝 = 0。各历史轮次数字在文中标注轮次保留。难点讲述提炼见
> [interview-talking-points.md](interview-talking-points.md)。
> E1+M1 轮（2026-12-22 已实施，CI #117 已确认）：测评观测与个人记忆双亮点
> 接 Codex 默认路径——观测覆盖率回放 90/90=100%、credits/verified 3.9059
> （`backend/evidence/e1-codex-observability/`）；记忆真实三例每例注入
> 13 条、沉淀落库、向量召回实测首位命中否决记忆 0.6809，credits 全程
> 33.237（`backend/evidence/codex-memory-m1/`）。E1+M1 轮全量测试 CI 实测（历史口径）CI #117 1,970 passed / 18 skipped / 0 failed、覆盖率 81.57%（coverage-gate #40）；本地真实 PG 并列 1,972/16/0。E3+M2 轮（2026-12-23，历史口径）：CI #121 1,996/18/0、覆盖率 81.56%（coverage-gate #41）、Eval Gate #1/#2 首跑通过、Pages #46 已绿，本地真实 PG 1,998/16/0。企业级缺口优化轮（2026-12-23，观察窗未起算）当前口径：CI #130 2,043/18/0、覆盖率 81.55%（coverage-gate #46，66,138 行，10 核心模块全 PASS）、Eval Gate #11 已绿、Pages #49 已绿，E4+M3 轮本地真实 PG 2,026/16/0。

## 一句话定位

CommercePilot 是给单商家自用开店的企业级多 Agent 运营系统：运营端按
正统电商九域组织（今日运营/商品/交易/库存/客户/营销/市场洞察/数据
分析/Agent 团队中心），分析内核是六阶段深度链条（任务理解→调查计划
→取证→多专家分析→Critic 质疑→结论合成），落地为商家每天真实会用的
五件闭环——选品决策、上架物料、客服处理、热点日报、经营复盘。
数据不足时系统拒绝下结论并列明缺失，不以演示数据凑数。

## 为什么做这个项目（面试必答）

我先做了岗位调研再定项目：读了 189 个上海/杭州 JD（Agent开发 51、
测试开发/评测 50、AI应用开发 50、FDE 38），频次最高的是大模型应用
四件套——RAG 95、工具调用 94、评测 92、Prompt 91（Python 142 断层
第一）。所以这个项目不是「做个 Agent 玩玩」，而是把四件套逐项做成
可点开的证据，再补上 JD 原文点名的工程要求（逐项映射见
docs/capability-matrix.md）。

投递策略也由数据决定：15-30K 带内密度类1 Agent开发 80% 最高、类3
AI应用开发 52%、类2 测试开发 40%、类4 FDE 32%——主攻类1+类3，测试
岗以评测体系为卖点，FDE 作门槛最开放的备选池。

## 数字速查（被追问时直接报）

| 数字 | 值 | 证据 |
|---|---|---|
| 后端测试 | CI #130 全量 2,043 passed / 18 skipped / 0 failed、覆盖率 81.55%（coverage-gate #46，企业级缺口优化轮；E4+M3 轮本地真实 PG 2,026/16/0；E3+M2 轮 CI #121 为 1,996/18/0、81.56%，E1+M1 轮 CI #117 为 1,970/18/0、81.57%，P1 轮 CI #113 为 1,946/18/0、Harness 轮 CI #101 为 1,803/17/0，历史口径） | backend/evidence/e1-codex-observability/；backend/evidence/codex-memory-m1/ |
| 默认引擎 | `codex`（Codex 内核 P1 已验收）；`model_loop` 回退保留；24 任务 24/24 verified、拒绝 = 0 | docs/codex-kernel-p1-plan.md |
| 黄金集命中 | 79/79，Spearman 1.0，违规率 0，引用覆盖率 1.0 | docs/eval/eval-report.md |
| Judge 一致率 | 规则 0.929（κ 0.857）；LLM 桥接基线 26/26、1.0（κ 1.0） | eval-report.md；llm-judge-baseline.md |
| 对抗集 | 32 例（9 类攻击） | backend/evidence/deep-rag-eval/adversarial_run.json |
| 覆盖率门禁 | 81.55%（coverage-gate #46，66,138 行，10 核心模块全过 ≥70% 门禁；历史轮次：E3+M2 轮 #41 为 81.56%、E1+M1 轮 #40 为 81.57%、P1 轮 #38 为 81.61%） | coverage-gate #46 |
| RAG | Recall@5 1.0、MRR 0.9643；bge A/B 未达标保留 TF-IDF | docs/eval/rag-ab-report.md |
| 微调 v2 | 0.9429（规则 0.600/基座 0.200/v1 0.571），难子集 0.30→0.90 | backend/evidence/deep-finetune/ |
| 分析链真跑 | 39 证据/8 专家/4 质疑对/置信度 0.689，门槛拦截 | backend/evidence/deep-analysis-chain/summary.md |
| 首屏性能 | 0 请求；KPI 可见 1818ms（≈2 秒），骨架→KPI 235ms | deep-frontend-ux/verification.md |
| 压测 | 并发 5 成功率 100%，P50 4.14s/P95 7.83s（本地离线口径） | docs/eval/perf-report.md |
| PG 迁移 | 122 表 / 3219 行全一致（试用栈实迁，SQLite 备份可回滚） | 迁移演练 122 表 / 2973 行全一致；CI #71 PG 全绿 |

## 企业级五件闭环（核心讲述线）

项目定位从「Agent 演示」升级为「商家真能用的工具」，验收标准是每件
闭环的输入输出都真实：

1. **选品决策**：三家官方联盟 API（淘宝联盟/京东联盟/多多进宝）薄
   客户端取真实价格销量 → 真实信号五维评分 → 含拿货价/运费/扣点/
   退货率的利润测算 → 做/不做结论。关键纪律：带价样本不足或未录
   拿货价时拒绝出结论并列明缺失（insufficient_data），不回退演示
   数据。深化证据：敏感度翻转点（退货率>26% 时 go→watch、售价
   下限 ¥162.26）、价格分布/空白带、多关键词对比
   （backend/evidence/deep-selection/）。联盟 API 本身 needs_key
   （待注册开发者账号），客户端与签名测试已跑过。
2. **上架物料**：产品参数 → LLM 生成标题/卖点/详情（卖点带证据
   引用）→ 平台标题规则引擎+广告法词库护栏 → 3 角度版本+质量评分
   → 预填进商品编辑表单高亮来源，商家保存才落库。无 LLM key 时
   明示「需配置 LLM」，不模板冒充；桥接真生成已跑过
   （backend/evidence/muse-bridge/e2e-result.json）。
3. **客服处理**：真实工单批量导入 → 五类分流（命中规则+政策名引用
   可解释）→ AI 草稿 → 人工批准（可改稿）→ 确认发送 → 真实 SLA
   （首响/解决时长由时间戳派生）。深化：政策库版本化、相似复用
   （TF-IDF 阈值 0.35，样本 0.4408）、批量审批、SLA 超时升级、
   改类回填统计（backend/evidence/deep-support/）。发送是复制
   发送工作流，渠道自动发送 pipeline-ready（适配器接口已留）。
4. **热点日报**：商家关注类目/关键词过滤多源热点，命中带解释
   （z 分），推送重试与状态持久化，一键送入选品或深度分析；
   钉钉/飞书/企微连接器 mock 全链路跑过，真实租户 needs_webhook。
5. **经营复盘**：销售数据导入 → 选品结论事后验证（go 命中率、品类
   毛利排行）→ 利润偏差四因素归因（恒等式校验 0）→ 结论沉淀
   playbook → 周报（backend/evidence/deep-review/）。

## 九域重组与 Agent 团队中心

第一版前端被我自己否了：「不像正儿八经的电商项目」。重组按成熟
系统（Medusa/Saleor/千牛/抖店）的商家业务生命周期分类：今日运营/
商品中心/交易中心/库存履约/客户中心/营销中心/市场洞察/数据分析/
Agent 团队中心，渠道（淘宝/拼多多/抖音/京东）是横切作用域，商品/
订单/库存都带渠道维度。骨架域（商品档案、订单、库存台账、客户
档案、活动）做成真实导入/手动录入模块，诚实空状态，不造假数据；
平台 API 适配器留 needs_config 接入路径。

Agent 团队中心是运营端一等模块（不是后台配置）：团队总览、单
Agent 工作台、协作流水线与 LangGraph 协作图、运行回放（trace 工具
调用+耗时+成本）；每个业务域页有驻场 Agent 卡（正在做什么、最近
产出、待批准项）；Supervisor 在今日运营编排待办（注明来源 Agent
与依据，批准后执行）。后台保留 Agent 平台治理层：MCP 管理（工具
清单/试调用/工具级启停）、Skill 注册表（试运行/导入审查）、工具
目录（真实调用统计）、Prompt 模板库、工作流、Agent 版本历史。

真实感重构按对照调研逐页校正 28 条：列表页五件套（保存视图页签
带计数/筛选/列选择持久化/批量栏/URL 同步）、订单付款×履约双轴
徽章+48h 发货倒计时、详情时间线+内部备注、待批准集合队列（四类
聚合+批量发布+过期处理）、售后（交易域）与客服三栏（客户域）
拆分、黑话清场（政策名替代编号、示例工单标注演示数据）。证据：
backend/evidence/refactor-*/，新增 refactor 测试 71 项。

## 分析链六阶段（主卖点）

深度分析不是「问一句答一句」，是六阶段链条，每阶段产物落库可回放：

1. **任务理解**：判定决策类型、拆子问题。
2. **调查计划**：定证据标准（如价格带需 ≥20 个真实样本）与停止条件。
3. **取证**：按计划调工具（真跑一例：10 次工具调用），证据条目统一
   结构（kind/source/platform/url/fetched_at/is_demo）。
4. **多专家分析**：专家只传结构化结论+证据 ID，不传全量上下文
   （有测试证明隔离）。
5. **Critic 质疑**：五类结构化质疑（证据不足/数据质量/口径不一致/
   幸存者偏差/价格带误读），证据不足触发重规划补查（上限 2 轮），
   未决质疑进报告反方证据。
6. **结论合成**：置信度由规则加权算出（证据量/多样性/真实占比/
   样本达标/未决质疑），禁止模型自报；附证据链、反方证据与敏感度
   翻转区；证据门槛未过时结论只能是 insufficient_evidence。

真跑案例（车载收纳入场分析，deep-analysis-chain/summary.md）：39 条
证据（非演示 38）、8 条专家发现、4 对质疑-回应，带价样本 0 被门槛
拦截——系统没有因为「跑完了」就硬给结论，而是明确列出缺失项
（带价样本需 ≥3、计划标准 20）。这正是我要的：宁可拒绝，不可编造。

## 框架选型与融合

LangGraph 管外层控制流（typed state、SQLite checkpoint、interrupt()
人工审批、条件边与重规划回路）；OpenAI Agents SDK 管单 Agent 内层
工具循环（Runner、节点内 handoff、guardrails）。两道不同的门：
guardrails 是内容安全门（无证据断言、超政策承诺→拦截降级），
interrupt 是人工决策门（选品 Go、物料定稿、开店计划由人拍板）——
一道防错、一道授权，不可互相替代。

确定性逻辑（利润、评分、置信度、敏感度）永远是纯 Python，LLM 不碰
数字：同一参数两种 Executor 算出的利润完全一致，测试锁死。
AgentExecutor 双实现：RuleExecutor（默认，无 key 全功能）与 LLM
执行层（LiteLLM 路由，BYOK 启用），同一套接口契约测试。无 key 时
分析叙事为模板拼接，但数字、证据与质疑全部来自规则与真实数据，
UI 明示模式，不伪装 LLM 推理。

不用 CrewAI 的理由：状态持久化、checkpoint 与审批中断语义弱于
LangGraph，也没有 SDK 级 guardrails 与细粒度 handoff；纯 LangGraph
则要自研工具循环与护栏。融合后各用最强部分。

**架构调整（第二轮）：图管骨架、循环管推理。** LangGraph 收敛为编排骨架——只管确定性的流水线阶段流转、审批门 interrupt、checkpoint 断点续跑与状态持久化；开放推理（深度分析、热点解读、客服对话）切自主循环 LoopEngine：规划→工具取证→反思证据充分性→不足继续查→产出结论。选型依据有 JD 证据（LangGraph 22/51、任务规划 26/189，见 docs/architecture-loop-decision.md）。LoopEngine 二选一选自研调度现有工具注册表，不基于 OpenAI Agents SDK Runner 扩展：四道缰绳需要逐轮证据账本核算与停机裁决，Runner 是黑盒（仅 max_turns），且现有 LLMExecutor 实际已绕开 Runner 走自研循环。四道缰绳：步数预算（默认 12 步）、成本上限（与成本台账联动逐轮计量、超限停并明示）、证据增量检查（连续两轮无新证据停）、Critic 终审门禁（不过不放行）；无 key 时规则版循环诚实标注，不假装 LLM 推理。同黄金集 35 例 A/B（docs/eval/loop-ab-report.md）：命中率与 Critic 拦截率两臂打平（1.000、误杀率 0），循环平均 3.71 步、预算内完成率 0.857、端到端工具调用 7–8 vs 固定链 10（反思提前停）；代价如实：中位延迟 63.72ms vs 2.17ms（逐轮 trace 落库），桥接 LLM 真跑 1 例 2 轮批量 8 工具判 go。每轮循环进 trace，轨迹回放可逐轮展开，前端分析现场展示轮次与证据增长。
（架构演进说明：第二轮新增 H 线做运行时架构调整——LangGraph 收敛
为编排骨架、自主循环 Agent 承担核心推理，决策文档与循环 A/B 报告
产出中；本节讲述口径将在集成时按其证据更新，现口径以上文为准。）

## 评测体系（测试岗主卖点）

- **黄金集**：四类（热点 17/选品 17/客服 16/分析 17）+对抗 32+
  Gold 校准 14，命中 79/79，Spearman 1.0，违规率 0，引用覆盖率
  1.0，置信度校准误差 0.108（eval-report.md）。
- **多路 Judge**：规则 Judge 与人工 Gold 一致率 0.929（κ 0.857），
  唯一分歧 gold-3 是英文投诉词表缺口，已按 judge_mistake 归因
  记录——分歧不藏着，归因分布进报告。LLM Judge 桥接真跑基线
  26/26、一致率 1.0/κ 1.0（llm-judge-baseline.md）；直连 LLM API
  路径 pipeline-ready，配 key 自动启用复测（needs_key）。
- **Badcase 归因**：五分类（model_error/prompt_issue/
  retrieval_supply/tool_failure/judge_mistake）带依据自动归因，
  失败轨迹去重打标入候选队列，flaky 用例自动隔离。
- **门禁**：baseline 门禁（指标低于基线 CI 红灯）+精准回归选跑+
  发布检查；覆盖率门禁 70%（五核心模块 84.92%–100% 达标，
  coverage_gate.json）。
- **A/B 纪律**：同口径对比+bootstrap 置信区间；RAG 向量路 A/B
  就是例子——embedding 引用精度 0.200 < TF-IDF 0.2095 未达标，
  按既定主口径判定不放行，不事后改口径，默认保留 TF-IDF
  （rag-ab-report.md）。这是我最想讲的一点：评测的价值在拦截，
  不在给新技术背书。

## 微调闭环（v2 真跑）

客服意图分类+结构化回复。SFT 数据管线：候选 166 条过质量门接受
156（拒绝含超承诺/编造订单号/政策不一致等），训练 121/评估 35
零重叠，评估集区分度校验：规则在易子集 15/15、难子集仅 6/20。

| 执行器 | 准确率 | 难子集 | 格式合规 |
|---|---|---|---|
| 规则基线 | 0.600 | 0.300 | 1.000 |
| 基座 Qwen2.5-0.5B | 0.200 | 0.200 | 0.000 |
| LoRA v1（64 条/30 步） | 0.571 | 0.400 | 0.800 |
| **LoRA v2（121 条+hard×2，step190）** | **0.9429** | **0.900** | **0.9714** |

v1 没超规则我如实写了 v1 没超；v2 用满数据+难例过采样后显著超
规则（+34.3pp）。诚实边界：数据为构造数据（种子工单扩增），结论
不外推真实流量；CPU 推理 16.8s/条，生产需 GPU/量化；Ollama
执行器 mock 三路径跑过，真实推理 needs_env（本机无 Ollama）。
证据：backend/evidence/deep-finetune/、docs/eval/finetune-report.md。

## Muse 桥接与所有者守卫

无 LLM key 时，所有者本人可临时启用 Muse 桥接：LLM 调用经本地
文件队列由所有者自己的 Muse 作答（1 分钟 cron 工作者）。守卫
`_guard_owner_only` 校验当前 actor 必须是所有者账号，非所有者与
多租户部署一律拒绝——桥接是个人便利，不是给他人蹭算力的后门；
真实 key 优先于桥接。端到端跑过：admin 经桥接真生成上架物料
（needs_review，护栏标记英文标题超长），operator 拒绝路径有 API
层测试覆盖（muse-bridge/e2e-result.json、test_muse_bridge.py）。

## 性能优化（可讲述的工程细节）

- **首屏 0 请求**：app-shell 把 bootstrap 数据内嵌 HTML
  （window.__CP_BOOTSTRAP__），登录用户首屏不发数据请求；未登录
  不内嵌（trial-performance 规格）。
- **实测数字**：二次打开 KPI 可见 1818ms（页内 performance 时钟，
  约 2 秒），骨架→KPI 仅 235ms；charts 懒加载（首屏静态 import
  0 次，492KB 图表包不阻塞 KPI）。口径明示：沙箱 1.5 CPU，
  绝对毫秒偏保守（deep-frontend-ux/verification.md）。
- **压测口径**：并发 5 成功率 100%、P50 4.14s/P95 7.83s 是本地
  TestClient 离线口径（不含真实源网络延迟），报告明示；真实
  服务口径压测未验证，不混报。
- **试用隧道教训**：生产构建误烤 localhost:8000 导致手机端全站
  「后端未连接」，已代码级根治（生产默认同源相对路径+构建后
  grep 门禁），这是写进交付规则的事故复盘。

## 登录竞态根治（故障复盘讲述）

症状：间歇性 401，复现不稳定。根因：登录流程两次 write_token 跨秒
时 exp 不同，会话落库的 token 与 Cookie 实际 token 不一致，后续
请求校验失败。修复：先让 backend 生成登录响应，再以 Cookie 实际
token 落会话记录（backend/app/auth.py:209 注释记录根因）；同时
sqlite busy_timeout 设 30s 防并发写锁误报（db.py:13）。讲述要点：
间歇故障先找「两次生成」与「时钟边界」，用实际载体（Cookie）为
准而不是假设值。

## 数据层分级与诚实纪律

A 层公开源真请求验证后才标已接入；B 层开源采集工具只做导出导入
兼容（不打包其代码、不做验证码破解）；MCP 工具只注册一份
（tools_registry.py），SDK 节点与图节点共用防定义漂移；演示数据
全程 is_demo 水印与真实数据严格分开。真实价格主源是三家官方联盟
API（needs_key），不用爬虫冒充；1688 批发价官方接口需营业执照
（needs_license），执照前用商家成本手动/CSV——每条路的解锁条件
都写在矩阵里（docs/capability-matrix.md 已知缺口表）。

## 验证方式

OpenSpec 规格先行：validate --strict 通过才写代码，任务勾选只认
测试证据，完成后 archive。后端 pytest CI #130 全量 2,043 passed / 18 skipped / 0 failed、覆盖率 81.55%（coverage-gate #46；E4+M3 轮本地真实 PG 2,026/16/0，企业级缺口优化轮；历史轮次：E3+M2 轮 CI #121 为 1,996/18/0、81.56%，E1+M1 轮 CI #117 为 1,970/18/0、81.57%，P1 轮 CI #113 为 1,946/18/0、81.61%，
Harness 轮 CI #101 为 1,803、证据不足清零轮 CI #97 为 1,775），
含评估门禁、权限矩阵（运营账号调管理接口 403）、备份恢复演练、
双 Executor 契约、故障注入五场景。前端 tsc+双入口构建门禁，
生产构建 grep localhost:8000 必须为空。

## 已知边界（诚实版）

**跑过的**：六阶段分析链真跑、五件闭环全链路（真实源缺失时拒绝
结论路径）、评测门禁、微调 v2、桥接真生成、PG 迁移、连接器 mock
全链路、Open-Meteo 实测接通。

**pipeline-ready（管线就绪，未真实连通）**：直连 LLM Judge、渠道
自动发送、Langfuse 真上报（本地同 schema 回放已跑过）。

**needs_key/needs_license（待用户侧解锁）**：三家联盟 API、1688
批发价（执照）、DeepSeek key、Sorftime/Shopme、钉钉/飞书 webhook、
高德/快递100 MCP。

**未验证**：Docker 真跑（交付机无 Docker，等价命令替代验证）、
真实服务口径压测、MySQL 迁移、Ollama 真实推理（needs_env）。

## 对照 ai-agent-book

逐章映射见 [agent-book-mapping.md](agent-book-mapping.md)：上下文
工程（组装层/压缩/注入防御，长上下文引用覆盖率 1.0）、记忆
（playbook 结构化记忆+案例轨迹）、工具/MCP（统一注册层+健壮层）、
评估（黄金集/多路 Judge/门禁）、后训练（LoRA v2 闭环）、持续
进化（进化提案双门禁）、多 Agent（LangGraph 编排+Critic 重规划）。
