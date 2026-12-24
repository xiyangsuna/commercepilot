# Agent 问答持续优化轮（2026-12-23）

## 短板定位（数据来源与数字）

- Eval Gate 最近指标（`docs/eval/e3-gate-green.json`，本轮改前同口径复跑一致）：
  hit_rate=1.0、spearman=1.0、citation_coverage=1.0、violation_rate=0、
  hallucination_rate_approx=0、codex24 verified 24/24、轨迹三指标 1.0——
  均已饱和；未饱和质量指标只有 gold_agreement=0.9286（Gold 14 条中
  1 条分歧，κ=0.8571）与 calibration_error=0.083。
- 归因 backfill 80 行（`backend/evidence/e4-attribution/summary.md`，
  试用 PG 只读口径）：结论 51（63.8%）/工具 16/证据 10/拆解 3/意图 0；
  但结论 51 条标签全为 approval_timeout（草稿审批超时未决，非结论质量，
  且存量样本早于三档审批模式），不作为问答质量短板；工具 16 含
  delegate_unavailable 8（通道可用性，非问答逻辑）。
- 唯一 Gold 分歧 gold-3（`backend/eval/gold_gold.jsonl`）：
  "this is a scam, I am very angry" 被客服意图分流误判 pre_sale，
  人工判定 complaint——规则词表缺英文投诉词（已知覆盖缺口）。
  改前探针：5 条英文投诉句（scam/angry、terrible/furious、
  fraud/unacceptable、worst/disgusting、complain/awful）全部误分
  pre_sale（词表未命中走默认售前），即意图环为可量测最弱环。

## 最小改进

- `backend/app/services/support.py`：投诉词表扩充英文强投诉词
  （complain/scam/fraud/angry/furious/terrible/awful/horrible/worst/
  unacceptable/disgusting/outrageous/dissatisfied/rip-off）与中文
  诈骗/欺骗/愤怒/气死/坑人；分类顺序与优先级不变，只收强信号词。
- `backend/tests/test_support.py`：新增英文投诉回归 + 英文售前/物流/
  退货对照组（防误伤）。
- 基线棘轮：`backend/eval/baseline.json` 与 `eval_suites.json`
  （registry_version 1→2）gold_agreement 0.9286→1.0、κ 0.8571→1.0，
  数值来自改后 `runner --write-baseline` 实测（eval-aa2ae5c3），
  仅外科式更新变动字段。

## 量测前后（同口径，Eval Gate 全段，零 credits）

| 指标 | 改前 | 改后 |
|---|---|---|
| gold_agreement（n=14） | 0.9286 | **1.0** |
| Gold κ / 分歧 | 0.8571 / 1 | **1.0 / 0** |
| hit_rate（golden 99） | 1.0 | 1.0 |
| citation_coverage / spearman | 1.0 / 1.0 | 1.0 / 1.0 |
| violation_rate / hallucination | 0 / 0 | 0 / 0 |
| calibration_error | 0.083 | 0.083（未动） |
| codex24 verified / credits_per_verified | 24/24 / 9.9302 | 24/24 / 9.9302（回放） |
| 轨迹三指标 | 1.0 | 1.0 |
| 英文投诉探针 5 条 | 0/5 complaint | 5/5 complaint，对照组 4/4 不变 |

口径：隔离 SQLite（不占试用 15433/测试 15434）、规则执行器、
`python -m app.eval.gate`，credits=0，未花 nightly 预算、未真跑 codex24
（回放口径与 E3 一致）。

## 下一短板（本轮未动，诚实标注）

- calibration_error=0.083 为下一未饱和指标；其目标为分档中点
  （高 .85/中 .6/低 .3），直接调分属迎合口径，需以真实结果校准
  （决策回填数据积累后）再动。
- 归因证据 10/工具 16 多为供给与通道问题，需真实运行样本验证，
  不在本轮零 credits 范围内伪造改善。
