# Tasks
- [x] 导航/路由定义抽出至 shells/navigation.ts，App.tsx 再导出、import 方零改动
- [x] 工作台首页 WorkbenchHome：角标同源计数 + realStoreDashboard 样本/回填指标 + 未接通明示空状态
- [x] 真实闭环一级页 LoopCenter（只读，无新写路径）；ApprovalsQueue 提为一级导航
- [x] 验证：npm ci、npm run build（tsc + vite）通过；lint 0 errors；test:login-errors 3/3、test:artifact-presenter 4/4
- [x] lint 基线对比：main 226 warnings → 本分支 227 warnings，净增 1 条（LoopCenter react(set-state-in-effect)，与既有同类模式一致，保留并记录，不在本提案内改写其加载模式）
- [ ] LoopCenter 加载模式与代码库统一治理（set-state-in-effect 警告清理）——另行提案，不在本变更范围
- [ ] 登录后默认落点是否改为工作台首页——外部行为变更，待维护者确认
- [ ] 推送并归档（未获指示前不推送）
