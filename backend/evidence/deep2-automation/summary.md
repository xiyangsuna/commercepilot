# deep2-automation 实测证据（2026-12-14T01:21:39.894752+00:00）

临时 DB 真跑，未碰试用数据。原始数据见 evidence.json。

## 1. 漂移告警阈值

- 正常抖动样本 13 个：误报 0（误报率 0.0）
- 漂移样本 12 个：触发 12（触发率 1.0）
- 真实降级检索（关 Rewrite+重排序）：Recall@5=0.9286，告警 ['retrieval.recall_at_5:warn']
- 选品分布：基线 {'go': 11, 'watch': 5, 'no_go': 1, 'insufficient_data': 0} → 评分-15 降级 {'watch': 15, 'no_go': 1, 'go': 1}，TVD=0.5883，严重度 critical

## 2. 失败入集去重质量

- 样本：池 6 条 + 入流 33 条（应拦截 21 / 应放行 12）
- 新去重：TP=21 FP=0 FN=0 TN=12，精确率 1.0，召回 1.0，F1 1.0
- 旧精确指纹对照：精确率 1.0，召回 0.0476（TP=1 FN=20）

## 3. 进化提案质量门禁

- 好提案 12 个：通过 12（通过率 1.0）
- 坏提案 16 个：拦截 16（拦截率 1.0），目标规则全部命中
- 逐规则拦截分布：{'evidence_volume': 2, 'traceable_examples': 2, 'fix_specificity': 3, 'type_completeness': 6, 'auto_eval_floor': 4, 'known_pattern': 1, 'no_duplicate_pending': 1, 'rejected_cooldown': 1}

## 4. 轨迹回放完整性与五指标（九域复测）

- 运行 8 个：完整 7 个，完整率 0.875，平均完整度 0.9861
- 逐检查通过率：{'events_nonempty': 1.0, 'seq_contiguous': 1.0, 'trace_id_present': 1.0, 'trace_id_consistent': 1.0, 'has_terminal': 1.0, 'payloads_parseable': 1.0, 'five_metrics_present': 1.0, 'latency_samples_positive': 0.875, 'structured_attempts_consistent': 1.0}
- 五指标聚合：成功率 1.0，幻觉率近似 0.0，延迟 P50 4ms / P95 178ms，单次成本 $0.0，结构化校验失败率 0.0
- 无 trace 域（审计日志覆盖，不在回放口径）：['交易中心（订单 CRUD）', '库存履约（库存台账）', '营销中心（活动 CRUD，Pipeline launch 部分有 trace）']；今日运营热点扫描以自动化日志为证据（状态 success）
