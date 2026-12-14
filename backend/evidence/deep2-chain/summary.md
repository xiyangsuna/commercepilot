# deep2-chain 证据摘要（A 线：分析链质量第二轮）

- 黄金集：35 条新增（block 14 / pass_flag 12 / pass 9），定义
  `backend/app/eval/chain_golden.py`，清单 `golden_chain.jsonl`。
- 评测：`backend/app/eval/chain_eval.py` 真跑 run_critic+synthesize
  + start_chain 端到端 4 例，结果 `chain_eval_results.json`；
  修复前轮次 `chain_eval_round2_prefix.json`（拦截率 92.9%、
  质疑召回 75%），首轮 31 例 `chain_eval_round1.json`。
- 混淆矩阵：TP 14 / FN 0 / FP 0 / TN 21；拦截率 100%，误杀率 0%，
  质疑召回 12/12。
- 校准：ECE 原始 0.176 → 校准 0.137；Brier 0.072 → 0.024；
  旧口径校准误差 0.0595 → 0.033（上一轮 baseline 0.066）。
- 证据链覆盖：端到端均值 0.964（needs_key 0.857）；上一轮任务书
  口径 85.7%/0.92，仓库 chain-run.json 口径 0.875/0.689。
- 测试：test_chain_eval.py + test_analysis_chain.py 17 passed；
  相关 test_analysis_deep/test_analysis/test_eval/test_evidence_gate
  42 passed。
- 口径：规则专家（无 LLM key），LLM 路径 needs_key 未测；
  报告 `docs/eval/chain-eval-report.md`。
