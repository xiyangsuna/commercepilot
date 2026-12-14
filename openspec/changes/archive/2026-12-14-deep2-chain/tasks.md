# deep2-chain 任务清单

## 1. OpenSpec 变更

- [x] 1.1 proposal.md / tasks.md / specs 增量落盘，openspec validate deep2-chain --strict 通过

## 2. Critic 扩展与门槛/校准（backend/app/agents/analysis_chain.py）

- [x] 2.1 run_critic 新增 stale_evidence / evidence_conflict / numeric_trap 三类质疑，_critic_response 成对回应
- [x] 2.2 synthesize 硬门槛扩展：未决 high 级三类新质疑 → 证据不足，gate.reasons 列明
- [x] 2.3 synthesize 输出 confidence.calibrated_score（原始 score 不变）

## 3. 黄金集与评测运行器（backend/app/eval/）

- [x] 3.1 chain_golden.py：新增 ≥15 条对抗/边界用例（冲突/单源/过期/数字陷阱/应拒绝/放行边界），标注期望
- [x] 3.2 chain_eval.py：真跑链条尾部（Critic+合成）与 start_chain 端到端子集，输出混淆矩阵、拦截率/误杀率
- [x] 3.3 置信度分桶校准与 ECE（原始 vs 校准后），与上一轮基线对比（基线来源注明）
- [x] 3.4 证据链覆盖率实测

## 4. 测试与证据

- [x] 4.1 backend/tests/test_chain_eval.py 覆盖三类新质疑、门槛扩展、校准字段、黄金集结构
- [x] 4.2 pytest 跑 test_chain_eval.py + test_analysis_chain.py 全绿（临时 DB，不碰 8000）
- [x] 4.3 原始证据落 backend/evidence/deep2-chain/（golden JSONL、结果 JSON、summary.md）
- [x] 4.4 docs/eval/chain-eval-report.md 写入实测数字

## 5. 归档

- [x] 5.1 tasks 全部凭代码+测试证据勾选，openspec archive deep2-chain -y，归档后 strict 复验
