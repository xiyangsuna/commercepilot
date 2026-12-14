# deep-placement 证据报告：模块放置调整

日期：2026-12-13
OpenSpec 变更：openspec/changes/deep-placement（validate --strict 通过后实施，收尾 archive -y）

## 放置前后对照表

| 能力 | 调整前 | 调整后 | 依据（频率×决策归属） |
|---|---|---|---|
| 自动化提案审批 | 管理后台自动化页有完整审批；运营端今日行动行动队列中已有提案行内按钮（但 api.decideProposal 的 decision 值与后端契约不一致，实际 422） | 运营端「今日行动」新增「自动化提案审批」区（待审批列表+批准/驳回+最近已处理），行动队列共用同一决策逻辑；管理后台提案区改只读状态列表并标注已迁移 | 提案审批是高频日常运营决策 → 运营端；开关/调度是低频治理 → 管理后台 |
| 运行记录 | 仅管理后台「运行记录」（含审批治理动作） | 运营端智能支撑新增「我的运行」只读视图（列表+只读回放+历史选品结论查询）；管理后台全量治理视图不动 | 回看自己运行是高频只读 → 运营端；治理审批保留管理后台与今日行动 |
| 知识库导入 | 运营端知识库页内嵌导入表单（接口 admin-only，operator 提交必然 403） | 运营端只读检索+详情，侧栏明示导入位置；管理后台新增「知识库管理」承载导入 | 导入是知识治理写动作 → 管理后台 |
| 结论沉淀审批 | 运营端经营复盘有「批准并沉淀」按钮（接口 admin-only，operator 必然 403） | 运营端只读草稿预览+「沉淀审批在管理后台」提示与跳转；管理后台知识库管理承载批准/驳回+沉淀记录 | 沉淀审批是知识治理 → 管理后台 |
| 选品成本口径 | 候选详情只有一行「成本口径」文字；「去管理端补商家成本」按钮对 operator 也显示（点了进管理后台 403 页） | 选品页新增「成本口径（只读）」区：候选集 cost_basis 聚合分布+选中候选口径徽章/说明/可信度影响；admin 显示去管理后台确认成本，operator 只显示位置提示 | 成本口径判断是选品当场高频只读信息 → 运营端指示；成本配置维护 → 管理后台 |
| 上架物料 | 同页并列两个生成入口：「启动物料流水线」（PipelineWorkbench）与「上架物料生成」（ListingMaterials），先后关系靠猜 | 单一工作台四步链：①带入选品结论与参数 → ②生成物料与版本（ListingMaterials 区段）→ ③开店计划流水线与审批门 → ④导出与产物；顶部步骤指示由物料/流水线真实状态驱动 | 一条业务链一个工作台，消除入口歧义 |
| 深度分析 | 运营端智能支撑 | 不变 | — |
| 客服处理 | 运营端今日运营 | 组件不变；导航分组归「客户中心」域由协调者按领域地图重排 | 领域地图校正（2026-12-13 22:12） |

领域地图校正（2026-12-13 22:12，用户批准正统电商领域地图）：上架物料
单一工作台归「商品中心」域，成本口径指示在商品中心选品页，提案审批在
今日运营（今日待办内联），我的运行在智能支撑，知识库管理在管理后台
配置中心。导航分组最终由协调者按领域地图重排，本模块补丁清单只给出
路由 key 与组件名。

## 每项落点文件

1. 提案审批→运营端：`frontend/src/components/Overview.tsx`
   - 新增「自动化提案审批」SectionCard：pendingProposals 列表（标题/理由/自动评估/状态）+ 批准/驳回按钮 + 最近已处理 5 条 + 空状态。
   - decideProposal 改为组件内正确契约调用：POST /api/automation/proposals/{id}/decide，decision 映射 approve→approved、reject→rejected；409 映射「提案已被处理，请刷新后重试」，其余错误走 friendlyError。行动队列提案行共用同一函数。
   - 发现的历史 bug：api.decideProposal 发送 approve/reject，后端要求 approved/rejected（422）。已列入补丁清单由协调者修 api.ts；修复后 Overview 可切回 api.decideProposal。
   - `frontend/src/components/AutomationPanel.tsx`：提案区改只读（列「审批位置」替代操作列），删除 decide 逻辑，标题/描述/指标提示标注已迁移；开关与日志不动。
