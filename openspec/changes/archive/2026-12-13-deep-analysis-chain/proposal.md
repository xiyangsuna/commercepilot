# Proposal: deep-analysis-chain 核心 Agent 分析链条重做（六阶段真实调查链）

## Why

用户反馈现有分析「很垃圾，太快了」，看不出真实调查过程：旧链路
`POST /api/analysis/start` 是同步一口气跑完 plan→gather→analyze→
critic→synthesize 的规则快速路径，前端只能事后回放轨迹，用户无法
在调查开始前确认/编辑调查计划，也看不到逐阶段真实进度、逐工具
取证记录与质疑-回应成对过程。结论即使带证据链，也容易被读成
「秒出结论」。需要把核心分析重做为可观察、可干预、可审计的
六阶段真实链条，并给结论加硬门槛，防止证据不足时冒充深度结论。

## What Changes

- 新增六阶段链条编排 `backend/app/agents/analysis_chain.py`：
  1. 任务理解（understand）：复述问题、识别决策类型
     （类目进入 category_entry / 竞品对比 competitor_compare /
     价格战 price_war / 通用 general）、提取关键词、列出缺失信息
     与默认假设（明示口径）。
  2. 调查计划（plan）：子问题清单，每子问题含所需证据、拟调用
     工具、证据标准（样本量/独立来源数）与理由；计划可先返回
     前端确认/编辑（增删改子问题）后执行。
  3. 取证（gather）：逐个真实工具调用——选品数据
     （selection.analyze + selection_deep.price_distribution）、
     热点（hotspots.list_hotspots + watchlist.rank_hotspots）、
     品牌 SOV（brands.list_brands + competitor_breakdown 集中度）、
     知识库 playbook（knowledge.search）、成本测算
     （merchant_config.resolve + selection.calc_profit）。每步记录
     来源、抓取时间、样本量、关键数字与工具调用记录；证据卡可
     展开。无 key 时用现有真实源（苏宁回退链等）与规则引擎，
     口径明示，不编造；工具失败记录为缺失证据，不静默吞掉。
  4. 多专家分析（experts）：选品/趋势/品牌/客服影响四专家并行
     （线程池）产出结构化发现，每条带证据引用 id 与口径标注。
     无 LLM key 时用确定性规则专家（基于证据数字生成发现，标注
     「规则专家」口径）；有 LLM（桥接/DeepSeek，LLMExecutor 可用）
     时走 LLM 路径并用 guardrails.validate_claims 校验引用，
     无效引用降级为推测；LLM 失败降级规则专家并明示原因。
  5. Critic 质疑（critic）：逐条挑战专家发现的假设、找反证
     （价格样本不足、单平台偏差、成本口径、演示占比等，复用
     critic.critique 并扩展到链条发现）、做敏感度扰动（复用
     selection_deep.sensitivity_for_candidate 的翻转点）；每条
     质疑产出成对回应（接受并下调 / 以证据反驳 / 需补证），
     质疑与回应成对记录。
  6. 结论合成（synthesize）：置信度结论（复用
     analysis.compute_confidence）+ 证据链（复用
     analysis_graph.build_evidence_chain 结构）+ 敏感度表
     （selection_deep 敏感度 + analysis_graph.build_sensitivity_chart
     兼容）+ 行动建议 + 风险与未知项。
- 硬门槛（gate）：独立证据来源 <2 个，或 Critic 阶段未跑完
  （status != completed），或带价真实样本不足且结论依赖价格时，
  不得给出 go/watch/no_go 结论，结论改为「证据不足」
  （verdict=insufficient_evidence）并逐项列出缺什么。门槛判定
  本身作为结构化字段输出（gate: passed/failed + reasons）。
- 阶段落库：新增 `analysis_chain_runs` 与 `analysis_stages` 表
  （stage/status/started_at/finished_at/duration_ms/input/output/
  evidence_refs），阶段状态真实落库，前端轮询读取真实状态，
  禁止假进度条。
- 新增路由 `backend/app/agents/analysis_chain_router.py`：
  POST /api/analysis/chain/plan（生成计划）、
  POST /api/analysis/chain/start（带确认计划执行，立即返回
  run_id 后台执行）、GET /api/analysis/chain/{run_id}（阶段记录
  +结论，轮询）、GET /api/analysis/chain/runs（列表）。
  main.py 注册由协调者合并（两行）。
- 旧快速路径保留：`POST /api/analysis/start` 响应新增
  `analysis_mode: "quick_screen"` 与 `mode_label: "快速初筛"`
  （在 analysis_graph.run_analysis 结果注入，保持既有字段兼容），
  前端文案同步标注「快速初筛」，与深度分析分区，不得冒充
  深度结论。
- 前端 `AnalysisStudio.tsx` 改造：顶部双分区（深度分析链条 /
  快速初筛）；深度区含问题输入→生成计划→计划确认/编辑区
  （增删改子问题）→确认执行→六阶段时间线（真实轮询阶段状态、
  每阶段耗时）→证据卡展开→专家发现列表→Critic 质疑-回应
  成对展示→结论区（置信度/敏感度表/行动建议/风险未知/门槛
  状态）；快速初筛区保留旧链路结果展示并明示口径。错误展示
  用 friendlyError，禁止原始异常外抛。api.ts 不直接改：组件内
  fetch 封装（API_BASE 同源逻辑），api.ts 方法补丁清单随汇报
  给协调者。

## Impact

- Affected specs: deep-analysis-chain（新增六阶段链条、硬门槛、
  阶段落库与轮询、快速初筛标注四项需求）。
- Affected code: 新增 `backend/app/agents/analysis_chain.py`、
  `backend/app/agents/analysis_chain_router.py`、
  `backend/tests/test_analysis_chain.py`；修改
  `backend/app/agents/analysis_graph.py`（run_analysis 结果注入
  quick_screen 标注，不改既有字段语义）、
  `frontend/src/components/AnalysisStudio.tsx`（链条时间线改造）。
  main.py 与 api.ts 由协调者合并（汇报给出确切补丁）。
- API 兼容：旧 `/api/analysis/start` 与 `/api/analysis/deep/*`
  字段不变，仅新增标注字段；新链条端点独立命名空间
  `/api/analysis/chain/*`，与 `/api/analysis/{aid}` 路径段数
  冲突由注册顺序处理（chain 路由须先于 {aid} 注册或用
  runs/plan 等字面段——见 design）。
