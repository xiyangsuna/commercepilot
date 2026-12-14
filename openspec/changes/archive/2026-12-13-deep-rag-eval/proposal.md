# Change: RAG 向量升级与评测深化（模块 E）

## Why

当前知识检索向量路为纯 Python TF-IDF 轻量向量（中文 bigram 余弦），
对同义改写、语义相近但词面不重叠的查询召回有限；代码注释已预留
升级路径（`_vector_scores` 向量来源替换为 embedding 模型）。评测侧
LLM Judge 长期缺席（无 API key 时弃权），一致率基线只有规则/Trace
两路；对抗集仅 12 条，覆盖注入/越界/格式攻击不足；覆盖率无门禁，
核心模块退化无自动拦截。Boss JD 189 样本中 RAG 95、评测 92、
Embedding 相关能力高频出现，本变更以真实运行证据补齐这三块。

## What Changes

- RAG 向量升级：fastembed + bge-small-zh-v1.5 embedding 接入
  `knowledge._vector_scores` 升级点，TF-IDF 路保留可切换
  （`EMBEDDING_ENABLED` 开关 + `vector_kind` 参数）；向量持久化
  本地 numpy 文件（`backend/data/models/` 下索引文件随
  `backend/data/` gitignore），按文档内容哈希增量更新；模型不可用
  时如实降级 TF-IDF 并明示状态，MUST NOT 静默冒充 embedding。
- A/B 评测：同一黄金检索集对比 TF-IDF vs embedding 的
  Recall@5、MRR、引用精度与延迟，报告入
  `docs/eval/rag-ab-report.md`；embedding 达标（Recall@5 不低于
  TF-IDF 且引用精度不降）才切默认，否则保留 TF-IDF 并写明结论。
- LLM Judge 一致率基线：经 Muse 桥接（`app/agents/muse_bridge.py`
  submit 接口）对 Gold 集与黄金集抽 20-30 条跑 Judge，算原始一致率
  与 Cohen's κ，报告入 `docs/eval/llm-judge-baseline.md`；桥接超时
  如实记录未完成原因与已跑条数，MUST NOT 编造数字。
- 对抗集扩充：新增 ≥15 条对抗样本（注入/越界/格式攻击类），纳入
  `backend/eval/adversarial.jsonl` 并跑通运行器。
- 覆盖率门禁：新增 `backend/scripts/coverage_gate.py`（pytest-cov
  阈值检查，核心模块行覆盖 ≥70% 起步口径，实测数字为准），CI
  改动写独立文件 `docs/eval/ci-coverage-patch.yml.txt` 供协调者
  网页补传，不直接改 `.github/workflows/`。

## Impact

- Affected specs: knowledge-base、multi-judge-eval（均 ADDED）
- Affected code: `backend/app/services/knowledge.py`、
  `backend/app/eval/`、`backend/eval/`、`backend/tests/test_rag_embedding.py`、
  `backend/scripts/coverage_gate.py`、`docs/eval/`、
  `backend/evidence/deep-rag-eval/`
- 不改：`backend/app/main.py`、frontend、README、capability-matrix
- 开发流程：OpenSpec validate --strict 通过后实现，任务勾选只认
  代码+测试证据，完成后 archive -y