2. 我的运行：`frontend/src/components/MyRuns.tsx`（新建）
   - api.runs() 列表 + api.runDetail() 只读回放抽屉（步骤/证据/结论/审批记录，无批准/拒绝）；待审批运行以 Alert 提示去今日行动（onGoToday prop）。
   - 历史选品结论：关键词 → api.selectionDeepHistory() 展示命中徽章、回填状态与实际毛利。
   - props：`{ onAnalysis?: (q: string) => void; onGoToday?: () => void }`，均可选，未接线时页面仍完整可用（仅少跳转按钮）。
3. 知识库分工：
   - `frontend/src/components/KnowledgePanel.tsx`：删除导入表单与 importPlaybook 逻辑，保留检索/筛选/详情；侧栏改为「知识治理说明」明示导入与沉淀审批在管理后台；空状态文案同步。
   - `frontend/src/components/admin/KnowledgeAdmin.tsx`（新建，默认导出 KnowledgeAdmin）：KPI（条目数/待审批草稿/已沉淀/用户导入）+ playbook 列表检索与详情 + 导入表单（api.importPlaybook → POST /api/knowledge/import）+ 结论沉淀审批（GET /api/review/deep/conclusions/draft 列表，批准/驳回经 api.reviewDepositPlaybook → POST /api/review/deep/conclusions/approve）+ 已沉淀记录（GET /api/review/deep/conclusions）。草稿/记录两个 GET 在 api.ts 补齐前用组件内 knowledgeFetch（API_BASE+credentials，错误抛 ApiError 走 friendlyError）。
   - `frontend/src/components/BusinessReview.tsx`（仅沉淀区段）：删除 approve 函数与「批准并沉淀」按钮，草稿改只读预览，下方加「沉淀审批在管理后台知识库管理」提示条与 openAdmin('knowledge') 跳转（AdminApp 未合并 knowledge 路由前回退管理概览，合并后直达）。
4. 成本口径指示：`frontend/src/components/SelectionLab.tsx`（仅成本指示区段）
   - 新增 COST_BASIS_META（merchant_manual→商家已确认（手录）/success、merchant_default→默认参数·待确认/warning、merchant_csv→供应商 CSV/success、factory_1688→1688 工厂价/info、supplier_quote→供应商报价/info、missing→成本缺失/danger、demo_estimate→演示估算/muted）与 costBasisMeta()，每种口径带对结论可信度的影响说明。
   - 新增「成本口径（只读）」SectionCard：costBasisStats 聚合分布徽章 + 选中候选成本来源/说明/cost_detail；口径为默认参数或缺失时显示 CostConfirmAction。
   - CostConfirmAction：loadSession().user.role==='admin' 时渲染「去管理后台确认成本」按钮（onNavigateCosts），operator 渲染提示文字。原两处无条件「去管理端补商家成本」按钮已替换为该组件。未调用 admin-only 的 /api/merchant/costs。
   - 选中候选 DescriptionList 的「成本口径」改为徽章，利润面板新增口径影响说明行。
5. 上架物料合并：
   - `frontend/src/components/PipelineWorkbench.tsx`：重组为单一工作台。顶部四步指示（带入选品结论/生成物料与版本/开店计划与审批门/导出，done 状态由 seed.candidate、materialInfo、run.status、exportText 真实驱动）；第①步卡显示已带入候选摘要（结论/总分/售价/拿货价）或手动填写提示，启动按钮改名「启动开店计划流水线（第③步）」并注明与第②步分工；阶段卡改名「第③步 · 开店计划流水线」；产物卡改名「第④步 · 导出与产物」。
   - `frontend/src/components/ListingMaterials.tsx`：区段标题改为「第②步 · 生成物料与版本」；新增可选 prop onMaterialChange，applyMaterial 时回报 {materialId, status} 驱动工作台步骤指示。内部生成→版本→质量→规则→保存→导出链路未改。
   - 核实结论：两组件原已同页（PipelineWorkbench 内嵌 ListingMaterials），且 App.tsx 只有一个 listing 路由；重复的是页面内两个并列生成入口语义。本次以四步链消除歧义，ListingMaterials 退役为工作台内嵌区段（不再是独立入口语义），无路由删除需求。工作台归「商品中心」域（领域地图），路由 key 仍为 `listing`，组件 PipelineWorkbench。

