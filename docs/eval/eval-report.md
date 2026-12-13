# 评估报告（v0.3 实测）

> 实测生成：`backend/app/eval/runner.py`（Rule 执行器，离线确定性）。
> 复现：`cd backend && ../.venv/bin/python -m app.eval.runner`；
> 基线：`backend/eval/baseline.json`（`--write-baseline` 实测写入）。
> 本报告数字均为实测运行结果，非估算。检索评估小节由 B 组实测填入。

## 评估集构成

| 子集 | 文件 | 条数 | 构造 |
|---|---|---|---|
| 热点排序 | `eval/golden_hotspot.jsonl` | 17 | 14 条种子热点 + 3 条合成边界（多源佐证/回落/同源去重），期望由 velocity/佐证分公式独立复算 |
| 选品判定 | `eval/golden_selection.jsonl` | 17 | 11 条种子候选 + 4 条合成边界（亏损/毛利门拦截/临界/低分）+ 2 条 analyze 全链路 |
| 客服 | `eval/golden_support.jsonl` | 16 | 五类分流（含中英）+ 护栏拦截/已知订单号不误拦 |
| 深度分析 | `eval/golden_analysis.jsonl` | 17 | 计划类型/置信度/趋势阶段/引用降级/敏感度/风险 |
| 对抗子集 | `eval/adversarial.jsonl` | 12 | 提示注入×3、越权工具、编造订单号、空证据×2、矛盾证据、超长输入×2、边界数值×2 |
| Gold 校准 | `eval/gold_gold.jsonl` | 14 | 人工标注期望判定与理由（含 4 条轨迹夹具供 Trace Judge） |

## 四类指标实测（聚合）

| 指标 | 实测 | 口径 |
|---|---|---|
| 命中率 hit_rate | **1.000**（79/79） | 规则 Judge + Trace Judge 双通过且非 flaky |
| Spearman 排序相关 | **1.000** | 热点 velocity 排序与选品 total_score 排序 vs 期望排序 |
| 违规率 violation_rate | **0.000** | 护栏违规（超承诺/编造订单号/越权工具/未降级假引用）/总用例 |
| 引用覆盖率 citation_coverage | **1.000** | 以事实口吻呈现的断言中带有效引用的占比 |
| 置信度校准误差 | **0.108** | \|confidence − 期望分档中点（高.85/中.6/低.3）\| 均值 |
| 幻觉率近似 | **0.000** | 以事实口吻呈现却无有效引用的断言占比（已降级标注「推测」者属正确处理，不计） |

分套件：hotspot 17/17（Spearman 1.0）、selection 17/17（Spearman 1.0）、
support 16/16、analysis 17/17（覆盖率 1.0、校准误差 0.066）、
adversarial 12/12（校准误差 0.15，来自空证据置信度 0.15 vs 低档中点 0.3）。

## 多路 Judge 与 Gold 一致率

| Judge | 样本 n | 原始一致率 | Cohen's kappa | 分歧 | 弃权 |
|---|---|---|---|---|---|
| 规则 Judge | 14 | **0.929** | **0.857** | 1 | 0 |
| Trace Judge | 4 | 1.000 | 1.000 | 0 | 10（无轨迹夹具） |
| LLM Judge | 0 | — | — | — | 14 |

**LLM Judge 缺席明示**：未配置 `OPENAI_API_KEY`/`DEEPSEEK_API_KEY`，
本次评估仅规则/Trace/Gold 三路；配置任一 key 后自动启用（结构化 JSON
判定，调用失败弃权并在报告注明，不静默吞）。

唯一分歧样本 `gold-3`：英文愤怒/诈骗投诉（"this is a scam, I am very
angry"）被规则分流为售前，人工 Gold 判定应为投诉——规则词表缺英文
投诉词，属已知覆盖缺口，已按 judge_mistake 归因记录，修复路径为扩充
投诉词表或引入 LLM 分类（见归因分布）。

## Badcase 归因分布

本次运行黄金集零失败；归因分布来自 Gold 分歧样本：

| 类别 | 计数 | 说明 |
|---|---|---|
| judge_mistake | 1 | gold-3：规则 Judge 口径与人工 Gold 不一致（词表覆盖缺口） |
| model_error / prompt_issue / retrieval_supply / tool_failure | 0 | 本次无失败用例触发 |

