# Design: deep-analysis-chain

## 阶段模型

六阶段固定顺序：`understand → plan → gather → experts → critic →
synthesize`。每阶段是一个纯编排函数：输入 dict → 输出 dict，
由 `run_chain` 顺序驱动；阶段开始/结束即写 `analysis_stages`
（status: pending/running/completed/failed/skipped），记录
started_at/finished_at/duration_ms/input/output/evidence_refs。
任一阶段抛异常：该阶段标 failed、错误信息落库（友好文案 +
技术 detail 分开存），后续阶段标 skipped，run 标 failed；
synthesize 阶段即使上游部分工具失败也应尽量产出「证据不足」
结论（工具级失败不等于阶段失败，见取证）。

`POST /api/analysis/chain/plan` 只跑 understand+plan（同步，
秒级），返回 understanding 与可编辑 plan，不落 run（无副作用，
可反复生成）。`POST /api/analysis/chain/start` 接收
{question, market, budget_cny, sub_questions（确认后的计划，
可增删改）, decision_type?}，落 run（status=running）后在
后台线程执行六阶段（understand/plan 以确认计划为准重放落库，
保证时间线完整），立即返回 run_id。同步模式参数
`wait=true` 供测试/验收直接等完成。前端以 1.5s 间隔轮询
GET /{run_id} 直到 status 进入 completed/failed。

## 任务理解（understand）

- 决策类型识别（确定性关键词规则，命中词随输出）：
  price_war（价格战/降价/跟价/打价/低价竞争）>
  competitor_compare（竞品/对比/对手/头部/集中度）>
  category_entry（入场/晚不晚/时机/能不能做/值得做/选品/
  可行/风口/红海/蓝海）> general。类目进入与旧
  entry_timing/feasibility 对应，输出同时带 legacy
  analysis_type（复用 analysis.detect_analysis_type）供旧服务
  复用（trend/risk 等）。
- 关键词：复用 analysis.extract_keyword。
- 复述：模板化复述（决策类型 + 关键词 + 市场 + 预算），不调用
  LLM 编造语义。
- 缺失信息（确定性清单）：问题未提预算→「预算未明确，默认
  ¥10,000（可改）」；market=both→「目标市场未锁定（国内/
  跨境）」；未提平台→「目标平台未指定，价格带为跨平台样本」；
  未提拿货价/成本→「自有拿货价未提供，利润测算依赖商家成本
  配置/默认参数（待确认）」；未提时间窗口→「决策时间窗口
  未指定」。每条缺失带 impact（影响哪类结论）。

## 调查计划（plan）

基线子问题来自 analysis.build_plan 的 PLAN_TEMPLATES（按
legacy analysis_type），再按决策类型模板
（analysis_graph.ANALYSIS_TEMPLATES）补骨架子问题去重；
每子问题扩展为：{id, question, evidence_needed[], tools[],
evidence_standard{min_real_samples, min_independent_sources},
rationale}。工具映射（evidence kind → 真实工具名）：
product/price→selection.analyze + selection_deep.price_distribution；
hotspot/trend→hotspots.list_hotspots + watchlist.rank_hotspots；
brand→brands.list_brands + analysis.competitor_breakdown；
playbook→knowledge.search；profit→merchant_config.resolve +
selection.calc_profit + selection_deep.sensitivity_for_candidate；
risk→analysis.risk_analysis；support→support 政策/退货口径
（support_policy + risk_analysis.return_risk）。
计划保证 ≥3 子问题；用户编辑后子问题可增删改，执行时以确认
计划为准，取证工具按子问题 tools 并集调度（去重后逐个真实
调用），未被任何子问题引用的工具不调用（计划真实驱动取证）。

## 取证（gather）

工具执行器 `_run_tool(name, fn)`：计时、捕获异常、产出
tool_call 记录 {tool, status: ok/failed/skipped, started_at,
duration_ms, sample_count, source, note}。证据条目统一结构：
{id（ev-chain-N）, kind, title, source, platform, url,
fetched_at, is_demo, sample_count, key_numbers{}, tool,
sub_question_ids[], detail{}}。独立来源计数口径：对非演示
证据的 source 字段去重计数（演示证据不计入独立来源门槛）。

具体取证：
1. selection.analyze(keyword, market, budget, use_real=True)：
   候选、price_band、real_products、data_status、missing_items。
   每个带价真实商品生成 product 证据（上限 30，key_numbers
   含价格）；候选生成 selection 证据（总分/判定/毛利/口径）。
   data_status 非 real 时按原样记录，不回退演示冒充。
