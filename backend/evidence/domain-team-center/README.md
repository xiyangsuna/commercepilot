# domain-team-center 证据（Agent 团队中心后端）

运行方式：`run_evidence.py` 用 sqlite backup API 复制真实库
`backend/data/commercepilot.db` 到证据副本（不触碰线上库），在
副本上真实执行一次团队运行（run_team）、一次深度分析链
（create_run + run_chain 跑完六阶段）、一张客服工单，再调用
team 服务产出下列 JSON。副本库文件运行后已删除，脚本可复现。

## 验收数字（真实数据，2026-12-13）

- 总览：11 Agent 全在岗（on_duty=11），今日完成运行 7，待批准
  总数 26，今日产出事件合计 714，今日 LLM 成本 4 次调用 ¥0
  （规则引擎零成本如实呈现）。
- 各 Agent 今日产出/待批准：Supervisor 40/2、Scout 214/0、
  Trend 80/0、Brand 55/0、Selector 103/13、Support 14/11、
  Reporter 61/0、Listing 5/0、Launch 1/0、Critic 109/0、
  Knowledge 32/0。产出口径为专家产出事件（judgment/
  structured_output/tool_call/critic_challenge 等）+ 域产物，
  每 Agent 在 overview.json 的 output_basis 明示。
- Supervisor 生成：首跑生成 26 条待办（客服待批 11、选品审批门
  1、选品建议 14），二跑去重 created=0/skipped=26；批准一条
  选品建议 → 生成选品调查任务（selection_investigation_created）。
- 回放：分析链回放含 6 阶段记录（stage_records=6）；团队运行
  回放 5 条 trace 事件、5 个参与 Agent。
- 流水线：选品链结论步 waiting_approval（真实审批门）、客服链
  审批步 waiting_approval、分析链六阶段全 completed、上架链
  四步全 completed。
- 渠道：五渠道适配器均 needs_config（商家未授权，如实标注），
  商品/订单计数为真实表计数（当前 0）。

## 样本文件

- overview.json / pipelines.json / graph.json / channels.json
- workbench-selector.json / workbench-support.json
- resident-products.json / resident-customers.json
- supervisor-today.json / supervisor-approvals.json
- replay-chain.json / replay-team-run.json

## 测试结果

- tests/test_team.py：19 passed（既有 4 + 团队中心新增 15），
  多次复跑稳定全绿。
- 全量套件：701 passed / 18 failed / 1 error（55 分钟长跑期间
  多个并行子代理同时改 main.py/auth 等共享文件，失败集中为
  401 类瞬时失败；抽查 test_profit/test_support/test_support_deep
  失败项在隔离复跑时全部通过，属并行改动期瞬时失败，非本变更
  引入。本变更为纯新增文件且协调者已将 team_router 合并进
  main.py 后 test_team 仍全绿）。

## 合并指令（协调者）

main.py 已合并（实测存在）：
    from .team_router import router as _team_router
    app.include_router(_team_router)
若需复核：端点均在 /api/team/* 下，与既有 /api/team/run、
/api/team/runs、/api/team/runs/{id} 不冲突；运营端接口不在
auth ADMIN_ONLY 内，operator 可用。前端 api.ts 接线由运营端
子代理/协调者按端点清单补齐。
