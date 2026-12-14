# deep2-chain：六阶段分析链证据深度与 Critic 有效性第二轮

## Why

第一轮 deep-analysis-chain 建成六阶段链条与硬门槛，但 Critic 质疑面
只覆盖样本量、单平台、成本口径、演示占比、幸存者偏差五类；证据
冲突（价格带与商品价互相矛盾、判定与利润符号矛盾）、过期证据、
数字陷阱（重复样本虚增带价数、异常价、毛利率越界）三类坏结论
没有质疑通道，会穿过门槛。且从未用黄金集量化 Critic 的拦截率/
误杀率，也没有置信度校准（分桶正确率 vs 置信度、ECE）实测。

## What Changes

- Critic 新增三类质疑（analysis_chain.run_critic 扩展）：
  - `stale_evidence`：非演示证据抓取时间过期（>90 天）占比过高；
    商品证据全过期为 high。
  - `evidence_conflict`：价格带中位与商品证据价格中位偏离 >40%；
    候选判定 go 但利润为负（符号矛盾）。
  - `numeric_trap`：带价样本去重后有效样本 <3（重复虚增）、
    异常价（≤0 或偏离中位 20 倍）占比、毛利率越界（>1 或 <-1）。
- 硬门槛扩展：未决 high 级 stale/conflict/numeric_trap 质疑 →
  结论降为「证据不足」（gate.reasons 逐项列明），与既有三条件并列。
- 置信度校准：synthesize 输出 `confidence.calibrated_score`
  （结论正确概率口径：放行时对原始证据强度分做收缩，拦截时按
  门槛失败决定性给拦截置信），原始 `score` 保留不变兼容既有消费方。
- 黄金集扩充：新增链条黄金集 ≥15 条对抗/边界用例
  （backend/app/eval/chain_golden.py，导出 JSONL 至证据目录），
  每条标注期望（拦截/放行/放行但须质疑）与期望判定。
- 评测运行器 backend/app/eval/chain_eval.py：真跑
  run_critic+synthesize（及 start_chain 端到端子集），输出混淆
  矩阵（拦截率/误杀率）、分桶校准与 ECE（原始 vs 校准后）、
  证据链覆盖率；数字写入 docs/eval/chain-eval-report.md，
  原始证据落 backend/evidence/deep2-chain/。

## Impact

- 改动文件：backend/app/agents/analysis_chain.py、
  backend/app/eval/chain_golden.py、backend/app/eval/chain_eval.py、
  backend/tests/test_chain_eval.py、docs/eval/chain-eval-report.md、
  backend/evidence/deep2-chain/*、本变更目录。
- 不改 main.py/README/能力矩阵/前端；无新路由（评测为离线运行器，
  如需 API 暴露由协调者合并）。
- LLM 口径：无 LLM key 时专家为规则专家（既有口径），本轮评测
  全部在规则口径下实测；LLM 专家路径标 needs_key，不编造数字。
