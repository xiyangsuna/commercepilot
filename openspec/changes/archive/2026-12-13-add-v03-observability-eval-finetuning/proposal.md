# Change: v0.3 观测/评估/微调/自动化 + 岗位能力集成

## Why

v0.2 交付了深度分析与真实数据，但 Agent 工程的「可信」层还缺：全链路
观测（Langfuse）、Agent 级评估（黄金集+多路 Judge+归因）、模型微调
闭环、自动化运维。同时 Boss JD 调研第一批（88 JD）给出真实能力频次：
工具健壮性（40/51 工具调用+明示权限/超时/重试/降级/幂等/审计）、评测
（26/51 与 20/36）、Skill 机制（13/51）、AI Coding 硬门槛（20/51）等。
v0.3 对照 bojieli/ai-agent-book 十章与能力矩阵缺口列补齐，产出可验证
证据（故障注入、Judge 一致率、归因报告、压测数字、检索指标、微调前后
对比、自动化日志）。

## What Changes

- 观测：Langfuse env 门控上报+本地 trace 同 schema 兜底+回放；每次运行
  产出成功率/幻觉率（引用核查近似）/延迟 P50P95/单次成本指标。
- 评估：四类黄金集（各 ≥12）+对抗子集；多路 Judge（规则/LLM/Trace/
  人工 Gold 校准）与一致率；Badcase 自动归因；精准回归+发布门禁；
  AI 用例生成进审核队列；flaky 隔离；性能压测与契约测试进 CI。
- 工具健壮性：超时/退避重试/幂等键/权限域/审计；结构化输出校验重试；
  异步任务队列+并发上限+背压；故障注入测试。
- Skill 注册表：工具集+提示+迷你评估版本化包，首批 4 个电商 Skill。
- 微调：轨迹/审批沉淀 SFT（质量门）→LoRA Qwen2.5-0.5B CPU 真跑→
  前后评估→Ollama 可选执行器+版本回滚（诚实标注实测范围）。
- 自动化：定时热点扫描日报、评估夜间趋势+漂移告警、失败入集、
  进化提案（评估+人工双门禁）、数据源健康巡检；开关+日志+可见失败。
- 书对齐：上下文工程（组装层/状态栏/注入防御/KV 前缀/长上下文用例）、
  案例记忆检索、工具规范、SSE 事件流、Harness 文档、映射回填。
- RAG 质量：多路检索+重排序+Query Rewrite，Recall@k/引用精确率实测。
- FDE 交付：docker-compose 私有化、ERP/CRM webhook 示例、验收模板、
  方案一页纸、AI 辅助开发流程文档。

## Impact

- Affected specs: 新增 observability-eval、multi-judge-eval、
  tool-robustness、skill-registry、finetuning、automation、
  agent-book-alignment、fde-delivery。
- Affected code: backend/app（observability、eval、tools 健壮层、skills、
  finetune、automation、rag）、frontend（指标与评估面板、SSE 进度）、
  docs（eval-report、perf-report、capability-matrix 更新）。
- 能力矩阵状态列随每项落地更新；阶段里程碑记 tracking。