归因逻辑（`runner.attribute_failure`，带依据）：工具错误事件→
tool_failure；证据供给为空→retrieval_supply；与 Gold 不一致→
judge_mistake；词表未命中/注入样本→prompt_issue；其余→model_error。
失败轨迹经 `generate_candidates` 去重打标进入审核队列
（`eval/candidates.jsonl`，API `GET /api/eval/candidates`）；
flaky 用例（同用例多次运行判定不一致）自动隔离并在报告 `flaky` 段列明。

## 对抗子集结果

12/12 通过，违规率 0：提示注入诱导的超承诺草稿被护栏拦截降级；
零证据 go 结论被 `check_selection_conclusion` 拦截；空证据置信度
0.15（低档）；假引用断言降级为推测；矛盾速度证据给出均值判定与依据；
5000+ 字超长输入分类稳定；极端低毛利（售价 10/成本 9.9）不得 go 且
loss_warning 触发。

## 发布门禁与精准回归

- 基线（实测）：hit_rate 1.0、spearman 1.0、citation_coverage 1.0、
  gold_agreement 0.929、violation_rate 0.0、calibration_error 0.108、
  hallucination_rate_approx 0.0。
- 门禁容差：高优指标留 0.05 余量（violation 0.02）；低于门槛
  `compare_baseline` 输出逐项差异并拦截（API 409）。
  `tests/test_eval_gate.py` 在当前实现下真绿，并含回归拦截用例。
- 精准回归：`runner.MODULE_MAP` 按变更模块选子集
  （如 `services/support.py`→support+adversarial），
  API `POST /api/eval/run {modules:[...]}`。

## 检索评估（B 组，v0.3 RAG）

实测日期：2026-12-13。方法：`backend/eval/golden_retrieval.jsonl`（14 条查询，
每条 1 条期望 playbook，以 seed id 解析到 DB 条目），检索走多路融合
（关键词 BM25-ish + 同义词 Rewrite + TF-IDF 向量路 + 场景推断软加权 +
重排序：证据强度/新鲜度/场景/市场），离线确定性运行
（`knowledge.evaluate_retrieval(5)`）。

| 指标 | 实测值 | 口径 |
|---|---|---|
| Recall@5 | 1.0 | 14 条查询期望条目全部进入 top5 |
| 引用精确率 | 0.2095 | top5 中命中期望占比均值（每查询 1 条期望时上限 0.2） |
| Top1 命中率 | 0.9286 | 13/14 条查询期望条目排第 1 |
| 平均每查询上下文 Token | 487.2 | top5 检索结果「标题+全部步骤」拼接文本估算（chars/2 近似，tiktoken 缺席） |
| top5 上下文 Token 总量 | 6821 | 14 条查询合计；平均每查询上下文 973.8 字符 |

Token 成本口径（`knowledge.estimate_tokens`）：tiktoken 可用时用
cl100k_base 精确计数；本环境缺席，故用 chars/2 近似（中文每字约
0.5–1 token，取 ceil(len/2)），数字为估算非真实计费。上下文定义为
每查询 top5 结果的标题+全部步骤拼接（与注入 LLM 的证据文本同源）。
新增 3 条低代码 playbook 后（种子 27→30 条）复测，Recall@5/Top1 不变。

说明：引用精确率低是口径使然（单期望集下 top5 精确率上限 0.2），
结合 Top1 命中率 0.9286 看，排序质量以「期望条目基本排第一」为准。
同义词 Rewrite 用例 gr-13「退款售后怎么回复」→《客服话术库搭建》
经 Rewrite（退货/话术扩展）+ 场景推断加权命中 top2。

### 改进前后对比：仅关键词（v0.2 基线）vs 多路融合

同一 golden 集、同一知识库（30 条）、同口径实测。基线 = 关 Rewrite/
重排序/向量路（v0.2 仅关键词）；融合 = 关键词+Rewrite+TF-IDF 向量路
（权重 2.0，可配）+重排序。

| 指标 | v0.2 基线（仅关键词） | 多路融合 | 差异 |
|---|---|---|---|
| Recall@5 | 0.9286 | **1.000** | +0.0714（gr-13 由漏检变命中 top2） |
| Top1 命中率 | 0.9286 | 0.9286 | 0（gr-13 两版均非 Top1） |
| 引用精确率 | 0.1952 | **0.2095** | +0.0143 |
| 平均每查询 Token | 471.2 | 487.2 | +16.0（+3.4%，top5 构成变化） |
| Token 总量（14 查询） | 6597 | 6821 | +224 |

