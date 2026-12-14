# Change: 模块放置调整（运营端/管理后台按频率×决策归属分工）

## Why

双端（运营端/管理后台）现有模块放置与实际使用频率、决策归属不完全
匹配：自动化提案审批是日常运营决策，却只在管理后台自动化页有完整
入口；运行记录只在管理后台，运营想回看自己发起的分析/选品运行要
跨端；知识库导入与结论沉淀审批是知识治理动作，却与运营端只读检索
混在同一页；选品页看不到当前类目成本口径来源（默认参数还是商家
已确认），结论可信度无法当场判断；上架物料页内「流水线」与
「物料生成」两个生成入口并行，用户不知道先点哪个。按
「使用频率×决策归属」重新放置：高频日常决策进运营端，低频治理
配置进管理后台，只读查看两端按需保留。

## What Changes

- 自动化提案审批移到运营端「今日行动」：今日行动页新增
  「自动化提案审批」区，内联列出待审批提案（标题、理由、自动
  评估结果）并提供批准/驳回按钮，调既有
  `POST /api/automation/proposals/{id}/decide` 与提案列表接口；
  行动队列中的提案事项保留并与该区共享同一决策逻辑。管理后台
  自动化页保留任务开关与调度日志，提案区改为只读状态列表并标注
  「审批已迁移运营端今日行动」。后端权限已由协调者在 auth.py
  放行 operator 提案决策（ADMIN_ONLY 不含 proposals/decide），
  本变更不改后端权限。
- 运营端「智能支撑」新增「我的运行」只读视图（新组件 MyRuns）：
  列出 Agent Team 运行记录与结果详情（步骤、结论、审批记录，
  只读回放，无治理动作），并按关键词查询历史选品结论回填状态
  （既有 `/api/selection/deep/history`）。待审批运行在该视图只
  提示去「今日行动」处理。管理后台运行记录保留全量治理视图不动。
- 知识库分工：运营端知识面板保留检索与详情查看（只读），移除
  导入表单，改为明示「导入与沉淀审批在管理后台知识库管理」；
  新增管理后台「知识库管理」页（新组件 KnowledgeAdmin）：
  playbook 列表检索、导入经验（既有 `POST /api/knowledge/import`）、
  复盘结论沉淀审批（既有 `/api/review/deep/conclusions/draft`
  列表 + `/api/review/deep/conclusions/approve` 批准/驳回）与
  已沉淀记录查询。运营端经营复盘的沉淀批准按钮改为只读草稿
  预览 + 「沉淀审批在管理后台」提示（后端 approve 接口已
  admin-only，operator 点击必然 403）。
- 选品页增加成本口径只读指示：基于选品结果
  `candidate.provenance.cost_basis` 聚合展示当前候选集成本来源
  分布（默认参数·待确认 / 商家已确认 / 供应商 CSV / 1688 工厂价 /
  缺失等），选中候选详情展示成本口径徽章、成本说明与对结论
  可信度的影响说明。`/api/merchant/costs` 为 admin-only，运营端
  不直接调用；仅当会话角色为 admin 时显示「去管理后台确认成本」
  跳转按钮，operator 只看到「成本确认在管理后台」提示。不新增
  后端接口。
- 上架物料合并为单一工作台：保留 PipelineWorkbench 为唯一
  「上架物料」工作台，按「① 带入选品结论 → ② 生成物料与版本 →
  ③ 开店计划流水线与审批门 → ④ 导出」一条线组织页面；
  ListingMaterials 的生成/版本/质量/导出区段作为第 ② 步嵌入，
  不再与流水线并列成两个生成入口。ListingMaterials 组件保留为
  工作台内嵌区段（不再是独立入口语义），其内部链路（参数→生成
  →版本→质量→保存→导出）保持完整。导航与路由本就只有
  `listing` 一个入口，本变更不新增路由。
- 深度分析保留运营端智能支撑不动；各业务页一键带入入口保留。
- 共享文件（App.tsx、AdminApp.tsx、api.ts）不直接改：需要的
  导航/路由/api 改动以精确补丁清单交付协调者合并（见
  backend/evidence/deep-placement/placement-report.md）。组件内
  临时使用既有 api 方法或组件内 fetch 封装并注明。顺带发现
  api.decideProposal 发送的 decision 值（approve/reject）与后端
  契约（approved/rejected）不一致，本变更在 Overview 内以组件内
  正确映射调用，并把 api.ts 修复列入补丁清单。

## Impact

- Affected specs: frontend-ux（ADDED 放置分工）、automation
  （ADDED 提案审批放置）、knowledge-base（MODIFIED 手动导入
  抽取 + ADDED 知识治理放置）、product-selection（MODIFIED
  成本口径标注）、pipeline-launch（ADDED 单一工作台）、
  deep-review（MODIFIED 复盘结论沉淀 playbook）
- Affected code: `frontend/src/components/Overview.tsx`、
  `frontend/src/components/MyRuns.tsx`（新建）、
  `frontend/src/components/KnowledgePanel.tsx`、
  `frontend/src/components/admin/KnowledgeAdmin.tsx`（新建）、
  `frontend/src/components/SelectionLab.tsx`（仅成本指示区段）、
  `frontend/src/components/PipelineWorkbench.tsx`、
  `frontend/src/components/ListingMaterials.tsx`（仅区段标题/
  步骤语义）、`frontend/src/components/BusinessReview.tsx`
  （仅沉淀批准区段）、`frontend/src/components/AutomationPanel.tsx`
  （仅提案区标注）
- 共享文件补丁（协调者合并）：App.tsx 新增「我的运行」导航与
  路由；AdminApp.tsx 新增「知识库管理」导航与路由；api.ts
  修复 decideProposal 的 decision 映射并可选补齐结论草稿/
  沉淀记录方法。
- 后端：无代码改动。权限口径已在 auth.py 落地（proposals/decide
  对 operator 放行；knowledge/import、conclusions/approve、
  merchant/costs 为 admin-only），与本放置一致。
