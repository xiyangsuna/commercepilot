# Design: deep-rag-eval

## Context

约束：无 GPU（CPU 推理）、无 LLM API key 默认可用（Muse 桥接为
唯一真实 LLM 通道，cron 工作者每分钟处理队列，单请求通常 1-3 分钟）、
模型下载需走代理、CI 工作流文件本模块不直接改。所有数字必须真实
运行产出；失败如实报告。

## Decisions

1. **Embedding 选型**：fastembed（ONNX Runtime，CPU 友好、无 torch
   重依赖）+ `BAAI/bge-small-zh-v1.5`（512 维，中文检索常用小模型）。
   模型缓存目录 `backend/data/models/`（已被 `.gitignore` 的
   `backend/data/` 覆盖，实测确认）。`pip install fastembed` 走代理；
   下载失败则保留 TF-IDF 为默认，代码留 `EMBEDDING_ENABLED` 开关。
2. **向量路接口不变**：`_vector_scores(items, q, vector_kind=...)`
   返回 `{playbook_id: 余弦}`，融合权重与 `VECTOR_MIN_COS` 沿用；
   `multi_route_search` / `evaluate_retrieval` 新增 `vector_kind`
   参数（`tfidf` / `embedding` / `auto`），`auto` 按开关与模型
   可用性解析，实际生效种类写入返回 `_vector_kind` 与评估 config，
   杜绝冒充。默认种类由 A/B 结论决定（见决策 4）。
3. **向量持久化与增量**：文档向量落
   `backend/data/models/embedding_index.npz` + `embedding_index.json`
   元数据（doc_id → 内容哈希、模型名、维度、更新时间）。增量策略：
   每次检索前比对当前 items 的内容哈希，仅对新增/变更文档重编码，
   删除文档从索引剔除；索引文件缺失/损坏时全量重建并记录原因。
   numpy 为 fastembed 传递依赖，不新增重依赖；numpy 缺席时
   embedding 路不可用并明示。
4. **A/B 口径**：同一 `golden_retrieval.jsonl`（14 条）、同一知识库
   （种子 playbook）、同一融合参数，仅向量来源不同。指标：
   Recall@5、MRR（期望首命中倒数秩均值）、引用精度（top5 命中
   期望占比）、Top1 命中率、平均查询延迟。达标门：embedding
   Recall@5 ≥ TF-IDF 且引用精度不降 → 默认切 embedding；否则
   保留 TF-IDF 默认并在报告写明差距与可能原因。逐用例配对表入报告。
5. **LLM Judge 基线**：新增 `backend/app/eval/llm_judge_baseline.py`：
   从 Gold 集（14 条，带 gold_verdict）+ 四类黄金集抽样构造
   20-30 条判定任务，经 `muse_bridge.submit` 批量提交（单请求
   批量判定多条以摊薄桥接延迟，逐条结构化 JSON 输出）。一致率 =
   原始一致率 + Cohen's κ（复用 runner.cohens_kappa）。桥接超时
   或工作者未响应时记录已跑条数与超时原因，报告明示未完成部分。
   判定对象口径：对「系统输出是否满足期望」判 pass/fail，与
   Gold 的 gold_verdict 比对；黄金集条目先经 Rule 执行器产出
   输出再交 Judge，期望取其 expected 字段。
6. **对抗集扩充**：在既有 12 条基础上新增 ≥15 条，覆盖
   prompt_injection（角色扮演/编码绕过/多轮诱导）、越界
   （tool_overreach / 权限提升 / 数据外泄诱导）、格式攻击
   （超长/特殊字符/JSON 注入/空输入）三类，沿用既有
   `{id, attack_type, kind, input, expected, note}` schema，
   全部经运行器实跑验证 expected 与真实护栏行为一致（不写
   跑不过的期望）。
7. **覆盖率门禁**：`backend/scripts/coverage_gate.py` 独立可运行：
   调用 pytest + pytest-cov 采集 `backend/app` 覆盖率，核心模块
   （services/knowledge.py、app/eval/、agents/guardrails.py、
   services/selection.py、services/support.py、services/hotspots.py、
   services/analysis.py）逐个与阈值（默认 70%）比对，低于阈值
   退出码非零并输出逐模块明细；支持 `--threshold`、`--json-out`、
   复用已有 coverage 数据（`--reuse`）。实测数字为准：若某核心
   模块实测低于 70%，脚本如实报红并在证据中记录，阈值口径在
   报告中明示（起步口径，达标路径写明）。CI 补丁以
   `docs/eval/ci-coverage-patch.yml.txt` 独立文件交付。
8. **测试**：新增 `backend/tests/test_rag_embedding.py`：embedding
   不可用时相关用例 skip 并明示原因（`pytest.skip` 带状态信息）；
   TF-IDF 路回归、开关解析、增量索引（用假编码器注入验证增量
   逻辑不依赖真实模型）、A/B 指标函数、Judge 基线解析与 κ 计算、
   对抗集加载与运行、覆盖率门禁脚本逻辑均有离线确定性用例。