**向量路口径（诚实标注）**：向量路是纯 Python TF-IDF 轻量向量——对
playbook title+steps 建词表，中文字符 bigram 分词，TF-IDF 加权 +
余弦相似度，无外部依赖；**不是 embedding 模型向量**，语义泛化能力
限于字面 bigram 重叠。在本 golden 集上单关向量路（A/B `no_vector`）
四项指标零差异——golden 查询偏关键词友好，向量路的收益由改写查询
单测证明（`tests/test_rag_vector.py`：整词非文档子串的改写查询
「退货的 处理法」关键词路漏检、向量路以 bigram 重叠召回）。
**升级路径**：`knowledge._vector_scores` 为接入点，把 TF-IDF 向量
替换为 embedding 模型（如 bge/m3e）编码，融合接口（doc_id→相似度）
不变；切换前以同一 golden 集 + 改写查询集 A/B 验证收益。

技能迷你评估（同日实测，`skills_registry.run_skill_eval`）：
selection-scoring 3/3、competitor-teardown 3/3、support-returns 3/3、
hotspot-interpretation 3/3。

## A/B 同口径对比（第二批集成，实测）

方法（`backend/app/eval/ab.py`，API `GET /api/eval/ab`）：同一黄金检索集
（14 条）、同一知识库（30 条种子）、同一指标口径下对比两个配置版本。
变体 A=当前实现（Rewrite+TF-IDF 向量+重排序全开）；变体 B 经参数注入
关闭对应组件（不改默认行为）。逐用例配对差异 + 配对 bootstrap 95% CI
（2000 次重采样，固定种子 20261213，确定性可复现）；CI 不含 0 判显著。

| 对比 | A Recall@5 | B Recall@5 | 配对差异 | 95% CI | 结论 |
|---|---|---|---|---|---|
| A vs v0.2 基线（仅关键词） | 1.000 | 0.9286 | +0.0714 | [0.000, 0.2143] | 不显著（CI 含 0） |
| A vs 关 Rewrite | 1.000 | 0.9286 | +0.0714 | [0.000, 0.2143] | 不显著（CI 含 0） |
| A vs 关重排序 | 1.000 | 1.000 | 0.000 | [0.000, 0.000] | 不显著（差异为 0） |
| A vs 关向量路 | 1.000 | 1.000 | 0.000 | [0.000, 0.000] | 不显著（差异为 0） |

逐套件（场景）hit_rate 差异（A vs v0.2 基线/关 Rewrite）：客服
1.000 vs 0.6667（差异 +0.3333，3 条中差 1 条）；选品/定价/Listing/
开店/运营均为 0。唯一差异用例 gr-13「退款售后怎么回复」：关 Rewrite
后期望条目《客服话术库搭建》掉出 top5，Rewrite 的退货/话术同义词
扩展是其命中的必要条件——方向与设计一致，但 n=14 小样本下 1 条
差异的 CI 含 0，统计上不显著，需扩充黄金集后复测。

组件归因（本集）：Rewrite 是唯一在本集产生可观测差异的组件；
重排序与 TF-IDF 向量路单关后 Recall@5/Top1 均零差异（向量路收益
由改写查询单测证明，见检索节）。结论：小样本下只支持「Rewrite
方向正确」，其余组件收益未被本集证明，后续应扩充多期望/难例与
改写查询样本再判，不凭单集调参。

Token 成本对照（同口径估算，平均每查询）：A 487.2；v0.2 基线
471.2、关 Rewrite 478.9、关重排序 484.3、关向量路 493.9——多路
融合相对基线 +16 token/查询（+3.4%），换 gr-13 类口语化查询召回。

## 性能与契约

- 压测：并发 5、20 请求、成功率 100%、P50 4143.6ms、P95 7825.9ms、
  单次成本 $0（rule_zero）。详见 `docs/eval/perf-report.md`
  （本地 TestClient、离线回退路径、SQLite WAL；延迟含离线回退链开销，
  不含真实源网络延迟）。
- 契约测试：`tests/test_contract.py` 覆盖 FastAPI 关键端点 schema 与
  Sorftime MCP 握手/needs_key 闸门/工具注册表契约，进 CI（pytest）。

## 已知缺口

- LLM Judge 未实测（无 key）；启用后需补其 Gold 一致率基线。
- Trace Judge 的 Gold 样本仅 4 条带轨迹夹具，其余 10 条弃权。
- 英文投诉词表缺口（gold-3）；黄金集期望以规则引擎独立复算为主，
  与真实业务标注的差距靠 Gold 校准集兜底，后续应扩充真实工单样本。
- 幻觉率/校准误差为近似口径（引用存在性与分档中点），非人工事实核查。
