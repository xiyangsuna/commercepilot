# 性能基线重测（2026-12-24）

> 口径：零 credits。读路径打 systemd 试用后端（127.0.0.1:8000，
> PG16+pgvector，共享约 1.5 vCPU，方差较大，P50 为主判据）；
> Agent 全流程用已有真实 run/trace 数据统计（codex_run_map 125
> 条、agent_run_events 中 Codex 运行 105 条/40,389 事件），未新
> 跑模型。旧基线 docs/eval/perf-report.md（2026-12-13，SQLite
> 离线、P50 4.14s/P95 7.83s）与现架构不可比，本报告为新基线。

## 一、预算对照结论

| 指标 | 预算 | 实测 | 判定 |
|---|---|---|---|
| 核心读 P95 | ≤200ms | 9 个核心端点 P95 10–121ms | ✅ |
| 选品首屏（缓存） | ≤1s | P50 113ms / P95 121ms | ✅ |
| 任务受理 p95 | ≤1s | 0.39s（验收证据 2026-12-23） | ✅ |
| 首内容 | ≤2s | 109/109 条 ≤2s，P50 约 0.4–0.8s | ✅ |
| 最大静默 | ≤6s | 现行版最近 3 条 max 4.0–5.5s；历史 14/109 超标（旧心跳间隔） | ✅ 现行 / ⚠️ 历史 |

## 二、读路径实测（每端点 7–30 样本，首样预热不计）

核心端点（measure_pg_p95.py）：今日运营 bootstrap P95 64ms、
热点 10ms、选品首屏 121ms、商品 11ms、订单 10ms、客服工单
23ms、运行列表 10ms、知识检索 22ms、数据源 11ms，全部达标。

扩展端点：dashboard 17ms、agent runs 23ms、codex toolset
15ms、real-store dashboard 10ms、decisions stats 14ms、
health/ready 39ms、前端外壳 / P95 15ms、/admin.html 5ms
（均为 P95）。运行快照 P95 22ms、事件回放 once P95 110ms
（101KB/110 事件）、codex run 详情 P95 68ms。

两个慢点（已最小修，见 §五）：
- `/api/admin/eval/agent-gate-metrics` P50 617ms/P95 762ms
  （85KB）：gate_metrics 全量扫描 1,535 条 runs（SELECT * +
  plan/payload 逐行 JSON 解析，热态 209–244ms）+ 聚合。
- `/api/agent/threads` P50 43ms/P95 194ms/max 738ms：
  list_threads 逐任务 N+1 查询 runs（50 任务 51 次查询）。

## 三、Agent 全流程丝滑度（已有真实运行）

### 阶段耗时（最近 3 条完整运行，2026-12-23/24）

| 阶段 | 实测 |
|---|---|
| 受理→run.started | 0.17–0.28s |
| 引擎 thread_started | +1.3–3.6s（每 run 冷启） |
| 记忆召回 | +2.0–6.0s |
| turn_started→plan_updated（意图/拆解可见） | +2.5–7.0s |
| approval_requested（委托放行卡） | +4.5–9.0s |
| 审批通过→委托首条 commentary | **5.4–24.0s 静默**（仅心跳文案） |
| delegate_qoder 工具时长 | 34–100s（历史 93 条 P50 91s/P95 186s） |
| 结论 emitted→run.completed | 0.1s（无审批等待时）；有草稿审批时等人工（样本 13.7s，属预期） |
| 全程 | 45s（「你好」）/ 91s（客服草稿）/ 288s（选品类） |

### 静默与断流

- 首内容 109/109 ≤2s；最大静默超 6s 的 14 条全部在
  2026-12-21/22 旧心跳间隔期（run.heartbeat 30s、
  host_heartbeat 10s 签名）；现行 3.5s/5s 心跳下最近 3 条
  最大间隔 4.0–5.5s，事件间隔 >6s 为 0。
- 等待态可见性：host_heartbeat 带真实等待文案（阶段+已等待
  秒数），前端渲染心跳状态；审批等待 5s 保活。
- 噪声事件：unknown_passthrough 2,669 条中已知噪声五类
  （mcpServer/startupStatus、deprecationNotice、
  thread/status、rateLimits、readState）占 2,555 条，前端
  忽略渲染却落库+SSE 传输并重置心跳计时（已最小修，§五）。

### 不丝滑环节排序

1. **委托冷启动静默**：审批通过后到 Qoder 首条 commentary
   5–24s，只有心跳文案；简单问题（「你好」）也走完整委托，
   全程 45s。收益最高，需方案级改动（见 §六）。
