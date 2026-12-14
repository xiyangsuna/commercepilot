# Tasks

- [x] 1.1 analysis_chain.py：六阶段编排（understand/plan/gather/experts/critic/synthesize）、阶段落库（analysis_chain_runs/analysis_stages）、硬门槛、规则专家+LLM 降级、Critic 成对回应、敏感度扰动
- [x] 1.2 analysis_chain_router.py：POST plan / POST start（后台执行+wait 同步）/ GET {run_id} / GET runs
- [x] 1.3 analysis_graph.py：run_analysis 结果注入 quick_screen 快速初筛标注（兼容既有字段）
- [x] 1.4 前端 AnalysisStudio.tsx：深度链条区（计划确认/编辑、六阶段时间线真实轮询、证据卡展开、专家发现、Critic 成对、结论区）+ 快速初筛分区标注；组件内 chainFetch，错误用 friendlyError
- [x] 1.5 测试 test_analysis_chain.py：理解/计划、门槛（来源<2→证据不足）、富样本全链、阶段落库、路由 plan/start/轮询/列表、快速初筛标注；全绿
- [x] 1.6 验收真跑「车载收纳现在入场晚不晚」：≥3 子问题、≥3 真实证据、≥2 专家发现、≥1 Critic 质疑及回应、带置信度与敏感度结论（或诚实证据不足）；阶段耗时与完整链条 JSON 落 backend/evidence/deep-analysis-chain/
- [x] 1.7 前端 build 通过；openspec validate --strict 通过后 archive -y
