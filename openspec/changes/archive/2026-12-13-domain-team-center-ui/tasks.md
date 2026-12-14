# Tasks

- [x] 1.1 OpenSpec 变更 domain-team-center-ui：proposal + spec（团队中心 Tab 结构、总览卡片网格、工作台抽屉、协作流水线、协作图、运行回放、驻场卡、团队状态条、错误友好与数据诚实）；openspec validate --strict 通过
- [x] 1.2 TeamCenter.tsx：7 Tab（总览/流水线/协作图/回放/深度分析插槽/知识库插槽/我的运行插槽）、Agent 卡片网格、Supervisor 待办、频道徽章、单 Agent 工作台抽屉（工作记录/产出物/待批准/历史运行/成本归集）、流水线节点链可视化、LangGraph SVG 协作图（自动分层布局+状态着色+节点详情）、运行回放播放器（播放/暂停/步进/进度/工具调用/耗时/成本/输入输出展开，回放接口未就绪回退步骤级回放并明示）；组件内 fetch 封装，friendlyError，接口未就绪真实空状态
- [x] 1.3 ResidentAgentCard.tsx：props domain/onNavigate（+可选 onOpenWorkbench），展示正在做什么/最近产出/待批准数，一键跳转工作台；接口未就绪诚实降级
- [x] 1.4 TeamStatusBar.tsx：在岗 Agent 数/今日完成/待批准汇总，点击跳转团队中心；接口未就绪诚实降级不阻塞驾驶舱
- [x] 1.5 前端 build 通过（tsc -b && vite build）；证据 backend/evidence/domain-team-center-ui/（组件结构说明+接口契约假设+构建结果+给协调者的接线指令）；openspec archive -y
