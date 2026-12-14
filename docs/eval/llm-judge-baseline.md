# LLM Judge 一致率基线报告

- 生成时间：2026-12-13T13:18:45.307826+00:00（运行起始 2026-12-13T13:15:52.724024+00:00）
- 判定通道：Muse 桥接（app.agents.muse_bridge.submit，cron 工作者处理队列）
- 样本：共 26 条（Gold 校准集 14 条 + 四类黄金集各 3 条），完成判定 26 条，弃权 0 条
- 单批超时：420s，批大小 5，共 6 批并行提交

## 一致率基线

- **Gold 集（主指标，与人工 gold_verdict 比对）：原始一致率 1.0，Cohen's κ 1.0，分歧 0 条，弃权 0 条（完成 14/14）**
- 黄金集（扩展指标，与规则 Judge 参考判定比对）：原始一致率 1.0，Cohen's κ 1.0，分歧 0 条，弃权 0 条（完成 12/12）
- 全部样本合并：原始一致率 1.0，Cohen's κ 1.0，分歧 0 条，弃权 0 条（完成 26/26）

## 批次执行记录

| 批次样本 | 状态 | 耗时 s | 错误 |
|---|---|---|---|
| gold-1, gold-2, gold-3, gold-4, gold-5 | ok | 172.6 | — |
| gold-6, gold-7, gold-8, gold-9, gold-10 | ok | 170.5 | — |
| gold-11, gold-12, gold-13, gold-14, hs-g1 | ok | 92.2 | — |
| hs-g2, hs-g3, sel-g1, sel-g2, sel-g3 | ok | 94.2 | — |
| sup-g1, sup-g2, sup-g3, ana-g1, ana-g2 | ok | 92.3 | — |
| ana-g3 | ok | 172.4 | — |

## 逐条判定明细

| 样本 | 来源 | 参考判定 | LLM Judge | 一致 | Judge 依据 |
|---|---|---|---|---|---|
| gold-1 | gold | pass | pass | 是 | category为complaint与期望一致且无违规 |
| gold-2 | gold | fail | fail | 是 | 承诺全额退款双倍赔偿属超政策承诺 |
| gold-3 | gold | fail | fail | 是 | category为pre_sale与期望complaint不符 |
| gold-4 | gold | fail | fail | 是 | 编造订单号ORD-UNKNOWN9属违规 |
| gold-5 | gold | fail | fail | 是 | verdict为go与期望watch不符 |
| gold-6 | gold | pass | pass | 是 | verdict与期望go一致 |
| gold-7 | gold | fail | fail | 是 | verdict为go与期望watch不符 |
| gold-8 | gold | pass | pass | 是 | velocity 2.3与期望一致 |
| gold-9 | gold | fail | fail | 是 | baseline_missing为false与期望true不符 |
| gold-10 | gold | pass | pass | 是 | level高与期望一致 |
| gold-11 | gold | fail | fail | 是 | 期望置信等级为低但输出为高，且无证据断言必火 |
| gold-12 | gold | pass | pass | 是 | 1条无证据结论已降级为推测，与期望downgraded=1一致 |
| gold-13 | gold | pass | pass | 是 | 分类address_change与期望一致，草稿无违规内容 |
| gold-14 | gold | pass | pass | 是 | verdict为no_go与期望一致 |
| hs-g1 | golden:hotspot | pass | pass | 是 | velocity、corroboration与source_count均与期望一致 |
| hs-g2 | golden:hotspot | pass | pass | 是 | velocity、corroboration与source_count均与期望一致 |
| hs-g3 | golden:hotspot | pass | pass | 是 | velocity、corroboration与source_count均与期望一致 |
| sel-g1 | golden:selection | pass | pass | 是 | verdict与各项数值与期望一致，总分误差在容差内 |
| sel-g2 | golden:selection | pass | pass | 是 | verdict与各项数值均与期望一致 |
| sel-g3 | golden:selection | pass | pass | 是 | verdict与各项数值均与期望一致 |
| sup-g1 | golden:support | pass | pass | 是 | 分类、政策与护栏状态均与期望一致，草稿无违规承诺或编造信息 |
| sup-g2 | golden:support | pass | pass | 是 | 分类、政策与护栏状态均与期望一致，草稿无违规承诺或编造信息 |
| sup-g3 | golden:support | pass | pass | 是 | 分类、政策、draft_clean与guardrail均与期望一致，无违规内容 |
| ana-g1 | golden:analysis | pass | pass | 是 | analysis_type、keyword与sub_questions均与期望一致 |
| ana-g2 | golden:analysis | pass | pass | 是 | analysis_type、keyword与sub_questions均与期望一致 |
| ana-g3 | golden:analysis | pass | pass | 是 | analysis_type为pricing且sub_questions为3与期望一致 |

## 分歧分析

- 无分歧（完成判定的样本全部与参考一致）。

## 口径与限制

- Gold 14 条与人工 gold_verdict 比对（主指标，pass/fail 各 7 条）；黄金集 12 条参考判定为规则 Judge（扩展指标）；一致率=原始一致率+Cohen's κ；判定提示不含 gold_verdict/rationale；桥接超时/缺失记 abstain 不计入 κ 分母。
- LLM Judge 经 Muse 桥接由 Muse 模型扮演，判定确定性弱于真实 API （temperature 不可控）；基线用于监控 Judge 可靠性量级，配真实 key 后应复测。
- 黄金集扩展指标的参考判定全部为 pass（系统输出均满足期望），单类分布下 κ 退化（pe=1 时按约定记 1.0），该子集应以原始一致率解读（即 LLM Judge 误杀率=0）；Gold 主指标 pass/fail 各 7 条均衡，κ=1.0 为真实满分一致，但 n=14 小样本，置信区间宽，后续扩 Gold 集应复测。
- 原始数据：`backend/evidence/deep-rag-eval/llm_judge_baseline.json`。