## 共享文件补丁清单（协调者合并）

以下补丁已在本地临时应用并构建验证通过，随后还原；协调者合并时按领域地图决定导航分组落点。

### frontend/src/App.tsx

1. lucide 导入加 History（若「我的运行」导航图标沿用）：
```diff
-import { BarChart3, BookOpen, FileText, Flame, Headphones, LayoutDashboard, Settings, ShoppingBag, FlaskConical, TriangleAlert } from 'lucide-react';
+import { BarChart3, BookOpen, FileText, Flame, Headphones, History, LayoutDashboard, Settings, ShoppingBag, FlaskConical, TriangleAlert } from 'lucide-react';
```
2. 懒加载 MyRuns（紧随 KnowledgePanel 懒加载行）：
```diff
 const KnowledgePanel = lazy(() => import('./components/KnowledgePanel'));
+const MyRuns = lazy(() => import('./components/MyRuns'));
```
3. RouteKey 加 'runs'：
```diff
   | 'analysis'
+  | 'runs'
   | 'knowledge';
```
4. 导航：智能支撑组加「我的运行」（领域地图下分组由协调者定，key 固定 'runs'）：
```diff
         { key: 'analysis', label: '深度分析', icon: FlaskConical },
+        { key: 'runs', label: '我的运行', icon: History },
         { key: 'knowledge', label: '知识库', icon: BookOpen },
```
5. 路由渲染（knowledge 路由行之前）：
```diff
+          {route === 'runs' && <MyRuns onAnalysis={goAnalysis} onGoToday={() => navigate('today')} />}
           {route === 'knowledge' && <KnowledgePanel />}
```
6. 上架物料工作台：路由 key `listing` 与组件 PipelineWorkbench 不变；按领域地图归「商品中心」域，导航分组由协调者重排，本模块不提供分组设计。
7. （可选）BusinessReview 的 onNavigate('admin') 当前 openAdmin('overview')；knowledge 路由合并后可改 openAdmin('knowledge') 使复盘页跳转直达知识库管理（BusinessReview 内按钮已直接 openAdmin('knowledge')，此项仅为一致性）。

### frontend/src/AdminApp.tsx

1. lucide 导入加 BookOpen：
```diff
-import { Bot, Coins, Database, History, LayoutDashboard, Lock, MessageSquareText, ScrollText, ServerCog, ShieldCheck, Sparkles, Users } from 'lucide-react';
+import { BookOpen, Bot, Coins, Database, History, LayoutDashboard, Lock, MessageSquareText, ScrollText, ServerCog, ShieldCheck, Sparkles, Users } from 'lucide-react';
```
2. 懒加载 KnowledgeAdmin（紧随 PolicyAdmin 行）：
```diff
 const PolicyAdmin = lazy(() => import('./components/admin/PolicyAdmin'));
+const KnowledgeAdmin = lazy(() => import('./components/admin/KnowledgeAdmin'));
```
3. AdminRoute 与 ADMIN_ROUTES 加 'knowledge'：
```diff
-type AdminRoute = 'overview' | 'sources' | 'costs' | 'users' | 'audit' | 'automation' | 'eval' | 'runs' | 'system' | 'llm' | 'policies';
+type AdminRoute = 'overview' | 'sources' | 'costs' | 'users' | 'audit' | 'automation' | 'eval' | 'runs' | 'system' | 'llm' | 'policies' | 'knowledge';
-const ADMIN_ROUTES: AdminRoute[] = ['overview', 'sources', 'costs', 'users', 'audit', 'automation', 'eval', 'runs', 'system', 'llm', 'policies'];
+const ADMIN_ROUTES: AdminRoute[] = ['overview', 'sources', 'costs', 'users', 'audit', 'automation', 'eval', 'runs', 'system', 'llm', 'policies', 'knowledge'];
```
4. 导航配置中心组加「知识库管理」：
```diff
         { key: 'policies', label: '客服政策库', icon: MessageSquareText },
+        { key: 'knowledge', label: '知识库管理', icon: BookOpen },
```
5. 路由渲染（policies 路由行之后）：
```diff
           {route === 'policies' && <PolicyAdmin />}
+          {route === 'knowledge' && <KnowledgeAdmin />}
```

