# Tasks: deep-rag-eval

## 1. RAG 向量升级
- [x] 1.1 pip 安装 fastembed（走代理），模型 bge-small-zh-v1.5 下载到 backend/data/models/，gitignore 覆盖确认；失败如实记录
- [x] 1.2 knowledge 向量路升级：embedding 编码 + numpy 持久化 + 内容哈希增量更新，TF-IDF 路保留可切换（EMBEDDING_ENABLED / vector_kind）
- [x] 1.3 A/B 评测脚本与报告 docs/eval/rag-ab-report.md（Recall@5/MRR/引用精度/延迟），按达标门决定默认向量路

## 2. 评测深化
- [x] 2.1 LLM Judge 基线：Muse 桥接抽 20-30 条跑 Judge，一致率/κ 报告 docs/eval/llm-judge-baseline.md（超时如实记录）
- [x] 2.2 对抗集扩充 ≥15 条（注入/越界/格式攻击），纳入评测集并跑通
- [x] 2.3 覆盖率门禁脚本 backend/scripts/coverage_gate.py 可独立运行 + docs/eval/ci-coverage-patch.yml.txt

## 3. 收尾
- [x] 3.1 backend/tests/test_rag_embedding.py 全绿（embedding 不可用时 skip 明示），全量测试不退化
- [x] 3.2 证据落 backend/evidence/deep-rag-eval/，OpenSpec archive -y + validate --all --strict
