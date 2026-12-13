# CommercePilot 面试讲述稿

## 一句话定位

CommercePilot 是一个多 Agent 深度分析系统：用户提一个分析问题，
Agent 团队按调查计划取证、多专家分析、Critic 质疑、补查迭代，
产出带置信度、证据链、反方证据与敏感度分析的结论，并驱动选品到
开店的决策链。受益人是中小与跨境卖家——决策要证据不要拍脑袋。

## 为什么做这个项目（面试必答）

我先做了岗位调研再定项目：读了 189 个上海/杭州 JD（Agent开发 51、
测试开发/评测 50、AI应用开发 50、FDE 38），频次最高的是大模型
应用四件套——RAG 95、工具调用 94、评测 92、Prompt 91（Python
142 断层第一）。所以这个项目不是「做个 Agent 玩玩」，而是把四件套
逐项做成可点开的证据，再补上 JD 原文点名的工程要求：

- **RAG**：多路检索+重排序+Query Rewrite，Recall@5=1.0、Top1
  0.9286、Token 成本有实测（docs/eval/eval-report.md 检索节）。
- **工具调用**：健壮层做权限/超时/重试/幂等/降级/审计，故障注入
  五场景全过（backend/tests/test_tools_robust.py）——JD 原文「能
  主动考虑权限、超时、重试、降级、幂等、审计」。
- **评测**：四类黄金集 79/79、多路 Judge 与人工 Gold 一致率 0.929
  （κ 0.857）、Badcase 五分类归因、baseline 门禁进 CI、A/B 同口径
  对比带置信区间。
- **Prompt/上下文**：上下文组装层（静态前缀/证据压缩/注入防御），
  200 条证据长上下文引用覆盖率保持 1.0。
- **交付闭环**：docker-compose 私有化、ERP webhook 集成、验收
  模板、需求翻译工具包（docs/fde/fde-delivery-kit.md）。

薪资带观察也影响了我的投递策略：15-30K 带内密度类1 80% 最高、
类3 52%、类2 40%、类4 32%，所以我主攻 Agent开发与 AI应用开发，
测试岗以评测体系为卖点，FDE 作备选池——项目证据按这个顺序组织
（docs/capability-matrix.md 逐项映射频次与证据）。

## 框架选型与融合（主卖点）

我同时用了 LangGraph 和 OpenAI Agents SDK，因为它们管的是两件不同的事：

- **LangGraph 管控制流（外层）**：StateGraph 的 typed state 承载目标、
  证据、结论与审批状态；条件边决定选品低分走 No-Go 分支；SQLite
  checkpointer 每步落盘，进程崩了能以 thread_id 续跑；`interrupt()`
  在客服批准发送、选品下单建议两处暂停等人拍板。跨模块流转永远由
  图边决定——这是「谁决定下一步」的唯一答案。
- **OpenAI Agents SDK 管单 Agent 执行（内层）**：每个专家节点内部用
  `Agent + Runner.run` 跑工具调用循环，Pydantic `output_type` 把
  结构化结果写回图状态。SDK 的 handoffs 只允许在节点内部：客服节点
  里 Triage 把工单交给查单/退货/投诉专员，控制权不出节点，节点结束
  后由图边决定去向。

为什么不用 CrewAI：它角色式上手最快，但状态持久化与 checkpoint、
审批中断语义都弱于 LangGraph，也没有 SDK 级的 guardrails 与细粒度
handoff。纯 LangGraph 则要自研工具循环和护栏。融合后两边都用各自
最强的部分。

### 两道不同的门：guardrails vs interrupt

这是最容易被问混的点。SDK guardrails 是**内容安全门**：客服草稿出现
超政策的退款承诺、敏感词、编造的订单号，tripwire 立刻触发，节点降级
为规则草稿并打标记——防的是「说错话」。LangGraph interrupt 是
**人工决策门**：内容合格之后，发不发、下不下单由人拍板——管的是
「谁负责」。一道防错、一道授权，不可互相替代。

### checkpoint vs session、tracing 对齐、无 key 降级

- LangGraph 的 checkpoint 是图状态快照（可回放、可续跑）；SDK 的
  session 是对话历史。两者不混用：业务状态只存图 checkpoint 与业务库，
  SDK 会话只服务于单次节点执行。
- tracing：有 OpenAI key 时，SDK 的 trace_id 与 LangGraph 的
  run_id/thread_id 关联落库，前端运行记录能对上；无 key 时显式禁用
  tracing（`OPENAI_AGENTS_DISABLE_TRACING`），保证离线可跑。
- 无 key 降级是硬性设计：`AgentExecutor` 接口有两个实现——
  `RuleExecutor`（确定性规则，默认，无 key 全功能）与
  `OpenAISDKExecutor`（有 key 启用，DeepSeek 走 OpenAI-compatible
  ModelProvider，标 beta）。两个实现跑同一套接口契约测试，切换不
  影响 API。利润测算、五维评分、热点速度、品牌 SOV 永远是纯 Python
  节点，LLM 不碰数字——同一参数两种 Executor 算出的利润完全一致，
  这是测试锁死的。