### frontend/src/api.ts

1. 修复 decideProposal 的 decision 映射（后端契约 approved/rejected；不修则任何调用方 422）：
```diff
-      body: JSON.stringify({ decision }),
+      body: JSON.stringify({ decision: decision === 'approve' ? 'approved' : 'rejected' }),
```
   修复后 Overview.tsx 的组件内 decideProposal 实现可切回 `api.decideProposal(id, decision)`（当前组件内实现与修复后行为一致，不切回也可正常工作）。
2. （可选）补齐结论草稿/沉淀记录方法，供 KnowledgeAdmin 替换组件内 knowledgeFetch：
```ts
  async reviewConclusionDrafts(): Promise<{ items: { title: string; body: string; category?: string; evidence?: Record<string, unknown> }[] }> {
    requireLive();
    return req('/api/review/deep/conclusions/draft');
  },
  async reviewConclusions(): Promise<{ items: Record<string, unknown>[] }> {
    requireLive();
    return req('/api/review/deep/conclusions');
  },
```

## 构建与验证结果

- `npm run build`（tsc -b && vite build）：共享文件未合并状态下通过（新组件 MyRuns/KnowledgeAdmin 经 tsconfig 全量包含被类型检查）；临时应用上节全部补丁后再次构建通过（MyRuns、KnowledgeAdmin 进入分包），随后已还原 App.tsx/AdminApp.tsx/api.ts 并重建 dist 与源码一致。
- 后端契约冒烟（backend/evidence/deep-placement/test_placement_contracts.py，pytest 3/3 通过）：
  - operator 以 decision=approve 调 decide 得 422（证实历史 bug），以 approved 得 200 且状态落库；
  - operator 对 POST /api/knowledge/import、POST /api/review/deep/conclusions/approve、GET /api/merchant/costs 均 403；GET /api/knowledge/playbooks、GET /api/review/deep/conclusions/draft、GET /api/team/runs 均 200；
  - admin 批准结论后 status=written 且 playbook_id 非空，沉淀记录可查。
  - 该测试文件按文件边界置于证据目录，协调者可将其移入 backend/tests/ 纳入 CI。
- 既有后端测试抽查：test_automation、test_merchant_config、test_overview_bootstrap、test_knowledge 共 27 项，26 通过；1 项既有失败 test_knowledge.py::test_seed_integrity（deep-defaults 种子含 internal:// source_url，断言要求 http），与本变更无关（本变更未改后端代码与种子数据），已如实记录待 defaults 模块处理。
- 错误展示纪律：新增/改动组件的错误均经 friendlyError 或 ApiError 友好文案，无原始异常外抛；Overview 提案决策 409 单独映射友好文案。

## 遗留问题

- 共享文件补丁待协调者合并（上节清单）；合并前运营端无「我的运行」入口、管理后台无「知识库管理」入口（组件已就绪且构建通过），BusinessReview 的 openAdmin('knowledge') 回退管理概览。
- api.decideProposal 历史 bug 待协调者按补丁修复；修复前 Overview 使用组件内正确映射，功能不受影响。
- test_knowledge.py::test_seed_integrity 既有失败（internal:// 种子 URL），非本模块引入。
- 未做浏览器实机截图验收（子代理无浏览器）；页面逻辑以构建+契约测试为据，建议协调者合并后在运营端/管理后台各走一遍：今日行动提案批准、我的运行回放、知识库管理导入与沉淀审批、选品成本指示、上架物料四步链。
