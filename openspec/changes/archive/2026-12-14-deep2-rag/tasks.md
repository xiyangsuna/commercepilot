# Tasks: deep2-rag

## 1. 评测扩充与多 k 实测
- [x] 1.1 黄金检索集扩到 30+ 条：保留 gr-01..14（legacy 子集），新增选品/定价/客服政策/热点运营/物料 Listing/开店六域查询，含同义改写、口语难查询与多期望用例，期望均可溯源到 playbook 标题/步骤
- [x] 1.2 新增 `backend/app/eval/rag_deep2.py`：同集同参实测 TF-IDF 与 embedding 两路 Recall@1/3/5、MRR、引用精确率、token 成本，含 legacy 子集同口径对比与达标门复测
- [x] 1.3 报告 `docs/eval/rag-deep2-report.md` + 原始数据 `backend/evidence/deep2-rag/`（含与上一轮对比表、逐用例明细）

## 2. 检索小步改进（数字定去留）
- [x] 2.1 候选改进逐项单变量 A/B：同义词表扩充 / EMBEDDING_MIN_COS 调优 / 标题短语加权重排；有效保留并记录前后数字，无效回退并记录

## 3. 证据卡中文标签清零
- [x] 3.1 后端标签注册表（knowledge.py）：key_numbers/kind/tool/detail 键与枚举值全中文映射 + `label_evidence` 辅助，测试断言覆盖 analysis_chain 全部 key_numbers 键
- [x] 3.2 前端证据卡（AnalysisStudio 证据卡区）：关键数字、kind/tool/platform、展开详情全中文标签渲染，detail 不再直显原始 JSON，payload 标签优先
- [x] 3.3 全仓 grep 证据卡相关英文字段名清零证据（运营端可见层），`npx tsc -b` 类型验证通过

## 4. 收尾
- [x] 4.1 `backend/tests/test_rag_deep2.py` + 本线相关测试全绿（pytest 只跑本线文件）
- [x] 4.2 证据落 `backend/evidence/deep2-rag/`，OpenSpec archive -y + validate --strict 复核
