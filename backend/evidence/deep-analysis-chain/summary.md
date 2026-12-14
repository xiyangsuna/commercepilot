# 验收真跑：车载收纳现在入场晚不晚（六阶段深度链条）

- run_id：chain-2258812b2d35，状态：completed
- 决策类型：category_entry，关键词：车载收纳
- 子问题：6 个
- 证据：39 条（非演示 38 条）
- 专家发现：8 条
- Critic 质疑-回应：4 对
- 结论：insufficient_evidence（证据不足）
- 置信度：0.689（中）
- 门槛：passed=False，独立来源 2，带价样本 0

## 各阶段耗时

| 阶段 | 状态 | 耗时ms |
|---|---|---|
| 任务理解 | completed | 1 |
| 调查计划 | completed | 1 |
| 取证 | completed | 2687 |
| 多专家分析 | completed | 5 |
| Critic 质疑 | completed | 1 |
| 结论合成 | completed | 1 |

## 工具调用

- selection.analyze：ok（2503ms）
- selection_deep.price_distribution：ok（0ms）
- analysis.competitor_breakdown：ok（91ms）
- hotspots.list_hotspots：ok（8ms）
- watchlist.rank_hotspots：ok（58ms）
- analysis.trend_lifecycle：ok（0ms）
- brands.list_brands：ok（0ms）
- knowledge.search：ok（18ms）
- analysis.risk_analysis：ok（0ms）
- merchant_config.calc_profit：ok（4ms）

## 结论正文

「车载收纳」证据不足，暂不下入场结论：带价真实样本 0 个 < 3。补齐缺失项后重跑深度链条。

## 缺失项

- 带价真实商品样本（需 ≥3 个）
- 商品样本 30 条但带价样本为 0，价格结论证据不足
- 成本测算假设缺失：售价（无真实价格带中位）
- 未决高严重度质疑：带价真实样本 0 个，低于计划标准 20 个，价格带统计不稳健
- 未决高严重度质疑：真实标题 30 条但带价样本仅 0 条（价格异步加载未取到），价格结论证据不足

## 敏感度

- 状态：insufficient_data
- 说明：候选数据不足（缺失 售价、带价商品样本），拒绝敏感度结论。

## 口径

- 真实源：domestic_price 回退链（苏宁等，无 key 时按真实状态记录，不回退演示冒充）
- 专家：无 LLM key 时规则专家（确定性，基于证据数字）
- 门槛：独立来源<2 或 Critic 未跑完 或 带价样本不足 → 证据不足
- 完整链条 JSON：chain-run.json