## 数据层分级

三层加 MCP，全部诚实标注状态：A 层公开源（B站热门、HN、36氪 RSS）
真请求验证后才标「已接入」，失败如实标；B 层是 MediaCrawler、
Spider_XHS、MarketSpider 等开源采集工具的**导出导入兼容**——我不打包
它们的代码、不做验证码破解，用户在自己环境跑完把 JSON 导进来；
MCP 层接 cn-ecommerce-search、Sorftime、ZooData，工具在
`tools_registry.py` 只注册一份，SDK 节点和图节点共用，避免两套定义
漂移；C 层手动导入带字段校验。演示数据全程 `is_demo=true` 水印，
和真实数据严格分开——这是我给自己定的红线，演示项目最容易在这里
翻车。

## 选品评分模型

五维：需求、竞争优势、毛利、趋势、安全（风险取反），默认权重
0.25/0.20/0.25/0.15/0.15 可调。利润测算是显式公式：单件利润 =
售价 − 货源 − 运费 − 平台费 − 广告 − 退货损耗，输出毛利率与回本
单量，亏损时回本单量为 null 并明确提示。Go/No-Go 双阈值：总分≥70
且毛利率≥25% 才给 go，理由必须引用具体数字，go 的下单建议还要过
审批门。

## 热点与品牌分析

热点速度 = 当前热度 / 7 日基线均值，基线缺失时标注而不是除零；
佐证分综合独立来源数与来源层级权重，真实源权重高于演示源；
每条热点带「为什么热」的证据链（来源、时间、链接、摘录）。
品牌侧算 SOV（声量份额，和为 1）、情感三段分布、竞品矩阵，
品牌-热点关联必须有共现证据计数，不凭空关联。

## 客服模块

五类分流（查单/退货/改地址/投诉/售前）规则可解释：返回命中规则、
政策 ID 引用、回复草稿与 handoff 路径；投诉自动升 high 优先级。
MVP 的「发送」是审批后标记状态并记录操作者与时间，不接真实渠道——
接企业微信/Shopify 是路线图下一步，审批状态机已经留好。

## 验证方式

后端 pytest 覆盖：利润边界、评分排序与权重敏感性、热点速度公式、
SOV 和为 1、五类分流、team 全链路、interrupt 后 resume、guardrail
tripwire 降级、双 Executor 契约、导入校验、演示标记。OpenSpec
规格先行，`validate --strict` 通过才写代码，任务勾选只认测试证据。

## 已知边界（诚实版）

- A 层只有 3 个公开源，其中 36氪 RSS 实际返回 HTML，解析 0 条——
  矩阵里如实写了。
- MCP 源是骨架+健康检查，未实配真实服务跑通（需各自服务与账号）。
- 客服未接真实渠道；选品价格为演示品类库，真实比价依赖 MCP/B 层
  数据接入后。
- 无定时调度，热点刷新靠手动触发（路线图：价格监控定时任务）。

## v0.2 深度分析（新主卖点）

v0.2 把项目从「Agent 团队演示」推进为「Agent 分析系统」：核心是
深度分析模式，面试时按这条线讲：

1. **调查计划先行**：Supervisor 先把问题拆成子问题并定证据标准
   （如价格带需 ≥20 个真实样本），取证按计划走，计划本身落轨迹。
2. **证据工程**：统一证据条目（kind/source/platform/url/fetched_at/
   is_demo），断言必须引用证据 ID，护栏校验引用存在性——这是防
   LLM 编造的硬约束，不是提示词自觉。
3. **Critic 与重规划**：独立质疑者五类结构化质疑；证据不足触发
   replan 补查（上限 2 轮），未决质疑进报告反方证据。真实案例：
   苏宁 30 条真实标题但带价样本 0 条，Critic 提两条高严重度质疑，
   置信度从证据量满分被真实占比拉到 0.719。
4. **置信度校准**：规则加权（证据量/多样性/真实占比/样本达标/
   未决质疑），禁止模型自报；敏感度扫描给盈亏平衡点。
5. **上下文隔离**：专家间只传结构化结论+证据 ID，测试证明不传
   全量上下文——对应 ai-agent-book 的上下文经济学。
6. **真实数据纪律**：Shopme 审查后发现已需 Key，苏宁 SSR 拿真实
   标题、B站拿需求证据，价格缺口明示而非用演示价冒充；数据源
   探针报告（docs/v02-*-probe.md）记录每条路线的真验证结论。

## 对照 ai-agent-book 的能力全景

逐章映射见 [agent-book-mapping.md](agent-book-mapping.md)：Harness
（双框架+双执行器）、上下文工程（证据压缩与引用护栏）、记忆
（playbook 结构化记忆+案例轨迹）、工具（统一注册层+DomesticPrice
Provider 接口）、通用 Agent（调查计划+重规划）、交互（轨迹事件流）、
评估与后训练与持续进化在 v0.3 补齐（Langfuse 观测、四类黄金集、
LoRA 微调闭环、进化提案门禁）。