2. **委托执行时长**：P50 91s 是全程主体，期间 commentary/
   tool 事件持续可见，体感为「在干活」而非卡死。
3. **引擎每 run 冷启**：thread_started 1.3–3.6s + 记忆召回
   串行在 turn 前，首个计划可见最晚 7s。
4. 管理端 gate-metrics 与 threads 长尾（已修，§五）。

## 四、慢点定位（工具/模型/DB）

- DB 读路径不是瓶颈：核心读 P95 ≤121ms，连接池 2/10 够用。
- 模型/委托等待占全程 75% 以上（delegate P50 91s）。
- 工具本身（delegate 内 MCP 工具）单次多为秒级，事件可见。
- 传输层：SSE 事件可见 p95 0.107s（验收证据），快照 22ms。

## 五、本批最小改动（已部署试用栈，增量测试 28 passed）

1. `backend/scripts/measure_pg_p95.py`：httpx 加
   trust_env=False——原脚本被代理环境变量（NO_PROXY 含
   [::1]）解析崩溃，压测根本跑不起来。
2. `agent_run_store.list_threads`：N+1 改单次 IN 查询，
   行为不变；进程内 8–9ms，端点 P95 194→95ms。
3. `agent_admin.gate_metrics`：轻量列查询 `_runs_light`
   （只取聚合所需 8 列，跳过 plan/payload 大 JSON），与全量
   口径逐字段等价验证 0 差异；进程内 382–431→205–279ms，
   端点 P50 447→321ms（共享 CPU 方差大，P95 仍有尖峰）。
4. `codex_kernel/event_mapper`：已知噪声通知七类映射层
   丢弃不落库、不重置心跳；真正未知方法仍透传。新增单测。

增量测试：test_event_mapper + test_agent_admin 20 passed；
test_agent_codex_workbench -k thread 8 passed。全量未跑
（最小化原则，留推送收官门禁）。

## 六、后续优化建议（需拍板/另批）

1. **简单问题快路径**：寒暄/单句问答不走 delegate_qoder，
   意图识别后直接流式回答（目标全程 <10s）；或委托会话
   预热/常驻，消除 5–24s 冷启动静默。两者需方案评审，
   注意与「模型真实参与、可见拆解」契约的兼容口径。
2. 记忆召回与 thread 启动并行，计划可见提前约 2–4s。
3. gate-metrics 响应瘦身（85KB）或 30s TTL 缓存（管理端
   指标新鲜度可接受时），P95 可压到 200ms 内。
4. 事件表已 76MB/98k 行：噪声过滤已止血，历史归档另议。

## 复现

```bash
CP_MEASURE_BASE=http://127.0.0.1:8000 CP_MEASURE_USER=admin \
CP_MEASURE_PASS=<试用密码> .venv/bin/python \
  backend/scripts/measure_pg_p95.py
```

## 七、快路径+委托预热（2026-12-24 下午，本批已实现）

- 简单寒暄快路径：纯寒暄/致谢/告别整句全匹配（≤20 字）路由层
  直答，不走 plan+审批+delegate（原「你好」全程 45s → 目标
  <10s、零 credits）；寒暄+任务不命中仍委托取证。直答明示
  路由口径，supervisor 收尾免证据分级（不标 partial/缺口）。
- 委托预热：plan 阶段后台预热 Qoder 温会话池，冷连接（约
  21s）与计划呈现+审批等待重叠，消审批后 5.4–24s 静默；
  CP_DELEGATE_PREWARM=0 可关，失败静默不伪造。
- 增量测试：test_router_and_config + test_moat + test_heartbeat
  35 passed（含快路径命中/不命中/SSE 无 function_call/预热
  触发 3 条新测）。真实 run 体感以试用实测为准。

## 八、审批回执+2s 心跳+量测+登记体验（2026-12-24 下午，本批已实现）

- 审批回执先行：approval_decided 在决策落账前发出，带 label
  「已批准 · 正在继续执行」/ack，目标决定后 1s 内可见。
- running 心跳 3.5s→2s（审批等待保活仍 5s），最大静默预算 6s 内
  至少两次可见进度。
- 量测：_metrics 新增 approval_to_first_progress_s、budgets、
  budget_pass（首内容≤2s/最大静默≤6s），同组任务可复测对比。
- 草稿登记回填体验：real_store dashboard 新增 next_actions
  下一步清单（登记→审批→落点→D+7/D+14 回填，带计数与到期）。
- 增量测试见本批报告；真实 run 体感以试用实测为准。