2. selection_deep.price_distribution(real_products)：分布与
   空白带证据；样本不足时其 insufficient_note 作为证据
   detail 明示（status=insufficient_data 也产证据条目，标注
   缺失）。
3. hotspots.list_hotspots + watchlist.rank_hotspots：与关键词
   匹配的热点证据（velocity/corroboration/来源数）；watchlist
   命中标注。热点池含演示源时 is_demo 按条目标记透传。
4. brands.list_brands + analysis.competitor_breakdown(products)：
   品牌 SOV 证据（类目相关品牌 top、SOV、情绪）——brands 服务
   当前为种子数据（is_demo=True 透传明示）；集中度/卖点词/
   VOC 证据来自真实商品 breakdown。
5. knowledge.search(q=keyword, scene=按决策类型映射,
   market)：playbook 证据（复用 playbook_to_evidence 字段并
   扩展 key_numbers：条数/场景）。
6. merchant_config.resolve(platform, category=keyword,
   product_name=候选名) + selection.calc_profit：成本测算
   证据——售价取真实价格带中位（无则候选价，无则跳过并记录
   缺失）；成本取配置拿货价（缺失则用候选 cost 并标注
   cost_basis 与「默认参数待确认」）；费率缺失逐项列入
   assumptions_missing，不静默填 0 冒充真实。

取证输出：evidence[]、tool_calls[]、gather_context（候选、
breakdown、trend、risk、distribution、cost_calc、brands、
hotspots、playbooks、data_status、priced_count、platforms、
distinct_shops、independent_sources、missing_evidence[]）。

## 多专家（experts）

四专家：selection（选品）、trend（趋势）、brand（品牌）、
support_impact（客服影响）。线程池并行（max_workers=4），
每专家只接收其相关证据子集 + 结构化数字（上下文隔离，沿用
build_expert_inputs 思路扩展客服专家）。

- 规则专家（默认/无 LLM）：确定性函数，基于证据数字生成
  finding {id, expert, title, text, evidence_ids[], caliber:
  "rule", confidence_note, metrics{}}。无相关证据时产出
  「证据缺失」型发现（标注缺什么），不编造数字。客服影响
  专家基于退货率估计、VOC 痛点、价格带与 playbook 售后
  条目推导工单压力（口径明示为规则推导，非实测工单量）。
- LLM 专家（llm_config.enabled 时）：经 LLMExecutor 风格
  调用——本模块不直接复用 runtime.LLMExecutor.run_expert 的
  工具循环（取证已由 gather 完成，专家只做基于证据的归纳），
  而是调用 LLMClient.chat_json 要求结构化 findings，并用
  guardrails.validate_claims 校验 evidence_ids：无效引用
  降级 speculated 并在 finding 标注；LLM 异常/未启用 →
  降级规则专家，finding.caliber="rule" 且阶段输出记录
  llm_degraded_reason。数值仍只来自证据 key_numbers，LLM
  文本中的数字不作为结论数字来源（结论数字由规则合成）。

## Critic（critic）

- 复用 critic.critique(claims, evidence, context)：claims 由
  专家 findings 映射（kind/agent/text/evidence_ids）；context
  由 gather_context 组装（priced_count、platforms、
  distinct_shops、demo_ratio、data_status、candidate、
  breakdown）。
- 扩展质疑（链条特有）：独立来源 <2 → evidence_insufficient
  (high)；某专家发现引用证据全部为演示 → data_quality；
  成本测算 assumptions_missing 非空 → caliber_mismatch；
  敏感度翻转点距基准过近（退货率翻转点 ≤ 基准+5pp 或售价
  翻转点 ≥ 基准价 95%）→ sensitivity_fragile。
- 敏感度扰动：selection_deep.sensitivity_for_candidate(candidate)
  产出翻转点，作为 critic 阶段输出 sensitivity，并供
  synthesize 复用（避免重复计算口径漂移）。
- 成对回应：每条质疑生成 response {challenge_id, stance:
  accepted/refuted/needs_evidence, text, evidence_ids[],
  effect: "结论下调/置信度扣减/维持"}。回应规则确定性：
  样本不足类→accepted（列入缺失项）；单平台偏差且实际
  platforms≥2→refuted（引证据）；成本口径类→accepted 并
  标注待确认；敏感度脆弱→accepted 并写入风险项。质疑与
  回应以 pairs[] 成对输出，未决质疑（accepted 且未补证）
  进入结论 limitations。

## 结论合成（synthesize）与硬门槛

- 置信度：analysis.compute_confidence(evidence, challenges,
  priced_count)（challenges 取未决集）。
