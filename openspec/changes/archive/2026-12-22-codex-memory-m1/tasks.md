# Tasks

- [x] 1.1 knowledge.embed_text：复用 fastembed bge-small-zh-v1.5 单例编码，失败返回 None 不抛
- [x] 1.2 agent_memory 向量召回：pgvector 余弦融合关键词排序、存量惰性回填、recall_method 实测标注、引用带 vector_score
- [x] 2.1 codex_kernel/memory_adapter：召回注入 prompt 组装（core 常驻+场景相关、每条带出处、上下文非证据段首、memory.recalled 事件）
- [x] 2.2 thread 连续性：rpc_client.thread_resume + supervisor resume 优先/回退标注 + 摘要与近 2 轮注入
- [x] 2.3 responses_router：意图分类只看【本轮任务】段，委托任务含完整 prompt
- [x] 2.4 终结沉淀：verified 结论/驳回→rejected/编辑→preference/auto 不沉淀偏好，should_write_memory 门槛，source_run_id+confidence，memory.sedimented 事件
- [x] 3.1 前端最小呈现：memory.recalled 条数与条目摘要、memory.sedimented 标签与注记；生产构建 grep localhost:8000 为空
- [x] 4.1 单测：embed_text/向量融合与降级标注/注入组装与出处/沉淀口径（驳回/编辑/auto/partial）/resume 回退/分类不污染
- [x] 4.2 相关子集测试绿（SQLite + PG 15434 独立库向量实测），basetemp 指 workspace 磁盘
- [x] 5.1 真实三例（选品/客服/复盘）+ 多轮追问：注入可见、沉淀落库、向量召回实测、credits 如实报（目标 ≤30）
- [x] 5.2 证据落 backend/evidence/codex-memory-m1/，汇报文件清单/测试数/三例证据/遗留缺口；不推送
