# brand-analysis Specification

## Purpose

热点品牌分析：品牌声量份额（SOV）、情感分布、竞品矩阵与品牌-热点关联，
帮助卖家判断哪个品牌正在抢走注意力。

## ADDED Requirements

### Requirement: 品牌列表与 SOV
系统 SHALL 提供 `GET /api/brands`：每品牌含声量、SOV（该品牌声量占全部
品牌声量之比，全部 SOV 之和为 1±0.01）、情感分布（正/中/负占比）、
关联热点数。

#### Scenario: SOV 之和为一
- **WHEN** 请求品牌列表
- **THEN** 所有品牌 SOV 之和在 0.99–1.01 之间

### Requirement: 品牌详情与竞品矩阵
`GET /api/brands/{name}` SHALL 返回该品牌详情：情感趋势、关联热点、
竞品矩阵（同品类品牌的声量/情感/价格带对比行）。

#### Scenario: 查询不存在的品牌
- **WHEN** 请求不存在的品牌名
- **THEN** 返回统一格式 404 错误

### Requirement: 品牌-热点关联
品牌 SHALL 标注其关联的热点话题及关联强度（共现证据数），关联 MUST
有证据支撑，不得凭空关联。

#### Scenario: 关联带证据数
- **WHEN** 品牌详情显示关联热点
- **THEN** 每条关联含共现证据计数
