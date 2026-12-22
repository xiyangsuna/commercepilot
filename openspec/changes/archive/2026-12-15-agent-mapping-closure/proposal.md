# Change: 按 Agent Book 映射核验结果闭环（v0.4）

## Why

用户 2026-12-15 指令：「帮我按照docs的agent改动文档」——按 `docs/agent-book-mapping.md`
把未闭环项逐项落地并更新文档到当前真实状态。2026-12-15 四组并行核验（证据：
`backend/evidence/agent-mapping-2026-12-15/verification.md`）确认：23 项 🟡/❌ 中
5 项已闭环可升 ✅（执行权限约束、异步事件、单元回归、SFT 流水线、工具调用内化），
其余代码侧缺口集中在四处真实断链：① `context.py` 组装文本从未进入任何模型请求，
三条 LLM 路径各自临时拼装（注入净化/状态栏/压缩均未作用于主链路）；② 案例记忆
只接快速路径，深度链与 LoopEngine 零接线；③ 持续进化提案批准后无生效动作、
长周期调度被重注册饿死；④ 单分析 SSE 前端未接线。另有 eval 双执行器对比缺失、
主门禁无显著性标注、finetune 元数据三处不一致。本 change 闭环全部代码侧可闭环项，
需用户密钥项（Sorftime/Langfuse 云端/蒸馏教师/多模态）保持诚实标注。

## What Changes

- A. 上下文工程接线：`context.py` 接为三条 LLM 路径统一入口——组装文本真实进入
  模型请求；工具结果/证据标题入口统一过 `sanitize_evidence_text`；统一状态栏
  （一处定义三路复用，文本落 trace）；`compress_evidence` 替代硬截断且引用
  覆盖率低于阈值接 Critic 补查/结论降级；缓存命中 token 记账
  （cached_tokens 入 trace）；毒化证据对抗用例覆盖组装层。
- B. 案例记忆与持续进化：案例记忆接深度链与 LoopEngine 并留真实命中证据；
  进化提案批准后按四路由（知识/指令/程序/参数）真实生效且可回滚；调度
  重注册不重置长周期任务 next_run_time；失败候选被消费进评估集；经验
  遗忘/整理语义（过期标记与归档）。
- C. 交互与工具：单分析 SSE 前端接线（done 事件处理、断线重连）；工具发现
  计数口径定义并写入规范、连接器工具对模型可见性补齐或明示；MCP 健康
  口径统一（mcp_adapters 与 sorftime.py）；死代码清理（AutomationScheduler、
  PermissionDenied 未用分支）。
- D. 评估与后训练证据：eval runner 执行器可参数化，跑 Qoder 臂同集对比
  （质量/成本/时延三联数字）；主门禁报告加样本量＋置信区间标注；
  eval_compare 命名修正（v2）、finetune-report 更新至 v2 结论、train_config
  残留字段清理、ollama 默认模型对齐 active=v2。
- E. 文档更新：`docs/agent-book-mapping.md` 升 v0.4（2026-12-15）：逐章状态
  按核验+闭环刷新、PostgresSaver 口径、测试数字以实跑为准、优先级表刷新；
  `docs/harness-design.md`（SqliteSaver→PG 口径）、`docs/tool-design-spec.md`
  （工具发现口径）同步修正。

## Impact

- Affected specs: agent-book-alignment（MODIFIED 上下文工程/案例记忆/SSE；
  ADDED 持续进化生效、双执行器对比、显著性标注）。
- Affected code: backend/app/context.py、agents/runtime.py、loop_engine.py、
  analysis_chain.py、cases.py、automation.py、foundation 调度、sse 相关、
  tools_registry.py、eval/runner.py、finetune 元数据、frontend SSE 消费、
  backend/tests/ 新增回归、docs 三份。
- 约束：借用铁律（无新造轮子：缓存记账用 provider usage 字段、调度用
  APScheduler 既有机制）；不弱化任何现有断言；不推送 GitHub；不动试用栈
  与 trial.env；生产构建 grep 无 localhost:8000；全量测试 PG 模式 0 failed。
