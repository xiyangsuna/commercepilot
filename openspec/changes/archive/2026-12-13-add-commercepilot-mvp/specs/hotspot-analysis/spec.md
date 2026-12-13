# hotspot-analysis Specification

## Purpose

把多源证据聚类成热点话题，计算热度速度与佐证强度，给出「为什么热」
的证据链，支持跨境/国内市场过滤。

## ADDED Requirements

### Requirement: 热点列表与市场过滤
系统 SHALL 提供 `GET /api/hotspots`，支持 `market=cross_border|domestic|all`
过滤与分页；每条热点含话题、市场、热度分、速度、佐证源数、证据链接。

#### Scenario: 按市场过滤
- **WHEN** 请求 `market=domestic`
- **THEN** 只返回国内市场热点

### Requirement: 热度速度计算
热度速度 SHALL 定义为当前窗口热度相对 7 日基线均值的倍率
`velocity = current / max(baseline_7d, epsilon)`，基线为 0 时速度记为
当前热度本身并标注 `baseline_missing=true`，MUST NOT 除零或产出无穷大。

#### Scenario: 基线为零
- **WHEN** 话题 7 日基线为 0 且当前热度为 50
- **THEN** velocity 为 50 且 `baseline_missing=true`

### Requirement: 佐证评分
佐证分 SHALL 综合独立来源数与来源层级权重：A 层真实源权重高于演示源；
同一话题被越多独立源提及，佐证分越高，公式与权重 SHALL 在代码与文档
中可查。

#### Scenario: 多源佐证更高
- **WHEN** 话题甲有 3 个独立源、话题乙有 1 个源且热度相同
- **THEN** 甲的佐证分高于乙

### Requirement: 为什么热证据链
每条热点 SHALL 附证据链：至少一条证据含来源、时间、链接与原文摘录；
结论 MUST NOT 引用不存在的证据。

#### Scenario: 热点带证据
- **WHEN** 查看任一热点详情
- **THEN** 证据链非空且每条有来源与链接字段
