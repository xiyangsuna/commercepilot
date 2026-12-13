# Proposal: v0.2 深度分析 + 真实数据 + 分析驱动决策链

## Why

v0.1 已交付多 Agent 骨架与演示数据分析，但演示价格撑不起真实决策。
用户 2026-12-13 16:55/16:57 两条指令定调 v0.2：

1. **这是 Agent 项目，核心卖点是分析能力，不是电商 SaaS 平台。**
   前端只是观察 Agent 工作的窗口。v0.2 头号功能是「深度分析」：
   用户提一个分析问题，Agent 团队先出调查计划、按计划取证、多专家
   分析、Critic 质疑、证据不足自动补查，最后给带置信度与证据链的
   结论。推理轨迹全程可见。
2. **真实数据先只用 Shopme 国内数据**（免 Key，审查包源码后直连其
   HTTPS API）；Sorftime 只留客户端骨架与 needs_key 状态，跨境暂用
   Shopme 速卖通 + 公开源并明示覆盖有限。
3. **全流程一条龙保留，叙事改为「Agent 分析驱动的开店决策链」**：
   每一步产物都是分析结论（选品分析、定价分析、Listing 策略分析、
   开店可行性分析），审批门保留。
4. **知识库是 Agent 的经验记忆**：国内外帖子与课程资源沉淀为带引用
   的 playbook，分析时检索引用；前端知识库页只是查看/导入入口。
5. **GitHub 展示页**：README 以 Agent 分析架构开篇，主视觉为深度
   分析现场截图；前端代码分割解决包体积警告。

## What Changes

- 新增深度分析模式：调查计划 → 取证 → Trend/Brand/Selector 分析 →
  Critic 质疑 → 迭代补查（上限 2 轮）→ 报告（结论/置信度/证据链/
  反方证据/敏感度/下一步）。新增 Critic Agent（第 8 个专家，团队共
  9 个 Agent 含 Supervisor）。推理轨迹落库，API：
  `POST /api/analysis/start`、`GET /api/analysis/{id}`、
  `GET /api/analysis/{id}/trace`、`POST /api/analysis/{id}/followup`。
- 分析深化：竞品拆解（价格带分布、集中度、卖点词频、评价 VOC 痛点
  聚类——数据不可得时明示缺失）、趋势生命周期推断、风险分析、机会
  评分逐项解释。LLM 叙事受护栏约束（断言必须引用证据 ID）；无 key
  时规则分析产出结构化结论，数字与证据真实。
- Shopme 直连客户端：审查 npm 包源码后实现 HTTPS 直连（search/detail），
  真实商品/竞品价/1688 货源价进选品与利润测算；provenance 全程带
  source/platform/url/fetched_at/is_demo；缓存 TTL + 限流退避；
  不可达回退演示数据并明示；搜索词发往 Shopme 的事实在文档与 UI 注明。
- Sorftime MCP 客户端骨架：JSON-RPC 握手与工具清单验证，健康状态
  needs_key；不作为 v0.2 完成条件。
- 公开热点源扩容：微博热搜/知乎热榜/V2EX/少数派/掘金等逐个真验证，
  按源 TTL 分层刷新。
- Pipeline 决策链：新增 Listing Agent 与 Launch Agent；LangGraph
  Pipeline 图（分析→选品→货源→利润复核→Listing 策略→开店可行性→
  运营日历），三审批门 interrupt，产物落库，可导出 Markdown 开店包。
  开店只产出分析与清单，不代替用户注册。
- 知识库：Knowledge 摄入管线（V2EX/RSS/GitHub 配方/公开课程目录等
  真验证来源 + 手动 URL/文本导入），playbook 结构化沉淀 ≥20 条带引用
  种子，分析与选品/Listing 结论引用 playbook。
- 前端：React.lazy 代码分割；「分析现场」为核心页（调查计划卡、
  推理轨迹时间线、Critic 质疑与回应、证据链展开、置信度与敏感度
  图）；决策链工作台；知识库查看/导入页；选品接真实搜索与
  provenance 徽章；骨架屏与错误态。
- README 大改：徽章、演示站置顶、分析架构开篇、主视觉换分析现场
  截图、真实数据与 provenance 章节；仓库 About Website/Topics 完善。

## Impact

- 后端新增模块：sources/shopme.py、sources/sorftime.py、
  agents/critic.py、agents/analysis_graph.py、agents/pipeline_graph.py、
  agents/listing.py、agents/launch.py、knowledge/（摄入+检索）、
  services/analysis.py；DB 新增 analysis_runs/trace_events/artifacts/
  playbooks/product_cache 表。
- API 新增 analysis、pipeline、knowledge 三组端点；既有端点兼容。
- 前端重构为按页签分包，新增 AnalysisStudio、PipelineWorkbench、
  KnowledgePanel 组件。
- v0.1 的 38 项测试保持全绿；新增深度分析、Shopme、Pipeline、
  知识库、Listing 护栏等测试。
