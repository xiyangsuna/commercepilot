# Tasks: deep-placement

## 1. 提案审批移运营端
- [x] 1.1 Overview.tsx 今日行动新增「自动化提案审批」区：待审批列表（标题/理由/自动评估）+ 批准/驳回，决策映射后端契约 approved/rejected，错误走 friendlyError；行动队列提案事项共用同一逻辑
- [x] 1.2 AutomationPanel.tsx 提案区改只读状态列表 + 「审批已迁移运营端今日行动」标注，保留开关与日志

## 2. 我的运行（运营端只读）
- [x] 2.1 新建 MyRuns.tsx：运行列表 + 只读详情回放（步骤/结论/审批记录），无治理动作，待审批提示去今日行动
- [x] 2.2 MyRuns 历史选品结论查询：关键词 → /api/selection/deep/history 回填状态展示

## 3. 知识库分工
- [x] 3.1 KnowledgePanel.tsx 移除导入表单，保留检索/详情只读，明示导入与沉淀审批在管理后台
- [x] 3.2 新建 admin/KnowledgeAdmin.tsx：playbook 列表检索 + 导入（POST /api/knowledge/import）+ 结论沉淀审批（draft 列表 + approve 批准/驳回）+ 已沉淀记录
- [x] 3.3 BusinessReview.tsx 沉淀区改只读草稿预览 + 「沉淀审批在管理后台」提示，移除批准按钮

## 4. 选品成本口径指示
- [x] 4.1 SelectionLab.tsx 成本指示区：候选集 cost_basis 聚合分布 + 选中候选口径徽章/说明/可信度影响；admin 显示去管理后台确认成本，operator 只显示提示；不调用 admin-only 成本接口

## 5. 上架物料合并
- [x] 5.1 PipelineWorkbench.tsx 重组为单一工作台四步链（带入结论→生成物料与版本→开店计划与审批门→导出），ListingMaterials 作为第 ② 步嵌入
- [x] 5.2 ListingMaterials.tsx 区段标题/步骤语义对齐工作台（内部生成→版本→质量→导出链路不变）

## 6. 收尾
- [x] 6.1 前端 npm run build 通过（共享文件未合并前以临时本地接线验证后还原）；共享文件补丁清单写入证据报告
- [x] 6.2 证据落 backend/evidence/deep-placement/（放置前后对照表、构建结果、关键页面逻辑说明、补丁清单）
- [x] 6.3 OpenSpec archive -y 归档变更（Purpose 改真实描述）+ validate --all --strict 通过
