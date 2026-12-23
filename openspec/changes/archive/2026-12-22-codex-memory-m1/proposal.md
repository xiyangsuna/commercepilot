# Change: M1 记忆接 Codex — 召回注入 + thread 连续性 + 终结沉淀 + 向量真启用

## Why

设计文档 `docs/design-eval-observability-and-memory-2026-12-22.md` §1 审计
确认结构性断层：商家长期记忆只接旧 model_loop 路径，默认引擎切 Codex
后 Codex 路径不召回记忆、不注入 thread 历史/摘要、不沉淀（每 run 新建
Codex thread，prompt 仅 `run.goal`，同线程多轮等于失忆重开）；且
`knowledge.embed_text` 不存在，`merchant_memory_vectors` 向量召回空转，
`recall_method` 标注名不副实。sang 2026-12-22 确认 E1+M1 两线并行
开工，本 change 为 M1 线（文档 §4.7）。

实测补充（2026-12-22 读码）：responses_router 确定性路由层只取末条
用户消息做意图分类并嵌入委托任务，Codex thread 历史不达委托模型
（Qoder）；故 thread 连续性以 resume 为先并行尝试，但摘要+近 2 轮
注入 prompt 常开（截断控长），否则多轮追问在委托模型侧仍是失忆。

## What Changes

- agent-memory（增量）：`knowledge.embed_text` 补齐（复用 fastembed
  bge-small-zh-v1.5 512 维，与知识库同模型同缓存）；记忆写入即索引
  向量、存量记忆惰性回填；召回在 PG+embedding 可用时真走 pgvector
  余弦并与关键词 2-gram 融合排序，`recall_method` 按实测路径标注
  （vector_hybrid / keyword_bigram / keyword_bigram+core_boost 等），
  不可用时诚实降级标注原因。
- codex-kernel（增量）：新增 `codex_kernel/memory_adapter.py` 薄适配
  层——任务开始组装 prompt（本轮任务 + 商家记忆段 + 线程上下文段）：
  core 画像（类目/成本/偏好）常驻 + 场景相关召回（决策/否决/结论），
  每条带出处（来源运行/录入方式/时间/置信度），段首明示「上下文非
  证据，不进证据硬门，结论仍须工具取证」；落 `memory.recalled` 事件
  （复用旧路径事件名，前端契约不变，含 count/summary/citations/
  recall_method/quality_scope=context_not_evidence）。
- thread 连续性：同 CP 线程（task_id）上一轮 codex_thread_id 优先
  `thread/resume`，失败/不可用回退 thread/start 并在事件中诚实标注
  continuity 方式；turn_index>1 时注入 thread 摘要 + 近 2 轮
  （目标/结论摘录），多轮追问可引用上轮。
- 任务终结沉淀：verified 结论（quality=verified 且带证据引用）经
  `should_write_memory` 门槛沉淀结论/提取候选；审批信号——人工驳回
  →rejected 记忆、人工编辑草稿→preference 记忆、auto_approval_mode
  自动批准不沉淀偏好（显式记 skipped）；每条带 source_run_id +
  confidence；敏感字段拦截沿用；沉淀结果落 `memory.sedimented`
  事件（友好文案，零裸 JSON）。partial/failed 结论不沉淀为事实。
- 前端最小呈现：memory.recalled 活动注记带条数与条目摘要，
  memory.sedimented 标签与注记；草稿零裸 JSON、审批三档不回退。

## Impact

- 后端：`backend/app/agent_memory.py`（向量召回/回填/recall_method）、
  `backend/app/services/knowledge.py`（仅新增 embed_text）、新增
  `backend/app/codex_kernel/memory_adapter.py`；接点最小改动：
  `codex_kernel/supervisor.py`（prompt 组装/resume/终结沉淀钩子）、
  `codex_kernel/rpc_client.py`（thread_resume）、
  `codex_kernel/responses_router.py`（意图分类只看【本轮任务】段，
  记忆段不污染路由；委托任务仍含完整 prompt）、
  `codex_kernel_router.py`（草稿决定后终态沉淀钩子）。
- 不动：observability.py、trace/metrics、admin 观测面板（E1 线）；
  无新表（复用 merchant_memories/merchant_memory_vectors/
  thread_summaries/run_memory_citations），无 migration。
- 验收：真实三例（选品/客服/复盘）记忆注入可见、沉淀落库、向量
  召回实测；多轮追问引用上轮；三例+追问 credits 总量如实报
  （目标 ≤30，超了先说明）；相关子集测试绿（PG 15434 独立库），
  全量由协调者统一跑；不推送（协调者统一推送）。
