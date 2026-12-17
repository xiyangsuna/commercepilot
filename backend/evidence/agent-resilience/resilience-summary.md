# 韧性验收汇总（agent-resilience）

## 指标

- 障碍任务总数：20（通过 20）
- 绕路成功率：35.0%（绕路完成 7 / 20）
- 任务完成率：100.0%（绕路完成 7 + 有界收尾 13；失败 0）
- 平均尝试路线数：5.05（平均总尝试 5.0 次）
- 用户触点数：19（其中一键可完成 15）
- 路线切换事件覆盖率：85.0%
- >60s 事件空洞（卡死）总数：0

## 逐项结果

| ID | 任务 | 阻断 | 结果 | 路线数 | 路线类型 | 触点 | 终态 |
|---|---|---|---|---|---|---|---|
| O1 | 数据源不可用→有界收尾 | source_not_connected | bounded_close | 8 | query_expand,source_switch,tool_switch | 1 | completed |
| O2 | 抽取失败→换源补到 | extraction_failed | detour_completed | 1 | source_switch | 1 | waiting_approval |
| O3 | 工具硬故障→换工具补证有界收尾 | tool_failure | bounded_close | 8 | model_role_retry,query_expand,source_switch,strategy_switch,tool_switch | 1 | completed |
| O4 | 工具瞬时故障→重试恢复 | tool_transient_failure | detour_completed | 1 | query_expand | 1 | waiting_approval |
| O5 | 查询太窄→扩词补到 | query_too_narrow | detour_completed | 1 | query_expand | 1 | waiting_approval |
| O6 | 查询真缺→穷尽有界收尾 | candidate_no_data | bounded_close | 8 | query_expand,source_switch,strategy_switch | 1 | completed |
| O7 | 模型规划超时→看门狗重派发 | model_timeout | detour_completed | 0 | - | 0 | planning→redispatched |
| O8 | 模型超时→规则路线回退完成 | model_timeout | detour_completed | 0 | - | 1 | waiting_approval |
| O9 | 证据冲突→Critic 分级裁决 | evidence_conflict | bounded_close | 1 | strategy_switch | 0 | insufficient_evidence(high)/go(medium) |
| O10 | 组合阻断：源未连接+成本缺失 | combo_source_cost | bounded_close | 8 | evidence_repair,query_expand,source_switch,tool_switch | 1 | completed |
| O11 | 组合阻断：工具报错+查询太窄 | combo_tool_query | detour_completed | 1 | query_expand | 1 | waiting_approval |
| O12 | 缓存过期→刷新重试补到 | cache_stale | bounded_close | 8 | model_role_retry,query_expand,source_switch,strategy_switch,tool_switch | 1 | completed |
| O13 | 路线预算有界（防无限绕路） | budget_bound | bounded_close | 8 | query_expand,source_switch,tool_switch | 1 | completed |
| O14 | 全阻断不编造证据（硬门） | evidence_hard_gate | bounded_close | 8 | query_expand,source_switch,tool_switch | 1 | completed |
| L1 | 源未连接真跑（未接入平台实时数据） | source_not_connected | detour_completed | 0 | - | 2 | waiting_approval |
| L2 | 生僻窄词选品（扩词路线） | query_too_narrow | bounded_close | 8 | evidence_repair,query_expand,source_switch,tool_switch | 1 | completed |
| L3 | 真缺品类（路线穷尽） | candidate_no_data | bounded_close | 8 | evidence_repair,query_expand,source_switch,tool_switch | 1 | completed |
| L4 | 成本缺失选品（记忆/默认填充路线） | cost_missing | bounded_close | 8 | evidence_repair,query_expand,source_switch,tool_switch | 1 | completed |
| L5 | 组合阻断真跑（窄词+成本缺失） | combo_query_cost | bounded_close | 8 | evidence_repair,query_expand,source_switch,tool_switch | 1 | completed |
| L6 | 证据冲突裁决真跑（两渠道价格说法不一） | evidence_conflict | bounded_close | 8 | evidence_repair,query_expand,source_switch,tool_switch | 1 | completed |

## 上一轮回归

- ten-questions-rerun.json: {"total": 10, "passed": 10, "total_stalls": 0, "total_touchpoints": 4, "baseline_passed": 10, "baseline_stalls": 0, "baseline_touchpoints": 5, "no_regression": true}

## 口径说明

- 故障注入只用测试替身/真实未配置状态，不改生产代码加后门；注入的是故障不是假数据，结论仍走证据硬门（O14 验证全阻断不编造）。
- 路线口径优先 route.* 事件（route.planned/switched/attempted/exhausted）；无 route 事件的任务（网关重试/看门狗/模型回退）以 route_basis_note 标注其恢复机制。
- 有界收尾 = 路线穷尽后行动卡（缺什么/为什么/已尝试路线/下一步），计入任务完成但不计入绕路成功。
