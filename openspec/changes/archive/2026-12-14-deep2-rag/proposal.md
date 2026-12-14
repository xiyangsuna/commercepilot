# Change: RAG 质量第二轮深化（B 线：评测扩充 + 证据卡中文标签 + 检索小步改进）

## Why

上一轮（deep-rag-eval）黄金检索集仅 14 条、每条 1 条期望，引用精度
上限被钉死在 0.2，小样本下 TF-IDF 与 embedding 的 Recall@5/MRR
同为 1.0/0.9643 打平，达标门只因返回条数口径效应判 embedding
未达标；语义改写探针显示 embedding 占优（hit@5 0.875 vs 0.625），
但探针不参与达标门，结论悬置。评测集需扩到 30+ 查询并覆盖
选品/客服政策/热点/物料等真实场景，含同义改写与难查询、多期望
用例，才能让引用精度与达标门有区分度。同时分析链证据卡展开层
仍直显 `priced_count` 等英文字段名与 detail 原始 JSON，违反运营端
零黑话口径，需全中文业务标签清零。

## What Changes

- 黄金检索集扩充：`backend/eval/golden_retrieval.jsonl` 由 14 条扩到
  30+ 条，覆盖选品/定价/客服政策/热点运营/物料 Listing/开店场景，
  含同义改写查询、难查询（词面低重叠、多意图、口语化）与多期望
  用例（≥2 条期望，解除引用精度 0.2 上限）；原 14 条保留并标注
  子集口径，与上一轮同口径可比。
- 多 k 评测：新增 `backend/app/eval/rag_deep2.py`，同一扩充集实测
  Recall@1/3/5、MRR、引用精确率（top5）、token 成本（top5 上下文
  token 估算，口径沿用 estimate_tokens），TF-IDF 与 embedding 两路
  同口径对比，并复测达标门；报告入 `docs/eval/rag-deep2-report.md`，
  原始数据入 `backend/evidence/deep2-rag/`。
- 检索小步改进（以评测数字定去留）：候选含同义词表扩充（热点/物料/
  客服政策域词）、embedding 单独召回余弦下限调优、标题短语加权
  重排等；每项改进单独 A/B，指标不升则回退并在报告记录。
- 证据卡中文标签：后端在 `knowledge.py` 建证据标签注册表
  （key_numbers 键、kind、tool、detail 键、枚举值 → 中文业务标签）
  作为单一事实源并提供 `label_evidence` 辅助；前端证据卡组件
  （AnalysisStudio 证据卡区）按中文标签渲染关键数字与展开详情，
  detail 不再直显原始 JSON，payload 带标签时优先用 payload 标签。
  全仓 grep 证据卡相关英文字段名清零（运营端可见层）。
- 测试：新增 `backend/tests/test_rag_deep2.py`（标签注册表覆盖
  analysis_chain 全部 key_numbers 键、扩充集规模与多 k 指标口径、
  改进项开关行为）；`test_knowledge.py` 按需补充。

## Impact

- Affected specs: knowledge-base（ADDED）
- Affected code: `backend/app/services/knowledge.py`、
  `backend/app/eval/rag_deep2.py`、`backend/eval/golden_retrieval.jsonl`、
  `backend/tests/test_knowledge.py`、`backend/tests/test_rag_deep2.py`、
  `frontend/src/components/AnalysisStudio.tsx`（仅证据卡区）、
  `docs/eval/rag-deep2-report.md`、`backend/evidence/deep2-rag/`
- 不改：`backend/app/main.py`、README、能力矩阵、其他前端页面、
  `backend/app/agents/analysis_chain.py`（B 线边界外；payload 标签
  接线一行由协调者合并，见 design 决策 3）
- 约束：试用后端 8000 不重启；pytest 只跑本线文件；前端只跑
  `npx tsc -b` 类型验证不做完整构建；不推送 GitHub
- 开发流程：OpenSpec validate --strict 通过后实现，任务勾选只认
  代码+测试证据，完成后 archive -y