- 证据链：analysis_graph.build_evidence_chain(findings→claims,
  evidence, conclusion_text, confidence)。
- 敏感度表：critic 阶段 sensitivity（selection_deep 口径）
  + build_sensitivity_chart(candidate, risk, confidence)
  兼容图表数据；无候选/样本不足时为 null 并明示原因。
- 候选判定：候选 verdict（go/watch/no_go/insufficient_data）
  为基线；门槛判定：
  gate.failed 条件（任一）：
  a. independent_sources < 2；
  b. critic 阶段 status != completed；
  c. priced_count < MIN_PRICED_SAMPLES(5) 且候选判定依赖
     价格（候选存在且 price_basis=real_median）——样本不足
     时选品服务本身已给 insufficient_data，此处双保险。
  门槛失败 → verdict="insufficient_evidence"，结论标题
  「证据不足」，missing_items 逐项列出（独立来源缺口、样本
  缺口、未决 high 质疑、成本缺失项、工具失败项）；门槛通过
  → verdict=候选判定（无候选时 watch 并说明）。
- 行动建议：按 verdict 与未决质疑生成（补证动作、进
  Pipeline、观察、暂缓），每条带触发条件文本。
- 风险与未知项：risk_analysis + 未决质疑 + 缺失信息 +
  敏感度脆弱点汇总。

## 落库

```sql
CREATE TABLE IF NOT EXISTS analysis_chain_runs(
  id TEXT PRIMARY KEY, question TEXT, market TEXT,
  budget_cny REAL, status TEXT, decision_type TEXT,
  keyword TEXT, plan_json TEXT, conclusion_json TEXT,
  created_at TEXT, updated_at TEXT, finished_at TEXT);
CREATE TABLE IF NOT EXISTS analysis_stages(
  id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT,
  stage TEXT, seq INTEGER, status TEXT,
  started_at TEXT, finished_at TEXT, duration_ms INTEGER,
  input_json TEXT, output_json TEXT, evidence_refs_json TEXT,
  error TEXT, UNIQUE(run_id, stage));
```

建表在 analysis_chain.ensure_chain_schema() 幂等执行（沿用
merchant_config/watchlist 的 ensure_schema 模式，不改 db.py
既有 schema 文件边界）。input/output 以 JSON 落库；output
过大时截断 products 明细（证据条目已含关键数字，原始商品
列表只存前 30 且与 selection 证据 detail 一致）。

## 路由与注册顺序

`GET /api/analysis/chain/runs` 与 `GET /api/analysis/chain/{run_id}`
均为 4 段路径，与既有 `GET /api/analysis/{aid}`（3 段）不
冲突；`POST /api/analysis/chain/plan|start` 同理。协调者
main.py 两行：

```python
from .agents.analysis_chain_router import router as _analysis_chain_router
app.include_router(_analysis_chain_router)
```

## 快速初筛标注

analysis_graph.run_analysis 的 result 新增：
`analysis_mode="quick_screen"`、`mode_label="快速初筛"`、
`mode_note="规则快速路径：同步单轮分析，未经六阶段深度链条与硬门槛校验，仅供初筛"`。
旧记录（已落库）缺字段时前端按缺失处理（normalize 兜底
标注为快速初筛，口径一致）。deep/start 同走 run_analysis，
同样带标注——模板启动仍是快速路径，深度结论只认链条端点。

## 前端结构

AnalysisStudio 顶部模式切换（深度分析链条 / 快速初筛）：
- 深度区：问题输入 → 「生成调查计划」→ 计划卡（任务理解
  摘要 + 子问题可编辑列表：改文本/删/增，工具与标准只读
  展示）→「确认计划并执行」→ 六阶段时间线（轮询
  /chain/{run_id}，阶段状态/耗时/输入输出摘要真实呈现，
  进行中阶段显示已用时计时而非假进度条）→ 证据卡网格
  （展开看 key_numbers/detail/来源/抓取时间）→ 专家发现
  （按专家分组，引用证据 id 可点定位）→ Critic 成对卡
  （质疑+回应+立场）→ 结论区（verdict 徽章/置信度构成/
  敏感度表/行动建议/风险未知/门槛状态与缺失项）→ 历史
  run 列表（/chain/runs，可回看）。
- 快速初筛区：保留既有旧链路 UI（模板/证据链图/敏感度图/
  导出/轨迹），标题与文案明确「快速初筛」，并提示深度结论
  请走链条。
- 组件内 chainFetch 封装（API_BASE 同源逻辑，与 deepFetch
  一致）；错误统一 friendlyError。
