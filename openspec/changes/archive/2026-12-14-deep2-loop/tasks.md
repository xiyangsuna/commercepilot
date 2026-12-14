# deep2-loop 任务清单

## 1. OpenSpec 变更

- [x] 1.1 proposal.md / tasks.md / specs 增量落盘，openspec validate deep2-loop --strict 通过

## 2. LoopEngine 与三类任务（backend/app/agents/loop_engine.py）

- [x] 2.1 LoopEngine 核心：规划→取证→反思→结论循环，LLM 规划器 + 规则规划器，证据指纹去重
- [x] 2.2 四道缰绳：步数预算（默认 12）/ 成本上限（成本台账联动）/ 证据增量停滞 / Critic 终审门禁
- [x] 2.3 深度分析循环：增量取证工具集 + 扩查，结论复用链条专家/Critic/合成（只读调用）
- [x] 2.4 热点解读循环与客服对话循环（客服只产待审批草稿）
- [x] 2.5 trace 逐轮落库 + loop_runs 持久化 + loop_node 骨架接入点

## 3. 路由（backend/app/agents/loop_router.py）

- [x] 3.1 三类任务 start 入口 + runs 列表/详情 + replay 回放接口

## 4. 前端

- [x] 4.1 LoopRoundsView.tsx：轮次列表/证据增量/预算成本进度/缰绳状态
- [x] 4.2 AnalysisStudio 最小接入（启动循环、轮询、渲染 LoopRoundsView），npx tsc -b 通过

## 5. 评估与文档

- [x] 5.1 黄金集 A/B 评测运行器（backend/evidence/deep2-loop/），循环指标与两臂对比实测
- [x] 5.2 docs/eval/loop-ab-report.md 写入实测数字（含代价）
- [x] 5.3 docs/architecture-loop-decision.md 架构决策记录

## 6. 测试与归档

- [x] 6.1 backend/tests/test_loop_engine.py / test_loop_router.py / test_loop_ab.py 覆盖四道缰绳、三类任务、回放
- [x] 6.2 pytest 相关测试全绿（临时 DB，不碰 8000）
- [x] 6.3 tasks 全部凭代码+测试证据勾选，openspec archive deep2-loop -y，归档后 strict 复验
