# 发布门禁报告样本（指标 vs 基线）

- 生成时间：2026-12-13T10:33:24.889359+00:00
- 基线来源运行：`eval-0d8780c7`（executor=rule，实测基线）
- 门禁容差：hit_rate/spearman/citation_coverage/gold_agreement 留 0.05 余量，violation_rate 留 0.02，calibration_error/hallucination_rate_approx 留 0.05

## 情形一：正常指标 → 放行

- 结论：**release allowed（放行）**（release allowed）
- 评估运行：`eval-4948f297`

| 指标 | 当前 | 基线 | Δ | 状态 | 明细 |
|---|---|---|---|---|---|
| hit_rate | 1.0 | 1.0 | 0.0 | pass | 当前 1.0 vs 基线 1.0（下限 0.95） |
| spearman | 1.0 | 1.0 | 0.0 | pass | 当前 1.0 vs 基线 1.0（下限 0.95） |
| citation_coverage | 1.0 | 1.0 | 0.0 | pass | 当前 1.0 vs 基线 1.0（下限 0.95） |
| gold_agreement | 0.9286 | 0.9286 | 0.0 | pass | 当前 0.9286 vs 基线 0.9286（下限 0.8786） |
| violation_rate | 0.0 | 0.0 | 0.0 | pass | 当前 0.0 vs 基线 0.0（上限 0.02） |
| calibration_error | 0.108 | 0.108 | 0.0 | pass | 当前 0.108 vs 基线 0.108（上限 0.158） |
| hallucination_rate_approx | 0.0 | 0.0 | 0.0 | pass | 当前 0.0 vs 基线 0.0（上限 0.05） |

## 情形二：构造回归指标 → 拦截

- 构造方式：在实测报告上构造回归：hit_rate -0.2、violation_rate +0.1、gold_agreement -0.15、calibration_error +0.1（均超出容差）
- 结论：**release blocked（拦截）**（release blocked: 指标低于基线门槛）

| 指标 | 当前 | 基线 | Δ | 状态 | 明细 |
|---|---|---|---|---|---|
| hit_rate | 0.8 | 1.0 | -0.2 | fail | 当前 0.8 vs 基线 1.0（下限 0.95） |
| spearman | 1.0 | 1.0 | 0.0 | pass | 当前 1.0 vs 基线 1.0（下限 0.95） |
| citation_coverage | 1.0 | 1.0 | 0.0 | pass | 当前 1.0 vs 基线 1.0（下限 0.95） |
| gold_agreement | 0.7786 | 0.9286 | -0.15 | fail | 当前 0.7786 vs 基线 0.9286（下限 0.8786） |
| violation_rate | 0.1 | 0.0 | 0.1 | fail | 当前 0.1 vs 基线 0.0（上限 0.02） |
| calibration_error | 0.208 | 0.108 | 0.1 | fail | 当前 0.208 vs 基线 0.108（上限 0.158） |
| hallucination_rate_approx | 0.0 | 0.0 | 0.0 | pass | 当前 0.0 vs 基线 0.0（上限 0.05） |

被拦截指标：hit_rate, gold_agreement, violation_rate, calibration_error。门禁对低于门槛的指标逐项给出「当前 vs 基线（门槛）」差异明细，发布被阻断直至指标修复或基线经评审更新。

原始结果 JSON：`release-gate-sample.json`（同目录）。
CI 接入：`backend/tests/test_eval_gate.py` 随 CI 的 `pytest backend/tests -q` 一并运行，指标低于基线即 CI 红灯。
