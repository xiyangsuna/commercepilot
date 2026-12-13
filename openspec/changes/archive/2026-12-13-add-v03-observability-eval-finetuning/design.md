# Design: v0.3

## Context

约束：无 GPU（CPU 4 核级）、无 LLM key 默认可用、CI 不改 workflow 文件
（评估门禁以 pytest 形式）、诚实标注实测范围。

## Decisions

1. **Langfuse 选型**：用 langfuse Python SDK（审查后锁定版本）；env
   门控，无 key 时本地 SQLite trace 同 schema（trace_events 已有
   executor/model/duration/tokens/cost 字段，补 trace_id/parent 关联）。
   附 docker-compose.langfuse.yml 自托管可选。
2. **评估先行小集**：四类黄金集以 JSONL 落 `backend/eval/`，运行器
   纯 Python 可离线跑（Rule 执行器），指标：命中率、Spearman、
   违规率、引用覆盖率、置信度校准误差、幻觉率近似（无引用断言占比）。
   基线存 `eval/baseline.json`，pytest 门禁低于基线即红。
3. **多路 Judge**：规则 Judge（确定性检查）、Trace Judge（轨迹完整性/
   工具合规）、LLM Judge（有 key 才启用，缺席明示）、人工 Gold 校准集
   （≥12 条人工标注）算一致率（Cohen's kappa 近似+原始一致率）。
4. **归因**：失败用例按信号分类（模型错误/Prompt 问题/检索供给错误/
   工具故障/Judge 误判），产出归因报告并回流评估集（去重打标）。
5. **工具健壮层**：ToolSpec 增 timeout_s/max_retries/idempotent/
   permission_scope；执行包装器做退避重试、幂等键（写工具）、权限域
   校验、审计写 trace；故障注入用 fake tool 抛超时/5xx 验证降级。
6. **Skill**：`skills/<name>/` 含 manifest（版本/工具集/提示/评估用例），
   注册表 API 列表/加载；专家节点按需加载并在 trace 记录 skill 版本。
7. **微调**：客服意图分类+结构化回复为任务；SFT 数据由工单+政策库构造
   并人工校验（脚本生成+校验报告）；LoRA Qwen2.5-0.5B-Instruct，CPU
   小样本少步数真跑产出 adapter；transformers/peft 阻塞则诚实报告+
   替代验证（数据管线+格式校验+基线评估）。Ollama 执行器 env 切换。
8. **自动化**：后端调度器（asyncio 周期任务，env 开关）：热点扫描
   （6h/日）、夜间评估趋势、源健康巡检、失败入集、进化提案生成；
   全部落 automation_logs，前端可见。SSE：`/api/analysis/{id}/events`
   推送轨迹事件（轮询兼容保留）。
9. **RAG**：检索 = 关键词 BM25-ish + 场景/市场过滤 + Query Rewrite
   （同义词扩展）+ 重排序（证据强度/新鲜度加权）；评估集测 Recall@5
   与引用精确率。向量检索仅当评估证明收益才引入（矩阵标注）。
10. **异步与背压**：分析任务入队（asyncio Queue+并发上限 env），
    队列满返回 429 明示；压测脚本并发打分析接口出 P50/P95。
